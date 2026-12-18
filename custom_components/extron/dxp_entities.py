"""Entities that only the DXP matrices have: EDID per input, EDID slots, HDCP authorisation, source and display flags."""

from __future__ import annotations

import time
from typing import Any, ClassVar

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.components.select import SelectEntity
from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.components.switch import SwitchEntity
from homeassistant.const import EntityCategory
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from .const import (
    CONFIRM_SECONDS,
    EDID_FACTORY,
    EDID_USER_SLOTS,
    KIND_DXP,
)
from .dxp import DISPLAY_LIVE, DISPLAY_NONE, DISPLAY_NOT_LIVE, DxpClient
from .edid import (
    EdidError,
    decode,
    max_pcm_channels,
    parse_hex,
    supported_audio,
    supported_video,
)
from .edid_store import CUSTOM, PREVIOUS, EdidStore, EdidStoreError
from .entity import ExtronConfigEntry, ExtronData, ExtronEntity

EMPTY = "Empty"
PROFILE_PREFIX = "Profile: "


def is_dxp(entry: ExtronConfigEntry) -> bool:
    """Whether this entry is a DXP matrix."""
    data = getattr(entry, "runtime_data", None)
    return isinstance(data, ExtronData) and getattr(data.client, "kind", "") == KIND_DXP


def _dxp(entity: ExtronEntity) -> DxpClient:
    client = entity._client
    assert isinstance(client, DxpClient)
    return client


def describe_edid(data: bytes | None) -> dict[str, Any]:
    """Describe an EDID (what it is and what it offers) without including its raw bytes."""
    if not data:
        return {}
    info = decode(data)
    return {
        "monitor_name": info.monitor_name,
        "manufacturer": info.manufacturer,
        "preferred_resolution": info.resolution,
        "preferred_refresh_hz": round(info.refresh, 2) if info.refresh else None,
        "video_modes": supported_video(data),
        "audio_formats": supported_audio(data),
        "max_pcm_audio_channels": max_pcm_channels(data),
    }


def edid_summary(data: bytes | None) -> str:
    """Return a short description such as ``EXTRON D 1280x720 @ 60 Hz`` (``Unknown`` if the EDID was not read)."""
    return decode(data).summary if data else "Unknown"


def profile_lines(store: EdidStore) -> str:
    """Return the saved profiles with the modes each offers, as Markdown for the Configure screen."""
    if not store.profiles:
        return "No EDID profiles are saved yet."
    blocks = []
    for name in store.profile_names():
        data = store.get(name)
        modes = "; ".join(supported_video(data)) or "no video modes listed"
        audio = ", ".join(dict.fromkeys(supported_audio(data))) or "no audio formats listed"
        blocks.append(f"**{name}** - {edid_summary(data)}\n\nVideo: {modes}\n\nAudio: {audio}")
    return "\n\n".join(blocks)


