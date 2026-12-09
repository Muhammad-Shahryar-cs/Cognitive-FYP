"""Propose tools: prepare one exact change for the user's approval. They never execute it.

Each tool reuses the app's existing `prepare_change` service (target lookup, conflict checks,
payload builders), checks provenance, and adds the result to `ManagerContext.plan`. The whole
plan becomes ONE approval card when the turn ends (manager/runs.py).

Phase 2 covers Google Calendar and Google Sheets. Phase 3 adds the other apps here.
"""

import re

from agents import FunctionTool, RunContextWrapper, function_tool

from cognitive_mesh.integrations import google_calendar as gcal
from cognitive_mesh.integrations import google_sheets as gs
from cognitive_mesh.integrations.gateway import IntegrationUnavailableError, ToolExecutionError
from cognitive_mesh.manager.context import ManagerContext
from cognitive_mesh.manager.plan import ProposalError
from cognitive_mesh.manager.provenance import UngroundedValueError
from cognitive_mesh.manager.tools.common import not_connected, queued
from cognitive_mesh.services import calendar_actions, sheet_actions
from cognitive_mesh.workflows.calendar_commands import CalendarCommand
from cognitive_mesh.workflows.sheet_commands import SheetCommand

Ctx = RunContextWrapper[ManagerContext]
_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_CLOCK = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
MAX_TITLE_CHARS = 120
MAX_ROWS = 50
MAX_COLUMNS = 26


@function_tool
async def propose_calendar_event(
    ctx: Ctx, title: str, date: str, all_day: bool, start_time: str, end_time: str
) -> str:
    """Prepare a new event on the user's Google Calendar for approval. Nothing is created until
    the user approves.

    Args:
        title: A short title, e.g. "Vacation" or "Project deadline", with spelling corrected.
        date: The day as YYYY-MM-DD. Work it out from the user's words and today's date. If
            the month or day is unclear, ask the user instead of guessing.
        all_day: true for a whole day such as a vacation, holiday or deadline with no time.
        start_time: 24-hour HH:MM, or empty when all_day is true.
        end_time: 24-hour HH:MM, or empty for a one-hour event.
    """
    context = ctx.context
    if not context.is_connected(gcal.TOOLKIT):
        return not_connected("Google Calendar")
    clean_title = " ".join(title.split())[:MAX_TITLE_CHARS]
    if not clean_title:
        return "Give the event a short title."
    if not _ISO_DATE.match(date.strip()):
        return "date must be YYYY-MM-DD."
    start, end = start_time.strip(), end_time.strip()
    if not all_day and not _CLOCK.match(start):
        return "start_time must be HH:MM (24-hour) for an event that is not all day."
    if end and not _CLOCK.match(end):
        return "end_time must be HH:MM (24-hour) or empty."
    command = CalendarCommand(
        kind="create",
        title=clean_title,
        date_text=date.strip(),
        start=None if all_day else start,
        end=None if all_day else (end or None),
        all_day=all_day,
    )
    try:
        prepared = await calendar_actions.prepare_change(context.gateway, context.user_id, command)
        step = context.plan.add(
            action_type=prepared.action_type,
            payload=prepared.payload,
            summary=prepared.text,
            evidence=(("date", "worked out by the Manager; shown for approval"),),
        )
    except calendar_actions.CalendarStop as exc:
        return f"Not prepared: {exc.message}"
    except ProposalError as exc:
        return f"Not prepared: {exc}"
    except (IntegrationUnavailableError, ToolExecutionError):
        return "Google Calendar is unavailable right now. Nothing was prepared."
    return queued(step.key, step.summary)


def _grounded_rows(context: ManagerContext, rows: list[list[str]]) -> tuple[str, ...]:
    """Every non-empty data cell must come from the user's words, a read in this turn or
    memory. A new sheet's header row is labels, not data, and is shown on the card."""
    labels: dict[str, None] = {}
    for row in rows:
        for cell in row:
            if cell.strip():
                labels[context.provenance.require("cell", cell).label] = None
    return tuple(labels)


def _check_shape(rows: list[list[str]]) -> str | None:
    if not rows or not any(cell.strip() for row in rows for cell in row):
        return "rows must contain at least one value."
    if len(rows) > MAX_ROWS or any(len(row) > MAX_COLUMNS for row in rows):
        return f"At most {MAX_ROWS} rows and {MAX_COLUMNS} columns."
    return None


async def _propose_sheet(
    ctx: Ctx, command: SheetCommand, rows: list[list[str]], *, header: bool = False
) -> str:
    context = ctx.context
    if not context.is_connected(gs.TOOLKIT):
        return not_connected("Google Sheets")
    if problem := _check_shape(rows):
        return problem
    try:
        sources = _grounded_rows(context, rows[1:] if header else rows)
        prepared = await sheet_actions.prepare_change(
            context.gateway, context.user_id, command, context.active.sheet
        )
        step = context.plan.add(
            action_type=prepared.action_type,
            payload=prepared.payload,
            summary=prepared.text,
            evidence=tuple(("rows", label) for label in sources),
        )
    except UngroundedValueError as exc:
        return f"Not prepared: {exc}"
    except sheet_actions.SheetStop as exc:
        return f"Not prepared: {exc.message}"
    except ProposalError as exc:
        return f"Not prepared: {exc}"
    except (IntegrationUnavailableError, ToolExecutionError):
        return "Google Sheets is unavailable right now. Nothing was prepared."
    return queued(step.key, step.summary)


@function_tool
async def propose_sheet_rows(
    ctx: Ctx, spreadsheet: str, tab: str, rows: list[list[str]]
) -> str:
    """Prepare rows to add at the end of an existing Google Sheets spreadsheet, for approval.

    Args:
        spreadsheet: The spreadsheet's exact name (see list_spreadsheets). Empty means the
            active sheet in this chat.
        tab: The tab name, or empty when it has one tab.
        rows: The rows to add, each a list of cell values. Copy every value exactly from the
            user's words or a read result (an email's sender, subject, date). Do not rephrase.
    """
    name = spreadsheet.strip()
    command = SheetCommand(
        kind="append",
        name=name or None,
        use_last=not name,
        tab=tab.strip() or None,
        rows=tuple(tuple(row) for row in rows),
    )
    return await _propose_sheet(ctx, command, rows)


@function_tool
async def propose_new_spreadsheet(ctx: Ctx, name: str, rows: list[list[str]]) -> str:
    """Prepare a new Google Sheets spreadsheet with starting rows, for approval. Use it only
    when the user wants a new sheet or has none to use.

    Args:
        name: The new spreadsheet's name.
        rows: A header row first (column names), then data rows. Copy data values exactly
            from the user's words or a read result.
    """
    clean = " ".join(name.split())[:100]
    if not clean:
        return "Give the new spreadsheet a name."
    command = SheetCommand(kind="create", name=clean, rows=tuple(tuple(row) for row in rows))
    return await _propose_sheet(ctx, command, rows, header=True)


PROPOSE_TOOLS: tuple[FunctionTool, ...] = (
    propose_calendar_event,
    propose_sheet_rows,
    propose_new_spreadsheet,
)
