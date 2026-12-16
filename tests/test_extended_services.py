"""Account/device scope and opt-in/preview gates for experimental actions."""

from contextlib import ExitStack
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
import voluptuous as vol
from homeassistant.core import Context
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError, Unauthorized

from custom_components.roborock_routines import async_setup
from custom_components.roborock_routines.api import MutationOutcomeUnknown
from custom_components.roborock_routines.coordinator import RoutinesCoordinator, VacuumSource
from tests.test_extended_api import routine, workflow

DEVICE = "ha-device-1"


@pytest.fixture
async def setup(hass, source, entry):
    coordinator = RoutinesCoordinator(hass, entry, [VacuumSource("duid-1", DEVICE, "Vacuum")])
    entry.runtime_data = coordinator
    entry.options = {}
    hass.config_entries.async_entries.return_value = [entry]
    hass.config_entries.async_get_entry.return_value = source
    mocks = {}
    with ExitStack() as stack:
        for name, result in {
            "async_get_raw_routines": [routine()],
            "async_get_home_id": 12,
            "async_get_home_routines": [routine()],
            "async_get_routine_order": [{"duid": "duid-1", "sceneIds": [123]}],
            "async_request": {"success": True, "result": {"id": 456}},
        }.items():
            mocks[name] = stack.enter_context(
                patch(
                    "custom_components.roborock_routines.services." + name,
                    new_callable=AsyncMock,
                    return_value=result,
                )
            )
        stack.enter_context(
            patch(
                "custom_components.roborock_routines.services.async_get_clientsession",
                return_value="session",
            )
        )
        await async_setup(hass, {})
        yield entry, mocks


async def call(hass, name, data=None, context=None):
    return await hass.services.async_call(
        "roborock_routines",
        name,
        {"device_id": DEVICE, **(data or {})},
        blocking=True,
        return_response=True,
        context=context,
    )


async def test_home_and_order_reads_do_not_require_writes(hass, setup):
    entry, mocks = setup
    assert (await call(hass, "get_home_routines"))["home_id"] == 12
    assert (await call(hass, "get_routine_order"))["order"][0]["sceneIds"] == [123]
    mocks["async_request"].assert_not_called()


@pytest.mark.parametrize(
    "service,payload",
    [
        ("create_routine", {"name": "New", "workflow": workflow()}),
        ("report_routine_validity", {"routine_id": 123, "invalid_action_ids": []}),
    ],
)
async def test_dry_run_is_default_and_never_mutates(hass, setup, service, payload):
    entry, mocks = setup
    preview = await call(hass, service, payload)
    assert preview["dry_run"] is True
    assert preview["experimental"] is True
    assert "accepted" not in preview
    mocks["async_request"].assert_not_called()


async def test_validity_preview_keeps_before_snapshot(hass, setup):
    result = await call(
        hass, "report_routine_validity", {"routine_id": 123, "invalid_action_ids": []}
    )
    assert result["previous_routine"] == routine()
    assert result["body"][0]["extra"] == '{"other":42,"invalidActions":[]}'


@pytest.mark.parametrize(
    "service,payload",
    [
        ("create_routine", {"name": "New", "workflow": workflow()}),
        ("report_routine_validity", {"routine_id": 123, "invalid_action_ids": []}),
    ],
)
async def test_write_requires_both_option_and_confirmation(hass, setup, service, payload):
    entry, mocks = setup
    with pytest.raises(ServiceValidationError, match="Options"):
        await call(hass, service, {**payload, "dry_run": False, "confirm": True})
    mocks["async_get_raw_routines"].assert_not_called()
    entry.options = {"allow_experimental_writes": True}
    with pytest.raises(ServiceValidationError, match="confirm"):
        await call(hass, service, {**payload, "dry_run": False})
    mocks["async_request"].assert_not_called()


@pytest.mark.parametrize(
    "service,payload,path",
    [
        ("create_routine", {"name": "New", "workflow": workflow()}, "/v2/user/scene"),
        (
            "report_routine_validity",
            {"routine_id": 123, "invalid_action_ids": []},
            "/user/scene/validity",
        ),
    ],
)
async def test_confirmed_enabled_write_sends_once_no_followup(hass, setup, service, payload, path):
    entry, mocks = setup
    entry.options = {"allow_experimental_writes": True}
    result = await call(hass, service, {**payload, "dry_run": False, "confirm": True})
    assert result["accepted"] is True
    assert result["persistence_verified"] is False
    assert mocks["async_request"].await_count == 1
    assert mocks["async_request"].await_args.args[3] == path
    assert mocks["async_get_raw_routines"].await_count == 1


