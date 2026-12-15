"""社区每日操作 —— CommunityDailyAction 的 Python agent 实现。

原实现是 MFAAvalonia 专用的 C# 自定义动作
(assets/resource/custom/CommunityDailyHelper.cs)：它依赖 .NET 运行时，以及
MFAAvalonia.Helper 提供的日志与提示服务。MXU 是 Tauri + Rust 客户端，无法加载
C# 自定义动作，所以这里用 MaaFramework 的 agent 协议重新实现同一套逻辑。

pipeline 节点里的 ``"custom_action": "CommunityDailyAction"`` 匹配的就是下面
注册的这个名字，资源与 pipeline 都不需要改动。

与 C# 版本的差异：

- HTTP 全部使用标准库 ``urllib.request``。打包产物里的嵌入式 Python 只安装了
  ``maafw`` 和 ``maaagentbinary``，而 ``maafw`` 的依赖仅有
  ``maaagentbinary`` / ``numpy`` / ``strenum``，并不包含 ``requests``，
  因此这里不能引入第三方 HTTP 库。
- ``LoggerHelper.Info`` / ``Error`` 换成 ``print``，由 GUI 捕获 agent 的 stdout
  展示。``ToastHelper.Error`` 没有等价能力，失败信息只写日志。
- ``secret.json`` 改按「interface.json 所在目录 / config」定位，与 README 中
  「脚本程序根目录下 config 目录」的描述一致。

## 配置

没有 `custom_action_param`，节点名为 `CommunityDailyAction`。账号信息来自
`config/secret.json`（不存在时首次运行按模板生成），现在直接填写**明文**账号
和密码：

    account_name  账号（手机号或邮箱，明文）
    passwd        密码（明文）

`source`（账号类型）不再需要填写，脚本会根据账号格式自动识别手机号或邮箱。
登录时脚本会在本地按社区现行规则加密：账号用 AES-128-CBC 加密，密码先做
MD5（小写十六进制）再 AES-128-CBC，结果均为 base64url 编码。
"""

import base64
import hashlib
import json
import re
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import common.pi_common as utils
from maa.agent.agent_server import AgentServer
from maa.context import Context
from maa.custom_action import CustomAction

API_BASE = "https://gf2-bbs-api.exiliumgf.com"

# C# 侧用的是 HttpClient 的默认超时（100s）。这里收紧到 30s：这几个都是小 JSON
# 接口，长时间挂起只会让整条任务链卡住而拿不到有效信息。
HTTP_TIMEOUT = 30

# 兑换的物品 id 与顺序，与 C# 版本保持一致（1 兑换两次）
EXCHANGE_IDS = (1, 1, 2, 3, 4, 5, 7)

# 两次兑换之间的间隔（秒），避免请求过于密集
EXCHANGE_INTERVAL = 1.0

# 浏览/点赞/分享的话题个数
TOPIC_COUNT = 3

SECRET_TEMPLATE = {
    "account_name": "手机号或邮箱（明文）",
    "passwd": "密码（明文）",
}

SECRET_HELP = (
    "请检查 `config/secret.json` 是否正确填写. `config/secret.json` 要填入两个字段: "
    "account_name 对应账户名称(明文), passwd 对应密码(明文). 账号类型会根据格式自动识别."
)


# --------------------------------------------------------------------------
# 路径与日志
# --------------------------------------------------------------------------


def project_root() -> Path:
    """interface.json 所在目录，即 agent/ 的上一级。"""
    return Path(__file__).resolve().parents[1]


def secret_path() -> Path:
    return project_root() / "config" / "secret.json"


LOG = "社区"


