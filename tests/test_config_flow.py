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


async def test_options_default_writes_off_and_preserve_existing_options(hass, entry):
    from custom_components.roborock_routines.config_flow import RoborockRoutinesOptionsFlow

    entry.options = {"unrelated_future_option": 42}
    hass.config_entries.async_get_known_entry.return_value = entry
    instance = RoborockRoutinesOptionsFlow()
    instance.hass = hass
    instance.handler = entry.entry_id
    form = await instance.async_step_init()
    assert form["data_schema"]({}) == {"allow_experimental_writes": False}
    result = await instance.async_step_init({"allow_experimental_writes": True})
    assert result["data"] == {"unrelated_future_option": 42, "allow_experimental_writes": True}