async def test_create_rejects_duplicate_name(hass, setup):
    entry, mocks = setup
    with pytest.raises(ServiceValidationError, match="already exists"):
        await call(hass, "create_routine", {"name": "Test plan", "workflow": workflow()})
    mocks["async_request"].assert_not_called()


@pytest.mark.parametrize(
    "service,payload",
    [
        ("get_home_routines", {}),
        ("report_routine_validity", {"routine_id": 123, "invalid_action_ids": []}),
    ],
)
async def test_unowned_device_never_reaches_cloud(hass, setup, service, payload):
    entry, mocks = setup
    with pytest.raises(ServiceValidationError, match="owns"):
        await call(hass, service, {**payload, "device_id": "other-account"})
    mocks["async_get_raw_routines"].assert_not_called()
    mocks["async_get_home_id"].assert_not_called()


async def test_routine_on_another_device_is_rejected(hass, setup):
    with pytest.raises(ServiceValidationError, match="belong"):
        await call(hass, "report_routine_validity", {"routine_id": 999, "invalid_action_ids": []})


@pytest.mark.parametrize("routine_id,ids", [(True, []), (123, [True]), (0, []), (123, [-1])])
async def test_invalid_ids_fail_schema_validation(hass, setup, routine_id, ids):
    with pytest.raises(vol.Invalid):
        await call(
            hass, "report_routine_validity", {"routine_id": routine_id, "invalid_action_ids": ids}
        )


async def test_non_admin_cannot_use_write_or_preview_actions(hass, setup):
    hass.auth = SimpleNamespace(
        async_get_user=AsyncMock(return_value=SimpleNamespace(is_admin=False))
    )
    with pytest.raises(Unauthorized):
        await call(
            hass,
            "create_routine",
            {"name": "New", "workflow": workflow()},
            context=Context(user_id="not-admin"),
        )


async def test_uncertain_write_propagates_no_retry(hass, setup):
    entry, mocks = setup
    entry.options = {"allow_experimental_writes": True}
    mocks["async_request"].side_effect = MutationOutcomeUnknown(
        "Write outcome unknown; inspect before retrying"
    )
    with pytest.raises(HomeAssistantError, match="outcome unknown"):
        await call(
            hass,
            "create_routine",
            {"name": "New", "workflow": workflow(), "dry_run": False, "confirm": True},
        )
    assert mocks["async_request"].await_count == 1


async def test_disabling_option_during_preparation_prevents_mutation(hass, setup):
    entry, mocks = setup
    entry.options = {"allow_experimental_writes": True}

    async def read(*args):
        entry.options = {}
        return [deepcopy(routine())]

    mocks["async_get_raw_routines"].side_effect = read
    with pytest.raises(ServiceValidationError, match="disabled during"):
        await call(
            hass,
            "report_routine_validity",
            {"routine_id": 123, "invalid_action_ids": [], "dry_run": False, "confirm": True},
        )
    mocks["async_request"].assert_not_called()


async def test_source_unload_during_preparation_blocks_mutation(hass, setup, source):
    from homeassistant.config_entries import ConfigEntryState

    entry, mocks = setup
    entry.options = {"allow_experimental_writes": True}

    async def read(*args):
        source.state = ConfigEntryState.NOT_LOADED
        return [deepcopy(routine())]

    mocks["async_get_raw_routines"].side_effect = read
    with pytest.raises(ServiceValidationError, match="not loaded"):
        await call(
            hass,
            "report_routine_validity",
            {"routine_id": 123, "invalid_action_ids": [], "dry_run": False, "confirm": True},
        )
    mocks["async_request"].assert_not_called()


async def test_text_selector_routine_id_is_accepted(hass, setup):
    result = await call(
        hass, "report_routine_validity", {"routine_id": "123", "invalid_action_ids": []}
    )
    assert result["body"][0]["sceneId"] == 123


async def test_companion_reload_during_preparation_blocks_mutation(hass, setup):
    entry, mocks = setup
    entry.options = {"allow_experimental_writes": True}

    async def read(*args):
        entry.runtime_data = SimpleNamespace(
            vacuums=entry.runtime_data.vacuums,
            source_entry_id=entry.runtime_data.source_entry_id,
        )
        return [deepcopy(routine())]

    mocks["async_get_raw_routines"].side_effect = read
    with pytest.raises(ServiceValidationError, match="changed during"):
        await call(
            hass,
            "report_routine_validity",
            {"routine_id": 123, "invalid_action_ids": [], "dry_run": False, "confirm": True},
        )
    mocks["async_request"].assert_not_called()
