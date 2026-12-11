"""Local mock partners - OFFLINE DEVELOPMENT ONLY.

Plays the role of Transportation (T2/T5), Healthcare (H1/H4/H5), Energy (E1/E5), Water (W1/W2),
Waste (B2/B5) and Education (ED1) so the Emergency team can build and demo the full message
lifecycle before the real Hub and partner apps exist. Behaviour follows the shared contracts and the
joint acceptance rules, but a passed mock test is NOT a passed integration test.
Disabled automatically when HUB_URL is set.
"""
from __future__ import annotations

import asyncio
import json
import math
from datetime import timedelta
from pathlib import Path
from typing import TYPE_CHECKING

from . import contracts as K

if TYPE_CHECKING:  # pragma: no cover
    from .runtime import Runtime

FIX = json.loads((Path(__file__).resolve().parent / "fixtures" / "partner_mock_fixtures.json").read_text(encoding="utf-8"))
TERMINAL = {"rejected", "completed", "failed", "cancelled"}


class MockPartners:
    def __init__(self, rt: "Runtime"):
        self.rt = rt
        self.road_version = 1
        self.closed: set[str] = set()
        self.energy = {k: dict(v) for k, v in FIX["energy"].items()}
        self.flags = {"energy_operator_approves": True, "hydrant_stale": False, "no_route": False}
        self.next_health_mode = "normal"
        self.health_plans: dict[str, dict] = {}   # incident_id -> plan info
        self._replies: dict[str, asyncio.Queue] = {}
        self._plan_seq = 0

    # ---------------------------------------------------------------- helpers
    @property
    def delay(self) -> float:
        return self.rt.settings.mock_delay_s

    def env(self, who: str, message_type: str, payload: dict, *, corr: str, scenario: str, rid: str | None,
            event_type: str | None = None, task_id: str | None = None, incident_id: str | None = None,
            status: str | None = None, location: dict | None = None, priority: str | None = None) -> dict:
        module, agent_id = K.PARTNER_AGENTS[who]
        e = K.envelope(message_type=message_type, source_agent=agent_id, target_module="emergency", payload=payload,
                       correlation_id=corr, scenario_id=scenario, relationship_id=rid, event_type=event_type,
                       task_id=task_id, incident_id=incident_id, status=status, location=location, priority=priority)
        e["source_module"] = module
        return e

    async def deliver(self, env: dict) -> None:
        await self.rt.receive(env)

    async def respond(self, request: dict, who: str, status: str, result: dict | None = None, reason: str | None = None) -> None:
        payload = {"task_type": request["payload"]["task_type"], **(result or {})}
        if reason:
            payload["reason_code"] = reason
        mtype = "task_ack" if status in ("accepted", "rejected") else "task_status"
        await self.deliver(self.env(who, mtype, payload, corr=request["correlation_id"], scenario=request["scenario_id"],
                                    rid=request["relationship_id"], task_id=request["task_id"],
                                    incident_id=request.get("incident_id"), status=status))

    async def request(self, who: str, task_type: str, fields: dict, *, incident: dict | None, rid: str,
                      location: dict | None = None) -> dict | None:
        """Partner sends a task to Emergency and waits for our terminal reply."""
        corr = incident["correlation_id"] if incident else K.new_uuid()
        scenario = incident["scenario_id"] if incident else self.rt.settings.scenario_id
        task_id = K.new_uuid()
        q: asyncio.Queue = asyncio.Queue()
        self._replies[task_id] = q
        await self.deliver(self.env(who, "task_request", {"task_type": task_type, **fields}, corr=corr, scenario=scenario,
                                    rid=rid, task_id=task_id, incident_id=incident["incident_id"] if incident else None,
                                    location=location))
        try:
            while True:
                reply = await asyncio.wait_for(q.get(), timeout=30)
                if reply["status"] in TERMINAL:
                    return reply
        except asyncio.TimeoutError:
            return None
        finally:
            self._replies.pop(task_id, None)

    async def event(self, who: str, event_type: str, payload: dict, *, incident: dict | None, rid: str | None,
                    location: dict | None = None) -> None:
        corr = incident["correlation_id"] if incident else K.new_uuid()
        scenario = incident["scenario_id"] if incident else self.rt.settings.scenario_id
        await self.deliver(self.env(who, "event", payload, corr=corr, scenario=scenario, rid=rid, event_type=event_type,
                                    incident_id=incident["incident_id"] if incident else None, location=location))

    # ---------------------------------------------------------------- messages from Emergency
    async def on_message(self, env: dict) -> None:
        mtype, name = env["message_type"], K.contract_name(env)
        if mtype in ("task_ack", "task_status"):
            q = self._replies.get(env.get("task_id"))
            if q:
                await q.put(env)
            return
        await asyncio.sleep(self.delay)
        if mtype == "task_request":
            handler = {
                "transportation.route.plan": self._route_plan,
                "transportation.evacuation.plan": self._evacuation_plan,
                "energy.isolation.request": self._isolation,
                "water.hydrant.assess": self._hydrant,
            }.get(name)
            if handler:
                await handler(env)
        elif mtype == "event" and name == "emergency.incident.verified":
            await self._healthcare_flow(env)

    # ---------------------------------------------------------------- Transportation T5 / T2
    def _route_geometry(self, o: dict, d: dict, avoid: bool) -> dict:
        mid_lat, mid_lon = (o["lat"] + d["lat"]) / 2, (o["lon"] + d["lon"]) / 2
        dlat, dlon = d["lat"] - o["lat"], d["lon"] - o["lon"]
        k = (0.18 if not avoid else -0.35)
        bend = [mid_lon - dlat * k, mid_lat + dlon * k]
        return {"type": "LineString", "coordinates": [[o["lon"], o["lat"]], bend, [d["lon"], d["lat"]]]}

    async def _route_plan(self, req: dict) -> None:
        p = req["payload"]
        if self.flags["no_route"]:
            await self.respond(req, "T5", "accepted")
            await self.respond(req, "T5", "failed", reason="NO_ROUTE")
            return
        await self.respond(req, "T5", "accepted")
        await asyncio.sleep(self.delay)
        avoid = bool(p.get("avoid_segment_ids")) or bool(self.closed)
        geom = self._route_geometry(p["origin"], p["destination"], avoid)
        dist = K.haversine_m(p["origin"], p["destination"]) * (1.6 if avoid else 1.3)
        await self.respond(req, "T5", "completed", {
            "route_id": f"ROUTE-{K.new_uuid()[:6].upper()}", "geometry": geom, "eta_s": max(60, int(dist / 9)),
            "road_state_version": self.road_version, "valid_until": K.in_minutes(10)})

    async def _evacuation_plan(self, req: dict) -> None:
        p = req["payload"]
        await self.respond(req, "T5", "accepted")
        routes = []
        for s in p["destinations"]:
            geom = self._route_geometry(p["origin"], s, False)
            routes.append({"destination_id": s["stop_id"], "route_id": f"EVR-{K.new_uuid()[:6].upper()}", "geometry": geom,
                           "eta_s": max(60, int(K.haversine_m(p["origin"], s) * 1.3 / 1.4))})
        if not routes:
            await self.respond(req, "T5", "failed", reason="NO_ROUTE")
            return
        routes.sort(key=lambda r: r["eta_s"])
        await self.respond(req, "T5", "completed", {"routes": routes, "road_state_version": self.road_version,
                                                    "valid_until": K.in_minutes(15)})

    async def road_closed(self, segment_id: str = "SEG-DEMO-01") -> None:
        seg = next(s for s in FIX["road_segments"] if s["segment_id"] == segment_id)
        self.road_version += 1
        self.closed.add(segment_id)
        c = seg["geometry"]["coordinates"][0]
        await self.event("T2", "transportation.road.closed", {
            "segment_id": segment_id, "effective_from": K.iso(), "road_state_version": self.road_version,
            "approval_ref": f"APR-T2-{K.new_uuid()[:6].upper()}", "effective_until": K.in_minutes(60),
            "geometry": seg["geometry"]}, incident=None, rid="R05", location={"lat": c[1], "lon": c[0]})

    async def road_reopened(self, segment_id: str = "SEG-DEMO-01") -> None:
        seg = next(s for s in FIX["road_segments"] if s["segment_id"] == segment_id)
        self.road_version += 1
        self.closed.discard(segment_id)
        c = seg["geometry"]["coordinates"][0]
        await self.event("T2", "transportation.road.reopened", {
            "segment_id": segment_id, "effective_from": K.iso(), "road_state_version": self.road_version,
            "approval_ref": f"APR-T2-{K.new_uuid()[:6].upper()}"}, incident=None, rid="R05", location={"lat": c[1], "lon": c[0]})

    # ---------------------------------------------------------------- Healthcare H1 / H4 / H5 (R11)
    def _nearest_hospital(self, inc: dict) -> dict:
        return min(FIX["hospitals"], key=lambda h: K.haversine_m({"lat": inc["lat"], "lon": inc["lon"]}, h))

    async def _healthcare_flow(self, env: dict) -> None:
        mode, self.next_health_mode = self.next_health_mode, "normal"
        inc = self.rt.incident(env.get("incident_id"))
        if not inc:
            return
        p = env["payload"]
        await self.event("H1", "healthcare.medical.requirements", {
            "patient_count": p["patient_count"], "care_needs": p["care_needs"] or ["general_assessment"],
            "assessment_state": "structured", "source_ref": "FIX-MED-01"}, incident=inc, rid="R11")
        await asyncio.sleep(self.delay)
        self._plan_seq += 1
        plan = {"plan_id": f"PLAN-DEMO-{self._plan_seq:02d}", "version": 1}
        self.health_plans[inc["incident_id"]] = plan
        reply = await self.request("H4", "emergency.resource.reserve", {
            "plan_id": plan["plan_id"], "plan_version": 1, "resource_type": "ambulance", "requested_until": K.in_minutes(15)},
            incident=inc, rid="R11")
        if not reply or reply["status"] != "completed":
            return
        plan["reservation_id"] = reply["payload"]["reservation_id"]
        await asyncio.sleep(self.delay)
        await self._publish_plan(inc, plan)
        if mode == "road-medical":
            # SCN-road-medical: road closes before dispatch -> stale dispatch blocked -> invalidate -> replan -> dispatch
            await asyncio.sleep(self.delay)
            await self.road_closed("SEG-DEMO-01")
            await asyncio.sleep(self.delay)
            stale = await self._dispatch(inc, plan)  # uses old road version: Emergency must reject STALE_DATA
            if stale and stale["status"] == "rejected":
                await self.event("H5", "healthcare.transport.invalidated", {
                    "plan_id": plan["plan_id"], "plan_version": plan["version"], "reservation_id": plan["reservation_id"],
                    "reason_code": "STALE_DATA"}, incident=inc, rid="R11")
                await asyncio.sleep(self.delay)
                plan["version"] += 1
                reply = await self.request("H4", "emergency.resource.reserve", {
                    "plan_id": plan["plan_id"], "plan_version": plan["version"], "resource_type": "ambulance",
                    "requested_until": K.in_minutes(15)}, incident=inc, rid="R11")
                if not reply or reply["status"] != "completed":
                    return
                plan["reservation_id"] = reply["payload"]["reservation_id"]
                await self._publish_plan(inc, plan)
        await asyncio.sleep(self.delay)
        result = await self._dispatch(inc, plan)
        if result and result["status"] == "completed":
            plan["dispatch_id"] = result["payload"]["dispatch_id"]
            await asyncio.sleep(self.rt.settings.crew_demo_duration_s + 2 * self.delay)
            await self.event("H5", "healthcare.handover.completed", {
                "plan_id": plan["plan_id"], "plan_version": plan["version"], "dispatch_id": plan["dispatch_id"],
                "facility_id": plan["facility_id"], "completed_at": K.iso()}, incident=inc, rid="R11")

    async def _publish_plan(self, inc: dict, plan: dict) -> None:
        hosp = self._nearest_hospital(inc)
        plan.update(facility_id=hosp["facility_id"], route_id=f"ROUTE-H-{K.new_uuid()[:6].upper()}",
                    road_state_version=self.road_version, approval_ref=f"APR-H5-{K.new_uuid()[:6].upper()}")
        await self.event("H5", "healthcare.transport.plan", {
            "plan_id": plan["plan_id"], "plan_version": plan["version"], "facility_id": hosp["facility_id"],
            "route_id": plan["route_id"], "eta_s": 420, "road_state_version": plan["road_state_version"],
            "reception_status": "confirmed", "reservation_id": plan["reservation_id"],
            "approval_ref": plan["approval_ref"], "valid_until": K.in_minutes(10)}, incident=inc, rid="R11")

    async def _dispatch(self, inc: dict, plan: dict) -> dict | None:
        return await self.request("H5", "emergency.resource.dispatch", {
            "reservation_id": plan["reservation_id"], "plan_id": plan["plan_id"], "plan_version": plan["version"],
            "approval_ref": plan["approval_ref"], "route_id": plan["route_id"],
            "road_state_version": plan["road_state_version"]}, incident=inc, rid="R11")

    async def duplicate_reservation(self, incident_id: str) -> dict | None:
        """Negative test (SCN-medical-01): second reservation for the same plan must be rejected (CONFLICT)."""
        inc = self.rt.incident(incident_id)
        plan = self.health_plans.get(incident_id)
        if not inc or not plan:
            return None
        return await self.request("H4", "emergency.resource.reserve", {
            "plan_id": plan["plan_id"], "plan_version": plan["version"], "resource_type": "ambulance",
            "requested_until": K.in_minutes(15)}, incident=inc, rid="R11")

    # ---------------------------------------------------------------- Energy E5 / E1 (R16)
    async def _isolation(self, req: dict) -> None:
        p = req["payload"]
        fac = self.energy.get(p["facility_id"])
        if not fac:
            await self.respond(req, "E5", "rejected", reason="INVALID_INPUT")
            return
        if fac["protected"]:
            await self.respond(req, "E5", "rejected", reason="REJECTED")  # protected / critical load
            return
        if not p["approval_ref"].startswith("APR-") or not self.flags["energy_operator_approves"]:
            await self.respond(req, "E5", "rejected", reason="APPROVAL_REQUIRED")
            return
        await self.respond(req, "E5", "accepted")
        await asyncio.sleep(self.delay)
        fac.update(supply_state="unavailable", available_kw=0)
        await self.respond(req, "E5", "completed", {
            "facility_id": p["facility_id"], "isolation_state": "simulated_isolated", "effective_at": K.iso(),
            "approval_ref": f"APR-E5-{K.new_uuid()[:6].upper()}", "source_ref": fac["source_ref"]})
        await asyncio.sleep(self.delay)
        inc = self.rt.incident(req.get("incident_id"))
        await self.event("E1", "energy.supply.status", {
            "facility_id": p["facility_id"], "supply_state": fac["supply_state"], "backup_state": fac["backup_state"],
            "available_kw": fac["available_kw"], "observed_at": K.iso(), "valid_until": K.in_minutes(10),
            "source_ref": fac["source_ref"]}, incident=inc, rid="R16")

    # ---------------------------------------------------------------- Water W1 / W2 (R20)
    async def _hydrant(self, req: dict) -> None:
        p = req["payload"]
        await self.respond(req, "W1", "accepted")
        if self.flags["hydrant_stale"]:
            await self.respond(req, "W1", "failed", reason="STALE_DATA")
            return
        found = []
        for h in FIX["hydrants"]:
            if K.haversine_m(p["incident_point"], h["location"]) <= p["radius_m"]:
                found.append({"hydrant_id": h["hydrant_id"], "location": h["location"], "pressure_kpa": h["pressure_kpa"],
                              "observed_at": K.iso(K.now() - timedelta(minutes=1)), "valid_until": K.in_minutes(10)})
        await self.respond(req, "W1", "completed", {"hydrants": found, "observed_at": K.iso(K.now() - timedelta(minutes=1)),
                                                    "valid_until": K.in_minutes(10), "source_ref": "FIX-HYDRANT-01"})

    async def water_quality_alert(self) -> None:
        await self.event("W2", "water.quality.alert", {
            "zone_id": "ZONE-DEMO-01", "parameter": "turbidity", "measured_value": 7.5, "unit": "NTU",
            "severity": "major", "observed_at": K.iso(), "source_ref": "FIX-WATER-QUALITY-01"},
            incident=None, rid="R20", location={"lat": 31.5315, "lon": 35.0985})

    # ---------------------------------------------------------------- Waste B2 (R26)
    async def bin_smoke(self) -> dict | None:
        return await self.request("B2", "emergency.report.review", {
            "report_id": f"WR-{K.new_uuid()[:6].upper()}", "source_ref": "FIX-WASTE-SMOKE-01", "category": "smoke",
            "observed_at": K.iso(), "reliability": 0.6}, incident=None, rid="R26", location={"lat": 31.5372, "lon": 35.0942})
