"""C3 Crisis Coordination - emergency.crisis-coordination

Hub of the local workflow (C1 -> C3; C3 <-> C2; C3 <-> C4; C3 -> C5 after approval). Plans the
response, owns the safety review, and talks to Healthcare (R11), Energy (R16), Water (R20),
Transportation evacuation (R05) and Waste (R26).
"""
from __future__ import annotations

import asyncio
import json

from .. import contracts as K
from .base import Agent

ACTIONS = ["notify_healthcare", "crew_dispatch", "energy_isolation", "hydrant_assessment",
           "public_warning", "evacuation_routes", "waste_collection_hold"]
FIRE = {"building_fire", "fire"}

SYSTEM_PROMPT = (
    "You are C3, the Crisis Coordination agent of a Smart City Emergency module (synthetic demo, no real actions). "
    f"Choose which response actions to start for one incident. Allowed actions: {ACTIONS}. "
    "notify_healthcare = send verified incident to Healthcare (only if people are injured); crew_dispatch = plan an "
    "emergency response crew (needs human approval); energy_isolation = simulated power cut-off of a known facility "
    "(needs human approval); hydrant_assessment = ask Water for nearby hydrant readings (fires); public_warning = draft "
    "one warning message to all residents nearby (needs human approval); evacuation_routes = ask Transportation for "
    "ranked evacuation route alternatives (advisory); waste_collection_hold = tell Waste to hold collection. "
    'Reply with one JSON object only: {"actions": [..], "rationale": str (max 2 sentences)}.'
)


def rule_plan(inc: dict, risks: dict) -> list[str]:
    """Minimum safe plan. These actions are always kept, whatever the LLM suggests."""
    cat, sev = inc["category"], inc["severity"]
    acts: list[str] = []
    if inc.get("patient_count", 0) > 0 and inc["state"] in ("verified", "responding"):
        acts.append("notify_healthcare")
    if cat in FIRE:
        acts += ["hydrant_assessment", "crew_dispatch"]
        if inc.get("facility_id"):
            acts.append("energy_isolation")
    if cat == "road_accident":
        acts.append("crew_dispatch")
    if cat == "suspected_smoke":
        acts += ["waste_collection_hold", "crew_dispatch"]
    if cat in ("hazmat", "flood"):
        acts += ["crew_dispatch", "evacuation_routes"]
    high_risk = any(r["likelihood"] >= 0.5 and r["impact"] == "high" for r in risks.get("risks", []))
    if cat in FIRE | {"hazmat", "flood"} and (sev in ("critical", "major") or high_risk):
        acts.append("public_warning")
    if cat == "road_accident" and sev in ("critical", "major"):
        acts.append("public_warning")  # tell drivers and residents nearby to avoid the road
    return list(dict.fromkeys(acts))