class _DxpEntity(ExtronEntity):
    """Common pieces: the DXP client and the saved profiles, which change what some entities say."""

    def __init__(self, entry: ExtronConfigEntry, key: str) -> None:
        """Initialise."""
        super().__init__(entry, key)
        self._store: EdidStore = self._data.edid_store

    @property
    def _dxp(self) -> DxpClient:
        return _dxp(self)

    async def async_added_to_hass(self) -> None:
        """Also update when the saved profiles change."""
        await super().async_added_to_hass()
        self.async_on_remove(self._store.add_listener(self.async_write_ha_state))

    # The EDID actions are entity actions on the select platform: every Extron select has them, and only the DXP's
    # EDID selects do anything.
    async def async_save_edid_profile(self, **kwargs: Any) -> None:
        """Save an EDID under a name (extron.save_edid_profile)."""
        name = str(kwargs["name"])
        output, file, text = kwargs.get("output"), kwargs.get("file"), (kwargs.get("text") or "").strip()
        chosen = [x for x in (output, file, text or None) if x is not None]
        if len(chosen) != 1:
            raise ServiceValidationError("Give exactly one of output, file or text.")
        client = self._dxp
        try:
            if text:
                data, source = parse_hex(text), "text"
            else:
                number = int(output if output is not None else file)  # type: ignore[arg-type]
                if output is not None and not 1 <= number <= client.outputs:
                    raise ServiceValidationError(f"Output {number} is not on this unit")
                data = await self._read_file(number)
                source = f"display on output {number}" if output is not None else f"file {number}"
            await self._store.async_add(name, data, source)
        except (EdidError, EdidStoreError, ValueError) as err:
            raise ServiceValidationError(str(err)) from err

    async def _read_file(self, number: int) -> bytes:
        try:
            return await self._dxp.async_export_edid(number)
        except HomeAssistantError:
            raise
        except Exception as err:
            raise HomeAssistantError(f"Could not read EDID file {number}: {err}") from err

    async def async_delete_edid_profile(self, **kwargs: Any) -> None:
        """Forget a saved profile (extron.delete_edid_profile); the unit is not changed."""
        try:
            await self._store.async_delete(str(kwargs["name"]))
        except EdidStoreError as err:
            raise ServiceValidationError(str(err)) from err


class ExtronInputEdidSelect(_DxpEntity, SelectEntity):
    """Choose the EDID an input tells its source: a display's, a factory file, a user slot or a saved profile."""

    _attr_icon = "mdi:television-guide"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, entry: ExtronConfigEntry, number: int) -> None:
        """Initialise."""
        super().__init__(entry, f"in_{number}_edid_file")
        self._number = number
        self._attr_name = f"{self._data.in_base[number - 1]} EDID"

    def _file_label(self, file: int) -> str:
        client = self._dxp
        if 1 <= file <= client.outputs:
            return f"Display on {self._data.out_base[file - 1]}"
        if file in EDID_USER_SLOTS:
            return f"Slot {file}: {slot_summary(client, self._store, file)}"
        return f"{file} - {EDID_FACTORY.get(file, 'factory file')}"

    def _choices(self) -> dict[str, tuple[str, int | str]]:
        """Every option label with what choosing it means (a file number, or a profile name)."""
        client = self._dxp
        choices: dict[str, tuple[str, int | str]] = {}
        for file in (*range(1, client.outputs + 1), *EDID_FACTORY, *EDID_USER_SLOTS):
            choices[self._file_label(file)] = ("file", file)
        for name in self._store.profile_names():
            choices[f"{PROFILE_PREFIX}{name}"] = ("profile", name)
        return choices

    @property
    def options(self) -> list[str]:
        """Every file, then the saved profiles."""
        return list(self._choices())

    @property
    def current_option(self) -> str | None:
        """The EDID file the input uses."""
        file = self._dxp.edid_file.get(self._number)
        return None if file is None else self._file_label(file)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """The file number."""
        return {"file": self._dxp.edid_file.get(self._number)}

    async def async_select_option(self, option: str) -> None:
        """Use a file, or a saved profile (an equal slot, else the first empty one)."""
        self._ensure_writable()
        kind, value = self._choices().get(option, ("", 0))
        if kind == "file":
            await self._call(self._dxp.async_set_edid_file(self._number, int(value)))
        elif kind == "profile":
            slot = await self._slot_for(str(value))
            await self._call(self._dxp.async_set_edid_file(self._number, slot))
        else:
            raise ServiceValidationError(f"Unknown EDID: {option!r}")

    async def _slot_for(self, name: str) -> int:
        """Return the user slot that holds a profile, writing it to the first empty slot if none does."""
        client = self._dxp
        try:
            data = self._store.get(name)
        except EdidStoreError as err:
            raise ServiceValidationError(str(err)) from err
        for slot in EDID_USER_SLOTS:
            if client.slot_edid.get(slot) == data:
                return slot
        for slot in EDID_USER_SLOTS:
            if client.slot_in_use(slot) is False:
                await self._call(client.async_import_edid(slot, data))
                return slot
        raise ServiceValidationError(
            f'All four user slots hold something. Choose "{name}" on one of the slot selects to replace one'
            " (the old EDID is kept as a Previous profile)."
        )


