"""Review scenarios: one workflow run from a JSON file or from manual entry.

Management asked every team for two runnable cases of the same scenario. Ours is the R11 ambulance
reservation: Healthcare H4 (healthcare.ambulance-planning) asks Emergency C4 (emergency.resource-dispatch)
to reserve an ambulance for a transport plan.

* ``scenario_success.json``: the plan has no reservation yet, so C4 reserves a free ambulance.
* ``scenario_unavailable.json``: the same request, but the file also loads a reservation that the plan already
  holds, so C4 refuses with ``CONFLICT`` and does not create a second reservation.

Both the file upload and the manual form send the same scenario document to :func:`run_scenario`, so the two
input methods run exactly the same code. Every run:

1. validates the whole document first (a bad file changes nothing),
2. resets the scenario state (cases can run in any order),
3. fixes the simulation clock at ``simulation_time`` for the run (the real clock returns when the run ends),
4. loads the incident and any existing reservations from the document,
5. delivers the partner's task_request to C4 through ``Runtime.receive`` (the same entry point the Hub uses),
6. waits for C4's task_ack / task_status and reports the decision, the reason and every agent action.
"""

from __future__ import annotations

import asyncio
import copy
import hashlib
import json
from typing import Any

from . import contracts as K

SCHEMA = "emergency.review-scenario/1"
SCENARIO_ID = "SCN-R11-ambulance-reservation"
PARTNER_AGENT_ID = K.PARTNER_AGENTS["H4"][1]   # healthcare.ambulance-planning
TASK_TYPE = "emergency.resource.reserve"
CATEGORIES = {"road_accident", "medical", "building_fire", "fire", "hazmat", "flood", "suspected_smoke", "other"}
SEVERITIES = {"minor", "moderate", "major", "critical"}
PRIORITIES = {"P1", "P2", "P3", "P4"}
DECISIONS = {"accepted", "rejected"}
REASON_CODES = {"INVALID_INPUT", "NO_ROUTE", "STALE_DATA", "SERVICE_UNAVAILABLE", "CONFLICT", "APPROVAL_REQUIRED",
                "REJECTED", "TIMEOUT", "INSUFFICIENT_CAPACITY"}
MAX_BYTES = 200_000

LOCK = asyncio.Lock()

AGENT_ROLES = {
    "C1": "Not used in this scenario. The incident is already verified: it is loaded from the scenario input "
          "(in the full flow C1 creates it from a citizen report).",
    "C2": "Not used in this scenario. Secondary risks do not affect an ambulance reservation.",
    "C3": "Not used in this scenario. Healthcare already knows the incident (in the full flow C3 shares it on R11 "
          "with emergency.incident.verified).",
    "C4": "Decides. Receives the reservation request, checks whether the plan already holds a reservation and "
          "whether an ambulance is free, then accepts or rejects.",
    "C5": "Not used in this scenario. A reservation is not a public warning.",
}

REASONS = {
    "CONFLICT": "Plan {plan_id} already holds reservation {held} ({held_resource}). C4 allows only one reservation "
                "per plan, so the request was refused and no second reservation was created.",
    "INSUFFICIENT_CAPACITY": "No {resource_type} is free at the simulation time, so nothing could be reserved.",
    "INVALID_INPUT": "The request was refused as invalid input: {detail}",
}
NEXT_STEP = {
    "accepted": "Healthcare H5 can now send the transport plan and the dispatch request for {reservation_id}.",
    "CONFLICT": "Healthcare keeps using its existing reservation {held}. Nothing changes on the Emergency side.",
    "INSUFFICIENT_CAPACITY": "Healthcare can retry later or ask another provider. No reservation was created.",
    "INVALID_INPUT": "Healthcare must correct the request and send it again. No reservation was created.",
}


class ScenarioInputError(Exception):
    """The scenario document cannot run. ``problems`` lists every issue as {path, problem}."""

    def __init__(self, problems: list[dict]):
        super().__init__("; ".join(f"{p['path']}: {p['problem']}" for p in problems))
        self.problems = problems


