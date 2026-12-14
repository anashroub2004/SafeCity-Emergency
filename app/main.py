"""FastAPI entry point for the Emergency and Crisis Response module (module_id: emergency).

Run:  uvicorn app.main:app --reload --port 8003
"""
from __future__ import annotations

import json
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import contracts as K
from .config import settings
from .runtime import Runtime

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
STATIC = Path(__file__).resolve().parent.parent / "static"
SCENARIO_DIR = Path(__file__).resolve().parent.parent / "scenarios"

rt: Runtime | None = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    global rt
    rt = Runtime(settings)
    await rt.start()
    yield
    await rt.stop()


app = FastAPI(title="Smart City - Emergency and Crisis Response", version="3.0", lifespan=lifespan)


def runtime() -> Runtime:
    if rt is None:
        raise HTTPException(503, "starting")
    return rt


def error(status: int, code: str, message: str, message_id: str | None = None) -> JSONResponse:
    body = {"error": {"code": code, "message": message, "details": {}}}
    if message_id:
        body["error"]["message_id"] = message_id
    return JSONResponse(body, status_code=status)


# ------------------------------------------------------------------ contract endpoints (§3)
@app.get("/health")
async def health():
    if rt is None:
        return error(503, "SERVICE_UNAVAILABLE", "module is starting")
    return {"status": "ok", "version": K.SCHEMA_VERSION, "time": K.iso()}


@app.post("/v1/webhook")
async def webhook(request: Request, x_api_key: str | None = Header(default=None)):
    """Optional Hub push delivery. Returns 200 only after the envelope is stored (durable acceptance)."""
    r = runtime()
    if r.settings.webhook_key and x_api_key != r.settings.webhook_key:
        return error(401, "UNAUTHORIZED", "missing or invalid X-API-Key")
    try:
        env = await request.json()
    except Exception:
        return error(400, "INVALID_MESSAGE", "body is not JSON")
    result = await r.receive(env)
    if "error" in result:
        status = 403 if result["error"]["code"] == "FORBIDDEN" else 400
        return error(status, result["error"]["code"] if status == 400 else "FORBIDDEN", result["error"]["message"], env.get("message_id") if isinstance(env, dict) else None)
    return {"message_id": result["message_id"], "received": True}


@app.get("/v1/agents")
async def agents():
    return [{"agent_id": a["agent_id"], "module_id": K.MODULE_ID, "display_name": a["display_name"], "role": a["role"], "short": s}
            for s, a in K.AGENTS.items()]


# ------------------------------------------------------------------ dashboard API
class ReportIn(BaseModel):
    text: str = Field(min_length=5, max_length=1000)
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)
    category_hint: str | None = None
    facility_id: str | None = None
    scenario_id: str | None = None


@app.get("/api/state")
async def state():
    return runtime().snapshot()


@app.post("/api/reports")
async def submit_report(body: ReportIn):
    r = runtime()
    try:
        res = await r.c1.submit_report(body.text, {"lat": body.lat, "lon": body.lon}, category_hint=body.category_hint,
                                       facility_id=body.facility_id, scenario_id=body.scenario_id)
    except ValueError as exc:
        return error(400, "INVALID_INPUT", str(exc))
    return {"incident_id": res["incident"]["incident_id"], "merged": res["merged"], "report_id": res["report_id"]}


@app.post("/api/approvals/{approval_ref}/{decision}")
async def decide(approval_ref: str, decision: str):
    if decision not in ("approve", "reject"):
        return error(400, "INVALID_INPUT", "decision must be approve or reject")
    try:
        ap = await runtime().decide_approval(approval_ref, decision == "approve")
    except KeyError:
        return error(404, "NOT_FOUND", "unknown approval")
    return ap


@app.post("/api/incidents/{incident_id}/close")
async def close_incident(incident_id: str):
    inc = await runtime().c3.close_incident(incident_id)
    if not inc:
        return error(404, "NOT_FOUND", "unknown incident")
    return inc


@app.post("/api/incidents/{incident_id}/evacuation")
async def evacuation(incident_id: str):
    r = runtime()
    if not r.incident(incident_id):
        return error(404, "NOT_FOUND", "unknown incident")
    return {"task_id": await r.c3.request_evacuation(incident_id)}


@app.get("/api/alerts")
async def citizen_alerts(lat: float | None = None, lon: float | None = None):
    """Public emergency alerts (C5): one message to everyone within the warning radius. Simulated broadcast."""
    from .citizen import build_alerts
    if lat is not None and not (-90 <= lat <= 90) or lon is not None and not (-180 <= lon <= 180):
        return error(422, "INVALID_INPUT", "lat/lon out of range")
    return build_alerts(runtime(), lat, lon)


