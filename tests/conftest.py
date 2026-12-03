from __future__ import annotations

import httpx
import pytest

from teleint.core.config import Settings
from teleint.integrations.factory import build_integrations
from teleint.storage.database import Database


@pytest.fixture
def db(tmp_path):
    database = Database(f"sqlite:///{tmp_path / 't.sqlite'}")
    database.upgrade()
    return database


def make_settings(tmp_path, env: dict[str, str] | None = None) -> Settings:
    base = {
        "TELEINT_DATABASE_URL": f"sqlite:///{tmp_path / 'run.sqlite'}",
        "TELEINT_OUTPUT_DIR": str(tmp_path / "out"),
        "TELEINT_HTTP_RETRIES": "2",
    }
    base.update(env or {})
    return Settings.from_env(base)


@pytest.fixture
def settings(tmp_path):
    return make_settings(tmp_path)


@pytest.fixture
async def integrations(settings):
    integ = build_integrations(settings, client=httpx.AsyncClient())
    for svc in integ.http_services():
        svc.retry.base_delay = 0.01
    yield integ
    await integ.aclose()
