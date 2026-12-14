"""C1 Intake and Assessment - emergency.intake-assessment

Validates reports, deduplicates them through the incident registry, rates severity and hands the
incident to C3. Also receives partner reports: R20 water alerts and R26 suspected-smoke reviews.
"""
from __future__ import annotations

import json
import re
from datetime import timedelta

from .. import contracts as K
from .base import Agent

CATEGORIES = ["road_accident", "medical", "building_fire", "fire", "hazmat", "flood",
              "water_incident", "water_quality", "suspected_smoke", "other"]
FAMILIES = {
    "road_accident": "injury", "medical": "injury",
    "building_fire": "fire", "fire": "fire", "suspected_smoke": "fire",
    "water_incident": "water", "water_quality": "water", "flood": "water",
    "hazmat": "hazmat", "other": "other",
}
PRIORITY = {"critical": "P1", "major": "P2", "moderate": "P3", "minor": "P4", "info": "P4"}
DEDUP_RADIUS_M = 200
DEDUP_WINDOW_MIN = 30
VERIFY_THRESHOLD = 0.5

SYSTEM_PROMPT = (
    "You are C1, the Intake and Assessment agent of a Smart City Emergency and Crisis Response module. "
    "You classify ONE citizen emergency report (synthetic demo data). Use only facts in the report; never invent details. "
    "Reply with a single JSON object and nothing else, with keys: "
    f"category (one of {CATEGORIES}), severity (critical|major|moderate|minor|info), "
    "patient_count (integer >= 0, people injured or needing care), critical_count (integer >= 0, life-threatening), "
    "care_needs (list of short snake_case needs such as trauma, burns, smoke_inhalation, cardiac, unconscious), "
    "reliability (0..1, how specific and credible the report is), summary (one short English sentence)."
)

WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
         "واحد": 1, "اثنين": 2, "اثنان": 2, "ثلاثة": 3, "اربعة": 4, "أربعة": 4, "خمسة": 5}


def rule_assess(text: str, hint: str | None) -> dict:
    """Deterministic fallback when the LLM is not configured or fails."""
    t = text.lower()
    has = lambda *ws: any(w in t for w in ws)
    if hint in CATEGORIES:
        category = hint
    elif has("fire", "flame", "smoke", "burning", "حريق", "دخان", "نار"):
        category = "building_fire" if has("building", "floor", "apartment", "house", "مبنى", "عمارة", "شقة", "بيت") else "fire"
    elif has("crash", "collision", "collided", "accident", "حادث", "تصادم"):
        category = "road_accident"
    elif has("flood", "فيضان", "سيول"):
        category = "flood"
    elif has("gas", "chemical", "leak", "غاز", "تسرب"):
        category = "hazmat"
    elif has("injured", "unconscious", "bleeding", "heart", "مصاب", "جريح", "اغماء", "إغماء"):
        category = "medical"
    else:
        category = "other"

    injured = has("injur", "hurt", "bleeding", "unconscious", "burn", "victim", "مصاب", "جريح", "حروق", "اصابة", "إصابة")
    count = 0
    m = re.search(r"\b(\d{1,2})\s+(?:people|persons|injured|victims|casualties)", t)
    if m:
        count = int(m.group(1))
    else:
        for w, n in WORDS.items():
            if re.search(rf"\b{w}\b", t) and (injured or "people" in t):
                count = max(count, n)
    if injured and count == 0:
        count = 1
    critical = 1 if has("unconscious", "not breathing", "trapped", "cardiac", "severe", "اغماء", "إغماء", "عالق", "محاصر") else 0
    critical = min(critical, count) if count else critical

    care = []
    if category in ("road_accident",) or has("bleeding", "fracture", "نزيف", "كسر"):
        care.append("trauma")
    if has("burn", "حروق"):
        care.append("burns")
    if category in ("building_fire", "fire") and count:
        care.append("smoke_inhalation")
    if has("unconscious", "اغماء", "إغماء"):
        care.append("unconscious")
    if has("heart", "cardiac", "قلب"):
        care.append("cardiac")

    if critical or has("trapped", "inside", "flames", "explosion", "عالق", "انفجار"):
        severity = "critical"
    elif count or category in ("building_fire", "hazmat"):
        severity = "major"
    elif category == "other":
        severity = "minor"
    else:
        severity = "moderate"
    reliability = 0.55 + (0.15 if len(text) > 60 else 0) + (0.1 if count else 0)
    return {"category": category, "severity": severity, "patient_count": count, "critical_count": critical,
            "care_needs": care, "reliability": round(min(reliability, 0.9), 2),
            "summary": text.strip()[:160]}


