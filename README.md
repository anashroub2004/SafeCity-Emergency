# Smart City: Emergency and Crisis Response module

`module_id: emergency` · Integration Pack **V3.0** · Task 1 (System Foundation)

> **Task 1 review (Management follow-up): [docs/REVIEW.md](docs/REVIEW.md)**: release tag, tested startup, the two
> runnable cases `scenarios/scenario_success.json` and `scenarios/scenario_unavailable.json` (R11 ambulance
> reservation, Healthcare H4 → Emergency C4), expected vs actual results with screenshots and a run log, which agents
> participate, sample partner messages and contribution notes. Review page: **http://localhost:8003/review**.
>
> **Full user and integration guide: [docs/GUIDE.md](docs/GUIDE.md)**: how to run and use the app, a demo script,
> the five agents, Hub connection, every contract with its fields, the joint-test checklist and troubleshooting.
> Arabic team guide: [README_AR.md](README_AR.md).

One independent application with five AI agents, a visible internal workflow, a Hub adapter, synthetic
data and partner tests, built to the Shared Technical Reference v3.0 and the Emergency sector guide.
All data, approvals and actions are **simulated**. There is no real dispatch, switching or personal data.

## Team

Anas Harroub · Laith Hamamdeh · Ibrahim Sharif · Mamoun Al-Sayaarah · Ahmad Al-Amayreh · Iyad Maree (team lead)

## What works in this first version

| Area | Status |
|---|---|
| Frontend | Citizen app (report, live tracking, emergency alerts near you), admin monitoring panel, developer console |
| Backend | FastAPI, `/health`, `/v1/webhook`, `/v1/agents`, dashboard API |
| Database and mock data | SQLite (local, private to this module), synthetic crews, facilities, demo reports |
| Five AI agents | C1-C5 with an LLM (OpenAI-compatible or Anthropic) plus rule validation and rule fallback |
| Agent communication | Internal handoffs published as `agent_activity` with `counterpart_agent_id` and one `correlation_id` per incident |
| Hub adapter | V3.0 envelopes, `task_request -> task_ack -> task_status`, retries with the same `message_id`, idempotent receive, polling + webhook |
| Partner contracts | All 20 Emergency directions of R05, R11, R16, R20, R23, R26 plus `emergency.crew.position` |
| Offline development | Local mock Hub and mock partners (Transportation, Healthcare, Energy, Water, Waste, Education) |
| Public alerts | C5 sends one message (Arabic + English) to everyone inside the warning radius; the citizen app pops it up with sound and a browser notification, then sends the all-clear when the incident closes (simulated) |
| Review scenarios | `/review`: run `scenarios/*.json` or the same inputs by hand; shows inputs, agents, outcome and reason; malformed files are refused without changing state |
| Tests | 44 pytest tests: contract rules, success paths, rejection paths, automatic mode, alerts, review scenarios, citizen and admin API |

**Not done yet (next phase):** live tests with the real Hub and partner teams (Management has not published `HUB_URL` and keys yet).

## Quick start

```bash
# macOS / Linux
./run.sh
# Windows
run.bat
```

Then open **http://localhost:8003**.

| Page | Who it is for |
|---|---|
| `/` SafeCity Emergency | Citizens: report an emergency in 3 taps (type, details, location) and follow it live: progress, ETA, map, safety tips, and a simple "behind the scenes" view of the five agents and the city services involved |
| `/admin` | Admin panel (read-only monitoring): live map, emergencies, what each AI agent is doing, automatic decisions, city services, teams |
| `/developer` | Developers and Management: Hub message log with JSON, agent network, scenarios and negative tests |
| `/review` | Management review: R11 reservation cases from JSON files or manual entry |

Without any settings the app runs offline with the local mock Hub, mock partners and rule-based agents.

Manual start:

```bash
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env                                     # then edit .env
uvicorn app.main:app --reload --port 8003
pytest -q                                                # run the tests
```

### Turning on the LLM

Edit `.env`:

```env
LLM_PROVIDER=openai          # or anthropic
LLM_API_KEY=your-key
LLM_MODEL=model-name-from-your-provider
LLM_BASE_URL=                # only for Gemini / Groq / OpenRouter / Ollama (see .env.example)
```

The header badge shows the active provider. Activity lines are tagged `llm`, `llm+rules` or `rules`.

### Connecting to the real Hub

Set `HUB_URL`, `HUB_API_KEY` and `WEBHOOK_KEY` in `.env` when Management publishes them. The adapter then
registers the five agents (`POST /v1/agents`), creates incidents (`POST /v1/incidents`), sends with
`POST /v1/events` and receives by polling `GET /v1/events?since=<cursor>` (or by Hub push to
`POST /v1/webhook`). Mock partners and the scenario buttons switch off automatically.

## The five agents

| Agent | Wire ID | File | Uses LLM for |
|---|---|---|---|
| C1 Intake and Assessment | `emergency.intake-assessment` | `app/agents/intake.py` | category, severity, patient counts, care needs |
| C2 Secondary Risk Prediction | `emergency.secondary-risk-prediction` | `app/agents/risk.py` | secondary risks with evidence and uncertainty |
| C3 Crisis Coordination | `emergency.crisis-coordination` | `app/agents/coordinator.py` | suggested response actions (safety rules decide) |
| C4 Resource Dispatch | `emergency.resource-dispatch` | `app/agents/dispatch.py` | **nothing**: reservation and dispatch are deterministic |
| C5 Public Warning | `emergency.public-warning` | `app/agents/warning.py` | Arabic + English warning text, learning summary |

Local workflow (sector guide §2): `C1 -> C3; C3 <-> C2; C3 <-> C4; C3 -> C5 after approval`.