# ---------------------------------------------------------------------------------------------- validation
def _num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def parse_scenario(content: str | bytes | dict) -> dict:
    """Parse and fully validate a scenario document. Raises ScenarioInputError with every problem found."""
    if isinstance(content, (str, bytes)):
        if len(content) > MAX_BYTES:
            raise ScenarioInputError([{"path": "(file)", "problem": f"file is larger than {MAX_BYTES // 1000} KB"}])
        text = content.decode("utf-8-sig") if isinstance(content, bytes) else content.lstrip("﻿")
        if not text.strip():
            raise ScenarioInputError([{"path": "(file)", "problem": "the file is empty"}])
        try:
            doc = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ScenarioInputError([{"path": "(file)", "problem": f"not valid JSON: {exc.msg} at line {exc.lineno}, "
                                                                    f"column {exc.colno}"}]) from None
    else:
        doc = copy.deepcopy(content)
    if not isinstance(doc, dict):
        raise ScenarioInputError([{"path": "(file)", "problem": "the top level must be a JSON object { ... }"}])

    problems: list[dict] = []

    def bad(path: str, problem: str) -> None:
        problems.append({"path": path, "problem": problem})

    def need(obj: Any, key: str, path: str, check, problem: str) -> Any:
        if not isinstance(obj, dict) or key not in obj:
            bad(f"{path}.{key}" if path else key, "is missing")
            return None
        if not check(obj[key]):
            bad(f"{path}.{key}" if path else key, problem)
            return None
        return obj[key]

    is_str = lambda v: isinstance(v, str) and v.strip() != ""  # noqa: E731
    is_time = lambda v: K.parse_time(v) is not None  # noqa: E731
    time_msg = "must be an ISO 8601 time with an offset, e.g. 2026-12-15T10:00:00+02:00"

    if doc.get("schema") != SCHEMA:
        bad("schema", f'must be "{SCHEMA}"')
    need(doc, "scenario_id", "", is_str, "must be a non-empty text")
    need(doc, "case", "", is_str, "must be a non-empty text, e.g. success or unavailable")
    sim = need(doc, "simulation_time", "", is_time, time_msg)

    inc = need(doc, "incident", "", lambda v: isinstance(v, dict), "must be an object")
    if inc is not None:
        need(inc, "incident_id", "incident", lambda v: isinstance(v, str) and v.startswith("INC-") and len(v) == 17,
             "must look like INC-YYYYMMDD-NNNN")
        need(inc, "category", "incident", lambda v: v in CATEGORIES, f"must be one of {sorted(CATEGORIES)}")
        need(inc, "severity", "incident", lambda v: v in SEVERITIES, f"must be one of {sorted(SEVERITIES)}")
        need(inc, "priority", "incident", lambda v: v in PRIORITIES, "must be P1, P2, P3 or P4")
        need(inc, "patient_count", "incident", lambda v: _int(v) and 0 <= v <= 500, "must be a whole number from 0 to 500")
        loc = need(inc, "location", "incident", lambda v: isinstance(v, dict), "must be an object {lat, lon}")
        if loc is not None:
            need(loc, "lat", "incident.location", lambda v: _num(v) and -90 <= v <= 90, "must be a number from -90 to 90")
            need(loc, "lon", "incident.location", lambda v: _num(v) and -180 <= v <= 180, "must be a number from -180 to 180")
        if "summary" in inc and not isinstance(inc["summary"], str):
            bad("incident.summary", "must be text")

    existing = doc.get("existing_reservations", [])
    if not isinstance(existing, list):
        bad("existing_reservations", "must be a list (use [] for none)")
        existing = []
    seen_ids: set[str] = set()
    for i, r in enumerate(existing):
        path = f"existing_reservations[{i}]"
        if not isinstance(r, dict):
            bad(path, "must be an object")
            continue
        rid = need(r, "reservation_id", path, lambda v: isinstance(v, str) and v.startswith("RSV-"), "must start with RSV-")
        if rid in seen_ids:
            bad(f"{path}.reservation_id", "is listed twice")
        seen_ids.add(rid)
        need(r, "resource_id", path, is_str, "must be a resource ID, e.g. AMB-DEMO-01")
        need(r, "plan_id", path, is_str, "must be a non-empty text")
        need(r, "plan_version", path, lambda v: _int(v) and v >= 1, "must be a whole number of 1 or more")
        need(r, "expires_at", path, is_time, time_msg)

    msg = need(doc, "partner_message", "", lambda v: isinstance(v, dict), "must be an object")
    if msg is not None:
        need(msg, "source_agent_id", "partner_message", lambda v: v == PARTNER_AGENT_ID, f'must be "{PARTNER_AGENT_ID}"')
        need(msg, "message_type", "partner_message", lambda v: v == "task_request", 'must be "task_request"')
        pl = need(msg, "payload", "partner_message", lambda v: isinstance(v, dict), "must be an object")
        if pl is not None:
            need(pl, "task_type", "partner_message.payload", lambda v: v == TASK_TYPE, f'must be "{TASK_TYPE}"')
            need(pl, "plan_id", "partner_message.payload", is_str, "must be a non-empty text")
            need(pl, "plan_version", "partner_message.payload", lambda v: _int(v) and v >= 1, "must be a whole number of 1 or more")
            need(pl, "resource_type", "partner_message.payload", is_str, "must be a non-empty text, e.g. ambulance")
            need(pl, "requested_until", "partner_message.payload", is_time, time_msg)

    exp = doc.get("expected")
    if exp is not None:
        if not isinstance(exp, dict):
            bad("expected", "must be an object")
        else:
            if "decision" in exp and exp["decision"] not in DECISIONS:
                bad("expected.decision", "must be accepted or rejected")
            if exp.get("reason_code") is not None and exp["reason_code"] not in REASON_CODES:
                bad("expected.reason_code", f"must be null or one of {sorted(REASON_CODES)}")
            if "reservations_for_plan_after" in exp and not (_int(exp["reservations_for_plan_after"]) and exp["reservations_for_plan_after"] >= 0):
                bad("expected.reservations_for_plan_after", "must be a whole number of 0 or more")

    if problems:
        raise ScenarioInputError(problems)
    doc.setdefault("existing_reservations", [])
    doc["_sim"] = K.parse_time(sim)
    return doc


