"""What one Manager turn may see and use. Passed to every tool as the SDK run context.

The model never sees this object. Tools read the tenant and gateway from here, so a tool call
cannot name another workspace, user or connection.
"""

import uuid
from dataclasses import dataclass, field

from cognitive_mesh.db import Database
from cognitive_mesh.integrations.gateway import IntegrationGateway
from cognitive_mesh.manager.plan import PlanDraft
from cognitive_mesh.manager.provenance import Provenance
from cognitive_mesh.manager.state import ManagerState, OpenTask
from cognitive_mesh.services.active_items import ActiveItems
from cognitive_mesh.services.long_term_memory import LongTermMemory


@dataclass(frozen=True)
class ReadRecord:
    """One read tool call, for the audit trail and the task card."""

    tool: str
    app: str
    ok: bool
    note: str = ""


@dataclass(frozen=True)
class ManagerReply:
    message: str
    open_tasks: tuple[OpenTask, ...]


@dataclass
class ManagerContext:
    workspace_id: uuid.UUID
    chat_id: uuid.UUID
    task_id: uuid.UUID
    user_id: str  # the integration user id (the task creator)
    request: str
    db: Database
    gateway: IntegrationGateway
    memory: LongTermMemory
    connected: frozenset[str]  # toolkit slugs with an ACTIVE connection
    active: ActiveItems
    state: ManagerState
    briefing: str = ""  # chat summary, saved facts, active items, open tasks
    provenance: Provenance = field(default_factory=Provenance)
    plan: PlanDraft = field(default_factory=PlanDraft)
    reads: list[ReadRecord] = field(default_factory=list)
    # Emails returned by read_emails in this turn, by id. Forward and trash can only target these.
    seen_emails: dict[str, dict[str, str]] = field(default_factory=dict)
    reply: ManagerReply | None = None

    def is_connected(self, toolkit: str) -> bool:
        return toolkit in self.connected
