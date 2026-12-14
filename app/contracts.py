"""Integration Pack V3.0 contracts used by the Emergency module.

Field names, types and directions are copied from the Shared Technical Reference v3.0 (§2, §5, §6).
Do not rename fields locally: other teams validate exactly the same names.
"""
from __future__ import annotations

import math
import uuid
from datetime import datetime, timedelta
from typing import Any

SCHEMA_VERSION = "3.0"
MODULE_ID = "emergency"

MODULE_IDS = {"transportation", "emergency", "healthcare", "water", "energy", "waste", "agriculture", "education", "platform"}
MESSAGE_TYPES = {"event", "task_request", "task_ack", "task_status", "agent_activity"}
TASK_STATUSES = {"accepted", "rejected", "in_progress", "waiting", "completed", "failed", "cancelled"}
ACTIVITY_STATUSES = {"idle", "active", "processing", "waiting", "sending", "completed", "error", "offline"}
PRIORITIES = {"P1", "P2", "P3", "P4"}
REASON_CODES = {
    "INVALID_INPUT", "NO_ROUTE", "STALE_DATA", "SERVICE_UNAVAILABLE", "CONFLICT",
    "APPROVAL_REQUIRED", "REJECTED", "TIMEOUT", "INSUFFICIENT_CAPACITY",
}
SEVERITIES = ["critical", "major", "moderate", "minor", "info"]
INCIDENT_STATES = ["received", "verified", "responding", "closed"]
REPORT_STATES = ["received", "verified", "rejected", "resolved"]
FLEET_STATUSES = {"en_route", "stopped", "arrived", "offline"}
RESOURCE_TYPES = {"ambulance", "response_crew"}

# ---------------------------------------------------------------- agents
AGENTS = {
    "C1": {"agent_id": "emergency.intake-assessment", "display_name": "Intake and Assessment",
           "role": "Validate report and deduplicate through Incident Registry."},
    "C2": {"agent_id": "emergency.secondary-risk-prediction", "display_name": "Secondary Risk Prediction",
           "role": "Record risk prediction, evidence and uncertainty."},
    "C3": {"agent_id": "emergency.crisis-coordination", "display_name": "Crisis Coordination",
           "role": "Coordinate incident tasks, medical needs, simulated isolation and hydrant queries; own safety review."},
    "C4": {"agent_id": "emergency.resource-dispatch", "display_name": "Resource Dispatch",
           "role": "Reserve resource exclusively; validate approvals, dispatch and publish simulated positions."},
    "C5": {"agent_id": "emergency.public-warning", "display_name": "Public Warning",
           "role": "Draft warnings; obtain human approval before simulated release."},
}
WIRE = {k: v["agent_id"] for k, v in AGENTS.items()}
SHORT = {v: k for k, v in WIRE.items()}

# Partner agents we exchange messages with (wire IDs from the shared registry)
PARTNER_AGENTS = {
    "T2": ("transportation", "transportation.road-status"),
    "T5": ("transportation", "transportation.transportation-coordination"),
    "H1": ("healthcare", "healthcare.intake-assessment"),
    "H4": ("healthcare", "healthcare.ambulance-planning"),
    "H5": ("healthcare", "healthcare.preparation-handover"),
    "E1": ("energy", "energy.energy-monitoring"),
    "E5": ("energy", "energy.energy-optimization"),
    "W1": ("water", "water.pressure-flow"),
    "W2": ("water", "water.water-quality"),
    "B2": ("waste", "waste.citizen-reports"),
    "B5": ("waste", "waste.coordination"),
    "ED1": ("education", "education.city-data"),
}


def _spec(text: str) -> dict[str, str]:
    """Parse 'a:str; b:int' into {'a': 'str', 'b': 'int'}."""
    out: dict[str, str] = {}
    for part in text.split(";"):
        part = part.strip()
        if part:
            name, typ = part.split(":", 1)
            out[name.strip()] = typ.strip()
    return out


def _c(kind, rid, sender, receiver, phase, required, optional="", result="", result_optional=""):
    return {
        "kind": kind, "relationship_id": rid, "sender": sender, "receiver": receiver, "phase": phase,
        "required": _spec(required), "optional": _spec(optional),
        "result": _spec(result), "result_optional": _spec(result_optional),
    }


