"""Run review scenario files from the command line and print a run log.

Uses the same code as the /review page (app.scenario.run_scenario) on a temporary database, so it never
touches your demo data.

    python scripts/run_scenario.py scenarios/scenario_success.json
    python scripts/run_scenario.py --evidence            # reset, then both cases in both orders + malformed recovery

Exit code 0 when every valid file gave its expected result and every malformed file was rejected.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("PYTHONUTF8", "1")
os.environ["HUB_URL"] = ""
os.environ["LLM_PROVIDER"] = "none"
os.environ["MOCK_DELAY_S"] = "0.01"
os.environ["DB_PATH"] = str(Path(tempfile.mkdtemp()) / "review.db")

from app.config import Settings  # noqa: E402
from app.runtime import Runtime  # noqa: E402
from app.scenario import ScenarioInputError, run_scenario, scenario_state  # noqa: E402

SCN = ROOT / "scenarios"
EVIDENCE_ORDER = ["scenario_unavailable.json", "scenario_success.json", "scenario_malformed.json",
                  "scenario_success.json", "scenario_unavailable.json"]


def summary(state: dict) -> str:
    last = state["last_result"]
    rsv = ", ".join(f"{r['reservation_id']}({r['resource_id']},{r['status']})" for r in state["reservations"]) or "none"
    return (f"last run = {last['filename'] or last['source']} -> {last['decision']}"
            f"{' (' + last['reason_code'] + ')' if last['reason_code'] else ''}; reservations = {rsv}") if last else \
        f"no run yet; reservations = {rsv}"


async def main(files: list[Path]) -> int:
    rt = Runtime(Settings())
    await rt.start()
    ok = True
    try:
        await rt.reset_all()
        print("== Reset: scenario state cleared\n")
        for path in files:
            print(f"== {path.name}")
            try:
                result = await run_scenario(rt, path.read_text(encoding="utf-8"), filename=path.name)
            except ScenarioInputError as exc:
                print("REJECTED INPUT (nothing was run, state unchanged):")
                for p in exc.problems:
                    print(f"  - {p['path']}: {p['problem']}")
                print(f"State after rejection: {summary(scenario_state(rt))}\n")
                ok = ok and "malformed" in path.name
                continue
            for line in result["log"]:
                print(line)
            print("Agents: " + "; ".join(f"{a['code']} {'participates' if a['participates'] else 'not involved'}"
                                         + (f" ({len(a['actions'])} action(s))" if a["actions"] else "")
                                         for a in result["agents"]))
            print(f"Input fingerprint: {result['input_fingerprint']}")
            print(f"Second reservation created: {result['second_reservation_created']}")
            print(f"State after run: {summary(scenario_state(rt))}\n")
            ok = ok and bool(result["matches_expected"]) and not result["second_reservation_created"]
    finally:
        await rt.stop()
    print("ALL CASES AS EXPECTED" if ok else "SOME CASES DID NOT MATCH")
    return 0 if ok else 1


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("files", nargs="*", type=Path)
    ap.add_argument("--evidence", action="store_true", help="run the full review sequence")
    args = ap.parse_args()
    chosen = [SCN / n for n in EVIDENCE_ORDER] if args.evidence or not args.files else args.files
    sys.exit(asyncio.run(main(chosen)))
