"""Generate JSON Schemas (draft 2020-12) for the V3.0 envelope and every Emergency contract.

Usage: python scripts/export_schemas.py   -> writes schemas/*.json
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from app import contracts as K  # noqa: E402

POINT = {"type": "object", "required": ["lat", "lon"], "additionalProperties": False,
         "properties": {"lat": {"type": "number", "minimum": -90, "maximum": 90}, "lon": {"type": "number", "minimum": -180, "maximum": 180}}}
LINESTRING = {"type": "object", "required": ["type", "coordinates"], "properties": {
    "type": {"const": "LineString"},
    "coordinates": {"type": "array", "minItems": 2, "items": {"type": "array", "minItems": 2, "maxItems": 2, "items": {"type": "number"}}}}}
TIME = {"type": "string", "format": "date-time", "description": "ISO 8601 with explicit offset"}
TYPES = {
    "str": {"type": "string", "minLength": 1},
    "int": {"type": "integer", "minimum": 0},
    "num": {"type": "number", "minimum": 0},
    "num_or_null": {"type": ["number", "null"], "minimum": 0},
    "bool": {"type": "boolean"},
    "time": TIME,
    "Point": POINT,
    "LineString": LINESTRING,
    "str[]": {"type": "array", "items": {"type": "string", "minLength": 1}},
    "Stop[]": {"type": "array", "items": {"type": "object", "required": ["stop_id", "lat", "lon"],
                                          "properties": {"stop_id": {"type": "string"}, "lat": {"type": "number"}, "lon": {"type": "number"}}}},
    "Hydrant[]": {"type": "array", "items": {"type": "object", "required": ["hydrant_id", "location", "pressure_kpa", "observed_at", "valid_until"],
                                             "properties": {"hydrant_id": {"type": "string"}, "location": POINT, "pressure_kpa": {"type": "number", "minimum": 0},
                                                            "observed_at": TIME, "valid_until": TIME}}},
    "EvacRoute[]": {"type": "array", "items": {"type": "object", "required": ["destination_id", "route_id", "geometry", "eta_s"],
                                               "properties": {"destination_id": {"type": "string"}, "route_id": {"type": "string"},
                                                              "geometry": LINESTRING, "eta_s": {"type": "integer", "minimum": 0}}}},
}


def obj(required: dict, optional: dict, extra: dict | None = None) -> dict:
    props = {**{k: TYPES[v] for k, v in {**required, **optional}.items()}, **(extra or {})}
    return {"type": "object", "required": list(required) + list((extra or {}).keys() & {"task_type"}), "properties": props}


def main() -> None:
    out = ROOT / "schemas"
    out.mkdir(exist_ok=True)
    envelope = {
        "$schema": "https://json-schema.org/draft/2020-12/schema", "title": "Smart City message envelope v3.0",
        "type": "object",
        "required": ["schema_version", "message_id", "message_type", "source_module", "source_agent_id", "target_module",
                     "correlation_id", "timestamp", "simulated", "payload"],
        "properties": {
            "schema_version": {"const": "3.0"},
            "message_id": {"type": "string", "format": "uuid"}, "correlation_id": {"type": "string", "format": "uuid"},
            "message_type": {"enum": sorted(K.MESSAGE_TYPES)},
            "source_module": {"enum": sorted(K.MODULE_IDS)}, "source_agent_id": {"type": "string"},
            "target_module": {"enum": sorted(K.MODULE_IDS)},
            "relationship_id": {"type": "string", "pattern": "^R(0[1-9]|1[0-9]|2[0-8])$"},
            "event_type": {"type": "string"}, "task_id": {"type": "string", "format": "uuid"},
            "incident_id": {"type": "string", "pattern": "^INC-[0-9]{8}-[0-9]{4}$"},
            "timestamp": TIME, "simulated": {"const": True}, "payload": {"type": "object"},
            "status": {"enum": sorted(K.TASK_STATUSES | K.ACTIVITY_STATUSES)},
            "priority": {"enum": sorted(K.PRIORITIES)}, "scenario_id": {"type": "string", "pattern": "^SCN-"},
            "location": POINT,
        },
    }
    (out / "envelope.v3.schema.json").write_text(json.dumps(envelope, indent=2), encoding="utf-8")
    index = {}
    for name, c in K.CONTRACTS.items():
        doc = {"$schema": "https://json-schema.org/draft/2020-12/schema", "title": name,
               "x-kind": c["kind"], "x-relationship_id": c["relationship_id"], "x-direction": f"{c['sender']} -> {c['receiver']}",
               "x-phase": c["phase"]}
        if c["kind"] == "task":
            tt = {"task_type": {"const": name}}
            doc["request"] = obj(c["required"], c["optional"], tt)
            doc["completed_result"] = obj(c["result"], c["result_optional"], tt)
        else:
            doc["payload"] = obj(c["required"], c["optional"])
        (out / f"{name}.schema.json").write_text(json.dumps(doc, indent=2), encoding="utf-8")
        index[name] = {"kind": c["kind"], "relationship_id": c["relationship_id"], "direction": doc["x-direction"], "phase": c["phase"]}
    (out / "index.json").write_text(json.dumps(index, indent=2), encoding="utf-8")
    print(f"wrote {len(index) + 2} files to {out}")


if __name__ == "__main__":
    main()
