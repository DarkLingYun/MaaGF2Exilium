"""游戏进程管理与设置修改"""
import json
import winreg
import subprocess

from pathlib import Path
from typing import Optional

import psutil

from common import pi_common as utils

EXE_NAME = "GF2_Exilium.exe"
REGISTRY_KEY_CN = r"SOFTWARE\SunBorn\少女前线2：追放"
REGISTRY_KEY_Global = r"SOFTWARE\SunBorn\EXILIUM"

# Unity PlayerPrefs 值名为「键名_h + djb2-xor(键名)」，哈希只取决于键名，各机器一致。
VALUE_NAMES = {
    "ResolutionValue": "facilitySetting_eResolutionValue_h590125033",
}

# 各区服的注册表设置：
#   registry_key:       注册表路径（HKCU 下）
#   resolution_values:  分辨率选项名 -> 注册表 DWORD 值（国际服尚未实测，暂与国服相同）
SERVER_SETTINGS = {
    "cn": {
        "registry_key": REGISTRY_KEY_CN,
        "resolution_values": {
            "fullscreen": 0,
            "maximized": 1,
            "1680x1050": 2,
            "1600x900": 3,
            "1366x768": 4,
            "1280x1024": 5,
            "1280x720": 6,
            "1024x768": 7,
            "800x600": 8,
        },
    },
    "global": {
        "registry_key": REGISTRY_KEY_Global,
        "resolution_values": {
            "fullscreen": 0,
            "maximized": 1,
            "1680x1050": 2,
            "1600x900": 3,
            "1366x768": 4,
            "1280x1024": 5,
            "1280x720": 6,
            "1024x768": 7,
            "800x600": 8,
        },
    },
}


STARTUP_TIMEOUT = 3.0
CLOSE_TIMEOUT = 10.0
CLOSE_ATTEMPTS = 2

LOG_SET = 'SetGamePC'
LOG_START = 'StartGamePC'
LOG_CLOSE = 'CloseGamePC'


# ---- 未启用（用于生成 VALUE_NAME） ----
def djb2_xor_hash(name: str) -> int:
    """使用 Unity 常用的 djb2-xor 哈希来计算注册表后缀哈希值"""
    hash_value = 5381
    for char in name:
        hash_value = (hash_value * 33 ^ ord(char)) & 0xFFFFFFFF
    return hash_value

# ---- 未启用（如果哈希计算方式更改，就要更新这个函数，不如去维护一个VALUE_NAMES字典） ----
def get_value_name(setting_name: str) -> str:
    """自动产生注册表 VALUE_NAME"""
    return setting_name + f'_h{djb2_xor_hash(setting_name)}'

# ---- 未启用（不知道 app.info 拿到的信息和注册表有没有必然关联， 先使用硬编码） ----
def get_registry_path(game_exe_path: str | Path) -> Optional[str]:
    """根据游戏路径自动判断注册表位置"""
    try:
        exe = Path(game_exe_path)
        if not exe.is_file() or exe.name.lower() != EXE_NAME.lower():
            return None
        info = exe.parent / "GF2_Exilium_Data" / "app.info"
        names = tuple(line.strip() for line in info.read_text(encoding="utf-8-sig").splitlines())
    except (OSError, UnicodeError, TypeError):
        return None

    if len(names) == 2:
        return f"SOFTWARE\\{names[0]}\\{names[1]}"
    return None


def resolve_server_setting(server: str) -> Optional[dict]:
    """按区服返回注册表设置；未知区服返回 None。"""
    return SERVER_SETTINGS.get(str(server or "").strip().lower())


def set_resolution_value(resolution: str = "1280x720", server: str = "cn") -> bool:
    """通过注册表设置 Windows 端游戏分辨率。
    resolution: 分辨率选项.
    server: 服务器类型"""
    setting = resolve_server_setting(server)
    if setting is None:
        utils.log(LOG_SET, f'unknown server for registry setting: {server!r}')
        return False
    resolution_name = str(resolution or "").strip().lower()
    value = setting["resolution_values"].get(resolution_name)
    if value is None:
        utils.log(LOG_SET, f'unsupported resolution option {resolution!r} for server {server!r}')
        return False
    value_name = VALUE_NAMES["ResolutionValue"]
    registry_key_path = setting["registry_key"]
    try:
        with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                registry_key_path,
                0,
                winreg.KEY_READ | winreg.KEY_WRITE
        ) as key:
            winreg.SetValueEx(key, value_name, 0, winreg.REG_DWORD, value)
            utils.log(LOG_SET,
                      f'Set resolution value to {value_name} ({value}), server={server!r}')
            return True
    except FileNotFoundError:
        utils.log(LOG_SET,
                  f"HKEY_CURRENT_USER\\{registry_key_path} is not exist, please check the registry.")
    except PermissionError:
        utils.log(LOG_SET, 'permission denied, please check the registry.')
    except OSError as error:
        utils.log(LOG_SET, f'Operation failed: {error}.')
    except Exception as e:
        utils.log(LOG_SET, f'Unknown error: {e!r}')
    return False