def summarize(body: str) -> str:
    """接口响应 -> 一行摘要。

    原始响应带着整段话题正文、头像 URL 等字段，逐条打印会把日志刷屏，
    这里只保留判断成败需要的部分：Code / Message，以及话题相关的标题与作者。
    """
    try:
        data = json.loads(body)
    except (TypeError, ValueError):
        return body.strip().replace("\n", " ")[:120]
    if not isinstance(data, dict):
        return str(data)[:120]

    parts = [f"Code={data.get('Code')}"]
    if data.get("Message"):
        parts.append(str(data["Message"]))
    payload = data.get("data")
    if isinstance(payload, dict):
        if payload.get("title"):
            parts.append(f"《{payload['title']}》")
        if payload.get("user_nick_name"):
            parts.append(str(payload["user_nick_name"]))
    return " ".join(parts)


# --------------------------------------------------------------------------
# HTTP
# --------------------------------------------------------------------------


def request(method: str, url: str, token: str = None, payload: dict = None) -> str:
    """发一次请求并返回响应体文本。

    非 2xx 会抛 ``urllib.error.HTTPError``，与 C# 的
    ``EnsureSuccessStatusCode()`` 行为一致，交由各调用方决定是否吞掉。
    """
    data = None
    headers = {}
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if token:
        # C# 用的是 new AuthenticationHeaderValue(token)，即 Authorization 头
        # 直接放 token 本身，没有 "Bearer " 前缀，这里保持一致。
        headers["Authorization"] = token

    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT) as response:
        return response.read().decode("utf-8")


# --------------------------------------------------------------------------
# 社区接口
# --------------------------------------------------------------------------


def login(payload: dict) -> str:
    """登录并返回 JWT token。失败时上抛，与 C# 一致。"""
    body = request("POST", f"{API_BASE}/login/account", payload=payload)
    login_response = json.loads(body)

    if login_response.get("Code") != 0:
        raise RuntimeError(f"用户名或密码错误. {SECRET_HELP}")

    # C# 在这里会因为 data/account 为 null 抛 NullReferenceException，
    # 这里换成能看懂的错误信息。
    account = ((login_response.get("data") or {}).get("account")) or {}
    token = account.get("token")
    if not token:
        raise RuntimeError(f"登录响应中没有 token. {SECRET_HELP}")
    return token


def exchange_item(exchange_id: int, token: str) -> bool:
    """兑换物品。失败只记日志不中断，与 C# 一致。返回本次是否兑换成功。"""
    try:
        body = request(
            "POST",
            f"{API_BASE}/community/item/exchange",
            token=token,
            payload={"exchange_id": exchange_id},
        )
        utils.debug(LOG, f"兑换 {exchange_id}: {summarize(body)}")
        return True
    except Exception as exc:  # 与 C# 的 catch (Exception) 对齐
        utils.log(LOG, f"兑换 {exchange_id} 失败: {exc}")
        return False


def sign_in(token: str) -> None:
    """每日签到。失败会上抛，从而跳过后续的兑换步骤，与 C# 一致。

    社区改版后，每日签到的端点从 ``/community/task/sign_in`` 变为
    ``/community/task/common_sign_in``（POST，空 body）。旧端点仅保留在
    前端错误提示白名单里，已不再被调用。
    """
    try:
        body = request("POST", f"{API_BASE}/community/task/common_sign_in", token=token, payload={})
    except Exception as exc:
        utils.log(LOG, f"签到失败: {exc}")
        raise
    utils.log(LOG, f"签到: {summarize(body)}")


def get_topic_list() -> list:
    """取前 TOPIC_COUNT 个话题 id。失败返回空列表不中断，与 C# 一致。"""
    try:
        body = request("GET", f"{API_BASE}/community/topic/list?sort_type=2")
        topics = ((json.loads(body).get("data") or {}).get("list")) or []
        topic_ids = [topic.get("topic_id") for topic in topics[:TOPIC_COUNT]]
        utils.debug(LOG, f"话题列表: {', '.join(str(topic_id) for topic_id in topic_ids)}")
        return topic_ids
    except Exception as exc:
        utils.log(LOG, f"话题列表获取失败: {exc}")
        return []