# Every contract in which the Emergency module is a sender or receiver.
CONTRACTS: dict[str, dict] = {
    # R05 Transportation
    "transportation.route.plan": _c("task", "R05", "C4", "T5", 1,
        "origin:Point; destination:Point; mode:str; purpose:str",
        "stops:Stop[]; avoid_segment_ids:str[]; vehicle_capacity_kg:num",
        "route_id:str; geometry:LineString; eta_s:int; road_state_version:int; valid_until:time",
        "ordered_stop_ids:str[]"),
    "transportation.road.closed": _c("event", "R05", "T2", "C4", 1,
        "segment_id:str; effective_from:time; road_state_version:int; approval_ref:str; effective_until:time",
        "geometry:LineString; evidence_ref:str"),
    "transportation.road.reopened": _c("event", "R05", "T2", "C4", 1,
        "segment_id:str; effective_from:time; road_state_version:int; approval_ref:str",
        "geometry:LineString; evidence_ref:str"),
    "transportation.evacuation.plan": _c("task", "R05", "C3", "T5", 2,
        "origin:Point; destinations:Stop[]; purpose:str", "",
        "routes:EvacRoute[]; road_state_version:int; valid_until:time"),
    # R11 Healthcare
    "emergency.incident.verified": _c("event", "R11", "C3", "H1", 1,
        "category:str; observed_at:time; source_kind:str; reliability:num; patient_count:int; critical_count:int; care_needs:str[]"),
    "healthcare.medical.requirements": _c("event", "R11", "H1", "C3", 1,
        "patient_count:int; care_needs:str[]; assessment_state:str; source_ref:str"),
    "emergency.resource.reserve": _c("task", "R11", "H4", "C4", 1,
        "plan_id:str; plan_version:int; resource_type:str; requested_until:time", "",
        "reservation_id:str; resource_id:str; expires_at:time"),
    "healthcare.transport.plan": _c("event", "R11", "H5", "C4", 1,
        "plan_id:str; plan_version:int; facility_id:str; route_id:str; eta_s:int; road_state_version:int; "
        "reception_status:str; reservation_id:str; approval_ref:str; valid_until:time"),
    "emergency.resource.dispatch": _c("task", "R11", "H5", "C4", 1,
        "reservation_id:str; plan_id:str; plan_version:int; approval_ref:str; route_id:str; road_state_version:int", "",
        "dispatch_id:str; resource_id:str; dispatched_at:time"),
    "healthcare.transport.invalidated": _c("event", "R11", "H5", "C4", 1,
        "plan_id:str; plan_version:int; reservation_id:str; reason_code:str"),
    "healthcare.handover.completed": _c("event", "R11", "H5", "C3", 1,
        "plan_id:str; plan_version:int; dispatch_id:str; facility_id:str; completed_at:time"),
    # R16 Energy
    "energy.isolation.request": _c("task", "R16", "C3", "E5", 2,
        "facility_id:str; reason:str; approval_ref:str; requested_at:time", "",
        "facility_id:str; isolation_state:str; effective_at:time; approval_ref:str; source_ref:str"),
    "energy.supply.status": _c("event", "R16", "E1", "C3", 2,
        "facility_id:str; supply_state:str; backup_state:str; available_kw:num_or_null; observed_at:time; valid_until:time; source_ref:str",
        "asset_id:str"),
    # R20 Water
    "water.incident.verified": _c("event", "R20", "W1", "C1", 2,
        "asset_id:str; zone_id:str; category:str; observed_at:time; severity:str; source_ref:str"),
    "water.quality.alert": _c("event", "R20", "W2", "C1", 2,
        "zone_id:str; parameter:str; measured_value:num; unit:str; severity:str; observed_at:time; source_ref:str"),
    "water.hydrant.assess": _c("task", "R20", "C3", "W1", 2,
        "incident_point:Point; radius_m:num", "",
        "hydrants:Hydrant[]; observed_at:time; valid_until:time; source_ref:str"),
    # R23 Education
    "emergency.teaching.summary": _c("event", "R23", "C5", "ED1", 2,
        "dataset_id:str; category:str; window_start:time; window_end:time; summary:str; approval_ref:str; source_ref:str; data_kind:str"),
    # R26 Waste
    "emergency.report.review": _c("task", "R26", "B2", "C1", 2,
        "report_id:str; source_ref:str; category:str; observed_at:time; reliability:num", "",
        "report_id:str; incident_ref:str; report_state:str"),
    "emergency.incident.status": _c("event", "R26", "C3", "B5", 2,
        "report_id:str; incident_state:str; collection_hold:bool; observed_at:time"),
    # Platform only
    "emergency.crew.position": _c("event", None, "C4", "platform", 0,
        "object_id:str; sequence:int; observed_at:time; status:str", "route_id:str"),
}