Safety design:

* The LLM only suggests. Every answer is validated field by field.
* The rule-based minimum plan is always kept, and unknown actions are dropped.
* Power isolation, crew dispatch, public warnings and the education summary each carry an `approval_ref`. With `APPROVAL_MODE=auto` (default) the system records this simulated approval automatically, so the agents run end to end with no manual step. With `APPROVAL_MODE=manual` a person approves each action in the developer console, for strict contract tests.
* C4 never uses the LLM. It enforces one reservation per plan, one dispatch per reservation, and dispatch only after a confirmed reception, a matching approval and a current route and road version.

## Partner contracts implemented

| R ID | Partner | Direction | Contract | Phase |
|---|---|---|---|---|
| R05 | Transportation | C4 -> T5 | task `transportation.route.plan` | 1 |
| R05 | Transportation | T2 -> C4 | event `transportation.road.closed` / `road.reopened` | 1 |
| R05 | Transportation | C3 -> T5 | task `transportation.evacuation.plan` | 2 |
| R11 | Healthcare | C3 -> H1 | event `emergency.incident.verified` | 1 |
| R11 | Healthcare | H1 -> C3 | event `healthcare.medical.requirements` | 1 |
| R11 | Healthcare | H4 -> C4 | task `emergency.resource.reserve` (we provide) | 1 |
| R11 | Healthcare | H5 -> C4 | event `healthcare.transport.plan`, `healthcare.transport.invalidated` | 1 |
| R11 | Healthcare | H5 -> C4 | task `emergency.resource.dispatch` (we provide) | 1 |
| R11 | Healthcare | H5 -> C3 | event `healthcare.handover.completed` | 1 |
| R16 | Energy | C3 -> E5 | task `energy.isolation.request` | 2 |
| R16 | Energy | E1 -> C3 | event `energy.supply.status` | 2 |
| R20 | Water | W1/W2 -> C1 | event `water.incident.verified`, `water.quality.alert` | 2 |
| R20 | Water | C3 -> W1 | task `water.hydrant.assess` | 2 |
| R23 | Education | C5 -> ED1 | event `emergency.teaching.summary` | 2 |
| R26 | Waste | B2 -> C1 | task `emergency.report.review` (we provide) | 2 |
| R26 | Waste | C3 -> B5 | event `emergency.incident.status` | 2 |
| - | Platform | C4 -> platform | event `emergency.crew.position` (every 2 s while moving) | - |

R27 (Agriculture) has no direct link, so this module sends no R27 traffic.

## Scenarios (offline, mock partners)

Buttons on the dashboard (`POST /api/scenarios/<name>`):

* `SCN-medical-01`: verified incident to H1, requirements back, H4 reserve, H5 plan, approval and dispatch, crew positions, handover.
* `SCN-building-fire`: risks, hydrants, then approvals for power isolation, crew dispatch and public warning.
* `SCN-road-medical`: road closes before dispatch, stale dispatch rejected (`STALE_DATA`), plan invalidated, then a new reservation and dispatch.
* `SCN-bin-smoke`: Waste report review, then collection held until the operator confirms a safe state.
* `SCN-water-quality`: quality alert under review, with no medical claim.
* Negative tests: `NEG-duplicate-reservation` (`CONFLICT`), `NEG-isolation-no-approval` (`APPROVAL_REQUIRED`), `NEG-hydrant-stale` (`STALE_DATA`).
* Events: `EVT-road-closed`, `EVT-road-reopened`, `DUP-medical-report` (deduplication).

Evidence for joint tests: **Trace JSON** on each incident (`GET /api/incidents/<id>/trace`) lists every request, ack, result and event with the agent activity.

## Project layout

```
app/
  main.py            FastAPI app and endpoints
  runtime.py         wiring, envelopes, task lifecycle, inbound routing, approvals
  contracts.py       V3.0 envelope, contract catalogue, validation (single source in code)
  hub.py             RemoteHub (real Hub) and LocalHub (offline)
  llm.py             LLM client (OpenAI-compatible / Anthropic) with JSON extraction
  agents/            C1-C5
  mock_partners.py   offline partner simulation (disabled when HUB_URL is set)
  fixtures/          synthetic data
static/              citizen app, admin panel, developer console (HTML/CSS/JS, Leaflet map)
docs/                user and integration guide with screenshots
schemas/             JSON Schemas generated from contracts.py (scripts/export_schemas.py)
examples/            real envelopes captured from the scenarios (scripts/export_examples.py)
tests/               pytest suite
```

## API summary

| Method | Path | Purpose |
|---|---|---|
| GET | `/health` | `{status, version: "3.0", time}` |
| POST | `/v1/webhook` | Hub push delivery (X-API-Key = WEBHOOK_KEY when set) |
| GET | `/v1/agents` | the five registered agents |
| GET | `/api/state` | dashboard snapshot |
| POST | `/api/reports` | citizen report `{text, lat, lon, category_hint?, facility_id?}` |
| POST | `/api/approvals/{ref}/approve` or `/reject` | simulated operator decision (manual mode) |
| GET | `/api/alerts?lat=&lon=` | public emergency alerts with distance and whether this position is inside the warning area |
| GET | `/api/admin` | admin panel data |
| GET | `/api/incidents/{id}/status` | citizen tracking data |
| POST | `/api/incidents/{id}/close` | operator confirms safe state |
| POST | `/api/incidents/{id}/evacuation` | request ranked evacuation alternatives (advisory) |
| GET | `/api/incidents/{id}/trace` | joint-test evidence |
| POST | `/api/scenarios/{name}` | run an offline scenario |
| POST | `/api/reset` | reset demo data |
