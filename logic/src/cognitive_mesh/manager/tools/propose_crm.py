"""CRM propose tools (HubSpot, Salesforce, Zoho): contacts and notes, for approval only.

Values may come from the user's words or a read in this turn (for example an email's sender),
because the approval card shows them exactly. The CRM service checks for duplicates, finds the
contact and keeps only fields the CRM can store.
"""

from agents import FunctionTool, RunContextWrapper, function_tool

from cognitive_mesh.integrations.crm_providers import PROVIDERS, CrmProvider
from cognitive_mesh.integrations.gateway import IntegrationUnavailableError, ToolExecutionError
from cognitive_mesh.manager.context import ManagerContext
from cognitive_mesh.manager.plan import ProposalError
from cognitive_mesh.manager.provenance import UngroundedValueError
from cognitive_mesh.manager.tools.common import not_prepared, queued
from cognitive_mesh.services import crm_actions
from cognitive_mesh.workflows.crm_commands import CrmCommand

Ctx = RunContextWrapper[ManagerContext]
MAX_NOTE_CHARS = 2000


def _provider(context: ManagerContext, crm: str) -> CrmProvider | str:
    """The CRM to use, or a message for the model when it can't be chosen safely."""
    connected = [slug for slug in PROVIDERS if context.is_connected(slug)]
    slug = crm.strip().lower() or (connected[0] if len(connected) == 1 else "")
    if not connected:
        return "No CRM is connected. The user can connect one on the Connectors page."
    if slug not in PROVIDERS:
        names = ", ".join(PROVIDERS[s].name for s in connected)
        return f"Several CRMs are connected ({names}). Ask the user which one to use."
    if slug not in connected:
        return f"{PROVIDERS[slug].name} is not connected."
    return PROVIDERS[slug]


async def _propose(context: ManagerContext, provider: CrmProvider, command: CrmCommand) -> str:
    try:
        prepared = await crm_actions.prepare_change(
            context.gateway, context.user_id, provider, command
        )
        step = context.plan.add(
            action_type=prepared.action_type, payload=prepared.payload, summary=prepared.text
        )
    except crm_actions.CrmStop as exc:
        return not_prepared(exc.message)
    except (ProposalError, ValueError) as exc:
        return not_prepared(str(exc))
    except (IntegrationUnavailableError, ToolExecutionError):
        return f"{provider.name} is unavailable right now. Nothing was prepared."
    return queued(step.key, step.summary)


@function_tool
async def propose_crm_contact(
    ctx: Ctx,
    crm: str,
    action: str,
    email: str,
    first_name: str,
    last_name: str,
    phone: str,
    company: str,
    job_title: str,
) -> str:
    """Prepare adding or updating a CRM contact, for approval. The contact is found by email.

    Args:
        crm: "hubspot", "salesforce" or "zoho". Empty when only one CRM is connected.
        action: "create" for a new contact, "update" to change an existing one.
        email: The contact's email address, exactly as written by the user or in a read result.
        first_name: Exact value, or empty.
        last_name: Exact value, or empty.
        phone: Exact value, or empty.
        company: Exact value, or empty.
        job_title: Exact value, or empty.
    """
    context = ctx.context
    provider = _provider(context, crm)
    if isinstance(provider, str):
        return provider
    if action not in ("create", "update"):
        return not_prepared('action must be "create" or "update".')
    fields = {
        "firstname": first_name, "lastname": last_name, "phone": phone,
        "company": company, "jobtitle": job_title,
    }
    try:
        context.provenance.require("email", email)
        kept = {k: " ".join(v.split()) for k, v in fields.items() if v.strip()}
        for name, value in kept.items():
            context.provenance.require(name, value)
    except UngroundedValueError as exc:
        return not_prepared(str(exc))
    address = email.strip().lower()
    command = CrmCommand(
        kind=action,  # type: ignore[arg-type]
        email=address,
        fields=(("email", address), *kept.items()),
        provider=provider.toolkit,
    )
    return await _propose(context, provider, command)


@function_tool
async def propose_crm_note(ctx: Ctx, crm: str, contact_email: str, note: str) -> str:
    """Prepare adding a note to an existing CRM contact, for approval.

    Args:
        crm: "hubspot", "salesforce" or "zoho". Empty when only one CRM is connected.
        contact_email: The contact's email address.
        note: The note text. Use the user's words; a short factual summary of a read result is
            fine. Never invent facts.
    """
    context = ctx.context
    provider = _provider(context, crm)
    if isinstance(provider, str):
        return provider
    text = note.strip()[:MAX_NOTE_CHARS]
    if not text:
        return not_prepared("the note is empty.")
    try:
        context.provenance.require("contact_email", contact_email)
    except UngroundedValueError as exc:
        return not_prepared(str(exc))
    command = CrmCommand(kind="note", email=contact_email.strip().lower(), note=text)
    return await _propose(context, provider, command)


CRM_TOOLS: tuple[FunctionTool, ...] = (propose_crm_contact, propose_crm_note)
