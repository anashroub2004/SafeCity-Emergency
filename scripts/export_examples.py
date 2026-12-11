"""Run the local scenarios offline and save one real envelope per message kind to examples/.

Usage: python scripts/export_examples.py
"""
import asyncio
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.update(LLM_PROVIDER="none", HUB_URL="")

from app.config import Settings  # noqa: E402
from app.runtime import Runtime  # noqa: E402


async def main() -> None:
    s = Settings()
    s.mock_delay_s, s.crew_demo_duration_s, s.crew_step_s = 0.0, 0.2, 0.05
    rt = Runtime(s, db_path=":memory:")
    await rt.start()
    reports = rt.fixtures["demo_reports"]
    for key in ("SCN-medical-01", "SCN-building-fire"):
        d = reports[key]
        await rt.c1.submit_report(d["text"], d["location"], category_hint=d.get("category_hint"),
                                  facility_id=d.get("facility_id"), scenario_id=key)
        await rt.drain(5)
    for ap in rt.db.all("SELECT * FROM approvals WHERE status = 'pending'"):
        await rt.decide_approval(ap["approval_ref"], True)
    await rt.drain(5)
    await rt.partners.bin_smoke()
    iid = rt.db.one("SELECT incident_id FROM incidents WHERE category = 'road_accident'")["incident_id"]
    await rt.partners.duplicate_reservation(iid)
    await rt.drain(5)

    out = ROOT / "examples"
    out.mkdir(exist_ok=True)
    seen = set()
    for row in rt.db.all("SELECT direction, envelope FROM messages ORDER BY created_at, rowid"):
        env = row["envelope"]
        name = (env.get("event_type") or env["payload"].get("task_type")).replace(".", "_")
        key = f"{row['direction']}__{name}__{env['message_type']}__{env.get('status', '')}".rstrip("_")
        if key in seen:
            continue
        seen.add(key)
        (out / f"{key}.json").write_text(json.dumps(env, indent=2, ensure_ascii=False), encoding="utf-8")
    await rt.stop()
    print(f"wrote {len(seen)} example envelopes to {out}")


if __name__ == "__main__":
    asyncio.run(main())
