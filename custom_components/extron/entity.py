"""Shared pieces for Extron entities."""

from __future__ import annotations

from collections.abc import Awaitable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.event import async_call_later

from .const import CONFIRM_SECONDS, CONFIRM_SUFFIX, DOMAIN, SOURCE_NONE
from .in1508 import Extron1508Client
from .presets import summarise_routes
from .protocol import ExtronClient, ExtronError, ExtronReadOnlyError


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
    """A button that needs two presses within a few seconds (``CONFIRM_SECONDS``).

    The first press arms it and Home Assistant shows the warning as an error pop-up, so nothing
    happens by accident; a second press within the time carries the action out. This is the
    same behaviour, with the same wording, as the Kramer integration's double-press buttons.
    The ``armed`` attribute says whether the next press will go ahead.
    """

    _warning = ""

    def __init__(self, entry: ExtronConfigEntry, key: str) -> None:
        """Initialise."""
        super().__init__(entry, key)
        self._armed = False
        self._expire: CALLBACK_TYPE | None = None

    @property
    def armed(self) -> bool:
        """Whether the first press was made and the time has not run out."""
        return self._armed

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Show whether the button is waiting for its second press."""
        return {"armed": self.armed}

    async def async_will_remove_from_hass(self) -> None:
        """Stop the timer."""
        self._cancel_expiry()

    def _cancel_expiry(self) -> None:
        if self._expire is not None:
            self._expire()
            self._expire = None

    @callback
    def _expired(self, _now: datetime) -> None:
        self._expire = None
        self._armed = False
        self.async_write_ha_state()

    def _arm(self) -> None:
        self._armed = True
        self._cancel_expiry()
        self._expire = async_call_later(self.hass, CONFIRM_SECONDS, self._expired)
        self.async_write_ha_state()

    def _disarm(self) -> None:
        self._armed = False
        self._cancel_expiry()
        self.async_write_ha_state()

    def _needs_confirmation(self) -> bool:
        """Whether this press must be confirmed (a preset button only asks about a saved preset)."""
        return True

    def _warning_text(self) -> str:
        """Return what the first press says (a button that names a preset overrides this)."""
        return self._warning

    async def _act(self) -> None:
        raise NotImplementedError

    async def async_press(self) -> None:
        """First press: arm and show the warning. A second press within the time: act."""
        self._ensure_writable()
        if not self._needs_confirmation() or self.armed:
            self._disarm()
            await self._act()
            return
        self._arm()
        raise HomeAssistantError(
            f"{self._warning_text()} {CONFIRM_SUFFIX.format(seconds=CONFIRM_SECONDS)}"
        )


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
