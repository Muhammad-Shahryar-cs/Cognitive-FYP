"""What one turn of the agent team may see and use. Passed to every tool and handoff as the
SDK run context, and shared by every agent the turn passes through.

The model never sees this object. Tools read the tenant and gateway from here, so a tool call
cannot name another workspace, user or connection.
"""

import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from cognitive_mesh.db import Database
from cognitive_mesh.integrations.gateway import IntegrationGateway
from cognitive_mesh.manager.plan import PlanDraft
from cognitive_mesh.manager.provenance import Provenance
from cognitive_mesh.manager.state import (
    AdDraft,
    CampaignPlan,
    Draft,
    FileNeed,
    ManagerState,
    OpenTask,
)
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
class Brief:
    """What one agent asked the next to do. The receiving agent sees it in its instructions."""

    intent: str  # what the user wants overall, in clear words
    your_part: str  # what the receiving agent must do
    then: str = ""  # later steps and who does them


@dataclass(frozen=True)
class HandoffRecord:
    """One handoff in this turn, for the audit trail and the task card."""

    source: str
    target: str
    brief: Brief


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
    brief: Brief | None = None  # the latest brief, for the agent that received it
    handoffs: list[HandoffRecord] = field(default_factory=list)
    drafts: list[Draft] = field(default_factory=list)  # saved by the Writer in this turn
    ad: AdDraft | None = None  # saved by the Ad Designer in this turn
    campaign_plan: CampaignPlan | None = None  # saved by the Campaign Planner in this turn
    # Cities and interests Meta's search returned in this turn, as {"city:123": name}. A plan can
    # only use these, so an agent can't make up an audience.
    ad_options: dict[str, str] = field(default_factory=dict)
    # Set by a tool that stopped because the user must add a file. It opens the place to add one
    # in the chat even if the agent forgets to say so in its open tasks.
    file_needed: FileNeed = "none"
    built_campaign: str = ""  # what build_campaign did, so one turn never builds two campaigns
    # Records live steps for the UI (manager/progress.py); None in tests and dry runs.
    progress: Callable[[str, dict[str, Any]], Awaitable[None]] | None = None

    def visits(self, agent: str) -> int:
        """How many times this turn has already been handed to `agent`."""
        return sum(1 for record in self.handoffs if record.target == agent)

    @property
    def current_ad(self) -> AdDraft | None:
        return self.ad or self.state.ad

    @property
    def current_plan(self) -> CampaignPlan | None:
        return self.campaign_plan or self.state.campaign_plan

    def is_connected(self, toolkit: str) -> bool:
        return toolkit in self.connected