def find_game_pids() -> list[int]:
    """返回 GF2_Exilium.exe 及其全部子孙进程的 pid，升序列表。"""
    pids = set()
    for proc in psutil.process_iter(["pid", "name"]):
        if (proc.info.get("name") or "").lower() != EXE_NAME.lower():
            continue
        pids.add(proc.pid)
        try:
            pids.update(child.pid for child in proc.children(recursive=True))
        except psutil.Error:
            pass
    return sorted(pids)


def start_game_pc(exe_path: str | Path,
                  timeout: float = STARTUP_TIMEOUT,
                  ) -> bool:
    running = find_game_pids()
    if running:
        utils.log(LOG_START, f"already running, skip launch: pids={running}")
        return True
    try:
        exe_path = Path(exe_path)
        proc = subprocess.Popen(
            [str(exe_path)],
            cwd=str(exe_path.parent),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except FileNotFoundError:
        utils.log(LOG_START, f'GF2_Exilium.exe not found in: {exe_path}')
        return False
    except PermissionError:
        utils.log(LOG_START, f'Permission denied in: {exe_path}')
        return False
    except Exception as e:
        utils.log(LOG_START, f'Launch failed: {e!r}')
        return False

    # 判断进程是否已经启动
    try:
        code = proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        utils.log(LOG_START, f"game launched (pid={proc.pid})")
        return True
    utils.log(LOG_START, f"game exited within {timeout}s, exit code={code}: {exe_path}")
    return False


def close_game() -> bool:
    pids = find_game_pids()
    if not pids:
        utils.log(LOG_CLOSE, f"{EXE_NAME} not running")
        return True
    for attempt in range(1, CLOSE_ATTEMPTS + 1):
        procs = []
        for pid in find_game_pids():
            try:
                procs.append(psutil.Process(pid))
            except psutil.NoSuchProcess:
                continue
        for proc in procs:
            try:
                proc.terminate()
            except psutil.NoSuchProcess:
                continue
            except psutil.AccessDenied:
                utils.log(LOG_CLOSE, f"access denied pid={proc.pid}; run MAA as administrator")
                return False
        _gone, alive = psutil.wait_procs(procs, timeout=CLOSE_TIMEOUT)
        if not alive:
            utils.log(LOG_CLOSE, f"game closed: pids={pids}")
            return True
        utils.log(LOG_CLOSE, f"attempt {attempt}: game still alive "
                        f"{[p.pid for p in alive]}, retrying")
    alive = find_game_pids()
    utils.log(LOG_CLOSE, f"{EXE_NAME} still alive after {CLOSE_ATTEMPTS} attempts: pids={alive}")
    return False



PROJECT_ROOT = Path(__file__).resolve().parents[2]   # agent/common -> 项目根
CONFIG_DIR = PROJECT_ROOT / "config"

def resolve_game_exe(game_exe_path: str,
                     LOG: str = LOG_START,
                     ) -> Optional[Path]:
    """校验所选 exe（必须是 GF2_Exilium.exe）；留空时回退 MXU 已绑定桌面端路径。"""
    exe_path_str = str(game_exe_path or "").strip().strip('"')
    if exe_path_str:
        exe = Path(exe_path_str)
        if exe.is_file() and exe.name.lower() == EXE_NAME.lower():
            return exe
        utils.log(LOG, f"invalid game exe (expect {EXE_NAME}, not launcher): {exe_path_str}")
        return None
    for cfg in sorted(CONFIG_DIR.glob("mxu-*.json")):
        try:
            data = json.loads(cfg.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for inst in data.get("instances", []) or []:
            bound = str((inst.get("savedDevice") or {}).get("connectedProgramPath") or "")
            cand = Path(bound)
            if cand.name.lower() == EXE_NAME.lower() and cand.is_file():
                return cand
    return None