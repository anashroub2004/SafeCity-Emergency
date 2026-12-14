"""Task 1 review: R11 ambulance reservation from JSON files and manual entry (Management follow-up)."""
import copy
import json
from pathlib import Path

import pytest

from app import contracts as K
from app.scenario import ScenarioInputError, fingerprint, parse_scenario, run_scenario, scenario_state

SCN = Path(__file__).resolve().parent.parent / "scenarios"
SUCCESS = (SCN / "scenario_success.json").read_text(encoding="utf-8")
UNAVAILABLE = (SCN / "scenario_unavailable.json").read_text(encoding="utf-8")
MALFORMED = (SCN / "scenario_malformed.json").read_text(encoding="utf-8")
PLAN = "PLAN-H-0042"


def plan_reservations(rt):
    return rt.db.all("SELECT * FROM reservations WHERE plan_id = ? AND status IN ('active', 'dispatched')", [PLAN])


def test_files_describe_the_same_scenario_and_request():
    s, u = json.loads(SUCCESS), json.loads(UNAVAILABLE)
    assert s["scenario_id"] == u["scenario_id"] and s["simulation_time"] == u["simulation_time"]
    assert s["incident"] == u["incident"] and s["partner_message"] == u["partner_message"]
    assert s["existing_reservations"] == [] and len(u["existing_reservations"]) == 1
    assert u["existing_reservations"][0]["plan_id"] == u["partner_message"]["payload"]["plan_id"]


@pytest.mark.parametrize("order", [("success", "unavailable"), ("unavailable", "success")])
def test_both_cases_run_in_either_order(run, order):
    files = {"success": SUCCESS, "unavailable": UNAVAILABLE}

    async def body(rt):
        await rt.reset_all()
        results = {}
        for case in order:
            r = await run_scenario(rt, files[case], filename=f"scenario_{case}.json")
            results[case] = r
            assert r["matches_expected"] is True
            assert r["second_reservation_created"] is False
            assert len(plan_reservations(rt)) == 1
        ok, bad = results["success"], results["unavailable"]
        assert ok["decision"] == "accepted" and ok["reason_code"] is None and ok["reservation"]
        assert bad["decision"] == "rejected" and bad["reason_code"] == "CONFLICT" and bad["reservation"] is None
        assert "already holds reservation RSV-EXIST-0001" in bad["reason"]
    run(body)


def test_conflict_case_runs_first_and_creates_no_second_reservation(run):
    async def body(rt):
        await rt.reset_all()
        r = await run_scenario(rt, UNAVAILABLE, filename="scenario_unavailable.json")
        all_rows = rt.db.all("SELECT * FROM reservations")
        assert [x["reservation_id"] for x in all_rows] == ["RSV-EXIST-0001"]
        assert r["reservations_before"] == r["reservations_after"]
        ack = [m for m in r["messages"] if m["message_type"] == "task_ack"]
        assert len(ack) == 1 and ack[0]["status"] == "rejected" and ack[0]["payload"]["reason_code"] == "CONFLICT"
        assert not [m for m in r["messages"] if m["message_type"] == "task_status"]  # no completed status
    run(body)


def test_participating_agents_and_messages_are_reported(run):
    async def body(rt):
        r = await run_scenario(rt, SUCCESS, filename="scenario_success.json")
        part = {a["code"]: a["participates"] for a in r["agents"]}
        assert part == {"H4": True, "C1": False, "C2": False, "C3": False, "C4": True, "C5": False}
        c4 = next(a for a in r["agents"] if a["code"] == "C4")
        assert [x["action"] for x in c4["actions"]] == ["reserve_request", "reserved"]
        req, ack, done = r["messages"]
        assert req["source_agent_id"] == "healthcare.ambulance-planning" and req["relationship_id"] == "R11"
        assert ack["status"] == "accepted" and done["status"] == "completed"
        assert done["payload"]["reservation_id"] == r["reservation"]["reservation_id"]
        K.set_sim_time(K.parse_time(r["simulation_time"]))  # timestamps were written on the simulation clock
        for env in r["messages"]:
            assert K.validate_envelope(env) == []
    run(body)


def test_manual_entry_gives_the_same_decision_as_the_file(run):
    """The manual form builds the same document (no summary, its own case name) and must decide the same."""
    async def body(rt):
        for text in (SUCCESS, UNAVAILABLE):
            manual = json.loads(text)
            manual.update(case="manual entry", title="Manual entry")
            manual["incident"].pop("summary")
            manual.pop("description")
            from_file = await run_scenario(rt, text, filename="file.json")
            from_form = await run_scenario(rt, manual, source="manual")
            assert from_form["input_fingerprint"] == from_file["input_fingerprint"]
            for key in ("decision", "reason_code", "second_reservation_created", "matches_expected"):
                assert from_form[key] == from_file[key]
    run(body)


