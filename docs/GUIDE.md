# SafeCity Emergency: user and integration guide

`module_id: emergency` · Integration Pack **V3.0** · Smart City Multi-Agent Ecosystem, Trends final project

This guide explains how to run, use and connect the **Emergency and Crisis Response** module. It is written for:

* **Management and the integration team**, who connect all modules through the Integration Hub (read sections 1, 2 and 6 first).
* **Partner teams** (Transportation, Healthcare, Energy, Water, Waste, Education), who exchange messages with us (section 6).
* **Our own team members**, who run, demo and extend the app (sections 2 to 5 and 8 to 10).

> Everything is **simulated**: no real dispatch, no real power switching, no real public broadcast and no personal data.
> In a real emergency people must call the local emergency number.

Team: Iyad Maree (team lead) · Anas Harroub · Laith Hamamdeh · Ibrahim Sharif · Mamoun Al-Sayaarah · Ahmad Al-Amayreh

## Contents

1. [The module in one minute](#1-the-module-in-one-minute)
2. [Run it](#2-run-it)
3. [Using the app](#3-using-the-app)
4. [Five-minute demo script](#4-five-minute-demo-script)
5. [The five AI agents](#5-the-five-ai-agents)
6. [Integration with the Hub and partner modules](#6-integration-with-the-hub-and-partner-modules)
7. [Configuration reference](#7-configuration-reference)
8. [Safety rules and approvals](#8-safety-rules-and-approvals)
9. [Project structure and tests](#9-project-structure-and-tests)
10. [Troubleshooting](#10-troubleshooting)

---

## 1. The module in one minute

**Problem.** When an emergency happens in the city, reports arrive late and incomplete, teams are sent without
knowing the road state, hospitals are not ready, and people nearby are not warned.

**Solution.** A citizen reports the emergency in three taps. Five AI agents then work together: they assess the
report, predict secondary risks, plan the response with other city services, send the right team on a safe route,
and warn everyone in the danger area with one message.

```mermaid
flowchart LR
    citizen([Citizen app]) -->|report| C1
    subgraph Emergency module
        C1[C1 Intake and Assessment] --> C3[C3 Crisis Coordination]
        C3 <--> C2[C2 Secondary Risk Prediction]
        C3 <--> C4[C4 Resource Dispatch]
        C3 --> C5[C5 Public Warning]
    end
    C5 -->|one alert to everyone in the radius| citizen
    C3 <-->|R11| HC[Healthcare]
    C4 <-->|R05 routes, road closures| TR[Transportation]
    C4 <-->|R11 reserve and dispatch| HC
    C3 <-->|R16 power isolation| EN[Energy]
    C3 <-->|R20 hydrants| WA[Water]
    WA -->|R20 alerts| C1
    WS[Waste] -->|R26 report review| C1
    C3 -->|R26 status| WS
    C5 -->|R23 learning summary| ED[Education]
```

All partner traffic goes through the **Integration Hub** as V3.0 envelopes. Agriculture (R27) has no link with us.

## 2. Run it

### Requirements

* Python **3.10 or newer** (tested with 3.13). On Windows install it from python.org or with
  `winget install Python.Python.3.12`, and tick "Add python.exe to PATH".
* Internet is only needed for the map tiles and, if you turn it on, the AI model. Everything else works offline.

### One-click start

| System | Command |
|---|---|
| Windows | double-click `run.bat` |
| macOS / Linux | `./run.sh` |

The script creates a virtual environment, installs the packages, copies `.env.example` to `.env` the first time,
and starts the server on **port 8003**. Then open:

| Page | Address | Who it is for |
|---|---|---|
| Citizen app | http://localhost:8003/ | the person reporting an emergency, and everyone who should receive alerts |
| Admin panel | http://localhost:8003/admin | read-only monitoring of the whole system |
| Developer console | http://localhost:8003/developer | Hub message log with JSON, agent network, test scenarios |
| Review scenarios | http://localhost:8003/review | Management review: JSON playback and manual entry of the R11 reservation cases |
| Health check | http://localhost:8003/health | the Hub and Management |

### Manual start

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env               # Windows: copy .env.example .env
uvicorn app.main:app --reload --port 8003
```

With an empty `.env` the app runs fully **offline**: a local mock Hub, mock partner modules and rule-based agents.

### Turning on the AI model

Edit `.env` (never commit this file; it is in `.gitignore`):

```env
LLM_PROVIDER=openai
LLM_API_KEY=your-key
LLM_MODEL=gemini-3.8-flash
LLM_BASE_URL=https://generativelanguage.googleapis.com/v1beta/openai
```

Any OpenAI-compatible provider works (OpenAI, Google Gemini, Groq, OpenRouter, local Ollama), and so does
Anthropic (`LLM_PROVIDER=anthropic`). Restart the app after editing `.env`. The badge in the developer console
shows the active model, and every agent action is tagged `llm`, `llm+rules` or `rules`.

If the main model is busy or slow, the app retries once and then tries the backup models in `LLM_FALLBACK_MODELS`
(for Gemini, `gemini-3.5-flash-lite` is tried automatically). If every model fails, the agents fall back to the
rules, so the app never stops.

## 3. Using the app

### 3.1 Citizen app (`/`)

| Home and nearby alerts | Report in three steps | Emergency alert popup |
|---|---|---|
| ![Citizen home](images/citizen-home.png) | ![Report step 1](images/citizen-report.png) | ![Emergency alert](images/citizen-alert.png) |

**Report an emergency**

1. Press the red **Report an emergency** button.
2. Choose the type: fire, road accident, medical, gas leak, flood or something else.
3. Tap the details that apply (for example "People inside", "Someone trapped"), choose how many people are hurt,
   and optionally write a note.
4. Place the pin on the map, or press **Use my location**, then **Send report**.

**Follow the report.** The tracking screen updates every 1.5 seconds and shows:

* a headline such as "Help is on the way · about 2 min", and the six steps from "Report received" to "Resolved";
* the live map with the report, the team moving on its route, hydrants and the alert area;
* safety tips for this type of emergency and the public warning text;
* **Behind the scenes**: what each of the five agents did last, in plain words, with an "AI" tag when the model was used;
* **City services helping**: which other modules (Transportation, Healthcare, Energy, Water) are involved.

![Tracking screen](images/citizen-tracking.png)

Past reports are kept in the browser under **Your reports** on the home screen.

**Emergency alerts near you.** When C5 releases a public warning, every open copy of the citizen app checks every
3 seconds whether the person is inside the warning radius. If so it shows:

* a full-screen **Emergency alert** in Arabic and English, with a sound;
* a browser notification, if the person pressed **Turn on alert sound and notifications**;
* a red strip at the top of every page while the danger lasts;
* a green **All clear** message when the incident is closed.

By default alerts use the demo area. **Use my location** in the "Alerts near you" card uses the real position.
To show this in a demo, open the citizen app in two browser windows: report from one, watch the alert arrive in the other.

### 3.2 Admin panel (`/admin`)

Read-only monitoring for a supervisor. There is no manual step to do here, because the agents act on their own.

![Admin panel](images/admin.png)

* Counters: active emergencies, teams on the way, teams available, reports today, active public alerts, automatic decisions.
* Live city map with incidents, routes, teams and alert areas.
* Emergencies list (click one to open its tracking screen).
* Public alerts sent, with the Arabic and English text.
* AI agents at work, automatic decisions (each with its `approval_ref`), city services, teams.

### 3.3 Developer console (`/developer`)

For developers, Management and partner teams during joint tests.

![Developer console](images/developer.png)

* **New incident report**: send a free-text report straight to C1.
* **Scenarios**: one-click tests with mock partners (see the list below).
* **Agent network**: lines light up when agents exchange work.
* **Hub message log**: every envelope in and out. Click a row to see the full JSON.
* **Incidents**: **Trace JSON** gives joint-test evidence (every request, ack, result and event of one incident).
* **Reset demo data**: clears all incidents and starts fresh. Use it before a demo.

| Scenario | What it shows |
|---|---|
| `SCN-medical-01` | road accident: incident to Healthcare, requirements back, reserve, transport plan, dispatch, crew positions, handover |
| `SCN-building-fire` | fire: risks, hydrants, power isolation, crew dispatch, public warning |
| `SCN-road-medical` | road closes before dispatch: stale dispatch rejected (`STALE_DATA`), plan invalidated, new reservation |
| `SCN-bin-smoke` | Waste worker reports smoke: incident created, waste collection held until safe |
| `SCN-water-quality` | water quality alert under review, no medical claim |
| `NEG-duplicate-reservation` | second reservation for the same plan is rejected (`CONFLICT`) |
| `NEG-isolation-no-approval` | power isolation without approval is rejected (`APPROVAL_REQUIRED`) |
| `NEG-hydrant-stale` | old hydrant data fails the task (`STALE_DATA`) |
| `EVT-road-closed` / `EVT-road-reopened` | Transportation closes or reopens `SEG-DEMO-01` |
| `DUP-medical-report` | a second report of the same accident is merged, not duplicated |

Scenario buttons only work in offline mode. When `HUB_URL` is set, the real partners answer instead.

### 3.4 Review scenarios (`/review`)

The page Management uses to check the module. It runs the **R11 ambulance reservation** (Healthcare H4 asks C4 to
reserve an ambulance) from `scenarios/scenario_success.json`, `scenarios/scenario_unavailable.json`, any uploaded
file of the same format, or the same inputs typed into a form. Each run resets the scenario state, fixes the
simulation clock, and shows the loaded inputs, the agents and their actions, the outcome with its reason, the
reservations before and after, the V3.0 messages and a run log. A malformed file is refused with the exact problem
and leaves everything unchanged. Details, expected results and screenshots: [REVIEW.md](REVIEW.md).

From the command line, the same runner prints a log: `python scripts/run_scenario.py --evidence`.

## 4. Five-minute demo script

1. Open `/developer` and press **Reset demo data**.
2. Open the citizen app `/` in two windows side by side, and `/admin` in a third tab.
3. Window 1: **Report an emergency** → Fire → "Inside a building", "People inside" → 0 hurt → pin → **Send report**.
4. Show the tracking screen: assessment, plan, team on the way, the agents "behind the scenes".
5. Window 2: the **Emergency alert** pops up for the person in the area. Press OK.
6. `/admin`: the new emergency, the alert area on the map, automatic decisions, city services.
7. `/developer`: open a message in the **Hub message log** to show a real V3.0 envelope, then **Trace JSON**.
8. Wait for the team to arrive: the incident is resolved automatically and Window 2 receives **All clear**.

## 5. The five AI agents

| Agent | Wire ID | What it does | Uses the AI model for | File |
|---|---|---|---|---|
| C1 Intake and Assessment | `emergency.intake-assessment` | validates reports, merges duplicates (same category within 200 m and 30 min), rates severity, counts patients, creates the incident | category, severity, patient count, care needs | `app/agents/intake.py` |
| C2 Secondary Risk Prediction | `emergency.secondary-risk-prediction` | predicts what could happen next (fire spread, smoke, collisions, leaks) with likelihood, impact and uncertainty | the risk list | `app/agents/risk.py` |
| C3 Crisis Coordination | `emergency.crisis-coordination` | builds the response plan with a priority (P1-P4), asks partner modules for help, closes the incident | extra plan actions, checked by safety rules | `app/agents/coordinator.py` |
| C4 Resource Dispatch | `emergency.resource-dispatch` | reserves teams, requests routes, dispatches, tracks crew positions, reacts to road closures | **nothing**: dispatch is fully rule-based | `app/agents/dispatch.py` |
| C5 Public Warning | `emergency.public-warning` | writes one warning for everyone in the danger radius, sends it, sends the all-clear, writes the learning summary for Education | the Arabic and English warning text and the summary | `app/agents/warning.py` |

**Internal workflow:** `C1 → C3`, `C3 ↔ C2`, `C3 ↔ C4`, `C3 → C5`. Every handoff is recorded as an
`agent_activity` message with `counterpart_agent_id`, and all messages of one incident share one `correlation_id`.

**Example: building fire**

1. C1 classifies the report as `building_fire`, severity critical, and creates `INC-YYYYMMDD-NNNN`.
2. C3 asks C2 for secondary risks (smoke, spread to neighbours).
3. C3 plans: hydrant check (Water), power isolation of the building (Energy), crew dispatch (C4), public warning (C5).
4. C4 reserves a fire crew, asks Transportation for a route, dispatches it and publishes its position every 2 seconds.
5. C5 sends one alert (Arabic and English) to everyone within 300 to 500 m.
6. When the crew arrives and the scene is safe, C3 closes the incident, C5 sends the all-clear and a learning summary to Education.

## 6. Integration with the Hub and partner modules

This section is for the integration team. Our module follows the Shared Technical Reference V3.0 and the
Emergency sector guide.

### 6.1 Identity

| Item | Value |
|---|---|
| `module_id` | `emergency` |
| Agents | `emergency.intake-assessment`, `emergency.secondary-risk-prediction`, `emergency.crisis-coordination`, `emergency.resource-dispatch`, `emergency.public-warning` |
| Relationships | R05 Transportation, R11 Healthcare (phase 1); R16 Energy, R20 Water, R23 Education, R26 Waste (phase 2) |
| Health | `GET /health` → `{"status": "ok", "version": "3.0", "time": "..."}` |

### 6.2 Connecting to the real Hub

Put the values from Management in `.env` and restart:

```env
HUB_URL=https://hub.example.org     # given by Management
HUB_API_KEY=...                     # our key for the Hub
WEBHOOK_KEY=...                     # optional: the key the Hub sends when it pushes to us
```

What happens when `HUB_URL` is set:

| Step | Call | Notes |
|---|---|---|
| Register agents | `POST /v1/agents` once per agent | body `{agent_id, module_id, display_name, role}` |
| Create incidents | `POST /v1/incidents` | the Hub returns `INC-YYYYMMDD-NNNN`; C1 uses it |
| Send messages | `POST /v1/events` | header `X-API-Key: HUB_API_KEY` |
| Receive messages | `GET /v1/events?since=<cursor>` every 2 s | baseline delivery; the cursor is saved after each batch |
| Receive by push (optional) | Hub calls our `POST /v1/webhook` | we check `X-API-Key` against `WEBHOOK_KEY`; 200 only after the message is stored |
| Retries | 2 s, 10 s, 30 s | only on network errors, 500 and 503, always with the **same `message_id`** |
| Duplicates | same `message_id` received twice | processed once, answered `{"duplicate": true}` |

Mock partners and the scenario buttons switch off automatically, so only real partners answer.

**Our webhook address for the Hub:** `http://<our-host>:8003/v1/webhook`.
Messages whose `target_module` is not `emergency` are refused with `403 FORBIDDEN`.

### 6.3 Message format

Every message is a V3.0 envelope. A real example we send to Healthcare (`examples/out__emergency_incident_verified__event.json`):

```json
{
  "schema_version": "3.0",
  "message_id": "f27c4973-c338-46db-8a3e-0a97d5215853",
  "message_type": "event",
  "source_module": "emergency",
  "source_agent_id": "emergency.crisis-coordination",
  "target_module": "healthcare",
  "correlation_id": "cc3538eb-079e-4308-ad42-725ee97fff92",
  "timestamp": "2026-12-11T16:07:25+03:00",
  "simulated": true,
  "scenario_id": "SCN-medical-01",
  "payload": {
    "category": "road_accident",
    "observed_at": "2026-12-11T16:07:25+03:00",
    "source_kind": "citizen",
    "reliability": 0.8,
    "patient_count": 2,
    "critical_count": 1,
    "care_needs": [
      "trauma",
      "unconscious"
    ]
  },
  "relationship_id": "R11",
  "event_type": "emergency.incident.verified",
  "incident_id": "INC-20261211-0001",
  "priority": "P1",
  "location": {
    "lat": 31.5326,
    "lon": 35.0998
  }
}
```

Rules we follow and expect from partners:

* `message_id` and `correlation_id` are UUIDv4; one `correlation_id` per incident.
* `timestamp` is ISO 8601 with a time-zone offset; `simulated` is always `true`.
* `message_type` is `event`, `task_request`, `task_ack`, `task_status` or `agent_activity`.
* Tasks follow `task_request → task_ack (accepted | rejected + reason_code) → task_status (completed | failed)`, with the same `task_id`.
* Reason codes we use: `INVALID_INPUT`, `NO_ROUTE`, `STALE_DATA`, `SERVICE_UNAVAILABLE`, `CONFLICT`,
  `APPROVAL_REQUIRED`, `REJECTED`, `TIMEOUT`, `INSUFFICIENT_CAPACITY`.
* Locations are GeoJSON-style `Point {lat, lon}`; routes are `LineString`.
* Priorities are `P1` (most urgent) to `P4`.

### 6.4 Contracts

These tables are generated from `app/contracts.py`, the single source of truth in our code. JSON Schemas for
every contract are in [`schemas/`](../schemas) and real captured envelopes are in [`examples/`](../examples).

### Messages we SEND (Emergency -> partners)

| R | Contract | Type | From | To | Required payload fields | Result fields (task_status completed) | Phase |
|---|---|---|---|---|---|---|---|
| R05 | `transportation.route.plan` | task | C4 `emergency.resource-dispatch` | T5 `transportation.transportation-coordination` | `origin`, `destination`, `mode`, `purpose` | `route_id`, `geometry`, `eta_s`, `road_state_version`, `valid_until` | 1 |
| R05 | `transportation.evacuation.plan` | task | C3 `emergency.crisis-coordination` | T5 `transportation.transportation-coordination` | `origin`, `destinations`, `purpose` | `routes`, `road_state_version`, `valid_until` | 2 |
| R11 | `emergency.incident.verified` | event | C3 `emergency.crisis-coordination` | H1 `healthcare.intake-assessment` | `category`, `observed_at`, `source_kind`, `reliability`, `patient_count`, `critical_count`, `care_needs` | - | 1 |
| R16 | `energy.isolation.request` | task | C3 `emergency.crisis-coordination` | E5 `energy.energy-optimization` | `facility_id`, `reason`, `approval_ref`, `requested_at` | `facility_id`, `isolation_state`, `effective_at`, `approval_ref`, `source_ref` | 2 |
| R20 | `water.hydrant.assess` | task | C3 `emergency.crisis-coordination` | W1 `water.pressure-flow` | `incident_point`, `radius_m` | `hydrants`, `observed_at`, `valid_until`, `source_ref` | 2 |
| R23 | `emergency.teaching.summary` | event | C5 `emergency.public-warning` | ED1 `education.city-data` | `dataset_id`, `category`, `window_start`, `window_end`, `summary`, `approval_ref`, `source_ref`, `data_kind` | - | 2 |
| R26 | `emergency.incident.status` | event | C3 `emergency.crisis-coordination` | B5 `waste.coordination` | `report_id`, `incident_state`, `collection_hold`, `observed_at` | - | 2 |
| - | `emergency.crew.position` | event | C4 `emergency.resource-dispatch` | platform `platform` | `object_id`, `sequence`, `observed_at`, `status` | - | - |

### Messages we ACCEPT (partners -> Emergency)

| R | Contract | Type | From | To | Required payload fields | Result fields (task_status completed) | Phase |
|---|---|---|---|---|---|---|---|
| R05 | `transportation.road.closed` | event | T2 `transportation.road-status` | C4 `emergency.resource-dispatch` | `segment_id`, `effective_from`, `road_state_version`, `approval_ref`, `effective_until` | - | 1 |
| R05 | `transportation.road.reopened` | event | T2 `transportation.road-status` | C4 `emergency.resource-dispatch` | `segment_id`, `effective_from`, `road_state_version`, `approval_ref` | - | 1 |
| R11 | `healthcare.medical.requirements` | event | H1 `healthcare.intake-assessment` | C3 `emergency.crisis-coordination` | `patient_count`, `care_needs`, `assessment_state`, `source_ref` | - | 1 |
| R11 | `emergency.resource.reserve` | task | H4 `healthcare.ambulance-planning` | C4 `emergency.resource-dispatch` | `plan_id`, `plan_version`, `resource_type`, `requested_until` | `reservation_id`, `resource_id`, `expires_at` | 1 |
| R11 | `healthcare.transport.plan` | event | H5 `healthcare.preparation-handover` | C4 `emergency.resource-dispatch` | `plan_id`, `plan_version`, `facility_id`, `route_id`, `eta_s`, `road_state_version`, `reception_status`, `reservation_id`, `approval_ref`, `valid_until` | - | 1 |
| R11 | `emergency.resource.dispatch` | task | H5 `healthcare.preparation-handover` | C4 `emergency.resource-dispatch` | `reservation_id`, `plan_id`, `plan_version`, `approval_ref`, `route_id`, `road_state_version` | `dispatch_id`, `resource_id`, `dispatched_at` | 1 |
| R11 | `healthcare.transport.invalidated` | event | H5 `healthcare.preparation-handover` | C4 `emergency.resource-dispatch` | `plan_id`, `plan_version`, `reservation_id`, `reason_code` | - | 1 |
| R11 | `healthcare.handover.completed` | event | H5 `healthcare.preparation-handover` | C3 `emergency.crisis-coordination` | `plan_id`, `plan_version`, `dispatch_id`, `facility_id`, `completed_at` | - | 1 |
| R16 | `energy.supply.status` | event | E1 `energy.energy-monitoring` | C3 `emergency.crisis-coordination` | `facility_id`, `supply_state`, `backup_state`, `available_kw`, `observed_at`, `valid_until`, `source_ref` | - | 2 |
| R20 | `water.incident.verified` | event | W1 `water.pressure-flow` | C1 `emergency.intake-assessment` | `asset_id`, `zone_id`, `category`, `observed_at`, `severity`, `source_ref` | - | 2 |
| R20 | `water.quality.alert` | event | W2 `water.water-quality` | C1 `emergency.intake-assessment` | `zone_id`, `parameter`, `measured_value`, `unit`, `severity`, `observed_at`, `source_ref` | - | 2 |
| R26 | `emergency.report.review` | task | B2 `waste.citizen-reports` | C1 `emergency.intake-assessment` | `report_id`, `source_ref`, `category`, `observed_at`, `reliability` | `report_id`, `incident_ref`, `report_state` | 2 |

### 6.5 What each partner team needs to do

| Partner | Must send to us | Must answer from us |
|---|---|---|
| Transportation | `transportation.road.closed` and `road.reopened` events with a rising `road_state_version` | `transportation.route.plan` task (ack + completed with `route_id`, `geometry`, `eta_s`, `road_state_version`, `valid_until`); `transportation.evacuation.plan` task |
| Healthcare | `healthcare.medical.requirements`, `transport.plan`, `transport.invalidated`, `handover.completed` events; `emergency.resource.reserve` and `emergency.resource.dispatch` tasks | receive `emergency.incident.verified` events |
| Energy | `energy.supply.status` events | `energy.isolation.request` task (always carries our `approval_ref`) |
| Water | `water.incident.verified`, `water.quality.alert` events | `water.hydrant.assess` task (we reject data older than `valid_until` as `STALE_DATA`) |
| Waste | `emergency.report.review` task | receive `emergency.incident.status` events |
| Education | nothing | receive `emergency.teaching.summary` events (anonymised, human-approved) |

### 6.6 Joint test checklist

1. `GET /health` returns `version 3.0`.
2. The five agents appear in the Hub after start-up (`POST /v1/agents`).
3. Send one report from the citizen app; the incident ID comes from the Hub.
4. Check our outgoing messages in the Hub log and in our `/developer` message log (same `message_id`).
5. The partner answers; our log shows `IN` lines and the incident moves forward.
6. Repeat a message with the same `message_id`; it must be processed only once.
7. Try one negative case with the partner (for example a stale road version) and check the `reason_code`.
8. Save the evidence: **Trace JSON** of the incident (`GET /api/incidents/<id>/trace`).

### 6.7 Local API (used by our pages)

| Method | Path | Purpose |
|---|---|---|
| POST | `/api/reports` | citizen report `{text, lat, lon, category_hint?, facility_id?}` |
| GET | `/api/incidents/{id}/status` | citizen tracking data |
| GET | `/api/alerts?lat=&lon=` | public alerts with distance and whether the position is inside the area |
| GET | `/api/admin` | admin panel data |
| GET | `/api/state` | developer console snapshot |
| GET | `/api/messages/{message_id}` | one stored envelope |
| GET | `/api/incidents/{id}/trace` | joint-test evidence |
| POST | `/api/incidents/{id}/close` | confirm safe state and close |
| POST | `/api/incidents/{id}/evacuation` | request evacuation routes (advisory) |
| POST | `/api/approvals/{ref}/approve` or `/reject` | manual approval (only with `APPROVAL_MODE=manual`) |
| GET / POST | `/api/scenarios`, `/api/scenarios/{name}` | offline scenarios |
| POST | `/api/reset` | reset demo data |

## 7. Configuration reference

All settings live in `.env` (copy from `.env.example`). Empty values use the defaults.

| Setting | Default | Meaning |
|---|---|---|
| `HUB_URL` | empty | real Hub address; empty = offline mock Hub |
| `HUB_API_KEY` | empty | our key for the Hub (`X-API-Key`) |
| `WEBHOOK_KEY` | empty | key the Hub must send to our `/v1/webhook` |
| `HUB_POLL_INTERVAL_S` | `2` | polling interval |
| `MOCK_PARTNERS` | `true` | offline partner simulation (ignored when `HUB_URL` is set) |
| `MOCK_DELAY_S` | `0.8` | simulated partner response time |
| `LLM_PROVIDER` | `none` | `openai`, `anthropic` or `none` |
| `LLM_API_KEY` | empty | key for the AI provider |
| `LLM_MODEL` | empty | model name from the provider |
| `LLM_BASE_URL` | empty | needed for Gemini, Groq, OpenRouter, Ollama |
| `LLM_TIMEOUT_S` | `25` | seconds before a model call is abandoned |
| `LLM_FALLBACK_MODELS` | empty | backup models, comma-separated |
| `LLM_REASONING_EFFORT` | empty | `low` or `minimal` for thinking models |
| `APPROVAL_MODE` | `auto` | `auto` = simulated approvals recorded automatically; `manual` = approve in `/developer` |
| `AUTO_APPROVE_DELAY_S` | `1` | delay before an automatic approval |
| `AUTO_CLOSE_AFTER_S` | `15` | seconds after the team arrives before the incident closes automatically |
| `DB_PATH` | `data/emergency.db` | SQLite file (private to this module) |
| `DEFAULT_SCENARIO_ID` | `SCN-local-dev` | `scenario_id` on messages |
| `CREW_POSITION_INTERVAL_S` | `2` | how often crew positions are published |
| `CREW_DEMO_DURATION_S` | `30` | how long a simulated trip takes |

## 8. Safety rules and approvals

* The AI model only **suggests**. Every answer is checked field by field; unknown actions are dropped and the
  rule-based minimum plan is always kept.
* C4 never uses the AI model. One reservation per plan, one dispatch per reservation, and dispatch only after a
  confirmed reception, a matching approval and a current route and road version.
* Power isolation, crew dispatch, public warnings and the Education summary each carry an `approval_ref`.
  With `APPROVAL_MODE=auto` the system records this simulated approval itself (`decided_by: auto-policy`) and
  everything runs end to end. With `APPROVAL_MODE=manual` a person approves each one in `/developer`.
* Public warnings contain no personal data and only basic safety advice.
* The Education summary is anonymised.

## 9. Project structure and tests

```
app/
  main.py            FastAPI app, pages and endpoints
  runtime.py         wiring, envelopes, task lifecycle, inbound routing, approvals
  contracts.py       V3.0 envelope, contract catalogue and validation
  hub.py             RemoteHub (real Hub) and LocalHub (offline)
  llm.py             AI client (OpenAI-compatible / Anthropic), retries and fallback models
  citizen.py         plain-language data for the citizen app, alerts and admin panel
  agents/            C1-C5
  mock_partners.py   offline partner simulation
  fixtures/          synthetic teams, facilities, hydrants, road segments, demo reports
static/              citizen app, admin panel, developer console (HTML, CSS, JS, Leaflet map)
schemas/             JSON Schemas generated from contracts.py
examples/            real envelopes captured from the scenarios
docs/                this guide, REVIEW.md (Task 1 review evidence) and screenshots
scenarios/           review scenario files (success, unavailable, malformed)
tests/               pytest suite
```

Run the tests with `pytest -q` (44 tests: contract rules, success and rejection paths, automatic mode, alerts, review scenarios,
citizen and admin API, AI fallback). Regenerate schemas and examples with:

```bash
python scripts/export_schemas.py
python scripts/export_examples.py
```

## 10. Troubleshooting

| Problem | Fix |
|---|---|
| `run.bat` closes at once or says Python is missing | install Python 3.10+ and tick "Add to PATH", then run `run.bat` again |
| `Address already in use` / port 8003 busy | close the other server window, or start with `--port 8004` |
| Agents show `rules`, not `llm` | check the key, model and base URL in `.env`; hover over the LLM badge in `/developer` or read the `WARNING emergency.llm` line in the server window. `401/403` = wrong key; `503` = provider busy (backup model is used); `ReadTimeout` = slow model |
| The map is grey | the map tiles need internet (OpenStreetMap) |
| No alert popup | the person must be inside the radius (demo area by default), and sound needs one click on the page first |
| Old incidents look stuck | press **Reset demo data** in `/developer` |
| Hub badge in `/developer` is red | check `HUB_URL` and `HUB_API_KEY`; hover over the badge to read the last error |
| `.env` appears in `git status` | it must not be committed: it holds the keys. `.gitignore` already excludes it |
