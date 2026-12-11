"""Common agent behaviour: identity, visible activity and internal handoffs."""
from __future__ import annotations

from typing import TYPE_CHECKING, Any, Awaitable

from .. import contracts as K

if TYPE_CHECKING:  # pragma: no cover
    from ..runtime import Runtime


class Agent:
    short = "C0"

    def __init__(self, rt: "Runtime"):
        self.rt = rt
        self.db = rt.db
        self.llm = rt.llm

    @property
    def wire(self) -> str:
        return K.WIRE[self.short]

    @property
    def name(self) -> str:
        return K.AGENTS[self.short]["display_name"]

    async def act(self, status: str, action: str, summary: str, *, incident: dict | None = None,
                  counterpart: str | None = None, task_id: str | None = None, decided_by: str | None = None) -> None:
        await self.rt.activity(self.short, status, action, summary, counterpart=counterpart, incident=incident,
                               task_id=task_id, decided_by=decided_by)

    async def handoff(self, to: "Agent", action: str, summary: str, incident: dict | None, work: Awaitable) -> Any:
        """Internal handoff (§4 'Trace and graph'): sender emits `sending` with the counterpart and the same
        correlation_id, the receiver emits `processing`, then the receiver does the work."""
        await self.act("sending", action, summary, incident=incident, counterpart=to.wire)
        await to.act("processing", action, f"Received from {self.name}: {summary}", incident=incident, counterpart=self.wire)
        return await work

    async def on_task_update(self, task: dict, env: dict) -> None:
        """Called when a partner acks or reports status on a task this agent requested."""
        incident = self.rt.incident(task.get("incident_id"))
        status = env["status"]
        reason = env["payload"].get("reason_code")
        if status == "accepted":
            await self.act("waiting", "task_accepted", f"{task['task_type']} accepted by {task['counterpart_module']}",
                           incident=incident, task_id=task["task_id"])
        elif status in ("rejected", "failed", "cancelled"):
            await self.act("error", f"task_{status}", f"{task['task_type']} {status}: {reason}",
                           incident=incident, task_id=task["task_id"])

    def update_incident(self, incident_id: str, **fields) -> dict:
        fields["updated_at"] = K.iso()
        self.db.update("incidents", "incident_id", incident_id, fields)
        return self.rt.incident(incident_id)

    def set_external(self, key: str, payload: dict) -> None:
        self.db.insert("external_state", {"key": key, "payload": payload, "updated_at": K.iso()}, replace=True)
