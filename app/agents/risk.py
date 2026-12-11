"""C2 Secondary Risk Prediction - emergency.secondary-risk-prediction

Predicts what could happen next (spread, collapse, gas, traffic, wider outages), and records the
evidence and uncertainty behind each prediction. Advisory only: it never triggers actions itself.
"""
from __future__ import annotations

import json

from .base import Agent

SYSTEM_PROMPT = (
    "You are C2, the Secondary Risk Prediction agent of a Smart City Emergency module (synthetic demo). "
    "Given one incident, predict SECONDARY risks: what could happen next because of it (e.g. fire spread to nearby "
    "buildings, gas leak, partial collapse, smoke exposure, secondary collisions, traffic congestion from closures, "
    "wider power or water outage). Be cautious and explain your evidence. Reply with one JSON object only: "
    '{"risks": [{"risk": str, "likelihood": number 0..1, "impact": "high|medium|low", "evidence": str, '
    '"suggested_mitigation": str}], "uncertainty": "low|medium|high", "notes": str}. Maximum 5 risks.'
)

RULES = {
    "building_fire": [
        ("Fire spreading to adjacent buildings", 0.55, "high", "Flames reported in a multi-storey residential building", "Hydrant check and crew positioning on exposed side"),
        ("Gas leak or explosion if supply lines are affected", 0.3, "high", "Residential buildings usually have gas lines", "Request simulated power isolation; keep public away"),
        ("Smoke inhalation for residents and bystanders", 0.6, "medium", "Heavy smoke reported", "Public warning for nearby residents"),
        ("Traffic congestion around the scene", 0.5, "medium", "Crews and onlookers block nearby roads", "Ask Transportation for crew route; consider evacuation routes"),
    ],
    "fire": [
        ("Fire spreading", 0.45, "high", "Open flames reported", "Hydrant check"),
        ("Smoke exposure", 0.5, "medium", "Smoke reported", "Public warning"),
    ],
    "road_accident": [
        ("Secondary collisions behind the crash site", 0.4, "medium", "Vehicles stopped at a junction", "Warn drivers; request alternative routes"),
        ("Fuel leak or vehicle fire", 0.15, "high", "Collision between vehicles", "Fire crew on standby"),
        ("Traffic congestion delaying ambulances", 0.5, "medium", "Junction partly blocked", "Ambulance route via Transportation"),
    ],
    "medical": [("Patient condition worsening before arrival", 0.35, "high", "Report mentions injury", "Prioritise ambulance reservation")],
    "suspected_smoke": [("Smouldering waste turning into an open fire", 0.25, "medium", "Worker reported smoke, not confirmed", "Hold waste collection until reviewed")],
    "water_quality": [("Residents drinking unsafe water", 0.4, "high", "Quality parameter out of range", "Advise Water; no medical claim without evidence")],
    "water_incident": [("Road damage or flooding near the asset", 0.35, "medium", "Verified water incident", "Monitor road closures from Transportation")],
    "hazmat": [("Toxic exposure spreading downwind", 0.5, "high", "Hazardous material reported", "Public warning and evacuation routes")],
    "flood": [("Flooded roads cutting off access", 0.5, "high", "Flood reported", "Request evacuation routes")],
}


def rule_predict(incident: dict) -> dict:
    items = RULES.get(incident.get("category"), [("Unknown secondary effects", 0.2, "low", "Limited information in report", "Wait for more reports")])
    risks = [{"risk": r, "likelihood": l, "impact": i, "evidence": e, "suggested_mitigation": m} for r, l, i, e, m in items]
    uncertainty = "high" if incident.get("report_count", 1) <= 1 else "medium"
    return {"risks": risks, "uncertainty": uncertainty, "notes": "Rule-based estimate from the incident category."}


def clean_prediction(data: dict | None, fallback: dict) -> tuple[dict, str]:
    if not data or not isinstance(data.get("risks"), list):
        return fallback, "rules"
    risks = []
    for r in data["risks"][:5]:
        if not isinstance(r, dict) or not isinstance(r.get("risk"), str):
            continue
        lk = r.get("likelihood")
        lk = float(lk) if isinstance(lk, (int, float)) and not isinstance(lk, bool) and 0 <= lk <= 1 else 0.3
        risks.append({
            "risk": r["risk"][:120], "likelihood": round(lk, 2),
            "impact": r.get("impact") if r.get("impact") in ("high", "medium", "low") else "medium",
            "evidence": str(r.get("evidence", ""))[:200],
            "suggested_mitigation": str(r.get("suggested_mitigation", ""))[:160],
        })
    if not risks:
        return fallback, "rules"
    unc = data.get("uncertainty") if data.get("uncertainty") in ("low", "medium", "high") else "medium"
    return {"risks": risks, "uncertainty": unc, "notes": str(data.get("notes", ""))[:300]}, "llm"


class RiskAgent(Agent):
    short = "C2"

    async def predict(self, incident_id: str) -> dict:
        inc = self.rt.incident(incident_id)
        await self.act("processing", "predict_secondary_risks", f"Analysing secondary risks for {incident_id}", incident=inc)
        facts = {k: inc.get(k) for k in ("category", "severity", "summary", "patient_count", "critical_count", "report_count", "facility_id")}
        data = await self.llm.ask_json(SYSTEM_PROMPT, "Incident:\n" + json.dumps(facts, ensure_ascii=False))
        prediction, decided_by = clean_prediction(data, rule_predict(inc))
        prediction["decided_by"] = decided_by
        prediction["predicted_at"] = inc and inc.get("updated_at")
        self.update_incident(incident_id, risks=prediction)
        top = max(prediction["risks"], key=lambda r: r["likelihood"])
        await self.act("completed", "risk_forecast",
                       f"{len(prediction['risks'])} secondary risk(s); top: {top['risk']} ({top['likelihood']:.0%}); "
                       f"uncertainty {prediction['uncertainty']} [{decided_by}]",
                       incident=inc, counterpart=self.rt.c3.wire, decided_by=decided_by)
        return prediction
