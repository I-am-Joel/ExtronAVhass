"""Shared pieces for Extron entities."""

from __future__ import annotations

from collections.abc import Awaitable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.event import async_call_later

from .const import CONFIRM_SECONDS, DOMAIN, SOURCE_NONE
from .in1508 import Extron1508Client
from .presets import summarise_routes
from .protocol import ExtronClient, ExtronError, ExtronReadOnlyError


def reset_effect(client: Any, key: str) -> str:
    """Say what one of the three resets does (shown on its button, and in the action's refusal)."""
    if key == "reset_mutes":
        if client.audio_present:
            return "unmute the video and audio of every output"
        return "unmute the video of every output"
    if key == "reset_input_levels":
        return "set every audio input level back to 0 dB"
    return (
        "set the volume of every output to 64 (the top of the unit's scale, full volume), "
        "which could be suddenly loud"
    )


class Guard:
    """The "guarded actions" switch's state for one unit: on for ``CONFIRM_SECONDS``, then off again.

    A guarded button (a reset, or the overwrite or clear of a saved preset) is only available
    while this is on, so one press then does the action and nothing is shown as an error. The
    guard also switches itself off as soon as a guarded action has been carried out.
    """

    def __init__(self) -> None:
        """Initialise (off)."""
        self.on = False
        self._cancel: CALLBACK_TYPE | None = None
        self._listeners: list[CALLBACK_TYPE] = []

    def add_listener(self, listener: CALLBACK_TYPE) -> CALLBACK_TYPE:
        """Call ``listener`` whenever the guard changes; return the function that stops this."""
        self._listeners.append(listener)

        @callback
        def remove() -> None:
            if listener in self._listeners:
                self._listeners.remove(listener)

        return remove

    def _changed(self) -> None:
        for listener in list(self._listeners):
            listener()

    def _stop_timer(self) -> None:
        if self._cancel is not None:
            self._cancel()
            self._cancel = None

    def turn_on(self, hass: HomeAssistant) -> None:
        """Allow guarded actions for ``CONFIRM_SECONDS`` (pressing again restarts the time)."""
        self._stop_timer()
        self.on = True
        self._cancel = async_call_later(hass, CONFIRM_SECONDS, self._timed_out)
        self._changed()

    def turn_off(self) -> None:
        """Stop allowing guarded actions."""
        self._stop_timer()
        if self.on:
            self.on = False
            self._changed()

    @callback
    def _timed_out(self, _now: datetime) -> None:
        self._cancel = None
        self.turn_off()


@dataclass
class ExtronData:
    """Everything the platforms need, stored on the config entry."""

    client: ExtronClient
    model_name: str
    unit_name: str
    in_base: list[str]
    in_video: list[str]
    in_audio: list[str]
    out_base: list[str]
    out_video: list[str]
    out_audio: list[str]
    read_only: bool = False
    applied_options: dict = field(default_factory=dict)
    show_advanced: bool = False
    preset_descriptions: dict[int, str] = field(default_factory=dict)  # held in Home Assistant only
    unit_store: Any = None  # what the unit last reported (see unit_store.py)
    edid_store: Any = None  # saved EDID profiles (a DXP only)
    started_offline: bool = False  # set up from the saved layout because the unit was not answering
    guard: Guard = field(default_factory=Guard)


@dataclass
class ScalerData:
    """What the platforms need for an IN1508 scaling switcher."""

    client: Extron1508Client
    model_name: str
    unit_name: str = ""
    read_only: bool = False
    show_advanced: bool = False
    applied_options: dict = field(default_factory=dict)
    unit_store: Any = None
    started_offline: bool = False
    guard: Guard = field(default_factory=Guard)


type ExtronConfigEntry = ConfigEntry[ExtronData | ScalerData]


def is_scaler(entry: ConfigEntry) -> bool:
    """Whether this entry is an IN1508 rather than a matrix switcher."""
    return isinstance(getattr(entry, "runtime_data", None), ScalerData)


def source_options(names: list[str]) -> list[str]:
    """Return the selectable sources: every name plus None (untied)."""
    return [*names, SOURCE_NONE]


def number_to_name(names: list[str], number: int | None) -> str | None:
    """Convert an input number to its name (0 = None)."""
    if number is None:
        return None
    if number == 0:
        return SOURCE_NONE
    if 1 <= number <= len(names):
        return names[number - 1]
    return None