def topic_handle(topic_id: int, token: str) -> None:
    """浏览 / 点赞 / 分享单个话题。失败只记日志，与 C# 一致。

    三个请求的结果合成一行输出，避免每个话题刷三行日志；逐条进度走
    ``debug``，只有失败才进 ``log``。
    """
    base = f"{API_BASE}/community/topic"
    steps = (
        ("浏览", f"{base}/{topic_id}?id={topic_id}"),
        ("点赞", f"{base}/like/{topic_id}?id={topic_id}"),
        ("分享", f"{base}/share/{topic_id}?id={topic_id}"),
    )
    results = []
    try:
        for name, url in steps:
            results.append(f"{name} {summarize(request('GET', url, token=token))}")
        utils.debug(LOG, f"话题 {topic_id}: {', '.join(results)}")
    except Exception as exc:
        done = "、".join(item.split(" ")[0] for item in results) or "无"
        utils.log(LOG, f"话题 {topic_id} 操作失败（已完成: {done}）: {exc}")


def execute_daily_task(payload: dict) -> None:
    """执行一轮社区每日操作：签到 + 话题互动 + 兑换。"""
    utils.debug(LOG, "开始每日操作")

    # 登录与取话题列表互不依赖，并发执行（对应 C# 的 Task.WhenAll）
    with ThreadPoolExecutor(max_workers=2) as pool:
        login_future = pool.submit(login, payload)
        topics_future = pool.submit(get_topic_list)
        token = login_future.result()  # 登录失败在这里上抛
        topic_ids = topics_future.result()

    # 签到与话题互动并发。签到失败会上抛，跳过下面的兑换，与 C# 一致。
    with ThreadPoolExecutor(max_workers=1 + len(topic_ids)) as pool:
        futures = [pool.submit(sign_in, token)]
        futures += [pool.submit(topic_handle, topic_id, token) for topic_id in topic_ids]
        for future in futures:
            future.result()

    # 兑换串行执行并加间隔，避免请求过于密集
    succeeded = 0
    for exchange_id in EXCHANGE_IDS:
        if exchange_item(exchange_id, token):
            succeeded += 1
        time.sleep(EXCHANGE_INTERVAL)
    utils.log(LOG, f"兑换完成: {succeeded}/{len(EXCHANGE_IDS)}")


# --------------------------------------------------------------------------
# 加密与配置
# --------------------------------------------------------------------------


def md5_hashed_password(password: str) -> str:
    """把明文密码转成小写十六进制 MD5。

    与 C# 的 PasswordHelper.GetMD5HashedPassword 等价，也与社区前端登录时的
    Ye()（自定义 MD5）在可打印 ASCII 密码上等价——前端把每个字符经字符表映射
    成字节，可打印 ASCII 区间内该映射是恒等映射，因此结果就是标准 MD5。
    """
    if not password:
        raise ValueError("密码不能为空, 请检查 `config/secret.json` 内的 passwd 字段是否正确设置")
    return hashlib.md5(password.encode("utf-8")).hexdigest()


# --------------------------------------------------------------------------
# AES-128-CBC（纯 Python，等价于社区前端 CryptoJS 的 AES.encrypt）
#
# 打包产物里的嵌入式 Python 只带了 maafw / maaagentbinary 及其少量依赖，没有
# pycryptodome，所以这里用纯 Python 实现，避免额外引入第三方库。密钥与 IV 与
# 社区前端一致，均为固定常量 a86a86^oH$04r6A1。
# --------------------------------------------------------------------------

AES_KEY = b"a86a86^oH$04r6A1"

