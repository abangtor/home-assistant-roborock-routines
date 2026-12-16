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
    form = await instance.async_step_settings()
    assert form["data_schema"]({}) == {"allow_experimental_writes": False}
    result = await instance.async_step_settings({"allow_experimental_writes": True})
    assert result["data"] == {"unrelated_future_option": 42, "allow_experimental_writes": True}


def options_flow(hass, entry, count=1):
    from types import SimpleNamespace

    from custom_components.roborock_routines.config_flow import RoborockRoutinesOptionsFlow

    entry.options = {
        "allow_experimental_writes": False,
        "future_option": 42,
        "map_entities": {"device-1": "image.first", "device-2": "camera.second"},
    }
    entry.runtime_data = SimpleNamespace(
        vacuums=[
            SimpleNamespace(device_id=f"device-{i + 1}", name=f"Vacuum {i + 1}")
            for i in range(count)
        ]
    )
    hass.config_entries.async_get_known_entry.return_value = entry
    instance = RoborockRoutinesOptionsFlow()
    instance.hass = hass
    instance.handler = entry.entry_id
    return instance


async def test_options_menu_separates_map_and_write_settings(hass, entry):
    result = await options_flow(hass, entry).async_step_init()
    assert result["type"] == FlowResultType.MENU
    assert result["menu_options"] == ["settings", "maps"]


async def test_single_vacuum_map_suggested_not_defaulted_and_persists(hass, entry):
    instance = options_flow(hass, entry)
    hass.states.async_set("image.first", "2026-12-16")
    form = await instance.async_step_maps()
    assert form["step_id"] == "map"
    assert form["data_schema"]({}) == {}  # clearing must not reinsert the old entity
    assert next(iter(form["data_schema"].schema)).description["suggested_value"] == "image.first"
    hass.states.async_set("camera.new", "idle")
    result = await instance.async_step_map({"map_entity_id": "camera.new"})
    assert result["data"]["map_entities"] == {"device-1": "camera.new", "device-2": "camera.second"}
    assert result["data"]["future_option"] == 42
    assert result["data"]["allow_experimental_writes"] is False


async def test_map_clear_only_removes_selected_vacuum(hass, entry):
    instance = options_flow(hass, entry, 2)
    form = await instance.async_step_maps()
    assert form["step_id"] == "maps"
    await instance.async_step_maps({"device_id": "device-2"})
    result = await instance.async_step_map({})
    assert result["data"]["map_entities"] == {"device-1": "image.first"}


async def test_map_options_validate_selected_vacuum(hass, entry):
    instance = options_flow(hass, entry, 2)
    result = await instance.async_step_maps({"device_id": "not-owned"})
    assert result["errors"] == {"base": "vacuum_unavailable"}


async def test_map_options_reject_missing_or_wrong_entity_domain(hass, entry):
    instance = options_flow(hass, entry)
    await instance.async_step_maps()
    hass.states.async_set("light.test", "on")
    for entity_id in ("light.test", "image.missing"):
        result = await instance.async_step_map({"map_entity_id": entity_id})
        assert result["errors"] == {"map_entity_id": "invalid_map"}


async def test_map_options_require_loaded_vacuums_without_blocking_general_options(hass, entry):
    instance = options_flow(hass, entry, 0)
    result = await instance.async_step_maps()
    assert result["reason"] == "no_vacuums"
    result = await instance.async_step_settings({"allow_experimental_writes": True})
    assert result["data"]["map_entities"] == entry.options["map_entities"]
