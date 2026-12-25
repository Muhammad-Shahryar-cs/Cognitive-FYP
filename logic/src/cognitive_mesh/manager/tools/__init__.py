"""Tools the agent team can call, grouped by the agent that owns them (TEAM_TOOLS).

Reads run immediately and change nothing. Propose tools add a validated change to
`ManagerContext.plan` and never execute it. Every agent also gets reply_to_user, and its
handoffs to teammates (manager/agent.py). Register a new tool under the agent that owns it.
"""

from collections.abc import Sequence

from agents import FunctionTool

from cognitive_mesh.manager.tools import ads, read
from cognitive_mesh.manager.tools.delegate import (
    DELEGATE_TOOLS,
    remember_fact,
    start_linkedin_writer,
)
from cognitive_mesh.manager.tools.draft import DRAFT_TOOLS, save_draft
from cognitive_mesh.manager.tools.propose import (
    PROPOSE_TOOLS,
    propose_calendar_event,
    propose_new_spreadsheet,
    propose_sheet_rows,
)
from cognitive_mesh.manager.tools.propose_crm import CRM_TOOLS
from cognitive_mesh.manager.tools.propose_email import EMAIL_TOOLS
from cognitive_mesh.manager.tools.propose_notion import NOTION_TOOLS
from cognitive_mesh.manager.tools.propose_social import SOCIAL_TOOLS
from cognitive_mesh.manager.tools.read import READ_TOOLS
from cognitive_mesh.manager.tools.reply import REPLY_TOOL_NAME, reply_to_user

TEAM_TOOLS: dict[str, Sequence[FunctionTool]] = {
    "manager": (read.recall_memory, remember_fact),
    "inbox": (read.read_emails, *EMAIL_TOOLS),
    "calendar": (read.read_calendar, read.find_free_time, propose_calendar_event),
    "sheets": (
        read.list_spreadsheets, read.read_spreadsheet, propose_sheet_rows, propose_new_spreadsheet,
    ),
    "crm": (read.find_crm_contact, *CRM_TOOLS),
    "notion": (read.find_notion_pages, read.read_notion_page, *NOTION_TOOLS),
    "writer": (save_draft, start_linkedin_writer, read.recall_memory),
    "publisher": SOCIAL_TOOLS,
    "ad_designer": (ads.save_ad,),
    "campaign_planner": (ads.read_ad_accounts, ads.find_ad_audience, ads.save_campaign_plan),
    "ads_operator": (ads.build_campaign, ads.list_ad_campaigns, ads.propose_campaign_change),
    "ads_analyst": (ads.read_ad_results, ads.list_ad_campaigns),
}

# Every tool once, for checks that look at the whole set.
MANAGER_TOOLS: tuple[FunctionTool, ...] = (
    *READ_TOOLS,
    *PROPOSE_TOOLS,
    *EMAIL_TOOLS,
    *CRM_TOOLS,
    *NOTION_TOOLS,
    *SOCIAL_TOOLS,
    *DELEGATE_TOOLS,
    *DRAFT_TOOLS,
    *ads.ADS_TOOLS,
)

__all__ = [
    "MANAGER_TOOLS",
    "PROPOSE_TOOLS",
    "READ_TOOLS",
    "REPLY_TOOL_NAME",
    "TEAM_TOOLS",
    "reply_to_user",
]
