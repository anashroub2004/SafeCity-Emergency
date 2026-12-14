import asyncio
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("LLM_PROVIDER", "none")
os.environ.setdefault("HUB_URL", "")

from app.config import Settings  # noqa: E402
from app.runtime import Runtime  # noqa: E402


def fast_settings(**overrides) -> Settings:
    s = Settings()
    s.hub_url = ""
    s.llm_provider = "none"
    s.mock_partners = True
    s.mock_delay_s = 0.0
    s.crew_demo_duration_s = 0.2
    s.crew_step_s = 0.05
    s.approval_mode = "manual"
    s.auto_approve_delay_s = 0.0
    s.auto_close_after_s = 0.0
    for k, v in overrides.items():
        setattr(s, k, v)
    return s


@pytest.fixture
def run():
    """Run an async test body on a fresh Runtime with an in-memory database and mock partners."""
    def _run(body, **overrides):
        async def main():
            rt = Runtime(fast_settings(**overrides), db_path=":memory:")
            await rt.start()
            try:
                return await body(rt)
            finally:
                await rt.drain(5)
                await rt.stop()
        return asyncio.run(main())
    return _run


@pytest.fixture(autouse=True)
def _real_clock():
    """Review scenarios fix the simulation clock; make sure no test leaks it into the next one."""
    from app import contracts as K
    K.clear_sim_time()
    yield
    K.clear_sim_time()
