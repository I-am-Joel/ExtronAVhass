"""The Status sensor: everything about a unit in one place, for dashboard cards and automations.

Contract (schema_version 1): attributes are only ever added, never renamed, removed or changed in
type; a breaking change raises ``schema_version``. Attributes are not recorded in history, so route
changes do not grow the database.

The names of the attributes match the Kramer integration's Status sensor wherever the meaning is the
same, so one dashboard card can draw either. Unlike the other entities the Status sensor stays
available while the unit is off: its state is then "offline" and it keeps describing the unit's
layout (type, model, number of inputs and outputs, features and names), so a card can still draw the
unit. What only the unit knows (routes, mutes, volumes, lock, which presets are saved) is cleared
until it answers again.
"""

from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import SensorEntity
from homeassistant.const import MATCH_ALL, EntityCategory
from homeassistant.core import callback

from .const import (
    CONF_HOST,
    CONF_PORT,
    DEFAULT_PORT,
    KIND_DXP,
    STATUS_SCHEMA_VERSION,
    TYPE_MATRIX,
    TYPE_SCALER,
    TYPE_SCALING_SWITCHER,
)
from .entity import ExtronConfigEntry, ExtronEntity
from .in1508 import Extron1508Client
from .protocol import ExtronClient


def strip_names(name: str, suffix: str) -> str:
    """Strip a trailing " Video" or " Audio" from a name (the card shows the layer itself)."""
    return name.removesuffix(suffix)


