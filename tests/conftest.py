"""Local tests use real HA classes and mocked cloud/source boundaries."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant


@pytest.fixture
async def hass(tmp_path):
    instance = HomeAssistant(str(tmp_path))
    instance.config_entries = MagicMock()
    yield instance
    await instance.async_block_till_done()
    instance.import_executor.shutdown(wait=True)


@pytest.fixture
def source():
    return SimpleNamespace(
        entry_id="official-entry",
        domain="roborock",
        state=ConfigEntryState.LOADED,
        title="Test Roborock account",
        data={
            "username": "test@example.invalid",
            "user_data": {
                "rriot": {
                    "u": "test-u",
                    "s": "test-s",
                    "h": "test-h",
                    "k": "test-k",
                    "r": {"a": "https://api.example.invalid"},
                }
            },
        },
        async_on_state_change=MagicMock(return_value=lambda: None),
    )


@pytest.fixture
def entry():
    return SimpleNamespace(
        entry_id="companion-entry",
        domain="roborock_routines",
        data={"source_entry_id": "official-entry"},
        state=ConfigEntryState.LOADED,
        async_on_unload=MagicMock(),
        async_create_background_task=AsyncMock(),
    )