class CoordinatorAgent(Agent):
    short = "C3"

    # ---------------------------------------------------------------- main workflow
    async def handle_new_incident(self, incident_id: str) -> None:
        inc = self.rt.incident(incident_id)
        if inc.get("plan"):
            return  # already coordinated (e.g. duplicate verification)
        await self.act("active", "coordinate_incident", f"Coordinating {incident_id} ({inc['category']}, {inc['severity']})", incident=inc)

        risks = await self.handoff(self.rt.c2, "request_risk_forecast", f"Forecast secondary risks for {incident_id}",
                                   inc, self.rt.c2.predict(incident_id))
        inc = self.rt.incident(incident_id)
        actions, rationale, decided_by = await self.decide(inc, risks)
        plan = {"actions": actions, "rationale": rationale, "decided_by": decided_by, "version": 1}
        inc = self.update_incident(incident_id, plan=plan, state="responding")
        await self.act("completed", "response_plan", f"Plan for {incident_id}: {', '.join(actions) or 'monitor only'} [{decided_by}] - {rationale}",
                       incident=inc, decided_by=decided_by)
        await self.execute(inc, actions)

    async def decide(self, inc: dict, risks: dict) -> tuple[list[str], str, str]:
        base = rule_plan(inc, risks)
        facts = {k: inc.get(k) for k in ("category", "severity", "summary", "patient_count", "critical_count", "facility_id")}
        facts["secondary_risks"] = [{"risk": r["risk"], "likelihood": r["likelihood"], "impact": r["impact"]} for r in risks.get("risks", [])]
        data = await self.llm.ask_json(SYSTEM_PROMPT, "Incident:\n" + json.dumps(facts, ensure_ascii=False))
        if not data or not isinstance(data.get("actions"), list):
            return base, "Rule-based minimum plan for this category and severity.", "rules"
        suggested = [a for a in data["actions"] if a in ACTIONS]
        # Safety review: rule actions are mandatory; LLM may add, but notify_healthcare needs injuries,
        # energy_isolation needs a known facility, waste hold needs a waste report.
        extra = [a for a in suggested if a not in base and not (
            (a == "notify_healthcare" and inc.get("patient_count", 0) == 0) or
            (a == "energy_isolation" and not inc.get("facility_id")) or
            (a == "waste_collection_hold" and inc["category"] != "suspected_smoke"))]
        rationale = str(data.get("rationale", ""))[:300] or "LLM plan validated by safety rules."
        return list(dict.fromkeys(base + extra)), rationale, "llm+rules"

    async def execute(self, inc: dict, actions: list[str]) -> None:
        iid = inc["incident_id"]
        location = {"lat": inc["lat"], "lon": inc["lon"]}
        for action in actions:
            try:
                if action == "notify_healthcare":
                    await self.notify_healthcare(inc)
                elif action == "hydrant_assessment":
                    tid = await self.rt.send_task("C3", "water.hydrant.assess",
                                                  {"incident_point": location, "radius_m": 200},
                                                  incident=inc, priority=inc["priority"], location=location)
                    await self.act("waiting", "request_hydrants", f"Asked Water for fresh hydrant readings within 200 m of {iid}", incident=inc, task_id=tid)
                elif action == "energy_isolation":
                    ref = self.rt.create_approval(inc, "energy_isolation", f"Simulated power isolation of {inc['facility_id']}",
                                                  {"facility_id": inc["facility_id"], "reason": f"synthetic {inc['category']} incident {iid}"}, "C3")
                    await self.act("waiting", "await_approval", f"Power isolation of {inc['facility_id']} waits for operator approval ({ref})", incident=inc)
                elif action == "crew_dispatch":
                    resource_type = "response_crew"
                    self.rt.spawn(self.handoff(self.rt.c4, "plan_response_crew", f"Plan a {resource_type} for {iid}",
                                               inc, self.rt.c4.plan_crew(iid, resource_type)))
                elif action == "public_warning":
                    self.rt.spawn(self.handoff(self.rt.c5, "draft_public_warning", f"Draft one warning message for residents near {iid}",
                                               inc, self.rt.c5.draft_warning(iid)))
                elif action == "evacuation_routes":
                    await self.request_evacuation(iid)
                elif action == "waste_collection_hold":
                    await self.publish_waste_status(inc)
            except Exception as exc:
                await self.act("error", action, f"Could not start {action}: {exc}", incident=inc)

    async def notify_healthcare(self, inc: dict) -> None:
        """R11 C3 -> H1 emergency.incident.verified (only verified incidents with patients)."""
        if inc["state"] not in ("verified", "responding") or inc.get("patient_count", 0) < 1:
            return
        needs = inc.get("needs") or {}
        payload = {
            "category": inc["category"], "observed_at": inc["created_at"],
            "source_kind": needs.get("source_kind", "citizen"), "reliability": float(needs.get("reliability", 0.6)),
            "patient_count": int(inc["patient_count"]), "critical_count": int(inc["critical_count"]),
            "care_needs": inc.get("care_needs") or [],
        }
        await self.rt.send_event("C3", "emergency.incident.verified", payload, incident=inc, priority=inc["priority"],
                                 location={"lat": inc["lat"], "lon": inc["lon"]})
        await self.act("sending", "notify_healthcare", f"Sent verified incident {inc['incident_id']} to Healthcare H1 ({inc['patient_count']} patient(s))",
                       incident=inc, counterpart=K.PARTNER_AGENTS["H1"][1])

    async def request_evacuation(self, incident_id: str) -> str:
        inc = self.rt.incident(incident_id)
        points = self.rt.fixtures.get("evacuation_points", [])
        tid = await self.rt.send_task("C3", "transportation.evacuation.plan",
                                      {"origin": {"lat": inc["lat"], "lon": inc["lon"]}, "destinations": points,
                                       "purpose": f"ranked evacuation alternatives for {incident_id} (advisory)"},
                                      incident=inc, priority=inc["priority"], location={"lat": inc["lat"], "lon": inc["lon"]})
        await self.act("waiting", "request_evacuation_routes", f"Asked Transportation T5 for evacuation alternatives ({len(points)} destinations)", incident=inc, task_id=tid)
        return tid

    async def publish_waste_status(self, inc: dict) -> None:
        """R26 C3 -> B5: hold waste collection until the operator confirms a safe state."""
        report_id = (inc.get("needs") or {}).get("waste_report_id")
        if not report_id:
            row = self.db.one("SELECT report_id FROM reports WHERE incident_id = ? AND source = 'waste'", [inc["incident_id"]])
            report_id = row["report_id"] if row else None
        if not report_id:
            return
        hold = inc["state"] != "closed"
        await self.rt.send_event("C3", "emergency.incident.status",
                                 {"report_id": report_id, "incident_state": inc["state"], "collection_hold": hold, "observed_at": K.iso()},
                                 incident=inc)
        await self.act("sending", "waste_collection_status",
                       f"Told Waste B5: {inc['incident_id']} is {inc['state']}, collection_hold={hold}",
                       incident=inc, counterpart=K.PARTNER_AGENTS["B5"][1])

    # ---------------------------------------------------------------- inbound events
    async def on_medical_requirements(self, env: dict) -> None:
        inc = self.rt.incident(env.get("incident_id"))
        if not inc:
            await self.act("error", "medical_requirements", "Medical requirements for an unknown incident ignored")
            return
        p = {k: v for k, v in env["payload"].items()}
        self.update_incident(inc["incident_id"], medical=p)
        await self.act("completed", "medical_requirements",
                       f"Healthcare H1: {p['patient_count']} patient(s), needs {', '.join(p['care_needs']) or '-'} ({p['assessment_state']})",
                       incident=inc, counterpart=env["source_agent_id"])

    async def on_supply_status(self, env: dict) -> None:
        p = env["payload"]
        self.set_external(f"energy:{p['facility_id']}", p)
        inc = self.rt.incident(env.get("incident_id"))
        fresh = K.parse_time(p["valid_until"]) and K.parse_time(p["valid_until"]) > K.now()
        await self.act("completed", "supply_status",
                       f"Energy E1: {p['facility_id']} supply {p['supply_state']}, backup {p['backup_state']}, "
                       f"{p['available_kw'] if p['available_kw'] is not None else 'unknown'} kW{'' if fresh else ' (STALE)'}",
                       incident=inc, counterpart=env["source_agent_id"])

    async def on_handover(self, env: dict) -> None:
        p = env["payload"]
        inc = self.rt.incident(env.get("incident_id"))
        d = self.db.one("SELECT * FROM dispatches WHERE dispatch_id = ?", [p["dispatch_id"]])
        if not d or (inc and d["incident_id"] != inc["incident_id"]):
            await self.act("error", "handover", f"Handover for unknown dispatch {p['dispatch_id']} rejected", incident=inc)
            return
        self.db.update("dispatches", "dispatch_id", p["dispatch_id"], {"status": "completed"})
        await self.rt.c4.release_resource(d["resource_id"], d["reservation_id"])
        await self.act("completed", "handover_completed",
                       f"Patient handed over at {p['facility_id']} (dispatch {p['dispatch_id']}); ambulance released",
                       incident=inc, counterpart=env["source_agent_id"])

    async def on_task_update(self, task: dict, env: dict) -> None:
        await super().on_task_update(task, env)
        if env["status"] != "completed" or task["status"] != "completed":
            return
        inc = self.rt.incident(task.get("incident_id"))
        r = task["result"]
        if task["task_type"] == "water.hydrant.assess":
            fresh = [h for h in r["hydrants"] if K.parse_time(h["valid_until"]) > K.now()]
            self.set_external(f"hydrants:{task['incident_id']}", r)
            msg = (", ".join(f"{h['hydrant_id']} {h['pressure_kpa']} kPa" for h in fresh) if fresh
                   else "no valid hydrant data (advisory only)")
            await self.act("completed", "hydrant_result", f"Water W1 hydrants: {msg}", incident=inc, task_id=task["task_id"])
        elif task["task_type"] == "energy.isolation.request":
            self.set_external(f"isolation:{r['facility_id']}", r)
            await self.act("completed", "isolation_result",
                           f"Energy E5: {r['facility_id']} {r['isolation_state']} (approval {r['approval_ref']})",
                           incident=inc, task_id=task["task_id"])
        elif task["task_type"] == "transportation.evacuation.plan":
            self.set_external(f"evacuation:{task['incident_id']}", r)
            await self.act("completed", "evacuation_alternatives",
                           f"Transportation T5: {len(r['routes'])} feasible evacuation alternative(s), road version {r['road_state_version']} (advisory, not a public order)",
                           incident=inc, task_id=task["task_id"])

    # ---------------------------------------------------------------- approvals and closure
    async def on_approval_decided(self, ap: dict) -> None:
        inc = self.rt.incident(ap["incident_id"])
        if ap["status"] == "rejected":
            await self.act("completed", "approval_rejected", f"Operator rejected: {ap['title']}", incident=inc)
            if ap["action"] == "crew_dispatch":
                await self.rt.c4.cancel_own_crew(ap)
            elif ap["action"] in ("public_warning", "teaching_summary"):
                self.db.execute("UPDATE warnings SET status = 'rejected' WHERE approval_ref = ?", [ap["approval_ref"]])
            return
        who = "Approved automatically" if ap.get("decided_by") == "auto-policy" else "Operator approved"
        await self.act("active", "approval_granted", f"{who}: {ap['title']} ({ap['approval_ref']})", incident=inc)
        if ap["action"] == "energy_isolation":
            d = ap["details"]
            tid = await self.rt.send_task("C3", "energy.isolation.request",
                                          {"facility_id": d["facility_id"], "reason": d["reason"],
                                           "approval_ref": ap["approval_ref"], "requested_at": K.iso()},
                                          incident=inc, priority="P1")
            await self.act("waiting", "request_isolation", f"Asked Energy E5 for simulated isolation of {d['facility_id']}", incident=inc, task_id=tid)
        elif ap["action"] == "crew_dispatch":
            await self.handoff(self.rt.c4, "dispatch_approved", ap["title"], inc, self.rt.c4.dispatch_own_crew(ap))
        elif ap["action"] == "public_warning":
            await self.handoff(self.rt.c5, "release_warning", ap["title"], inc, self.rt.c5.release(ap))
        elif ap["action"] == "teaching_summary":
            await self.handoff(self.rt.c5, "send_teaching_summary", ap["title"], inc, self.rt.c5.send_teaching_summary(ap))

    async def on_crew_arrived(self, incident_id: str) -> None:
        """In automatic mode, close the incident once every team is on scene (simulated 'area safe' from the crew)."""
        if self.rt.settings.approval_mode != "auto":
            return
        await asyncio.sleep(self.rt.settings.auto_close_after_s)
        inc = self.rt.incident(incident_id)
        if not inc or inc["state"] == "closed":
            return
        if self.db.one("SELECT 1 AS x FROM dispatches WHERE incident_id = ? AND status = 'en_route'", [incident_id]):
            return
        if self.db.one("SELECT 1 AS x FROM approvals WHERE incident_id = ? AND status = 'pending' AND action != 'teaching_summary'", [incident_id]):
            return
        await self.act("active", "crew_confirmed_safe", f"On-scene team confirmed the area is safe (simulated) for {incident_id}", incident=inc)
        await self.close_incident(incident_id, by="automatic")

    async def close_incident(self, incident_id: str, by: str = "operator") -> dict:
        inc = self.rt.incident(incident_id)
        if not inc or inc["state"] == "closed":
            return inc
        inc = self.update_incident(incident_id, state="closed")
        who = "Team confirmed safe state" if by == "automatic" else "Operator confirmed safe state"
        await self.act("completed", "close_incident", f"{who}; {incident_id} closed", incident=inc)
        await self.rt.c4.release_incident(incident_id)
        await self.publish_waste_status(inc)
        if self.db.one("SELECT 1 AS x FROM warnings WHERE incident_id = ? AND status = 'released'", [incident_id]):
            await self.rt.c5.all_clear(incident_id)
        self.rt.spawn(self.handoff(self.rt.c5, "draft_teaching_summary", f"Prepare anonymised learning summary for {incident_id}",
                                   inc, self.rt.c5.draft_teaching_summary(incident_id)))
        return inc