class _StatusBase(ExtronEntity, SensorEntity):
    """Shared behaviour: always available, bursts of changes combined into one update."""

    _attr_name = "Status"
    _attr_icon = "mdi:information-outline"
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _unrecorded_attributes = frozenset({MATCH_ALL})

    def __init__(self, entry: ExtronConfigEntry) -> None:
        """Initialise."""
        super().__init__(entry, "status")
        self._timer: Any = None

    async def async_added_to_hass(self) -> None:
        """Subscribe to changes, combining bursts (such as a preset recall) into one update."""
        self.async_on_remove(self._client.add_listener(self._schedule_write))
        self.async_on_remove(self._cancel_timer)

    @callback
    def _schedule_write(self) -> None:
        if self._timer is None:
            self._timer = self.hass.loop.call_later(0.1, self._flush)

    @callback
    def _flush(self) -> None:
        self._timer = None
        self.async_write_ha_state()

    @callback
    def _cancel_timer(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None

    @property
    def available(self) -> bool:
        """Stay available while the unit is off, so the layout can still be read."""
        return True

    @property
    def native_value(self) -> str:
        """Return online while the unit answers, otherwise offline."""
        return "online" if self._client.available else "offline"

    def _last_error(self) -> dict[str, Any]:
        client = self._client
        return {
            "message": client.last_error,
            "time": client.last_error_time.isoformat() if client.last_error_time else None,
        }


class ExtronStatusSensor(_StatusBase):
    """The Status sensor of a matrix switcher."""

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the unit's whole picture."""
        data = self._data
        client: ExtronClient = self._client
        online = client.available
        outputs = range(1, client.outputs + 1)
        inputs = range(1, client.inputs + 1)
        audio = client.audio_present
        levels = audio and client.has_levels

        def routes(table: dict[int, int]) -> list[int | None]:
            return [table.get(o) if online else None for o in outputs]

        saved = sorted(n for n, p in client.presets.items() if p.saved) if online else []
        contents: dict[str, dict[str, list[int | None]]] = {}
        if online:
            for number in saved:
                held = client.presets[number]
                if held.video or held.audio:
                    contents[str(number)] = {
                        "video": [held.video.get(o) for o in outputs],
                        "audio": [held.audio.get(o) for o in outputs] if audio else [],
                    }
        read = client.preset_contents_time
        return {
            "schema_version": STATUS_SCHEMA_VERSION,
            "name": self._entry.title,
            "model": data.model_name,
            "type": TYPE_MATRIX,
            "protocol": "sis",
            "firmware": client.banner.get("firmware"),
            "inputs": client.inputs,
            "outputs": client.outputs,
            "features": {
                "modes": audio,  # video and audio can be tied separately
                "audio": audio,
                "off": True,  # an output can be untied
                "lock": True,
                "presets": client.preset_count,
                "volume": levels,
                "input_levels": levels,
                "mutes": True,
                "edid": client.kind == KIND_DXP,
            },
            "mode": None,  # these units have no audio-follows-video setting: the card chooses per press
            "input_names": [strip_names(n, " Video") for n in data.in_video],
            "audio_input_names": [strip_names(n, " Audio") for n in data.in_audio] if audio else [],
            "output_names": [strip_names(n, " Video") for n in data.out_video],
            "audio_output_names": [strip_names(n, " Audio") for n in data.out_audio] if audio else [],
            "video_routes": routes(client.video),
            "audio_routes": routes(client.audio) if audio else [],
            "video_mutes": [client.video_mute.get(o) if online else None for o in outputs],
            "audio_mutes": [client.audio_mute.get(o) if online else None for o in outputs] if audio else [],
            "volumes": [client.volume.get(o) if online else None for o in outputs] if levels else [],
            "input_levels": [client.gain.get(i) if online else None for i in inputs] if levels else [],
            "locked": (client.lock_mode != 0) if online and client.lock_mode is not None else None,
            "lock_mode": client.lock_mode if online else None,
            "presets": {
                "slots": client.preset_count,
                "filled": saved,
                "descriptions": {str(n): t for n, t in sorted(data.preset_descriptions.items()) if t},
                "contents": contents,
                "contents_read": read.isoformat() if online and read else None,
            },
            "last_error": self._last_error(),
        }


class ScalerStatusSensor(_StatusBase):
    """The Status sensor of an IN1508 or a DSC 301 HD (a unit with one output and picture settings)."""

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the unit's picture (kept small: the scalers have no card layout yet)."""
        data = self._data
        client: Extron1508Client = self._client
        online = client.available
        dsc = hasattr(client, "scan")
        return {
            "schema_version": STATUS_SCHEMA_VERSION,
            "name": self._entry.title,
            "model": data.model_name,
            "type": TYPE_SCALER if dsc else TYPE_SCALING_SWITCHER,
            "protocol": "sis",
            "firmware": client.banner.get("firmware"),
            "inputs": 3 if dsc else 8,
            "outputs": 1,
            "features": {"presets": 3 if dsc else 0, "off": False, "lock": dsc},
            "selected_input": (getattr(client, "selected_input", None) if dsc else client.input)
            if online
            else None,
            "last_error": self._last_error(),
        }


class ExtronLastStoreSensor(ExtronEntity, SensorEntity):
    """The preset the unit last acknowledged saving (since Home Assistant started), with the time."""

    _attr_name = "Double pressed preset (last recorded action)"
    _attr_icon = "mdi:content-save-check"
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, entry: ExtronConfigEntry) -> None:
        """Initialise."""
        super().__init__(entry, "last_stored_preset")

    @property
    def available(self) -> bool:
        """Always readable: it only reports what was recorded."""
        return True

    @property
    def native_value(self) -> str | None:
        """Return for example "Preset 16"."""
        stored = self._client.last_store
        return None if stored is None else f"Preset {stored[0]}"

    @property
    def extra_state_attributes(self) -> dict[str, str | None]:
        """Return when it was stored."""
        stored = self._client.last_store
        return {"time": None if stored is None else stored[1].isoformat()}


class _ConnectionSensor(ExtronEntity, SensorEntity):
    """The address a unit is set up with (what was entered in the setup or Reconfigure screen)."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def available(self) -> bool:
        """Always shown: it reports the setting, not the unit's state."""
        return True


class ExtronAddressSensor(_ConnectionSensor):
    """The configured IP address (or host name)."""

    _attr_name = "IP address"
    _attr_icon = "mdi:ip-network"

    def __init__(self, entry: ExtronConfigEntry) -> None:
        """Initialise."""
        super().__init__(entry, "configured_host")

    @property
    def native_value(self) -> str:
        """Return the address."""
        return str(self._entry.data.get(CONF_HOST, ""))


class ExtronPortSensor(_ConnectionSensor):
    """The configured TCP port."""

    _attr_name = "Port"
    _attr_icon = "mdi:ethernet"

    def __init__(self, entry: ExtronConfigEntry) -> None:
        """Initialise."""
        super().__init__(entry, "configured_port")

    @property
    def native_value(self) -> int:
        """Return the port."""
        return int(self._entry.data.get(CONF_PORT, DEFAULT_PORT))
