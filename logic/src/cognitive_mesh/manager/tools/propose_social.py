"""The Publisher's propose tools: Facebook, Instagram and LinkedIn posts, for approval.

Published text must be the user's own words or a draft the Writer saved with save_draft
(POST_SOURCES), never text from a read (an email, a page) and never text an agent made up on
the spot. The approval card shows the exact text and says where it came from.
"""

from agents import FunctionTool, RunContextWrapper, function_tool

from cognitive_mesh.integrations import facebook, instagram, linkedin
from cognitive_mesh.integrations.gateway import IntegrationUnavailableError, ToolExecutionError
from cognitive_mesh.manager.context import ManagerContext
from cognitive_mesh.manager.plan import ProposalError
from cognitive_mesh.manager.provenance import POST_SOURCES, Evidence, UngroundedValueError
from cognitive_mesh.manager.tools.common import not_connected, not_prepared, queued
from cognitive_mesh.services import social_actions, uploads
from cognitive_mesh.workflows.social_commands import SocialPost

Ctx = RunContextWrapper[ManagerContext]
NOT_GROUNDED = (
    "Published text must be the user's own words or a draft the Writer saved with save_draft. "
    "Copy it exactly, or hand the post to the Writer."
)
_PLATFORMS = {"facebook": facebook.TOOLKIT, "instagram": instagram.TOOLKIT}
_NAMES = {facebook.TOOLKIT: "Facebook", instagram.TOOLKIT: "Instagram"}


def text_origin(evidence: Evidence | None) -> tuple[tuple[str, str], ...]:
    """The card's note on where the post text came from."""
    if evidence is not None and evidence.source == "draft":
        return (("text", "written by the Writer agent; review it before approving"),)
    return (("text", "the user's own words"),)


@function_tool
async def propose_social_post(ctx: Ctx, platform: str, text: str, image_url: str) -> str:
    """Prepare a Facebook Page or Instagram post for approval.

    Args:
        platform: "facebook" or "instagram".
        text: The post text, copied exactly from the user's message or from the Writer's saved
            draft. Never write or change it yourself.
        image_url: The link of the picture or video the user attached, copied exactly, or an
            https image link the user wrote, or empty. Instagram needs one.
    """
    context = ctx.context
    toolkit = _PLATFORMS.get(platform.strip().lower())
    if toolkit is None:
        return not_prepared('platform must be "facebook" or "instagram".')
    if not context.is_connected(toolkit):
        return not_connected(_NAMES[toolkit])
    body, link = text.strip(), image_url.strip()
    if toolkit == instagram.TOOLKIT and not link:
        context.file_needed = "image_or_video"
        return not_prepared(
            "Instagram needs a picture or video. Ask the user to add one in the chat, and set "
            "needs_file to image_or_video on that open task."
        )
    origin = None
    try:
        if body:
            origin = context.provenance.require("post text", body, POST_SOURCES)
        if link:
            context.provenance.require("image_url", link, frozenset({"user"}))
        prepared = await social_actions.prepare_post(
            context.gateway, context.user_id,
            SocialPost(platform=toolkit, text=body or None, image_url=link or None),
            attached=await uploads.find(context.db, context.workspace_id, link),
        )
        step = context.plan.add(
            action_type=prepared.action_type, payload=prepared.payload,
            summary=f"Post on {_NAMES[toolkit]}: {body[:80]}",
            evidence=text_origin(origin),
        )
    except UngroundedValueError as exc:
        return not_prepared(f"{exc} {NOT_GROUNDED}")
    except social_actions.SocialStop as exc:
        return not_prepared(str(exc))
    except (ProposalError, uploads.UploadError, ValueError) as exc:
        return not_prepared(str(exc))
    except (IntegrationUnavailableError, ToolExecutionError):
        return f"{_NAMES[toolkit]} is unavailable right now. Nothing was prepared."
    return queued(step.key, step.summary)


@function_tool
async def propose_linkedin_post(ctx: Ctx, text: str) -> str:
    """Prepare a LinkedIn post for approval, with the text exactly as written.

    Args:
        text: The post text, copied exactly from the user's message or from the Writer's saved
            draft. Never write or change it yourself.
    """
    context = ctx.context
    if not context.is_connected(linkedin.TOOLKIT):
        return not_connected("LinkedIn")
    body = text.strip()
    if not body:
        return not_prepared("the post text is empty.")
    try:
        origin = context.provenance.require("post text", body, POST_SOURCES)
        info = await context.gateway.execute_read_only(
            user_id=context.user_id, toolkit_slug=linkedin.TOOLKIT,
            tool_slug="LINKEDIN_GET_MY_INFO", arguments={},
        )
        person_id = info.get("id") if isinstance(info, dict) else None
        payload = linkedin.build_post_payload(
            author_urn=linkedin.person_urn(str(person_id or "")),
            commentary=body,
            visibility=linkedin.DEFAULT_VISIBILITY,
        )
        step = context.plan.add(
            action_type=linkedin.ACTION_TYPE, payload=payload,
            summary=f"Post on LinkedIn: {body[:80]}",
            evidence=text_origin(origin),
        )
    except UngroundedValueError as exc:
        return not_prepared(f"{exc} {NOT_GROUNDED}")
    except (IntegrationUnavailableError, ToolExecutionError):
        return "LinkedIn is unavailable right now. Nothing was prepared."
    except (ProposalError, ValueError) as exc:
        return not_prepared(str(exc))
    return queued(step.key, step.summary)


SOCIAL_TOOLS: tuple[FunctionTool, ...] = (propose_social_post, propose_linkedin_post)
