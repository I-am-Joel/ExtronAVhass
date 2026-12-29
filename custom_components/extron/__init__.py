"""The Extron AV integration (matrix switchers and scalers)."""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Mapping
from typing import Any

import voluptuous as vol
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.typing import ConfigType

from .card import async_register_card
from .const import (
    CONF_AUDIO,
    CONF_AUDIO_INPUT_NAMES,
    CONF_AUDIO_OUTPUT_NAMES,
    CONF_HOST,
    CONF_INPUT_NAMES,
    CONF_INPUTS,
    CONF_KIND,
    CONF_MODEL_NAME,
    CONF_OUTPUT_NAMES,
    CONF_OUTPUTS,
    CONF_PASSWORD,
    CONF_PORT,
    CONF_PRESET_DESCRIPTIONS,
    CONF_READ_ONLY,
    CONF_REFRESH_SECONDS,
    CONF_RESTORE_ON_RECONNECT,
    CONF_SHOW_ADVANCED,
    CONF_UNIT_NAME,
    DEFAULT_PORT,
    DEFAULT_REFRESH,
    DEFER_RELOAD_KEY,
    DOMAIN,
    KIND_DSC301,
    KIND_DXP,
    KIND_IN1508,
    MAX_REFRESH,
    MIN_REFRESH,
)
from .dsc301 import Extron301Client
from .dxp import DxpClient
from .edid_store import async_get_store
from .entity import ExtronConfigEntry, ExtronData, ScalerData, is_scaler
from .in1508 import Extron1508Client
from .presets import parse_descriptions
from .protocol import ExtronClient
from .unit_store import UnitStore, layout_signature

_LOGGER = logging.getLogger(__name__)

CONFIG_SCHEMA: vol.Schema = cv.config_entry_only_config_schema(DOMAIN)

# How long to wait for a unit that has been seen before (it may simply be off) and for one that has not.
WAIT_KNOWN_SECONDS = 10
WAIT_NEW_SECONDS = 20

PLATFORMS = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.MEDIA_PLAYER,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.SWITCH,
]


# The IN1508 and the DSC 301 HD have no ties, names or groups, so they use other platforms
# (the IN1508 has no buttons, so the button platform leaves it alone).
SCALER_PLATFORMS = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.SWITCH,
]


def refresh_seconds(options: Mapping[str, Any]) -> int:
    """Return the saved refresh interval, kept within the allowed range."""
    try:
        seconds = int(options.get(CONF_REFRESH_SECONDS, DEFAULT_REFRESH))
    except (TypeError, ValueError):
        seconds = DEFAULT_REFRESH
    return max(MIN_REFRESH, min(MAX_REFRESH, seconds))


def unique_names(names: list[str]) -> list[str]:
    """Make names unique (the unit lets two inputs share a name): the second becomes "Name (2)"."""
    seen: dict[str, int] = {}
    result = []
    for name in names:
        key = name.casefold()
        seen[key] = seen.get(key, 0) + 1
        result.append(name if seen[key] == 1 else f"{name} ({seen[key]})")
    return result


def effective_names(saved: list[str] | None, defaults: list[str]) -> list[str]:
    """Use saved names where customised; defaults for blanks."""
    saved = saved or []
    return [
        saved[i] if i < len(saved) and saved[i] else default
        for i, default in enumerate(defaults)
    ]