_SBOX = (
    0x63, 0x7C, 0x77, 0x7B, 0xF2, 0x6B, 0x6F, 0xC5, 0x30, 0x01, 0x67, 0x2B, 0xFE, 0xD7, 0xAB, 0x76,
    0xCA, 0x82, 0xC9, 0x7D, 0xFA, 0x59, 0x47, 0xF0, 0xAD, 0xD4, 0xA2, 0xAF, 0x9C, 0xA4, 0x72, 0xC0,
    0xB7, 0xFD, 0x93, 0x26, 0x36, 0x3F, 0xF7, 0xCC, 0x34, 0xA5, 0xE5, 0xF1, 0x71, 0xD8, 0x31, 0x15,
    0x04, 0xC7, 0x23, 0xC3, 0x18, 0x96, 0x05, 0x9A, 0x07, 0x12, 0x80, 0xE2, 0xEB, 0x27, 0xB2, 0x75,
    0x09, 0x83, 0x2C, 0x1A, 0x1B, 0x6E, 0x5A, 0xA0, 0x52, 0x3B, 0xD6, 0xB3, 0x29, 0xE3, 0x2F, 0x84,
    0x53, 0xD1, 0x00, 0xED, 0x20, 0xFC, 0xB1, 0x5B, 0x6A, 0xCB, 0xBE, 0x39, 0x4A, 0x4C, 0x58, 0xCF,
    0xD0, 0xEF, 0xAA, 0xFB, 0x43, 0x4D, 0x33, 0x85, 0x45, 0xF9, 0x02, 0x7F, 0x50, 0x3C, 0x9F, 0xA8,
    0x51, 0xA3, 0x40, 0x8F, 0x92, 0x9D, 0x38, 0xF5, 0xBC, 0xB6, 0xDA, 0x21, 0x10, 0xFF, 0xF3, 0xD2,
    0xCD, 0x0C, 0x13, 0xEC, 0x5F, 0x97, 0x44, 0x17, 0xC4, 0xA7, 0x7E, 0x3D, 0x64, 0x5D, 0x19, 0x73,
    0x60, 0x81, 0x4F, 0xDC, 0x22, 0x2A, 0x90, 0x88, 0x46, 0xEE, 0xB8, 0x14, 0xDE, 0x5E, 0x0B, 0xDB,
    0xE0, 0x32, 0x3A, 0x0A, 0x49, 0x06, 0x24, 0x5C, 0xC2, 0xD3, 0xAC, 0x62, 0x91, 0x95, 0xE4, 0x79,
    0xE7, 0xC8, 0x37, 0x6D, 0x8D, 0xD5, 0x4E, 0xA9, 0x6C, 0x56, 0xF4, 0xEA, 0x65, 0x7A, 0xAE, 0x08,
    0xBA, 0x78, 0x25, 0x2E, 0x1C, 0xA6, 0xB4, 0xC6, 0xE8, 0xDD, 0x74, 0x1F, 0x4B, 0xBD, 0x8B, 0x8A,
    0x70, 0x3E, 0xB5, 0x66, 0x48, 0x03, 0xF6, 0x0E, 0x61, 0x35, 0x57, 0xB9, 0x86, 0xC1, 0x1D, 0x9E,
    0xE1, 0xF8, 0x98, 0x11, 0x69, 0xD9, 0x8E, 0x94, 0x9B, 0x1E, 0x87, 0xE9, 0xCE, 0x55, 0x28, 0xDF,
    0x8C, 0xA1, 0x89, 0x0D, 0xBF, 0xE6, 0x42, 0x68, 0x41, 0x99, 0x2D, 0x0F, 0xB0, 0x54, 0xBB, 0x16,
)

_RCON = (0x01, 0x02, 0x04, 0x08, 0x10, 0x20, 0x40, 0x80, 0x1B, 0x36)


def _xtime(value: int) -> int:
    value <<= 1
    if value & 0x100:
        value ^= 0x11B
    return value & 0xFF


def _gf_mult(a: int, b: int) -> int:
    """GF(2^8) 上的乘法，用于 MixColumns。"""
    result = 0
    while b:
        if b & 1:
            result ^= a
        a = _xtime(a)
        b >>= 1
    return result