def clean_assessment(data: dict | None, fallback: dict) -> tuple[dict, str]:
    """Validate an LLM answer field by field; anything invalid falls back to the rule value."""
    if not data:
        return fallback, "rules"
    out = dict(fallback)
    if data.get("category") in CATEGORIES:
        out["category"] = data["category"]
    if data.get("severity") in K.SEVERITIES:
        out["severity"] = data["severity"]
    for f in ("patient_count", "critical_count"):
        v = data.get(f)
        if isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= 500:
            out[f] = v
    out["critical_count"] = min(out["critical_count"], out["patient_count"]) if out["patient_count"] else out["critical_count"]
    if isinstance(data.get("care_needs"), list):
        out["care_needs"] = [str(x)[:40] for x in data["care_needs"] if isinstance(x, str) and x.strip()][:8]
    rel = data.get("reliability")
    if isinstance(rel, (int, float)) and not isinstance(rel, bool) and 0 <= rel <= 1:
        out["reliability"] = round(float(rel), 2)
    if isinstance(data.get("summary"), str) and data["summary"].strip():
        out["summary"] = data["summary"].strip()[:240]
    return out, "llm"


class IntakeAgent(Agent):
    short = "C1"

    async def assess(self, text: str, hint: str | None) -> tuple[dict, str]:
        fallback = rule_assess(text, hint)
        prompt = f"Report text: {text}\nCategory hint from the reporter (may be empty): {hint or ''}"
        data = await self.llm.ask_json(SYSTEM_PROMPT, prompt)
        return clean_assessment(data, fallback)

    def find_duplicate(self, category: str, location: dict) -> dict | None:
        family = FAMILIES.get(category, "other")
        since = K.iso(K.now() - timedelta(minutes=DEDUP_WINDOW_MIN))
        # Incidents loaded by a review scenario (/review) are test fixtures: real reports never merge into them.
        for inc in self.db.all("SELECT * FROM incidents WHERE state != 'closed' AND created_at >= ? "
                               "AND COALESCE(decided_by, '') != 'scenario-input'", [since]):
            if FAMILIES.get(inc["category"], "other") != family or inc["lat"] is None:
                continue
            if K.haversine_m(location, {"lat": inc["lat"], "lon": inc["lon"]}) <= DEDUP_RADIUS_M:
                return inc
        return None

    async def submit_report(self, text: str, location: dict, *, category_hint: str | None = None,
                            source: str = "citizen", facility_id: str | None = None,
                            scenario_id: str | None = None, reliability: float | None = None,
                            report_id: str | None = None) -> dict:
        """Main intake path for a new report. Returns {'incident': ..., 'merged': bool, 'report_id': ...}."""
        if not isinstance(text, str) or len(text.strip()) < 5:
            raise ValueError("report text is too short")
        if not K.check_type(location, "Point"):
            raise ValueError("location must be {lat, lon}")
        report_id = report_id or f"RPT-{K.new_uuid()[:8].upper()}"
        await self.act("processing", "validate_report", f"Validating report {report_id} from {source}")

        assessment, decided_by = await self.assess(text, category_hint)
        if reliability is not None:
            assessment["reliability"] = reliability

        self.db.insert("reports", {
            "report_id": report_id, "source": source, "text": text, "category_hint": category_hint,
            "lat": location["lat"], "lon": location["lon"], "reliability": assessment["reliability"],
            "report_state": "received", "received_at": K.iso(),
        }, replace=True)

        if not facility_id and FAMILIES.get(assessment["category"]) == "fire":
            # Attach a known (GIS fixture) building when the fire is reported right next to it.
            near = [f for f in self.rt.fixtures.get("facilities", [])
                    if K.haversine_m(location, {"lat": f["lat"], "lon": f["lon"]}) <= 60]
            if near:
                facility_id = near[0]["facility_id"]

        dup = self.find_duplicate(assessment["category"], location)
        if dup:
            rel = min(1.0, max(dup.get("needs", {}).get("reliability", 0.5), assessment["reliability"]) + 0.2)
            needs = {**(dup.get("needs") or {}), "reliability": round(rel, 2)}
            fields = {"report_count": dup["report_count"] + 1, "needs": needs,
                      "patient_count": max(dup["patient_count"], assessment["patient_count"]),
                      "critical_count": max(dup["critical_count"], assessment["critical_count"])}
            became_verified = dup["state"] == "received" and rel >= VERIFY_THRESHOLD
            if became_verified:
                fields["state"] = "verified"
            inc = self.update_incident(dup["incident_id"], **fields)
            self.db.update("reports", "report_id", report_id, {"incident_id": inc["incident_id"], "report_state": "verified"})
            await self.act("completed", "merge_duplicate",
                           f"Report {report_id} merged into {inc['incident_id']} ({inc['report_count']} reports, reliability {rel:.2f})",
                           incident=inc, decided_by=decided_by)
            if became_verified:
                await self.handoff(self.rt.c3, "incident_verified", f"{inc['incident_id']} verified after duplicate reports",
                                   inc, self.rt.c3.handle_new_incident(inc["incident_id"]))
            return {"incident": inc, "merged": True, "report_id": report_id}

        corr = K.new_uuid()
        scenario = scenario_id or self.rt.settings.scenario_id
        body = {"message_id": K.new_uuid(), "correlation_id": corr, "source_module": K.MODULE_ID,
                "source_agent_id": self.wire, "scenario_id": scenario, "timestamp": K.iso(),
                "location": {"lat": float(location["lat"]), "lon": float(location["lon"])},
                "category": assessment["category"], "simulated": True}
        try:
            incident_id = await self.rt.hub.create_incident(body)
        except Exception as exc:
            await self.act("error", "create_incident", f"Hub refused incident creation: {exc}")
            raise
        state = "verified" if assessment["reliability"] >= VERIFY_THRESHOLD else "received"
        now = K.iso()
        self.db.insert("incidents", {
            "incident_id": incident_id, "correlation_id": corr, "scenario_id": scenario,
            "category": assessment["category"], "severity": assessment["severity"],
            "priority": PRIORITY[assessment["severity"]], "state": state,
            "lat": location["lat"], "lon": location["lon"], "facility_id": facility_id,
            "summary": assessment["summary"], "report_count": 1,
            "patient_count": assessment["patient_count"], "critical_count": assessment["critical_count"],
            "care_needs": assessment["care_needs"],
            "needs": {"reliability": assessment["reliability"], "source_kind": source},
            "decided_by": decided_by, "created_at": now, "updated_at": now,
        })
        self.db.update("reports", "report_id", report_id, {"incident_id": incident_id,
                                                          "report_state": "verified" if state == "verified" else "received"})
        inc = self.rt.incident(incident_id)
        await self.act("completed", "assess_report",
                       f"{incident_id}: {assessment['category']}, severity {assessment['severity']}, "
                       f"{assessment['patient_count']} patient(s), reliability {assessment['reliability']} [{decided_by}]",
                       incident=inc, decided_by=decided_by)
        if state == "verified":
            self.rt.spawn(self.handoff(self.rt.c3, "incident_verified",
                                       f"{incident_id} verified ({assessment['severity']})", inc,
                                       self.rt.c3.handle_new_incident(incident_id)))
        else:
            await self.act("waiting", "await_confirmation",
                           f"{incident_id} kept as 'received': reliability below {VERIFY_THRESHOLD}, waiting for more reports", incident=inc)
        return {"incident": inc, "merged": False, "report_id": report_id}

    # ---------------------------------------------------------- R26 (Waste B2 -> C1)
    async def handle_report_review(self, env: dict) -> None:
        p = env["payload"]
        existing = self.db.one("SELECT * FROM tasks WHERE task_id = ? AND direction = 'in'", [env["task_id"]])
        if existing:  # retry of the same task: never create a second incident
            return
        self.db.insert("tasks", {"task_id": env["task_id"], "direction": "in", "relationship_id": "R26",
                                 "task_type": p["task_type"], "counterpart_module": env["source_module"], "agent_id": "C1",
                                 "incident_id": None, "correlation_id": env["correlation_id"], "status": "requested",
                                 "request": p, "created_at": K.iso(), "updated_at": K.iso()})
        location = env.get("location")
        if not K.check_type(location, "Point"):
            await self.rt.ack(env, "C1", False, "INVALID_INPUT")
            return
        await self.rt.ack(env, "C1", True)
        await self.act("processing", "review_partner_report", f"Waste report {p['report_id']} ({p['category']}) under review")
        res = await self.submit_report(
            f"Waste worker report {p['report_id']}: suspected {p['category']} near a waste bin (not a confirmed fire).",
            location, category_hint="suspected_smoke", source="waste", reliability=float(p["reliability"]),
            scenario_id=env.get("scenario_id"), report_id=p["report_id"])
        inc = res["incident"]
        self.update_incident(inc["incident_id"], needs={**(inc.get("needs") or {}), "waste_report_id": p["report_id"]})
        report_state = "verified" if p["reliability"] >= VERIFY_THRESHOLD else "received"
        self.db.update("tasks", "task_id", env["task_id"], {"incident_id": inc["incident_id"]})
        await self.rt.complete(env, "C1", {"report_id": p["report_id"], "incident_ref": inc["incident_id"], "report_state": report_state})
        await self.rt.c3.publish_waste_status(self.rt.incident(inc["incident_id"]))

    # ---------------------------------------------------------- R20 (Water W1/W2 -> C1)
    async def on_partner_alert(self, env: dict) -> None:
        p, name = env["payload"], env["event_type"]
        if name == "water.quality.alert":
            text = (f"Water quality alert in {p['zone_id']}: {p['parameter']} = {p['measured_value']} {p['unit']} "
                    f"(severity {p['severity']}). No medical need reported.")
            category = "water_quality"
        else:
            text = f"Verified water incident on {p['asset_id']} in {p['zone_id']}: {p['category']} (severity {p['severity']})."
            category = "water_incident"
        location = env.get("location") or {"lat": 31.53, "lon": 35.10}
        await self.act("processing", "partner_alert", f"{name} from {env['source_agent_id']}: {text}")
        res = await self.submit_report(text, location, category_hint=category, source="water",
                                       reliability=0.8, scenario_id=env.get("scenario_id"))
        inc = res["incident"]
        if not res["merged"] and p.get("severity") in K.SEVERITIES:
            self.update_incident(inc["incident_id"], severity=p["severity"], priority=PRIORITY[p["severity"]],
                                 needs={**(inc.get("needs") or {}), "partner_payload": p})
