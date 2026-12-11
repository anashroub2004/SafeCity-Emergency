"""Envelope and payload rules from Shared Technical Reference v3.0 §2, §4, §5."""
from app import contracts as K


def base_env(**kw):
    env = K.envelope(message_type="event", source_agent="C3", target_module="healthcare",
                     payload={"category": "road_accident", "observed_at": K.iso(), "source_kind": "citizen", "reliability": 0.8,
                              "patient_count": 2, "critical_count": 1, "care_needs": ["trauma"]},
                     correlation_id=K.new_uuid(), scenario_id="SCN-medical-01", relationship_id="R11",
                     event_type="emergency.incident.verified", incident_id="INC-20261205-0001", priority="P1",
                     location={"lat": 31.53, "lon": 35.1})
    env.update(kw)
    return env


def test_builder_produces_valid_envelope():
    env = base_env()
    assert K.validate_envelope(env) == []
    assert env["schema_version"] == "3.0" and env["simulated"] is True
    assert env["source_agent_id"] == "emergency.crisis-coordination"
    assert "status" not in env and "task_id" not in env  # optional fields omitted


def test_rejects_wrong_version_missing_ids_and_bad_location():
    assert any("schema_version" in p for p in K.validate_envelope(base_env(schema_version="2.0")))
    assert any("message_id" in p for p in K.validate_envelope(base_env(message_id="not-a-uuid")))
    assert any("relationship_id" in p for p in K.validate_envelope({k: v for k, v in base_env().items() if k != "relationship_id"}))
    assert any("location" in p for p in K.validate_envelope(base_env(location=[35.1, 31.53])))  # GeoJSON array is not a Point
    assert any("simulated" in p for p in K.validate_envelope(base_env(simulated=False)))


def test_timestamp_needs_offset_and_not_in_future():
    assert K.validate_envelope(base_env(timestamp="2026-12-05T10:42:00")) != []
    future = K.iso(K.now().replace(year=K.now().year + 1))
    assert any("future" in p for p in K.validate_envelope(base_env(timestamp=future)))


def test_rejected_ack_requires_reason_code():
    env = K.envelope(message_type="task_ack", source_agent="C4", target_module="healthcare",
                     payload={"task_type": "emergency.resource.reserve"}, correlation_id=K.new_uuid(),
                     scenario_id="SCN-medical-01", relationship_id="R11", task_id=K.new_uuid(), status="rejected")
    assert any("reason_code" in p for p in K.validate_envelope(env))
    env["payload"]["reason_code"] = "CONFLICT"
    assert K.validate_envelope(env) == []


def test_contract_payload_types():
    ok = {"plan_id": "PLAN-1", "plan_version": 1, "resource_type": "ambulance", "requested_until": K.in_minutes(10)}
    assert K.validate_contract_payload("emergency.resource.reserve", ok) == []
    assert K.validate_contract_payload("emergency.resource.reserve", {**ok, "plan_version": "1"}) == ["plan_version must be int"]
    assert K.validate_contract_payload("emergency.resource.reserve", {k: v for k, v in ok.items() if k != "plan_id"}) == ["missing plan_id"]
    # num_or_null accepts null, unknown is not zero
    supply = {"facility_id": "FAC-DEMO-01", "supply_state": "unavailable", "backup_state": "unknown", "available_kw": None,
              "observed_at": K.iso(), "valid_until": K.in_minutes(5), "source_ref": "FIX-POWER-01"}
    assert K.validate_contract_payload("energy.supply.status", supply) == []


def test_completed_results_require_every_field():
    assert K.validate_contract_payload("emergency.resource.dispatch", {"dispatch_id": "D1", "resource_id": "R1"}, part="result") == ["missing dispatched_at"]


def test_all_agent_ids_match_registry():
    assert set(K.WIRE.values()) == {
        "emergency.intake-assessment", "emergency.secondary-risk-prediction", "emergency.crisis-coordination",
        "emergency.resource-dispatch", "emergency.public-warning"}