@app.get("/api/incidents/{incident_id}/status")
async def citizen_status(incident_id: str):
    """Plain-language progress for the citizen tracking screen."""
    from .citizen import build_status
    data = build_status(runtime(), incident_id)
    if not data:
        return error(404, "NOT_FOUND", "unknown incident")
    return data


@app.get("/api/admin")
async def admin_data():
    from .citizen import build_admin
    return build_admin(runtime())


@app.get("/api/messages/{message_id}")
async def message(message_id: str):
    row = runtime().db.one("SELECT envelope, direction FROM messages WHERE message_id = ?", [message_id])
    if not row:
        return error(404, "NOT_FOUND", "unknown message")
    return row


@app.get("/api/incidents/{incident_id}/trace")
async def trace(incident_id: str):
    """Full request/ack/result/event trace for one incident - evidence for joint tests."""
    r = runtime()
    inc = r.incident(incident_id)
    if not inc:
        return error(404, "NOT_FOUND", "unknown incident")
    msgs = r.db.all("SELECT direction, envelope FROM messages WHERE correlation_id = ? AND (name != 'emergency.crew.position' OR name IS NULL) ORDER BY created_at, rowid",
                    [inc["correlation_id"]])
    acts = r.db.all("SELECT * FROM activity WHERE incident_id = ? ORDER BY id", [incident_id])
    return {"incident": inc, "messages": msgs, "activity": acts}


@app.post("/api/reset")
async def reset():
    r = runtime()
    await r.reset_all()
    for agent in r.agents.values():
        await agent.act("idle", "reset", "Demo data reset")
    return {"reset": True}


# ------------------------------------------------------------------ local scenarios (mock partners only)
SCENARIOS = {
    "SCN-medical-01": "Road accident with injuries: Healthcare reserves, approves and requests ambulance dispatch",
    "SCN-building-fire": "Building fire: risks, hydrants, simulated power isolation, crew and warning approvals",
    "SCN-road-medical": "Road closes before ambulance dispatch: stale dispatch rejected, plan invalidated and re-planned",
    "SCN-bin-smoke": "Waste worker reports smoke: incident created, waste collection held until safe",
    "SCN-water-quality": "Water quality alert: incident under review, no medical claim",
    "NEG-duplicate-reservation": "Second reservation for the same plan must be rejected (CONFLICT)",
    "NEG-isolation-no-approval": "Energy operator approval missing: isolation rejected (APPROVAL_REQUIRED)",
    "NEG-hydrant-stale": "Water hydrant data stale: hydrant task fails (STALE_DATA)",
    "EVT-road-closed": "Transportation closes SEG-DEMO-01 (road_state_version + 1)",
    "EVT-road-reopened": "Transportation reopens SEG-DEMO-01",
    "DUP-medical-report": "Second citizen report of the same crash (deduplication)",
}


@app.get("/api/scenarios")
async def scenarios():
    r = runtime()
    return {"available": bool(r.partners), "scenarios": SCENARIOS}


@app.post("/api/scenarios/{name}")
async def run_scenario(name: str):
    r = runtime()
    if not r.partners:
        return error(409, "CONFLICT", "scenarios use local mock partners; disabled when HUB_URL is set")
    if name not in SCENARIOS:
        return error(404, "NOT_FOUND", "unknown scenario")
    reports = r.fixtures["demo_reports"]
    p = r.partners

    async def report(key: str, scenario_id: str) -> dict:
        d = reports[key]
        return await r.c1.submit_report(d["text"], d["location"], category_hint=d.get("category_hint"),
                                        facility_id=d.get("facility_id"), scenario_id=scenario_id)

    def latest(category_family: tuple[str, ...]) -> dict | None:
        marks = ",".join("?" for _ in category_family)
        return r.db.one(f"SELECT * FROM incidents WHERE category IN ({marks}) AND state != 'closed' ORDER BY created_at DESC LIMIT 1",
                        list(category_family))

    if name in ("SCN-medical-01", "SCN-building-fire"):
        res = await report(name, name)
        return {"started": name, "incident_id": res["incident"]["incident_id"]}
    if name == "SCN-road-medical":
        p.next_health_mode = "road-medical"
        res = await report("SCN-medical-01", name)
        return {"started": name, "incident_id": res["incident"]["incident_id"]}
    if name == "DUP-medical-report":
        res = await report("SCN-medical-01-duplicate", "SCN-medical-01")
        return {"started": name, "incident_id": res["incident"]["incident_id"], "merged": res["merged"]}
    if name == "SCN-bin-smoke":
        r.spawn(p.bin_smoke())
        return {"started": name}
    if name == "SCN-water-quality":
        r.spawn(p.water_quality_alert())
        return {"started": name}
    if name == "EVT-road-closed":
        r.spawn(p.road_closed())
        return {"started": name}
    if name == "EVT-road-reopened":
        r.spawn(p.road_reopened())
        return {"started": name}
    if name == "NEG-duplicate-reservation":
        inc = latest(("road_accident", "medical"))
        if not inc or inc["incident_id"] not in p.health_plans:
            return error(409, "CONFLICT", "run SCN-medical-01 first")
        r.spawn(p.duplicate_reservation(inc["incident_id"]))
        return {"started": name, "incident_id": inc["incident_id"]}
    if name in ("NEG-isolation-no-approval", "NEG-hydrant-stale"):
        flag = "energy_operator_approves" if name == "NEG-isolation-no-approval" else "hydrant_stale"
        p.flags[flag] = flag == "hydrant_stale"
        res = await report("SCN-building-fire", "SCN-building-fire")
        inc = res["incident"]
        # The flag stays until the next reset so the operator can approve the isolation and watch the rejection.
        return {"started": name, "incident_id": inc["incident_id"], "note": "Approve the isolation request to see the rejection. Use Reset to restore normal partner behaviour."}
    return error(404, "NOT_FOUND", "unknown scenario")


