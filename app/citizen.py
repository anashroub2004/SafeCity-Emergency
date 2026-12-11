"""Citizen-facing view of one incident: plain-language progress, ETA, map data and a simple
'behind the scenes' summary of the agents and the city services involved."""
from __future__ import annotations

import math
import re

from . import contracts as K

AGENT_INFO = {
    "C1": ("Report check", "Checks your report, merges duplicates and rates how serious it is"),
    "C2": ("Risk forecast", "Predicts what could happen next, like fire spreading"),
    "C3": ("Coordinator", "Plans the response and asks other city services for help"),
    "C4": ("Dispatch", "Picks the nearest free team and tracks it on the way"),
    "C5": ("Public alerts", "Prepares one warning for everyone nearby, after human approval"),
}
ACTION_TEXT = {
    "notify_healthcare": "medical help", "crew_dispatch": "an emergency team", "energy_isolation": "a safe power cut-off",
    "hydrant_assessment": "a water hydrant check", "public_warning": "a warning for neighbours",
    "evacuation_routes": "safe evacuation routes", "waste_collection_hold": "pausing waste collection",
}
SERVICE_NAMES = {"transportation": "Transportation", "healthcare": "Healthcare", "energy": "Energy",
                 "water": "Water", "waste": "Waste", "education": "Education"}
# Friendly text per contract name: (when we send, when we receive)
MESSAGE_TEXT = {
    "transportation.route.plan": ("Asked for the fastest route", "Fastest route received"),
    "transportation.evacuation.plan": ("Asked for evacuation routes", "Evacuation routes received"),
    "transportation.road.closed": (None, "Road closure reported, route updated"),
    "transportation.road.reopened": (None, "Road reopened"),
    "emergency.incident.verified": ("Hospital team notified", None),
    "healthcare.medical.requirements": (None, "Medical needs assessed"),
    "emergency.resource.reserve": ("Ambulance reserved", "Ambulance requested"),
    "healthcare.transport.plan": (None, "Hospital ready to receive"),
    "emergency.resource.dispatch": ("Ambulance dispatched", "Ambulance dispatch approved"),
    "healthcare.handover.completed": (None, "Patient handed over at hospital"),
    "energy.isolation.request": ("Asked to cut power safely", "Power cut off safely"),
    "energy.supply.status": (None, "Power status confirmed"),
    "water.hydrant.assess": ("Asked about nearby hydrants", "Hydrant water pressure confirmed"),
    "emergency.incident.status": ("Waste collection paused", None),
    "emergency.teaching.summary": ("Lessons shared with students", None),
}


ACTION_SERVICE = {"notify_healthcare": "healthcare", "crew_dispatch": "transportation", "evacuation_routes": "transportation",
                  "energy_isolation": "energy", "hydrant_assessment": "water", "waste_collection_hold": "waste"}


def plain(text: str) -> str:
    """Remove technical tokens (approval refs, decision tags) from an agent summary for citizens."""
    text = re.sub(r"\s*\(?APR-[A-Z0-9-]+\)?", "", text or "")
    text = re.sub(r"\s*\[(?:llm|rules|llm\+rules)\]", "", text)
    text = text.replace(" (simulated)", "").replace("SIMULATED ", "")
    text = text.strip(" ;-")
    return text[:1].upper() + text[1:]