def fingerprint(doc: dict) -> str:
    """Hash of the inputs that decide the outcome (not the case name or the expected block)."""
    inc = doc["incident"]
    core = {"simulation_time": K.parse_time(doc["simulation_time"]).isoformat(),
            "incident": {k: inc[k] for k in ("incident_id", "category", "severity", "priority", "patient_count", "location")},
            "existing_reservations": doc["existing_reservations"],
            "request": {k: doc["partner_message"]["payload"][k] for k in ("task_type", "plan_id", "plan_version",
                                                                           "resource_type", "requested_until")}}
    return hashlib.sha256(json.dumps(core, sort_keys=True, separators=(",", ":")).encode()).hexdigest()[:16]


def public_inputs(doc: dict) -> dict:
    return {k: v for k, v in doc.items() if not k.startswith("_")}


# ---------------------------------------------------------------------------------------------- run
class Log:
    def __init__(self) -> None:
        self.lines: list[str] = []

    def __call__(self, text: str) -> None:
        self.lines.append(f"[{K.now().strftime('%H:%M:%S')}] {text}")


def _seed(rt, doc: dict, log: Log) -> dict:
    inc = doc["incident"]
    db = rt.db
    row = {"incident_id": inc["incident_id"], "correlation_id": K.new_uuid(), "scenario_id": doc["scenario_id"],
           "category": inc["category"], "severity": inc["severity"], "priority": inc["priority"], "state": "verified",
           "lat": inc["location"]["lat"], "lon": inc["location"]["lon"], "summary": inc.get("summary") or "",
           "patient_count": inc["patient_count"], "decided_by": "scenario-input", "created_at": K.iso(), "updated_at": K.iso()}
    db.insert("incidents", row)
    log(f"Loaded incident {inc['incident_id']} ({inc['category']}, {inc['severity']}, {inc['priority']}, "
        f"{inc['patient_count']} patient(s)) as already verified")
    for r in doc["existing_reservations"]:  # resource IDs were checked by _check_resources before the reset
        db.insert("reservations", {"reservation_id": r["reservation_id"], "resource_id": r["resource_id"],
                                   "plan_id": r["plan_id"], "plan_version": r["plan_version"],
                                   "incident_id": inc["incident_id"], "task_id": None, "status": "active",
                                   "expires_at": K.iso(K.parse_time(r["expires_at"])), "created_at": K.iso()})
        db.update("resources", "resource_id", r["resource_id"], {"status": "reserved"})
        log(f"Loaded existing reservation {r['reservation_id']}: {r['resource_id']} for plan {r['plan_id']} "
            f"v{r['plan_version']}, expires {r['expires_at']}")
    if not doc["existing_reservations"]:
        log("No existing reservation loaded")
    return row


def _reservations(rt, plan_id: str | None = None) -> list[dict]:
    rows = rt.db.all("SELECT reservation_id, resource_id, plan_id, plan_version, status, expires_at, created_at "
                     "FROM reservations ORDER BY created_at, reservation_id")
    return [r for r in rows if plan_id is None or r["plan_id"] == plan_id]


