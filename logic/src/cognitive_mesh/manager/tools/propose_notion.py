"""Notion propose tools: create a page or add to one, for approval only.

Notion is the user's private workspace, so the Manager may write the content (for example a
summary of an email it read). The approval card shows the exact text before anything is saved.
"""

from agents import FunctionTool, RunContextWrapper, function_tool

from cognitive_mesh.integrations import notion
from cognitive_mesh.integrations.gateway import IntegrationUnavailableError, ToolExecutionError
from cognitive_mesh.manager.context import ManagerContext
from cognitive_mesh.manager.plan import ProposalError
from cognitive_mesh.manager.tools.common import not_connected, not_prepared, queued
from cognitive_mesh.services import notion_actions
from cognitive_mesh.workflows.notion_commands import NotionCommand

Ctx = RunContextWrapper[ManagerContext]
MAX_BODY_CHARS = 2000


async def _propose(context: ManagerContext, command: NotionCommand, summary: str) -> str:
    if not context.is_connected(notion.TOOLKIT):
        return not_connected("Notion")
    try:
        prepared = await notion_actions.prepare_change(context.gateway, context.user_id, command)
        step = context.plan.add(
            action_type=prepared.action_type, payload=prepared.payload, summary=summary
        )
    except notion_actions.NotionStop as exc:
        return not_prepared(exc.message)
    except (ProposalError, ValueError) as exc:
        return not_prepared(str(exc))
    except (IntegrationUnavailableError, ToolExecutionError):
        return "Notion is unavailable right now. Nothing was prepared."
    return queued(step.key, step.summary)


@function_tool
async def propose_notion_page(ctx: Ctx, parent: str, title: str, body: str) -> str:
    """Prepare a new Notion page under an existing page, for approval.

    Args:
        parent: The title of the existing page to put it under (see find_notion_pages).
        title: The new page's title.
        body: The page content in plain text or simple Markdown. Never invent facts.
    """
    text, name, under = body.strip()[:MAX_BODY_CHARS], " ".join(title.split()), parent.strip()
    if not (text and name and under):
        return not_prepared("parent, title and body are all needed.")
    command = NotionCommand(kind="create", parent=under, title=name, body=text)
    return await _propose(ctx.context, command, f"Create Notion page {name} under {under}")


@function_tool
async def propose_notion_append(ctx: Ctx, page: str, body: str) -> str:
    """Prepare adding content to the end of an existing Notion page, for approval.

    Args:
        page: The page title (see find_notion_pages).
        body: The content to add, in plain text or simple Markdown. Never invent facts.
    """
    text, target = body.strip()[:MAX_BODY_CHARS], page.strip()
    if not (text and target):
        return not_prepared("page and body are both needed.")
    command = NotionCommand(kind="append", page=target, body=text)
    return await _propose(ctx.context, command, f"Add to Notion page {target}")


NOTION_TOOLS: tuple[FunctionTool, ...] = (propose_notion_page, propose_notion_append)