def _expand_key(key: bytes) -> list:
    """AES-128 密钥扩展，返回 44 个 4 字节的轮密钥字。"""
    words = [list(key[i:i + 4]) for i in range(0, 16, 4)]
    for i in range(4, 44):
        temp = list(words[i - 1])
        if i % 4 == 0:
            temp = [temp[1], temp[2], temp[3], temp[0]]
            temp = [_SBOX[b] for b in temp]
            temp[0] ^= _RCON[i // 4 - 1]
        words.append([words[i - 4][j] ^ temp[j] for j in range(4)])
    return words


def _add_round_key(state: list, round_words: list) -> None:
    for col in range(4):
        for row in range(4):
            state[row][col] ^= round_words[col][row]


def _sub_bytes(state: list) -> None:
    for row in range(4):
        for col in range(4):
            state[row][col] = _SBOX[state[row][col]]


def _shift_rows(state: list) -> None:
    state[1] = [state[1][1], state[1][2], state[1][3], state[1][0]]
    state[2] = [state[2][2], state[2][3], state[2][0], state[2][1]]
    state[3] = [state[3][3], state[3][0], state[3][1], state[3][2]]


def _mix_columns(state: list) -> None:
    for col in range(4):
        a0, a1, a2, a3 = state[0][col], state[1][col], state[2][col], state[3][col]
        state[0][col] = _gf_mult(a0, 2) ^ _gf_mult(a1, 3) ^ a2 ^ a3
        state[1][col] = a0 ^ _gf_mult(a1, 2) ^ _gf_mult(a2, 3) ^ a3
        state[2][col] = a0 ^ a1 ^ _gf_mult(a2, 2) ^ _gf_mult(a3, 3)
        state[3][col] = _gf_mult(a0, 3) ^ a1 ^ a2 ^ _gf_mult(a3, 2)


def _encrypt_block(block: bytes, round_keys: list) -> bytes:
    """加密单个 16 字节分组。state 采用列主序的 4x4 矩阵。"""
    state = [[block[row + 4 * col] for col in range(4)] for row in range(4)]
    _add_round_key(state, round_keys[0:4])
    for round_i in range(1, 10):
        _sub_bytes(state)
        _shift_rows(state)
        _mix_columns(state)
        _add_round_key(state, round_keys[4 * round_i:4 * round_i + 4])
    _sub_bytes(state)
    _shift_rows(state)
    _add_round_key(state, round_keys[40:44])
    out = bytearray(16)
    for row in range(4):
        for col in range(4):
            out[row + 4 * col] = state[row][col]
    return bytes(out)


def _pkcs7_pad(data: bytes, block_size: int = 16) -> bytes:
    pad_len = block_size - (len(data) % block_size)
    return data + bytes([pad_len] * pad_len)


def _aes_cbc_encrypt(key: bytes, iv: bytes, plaintext: bytes) -> bytes:
    round_keys = _expand_key(key)
    out = bytearray()
    prev = iv
    for i in range(0, len(plaintext), 16):
        block = plaintext[i:i + 16]
        mixed = bytes(a ^ b for a, b in zip(block, prev))
        prev = _encrypt_block(mixed, round_keys)
        out += prev
    return bytes(out)


def aes_encrypt(plaintext: str) -> str:
    """等价于社区前端 go() 的 AES-128-CBC 加密。

    密钥与 IV 相同，PKCS7 填充，输出为 base64url（+ -> -，/ -> _，去掉 =）。
    """
    padded = _pkcs7_pad(plaintext.encode("utf-8"))
    ciphertext = _aes_cbc_encrypt(AES_KEY, AES_KEY, padded)
    encoded = base64.b64encode(ciphertext).decode("ascii")
    return encoded.replace("+", "-").replace("/", "_").rstrip("=")


PHONE_PATTERN = re.compile(r"^1[3456789]\d{9}$")
EMAIL_PATTERN = re.compile(
    r"^[a-z0-9A-Z]+[- | a-z0-9A-Z . _]+@([a-z0-9A-Z]+(-[a-z0-9A-Z]+)?\.)+[a-z]{2,}$"
)


def detect_source(account: str) -> str:
    """按账号格式识别登录类型，与社区前端 mobileTest / emailTest 一致。"""
    if PHONE_PATTERN.match(account):
        return "phone"
    if EMAIL_PATTERN.match(account):
        return "mail"
    raise ValueError(
        "账号格式无法识别. account_name 应为手机号或邮箱. 请检查 `config/secret.json`."
    )


def encrypt_account(account: str) -> str:
    """账号明文 -> AES-CBC 密文（base64url）。"""
    return aes_encrypt(account)


def encrypt_password(password: str) -> str:
    """密码明文 -> 小写十六进制 MD5 -> AES-CBC 密文（base64url）。"""
    return aes_encrypt(md5_hashed_password(password))


def strip_json_comments(text: str) -> str:
    """去掉 JSON 里的 ``//`` 与 ``/* */`` 注释，字符串内部的不动。

    C# 读取 secret.json 时用了 JsonCommentHandling.Skip，为了让带注释的历史
    文件继续可用，这里做等价处理。
    """
    out = []
    index = 0
    length = len(text)
    in_string = False

    while index < length:
        char = text[index]

        if in_string:
            out.append(char)
            if char == "\\" and index + 1 < length:
                out.append(text[index + 1])
                index += 2
                continue
            if char == '"':
                in_string = False
            index += 1
            continue

        if char == '"':
            in_string = True
            out.append(char)
            index += 1
            continue

        if char == "/" and index + 1 < length:
            following = text[index + 1]
            if following == "/":
                while index < length and text[index] not in "\r\n":
                    index += 1
                continue
            if following == "*":
                index += 2
                while index + 1 < length and not (text[index] == "*" and text[index + 1] == "/"):
                    index += 1
                index += 2
                continue

        out.append(char)
        index += 1

    return "".join(out)


def ensure_secret_file(path: Path) -> None:
    """首次运行时按模板生成 secret.json，与 C# 一致。"""
    if path.exists():
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(SECRET_TEMPLATE, ensure_ascii=False, indent=4),
        encoding="utf-8",
    )
    utils.log(LOG, f"已生成配置模板: {path}")