def _check_resources(rt, doc: dict) -> None:
    """Resource IDs are only known after the fixtures load, so check them before touching any state."""
    known = {r["resource_id"] for r in rt.fixtures["resources"]}
    problems, used = [], set()
    for i, r in enumerate(doc["existing_reservations"]):
        if r["resource_id"] not in known:
            problems.append({"path": f"existing_reservations[{i}].resource_id",
                             "problem": f"unknown resource; use one of {sorted(known)}"})
        elif r["resource_id"] in used:
            problems.append({"path": f"existing_reservations[{i}].resource_id", "problem": "is used by two entries"})
        used.add(r["resource_id"])
    if problems:
        raise ScenarioInputError(problems)


async def run_scenario(rt, content: str | bytes | dict, *, source: str = "file", filename: str | None = None) -> dict:
    """Validate, reset, run the workflow and return the full result. Bad input raises before any state changes."""
    doc = parse_scenario(content)
    _check_resources(rt, doc)
    if not rt.settings.local_hub:
        raise ScenarioInputError([{"path": "(server)", "problem": "scenario playback needs the local mock Hub; "
                                                                   "remove HUB_URL from .env to review the scenarios"}])
    async with LOCK:
        await rt.reset_all()
        K.set_sim_time(doc["_sim"])
        log = Log()
        log(f"Run started from {'file ' + filename if source == 'file' and filename else source + ' entry'}: "
            f"{doc['scenario_id']} / case {doc['case']}")
        log(f"State reset; simulation clock fixed at {doc['simulation_time']}")
        inc = _seed(rt, doc, log)
        req = doc["partner_message"]["payload"]
        before = _reservations(rt)

        env = K.envelope(message_type="task_request", source_agent=PARTNER_AGENT_ID, target_module=K.MODULE_ID,
                         payload=dict(req), correlation_id=inc["correlation_id"], scenario_id=doc["scenario_id"],
                         relationship_id="R11", task_id=K.new_uuid(), incident_id=inc["incident_id"],
                         priority=inc["priority"], location={"lat": inc["lat"], "lon": inc["lon"]})
        env["source_module"] = "healthcare"
        log(f"Healthcare H4 ({PARTNER_AGENT_ID}) -> Emergency C4: {TASK_TYPE} for plan {req['plan_id']} "
            f"v{req['plan_version']}, {req['resource_type']} until {req['requested_until']}")
        receipt = await rt.receive(env)
        if not receipt.get("received"):
            log(f"Envelope refused at the door: {receipt.get('error')}")

        task = None
        for _ in range(200):  # up to 10 s; normally a few milliseconds
            task = rt.db.one("SELECT * FROM tasks WHERE task_id = ?", [env["task_id"]])
            if task and task["status"] in ("rejected", "completed", "failed"):
                break
            await asyncio.sleep(0.05)
        await rt.drain(2)

        out = rt.db.all("SELECT * FROM messages WHERE direction = 'out' AND envelope LIKE ? ORDER BY created_at",
                        [f'%{env["task_id"]}%'])
        replies = [m["envelope"] for m in out if m["message_type"] in ("task_ack", "task_status")]
        for r in replies:
            reason = r["payload"].get("reason_code")
            log(f"Emergency C4 -> Healthcare: {r['message_type']} {r['status']}" + (f" ({reason})" if reason else "")
                + (f", reservation {r['payload']['reservation_id']}" if r["payload"].get("reservation_id") else ""))

        after = _reservations(rt)
        for_plan = [r for r in after if r["plan_id"] == req["plan_id"] and r["status"] in ("active", "dispatched")]
        status = (task or {}).get("status")
        decision = "accepted" if status == "completed" else "rejected"
        reason_code = None if decision == "accepted" else ((task or {}).get("reason_code") or "TIMEOUT")
        new_rsv = next((r for r in after if r["reservation_id"] not in {b["reservation_id"] for b in before}), None)
        activity = rt.db.all("SELECT * FROM activity WHERE correlation_id = ? ORDER BY id", [inc["correlation_id"]])
        c4_last = next((a["summary"] for a in reversed(activity) if a["agent_id"] == K.AGENTS["C4"]["agent_id"]), "")

        held = next((r for r in before if r["plan_id"] == req["plan_id"]), None)
        if decision == "accepted" and new_rsv:
            title = f"Ambulance reserved: {new_rsv['resource_id']}"
            reason = (f"Plan {req['plan_id']} had no reservation and {new_rsv['resource_id']} was free, so C4 reserved it "
                      f"exclusively as {new_rsv['reservation_id']} until {new_rsv['expires_at']}.")
            next_step = NEXT_STEP["accepted"].format(reservation_id=new_rsv["reservation_id"])
        else:
            title = {"CONFLICT": "Reservation refused: the plan already has one",
                     "INSUFFICIENT_CAPACITY": "Reservation refused: no ambulance free",
                     "INVALID_INPUT": "Reservation refused: invalid request"}.get(reason_code, f"Reservation refused: {reason_code}")
            reason = REASONS.get(reason_code, "{detail}").format(
                plan_id=req["plan_id"], held=held["reservation_id"] if held else "-", held_resource=held["resource_id"] if held else "-",
                resource_type=req["resource_type"], detail=c4_last or reason_code)
            next_step = NEXT_STEP.get(reason_code, "No reservation was created.").format(held=held["reservation_id"] if held else "-")
        log(f"Outcome: {decision}" + (f" ({reason_code})" if reason_code else "") + f". {reason}")
        log(f"Reservations for plan {req['plan_id']}: {len([r for r in before if r['plan_id'] == req['plan_id']])} before, "
            f"{len(for_plan)} after")

        actual = {"decision": decision, "reason_code": reason_code, "reservations_for_plan_after": len(for_plan)}
        expected = doc.get("expected") or {}
        checks = [{"field": k, "expected": expected[k], "actual": actual[k], "ok": expected[k] == actual[k]}
                  for k in ("decision", "reason_code", "reservations_for_plan_after") if k in expected]
        if checks:
            log("Expected result " + ("MATCHED" if all(c["ok"] for c in checks) else "DID NOT MATCH") + ": "
                + ", ".join(f"{c['field']}={c['actual']}" for c in checks))

        agents = []
        for code, a in K.AGENTS.items():
            acts = [{"time": x["created_at"], "status": x["status"], "action": x["action"], "summary": x["summary"],
                     "counterpart": x["counterpart_agent_id"]} for x in activity if x["agent_id"] == a["agent_id"]]
            agents.append({"code": code, "agent_id": a["agent_id"], "name": a["display_name"], "participates": bool(acts),
                           "role": AGENT_ROLES[code], "actions": acts})
        partner = {"code": "H4", "agent_id": PARTNER_AGENT_ID, "name": "Healthcare ambulance planning (partner, simulated)",
                   "participates": True, "role": "Sends the reservation request (emergency.resource.reserve) on R11.",
                   "actions": [{"time": env["timestamp"], "status": "completed", "action": "task_request",
                                "summary": f"Asked for {'an' if req['resource_type'][0] in 'aeiou' else 'a'} {req['resource_type']} for plan {req['plan_id']} v{req['plan_version']}",
                                "counterpart": K.AGENTS["C4"]["agent_id"]}]}

        result = {
            "run_id": K.new_uuid()[:8], "source": source, "filename": filename, "scenario_id": doc["scenario_id"],
            "case": doc["case"], "title_text": doc.get("title"), "simulation_time": doc["simulation_time"],
            "inputs": public_inputs(doc), "input_fingerprint": fingerprint(doc),
            "decision": decision, "reason_code": reason_code, "outcome_title": title, "reason": reason, "next_step": next_step,
            "reservation": new_rsv, "reservations_before": before, "reservations_after": after,
            "second_reservation_created": len(for_plan) > 1, "expected": expected or None, "checks": checks,
            "matches_expected": all(c["ok"] for c in checks) if checks else None,
            "agents": [partner] + agents, "messages": [env] + [m["envelope"] for m in out], "log": log.lines, "finished_at": K.iso(),
        }
        rt.db.set_kv("review_scenario:last", json.dumps(result))
        # Leave the app ready for normal use: the review incident is only a fixture, so close it (it must not
        # look like a live emergency or absorb citizen reports) and go back to the real clock.
        rt.db.update("incidents", "incident_id", inc["incident_id"], {"state": "closed", "updated_at": K.iso()})
        K.clear_sim_time()
        return result


def scenario_state(rt) -> dict:
    raw = rt.db.get_kv("review_scenario:last")
    last = json.loads(raw) if raw else None
    return {"last_result": last, "reservations": _reservations(rt), "simulation_clock": K.sim_time_active(),
            "last_simulation_time": last["simulation_time"] if last else None,
            "now": K.iso(), "local_hub": rt.settings.local_hub}
