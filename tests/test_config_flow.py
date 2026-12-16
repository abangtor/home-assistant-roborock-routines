"""Verify no-login account selection and duplicate handling."""

from unittest.mock import AsyncMock, MagicMock

from homeassistant.config_entries import ConfigEntryState
from homeassistant.data_entry_flow import FlowResultType

from custom_components.roborock_routines.config_flow import RoborockRoutinesConfigFlow


def flow(hass, source, configured=()):
    instance = RoborockRoutinesConfigFlow()
    instance.hass = hass
    instance.context = {"source": "user"}
    instance._async_current_entries = MagicMock(return_value=list(configured))
    instance.async_set_unique_id = AsyncMock()
    instance._abort_if_unique_id_configured = MagicMock()
    hass.config_entries.async_entries.return_value = [source]
    return instance


async def test_form_only_asks_for_existing_source(hass, source):
    result = await flow(hass, source).async_step_user()
    assert result["type"] == FlowResultType.FORM
    assert [str(key) for key in result["data_schema"].schema] == ["source_entry_id"]


async def test_create_contains_no_credentials(hass, source):
    instance = flow(hass, source)
    result = await instance.async_step_user({"source_entry_id": source.entry_id})
    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert result["data"] == {"source_entry_id": source.entry_id}
    instance.async_set_unique_id.assert_awaited_once_with(source.entry_id)


async def test_no_loaded_source(hass, source):
    source.state = ConfigEntryState.NOT_LOADED
    result = await flow(hass, source).async_step_user()
    assert result["type"] == FlowResultType.ABORT


async def test_prevent_duplicate_account(hass, source, entry):
    result = await flow(hass, source, [entry]).async_step_user()
    assert result["type"] == FlowResultType.ABORT


async def test_source_disappeared(hass, source):
    result = await flow(hass, source).async_step_user({"source_entry_id": "missing"})
    assert result["errors"] == {"base": "source_unavailable"}