def slot_summary(client: DxpClient, store: EdidStore, slot: int) -> str:
    """Say what a user slot holds: Empty, a saved profile's name, or the EDID's own name and mode."""
    data = client.slot_edid.get(slot)
    if data is None:
        return "Unknown"
    if client.default_edid is not None and data == client.default_edid:
        return EMPTY
    return store.match(data) or edid_summary(data)


class ExtronSlotSelect(_DxpEntity, SelectEntity):
    """What a user slot (37 to 40) holds. Choosing a saved profile writes it to the slot.

    Replacing something already in the slot needs the same choice twice within ten seconds; the first time
    the warning says what the slot holds, and the old EDID is kept as "Previous - slot N".
    """

    _attr_icon = "mdi:memory"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, entry: ExtronConfigEntry, slot: int) -> None:
        """Initialise."""
        super().__init__(entry, f"slot_{slot}_profile")
        self._slot = slot
        self._attr_name = f"EDID slot {slot}"
        self._armed: tuple[str, float] | None = None

    @property
    def options(self) -> list[str]:
        """Empty and Custom (what a slot can hold, not choices), then every saved profile."""
        return [EMPTY, CUSTOM, *self._store.profile_names()]

    @property
    def current_option(self) -> str | None:
        """Empty, the saved profile the slot matches, or Custom."""
        data = self._dxp.slot_edid.get(self._slot)
        if data is None or self._dxp.default_edid is None:
            return None
        if data == self._dxp.default_edid:
            return EMPTY
        return self._store.match(data) or CUSTOM

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """What the slot holds, decoded."""
        data = self._dxp.slot_edid.get(self._slot)
        return {"file": self._slot, "holds": edid_summary(data), **describe_edid(data)}

    async def async_select_option(self, option: str) -> None:
        """Write a saved profile to the slot (a second choice confirms replacing something)."""
        self._ensure_writable()
        if option in (EMPTY, CUSTOM):
            raise ServiceValidationError(
                f'"{option}" only says what the slot holds. Choose a saved profile to write to it.'
            )
        client = self._dxp
        try:
            data = self._store.get(option)
        except EdidStoreError as err:
            raise ServiceValidationError(str(err)) from err
        if client.slot_edid.get(self._slot) == data:
            self._armed = None
            return
        if client.slot_in_use(self._slot):
            now = time.monotonic()
            if self._armed is None or self._armed[0] != option or now - self._armed[1] > CONFIRM_SECONDS:
                self._armed = (option, now)
                held = slot_summary(client, self._store, self._slot)
                raise HomeAssistantError(
                    f'Slot {self._slot} holds "{held}". Choose "{option}" again within {CONFIRM_SECONDS} seconds'
                    f' to replace it. The old EDID is kept as "{PREVIOUS.format(number=self._slot)}".'
                )
        self._armed = None
        await self._call(client.async_import_edid(self._slot, data))
        self.async_write_ha_state()


class ExtronHdcpSwitch(ExtronEntity, SwitchEntity):
    """An input's HDCP authorisation (on by default; leave it on if the source needs HDCP)."""

    _attr_icon = "mdi:shield-key"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_entity_registry_enabled_default = False

    def __init__(self, entry: ExtronConfigEntry, number: int) -> None:
        """Initialise."""
        super().__init__(entry, f"in_{number}_hdcp_auth")
        self._number = number
        self._attr_name = f"{self._data.in_base[number - 1]} HDCP authorisation"

    @property
    def is_on(self) -> bool | None:
        """Whether the input authorises HDCP."""
        return _dxp(self).hdcp_auth.get(self._number)

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Authorise HDCP."""
        await self._call(_dxp(self).async_set_hdcp_authorisation(self._number, True))

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Stop authorising HDCP (a source that needs it then shows no picture)."""
        await self._call(_dxp(self).async_set_hdcp_authorisation(self._number, False))


