"""Check lifecycle, device attachment, response action and stale-data safety."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.exceptions import ConfigEntryNotReady, HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.update_coordinator import UpdateFailed
from roborock.exceptions import RoborockInvalidCredentials

from custom_components.roborock_routines import async_setup, async_setup_entry, async_unload_entry
from custom_components.roborock_routines.api import RoutineDataError
from custom_components.roborock_routines.coordinator import (
    RoutinesCoordinator,
    VacuumSource,
    discover_vacuums,
)
from custom_components.roborock_routines.sensor import RoutineConfigurationsSensor

VACUUM = VacuumSource("duid-1", "ha-device-1", "Test vacuum")
ROUTINES = [{"id": 1, "name": "Plan", "param": {"action": {"items": []}}}]


async def test_coordinator_uses_current_source_credentials(hass, source, entry):
    hass.config_entries.async_get_entry.return_value = source
    coordinator = RoutinesCoordinator(hass, entry, [VACUUM])
    with (
        patch(
            "custom_components.roborock_routines.coordinator.async_get_clientsession",
            return_value="session",
        ),
        patch(
            "custom_components.roborock_routines.coordinator.async_get_raw_routines",
            new_callable=AsyncMock,
        ) as read,
    ):
        read.return_value = ROUTINES
        assert await coordinator._async_update_data() == {"duid-1": ROUTINES}
        source.data = {**source.data, "new_auth": True}
        await coordinator._async_update_data()
        assert read.await_args.args == ("session", source.data, "duid-1")


@pytest.mark.parametrize("state", [ConfigEntryState.NOT_LOADED, ConfigEntryState.SETUP_RETRY])
async def test_unloaded_source_never_calls_api(hass, source, entry, state):
    source.state = state
    hass.config_entries.async_get_entry.return_value = source
    coordinator = RoutinesCoordinator(hass, entry, [VACUUM])
    with patch(
        "custom_components.roborock_routines.coordinator.async_get_raw_routines",
        new_callable=AsyncMock,
    ) as read:
        with pytest.raises(UpdateFailed, match="must be loaded"):
            await coordinator._async_update_data()
        read.assert_not_called()


@pytest.mark.parametrize(
    "error", [TimeoutError(), RoutineDataError("bad"), RoborockInvalidCredentials("bad")]
)
async def test_refresh_failures_are_unavailable_not_empty_success(hass, source, entry, error):
    hass.config_entries.async_get_entry.return_value = source
    coordinator = RoutinesCoordinator(hass, entry, [VACUUM])
    with (
        patch("custom_components.roborock_routines.coordinator.async_get_clientsession"),
        patch(
            "custom_components.roborock_routines.coordinator.async_get_raw_routines",
            side_effect=error,
        ),
        pytest.raises(UpdateFailed),
    ):
        await coordinator._async_update_data()


async def test_discovery_skips_docks_non_v1_and_disabled_devices(hass, source):
    source.runtime_data = {
        "vac": SimpleNamespace(duid="duid-1", properties_api=SimpleNamespace(routines=object())),
        "dock": SimpleNamespace(),
        "other": SimpleNamespace(api=object()),
    }
    registry = MagicMock(spec=dr.DeviceRegistry)
    registry.async_get_device.return_value = SimpleNamespace(
        id="ha-device-1",
        config_entries={source.entry_id},
        config_entry_id=source.entry_id,
        disabled_by=None,
        name="Vacuum",
        name_by_user=None,
    )
    registry.async_get_device_by_identifier = MagicMock(
        return_value=registry.async_get_device.return_value
    )
    with patch(
        "custom_components.roborock_routines.coordinator.dr.async_get", return_value=registry
    ):
        assert discover_vacuums(hass, source) == [VacuumSource("duid-1", "ha-device-1", "Vacuum")]
        registry.async_get_device.return_value.disabled_by = "user"
        assert discover_vacuums(hass, source) == []


async def test_unknown_runtime_fails_clearly(hass, source):
    source.runtime_data = object()
    with pytest.raises(RoutineDataError, match="unsupported"):
        discover_vacuums(hass, source)


async def test_sensor_attaches_to_official_device_and_excludes_workflow_history(hass, entry):
    coordinator = RoutinesCoordinator(hass, entry, [VACUUM])
    coordinator.async_set_updated_data({"duid-1": ROUTINES})
    device = SimpleNamespace(id=VACUUM.device_id, config_entry_id="official-entry")
    registry = MagicMock(spec=dr.DeviceRegistry)
    registry.async_get.return_value = device
    with patch("custom_components.roborock_routines.sensor.dr.async_get", return_value=registry):
        sensor = RoutineConfigurationsSensor(coordinator, VACUUM)
    assert sensor.device_info is None
    assert sensor.device_entry is device
    registry.async_get.assert_called_once_with(VACUUM.device_id)
    assert sensor.native_value == 1
    assert sensor.extra_state_attributes == {"routines": ROUTINES}
    assert "routines" in sensor._unrecorded_attributes
    coordinator.async_set_update_error(UpdateFailed("offline"))
    assert sensor.available is False


async def test_setup_waits_for_source(hass, source, entry):
    hass.config_entries.async_get_entry.return_value = None
    with pytest.raises(ConfigEntryNotReady):
        await async_setup_entry(hass, entry)
    source.state = ConfigEntryState.NOT_LOADED
    hass.config_entries.async_get_entry.return_value = source
    with pytest.raises(ConfigEntryNotReady):
        await async_setup_entry(hass, entry)


async def test_setup_and_unload_lifecycle_and_source_state_hook(hass, source, entry):
    hass.config_entries.async_get_entry.return_value = source
    hass.config_entries.async_forward_entry_setups = AsyncMock()
    hass.config_entries.async_unload_platforms = AsyncMock(return_value=True)
    hass.config_entries.async_reload = AsyncMock(return_value=True)
    with (
        patch("custom_components.roborock_routines.discover_vacuums", return_value=[VACUUM]),
        patch.object(
            RoutinesCoordinator, "async_config_entry_first_refresh", new_callable=AsyncMock
        ),
    ):
        assert await async_setup_entry(hass, entry)
    hass.config_entries.async_forward_entry_setups.assert_awaited_once()
    source.state = ConfigEntryState.UNLOAD_IN_PROGRESS
    source.async_on_state_change.call_args.args[0]()
    assert entry.runtime_data.last_update_success is False
    source.state = ConfigEntryState.LOADED
    source.async_on_state_change.call_args.args[0]()
    await hass.async_block_till_done()
    hass.config_entries.async_reload.assert_awaited_once_with(entry.entry_id)
    assert await async_unload_entry(hass, entry)


async def prepare_service(hass, source, entry):
    coordinator = RoutinesCoordinator(hass, entry, [VACUUM])
    coordinator.async_set_updated_data({"duid-1": ROUTINES})
    entry.runtime_data = coordinator
    hass.config_entries.async_entries.return_value = [entry]
    hass.config_entries.async_get_entry.return_value = source
    await async_setup(hass, {})
    return coordinator


async def test_response_service_is_read_only_and_returns_independent_copy(hass, source, entry):
    coordinator = await prepare_service(hass, source, entry)
    with patch.object(coordinator, "async_request_refresh", new_callable=AsyncMock) as refresh:
        result = await hass.services.async_call(
            "roborock_routines",
            "get_routines",
            {"device_id": VACUUM.device_id},
            blocking=True,
            return_response=True,
        )
        refresh.assert_not_called()
    assert result["routines"] == ROUTINES
    result["routines"].clear()
    assert coordinator.data["duid-1"] == ROUTINES
    assert set(hass.services.async_services()["roborock_routines"]) == {
        "get_routines",
        "get_home_routines",
        "get_routine_order",
        "create_routine",
        "report_routine_validity",
        "backup_routines",
        "delete_routine_backup",
        "acknowledge_restore_job",
        "get_routine_backups",
        "restore_routines",
        "get_management_data",
        "set_routine_icon",
        "save_routine",
        "delete_routine",
        "reconcile_saved_tasks",
        "acknowledge_management_job",
    }


async def test_response_service_refreshes_when_requested(hass, source, entry):
    coordinator = await prepare_service(hass, source, entry)
    with patch.object(coordinator, "async_request_refresh", new_callable=AsyncMock) as refresh:
        await hass.services.async_call(
            "roborock_routines",
            "get_routines",
            {"device_id": VACUUM.device_id, "refresh": True},
            blocking=True,
            return_response=True,
        )
        refresh.assert_awaited_once()


async def test_response_service_rejects_other_devices(hass, source, entry):
    await prepare_service(hass, source, entry)
    with pytest.raises(ServiceValidationError, match="No loaded"):
        await hass.services.async_call(
            "roborock_routines",
            "get_routines",
            {"device_id": "unrelated"},
            blocking=True,
            return_response=True,
        )


async def test_response_service_rejects_failed_data_and_unloaded_source(hass, source, entry):
    coordinator = await prepare_service(hass, source, entry)
    coordinator.async_set_update_error(UpdateFailed("offline"))
    with pytest.raises(HomeAssistantError, match="unavailable"):
        await hass.services.async_call(
            "roborock_routines",
            "get_routines",
            {"device_id": VACUUM.device_id},
            blocking=True,
            return_response=True,
        )
    source.state = ConfigEntryState.NOT_LOADED
    with pytest.raises(HomeAssistantError, match="not loaded"):
        await hass.services.async_call(
            "roborock_routines",
            "get_routines",
            {"device_id": VACUUM.device_id},
            blocking=True,
            return_response=True,
        )


async def test_current_ha_platform_keeps_existing_device_without_creating_duplicate(hass, entry):
    from homeassistant.helpers.entity_platform import EntityPlatform

    if not hasattr(EntityPlatform, "_async_get_entity_device"):
        pytest.skip("Direct existing-device attachment is a current HA API; exercised in CI")
    coordinator = RoutinesCoordinator(hass, entry, [VACUUM])
    device = SimpleNamespace(id=VACUUM.device_id, config_entry_id="official-entry")
    registry = MagicMock(spec=dr.DeviceRegistry)
    registry.async_get.return_value = device
    with patch("custom_components.roborock_routines.sensor.dr.async_get", return_value=registry):
        sensor = RoutineConfigurationsSensor(coordinator, VACUUM)
        resolved = EntityPlatform._async_get_entity_device(
            SimpleNamespace(hass=hass), sensor, entry.entry_id, None
        )
    assert resolved is device
    registry.async_get_or_create.assert_not_called()
    registry.async_update_device.assert_not_called()


async def test_source_unload_during_request_does_not_publish_success(hass, source, entry):
    hass.config_entries.async_get_entry.return_value = source
    coordinator = RoutinesCoordinator(hass, entry, [VACUUM])

    async def read(*args):
        source.state = ConfigEntryState.NOT_LOADED
        return ROUTINES

    with (
        patch("custom_components.roborock_routines.coordinator.async_get_clientsession"),
        patch(
            "custom_components.roborock_routines.coordinator.async_get_raw_routines",
            side_effect=read,
        ),
        pytest.raises(UpdateFailed, match="unloaded during"),
    ):
        await coordinator._async_update_data()
