"""Live progress of a team turn, so the user sees what the agents are doing while they work.

The SDK calls these hooks as the turn runs. Each becomes one `team.step` audit event for the
task, in plain words:

    {"agent": "Manager", "kind": "thinking", "text": "Understanding your request"}
    {"agent": "Inbox",   "kind": "handoff",  "text": "Read the latest email", "source": "Manager"}
    {"agent": "Inbox",   "kind": "tool",     "text": "Reading your Gmail"}

The command center polls the task's events and shows them as a live checklist. Progress is
best effort: a failure to record a step is logged and never stops the turn. Step text never
contains tool output or email content, only the agents' own briefs and fixed labels.
"""

import logging
from collections.abc import Awaitable, Callable
from typing import Any

from agents import Agent, RunContextWrapper, RunHooks, Tool

from cognitive_mesh.manager.context import ManagerContext

logger = logging.getLogger(__name__)

STEP_EVENT = "team.step"
MAX_STEP_CHARS = 160
ProgressSink = Callable[[str, dict[str, Any]], Awaitable[None]]

TOOL_LABELS = {
    "read_emails": "Reading your Gmail",
    "propose_email": "Writing the email for your approval",
    "propose_forward_email": "Preparing the forward for your approval",
    "propose_trash_email": "Preparing to move the email to trash",
    "read_calendar": "Checking your calendar",
    "find_free_time": "Looking for free time",
    "propose_calendar_event": "Preparing the calendar event for your approval",
    "list_spreadsheets": "Finding your spreadsheets",
    "read_spreadsheet": "Reading the spreadsheet",
    "propose_sheet_rows": "Preparing the new rows for your approval",
    "propose_new_spreadsheet": "Preparing a new spreadsheet for your approval",
    "find_crm_contact": "Searching your CRM",
    "propose_crm_contact": "Preparing the CRM contact for your approval",
    "propose_crm_note": "Preparing the CRM note for your approval",
    "find_notion_pages": "Searching Notion",
    "read_notion_page": "Reading the Notion page",
    "propose_notion_page": "Preparing the Notion page for your approval",
    "propose_notion_append": "Preparing the Notion update for your approval",
    "save_draft": "Saving the draft",
    "start_linkedin_writer": "Starting the research team",
    "propose_social_post": "Preparing the post for your approval",
    "propose_linkedin_post": "Preparing the LinkedIn post for your approval",
    "save_ad": "Saving the ad",
    "read_ad_accounts": "Checking your ad account and daily limit",
    "find_ad_audience": "Searching Meta's audiences",
    "save_campaign_plan": "Saving the campaign plan",
    "build_campaign": "Building the campaign, paused, for your approval",
    "list_ad_campaigns": "Looking at your campaigns",
    "propose_campaign_change": "Preparing the campaign change for your approval",
    "read_ad_results": "Reading your ad results",
    "recall_memory": "Checking saved memory",
    "remember_fact": "Saving that to memory",
    "reply_to_user": "Writing the reply",
}


def _clip(text: str) -> str:
    text = " ".join(text.split())
    return text if len(text) <= MAX_STEP_CHARS else f"{text[: MAX_STEP_CHARS - 1]}…"


class TeamProgress(RunHooks[ManagerContext]):
    def __init__(self, sink: ProgressSink | None) -> None:
        self._sink = sink

    async def _step(self, agent: str, kind: str, text: str, **extra: str) -> None:
        if self._sink is None:
            return
        try:
            await self._sink(
                STEP_EVENT, {"agent": agent, "kind": kind, "text": _clip(text), **extra}
            )
        except Exception:  # progress must never break the turn
            logger.warning("Could not record a team step", exc_info=True)

    async def on_agent_start(self, context: Any, agent: Agent[ManagerContext]) -> None:
        if not context.context.handoffs:  # the first agent: the Manager reads the message
            await self._step(agent.name, "thinking", "Understanding your request")

    async def on_handoff(
        self,
        context: RunContextWrapper[ManagerContext],
        from_agent: Agent[ManagerContext],
        to_agent: Agent[ManagerContext],
    ) -> None:
        brief = context.context.brief
        part = brief.your_part if brief and brief.your_part else f"{to_agent.name} is on it"
        await self._step(to_agent.name, "handoff", part, source=from_agent.name)

    async def on_tool_start(
        self, context: RunContextWrapper[ManagerContext], agent: Agent[ManagerContext], tool: Tool
    ) -> None:
        label = TOOL_LABELS.get(tool.name)
        if label:
            await self._step(agent.name, "tool", label)
