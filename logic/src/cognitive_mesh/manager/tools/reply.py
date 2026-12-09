"""The tool that ends a Manager turn. The run stops when it is called (StopAtTools), which
saves the extra model call a plain final answer would cost."""

from agents import RunContextWrapper, function_tool

from cognitive_mesh.manager.context import ManagerContext, ManagerReply
from cognitive_mesh.manager.state import MAX_OPEN_TASKS, OpenTask

REPLY_TOOL_NAME = "reply_to_user"
MAX_REPLY_CHARS = 4000


@function_tool(name_override=REPLY_TOOL_NAME)
async def reply_to_user(
    ctx: RunContextWrapper[ManagerContext], message: str, open_tasks: list[OpenTask]
) -> str:
    """Send your reply to the user and end your turn. Call it once, alone, as your last step.

    Args:
        message: Your reply in plain language: what you found or prepared, what still needs the
            user, and at most one question.
        open_tasks: Every part of the user's requests that is not finished, including ones from
            earlier turns that are still open (keep their ids). Empty when everything is done.
    """
    text = message.strip()[:MAX_REPLY_CHARS]
    ctx.context.reply = ManagerReply(text, tuple(open_tasks[:MAX_OPEN_TASKS]))
    return text
