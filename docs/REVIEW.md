# Task 1 review submission: Emergency and Crisis Response

`module_id: emergency` · Integration Pack V3.0 · answers Management's Task 1 follow-up for the Emergency team.

| Item | Value |
|---|---|
| Repository | https://github.com/anashroub2004/SafeCity-Emergency (public, no access request needed) |
| Submitted revision | the commit SHA given in the submission message: the latest commit on `main` that contains this file. Release tag `v1.1-task1-review` ([Releases](https://github.com/anashroub2004/SafeCity-Emergency/releases)) points to the same commit |
| Review page | http://localhost:8003/review after starting the app |
| Scenario files | [`scenarios/scenario_success.json`](../scenarios/scenario_success.json), [`scenarios/scenario_unavailable.json`](../scenarios/scenario_unavailable.json), plus [`scenarios/scenario_malformed.json`](../scenarios/scenario_malformed.json) for the recovery test |
| Evidence | screenshots in [`docs/images/review/`](images/review), [run log](evidence/run_log.txt), [test log](evidence/pytest_log.txt), [sample partner messages](evidence/messages) |

Team: Iyad Maree (team lead) · Anas Harroub · Laith Hamamdeh · Ibrahim Sharif · Mamoun Al-Sayaarah · Ahmad Al-Amayreh

---

## 1. Start the app (tested instructions)

Requirements: Python 3.10 or newer, internet only for `pip install` and the map tiles.

**Windows**

1. Install Python from https://www.python.org/downloads/ and tick **Add python.exe to PATH** in the first installer screen.
2. Download the repository: **Code → Download ZIP** and extract it, or run `git clone https://github.com/anashroub2004/SafeCity-Emergency.git`.
3. Double-click **`run.bat`**. The first start creates `.venv` and installs the requirements (1 to 2 minutes).
4. Open **http://localhost:8003/review**.
5. Optional: double-click **`run_tests.bat`** for the automated tests and the scenario run log.

`run.bat` and `run_tests.bat` switch the console to UTF-8 (`chcp 65001`, `PYTHONUTF8=1`, `PYTHONIOENCODING=utf-8`),
so the Arabic warning texts and the JSON files read and print correctly on Windows. If you start Python yourself
in PowerShell, set the same first:

```powershell
chcp 65001
$env:PYTHONUTF8 = "1"
.venv\Scripts\python -m pytest -q
```

**macOS / Linux**

```bash
git clone https://github.com/anashroub2004/SafeCity-Emergency.git
cd SafeCity-Emergency
./run.sh                                   # then open http://localhost:8003/review
# tests: .venv/bin/python -m pytest -q
```

No `.env` file and no API key are needed for the review. Without settings the app uses the local mock Hub and
rule-based agents, which is exactly what the scenario runs on.

**Fresh-checkout check of this revision:** a clean `git clone` from GitHub was set up in a new folder with a new
virtual environment, `pip install -r requirements.txt`, `pytest` (44 passed), `scripts/run_scenario.py --evidence`
(all cases as expected), then `uvicorn` with `GET /health` and `GET /review` answering 200. That check ran on Linux.
The Windows steps above are the ones the team uses with `run.bat`.

## 2. The scenario: R11 ambulance reservation

Healthcare agent **H4** (`healthcare.ambulance-planning`) sends a `task_request` with
`emergency.resource.reserve` to Emergency agent **C4** (`emergency.resource-dispatch`) on relationship **R11**.
C4 must reserve exactly one ambulance per transport plan.

| | `scenario_success.json` | `scenario_unavailable.json` |
|---|---|---|
| Simulation time | 2026-12-15T10:00:00+02:00 | same |
| Incident | `INC-20261215-0001`, road accident, major, P2, 2 patients | same |
| Request from H4 | plan `PLAN-H-0042` v1, `ambulance`, until 10:30 | same |
| Existing reservation in the file | none | `RSV-EXIST-0001`: `AMB-DEMO-01` already reserved for `PLAN-H-0042` v1 until 10:20 |
| Expected | accepted, one reservation for the plan | rejected `CONFLICT`, still one reservation for the plan |

The conflict file carries its own existing reservation, so it runs straight after a reset, without running the
success case first.

**How a run works (file and manual entry use the same code, `app/scenario.py`):**

1. The whole document is validated first. A bad file is refused with every problem listed, and nothing is reset or changed.
2. The scenario state is reset (incidents, reservations, messages), so the cases run in any order.
3. The simulation clock is fixed at `simulation_time`, so expiry checks give the same decision on every run.
4. The incident and any existing reservations are loaded from the document.
5. The H4 `task_request` envelope is delivered to `Runtime.receive`, the same entry point the Hub uses (poll or webhook).
6. C4 decides with its normal code (`app/agents/dispatch.py`, `handle_reserve`), answers with `task_ack` and,
   when accepted, `task_status completed`.
7. When the run ends, the review incident is closed and the real clock returns, so the citizen app keeps working
   normally next to the review page.
8. The page shows the loaded inputs, every agent and its actions, the outcome, the reason, what happens next,
   reservations before and after, the V3.0 messages and the run log.

## 3. Expected and actual results

All screenshots were taken from this revision at http://localhost:8003/review. The full console log of the same
sequence is in [`docs/evidence/run_log.txt`](evidence/run_log.txt).

| # | Case | How it was run | Expected | Actual | Evidence |
|---|---|---|---|---|---|
| 1 | Unavailable, first after a reset | file upload `scenario_unavailable.json` | rejected, `CONFLICT`, 1 reservation for the plan, no second reservation | rejected, `CONFLICT`, 1 (`RSV-EXIST-0001` only), second reservation: no | [screenshot](images/review/01-unavailable.png) |
| 2 | Success, after case 1 | file upload `scenario_success.json` | accepted, no reason code, 1 reservation for the plan | accepted, `AMB-DEMO-02` reserved, 1 reservation | [screenshot](images/review/02-success.png) |
| 3 | Malformed file | file upload `scenario_malformed.json` | clear error, scenario state unchanged | "not valid JSON: Illegal trailing comma before end of object at line 9, column 24". Last result and reservations unchanged | [screenshot](images/review/03-malformed-rejected.png) |
| 4 | Valid file after the malformed one | `scenario_unavailable.json` button | runs normally | rejected, `CONFLICT`, as in case 1 | [screenshot](images/review/04-valid-after-malformed.png) |
| 5 | Manual entry, unavailable inputs | form filled with the same values | same decision as case 1 | rejected, `CONFLICT`. Same input fingerprint as `scenario_unavailable.json` | [screenshot](images/review/05-manual-unavailable.png) |
| 6 | Manual entry, success inputs | form filled with the same values | same decision as case 2 | accepted. Same input fingerprint as `scenario_success.json` | [screenshot](images/review/06-manual-success.png) |

The opposite order (success first, then unavailable) is covered by the run log and by
`tests/test_review_scenario.py::test_both_cases_run_in_either_order`.

**Manual entry equals JSON playback.** The form builds the same scenario document and posts it to the same endpoint
(`POST /api/review-scenario/run`). The page shows an *input fingerprint* (a hash of the decision inputs) and names
the shipped file with identical inputs. The form's "Equivalent JSON document" can be downloaded and run as a file.

**Fixed simulation time.** Timing affects this decision: an expired reservation no longer blocks the plan, and a
request whose `requested_until` has passed is invalid. Every run therefore fixes the clock at `simulation_time` from
the input. The tests prove both directions: at 10:25 the old reservation (expired 10:20) no longer conflicts, and at
10:45 the request is refused as `INVALID_INPUT`.

## 4. The five agents and who participates

| Agent | Wire ID | Job in the module | In this scenario |
|---|---|---|---|
| C1 Intake and Assessment | `emergency.intake-assessment` | checks citizen and partner reports, merges duplicates, rates severity, creates the incident | **Not involved.** The incident is already verified and is loaded from the input. |
| C2 Secondary Risk Prediction | `emergency.secondary-risk-prediction` | predicts what could happen next (fire spread, smoke, collisions) | **Not involved.** Risks do not affect a reservation. |
| C3 Crisis Coordination | `emergency.crisis-coordination` | builds the response plan and works with the partner modules | **Not involved.** Healthcare already knows the incident (in the full flow C3 sends `emergency.incident.verified` on R11). |
| C4 Resource Dispatch | `emergency.resource-dispatch` | reserves teams exclusively, dispatches them, tracks positions, reacts to road closures | **Participates and decides.** Actions: `reserve_request`, then `reserved` or `duplicate_reservation`. |
| C5 Public Warning | `emergency.public-warning` | sends one warning to everyone in the danger radius, the all-clear, the learning summary | **Not involved.** A reservation is not a public warning. |
| Partner H4 (Healthcare) | `healthcare.ambulance-planning` | Healthcare ambulance planning | **Participates** as the sender of the request (simulated from the input). |

The review page lists all of them with a "Participates" or "Not involved" badge and every recorded action.
The full description of the agents is in [GUIDE.md section 5](GUIDE.md#5-the-five-ai-agents).

## 5. Sample partner messages

The request Healthcare H4 sends to us ([file](evidence/messages/success_1_in_H4_task_request.json)):

```json
{
  "schema_version": "3.0",
  "message_id": "7ab87ce4-4272-47d1-8be9-1083219e4197",
  "message_type": "task_request",
  "source_module": "healthcare",
  "source_agent_id": "healthcare.ambulance-planning",
  "target_module": "emergency",
  "correlation_id": "56636b13-1207-42c4-ae4a-18d3e4832ab8",
  "timestamp": "2026-12-15T10:00:00+02:00",
  "simulated": true,
  "scenario_id": "SCN-R11-ambulance-reservation",
  "payload": {
    "task_type": "emergency.resource.reserve",
    "plan_id": "PLAN-H-0042",
    "plan_version": 1,
    "resource_type": "ambulance",
    "requested_until": "2026-12-15T10:30:00+02:00"
  },
  "relationship_id": "R11",
  "task_id": "0dca895a-5aaa-44f9-b44e-12c158da9bbf",
  "incident_id": "INC-20261215-0001",
  "priority": "P2",
  "location": { "lat": 31.5326, "lon": 35.0998 }
}
```

Our answers: [task_ack accepted](evidence/messages/success_2_out_C4_task_ack_accepted.json),
[task_status completed](evidence/messages/success_3_out_C4_task_status_completed.json) (with `reservation_id`,
`resource_id`, `expires_at`), and in the conflict case
[task_ack rejected with `reason_code: CONFLICT`](evidence/messages/unavailable_2_out_C4_task_ack_rejected.json).

## 6. Automated tests

`pytest -q` runs 44 tests ([log](evidence/pytest_log.txt)). The review requirements are covered in
[`tests/test_review_scenario.py`](../tests/test_review_scenario.py):

* both files describe the same scenario and request; only the existing reservation differs;
* both orders after a reset (success → unavailable and unavailable → success);
* the conflict case right after a reset creates no second reservation and sends no completed status;
* participating agents and valid V3.0 envelopes;
* manual entry gives the same fingerprint and decision as each file;
* the malformed file is refused, the state is preserved, and a valid file runs afterwards;
* invalid documents list every problem before any state changes;
* the fixed simulation clock makes expiry deterministic;
* the HTTP API end to end (422 on a bad file, state unchanged, `same_inputs_as`);
* after a review run the app is back to normal use: real clock, the review incident closed, and a new citizen
  report at the same place becomes its own incident instead of merging into the review fixture.

## 7. Contribution evidence

All commits in this repository were made by the team lead, Iyad Maree
([first commit](https://github.com/anashroub2004/SafeCity-Emergency/commit/6176e22ebbe870bb9ee77ebce4fbfc9c17a19408)).
The other members delivered their parts to the team lead directly (email and WhatsApp), so this revision has no
per-member commit links. The team can give Management a breakdown of each member's work on request.

| Member | Role |
|---|---|
| Iyad Maree | Team lead |
| Anas Harroub | Team member |
| Laith Hamamdeh | Team member |
| Ibrahim Sharif | Team member |
| Mamoun Al-Sayaarah | Team member |
| Ahmad Al-Amayreh | Team member |