def build_status(rt, incident_id: str) -> dict | None:
    db = rt.db
    inc = rt.incident(incident_id)
    if not inc:
        return None
    acts = db.all("SELECT * FROM activity WHERE incident_id = ? ORDER BY id", [incident_id])
    dispatches = db.all("SELECT * FROM dispatches WHERE incident_id = ? ORDER BY dispatched_at", [incident_id])
    pending = db.all("SELECT * FROM approvals WHERE incident_id = ? AND status = 'pending'", [incident_id])
    positions = db.all("SELECT * FROM positions WHERE incident_id = ?", [incident_id])
    warnings = db.all("SELECT * FROM warnings WHERE incident_id = ? AND status IN ('released', 'all_clear')", [incident_id])
    routes = {}
    for r in db.all("SELECT * FROM routes WHERE incident_id = ? ORDER BY created_at", [incident_id]):
        routes[r["resource_id"]] = r  # latest route per resource

    # ---- steps
    state = inc["state"]
    plan = inc.get("plan") or {}
    en_route = [d for d in dispatches if d["status"] == "en_route"]
    arrived = [d for d in dispatches if d["status"] in ("arrived", "completed")]
    crew_waiting = [a for a in pending if a["action"] == "crew_dispatch"]
    assessed = state in ("verified", "responding", "closed")
    planned = bool(plan.get("actions")) or state == "closed"
    sev = inc.get("severity") or "unknown"

    def step(key, title, status, detail=""):
        return {"key": key, "title": title, "status": status, "detail": detail}

    steps = [step("received", "Report received", "done", f"Reference {incident_id}")]
    steps.append(step("assessed", "Emergency assessed", "done" if assessed else "active",
                      f"Severity: {sev}" + (f" · {inc['patient_count']} {'person' if inc['patient_count'] == 1 else 'people'} hurt" if inc.get("patient_count") else "")
                      if assessed else "Checking your report"))
    actions = [ACTION_TEXT.get(a, a) for a in plan.get("actions", [])]
    steps.append(step("planned", "Response planned", "done" if planned else ("active" if assessed else "todo"),
                      ("Arranging " + ", ".join(actions)) if actions else ""))
    if arrived:
        way = step("on_the_way", "Help on the way", "done", "")
    elif en_route:
        way = step("on_the_way", "Help on the way", "active", "")
    elif crew_waiting:
        way = step("on_the_way", "Help on the way", "waiting", "Waiting for the emergency operator to approve the team")
    else:
        way = step("on_the_way", "Help on the way", "active" if planned and state != "closed" else ("done" if state == "closed" else "todo"), "")
    steps.append(way)
    steps.append(step("arrived", "Help arrived", "done" if arrived or state == "closed" else "todo"))
    steps.append(step("resolved", "Resolved", "done" if state == "closed" else "todo",
                      "The emergency operator confirmed the area is safe" if state == "closed" else ""))

    # ---- ETA (demo crews move along the route in CREW_DEMO_DURATION_S)
    eta_min = None
    if en_route:
        d = en_route[0]
        r = routes.get(d["resource_id"])
        start = K.parse_time(d["dispatched_at"])
        if r and start:
            progress = min(1.0, (K.now() - start).total_seconds() / max(rt.settings.crew_demo_duration_s, 1))
            eta_min = max(1, math.ceil(r["eta_s"] * (1 - progress) / 60))
        res = db.one("SELECT name FROM resources WHERE resource_id = ?", [d["resource_id"]])
        label = (res["name"].split(" (")[0] if res else d["resource_id"])
        way["detail"] = f"{label} is coming" + (f" · about {eta_min} min" if eta_min else "")
    if arrived:
        way["detail"] = f"{len(arrived)} team(s) reached you"

    if state == "closed":
        headline, tone = "Resolved. Thank you for reporting.", "ok"
    elif arrived:
        headline, tone = "Help has arrived", "ok"
    elif en_route:
        headline, tone = "Help is on the way" + (f" · about {eta_min} min" if eta_min else ""), "active"
    elif crew_waiting:
        headline, tone = "Response ready, waiting for operator approval", "wait"
    elif planned:
        headline, tone = "Help is being arranged", "active"
    elif state == "received":
        headline, tone = "We received your report and are checking it", "wait"
    else:
        headline, tone = "Checking your report", "active"

    # ---- agents (behind the scenes)
    latest = {}
    for a in acts:
        latest[K.SHORT.get(a["agent_id"])] = a
    agents = []
    for short, (name, role) in AGENT_INFO.items():
        a = latest.get(short)
        st = a["status"] if a else "idle"
        if st == "sending":  # handed work to the next agent: done from the citizen's point of view
            st = "completed"
        agents.append({"short": short, "name": name, "role": role, "status": st,
                       "summary": plain(a["summary"]) if a else "", "decided_by": a.get("decided_by") if a else None,
                       "at": a["created_at"] if a else None})

    # ---- city services involved (from the real Hub messages of this incident)
    services: dict[str, dict] = {}
    msgs = db.all("SELECT direction, name, message_type, status, source_agent_id, target_module, created_at FROM messages "
                  "WHERE correlation_id = ? AND (name != 'emergency.crew.position' OR name IS NULL) ORDER BY created_at, rowid",
                  [inc["correlation_id"]])
    for m in msgs:
        module = m["target_module"] if m["direction"] == "out" else (m["source_agent_id"] or "").split(".")[0]
        if module not in SERVICE_NAMES:
            continue
        texts = MESSAGE_TEXT.get(m["name"])
        if not texts:
            continue
        text = None
        if m["message_type"] in ("event", "task_request"):
            text = texts[0] if m["direction"] == "out" else texts[1]
        elif m["message_type"] == "task_status" and m["status"] == "completed":
            text = texts[1] if m["direction"] == "in" else texts[0]
        elif m["status"] in ("rejected", "failed"):
            text = "Request could not be completed"
        if text:
            services[module] = {"name": SERVICE_NAMES[module], "note": text, "at": m["created_at"]}

    # services that the plan needs but that have not been contacted yet
    for action in plan.get("actions", []):
        module = ACTION_SERVICE.get(action)
        if module and module not in services and state != "closed":
            waiting = any(a["action"] == action for a in pending)
            services[module] = {"name": SERVICE_NAMES[module], "note": "Waiting for operator approval" if waiting else "Planned", "at": None}

    # ---- map
    risks = (inc.get("risks") or {}).get("risks", [])
    hydrants = db.one("SELECT payload FROM external_state WHERE key = ?", [f"hydrants:{incident_id}"])
    return {
        "incident_id": incident_id, "category": inc["category"], "severity": sev, "state": state,
        "summary": inc.get("summary"), "created_at": inc["created_at"],
        "location": {"lat": inc["lat"], "lon": inc["lon"]},
        "headline": headline, "tone": tone, "eta_min": eta_min, "steps": steps,
        "agents": agents, "services": list(services.values()),
        "risks": [{"risk": r["risk"], "likelihood": r["likelihood"]} for r in risks[:3]],
        "warning": ({"text": warnings[0]["message"].split("\n\n")[-1], "radius_m": warnings[0]["radius_m"], "status": warnings[0]["status"]}
                    if warnings else None),
        "crews": [{"id": p["object_id"], "lat": p["lat"], "lon": p["lon"], "status": p["status"]} for p in positions],
        "routes": [{"resource_id": k, "geometry": v["geometry"]} for k, v in routes.items()
                   if any(d["resource_id"] == k and d["status"] == "en_route" for d in dispatches)],
        "hydrants": (hydrants["payload"].get("hydrants", []) if hydrants else []),
        "llm": rt.llm.enabled,
    }


