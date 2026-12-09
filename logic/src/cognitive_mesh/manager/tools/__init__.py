"""Tools the Manager can call. Reads run immediately and change nothing.

Propose tools (`propose.py`) add a validated change to `ManagerContext.plan` and never
execute it. Register new tools in `MANAGER_TOOLS`.
"""

from agents import FunctionTool

from cognitive_mesh.manager.tools.delegate import DELEGATE_TOOLS
from cognitive_mesh.manager.tools.propose import PROPOSE_TOOLS
from cognitive_mesh.manager.tools.propose_crm import CRM_TOOLS
from cognitive_mesh.manager.tools.propose_email import EMAIL_TOOLS
from cognitive_mesh.manager.tools.propose_notion import NOTION_TOOLS
from cognitive_mesh.manager.tools.propose_social import SOCIAL_TOOLS
from cognitive_mesh.manager.tools.read import READ_TOOLS
from cognitive_mesh.manager.tools.reply import REPLY_TOOL_NAME, reply_to_user

MANAGER_TOOLS: tuple[FunctionTool, ...] = (
    *READ_TOOLS,
    *PROPOSE_TOOLS,
    *EMAIL_TOOLS,
    *CRM_TOOLS,
    *NOTION_TOOLS,
    *SOCIAL_TOOLS,
    *DELEGATE_TOOLS,
)

__all__ = ["MANAGER_TOOLS", "PROPOSE_TOOLS", "READ_TOOLS", "REPLY_TOOL_NAME", "reply_to_user"]
