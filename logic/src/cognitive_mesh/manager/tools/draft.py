"""The Writer's tool: keep the post text it wrote, so the Publisher can propose exactly that text.

A saved draft becomes a "draft" source in provenance, and it is kept in the chat state, so
"post it" in a later message publishes the same words. Nothing is published here: the
Publisher's propose tools put the draft on the approval card, word for word.
"""

from agents import FunctionTool, RunContextWrapper, function_tool

from cognitive_mesh.manager.context import ManagerContext, ReadRecord
from cognitive_mesh.manager.state import MAX_DRAFT_CHARS, Draft
from cognitive_mesh.manager.tools.common import not_prepared

Ctx = RunContextWrapper[ManagerContext]
PLATFORMS = ("linkedin", "facebook", "instagram", "other")


@function_tool
async def save_draft(ctx: Ctx, platform: str, text: str) -> str:
    """Save the post text you wrote, so it can be shown to the user and published after their
    approval. Save the final text once; to change it, save the new version.

    Args:
        platform: "linkedin", "facebook", "instagram" or "other".
        text: The complete post text, exactly as it should be published.
    """
    context = ctx.context
    name = platform.strip().lower()
    body = text.strip()
    if name not in PLATFORMS:
        return not_prepared('platform must be "linkedin", "facebook", "instagram" or "other".')
    if not body:
        return not_prepared("the draft is empty.")
    if len(body) > MAX_DRAFT_CHARS:
        return not_prepared(f"the draft has {len(body)} characters; keep it under {MAX_DRAFT_CHARS}.")
    context.drafts.append(Draft(platform=name, text=body))
    context.provenance.add("draft", f"{name} draft", body)
    context.reads.append(ReadRecord("save_draft", "writer", ok=True))
    return (
        f"Draft saved for {name}. Show it to the user, or hand it to the Publisher to prepare "
        "it for approval. Nothing is published yet."
    )


DRAFT_TOOLS: tuple[FunctionTool, ...] = (save_draft,)