# Allowed senders for inbound events with more than one sender (R20: W1 or W2).
EXTRA_SENDERS = {"water.incident.verified": {"W1", "W2"}}


# ---------------------------------------------------------------- time helpers
# Simulation clock: review scenarios fix the start time so that expiry checks give the same decision on every run.
_SIM: dict[str, Any] = {"start": None, "real_start": None}


def set_sim_time(start: datetime) -> None:
    """From now on, now() = start + real time elapsed since this call (seconds, so a run is reproducible)."""
    _SIM["start"], _SIM["real_start"] = start.replace(microsecond=0), datetime.now().astimezone()


def clear_sim_time() -> None:
    _SIM["start"] = _SIM["real_start"] = None


def sim_time_active() -> str | None:
    return _SIM["start"].isoformat() if _SIM["start"] else None


def now() -> datetime:
    if _SIM["start"] is not None:
        elapsed = datetime.now().astimezone() - _SIM["real_start"]
        return (_SIM["start"] + timedelta(seconds=int(elapsed.total_seconds()))).replace(microsecond=0)
    return datetime.now().astimezone().replace(microsecond=0)


def iso(dt: datetime | None = None) -> str:
    return (dt or now()).isoformat()


def parse_time(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else None  # offset is mandatory


def in_minutes(minutes: float) -> str:
    return iso(now() + timedelta(minutes=minutes))


def new_uuid() -> str:
    return str(uuid.uuid4())


# ---------------------------------------------------------------- type checks
def _is_str(v):
    return isinstance(v, str) and v.strip() != ""


def _is_num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _is_point(v):
    return (isinstance(v, dict) and _is_num(v.get("lat")) and _is_num(v.get("lon"))
            and -90 <= v["lat"] <= 90 and -180 <= v["lon"] <= 180)


def _is_linestring(v):
    return (isinstance(v, dict) and v.get("type") == "LineString" and isinstance(v.get("coordinates"), list)
            and len(v["coordinates"]) >= 2
            and all(isinstance(c, list) and len(c) == 2 and all(_is_num(x) for x in c) for c in v["coordinates"]))


def _is_time(v):
    return parse_time(v) is not None


def check_type(value: Any, typ: str) -> bool:
    if typ == "str":
        return _is_str(value)
    if typ == "int":
        return isinstance(value, int) and not isinstance(value, bool) and value >= 0
    if typ == "num":
        return _is_num(value) and value >= 0
    if typ == "num_or_null":
        return value is None or (_is_num(value) and value >= 0)
    if typ == "bool":
        return isinstance(value, bool)
    if typ == "time":
        return _is_time(value)
    if typ == "Point":
        return _is_point(value)
    if typ == "LineString":
        return _is_linestring(value)
    if typ == "str[]":
        return isinstance(value, list) and all(_is_str(x) for x in value)
    if typ == "Stop[]":
        return isinstance(value, list) and all(_is_str(s.get("stop_id")) and _is_point(s) for s in value if isinstance(s, dict)) \
            and all(isinstance(s, dict) for s in value)
    if typ == "Hydrant[]":
        return isinstance(value, list) and all(
            isinstance(h, dict) and _is_str(h.get("hydrant_id")) and _is_point(h.get("location"))
            and _is_num(h.get("pressure_kpa")) and _is_time(h.get("observed_at")) and _is_time(h.get("valid_until"))
            for h in value)
    if typ == "EvacRoute[]":
        return isinstance(value, list) and all(
            isinstance(r, dict) and _is_str(r.get("destination_id")) and _is_str(r.get("route_id"))
            and _is_linestring(r.get("geometry")) and isinstance(r.get("eta_s"), int)
            for r in value)
    return False


def validate_fields(payload: dict, required: dict, optional: dict | None = None) -> list[str]:
    """Return a list of problems; empty list = valid."""
    problems = []
    if not isinstance(payload, dict):
        return ["payload must be an object"]
    for name, typ in required.items():
        if name not in payload:
            problems.append(f"missing {name}")
        elif not check_type(payload[name], typ):
            problems.append(f"{name} must be {typ}")
    for name, typ in (optional or {}).items():
        if name in payload and not check_type(payload[name], typ):
            problems.append(f"{name} must be {typ}")
    return problems


def validate_envelope(env: dict) -> list[str]:
    """Validate the common V3.0 envelope (§2) and, where known, its payload (§6)."""
    p: list[str] = []
    if not isinstance(env, dict):
        return ["envelope must be an object"]
    if env.get("schema_version") != SCHEMA_VERSION:
        p.append('schema_version must be "3.0"')
    for f in ("message_id", "correlation_id"):
        try:
            uuid.UUID(str(env.get(f)), version=4)
        except ValueError:
            p.append(f"{f} must be a UUID v4")
    mtype = env.get("message_type")
    if mtype not in MESSAGE_TYPES:
        p.append("invalid message_type")
    if env.get("source_module") not in MODULE_IDS:
        p.append("invalid source_module")
    if not _is_str(env.get("source_agent_id")):
        p.append("missing source_agent_id")
    if env.get("target_module") not in MODULE_IDS:
        p.append("invalid target_module")
    if not _is_time(env.get("timestamp")):
        p.append("timestamp must be ISO 8601 with offset")
    elif parse_time(env["timestamp"]) > now() + timedelta(minutes=5):
        p.append("timestamp more than 5 min in the future")
    if env.get("simulated") is not True:
        p.append("simulated must be true")
    payload = env.get("payload")
    if not isinstance(payload, dict):
        p.append("payload must be an object")
        return p
    if "priority" in env and env["priority"] not in PRIORITIES:
        p.append("invalid priority")
    if mtype == "event":
        if not _is_str(env.get("event_type")):
            p.append("event requires event_type")
    elif mtype and mtype.startswith("task_"):
        try:
            uuid.UUID(str(env.get("task_id")), version=4)
        except ValueError:
            p.append("task_id must be a UUID v4")
        if not _is_str(payload.get("task_type")):
            p.append("payload.task_type required")
    if mtype in {"task_ack", "task_status", "agent_activity"}:
        allowed = ACTIVITY_STATUSES if mtype == "agent_activity" else TASK_STATUSES
        if env.get("status") not in allowed:
            p.append("invalid status")
    if mtype == "task_ack" and env.get("status") == "rejected" and payload.get("reason_code") not in REASON_CODES:
        p.append("rejected ack requires a standard reason_code")
    if env.get("target_module") != "platform" and mtype != "agent_activity" and not _is_str(env.get("relationship_id")):
        p.append("relationship_id required for pairwise messages")
    if "location" in env and not _is_point(env["location"]):
        p.append("location must be a Point {lat, lon}")
    return p


def validate_contract_payload(name: str, payload: dict, part: str = "request") -> list[str]:
    c = CONTRACTS.get(name)
    if not c:
        return [f"unknown contract {name}"]
    if part == "result":
        return validate_fields(payload, c["result"], c["result_optional"])
    return validate_fields(payload, c["required"], c["optional"])


# ---------------------------------------------------------------- envelope builder
def envelope(*, message_type: str, source_agent: str, target_module: str, payload: dict,
             correlation_id: str, scenario_id: str, relationship_id: str | None = None,
             event_type: str | None = None, task_id: str | None = None, incident_id: str | None = None,
             status: str | None = None, priority: str | None = None, location: dict | None = None) -> dict:
    """Build one complete V3.0 envelope. Optional fields are omitted when not used (§2)."""
    env: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "message_id": new_uuid(),
        "message_type": message_type,
        "source_module": MODULE_ID,
        "source_agent_id": WIRE.get(source_agent, source_agent),
        "target_module": target_module,
        "correlation_id": correlation_id,
        "timestamp": iso(),
        "simulated": True,
        "scenario_id": scenario_id,
        "payload": payload,
    }
    if relationship_id:
        env["relationship_id"] = relationship_id
    if event_type:
        env["event_type"] = event_type
    if task_id:
        env["task_id"] = task_id
    if incident_id:
        env["incident_id"] = incident_id
    if status:
        env["status"] = status
    if priority:
        env["priority"] = priority
    if location:
        env["location"] = {"lat": float(location["lat"]), "lon": float(location["lon"])}
    return env


def contract_name(env: dict) -> str | None:
    if env.get("message_type") == "event":
        return env.get("event_type")
    return (env.get("payload") or {}).get("task_type")


def haversine_m(a: dict, b: dict) -> float:
    r = 6371000.0
    la1, la2 = math.radians(a["lat"]), math.radians(b["lat"])
    dla = la2 - la1
    dlo = math.radians(b["lon"] - a["lon"])
    h = math.sin(dla / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin(dlo / 2) ** 2
    return 2 * r * math.asin(math.sqrt(h))