def name_to_number(names: list[str], name: str) -> int:
    """Convert a source name to an input number (None = 0)."""
    if name == SOURCE_NONE:
        return 0
    return names.index(name) + 1


class ExtronEntity(Entity):
    """Base class: push-updated, one device per unit."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, entry: ExtronConfigEntry, key: str) -> None:
        """Initialise the entity."""
        self._entry = entry
        self._data: Any = entry.runtime_data
        self._client: Any = entry.runtime_data.client
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            manufacturer="Extron",
            model=self._data.model_name,
            name=entry.title,
            sw_version=self._client.banner.get("firmware"),
        )

    @property
    def available(self) -> bool:
        """Return whether the unit is answering (and not busy with a scan that locks the controls)."""
        return self._client.available and not getattr(self._client, "scanning", False)

    async def async_added_to_hass(self) -> None:
        """Subscribe to state changes."""
        self.async_on_remove(self._client.add_listener(self.async_write_ha_state))

    def _ensure_writable(self) -> None:
        """Refuse a change on a read-only unit (before anything is armed or sent)."""
        if self._client.read_only:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="read_only"
            )

    async def async_save_edid_profile(self, **kwargs: Any) -> None:
        """Only the DXP's EDID controls save profiles (they override this)."""
        raise ServiceValidationError("Choose one of a DXP's EDID controls for this action")

    async def async_delete_edid_profile(self, **kwargs: Any) -> None:
        """Only the DXP's EDID controls delete profiles (they override this)."""
        raise ServiceValidationError("Choose one of a DXP's EDID controls for this action")

    async def _call(self, coro: Awaitable[None]) -> None:
        """Run a client command, turning failures into Home Assistant errors."""
        try:
            await coro
        except ExtronReadOnlyError as err:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="read_only"
            ) from err
        except ValueError as err:
            raise ServiceValidationError(str(err)) from err
        except ExtronError as err:
            raise HomeAssistantError(f"Extron command failed: {err}") from err


class DoublePressButton(ExtronEntity, ButtonEntity):
    """A guarded button: it is available only while the unit's "Guarded: 0. Unguard for 10 seconds?" switch is on.

    One press then carries the action out and switches the guard off again, so nothing is
    shown as an error and an accidental press (or an automation that was never meant to) does
    nothing while the guard is off. A button for a preset only needs the guard when the preset
    is already saved. The ``armed`` attribute says whether the guard is on.
    """

    def __init__(self, entry: ExtronConfigEntry, key: str) -> None:
        """Initialise."""
        super().__init__(entry, key)
        self._guard: Guard = self._data.guard

    @property
    def armed(self) -> bool:
        """Whether guarded actions are allowed at the moment."""
        return self._guard.on

    @property
    def available(self) -> bool:
        """Answering, and either guarded actions are allowed or this press needs no guard."""
        return super().available and (self._guard.on or not self._needs_confirmation())

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Show whether guarded actions are allowed."""
        return {"armed": self.armed}

    async def async_added_to_hass(self) -> None:
        """Follow the unit and the guard."""
        await super().async_added_to_hass()
        self.async_on_remove(self._guard.add_listener(self.async_write_ha_state))

    def _needs_confirmation(self) -> bool:
        """Whether this press needs the guard on (a preset button only does for a saved preset)."""
        return True

    async def _act(self) -> None:
        raise NotImplementedError

    async def async_press(self) -> None:
        """Carry the action out (the guard is checked here too, in case the press came from a script)."""
        self._ensure_writable()
        if self._needs_confirmation():
            if not self._guard.on:
                raise ServiceValidationError(
                    translation_domain=DOMAIN, translation_key="guard_off"
                )
            self._guard.turn_off()
        await self._act()


def preset_attributes(entry: ExtronConfigEntry, preset: int) -> dict[str, Any]:
    """Return what the preset buttons and sensors say about one preset (shared so they never disagree)."""
    data = entry.runtime_data
    client = data.client
    info = client.presets.get(preset)
    saved = bool(info and info.saved)
    contents = None
    if saved and info is not None and (info.video or info.audio):
        contents = f"video {summarise_routes(info.video)}"
        if client.audio_present:
            contents += f"; audio {summarise_routes(info.audio)}"
    read = client.preset_contents_time
    return {
        "preset": preset,
        "preset_name": info.name if saved and info and info.name else None,
        "description": data.preset_descriptions.get(preset),
        "contents": contents,
        "contents_read": read.isoformat() if read and saved else None,
    }