def strip_video(name: str) -> str:
    """Return a name without a trailing " Video", for things that cover both layers."""
    return name.removesuffix(" Video")


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Serve the dashboard card (once, for all units); each unit is set up from its entry."""
    await async_register_card(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ExtronConfigEntry) -> bool:
    """Set up a unit from a config entry (a unit that is off is set up from what it last reported)."""
    data = entry.data
    if data.get(CONF_KIND) in (KIND_IN1508, KIND_DSC301):
        return await _setup_scaler(hass, entry)
    inputs, outputs = int(data[CONF_INPUTS]), int(data[CONF_OUTPUTS])
    dxp = data.get(CONF_KIND) == KIND_DXP
    client_class = DxpClient if dxp else ExtronClient
    client = client_class(
        data[CONF_HOST],
        int(data.get(CONF_PORT, DEFAULT_PORT)),
        inputs,
        outputs,
        password=data.get(CONF_PASSWORD, "") or "",
        read_only=bool(data.get(CONF_READ_ONLY, False)),
        audio=bool(data.get(CONF_AUDIO, True)),
        refresh_interval=refresh_seconds(entry.options),
    )
    unit_store = UnitStore(hass, entry.entry_id)
    await unit_store.async_load()
    known = bool(unit_store.layout)
    if known:
        client.seed(unit_store.layout)
    edid_store = None
    if isinstance(client, DxpClient):
        edid_store = await async_get_store(hass)
        client.restore_record(unit_store.dxp)
        client.on_record = unit_store.save_dxp
        client.on_slot_replaced = lambda slot, old: hass.async_create_task(
            edid_store.async_keep_previous(slot, old)
        )
        # A unit set up before this option existed has no saved value and keeps putting settings back;
        # a unit added since has it saved as off.
        client.restore_on_reconnect = bool(entry.options.get(CONF_RESTORE_ON_RECONNECT, True))
    await client.async_start()
    # The names come from the unit. One that has been seen before is set up from what it said then
    # (its entities show as unavailable until it answers); one never seen waits, so entities are not
    # created with the wrong names, and Home Assistant tries again later.
    ready = await client.async_wait_ready(WAIT_KNOWN_SECONDS if known else WAIT_NEW_SECONDS)
    if not ready:
        problem = client.last_error or "not answering"
        if "password" in problem.lower() or not known:
            await client.async_stop()
            if "password" in problem.lower():
                raise ConfigEntryAuthFailed(problem)
            raise ConfigEntryNotReady(f"Extron unit at {data[CONF_HOST]} is {problem}")
        _LOGGER.info(
            "Extron unit at %s is %s: set up from what it last reported", data[CONF_HOST], problem
        )
    else:
        unit_store.save_layout(client.layout())
    # From here a refused password asks for reauthentication instead of retrying for ever.
    client.on_auth_failed = lambda: entry.async_start_reauth(hass)

    in_base = unique_names(
        [client.in_names.get(i, f"Input {i:02d}") for i in range(1, inputs + 1)]
    )
    out_base = unique_names(
        [client.out_names.get(o, f"Output {o:02d}") for o in range(1, outputs + 1)]
    )
    options = entry.options
    in_video = effective_names(
        options.get(CONF_INPUT_NAMES), [f"{n} Video" for n in in_base]
    )
    in_audio = effective_names(
        options.get(CONF_AUDIO_INPUT_NAMES), [f"{n} Audio" for n in in_base]
    )
    out_video = effective_names(
        options.get(CONF_OUTPUT_NAMES), [f"{n} Video" for n in out_base]
    )
    out_audio = effective_names(
        options.get(CONF_AUDIO_OUTPUT_NAMES), [f"{n} Audio" for n in out_base]
    )
    _enable_default_resets(hass, entry)
    entry.runtime_data = ExtronData(
        client=client,
        model_name=data.get(CONF_MODEL_NAME) or f"Matrix {inputs}x{outputs}",
        unit_name=data.get(CONF_UNIT_NAME, ""),
        in_base=in_base,
        in_video=in_video,
        in_audio=in_audio,
        out_base=out_base,
        out_video=out_video,
        out_audio=out_audio,
        read_only=client.read_only,
        applied_options=_without_refresh(options),
        show_advanced=bool(options.get(CONF_SHOW_ADVANCED, False)),
        preset_descriptions=parse_descriptions(
            options.get(CONF_PRESET_DESCRIPTIONS), client.preset_count
        ),
        unit_store=unit_store,
        edid_store=edid_store,
        started_offline=not ready,
    )
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_reload))
    entry.async_on_unload(
        _watch_first_session(hass, entry, client, unit_store, not ready, client.layout)
    )
    return True


@callback
def _watch_first_session(
    hass: HomeAssistant,
    entry: ExtronConfigEntry,
    client: Any,
    unit_store: UnitStore,
    started_offline: bool,
    layout_of: Callable[[], dict[str, Any]],
) -> Callable[[], None]:
    """When a unit set up from its saved layout first answers, save what it says (and load again if it differs)."""
    used = layout_signature(unit_store.layout) if started_offline else None
    done = {"seen": False}

    @callback
    def check() -> None:
        if done["seen"] or not client.available:
            return
        done["seen"] = True
        layout = layout_of()
        unit_store.save_layout(layout)
        if used is not None and layout_signature(layout) != used:
            _LOGGER.info("Extron unit %s differs from what it last reported: loading it again", entry.title)
            hass.config_entries.async_schedule_reload(entry.entry_id)

    return client.add_listener(check)


async def _setup_scaler(hass: HomeAssistant, entry: ExtronConfigEntry) -> bool:
    """Set up an IN1508 scaling switcher or a DSC 301 HD scaler (from what it last reported if it is off)."""
    data = entry.data
    dsc = data.get(CONF_KIND) == KIND_DSC301
    client_class = Extron301Client if dsc else Extron1508Client
    client = client_class(
        data[CONF_HOST],
        int(data.get(CONF_PORT, DEFAULT_PORT)),
        read_only=bool(data.get(CONF_READ_ONLY, False)),
        refresh_interval=refresh_seconds(entry.options),
    )
    unit_store = UnitStore(hass, entry.entry_id)
    await unit_store.async_load()
    known = bool(unit_store.layout)
    if known:
        client.banner.update(unit_store.layout.get("banner", {}))
    await client.async_start()
    ready = await client.async_wait_ready(WAIT_KNOWN_SECONDS if known else WAIT_NEW_SECONDS)
    if not ready:
        problem = client.last_error or "not answering"
        if not known:
            await client.async_stop()
            raise ConfigEntryNotReady(f"Extron unit at {data[CONF_HOST]} is {problem}")
        _LOGGER.info(
            "Extron unit at %s is %s: set up from what it last reported", data[CONF_HOST], problem
        )
    else:
        unit_store.save_layout({"banner": dict(client.banner)})
    entry.runtime_data = ScalerData(
        client=client,
        model_name=data.get(CONF_MODEL_NAME) or ("DSC 301 HD" if dsc else "IN1508"),
        unit_name=data.get(CONF_UNIT_NAME, ""),
        read_only=client.read_only,
        applied_options=_without_refresh(entry.options),
        unit_store=unit_store,
        started_offline=not ready,
    )
    await hass.config_entries.async_forward_entry_setups(entry, SCALER_PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_reload))
    entry.async_on_unload(
        _watch_first_session(
            hass, entry, client, unit_store, not ready, lambda: {"banner": dict(client.banner)}
        )
    )
    return True


def _without_refresh(options: Mapping[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in options.items() if k != CONF_REFRESH_SECONDS}


@callback
def _enable_default_resets(hass: HomeAssistant, entry: ExtronConfigEntry) -> None:
    """Switch on any of the three reset buttons the integration had left off (they are on by default).

    "Reset all mutes" has been on since 0.2.0; "Reset all input levels" and "Reset all output
    volumes" since 0.2.2. A button the user turned off themselves is left alone.
    """
    registry = er.async_get(hass)
    for key in ("reset_mutes", "reset_input_levels", "reset_output_volumes"):
        entity_id = registry.async_get_entity_id("button", DOMAIN, f"{entry.entry_id}_{key}")
        item = registry.async_get(entity_id) if entity_id else None
        if item is not None and item.disabled_by is er.RegistryEntryDisabler.INTEGRATION:
            registry.async_update_entity(item.entity_id, disabled_by=None)


# Entities that are off by default: the group selects and the save and clear preset buttons.
ADVANCED_ID = re.compile(r"_(?:in|out)_\d+_group$|_preset_\d+_(?:save|clear)$")


@callback
def sync_advanced(hass: HomeAssistant, entry: ExtronConfigEntry) -> None:
    """Switch the advanced entities on or off to match the option (only when the option changed)."""
    registry = er.async_get(hass)
    show = bool(entry.options.get(CONF_SHOW_ADVANCED, False))
    for item in er.async_entries_for_config_entry(registry, entry.entry_id):
        if not ADVANCED_ID.search(item.unique_id):
            continue
        if show and item.disabled_by is er.RegistryEntryDisabler.INTEGRATION:
            registry.async_update_entity(item.entity_id, disabled_by=None)
        elif not show and item.disabled_by is None:
            registry.async_update_entity(
                item.entity_id, disabled_by=er.RegistryEntryDisabler.INTEGRATION
            )


@callback
def begin_deferred_reload(hass: HomeAssistant, entry: ExtronConfigEntry) -> None:
    """While the Configure dialogue is open, save changes without reloading (it reloads when it closes)."""
    hass.data.setdefault(DEFER_RELOAD_KEY, {}).setdefault(entry.entry_id, False)


@callback
def end_deferred_reload(hass: HomeAssistant, entry: ExtronConfigEntry) -> None:
    """Stop deferring; if anything was saved meanwhile, reload once now."""
    pending = hass.data.get(DEFER_RELOAD_KEY, {}).pop(entry.entry_id, False)
    if pending:
        hass.async_create_task(_reload(hass, entry))


async def _reload(hass: HomeAssistant, entry: ExtronConfigEntry) -> None:
    """Reload after options or reconfiguration change (held back while Configure is open)."""
    deferred = hass.data.get(DEFER_RELOAD_KEY, {})
    if entry.entry_id in deferred:
        deferred[entry.entry_id] = True
        return
    data = getattr(entry, "runtime_data", None)
    if (
        data is not None
        and not is_scaler(entry)
        and data.show_advanced != bool(
            entry.options.get(CONF_SHOW_ADVANCED, False)
        )
    ):
        sync_advanced(hass, entry)
    await hass.config_entries.async_reload(entry.entry_id)


async def async_remove_entry(hass: HomeAssistant, entry: ExtronConfigEntry) -> None:
    """Delete what was saved about the unit."""
    await UnitStore(hass, entry.entry_id).async_remove()


async def async_unload_entry(hass: HomeAssistant, entry: ExtronConfigEntry) -> bool:
    """Unload an entry."""
    platforms = SCALER_PLATFORMS if is_scaler(entry) else PLATFORMS
    unloaded = await hass.config_entries.async_unload_platforms(entry, platforms)
    if unloaded:
        await entry.runtime_data.client.async_stop()
        await entry.runtime_data.unit_store.async_flush()  # a change made moments ago must not be lost by a reload
    return unloaded
