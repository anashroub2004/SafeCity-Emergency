"""Runtime: wires the database, Hub adapter, LLM client, five agents and (locally) the mock partners.

Messaging helpers here build V3.0 envelopes, keep the task lifecycle (request -> ack -> status) and
make every agent step visible as agent_activity (Shared Reference §4).
"""
from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
from typing import Any, Awaitable

from . import contracts as K
from .config import Settings
from .db import Database
from .hub import BaseHub, LocalHub, RemoteHub
from .llm import LLMClient

log = logging.getLogger("emergency.runtime")
FIXTURES = Path(__file__).resolve().parent / "fixtures"


class Runtime:
    def __init__(self, settings: Settings, db_path: str | None = None, mock_partners: bool | None = None):
        from .agents import CoordinatorAgent, DispatchAgent, IntakeAgent, RiskAgent, WarningAgent
        from .mock_partners import MockPartners

        self.settings = settings
        self.db = Database(db_path or settings.db_path)
        self.llm = LLMClient(settings)
        self.hub: BaseHub = LocalHub(self) if settings.local_hub else RemoteHub(self)
        use_mock = settings.mock_partners if mock_partners is None else mock_partners
        self.partners = MockPartners(self) if settings.local_hub and use_mock else None
        self.fixtures = json.loads((FIXTURES / "emergency_fixtures.json").read_text(encoding="utf-8"))
        self.c1 = IntakeAgent(self)
        self.c2 = RiskAgent(self)
        self.c3 = CoordinatorAgent(self)
        self.c4 = DispatchAgent(self)
        self.c5 = WarningAgent(self)
        self.agents = {"C1": self.c1, "C2": self.c2, "C3": self.c3, "C4": self.c4, "C5": self.c5}
        self._tasks: set[asyncio.Task] = set()

    # ------------------------------------------------------------ lifecycle
    async def start(self) -> None:
        self.seed()
        await self.hub.start()
        await self.hub.register_agents()
        for short, agent in self.agents.items():
            await agent.act("idle", "startup", f"{agent.name} registered and ready")

    async def stop(self) -> None:
        for t in list(self._tasks):
            t.cancel()
        await self.hub.stop()

    def seed(self, force: bool = False) -> None:
        """Load synthetic resources once (or again after a reset)."""
        if force:
            self.db.reset()
        if self.db.one("SELECT 1 AS x FROM resources LIMIT 1") and not force:
            return
        for r in self.fixtures["resources"]:
            self.db.insert("resources", {**r, "status": "available", "base_lat": r["lat"], "base_lon": r["lon"]}, replace=True)
        self.db.set_kv("road_state_version", 1)

    async def reset_all(self) -> None:
        """Clear all demo data: stop background work, reload fixtures, fresh mock partners, real clock again."""
        for t in list(self._tasks):
            t.cancel()
        await asyncio.sleep(0)
        K.clear_sim_time()
        self.seed(force=True)
        if self.partners:
            from .mock_partners import MockPartners
            self.partners = MockPartners(self)

    def spawn(self, coro: Awaitable) -> asyncio.Task:
        task = asyncio.ensure_future(coro)
        self._tasks.add(task)

        def _done(t: asyncio.Task) -> None:
            self._tasks.discard(t)
            if not t.cancelled() and t.exception():
                log.error("background task failed", exc_info=t.exception())

        task.add_done_callback(_done)
        return task

    async def drain(self, timeout: float = 10.0) -> None:
        """Wait for all background work (used by tests and scenario runs)."""
        end = asyncio.get_event_loop().time() + timeout
        while self._tasks and asyncio.get_event_loop().time() < end:
            await asyncio.wait(list(self._tasks), timeout=0.2)

    # ------------------------------------------------------------ incidents
    def incident(self, incident_id: str | None) -> dict | None:
        if not incident_id:
            return None
        return self.db.one("SELECT * FROM incidents WHERE incident_id = ?", [incident_id])

    def correlation_for(self, incident: dict | None) -> tuple[str, str]:
        if incident:
            return incident["correlation_id"], incident.get("scenario_id") or self.settings.scenario_id
        return K.new_uuid(), self.settings.scenario_id

    # ------------------------------------------------------------ outbound
    def _record_out(self, env: dict) -> None:
        self.db.insert("messages", {
            "message_id": env["message_id"], "direction": "out", "message_type": env["message_type"],
            "name": K.contract_name(env), "source_agent_id": env["source_agent_id"],
            "target_module": env["target_module"], "relationship_id": env.get("relationship_id"),
            "incident_id": env.get("incident_id"), "correlation_id": env["correlation_id"],
            "status": env.get("status"), "envelope": env, "created_at": env["timestamp"],
        }, replace=True)

    async def _send(self, env: dict) -> bool:
        problems = K.validate_envelope(env)
        if problems:
            log.error("refusing to send invalid envelope: %s", problems)
            raise ValueError("; ".join(problems))
        if env["message_type"] != "agent_activity":
            self._record_out(env)
        try:
            await self.hub.send(env)
            return True
        except Exception as exc:
            log.error("hub send failed: %s", exc)
            return False

    async def send_event(self, agent: str, event_type: str, payload: dict, *, incident: dict | None = None,
                         correlation_id: str | None = None, scenario_id: str | None = None,
                         priority: str | None = None, location: dict | None = None) -> dict:
        c = K.CONTRACTS[event_type]
        problems = K.validate_contract_payload(event_type, payload)
        if problems:
            raise ValueError(f"{event_type}: {problems}")
        corr, scn = self.correlation_for(incident)
        target = "platform" if c["receiver"] == "platform" else K.PARTNER_AGENTS[c["receiver"]][0]
        env = K.envelope(message_type="event", source_agent=agent, target_module=target, payload=payload,
                         correlation_id=correlation_id or corr, scenario_id=scenario_id or scn,
                         relationship_id=c["relationship_id"], event_type=event_type,
                         incident_id=incident["incident_id"] if incident else None,
                         priority=priority, location=location)
        await self._send(env)
        return env

    async def send_task(self, agent: str, task_type: str, fields: dict, *, incident: dict | None,
                        priority: str | None = None, location: dict | None = None, meta: dict | None = None) -> str:
        c = K.CONTRACTS[task_type]
        problems = K.validate_contract_payload(task_type, fields)
        if problems:
            raise ValueError(f"{task_type}: {problems}")
        corr, scn = self.correlation_for(incident)
        provider_module, provider_agent = K.PARTNER_AGENTS[c["receiver"]]
        task_id = K.new_uuid()
        env = K.envelope(message_type="task_request", source_agent=agent, target_module=provider_module,
                         payload={"task_type": task_type, **fields}, correlation_id=corr, scenario_id=scn,
                         relationship_id=c["relationship_id"], task_id=task_id,
                         incident_id=incident["incident_id"] if incident else None,
                         priority=priority, location=location)
        self.db.insert("tasks", {
            "task_id": task_id, "direction": "out", "relationship_id": c["relationship_id"], "task_type": task_type,
            "counterpart_module": provider_module, "agent_id": agent,
            "incident_id": incident["incident_id"] if incident else None, "correlation_id": corr,
            "status": "requested", "request": env["payload"], "meta": meta or {},
            "created_at": env["timestamp"], "updated_at": env["timestamp"],
        })
        ok = await self._send(env)
        if not ok:
            self.db.update("tasks", "task_id", task_id, {"status": "failed", "reason_code": "SERVICE_UNAVAILABLE"})
        return task_id

    async def reply(self, request: dict, agent: str, message_type: str, status: str,
                    result: dict | None = None, reason_code: str | None = None) -> dict:
        """task_ack / task_status back to the requester, reusing task_id, correlation_id, incident_id and R ID."""
        payload: dict[str, Any] = {"task_type": request["payload"]["task_type"]}
        if result:
            payload.update(result)
        if reason_code:
            payload["reason_code"] = reason_code
        env = K.envelope(message_type=message_type, source_agent=agent, target_module=request["source_module"],
                         payload=payload, correlation_id=request["correlation_id"],
                         scenario_id=request.get("scenario_id") or self.settings.scenario_id,
                         relationship_id=request.get("relationship_id"), task_id=request["task_id"],
                         incident_id=request.get("incident_id"), status=status)
        await self._send(env)
        self.db.execute("UPDATE tasks SET status = ?, reason_code = COALESCE(?, reason_code), result = COALESCE(?, result), updated_at = ? WHERE task_id = ?",
                        [status, reason_code, result, env["timestamp"], request["task_id"]])
        return env

    async def ack(self, request: dict, agent: str, accepted: bool, reason_code: str | None = None) -> dict:
        return await self.reply(request, agent, "task_ack", "accepted" if accepted else "rejected",
                                reason_code=None if accepted else reason_code)

    async def complete(self, request: dict, agent: str, result: dict) -> dict:
        name = request["payload"]["task_type"]
        problems = K.validate_contract_payload(name, result, part="result")
        if problems:  # never send a completed status without every required result field
            return await self.reply(request, agent, "task_status", "failed", reason_code="INVALID_INPUT")
        return await self.reply(request, agent, "task_status", "completed", result=result)

    async def fail(self, request: dict, agent: str, reason_code: str) -> dict:
        return await self.reply(request, agent, "task_status", "failed", reason_code=reason_code)

    async def activity(self, agent: str, status: str, action: str, summary: str, *, counterpart: str | None = None,
                       incident: dict | None = None, task_id: str | None = None, decided_by: str | None = None,
                       related_message_id: str | None = None) -> None:
        corr, scn = self.correlation_for(incident)
        self.db.insert("activity", {
            "agent_id": K.WIRE[agent], "status": status, "action": action, "summary": summary,
            "counterpart_agent_id": counterpart, "task_id": task_id,
            "incident_id": incident["incident_id"] if incident else None,
            "correlation_id": corr if incident else None, "decided_by": decided_by, "created_at": K.iso(),
        })
        payload: dict[str, Any] = {"action": action, "summary": summary[:500]}
        if counterpart:
            payload["counterpart_agent_id"] = counterpart
        if related_message_id:
            payload["related_message_id"] = related_message_id
        if task_id:
            payload["task_id"] = task_id
        env = K.envelope(message_type="agent_activity", source_agent=agent, target_module="platform",
                         payload=payload, correlation_id=corr, scenario_id=scn,
                         incident_id=incident["incident_id"] if incident else None, status=status)
        try:
            await self._send(env)
        except ValueError:
            pass

    # ------------------------------------------------------------ inbound
    async def receive(self, env: dict) -> dict:
        """Entry point for every message delivered by the Hub (poll, webhook or local mock)."""
        problems = K.validate_envelope(env)
        if problems:
            return {"accepted": False, "error": {"code": "INVALID_MESSAGE", "message": "; ".join(problems),
                                                 "message_id": env.get("message_id") if isinstance(env, dict) else None}}
        if env["target_module"] != K.MODULE_ID:
            return {"accepted": False, "error": {"code": "FORBIDDEN", "message": "not addressed to emergency"}}
        if self.db.one("SELECT 1 AS x FROM messages WHERE message_id = ? AND direction = 'in'", [env["message_id"]]):
            return {"message_id": env["message_id"], "received": True, "duplicate": True}  # one effect per message ID
        self.db.insert("messages", {
            "message_id": env["message_id"], "direction": "in", "message_type": env["message_type"],
            "name": K.contract_name(env), "source_agent_id": env["source_agent_id"], "target_module": env["target_module"],
            "relationship_id": env.get("relationship_id"), "incident_id": env.get("incident_id"),
            "correlation_id": env["correlation_id"], "status": env.get("status"), "envelope": env, "created_at": env["timestamp"],
        })
        self.spawn(self._route(env))
        return {"message_id": env["message_id"], "received": True}

    def _check_inbound_contract(self, env: dict, name: str) -> list[str]:
        c = K.CONTRACTS.get(name)
        if not c:
            return [f"unsupported contract {name}"]
        senders = K.EXTRA_SENDERS.get(name, {c["sender"]})
        allowed = {K.PARTNER_AGENTS[s][1] for s in senders if s in K.PARTNER_AGENTS}
        problems = []
        if env["source_agent_id"] not in allowed:
            problems.append(f"source_agent_id {env['source_agent_id']} not allowed for {name}")
        if env.get("relationship_id") != c["relationship_id"]:
            problems.append(f"relationship_id must be {c['relationship_id']}")
        fields = {k: v for k, v in env["payload"].items() if k != "task_type"}
        problems += K.validate_contract_payload(name, fields)
        return problems

    async def _route(self, env: dict) -> None:
        mtype, name = env["message_type"], K.contract_name(env)
        try:
            if mtype in ("task_ack", "task_status"):
                await self._on_task_response(env)
                return
            problems = self._check_inbound_contract(env, name)
            receiver = K.CONTRACTS.get(name, {}).get("receiver", "C3")
            agent = self.agents.get(receiver, self.c3)
            if problems:
                await agent.act("error", "reject_message", f"Rejected {name} from {env['source_agent_id']}: {'; '.join(problems)}")
                if mtype == "task_request":
                    await self.ack(env, receiver if receiver in self.agents else "C3", False, "INVALID_INPUT")
                return
            handlers = {
                "transportation.road.closed": self.c4.on_road_event,
                "transportation.road.reopened": self.c4.on_road_event,
                "healthcare.transport.plan": self.c4.on_transport_plan,
                "healthcare.transport.invalidated": self.c4.on_plan_invalidated,
                "emergency.resource.reserve": self.c4.handle_reserve,
                "emergency.resource.dispatch": self.c4.handle_dispatch,
                "healthcare.medical.requirements": self.c3.on_medical_requirements,
                "healthcare.handover.completed": self.c3.on_handover,
                "energy.supply.status": self.c3.on_supply_status,
                "water.incident.verified": self.c1.on_partner_alert,
                "water.quality.alert": self.c1.on_partner_alert,
                "emergency.report.review": self.c1.handle_report_review,
            }
            handler = handlers.get(name)
            if handler:
                await handler(env)
        except Exception as exc:
            log.exception("inbound handling failed")
            await self.c3.act("error", "inbound_error", f"Failed to process {name}: {exc}")

    async def _on_task_response(self, env: dict) -> None:
        task = self.db.one("SELECT * FROM tasks WHERE task_id = ? AND direction = 'out'", [env["task_id"]])
        if not task:
            return
        status = env["status"]
        if task["status"] in ("rejected", "completed", "failed", "cancelled"):
            return  # terminal: no completion after rejection, ignore late duplicates
        payload = {k: v for k, v in env["payload"].items() if k != "task_type"}
        update: dict[str, Any] = {"status": status, "updated_at": K.iso()}
        if status in ("rejected", "failed", "cancelled"):
            update["reason_code"] = payload.get("reason_code", "REJECTED")
        if status == "completed":
            problems = K.validate_contract_payload(task["task_type"], payload, part="result")
            if problems:  # a completed status missing result fields is not a success
                update.update(status="failed", reason_code="INVALID_INPUT")
            else:
                update["result"] = payload
        self.db.update("tasks", "task_id", task["task_id"], update)
        task.update(update)
        agent = self.agents.get(task["agent_id"])
        if agent:
            await agent.on_task_update(task, env)

    # ------------------------------------------------------------ approvals (human in the loop, simulated)
    def create_approval(self, incident: dict, action: str, title: str, details: dict, requested_by: str, version: int = 1) -> str:
        ref = f"APR-{requested_by}-{K.new_uuid()[:8].upper()}"
        self.db.insert("approvals", {
            "approval_ref": ref, "incident_id": incident["incident_id"], "action": action, "action_version": version,
            "title": title, "details": details, "status": "pending", "requested_by": requested_by, "created_at": K.iso(),
        })
        if self.settings.approval_mode == "auto":
            self.spawn(self._auto_approve(ref))
        return ref

    async def _auto_approve(self, ref: str) -> None:
        """Simulated duty-officer policy: record the approval automatically (approval_ref stays bound to the action)."""
        await asyncio.sleep(self.settings.auto_approve_delay_s)
        await self.decide_approval(ref, True, decided_by="auto-policy")

    async def decide_approval(self, approval_ref: str, approve: bool, decided_by: str = "operator") -> dict:
        ap = self.db.one("SELECT * FROM approvals WHERE approval_ref = ?", [approval_ref])
        if not ap:
            raise KeyError(approval_ref)
        if ap["status"] != "pending":
            return ap
        self.db.update("approvals", "approval_ref", approval_ref,
                       {"status": "approved" if approve else "rejected", "decided_at": K.iso(), "decided_by": decided_by})
        ap = self.db.one("SELECT * FROM approvals WHERE approval_ref = ?", [approval_ref])
        await self.c3.on_approval_decided(ap)
        return ap

    # ------------------------------------------------------------ state for the UI
    def road_state_version(self) -> int:
        return int(self.db.get_kv("road_state_version", "1"))

    def snapshot(self) -> dict:
        db = self.db
        last_activity = {}
        for short, agent in self.agents.items():
            row = db.one("SELECT * FROM activity WHERE agent_id = ? ORDER BY id DESC LIMIT 1", [agent.wire])
            last_activity[short] = row
        return {
            "module": K.MODULE_ID,
            "hub": self.hub.status(),
            "llm": self.llm.status(),
            "approval_mode": self.settings.approval_mode,
            "road_state_version": self.road_state_version(),
            "agents": [{"short": s, **K.AGENTS[s], "last": last_activity[s]} for s in self.agents],
            "incidents": db.all("SELECT * FROM incidents ORDER BY created_at DESC LIMIT 30"),
            "resources": db.all("SELECT * FROM resources ORDER BY resource_type, resource_id"),
            "positions": db.all("SELECT * FROM positions"),
            "routes": db.all("SELECT * FROM routes ORDER BY created_at DESC LIMIT 10"),
            "approvals": db.all("SELECT * FROM approvals ORDER BY created_at DESC LIMIT 30"),
            "warnings": db.all("SELECT * FROM warnings ORDER BY created_at DESC LIMIT 10"),
            "reservations": db.all("SELECT * FROM reservations ORDER BY created_at DESC LIMIT 20"),
            "dispatches": db.all("SELECT * FROM dispatches ORDER BY dispatched_at DESC LIMIT 20"),
            "tasks": db.all("SELECT task_id, direction, relationship_id, task_type, counterpart_module, agent_id, incident_id, status, reason_code, created_at, updated_at FROM tasks ORDER BY created_at DESC LIMIT 40"),
            "messages": db.all("SELECT message_id, direction, message_type, name, source_agent_id, target_module, relationship_id, incident_id, status, created_at FROM messages WHERE name != 'emergency.crew.position' OR name IS NULL ORDER BY created_at DESC, rowid DESC LIMIT 80"),
            "activity": db.all("SELECT * FROM activity ORDER BY id DESC LIMIT 80"),
            "external": db.all("SELECT * FROM external_state ORDER BY updated_at DESC"),
            "facilities": self.fixtures["facilities"],
        }