# ------------------------------------------------------------------ frontend
# ------------------------------------------------------------------ review scenarios (Task 1 review: R11 reservation)
@app.get("/api/review-scenario/files")
async def review_files():
    """The scenario files shipped in scenarios/ (so a reviewer can run them with one click)."""
    return {"files": sorted(p.name for p in SCENARIO_DIR.glob("*.json"))}


@app.get("/api/review-scenario/files/{name}")
async def review_file(name: str):
    path = (SCENARIO_DIR / name).resolve()
    if path.parent != SCENARIO_DIR.resolve() or path.suffix != ".json" or not path.is_file():
        return error(404, "NOT_FOUND", "no such scenario file")
    return FileResponse(path, media_type="text/plain; charset=utf-8")


class ScenarioRun(BaseModel):
    source: str = Field("file", pattern="^(file|manual)$")
    filename: str | None = Field(None, max_length=200)
    content: str | None = Field(None, max_length=200_000)   # raw file text (file upload)
    scenario: dict | None = None                            # same document built by the manual form


@app.post("/api/review-scenario/run")
async def review_run(body: ScenarioRun):
    """Run one case. Invalid input returns 422 with every problem and leaves the scenario state untouched."""
    from .scenario import ScenarioInputError, run_scenario
    content = body.content if body.source == "file" else body.scenario
    if content is None:
        return JSONResponse(status_code=422, content={"error": {"code": "INVALID_INPUT", "message": "nothing to run",
                                                                "problems": [{"path": "(request)", "problem": "no file content or manual entry"}]}})
    try:
        result = await run_scenario(runtime(), content, source=body.source, filename=body.filename)
    except ScenarioInputError as exc:
        return JSONResponse(status_code=422, content={"error": {
            "code": "INVALID_INPUT", "message": f"{body.filename or 'The input'} was not run: {len(exc.problems)} problem(s). "
                                                "The scenario state was not changed.", "problems": exc.problems}})
    result["same_inputs_as"] = _same_inputs(result["input_fingerprint"])
    runtime().db.set_kv("review_scenario:last", json.dumps(result))
    return result


def _same_inputs(fp: str) -> list[str]:
    """Shipped scenario files whose decision inputs are identical (proves manual entry == JSON playback)."""
    from .scenario import ScenarioInputError, fingerprint, parse_scenario
    same = []
    for path in sorted(SCENARIO_DIR.glob("*.json")):
        try:
            if fingerprint(parse_scenario(path.read_text(encoding="utf-8"))) == fp:
                same.append(path.name)
        except ScenarioInputError:
            continue
    return same


@app.get("/api/review-scenario/state")
async def review_state():
    from .scenario import scenario_state
    return scenario_state(runtime())


@app.post("/api/review-scenario/reset")
async def review_reset():
    from .scenario import scenario_state
    await runtime().reset_all()
    return scenario_state(runtime())


app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.get("/")
async def index():
    return FileResponse(STATIC / "index.html")          # citizen app


@app.get("/admin")
async def admin_page():
    return FileResponse(STATIC / "admin.html")          # read-only monitoring panel


@app.get("/operator")
async def operator_page():
    return RedirectResponse("/admin")


@app.get("/review")
async def review_page():
    return FileResponse(STATIC / "review.html")         # Task 1 review: JSON playback and manual entry


@app.get("/developer")
async def developer_page():
    return FileResponse(STATIC / "developer.html")      # technical console: messages, JSON, scenarios
