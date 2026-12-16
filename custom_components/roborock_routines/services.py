"""Additional cloud reads and explicitly enabled, non-retrying experimental writes."""

from copy import deepcopy

import voluptuous as vol
from aiohttp import ClientError
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import SupportsResponse
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.service import async_register_admin_service
from roborock.exceptions import RoborockException

from .api import (
    MutationOutcomeUnknown,
    RoutineDataError,
    async_get_home_id,
    async_get_home_routines,
    async_get_raw_routines,
    async_get_routine_order,
    async_request,
    prepare_creation,
    prepare_validity_report,
)
from .const import CONF_ALLOW_WRITES, DOMAIN, SOURCE_DOMAIN


def _positive_id(value):
    if isinstance(value, str) and value.isascii() and value.isdecimal():
        value = int(value)
    if type(value) is not int or value <= 0:
        raise vol.Invalid("ID must be a positive integer")
    return value


def _action_id(value):
    if type(value) is not int or value < 0:
        raise vol.Invalid("Action ID must be a non-negative integer")
    return value


def async_setup_services(hass):
    """Keep experimental endpoints separate from the backwards-compatible read action."""

    def resolve(device_id):
        for entry in hass.config_entries.async_entries(DOMAIN):
            if entry.state is not ConfigEntryState.LOADED:
                continue
            for vacuum in entry.runtime_data.vacuums:
                if vacuum.device_id == device_id:
                    source = hass.config_entries.async_get_entry(entry.runtime_data.source_entry_id)
                    if (
                        source is None
                        or source.domain != SOURCE_DOMAIN
                        or source.state is not ConfigEntryState.LOADED
                    ):
                        raise ServiceValidationError(
                            "The official Roborock integration is not loaded"
                        )
                    return entry, source, vacuum
        raise ServiceValidationError("No loaded companion owns this vacuum")

    async def handle_read(call):
        entry, source, vacuum = resolve(call.data["device_id"])
        session = async_get_clientsession(hass)
        try:
            home_id = await async_get_home_id(session, dict(source.data))
            if call.service == "get_home_routines":
                result = {
                    "routines": await async_get_home_routines(session, dict(source.data), home_id)
                }
            else:
                result = {
                    "order": await async_get_routine_order(session, dict(source.data), home_id)
                }
            return {"home_id": home_id, **result}
        except (RoborockException, RoutineDataError, ClientError, TimeoutError) as err:
            raise HomeAssistantError("Unable to read Roborock home routines/order") from err

    async def handle_write(call):
        entry, source, vacuum = resolve(call.data["device_id"])
        dry_run = call.data["dry_run"]
        if not dry_run:
            if not getattr(entry, "options", {}).get(CONF_ALLOW_WRITES, False):
                raise ServiceValidationError(
                    "Enable experimental writes in companion Options first"
                )
            if not call.data["confirm"]:
                raise ServiceValidationError("A real write requires confirm: true")
        coordinator = entry.runtime_data
        async with coordinator.mutation_lock:
            try:
                session = async_get_clientsession(hass)
                # Fresh membership/duplicate validation, not an hourly cached sensor.
                current = await async_get_raw_routines(session, dict(source.data), vacuum.duid)
                before = None
                if call.service == "create_routine":
                    if any(item["name"].strip() == call.data["name"].strip() for item in current):
                        raise ServiceValidationError("A routine with this name already exists")
                    home_id = await async_get_home_id(session, dict(source.data))
                    body = prepare_creation(
                        call.data["name"], call.data["workflow"], vacuum.duid, home_id
                    )
                    method, path = "post", "/v2/user/scene"
                else:
                    matches = [
                        item for item in current if str(item["id"]) == str(call.data["routine_id"])
                    ]
                    if len(matches) != 1:
                        raise ServiceValidationError(
                            "Routine does not uniquely belong to this vacuum"
                        )
                    before = deepcopy(matches[0])
                    body = prepare_validity_report(before, call.data["invalid_action_ids"])
                    method, path = "put", "/user/scene/validity"
                preview = {
                    "experimental": True,
                    "dry_run": dry_run,
                    "method": method.upper(),
                    "path": path,
                    "body": body,
                    "previous_routine": before,
                    "persistence_verified": False,
                }
                if dry_run:
                    return preview
                # Recheck just before mutation in case source unload/options changed during GETs.
                live_entry, live_source, _ = resolve(vacuum.device_id)
                if (
                    live_entry is not entry
                    or live_source is not source
                    or live_entry.runtime_data is not coordinator
                ):
                    raise ServiceValidationError(
                        "Integration changed during preparation; preview again"
                    )
                if not getattr(entry, "options", {}).get(CONF_ALLOW_WRITES, False):
                    raise ServiceValidationError(
                        "Experimental writes were disabled during preparation"
                    )
                response = await async_request(session, dict(source.data), method, path, body=body)
                # Do not run another request that could obscure an accepted write's outcome.
                # The response says accepted, NOT repaired, persisted or executed.
                return {**preview, "accepted": True, "result": response.get("result")}
            except MutationOutcomeUnknown as err:
                raise HomeAssistantError(str(err)) from err
            except RoutineDataError as err:
                raise ServiceValidationError(str(err)) from err
            except (RoborockException, ClientError, TimeoutError) as err:
                raise HomeAssistantError(
                    "Roborock operation failed. Inspect routines before any manual retry."
                ) from err

    for service in ("get_home_routines", "get_routine_order"):
        hass.services.async_register(
            DOMAIN,
            service,
            handle_read,
            schema=vol.Schema({vol.Required("device_id"): cv.string}),
            supports_response=SupportsResponse.ONLY,
        )
    base = {
        vol.Required("device_id"): cv.string,
        vol.Optional("dry_run", default=True): cv.boolean,
        vol.Optional("confirm", default=False): cv.boolean,
    }
    for service, fields in {
        "create_routine": {vol.Required("name"): cv.string, vol.Required("workflow"): dict},
        "report_routine_validity": {
            vol.Required("routine_id"): _positive_id,
            vol.Required("invalid_action_ids"): [_action_id],
        },
    }.items():
        async_register_admin_service(
            hass,
            DOMAIN,
            service,
            handle_write,
            schema=vol.Schema({**base, **fields}),
            supports_response=SupportsResponse.ONLY,
        )