DECISION_TEXT = {"crew_dispatch": "Send emergency team", "energy_isolation": "Cut power to the building",
                 "public_warning": "Warn residents nearby", "teaching_summary": "Share lessons with Education"}


def build_admin(rt) -> dict:
    """Read-only monitoring view for the admin panel."""
    db = rt.db
    today = K.now().strftime("%Y-%m-%d")
    incidents = db.all("SELECT * FROM incidents ORDER BY created_at DESC LIMIT 25")
    rows = []
    for inc in incidents:
        st = build_status(rt, inc["incident_id"])
        rows.append({"incident_id": inc["incident_id"], "category": inc["category"], "severity": inc["severity"], "state": inc["state"],
                     "label": st["headline"], "tone": st["tone"], "created_at": inc["created_at"], "report_count": inc["report_count"],
                     "patient_count": inc["patient_count"], "lat": inc["lat"], "lon": inc["lon"], "summary": inc["summary"]})
    resources = db.all("SELECT * FROM resources ORDER BY resource_type, resource_id")
    dispatches = db.all("SELECT * FROM dispatches WHERE status = 'en_route'")
    approvals = db.all("SELECT * FROM approvals ORDER BY created_at DESC LIMIT 20")
    names = {s: n for s, (n, _) in AGENT_INFO.items()}
    activity = []
    for a in db.all("SELECT * FROM activity WHERE action NOT IN ('startup', 'reset', 'task_accepted') "
                    "AND summary NOT LIKE 'Received from %' ORDER BY id DESC LIMIT 40"):
        short = K.SHORT.get(a["agent_id"], "")
        activity.append({"agent": names.get(short, a["agent_id"]), "short": short, "status": a["status"], "summary": plain(a["summary"]),
                         "incident_id": a["incident_id"], "at": a["created_at"], "ai": bool(a["decided_by"] and "llm" in a["decided_by"])})
    services: dict[str, dict] = {}
    for m in db.all("SELECT direction, name, message_type, status, source_agent_id, target_module, created_at FROM messages "
                    "WHERE name != 'emergency.crew.position' ORDER BY created_at, rowid"):
        module = m["target_module"] if m["direction"] == "out" else (m["source_agent_id"] or "").split(".")[0]
        texts = MESSAGE_TEXT.get(m["name"])
        if module in SERVICE_NAMES and texts:
            text = texts[0] if m["direction"] == "out" else texts[1]
            if m["message_type"] == "task_ack":
                continue
            if m["status"] in ("rejected", "failed"):
                text = "Request could not be completed"
            if text:
                services[module] = {"note": text, "at": m["created_at"],
                                    "count": services.get(module, {}).get("count", 0) + 1}
    return {
        "kpis": {
            "active": sum(1 for i in incidents if i["state"] != "closed"),
            "on_the_way": len(dispatches),
            "available": sum(1 for r in resources if r["status"] == "available"),
            "reports_today": db.one("SELECT COUNT(*) AS n FROM reports WHERE received_at LIKE ?", [f"{today}%"])["n"],
            "auto_decisions": sum(1 for a in approvals if a.get("decided_by") == "auto-policy"),
            "alerts": db.one("SELECT COUNT(*) AS n FROM warnings WHERE status = 'released'")["n"],
        },
        "incidents": rows,
        "teams": [{"id": r["resource_id"], "name": r["name"], "type": r["resource_type"], "status": r["status"], "lat": r["lat"], "lon": r["lon"]}
                  for r in resources],
        "routes": [{"resource_id": r["resource_id"], "geometry": r["geometry"]} for r in
                   (db.one("SELECT * FROM routes WHERE route_id = ?", [d["route_id"]]) for d in dispatches) if r],
        "activity": activity,
        "decisions": [{"action": DECISION_TEXT.get(a["action"], a["action"]), "title": a["title"], "status": a["status"],
                       "by": a.get("decided_by") or ("waiting" if a["status"] == "pending" else ""), "incident_id": a["incident_id"],
                       "at": a.get("decided_at") or a["created_at"]} for a in approvals],
        "services": [{"name": SERVICE_NAMES[k], **v} for k, v in services.items()],
        "alerts": build_alerts(rt)["alerts"],
        "system": {"hub": rt.hub.status()["mode"], "hub_connected": rt.hub.status()["connected"],
                   "llm": rt.llm.status()["provider"], "llm_model": rt.llm.status()["model"], "approval_mode": rt.settings.approval_mode},
    }


