"""通用「清空节点命中计数」动作。

注册节点：`clear_hit_count`（动作）。

`max_hit` 是任务级的计数：闸门命中过一次后，会被所有引用它的 `next` 列表跳过。
队列/轮次类流程换下一个候选再走同一批闸门时，先要把它们重新打开——把这个能力
暴露成独立的动作节点，节点名留在管线 JSON 里，agent 不需要认识具体流程。

参数（`custom_action_param`）：

    nodes   必填，节点名列表；逐个调用 `context.clear_hit_count`。

清不掉的节点名只记日志、不失败：引擎对不存在的节点返回 false，流程应当继续。
通常挂在队列 pop 命中后的动作里，保证每换一项清一次。
"""

import common.pi_common as utils
from maa.agent.agent_server import AgentServer
from maa.custom_action import CustomAction

LOG = "ClearHitCount"


def clear_nodes(context, names):
    """清掉 `names` 里每个节点的命中计数，返回清不掉的名字。

    管线节点和 agent 侧流程（自动模式的每轮闸门清零）用的是同一个能力，
    失败只记日志、不打断：引擎对不存在的节点返回 false，流程应当继续。
    """
    failed = [name for name in (names or []) if not context.clear_hit_count(name)]
    if failed:
        utils.log(LOG, f"clear_hit_count failed for {failed}")
    return failed


@AgentServer.custom_action("clear_hit_count")
class ClearHitCount(CustomAction):
    """清掉闸门的命中计数，让 [JumpBack] 子链能对下一项再走一遍。"""

    def run(self, context, argv):
        params = utils.load_param(argv.custom_action_param)
        clear_nodes(context, params.get("nodes"))
        return True