def test_malformed_file_is_rejected_and_state_is_preserved(run):
    async def body(rt):
        await run_scenario(rt, SUCCESS, filename="scenario_success.json")
        before = scenario_state(rt)
        with pytest.raises(ScenarioInputError) as err:
            await run_scenario(rt, MALFORMED, filename="scenario_malformed.json")
        assert "not valid JSON" in err.value.problems[0]["problem"] and "line 9" in err.value.problems[0]["problem"]
        after = scenario_state(rt)
        assert after["last_result"] == before["last_result"] and after["reservations"] == before["reservations"]
        r = await run_scenario(rt, UNAVAILABLE, filename="scenario_unavailable.json")  # a valid file runs afterwards
        assert r["reason_code"] == "CONFLICT" and r["matches_expected"]
    run(body)


def test_invalid_documents_list_every_problem_before_touching_state(run):
    async def body(rt):
        await run_scenario(rt, SUCCESS)
        before = scenario_state(rt)
        bad = json.loads(UNAVAILABLE)
        bad["partner_message"]["payload"]["plan_version"] = "one"
        bad["incident"]["location"]["lat"] = 200
        bad["existing_reservations"][0]["resource_id"] = "AMB-NOPE"
        with pytest.raises(ScenarioInputError) as err:
            await run_scenario(rt, bad)
        paths = {p["path"] for p in err.value.problems}
        assert {"partner_message.payload.plan_version", "incident.location.lat"} <= paths
        bad = json.loads(UNAVAILABLE)
        bad["existing_reservations"][0]["resource_id"] = "AMB-NOPE"
        with pytest.raises(ScenarioInputError) as err:
            await run_scenario(rt, bad)
        assert err.value.problems[0]["path"] == "existing_reservations[0].resource_id"
        for text in ("", "[]", "{}", "﻿" + SUCCESS[:40]):
            with pytest.raises(ScenarioInputError):
                parse_scenario(text)
        assert scenario_state(rt)["last_result"] == before["last_result"]
    run(body)


def test_fixed_simulation_clock_makes_expiry_deterministic(run):
    async def body(rt):
        r = await run_scenario(rt, SUCCESS)
        assert all(m["timestamp"].startswith("2026-12-15T10:00") for m in r["messages"])
        late = json.loads(SUCCESS)
        late["simulation_time"] = "2026-12-15T10:45:00+02:00"   # after requested_until 10:30
        late["expected"] = {"decision": "rejected", "reason_code": "INVALID_INPUT", "reservations_for_plan_after": 0}
        r = await run_scenario(rt, late)
        assert r["matches_expected"], r["checks"]
        expired = json.loads(UNAVAILABLE)
        expired["simulation_time"] = "2026-12-15T10:25:00+02:00"  # the old reservation expired at 10:20
        expired["expected"] = {"decision": "accepted", "reason_code": None, "reservations_for_plan_after": 1}
        r = await run_scenario(rt, expired)
        assert r["matches_expected"], r["checks"]
    run(body)


def test_fingerprint_ignores_labels_but_not_inputs():
    a = parse_scenario(SUCCESS)
    b = copy.deepcopy(json.loads(SUCCESS))
    b.update(case="x", title="y", expected=None)
    assert fingerprint(a) == fingerprint(parse_scenario(b))
    assert fingerprint(a) != fingerprint(parse_scenario(UNAVAILABLE))


def test_review_api_end_to_end(tmp_path):
    from tests.test_api_and_llm import client
    with client(tmp_path) as c:
        assert c.get("/review").status_code == 200
        assert c.get("/api/review-scenario/files").json()["files"] == [
            "scenario_malformed.json", "scenario_success.json", "scenario_unavailable.json"]
        assert c.get("/api/review-scenario/files/..%2Fapp%2Fmain.py").status_code == 404
        c.post("/api/review-scenario/reset")
        r = c.post("/api/review-scenario/run", json={"source": "file", "filename": "scenario_unavailable.json", "content": UNAVAILABLE})
        assert r.status_code == 200 and r.json()["reason_code"] == "CONFLICT"
        assert r.json()["same_inputs_as"] == ["scenario_unavailable.json"]
        state = c.get("/api/review-scenario/state").json()
        bad = c.post("/api/review-scenario/run", json={"source": "file", "filename": "scenario_malformed.json", "content": MALFORMED})
        assert bad.status_code == 422 and "not changed" in bad.json()["error"]["message"]
        assert c.get("/api/review-scenario/state").json()["reservations"] == state["reservations"]
        manual = json.loads(SUCCESS)
        manual["case"] = "manual entry"
        ok = c.post("/api/review-scenario/run", json={"source": "manual", "scenario": manual}).json()
        assert ok["decision"] == "accepted" and ok["same_inputs_as"] == ["scenario_success.json"]
        c.post("/api/reset")
        assert c.get("/api/review-scenario/state").json()["simulation_clock"] is None


def test_citizen_report_after_a_review_run_is_handled_normally(run):
    """A review run must not leave the app in a state that captures real citizen reports."""
    async def body(rt):
        r = await run_scenario(rt, SUCCESS, filename="scenario_success.json")
        assert K.sim_time_active() is None                                  # real clock is back
        assert rt.incident(r["inputs"]["incident"]["incident_id"])["state"] == "closed"
        loc = r["inputs"]["incident"]["location"]
        out = await rt.agents["C1"].submit_report("Car crash on the main road, two people hurt", loc,
                                                  category_hint="road_accident")
        assert not out["merged"] and out["incident"]["incident_id"] != r["inputs"]["incident"]["incident_id"]
    run(body)