def build_alerts(rt, lat: float | None = None, lon: float | None = None) -> dict:
    """Public emergency alerts for the citizen app: one message to everyone in the warning radius.

    Active (released) warnings are returned with the distance from the citizen's position; all-clear messages
    stay visible for 30 minutes so people also learn that the danger is over. Simulated broadcast only.
    """
    rows = rt.db.all(
        "SELECT w.*, i.lat AS ilat, i.lon AS ilon, i.category, i.severity, i.state FROM warnings w "
        "JOIN incidents i ON i.incident_id = w.incident_id WHERE w.status IN ('released', 'all_clear') "
        "ORDER BY COALESCE(w.released_at, w.created_at) DESC LIMIT 20")
    now = K.now()
    alerts = []
    for w in rows:
        if w["status"] == "all_clear":
            cleared = K.parse_time(w.get("cleared_at") or w["created_at"])
            if (now - cleared).total_seconds() > 1800:
                continue
        ar, _, en = (w["message"] or "").partition("\n\n")
        dist = round(K.haversine_m({"lat": lat, "lon": lon}, {"lat": w["ilat"], "lon": w["ilon"]})) if lat is not None and lon is not None else None
        alerts.append({
            "warning_id": w["warning_id"], "incident_id": w["incident_id"], "title": w["title"],
            "message_ar": ar.strip(), "message_en": (en or ar).strip(), "radius_m": w["radius_m"],
            "status": w["status"], "category": w["category"], "severity": w["severity"],
            "location": {"lat": w["ilat"], "lon": w["ilon"]}, "distance_m": dist,
            "inside": dist is not None and dist <= w["radius_m"],
            "sent_at": w.get("released_at") or w["created_at"], "cleared_at": w.get("cleared_at"),
            "decided_by": w.get("decided_by"),
        })
    alerts.sort(key=lambda a: (a["status"] != "released", not a["inside"], a["distance_m"] or 0))
    return {"alerts": alerts, "active": sum(a["status"] == "released" for a in alerts), "generated_at": K.iso()}
