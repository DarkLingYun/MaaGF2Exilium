"""
由 interface.json 的 pretask 以
    python/python.exe -u ./agent/start_game_pc.py "{单行JSON(英文键)}"调用。
    退出码：0 成功，1 失败，2 参数无法解析。
pretask 运行先于 MAA 管线
"""
import json
import sys
from pathlib import Path
from typing import Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import game_process_utils as proc_utils  # noqa: E402
from common import pi_common as utils   # noqa: E402


LOG = proc_utils.LOG_START
SUPPORTED_SERVER = "cn_official"


def parse_options(args: list[str]) -> Optional[dict]:
    if not args:
        return {}
    try:
        data = json.loads(args[-1])
    except (IndexError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def main() -> int:
    options = parse_options(sys.argv[1:])
    if options is None:
        utils.log(LOG, f"args is not valid JSON: {sys.argv[1:]!r}")
        return 2

    server = str(options.get("StartGamePCServer") or SUPPORTED_SERVER)
    if server != SUPPORTED_SERVER:
        utils.log(LOG, f"server {server!r} is not supported yet; "
                       f"only {SUPPORTED_SERVER} is supported. Abort launch.")
        return 1

    exe_opt = options.get("StartGamePCPath") or {}
    game_exe = str(exe_opt.get("GameExe") or "").strip()
    enable_settings = str(options.get("StartGamePCGameSetting") or "No").lower() in ("yes", "y", "true")
    resolution = str(options.get("StartGamePCResolution") or "1280x720").strip()

    # 判断游戏是否已经运行
    running = proc_utils.find_game_pids()
    if running:
        utils.log(LOG, f"game already running (pids={running}); "
                             "skip pre-launch resolution and launch")
        return 0

    # 检测游戏路径
    exe_path = proc_utils.resolve_game_exe(game_exe)
    if exe_path is None:
        utils.log(LOG, f"game exe not found or invalid: {game_exe or '(empty)'}")
        return 1

    if enable_settings:
        if not proc_utils.set_resolution_value(resolution, server="cn"):
            utils.log(LOG, "pre-launch resolution failed, abort launch")
            return 1
    else:
        utils.log(LOG, "pre-launch resolution disabled by option")

    if not proc_utils.start_game_pc(exe_path):
        return 1
    utils.log(LOG, "pretask done")
    return 0


if __name__ == "__main__":
    sys.exit(main())
