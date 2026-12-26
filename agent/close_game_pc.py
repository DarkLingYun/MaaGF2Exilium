import common.pi_common as utils
import common.game_process_utils as proc_utils
from maa.agent.agent_server import AgentServer
from maa.custom_action import CustomAction


@AgentServer.custom_action("set_resolution")
class SetResolutionValue(CustomAction):
    def run(self, context, argv) -> bool:
        params = utils.load_param(argv.custom_action_param)
        mode = params.get("mode")
        if mode is None:
            utils.log(proc_utils.LOG_SET, "set resolution failed, mode value is None")
            return False
        mode = int(mode)
        done = proc_utils.set_resolution_mode(mode)
        if not done:
            utils.log("SetResolutionValue", f"set resolution failed: mode={mode!r}")
        return done


@AgentServer.custom_action("close_game_pc")
class CloseGamePc(CustomAction):
    """结束 GF2_Exilium.exe 及其子进程并确认完全退出。"""

    def run(self, context, argv) -> bool:
        done = proc_utils.close_game()
        if not done:
            utils.log(proc_utils.LOG_CLOSE, "close game failed")
        return done
