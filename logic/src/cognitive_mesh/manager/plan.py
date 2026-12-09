"""Proposed external changes from one Manager turn, collected for ONE approval card.

Phase 1 defines the contract; Phase 2's propose tools fill it and submit it to the signed
workflow engine (workflows/engine). A propose tool:

    1. builds the payload with the app's existing `build_*_payload` function,
    2. checks every value with `ManagerContext.provenance`,
    3. calls `PlanDraft.add(...)`, which validates the payload with the app's registered
       ActionSpec, exactly as the engine will before running it.

Nothing here executes anything. Data from reads is already inside the payload (reads run while
planning), so the user approves real values. A write that needs another write's result (create
a sheet, then append to it) uses the engine's `{"$ref": "steps.<key>.external_id"}`.
"""

import re
from dataclasses import dataclass, field
from typing import Any

from cognitive_mesh.integrations.actions import get_action
from cognitive_mesh.workflows.engine.plan import PlanStep, WorkflowPlan, references_in

PLAYBOOK = "manager_plan"
PLAYBOOK_VERSION = 1
MAX_PROPOSED_STEPS = 10
_KEY_PART = re.compile(r"[^a-z0-9]+")


class ProposalError(ValueError):
    """A proposal cannot be added. The message is safe to show to the model."""


@dataclass(frozen=True)
class ProposedStep:
    key: str
    action_type: str
    payload: dict[str, Any]
    summary: str  # one plain line for the approval card
    depends_on: tuple[str, ...] = ()
    # (field, where its value came from), shown to the user and kept for audit
    evidence: tuple[tuple[str, str], ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "action_type": self.action_type,
            "payload": self.payload,
            "summary": self.summary,
            "depends_on": list(self.depends_on),
            "evidence": [list(pair) for pair in self.evidence],
        }


@dataclass
class PlanDraft:
    _steps: list[ProposedStep] = field(default_factory=list)

    @property
    def steps(self) -> tuple[ProposedStep, ...]:
        return tuple(self._steps)

    @property
    def is_empty(self) -> bool:
        return not self._steps

    def _new_key(self, action_type: str) -> str:
        base = _KEY_PART.sub("_", action_type.lower()).strip("_")[:50] or "step"
        if not base[0].isalpha():
            base = f"s_{base}"
        return f"{base}_{len(self._steps) + 1}"

    def add(
        self,
        *,
        action_type: str,
        payload: dict[str, Any],
        summary: str,
        depends_on: tuple[str, ...] = (),
        evidence: tuple[tuple[str, str], ...] = (),
    ) -> ProposedStep:
        for step in self._steps:  # the model proposed the same change twice: keep one
            if step.action_type == action_type and step.payload == payload:
                return step
        if len(self._steps) >= MAX_PROPOSED_STEPS:
            raise ProposalError(f"At most {MAX_PROPOSED_STEPS} changes can be proposed at once.")
        action = get_action(action_type)
        if action is None:
            raise ProposalError(f"Unknown action: {action_type}")
        known = {step.key for step in self._steps}
        if not set(depends_on) <= known:
            raise ProposalError("A step can only depend on steps proposed before it.")
        try:
            references = references_in(payload)
            if not references <= set(depends_on):
                raise ProposalError("A step can only reference steps it depends on.")
            if not references:
                action.validate(payload)
        except ProposalError:
            raise
        except ValueError as exc:
            raise ProposalError(f"The proposed change is not valid: {exc}") from exc
        step = ProposedStep(
            key=self._new_key(action_type),
            action_type=action_type,
            payload=payload,
            summary=" ".join(summary.split())[:300],
            depends_on=tuple(depends_on),
            evidence=tuple(evidence),
        )
        self._steps.append(step)
        return step

    def to_workflow_plan(self, title: str) -> WorkflowPlan:
        """The engine's plan: every step behind one approval gate (the user chose one card)."""
        if self.is_empty:
            raise ProposalError("There is nothing to approve.")
        return WorkflowPlan(
            playbook=PLAYBOOK,
            version=PLAYBOOK_VERSION,
            title=" ".join(title.split())[:200] or "Proposed changes",
            steps=tuple(
                PlanStep(
                    key=step.key,
                    action_type=step.action_type,
                    payload=step.payload,
                    depends_on=step.depends_on,
                    gate=0,
                )
                for step in self._steps
            ),
        )
