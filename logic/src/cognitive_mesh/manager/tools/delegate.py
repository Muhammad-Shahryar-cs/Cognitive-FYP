"""Hand work to an existing specialist workflow, and save what the user asks to remember.

start_linkedin_writer creates a child task in the same chat whose route is already set to the
legacy content pipeline (research, write, review, quality checks, its own approval card). The
graph sends tasks with a legacy route straight to that pipeline, never back to the Manager.
"""

import uuid

from agents import FunctionTool, RunContextWrapper, function_tool

from cognitive_mesh.db.base import uuid7
from cognitive_mesh.integrations import linkedin
from cognitive_mesh.manager.context import ManagerContext, ReadRecord
from cognitive_mesh.manager.provenance import normalize
from cognitive_mesh.manager.tools.common import not_connected, not_prepared
from cognitive_mesh.models import Task, TaskStatus
from cognitive_mesh.services import audit
from cognitive_mesh.services.conversation import route_to_dict
from cognitive_mesh.services.tasks import new_execution
from cognitive_mesh.workflows.command_router import Route

Ctx = RunContextWrapper[ManagerContext]
MAX_TOPIC_CHARS = 500
MAX_FACT_CHARS = 500


async def start_child_task(context: ManagerContext, request: str, route: Route) -> uuid.UUID:
    """A queued task in the same chat that runs `route` on the legacy path."""
    async with context.db.sessionmaker() as s:
        task = Task(
            id=uuid7(),
            workspace_id=context.workspace_id,
            chat_id=context.chat_id,
            created_by=uuid.UUID(context.user_id),
            request=request,
            status=TaskStatus.QUEUED,
            resolved_route=route_to_dict(request, route, routed_by="manager"),
        )
        execution = new_execution(task, attempt=1)
        task.current_execution_id = execution.id
        s.add(task)
        await s.flush()
        s.add(execution)
        await s.flush()  # the audit row references the execution
        audit.record(
            s, workspace_id=task.workspace_id, event="task.created", actor="manager",
            task_id=task.id, execution_id=execution.id,
            detail={"parent_task_id": str(context.task_id), "route": route.action},
        )
        await s.commit()
        return task.id


@function_tool
async def start_linkedin_writer(ctx: Ctx, topic: str, research: bool) -> str:
    """Ask the research team to research and write a LinkedIn post. It runs as its own task in
    this chat and shows its draft for the user's approval. Use it only when the user explicitly
    asks for a researched post; otherwise write the post yourself and save it with save_draft.

    Args:
        topic: What the post is about, in the user's words, with any constraints they gave.
        research: true only if the user explicitly asked for research.
    """
    context = ctx.context
    if not context.is_connected(linkedin.TOOLKIT):
        return not_connected("LinkedIn")
    request = " ".join(topic.split())[:MAX_TOPIC_CHARS]
    if not request:
        return not_prepared("the topic is empty.")
    route = Route("research" if research else "write", (linkedin.TOOLKIT,))
    await start_child_task(context, request, route)
    context.reads.append(ReadRecord("start_linkedin_writer", linkedin.TOOLKIT, ok=True))
    return (
        "The content team started on the post as its own task in this chat. Its draft will "
        "appear for the user's approval when it is ready. Nothing is published before that."
    )


@function_tool
async def remember_fact(ctx: Ctx, fact: str) -> str:
    """Save a fact or preference the user explicitly asked you to remember, such as "remember
    that my team is called Mesh". Only use it when the current message asks to remember.

    Args:
        fact: The fact, copied from the user's current message.
    """
    context = ctx.context
    text = " ".join(fact.split())[:MAX_FACT_CHARS]
    if "remember" not in context.request.lower():
        return not_prepared("save to memory only when the user's message asks you to remember.")
    if not text or normalize(text) not in normalize(context.request):
        return not_prepared("copy the fact exactly from the user's current message.")
    await context.memory.remember_fact(context.workspace_id, text)
    context.reads.append(ReadRecord("remember_fact", "memory", ok=True))
    return "Saved. The user can review or delete it on the Memory page."


DELEGATE_TOOLS: tuple[FunctionTool, ...] = (start_linkedin_writer, remember_fact)