class ExtronEdidSensor(_DxpEntity, SensorEntity):
    """The EDID an input is using, as the display it describes and its preferred mode."""

    _attr_icon = "mdi:television-guide"
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, entry: ExtronConfigEntry, number: int) -> None:
        """Initialise."""
        super().__init__(entry, f"in_{number}_edid")
        self._number = number
        self._attr_name = f"{self._data.in_base[number - 1]} EDID in use"

    @property
    def _file(self) -> int | None:
        return self._dxp.edid_file.get(self._number)

    @property
    def native_value(self) -> str | None:
        """For example ``EXTRON D 1280x720 @ 60 Hz``."""
        file = self._file
        if file is None:
            return None
        data = self._dxp.edid_data(file)
        if data is not None:
            return edid_summary(data)
        return EDID_FACTORY.get(file)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """The file, the saved profile it matches, and the decoded modes."""
        file = self._file
        data = None if file is None else self._dxp.edid_data(file)
        attributes: dict[str, Any] = {"file": file}
        if data is not None:
            attributes["profile"] = self._store.match(data)
            attributes.update(describe_edid(data))
        return attributes


class ExtronDisplaySensor(_DxpEntity, SensorEntity):
    """What the unit finds on an output: a live display, one that is connected but not live, or nothing."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options: ClassVar[list[str]] = [DISPLAY_LIVE, DISPLAY_NOT_LIVE, DISPLAY_NONE]
    _attr_icon = "mdi:television"

    def __init__(self, entry: ExtronConfigEntry, number: int) -> None:
        """Initialise."""
        super().__init__(entry, f"out_{number}_display")
        self._number = number
        self._attr_name = f"{self._data.out_base[number - 1]} Display"

    @property
    def native_value(self) -> str | None:
        """The state of the display."""
        return self._dxp.display_state(self._number)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """The display's own name and modes (the unit keeps its EDID while it is off)."""
        return describe_edid(self._dxp.display_edid.get(self._number))


class ExtronSourceSensor(ExtronEntity, BinarySensorEntity):
    """On while a source is sending a signal to an input."""

    _attr_icon = "mdi:video-input-hdmi"

    def __init__(self, entry: ExtronConfigEntry, number: int) -> None:
        """Initialise."""
        super().__init__(entry, f"in_{number}_source")
        self._number = number
        self._attr_name = f"{self._data.in_base[number - 1]} Source present"

    @property
    def is_on(self) -> bool | None:
        """Whether a source is connected and on."""
        return _dxp(self).source_present(self._number)


def dxp_selects(entry: ExtronConfigEntry) -> list[SelectEntity]:
    """Build the EDID selects: one per input and one per user slot."""
    client = entry.runtime_data.client
    selects: list[SelectEntity] = [ExtronInputEdidSelect(entry, n) for n in range(1, client.inputs + 1)]
    if client.supports_edid_files:
        selects += [ExtronSlotSelect(entry, slot) for slot in EDID_USER_SLOTS]
    return selects


def dxp_switches(entry: ExtronConfigEntry) -> list[SwitchEntity]:
    """Build the HDCP authorisation switches (off the list of entities until you enable them)."""
    return [ExtronHdcpSwitch(entry, n) for n in range(1, entry.runtime_data.client.inputs + 1)]


def dxp_sensors(entry: ExtronConfigEntry) -> list[SensorEntity]:
    """EDID in use per input, display state per output."""
    client = entry.runtime_data.client
    sensors: list[SensorEntity] = [ExtronEdidSensor(entry, n) for n in range(1, client.inputs + 1)]
    sensors += [ExtronDisplaySensor(entry, n) for n in range(1, client.outputs + 1)]
    return sensors


def dxp_binary_sensors(entry: ExtronConfigEntry) -> list[BinarySensorEntity]:
    """Build a source-present flag per input."""
    return [ExtronSourceSensor(entry, n) for n in range(1, entry.runtime_data.client.inputs + 1)]
