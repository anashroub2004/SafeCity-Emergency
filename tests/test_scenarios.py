"""Joint-acceptance behaviour from the Emergency sector guide and Shared Reference §10, run against mock partners."""
from app import contracts as K


async def medical_report(rt, scenario="SCN-medical-01"):
    d = rt.fixtures["demo_reports"]["SCN-medical-01"]
    res = await rt.c1.submit_report(d["text"], d["location"], category_hint="road_accident", scenario_id=scenario)
    await rt.drain(5)
    return res["incident"]["incident_id"]


async def fire_report(rt, **kw):
    d = rt.fixtures["demo_reports"]["SCN-building-fire"]
    res = await rt.c1.submit_report(d["text"], kw.get("location", d["location"]), category_hint=d["category_hint"],
                                    facility_id=d["facility_id"], scenario_id="SCN-building-fire")
    await rt.drain(5)
    return res["incident"]["incident_id"]


def tasks(rt, task_type, direction=None):
    sql = "SELECT * FROM tasks WHERE task_type = ?" + (" AND direction = ?" if direction else "") + " ORDER BY created_at"
    return rt.db.all(sql, [task_type, direction] if direction else [task_type])


def test_medical_full_lifecycle_one_reservation_one_dispatch(run):
    async def body(rt):
        iid = await medical_report(rt)
        inc = rt.incident(iid)
        assert inc["state"] == "responding" and inc["patient_count"] == 2
        out = rt.db.all("SELECT * FROM messages WHERE direction='out' AND name='emergency.incident.verified'")
        assert len(out) == 1 and out[0]["relationship_id"] == "R11"
        assert inc["medical"]["assessment_state"] == "structured"  # H1 requirements received by C3
        assert [t["status"] for t in tasks(rt, "emergency.resource.reserve")] == ["completed"]
        assert [t["status"] for t in tasks(rt, "emergency.resource.dispatch")] == ["completed"]
        assert len(rt.db.all("SELECT * FROM dispatches")) == 1
        # handover linked to the same incident released the ambulance
        d = rt.db.one("SELECT * FROM dispatches")
        assert d["status"] == "completed" and d["incident_id"] == iid
        # crew positions: increasing sequence, last status arrived
        pos = [m["envelope"]["payload"] for m in rt.db.all("SELECT envelope FROM messages WHERE name='emergency.crew.position' ORDER BY created_at, rowid")]
        assert pos and pos[-1]["status"] == "arrived"
        seqs = [p["sequence"] for p in pos if p["object_id"] == pos[0]["object_id"]]
        assert seqs == sorted(seqs) and len(set(seqs)) == len(seqs)
    run(body)


def test_duplicate_reservation_rejected_with_conflict(run):
    async def body(rt):
        iid = await medical_report(rt)
        reply = await rt.partners.duplicate_reservation(iid)
        assert reply["status"] == "rejected" and reply["payload"]["reason_code"] == "CONFLICT"
        assert len(rt.db.all("SELECT * FROM dispatches")) == 1
    run(body)


def test_road_closure_blocks_stale_dispatch_then_replans(run):
    async def body(rt):
        rt.partners.next_health_mode = "road-medical"
        await medical_report(rt, "SCN-road-medical")
        statuses = [(t["status"], t["reason_code"]) for t in tasks(rt, "emergency.resource.dispatch")]
        assert statuses == [("rejected", "STALE_DATA"), ("completed", None)]
        assert rt.road_state_version() == 2
        first, second = rt.db.all("SELECT * FROM reservations WHERE plan_id LIKE 'PLAN-%' ORDER BY created_at")
        assert first["status"] == "released" and first["plan_version"] == 1  # invalidated plan released, not dispatched
        assert second["plan_version"] == 2 and len(rt.db.all("SELECT * FROM dispatches WHERE plan_id LIKE 'PLAN-%'")) == 1
    run(body)


