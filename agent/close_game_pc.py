import common.pi_common as utils
import common.game_process_utils as proc_utils
from maa.agent.agent_server import AgentServer
from maa.custom_action import CustomAction

NODE_NAME = "CloseGamePC"
LOG = proc_utils.LOG_CLOSE


def _attach(context) -> dict:
    """读取 `CloseGamePC` 节点的 attach。"""
    data = context.get_node_data(NODE_NAME) or {}
    attach = data.get("attach")
    return attach if isinstance(attach, dict) else {}


def _is_enabled(value) -> bool:
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() in ("yes", "y", "true", "1")


def _apply_game_setting(context) -> bool:
    attach = _attach(context)
    if not _is_enabled(attach.get("ApplyGameSetting")):
        utils.log(LOG, "post-close game setting disabled")
        return True

    server = str(attach.get("Server") or "").strip()
    if not server:
        utils.log(LOG, "Server is missing in CloseGamePC.attach")
        return False
    resolution = attach.get("Resolution")
    if resolution is None:
        utils.log(LOG, "Resolution is missing in CloseGamePC.attach")
        return False

    done = proc_utils.set_resolution_value(resolution, server=server)
    if not done:
        utils.log(LOG, f"post-close resolution failed: server={server!r}, resolution={resolution!r}")
    return done


@AgentServer.custom_action("close_game_pc")
class CloseGamePc(CustomAction):
    """结束 GF2_Exilium.exe 及其子进程，并在游戏关闭后设置游戏"""

    def run(self, context, argv) -> bool:
        if not proc_utils.close_game():
            utils.log(LOG, "close game failed")
            return False
        return _apply_game_setting(context)
