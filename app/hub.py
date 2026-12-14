"""Hub adapter: the only way the Emergency module talks to other sectors (Shared Reference §1, §3, §4).

* RemoteHub  - real Integration Hub (HUB_URL + X-API-Key). Sends with POST /v1/events, receives by
               polling GET /v1/events?since=<cursor> (baseline) or by POST /v1/webhook (optional push).
* LocalHub   - offline stand-in used when HUB_URL is empty. Issues incident IDs locally and hands
               messages to the local mock partners, so the team can build and demo before the Hub exists.
"""
from __future__ import annotations

import asyncio
import logging
from . import contracts as K
from typing import TYPE_CHECKING

import httpx

from .contracts import AGENTS, MODULE_ID

if TYPE_CHECKING:  # pragma: no cover
    from .runtime import Runtime

log = logging.getLogger("emergency.hub")

RETRY_DELAYS = (2, 10, 30)  # §4: retry transient errors with the same message_id


class HubError(Exception):
    def __init__(self, status: int, body: str):
        super().__init__(f"Hub HTTP {status}: {body[:300]}")
        self.status = status
        self.body = body


class BaseHub:
    mode = "base"

    def __init__(self, rt: "Runtime"):
        self.rt = rt
        self.connected = False
        self.last_error: str | None = None
        self.sent = 0
        self.received = 0

    def status(self) -> dict:
        return {"mode": self.mode, "connected": self.connected, "sent": self.sent,
                "received": self.received, "last_error": self.last_error}

    async def start(self) -> None: ...
    async def stop(self) -> None: ...
    async def register_agents(self) -> None: ...
    async def create_incident(self, body: dict) -> str: raise NotImplementedError
    async def send(self, env: dict) -> dict: raise NotImplementedError


class LocalHub(BaseHub):
    mode = "local-mock"

    async def start(self) -> None:
        self.connected = True

    async def register_agents(self) -> None:
        for short, a in AGENTS.items():
            self.rt.db.set_kv(f"registered:{a['agent_id']}", "local")

    async def create_incident(self, body: dict) -> str:
        """Same behaviour as POST /v1/incidents: INC-YYYYMMDD-NNNN, replay of a message_id returns the same ID."""
        db = self.rt.db
        existing = db.get_kv(f"incident_msg:{body['message_id']}")
        if existing:
            return existing
        day = K.now().strftime("%Y%m%d")
        n = int(db.get_kv(f"incident_seq:{day}", "0")) + 1
        while db.one("SELECT 1 AS x FROM incidents WHERE incident_id = ?", [f"INC-{day}-{n:04d}"]):
            n += 1  # never reuse a number already taken (e.g. by an incident loaded from a review scenario)
        db.set_kv(f"incident_seq:{day}", n)
        incident_id = f"INC-{day}-{n:04d}"
        db.set_kv(f"incident_msg:{body['message_id']}", incident_id)
        return incident_id

    async def send(self, env: dict) -> dict:
        self.sent += 1
        partners = self.rt.partners
        if partners and env.get("target_module") not in (MODULE_ID, "platform"):
            self.rt.spawn(partners.on_message(env))
        return {"message_id": env["message_id"], "accepted": True}


class RemoteHub(BaseHub):
    mode = "remote"

    def __init__(self, rt: "Runtime"):
        super().__init__(rt)
        s = rt.settings
        self.base = s.hub_url
        self.headers = {"X-API-Key": s.hub_api_key, "Content-Type": "application/json"}
        self.client = httpx.AsyncClient(timeout=15)
        self._poller: asyncio.Task | None = None

    async def start(self) -> None:
        try:
            r = await self.client.get(f"{self.base}/health")
            self.connected = r.status_code == 200
        except httpx.HTTPError as exc:
            self.connected = False
            self.last_error = str(exc)
        self._poller = asyncio.create_task(self._poll_loop())

    async def stop(self) -> None:
        if self._poller:
            self._poller.cancel()
        await self.client.aclose()

    async def _post(self, path: str, body: dict) -> dict:
        last: Exception | None = None
        for attempt, delay in enumerate((0, *RETRY_DELAYS)):
            if delay:
                await asyncio.sleep(delay)
            try:
                r = await self.client.post(f"{self.base}{path}", headers=self.headers, json=body)
            except httpx.HTTPError as exc:  # transient network error -> retry same body/message_id
                last = exc
                continue
            if r.status_code in (200, 201, 202):
                self.connected = True
                return r.json() if r.content else {}
            if r.status_code in (500, 503):
                last = HubError(r.status_code, r.text)
                continue
            raise HubError(r.status_code, r.text)  # 400/401/403/404/409 are not retried
        self.connected = False
        self.last_error = str(last)
        raise last or HubError(503, "unavailable")

    async def register_agents(self) -> None:
        for short, a in AGENTS.items():
            body = {"agent_id": a["agent_id"], "module_id": MODULE_ID, "display_name": a["display_name"], "role": a["role"]}
            try:
                await self._post("/v1/agents", body)
                self.rt.db.set_kv(f"registered:{a['agent_id']}", "hub")
            except Exception as exc:
                self.last_error = f"register {a['agent_id']}: {exc}"
                log.error(self.last_error)

    async def create_incident(self, body: dict) -> str:
        data = await self._post("/v1/incidents", body)
        return data["incident_id"]

    async def send(self, env: dict) -> dict:
        try:
            data = await self._post("/v1/events", env)
            self.sent += 1
            return data
        except Exception as exc:
            self.last_error = str(exc)
            raise

    async def _poll_loop(self) -> None:
        """Baseline delivery: poll events scoped to our module; save the cursor only after the batch."""
        db = self.rt.db
        while True:
            cursor = db.get_kv("hub_cursor", "0")
            try:
                r = await self.client.get(f"{self.base}/v1/events", headers=self.headers, params={"since": cursor})
                if r.status_code == 200:
                    self.connected = True
                    data = r.json()
                    for env in data.get("items", []):
                        if env.get("target_module") == MODULE_ID:
                            self.received += 1
                            await self.rt.receive(env)
                    if data.get("next_cursor"):
                        db.set_kv("hub_cursor", data["next_cursor"])
                else:
                    self.last_error = f"poll HTTP {r.status_code}"
            except httpx.HTTPError as exc:
                self.connected = False
                self.last_error = f"poll: {exc}"
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # never let the poller die
                self.last_error = f"poll: {exc}"
                log.exception("poll loop error")
            await asyncio.sleep(self.rt.settings.poll_interval_s)