def load_payload(path: Path) -> dict:
    """读取并校验 secret.json（账号与密码均为明文）。"""
    text = path.read_text(encoding="utf-8")
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        # 兜底：兼容带注释的历史文件
        payload = json.loads(strip_json_comments(text))

    if payload is None:
        raise ValueError("反序列化结果为 null")

    account = (payload.get("account_name") or "").strip()
    password = payload.get("passwd") or ""
    if not account:
        raise ValueError(
            "account_name 字段不能为空. 请检查 `config/secret.json` 内的 account_name 字段是否正确设置"
        )
    if not password:
        raise ValueError(
            "passwd 字段不能为空. 请检查 `config/secret.json` 内的 passwd 字段是否正确设置"
        )

    # source 可省略，脚本会按账号格式自动识别；若填写则校验其取值。
    source = payload.get("source")
    if source is not None and source not in ("mail", "phone"):
        raise ValueError(
            "source 字段值无效. 请检查 `config/secret.json` 中 source 字段只能为 `mail` 或 `phone`."
        )
    return payload


def build_login_payload(payload: dict) -> dict:
    """把明文账号密码转成登录接口需要的密文 payload。"""
    account = (payload.get("account_name") or "").strip()
    password = payload.get("passwd") or ""
    source = payload.get("source") or detect_source(account)
    return {
        "account_name": encrypt_account(account),
        "passwd": encrypt_password(password),
        "source": source,
    }


# --------------------------------------------------------------------------
# 自定义动作
# --------------------------------------------------------------------------


@AgentServer.custom_action("CommunityDailyAction")
class CommunityDailyAction(CustomAction):
    """pipeline 节点 CommunityDailyHelper 对应的自定义动作。"""

    def run(self, context: Context, argv: CustomAction.RunArg) -> bool:
        try:
            path = secret_path()
            ensure_secret_file(path)
            payload = load_payload(path)

            # 用户填写的是明文，这里按社区现行规则加密后再请求登录
            execute_daily_task(build_login_payload(payload))

            utils.log(LOG, "每日操作完成")
            return True
        except Exception as exc:
            utils.log(LOG, f"每日操作失败: {exc}")
            return False