def test_dispatch_checks_approval_reception_and_plan(run):
    async def body(rt):
        p = rt.partners
        reply = await p.request("H4", "emergency.resource.reserve", {"plan_id": "PLAN-T1", "plan_version": 1, "resource_type": "ambulance",
                                "requested_until": K.in_minutes(10)}, incident=None, rid="R11")
        rsv = reply["payload"]["reservation_id"]
        base = {"reservation_id": rsv, "plan_id": "PLAN-T1", "plan_version": 1, "approval_ref": "APR-H5-OK", "route_id": "ROUTE-1", "road_state_version": 1}
        r = await p.request("H5", "emergency.resource.dispatch", base, incident=None, rid="R11")
        assert r["payload"]["reason_code"] == "STALE_DATA"  # no approved transport plan yet
        plan = {"plan_id": "PLAN-T1", "plan_version": 1, "facility_id": "FAC-DEMO-01", "route_id": "ROUTE-1", "eta_s": 300,
                "road_state_version": 1, "reception_status": "pending", "reservation_id": rsv, "approval_ref": "APR-H5-OK", "valid_until": K.in_minutes(10)}
        await p.event("H5", "healthcare.transport.plan", plan, incident=None, rid="R11"); await rt.drain(2)
        r = await p.request("H5", "emergency.resource.dispatch", base, incident=None, rid="R11")
        assert r["payload"]["reason_code"] == "REJECTED"  # reception not confirmed
        await p.event("H5", "healthcare.transport.plan", {**plan, "reception_status": "confirmed"}, incident=None, rid="R11"); await rt.drain(2)
        r = await p.request("H5", "emergency.resource.dispatch", {**base, "approval_ref": "APR-OTHER"}, incident=None, rid="R11")
        assert r["payload"]["reason_code"] == "APPROVAL_REQUIRED"
        r = await p.request("H5", "emergency.resource.dispatch", base, incident=None, rid="R11")
        assert r["status"] == "completed" and r["payload"]["resource_id"]
        r = await p.request("H5", "emergency.resource.dispatch", base, incident=None, rid="R11")
        assert r["payload"]["reason_code"] == "CONFLICT"  # never a second dispatch
    run(body)


def test_capacity_exhausted(run):
    async def body(rt):
        p = rt.partners
        for i in range(2):
            r = await p.request("H4", "emergency.resource.reserve", {"plan_id": f"PLAN-C{i}", "plan_version": 1, "resource_type": "ambulance",
                                "requested_until": K.in_minutes(10)}, incident=None, rid="R11")
            assert r["status"] == "completed"
        r = await p.request("H4", "emergency.resource.reserve", {"plan_id": "PLAN-C9", "plan_version": 1, "resource_type": "ambulance",
                            "requested_until": K.in_minutes(10)}, incident=None, rid="R11")
        assert r["payload"]["reason_code"] == "INSUFFICIENT_CAPACITY"
    run(body)


def test_building_fire_isolation_hydrants_warning(run):
    async def body(rt):
        iid = await fire_report(rt)
        inc = rt.incident(iid)
        assert {"hydrant_assessment", "energy_isolation", "public_warning", "crew_dispatch"} <= set(inc["plan"]["actions"])
        assert inc["risks"]["risks"]  # C2 recorded predictions with evidence and uncertainty
        hyd = tasks(rt, "water.hydrant.assess")[0]
        assert hyd["status"] == "completed" and hyd["result"]["hydrants"][0]["hydrant_id"] == "HYD-DEMO-01"
        # nothing physical happens before the operator approves
        assert tasks(rt, "energy.isolation.request") == []
        for ap in rt.db.all("SELECT * FROM approvals WHERE status='pending'"):
            await rt.decide_approval(ap["approval_ref"], True)
        await rt.drain(5)
        iso = tasks(rt, "energy.isolation.request")[0]
        assert iso["status"] == "completed" and iso["result"]["isolation_state"] == "simulated_isolated"
        supply = rt.db.one("SELECT payload FROM external_state WHERE key='energy:FAC-DEMO-02'")["payload"]
        assert supply["supply_state"] == "unavailable" and supply["available_kw"] == 0
        assert rt.db.one("SELECT status FROM warnings")["status"] == "released"
    run(body)


def test_isolation_rejected_without_energy_operator_approval(run):
    async def body(rt):
        rt.partners.flags["energy_operator_approves"] = False
        await fire_report(rt)
        ap = rt.db.one("SELECT * FROM approvals WHERE action='energy_isolation'")
        await rt.decide_approval(ap["approval_ref"], True)
        await rt.drain(5)
        iso = tasks(rt, "energy.isolation.request")[0]
        assert iso["status"] == "rejected" and iso["reason_code"] == "APPROVAL_REQUIRED"
        assert iso["result"] is None  # no fabricated isolation confirmation
    run(body)


def test_stale_hydrants_give_failure_not_success(run):
    async def body(rt):
        rt.partners.flags["hydrant_stale"] = True
        await fire_report(rt)
        hyd = tasks(rt, "water.hydrant.assess")[0]
        assert hyd["status"] == "failed" and hyd["reason_code"] == "STALE_DATA"
    run(body)


def test_bin_smoke_holds_collection_until_safe(run):
    async def body(rt):
        reply = await rt.partners.bin_smoke()
        await rt.drain(5)
        assert reply["status"] == "completed" and reply["payload"]["incident_ref"].startswith("INC-")
        statuses = [m["envelope"]["payload"] for m in rt.db.all("SELECT envelope FROM messages WHERE name='emergency.incident.status' ORDER BY created_at, rowid")]
        assert statuses and all(s["collection_hold"] for s in statuses)
        await rt.c3.close_incident(reply["payload"]["incident_ref"])
        await rt.drain(5)
        last = rt.db.all("SELECT envelope FROM messages WHERE name='emergency.incident.status' ORDER BY created_at DESC, rowid DESC")[0]["envelope"]["payload"]
        assert last["incident_state"] == "closed" and last["collection_hold"] is False
    run(body)


