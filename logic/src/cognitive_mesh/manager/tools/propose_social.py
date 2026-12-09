"""Publishing propose tools: Facebook, Instagram and LinkedIn posts in the user's own words.

Anything published must be text the user wrote, so these tools accept only text found in the
user's messages, never text from a read or text the Manager wrote. For a LinkedIn post the team
should write, use start_linkedin_writer (manager/tools/delegate.py).
"""

from agents import FunctionTool, RunContextWrapper, function_tool

from cognitive_mesh.integrations import facebook, instagram, linkedin
from cognitive_mesh.integrations.gateway import IntegrationUnavailableError, ToolExecutionError
from cognitive_mesh.manager.context import ManagerContext
from cognitive_mesh.manager.plan import ProposalError
from cognitive_mesh.manager.provenance import Source, UngroundedValueError
from cognitive_mesh.manager.tools.common import not_connected, not_prepared, queued
from cognitive_mesh.services import social_actions
from cognitive_mesh.workflows.social_commands import SocialPost

Ctx = RunContextWrapper[ManagerContext]
USER_ONLY: frozenset[Source] = frozenset({"user"})
_PLATFORMS = {"facebook": facebook.TOOLKIT, "instagram": instagram.TOOLKIT}
_NAMES = {facebook.TOOLKIT: "Facebook", instagram.TOOLKIT: "Instagram"}


@function_tool
async def propose_social_post(ctx: Ctx, platform: str, text: str, image_url: str) -> str:
    """Prepare a Facebook Page or Instagram post with the user's exact text, for approval.

    Args:
        platform: "facebook" or "instagram".
        text: The post text, copied exactly from the user's message. Never write or change it.
        image_url: An https image link the user gave, or empty. Instagram needs one.
    """
    context = ctx.context
    toolkit = _PLATFORMS.get(platform.strip().lower())
    if toolkit is None:
        return not_prepared('platform must be "facebook" or "instagram".')
    if not context.is_connected(toolkit):
        return not_connected(_NAMES[toolkit])
    body, link = text.strip(), image_url.strip()
    if toolkit == instagram.TOOLKIT and not link:
        return not_prepared("Instagram needs an image link. Ask the user for one.")
    try:
        if body:
            context.provenance.require("post text", body, USER_ONLY)
        if link:
            context.provenance.require("image_url", link, USER_ONLY)
        prepared = await social_actions.prepare_post(
            context.gateway, context.user_id,
            SocialPost(platform=toolkit, text=body or None, image_url=link or None),
        )
        step = context.plan.add(
            action_type=prepared.action_type, payload=prepared.payload,
            summary=f"Post on {_NAMES[toolkit]}: {body[:80]}",
            evidence=(("text", "the user's own words"),),
        )
    except UngroundedValueError as exc:
        return not_prepared(f"{exc} Published text must be the user's own words.")
    except social_actions.SocialStop as exc:
        return not_prepared(str(exc))
    except (ProposalError, ValueError) as exc:
        return not_prepared(str(exc))
    except (IntegrationUnavailableError, ToolExecutionError):
        return f"{_NAMES[toolkit]} is unavailable right now. Nothing was prepared."
    return queued(step.key, step.summary)


@function_tool
async def propose_linkedin_post(ctx: Ctx, text: str) -> str:
    """Prepare a LinkedIn post with text the user wrote, exactly as written, for approval.
    If the user wants the team to write the post, use start_linkedin_writer instead.

    Args:
        text: The post text, copied exactly from the user's message.
    """
    context = ctx.context
    if not context.is_connected(linkedin.TOOLKIT):
        return not_connected("LinkedIn")
    body = text.strip()
    if not body:
        return not_prepared("the post text is empty.")
    try:
        context.provenance.require("post text", body, USER_ONLY)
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
            evidence=(("text", "the user's own words"),),
        )
    except UngroundedValueError as exc:
        return not_prepared(f"{exc} Published text must be the user's own words.")
    except (IntegrationUnavailableError, ToolExecutionError):
        return "LinkedIn is unavailable right now. Nothing was prepared."
    except (ProposalError, ValueError) as exc:
        return not_prepared(str(exc))
    return queued(step.key, step.summary)


SOCIAL_TOOLS: tuple[FunctionTool, ...] = (propose_social_post, propose_linkedin_post)
