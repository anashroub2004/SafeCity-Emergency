"""HTTP endpoints (§3) and LLM integration with rule validation."""
import os

from fastapi.testclient import TestClient

from app import contracts as K


def client(tmp_path):
    os.environ["DB_PATH"] = str(tmp_path / "t.db")
    from app import config, main
    config.settings.db_path = str(tmp_path / "t.db")
    config.settings.hub_url = ""
    config.settings.llm_provider = "none"
    config.settings.approval_mode = "manual"
    return TestClient(main.app)


def test_health_and_agents(tmp_path):
    with client(tmp_path) as c:
        r = c.get("/health")
        assert r.status_code == 200 and r.json()["status"] == "ok" and r.json()["version"] == "3.0"
        ids = {a["agent_id"] for a in c.get("/v1/agents").json()}
        assert "emergency.resource-dispatch" in ids and len(ids) == 5


def test_webhook_validation_and_idempotency(tmp_path):
    with client(tmp_path) as c:
        assert c.post("/v1/webhook", json={"hello": 1}).status_code == 400
        env = K.envelope(message_type="event", source_agent="transportation.road-status", target_module="emergency",
                         payload={"segment_id": "SEG-DEMO-01", "effective_from": K.iso(), "road_state_version": 5,
                                  "approval_ref": "APR-T2-1", "effective_until": K.in_minutes(30)},
                         correlation_id=K.new_uuid(), scenario_id="SCN-test", relationship_id="R05",
                         event_type="transportation.road.closed", location={"lat": 31.53, "lon": 35.09})
        env["source_module"] = "transportation"
        r1 = c.post("/v1/webhook", json=env)
        r2 = c.post("/v1/webhook", json=env)  # exact replay: same acceptance, one effect
        assert r1.status_code == 200 and r2.status_code == 200
        assert r2.json()["message_id"] == env["message_id"]
        wrong = {**env, "message_id": K.new_uuid(), "target_module": "water"}
        assert c.post("/v1/webhook", json=wrong).status_code == 403


def test_report_api_and_scenarios(tmp_path):
    with client(tmp_path) as c:
        r = c.post("/api/reports", json={"text": "Fire and smoke in a building, people inside", "lat": 31.53, "lon": 35.10})
        assert r.status_code == 200 and r.json()["incident_id"].startswith("INC-")
        assert c.post("/api/reports", json={"text": "x", "lat": 31.53, "lon": 35.10}).status_code == 422
        assert c.get("/api/scenarios").json()["available"] is True
        s = c.get("/api/state").json()
        assert s["incidents"] and s["hub"]["mode"] == "local-mock"


def test_llm_answer_is_used_but_validated(run):
    async def fake(system, user, max_tokens=700):
        if "C1" in system:
            return {"category": "building_fire", "severity": "apocalyptic", "patient_count": 3, "critical_count": 9,
                    "care_needs": ["burns"], "reliability": 0.9, "summary": "Fire in a flat, 3 injured."}
        if "C2" in system:
            return {"risks": [{"risk": "Spread to roof", "likelihood": 0.7, "impact": "high", "evidence": "flames", "suggested_mitigation": "hydrants"}],
                    "uncertainty": "medium"}
        if "C3" in system:
            return {"actions": ["public_warning", "launch_rockets", "notify_healthcare"], "rationale": "test"}
        return None

    async def body(rt):
        rt.llm.ask_json = fake
        res = await rt.c1.submit_report("Flames in the third floor flat, three people hurt", {"lat": 31.5305, "lon": 35.1002})
        await rt.drain(5)
        inc = rt.incident(res["incident"]["incident_id"])
        assert inc["decided_by"] == "llm"
        assert inc["category"] == "building_fire" and inc["patient_count"] == 3
        assert inc["severity"] in K.SEVERITIES          # invalid "apocalyptic" replaced by rule value
        assert inc["critical_count"] <= inc["patient_count"]
        assert inc["risks"]["decided_by"] == "llm"
        assert "launch_rockets" not in inc["plan"]["actions"]  # only allowed actions survive the safety review
        assert "hydrant_assessment" in inc["plan"]["actions"]  # mandatory rule actions are kept
        assert inc["plan"]["decided_by"] == "llm+rules"
    run(body)


def test_llm_failure_falls_back_to_rules(run):
    async def broken(*a, **k):
        return None

    async def body(rt):
        rt.llm.ask_json = broken
        res = await rt.c1.submit_report("Two cars crashed, one person injured", {"lat": 31.53, "lon": 35.10})
        assert res["incident"]["decided_by"] == "rules"
    run(body)


def test_extract_json_handles_fences():
    from app.llm import extract_json
    assert extract_json('```json\n{"a": 1}\n```') == {"a": 1}
    assert extract_json('Sure! {"b": [1,2]} done') == {"b": [1, 2]}
    assert extract_json("no json") is None


def test_citizen_status_and_pages(tmp_path):
    with client(tmp_path) as c:
        for path in ("/", "/admin", "/developer"):
            assert c.get(path).status_code == 200
        r = c.post("/api/reports", json={"text": "Fire reported by a citizen. The fire is inside a building. People may still be inside.",
                                        "lat": 31.5305, "lon": 35.1002, "category_hint": "building_fire"})
        iid = r.json()["incident_id"]
        s = c.get(f"/api/incidents/{iid}/status").json()
        assert [st["key"] for st in s["steps"]] == ["received", "assessed", "planned", "on_the_way", "arrived", "resolved"]
        assert s["steps"][0]["status"] == "done" and len(s["agents"]) == 5
        assert all("APR-" not in a["summary"] for a in s["agents"])
        assert c.get("/api/incidents/INC-00000000-0000/status").status_code == 404
        a = c.get("/api/admin").json()
        assert a["kpis"]["active"] >= 1 and a["incidents"][0]["incident_id"] == iid and len(a["teams"]) == 5


def test_fire_next_to_known_building_gets_facility(run):
    async def body(rt):
        res = await rt.c1.submit_report("Fire reported by a citizen. The fire is inside a building.", {"lat": 31.5306, "lon": 35.1003},
                                        category_hint="building_fire")
        assert res["incident"]["facility_id"] == "FAC-DEMO-02"
    run(body)


def test_llm_falls_back_to_next_model_when_busy():
    import asyncio
    import httpx
    from app.config import Settings
    from app.llm import LLMClient

    s = Settings()
    s.llm_provider, s.llm_api_key, s.llm_model = "openai", "k", "gemini-3.8-flash"
    s.llm_base_url = "https://generativelanguage.googleapis.com/v1beta/openai"
    s.llm_fallback_models = ""
    llm = LLMClient(s)
    calls = []

    async def fake(system, user, max_tokens, model):
        calls.append(model)
        if model == "gemini-3.8-flash":
            req = httpx.Request("POST", "https://x")
            raise httpx.HTTPStatusError("busy", request=req, response=httpx.Response(503, request=req))
        return '{"ok": true}'

    async def no_sleep(_):
        return None

    llm._openai = fake
    import app.llm as m
    real_sleep, m.asyncio.sleep = m.asyncio.sleep, no_sleep
    try:
        assert asyncio.run(llm.ask_json("sys", "user")) == {"ok": True}
        assert calls == ["gemini-3.8-flash", "gemini-3.8-flash", "gemini-3.5-flash-lite"]
        assert llm.last_model == "gemini-3.5-flash-lite"
        calls.clear()
        asyncio.run(llm.ask_json("sys", "user"))
        assert calls[0] == "gemini-3.5-flash-lite"  # busy model is skipped first during cooldown
    finally:
        m.asyncio.sleep = real_sleep