def test_duplicate_citizen_reports_are_merged(run):
    async def body(rt):
        iid = await medical_report(rt)
        d = rt.fixtures["demo_reports"]["SCN-medical-01-duplicate"]
        res = await rt.c1.submit_report(d["text"], d["location"], category_hint="road_accident")
        assert res["merged"] and res["incident"]["incident_id"] == iid
        assert rt.incident(iid)["report_count"] == 2
        assert len(rt.db.all("SELECT * FROM incidents")) == 1
    run(body)


def test_road_event_with_old_version_ignored(run):
    async def body(rt):
        await rt.partners.road_closed(); await rt.drain(2)
        assert rt.road_state_version() == 2
        rt.partners.road_version = 1  # replay an older version
        await rt.partners.road_reopened(); await rt.drain(2)
        assert rt.road_state_version() == 2
    run(body)


def test_every_outbound_message_is_a_valid_v3_envelope(run):
    async def body(rt):
        await medical_report(rt)
        await fire_report(rt)
        await rt.partners.bin_smoke(); await rt.drain(5)
        for row in rt.db.all("SELECT envelope FROM messages WHERE direction = 'out'"):
            env = row["envelope"]
            assert K.validate_envelope(env) == [], env
            name = K.contract_name(env)
            if env["message_type"] in ("event", "task_request"):
                fields = {k: v for k, v in env["payload"].items() if k != "task_type"}
                assert K.validate_contract_payload(name, fields) == [], (name, fields)
    run(body)


def test_invalid_inbound_task_is_rejected_with_reason(run):
    async def body(rt):
        reply = await rt.partners.request("H4", "emergency.resource.reserve", {"plan_id": "P", "plan_version": "one",
                                          "resource_type": "ambulance", "requested_until": K.in_minutes(5)}, incident=None, rid="R11")
        assert reply["status"] == "rejected" and reply["payload"]["reason_code"] == "INVALID_INPUT"
        # wrong relationship ID for the contract
        reply = await rt.partners.request("H4", "emergency.resource.reserve", {"plan_id": "P", "plan_version": 1,
                                          "resource_type": "ambulance", "requested_until": K.in_minutes(5)}, incident=None, rid="R05")
        assert reply["payload"]["reason_code"] == "INVALID_INPUT"
    run(body)


def test_automatic_mode_runs_fire_end_to_end_without_manual_steps(run):
    async def body(rt):
        await fire_report(rt)
        await rt.drain(10)
        aps = rt.db.all("SELECT * FROM approvals")
        assert aps and all(a["status"] == "approved" and a["decided_by"] == "auto-policy" for a in aps)
        iso = tasks(rt, "energy.isolation.request")[0]
        assert iso["status"] == "completed" and iso["request"]["approval_ref"].startswith("APR-C3-")
        assert rt.db.one("SELECT status FROM warnings")["status"] in ("released", "all_clear")
        inc = rt.db.one("SELECT * FROM incidents")
        assert inc["state"] == "closed"  # crews arrived -> on-scene team confirmed safe -> closed automatically
        assert rt.db.all("SELECT * FROM messages WHERE name = 'emergency.teaching.summary'")
    run(body, approval_mode="auto")


def test_public_alert_reaches_people_inside_the_radius(run):
    """A released C5 warning is one message for everyone inside the radius; people far away see it as outside."""
    from app.citizen import build_alerts

    async def body(rt):
        iid = await fire_report(rt)
        await rt.drain(10)
        w = rt.db.one("SELECT * FROM warnings")
        assert w["released_at"]
        inc = rt.incident(iid)
        near = build_alerts(rt, inc["lat"] + 0.0005, inc["lon"])["alerts"]
        far = build_alerts(rt, inc["lat"] + 0.1, inc["lon"] + 0.1)["alerts"]
        assert near and near[0]["incident_id"] == iid and near[0]["inside"]
        assert near[0]["message_ar"] and near[0]["message_en"] and near[0]["message_ar"] != near[0]["message_en"]
        assert far and not far[0]["inside"] and far[0]["distance_m"] > far[0]["radius_m"]
        # the incident closes automatically -> the same people get the all-clear
        if inc["state"] == "closed":
            assert near[0]["status"] == "all_clear" and near[0]["cleared_at"]
    run(body, approval_mode="auto")


def test_serious_road_accident_also_warns_people_nearby():
    from app.agents.coordinator import rule_plan
    inc = {"category": "road_accident", "severity": "major", "patient_count": 2, "facility_id": None, "state": "verified"}
    assert "public_warning" in rule_plan(inc, {"risks": []})
