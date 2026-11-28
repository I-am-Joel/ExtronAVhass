"""Entities for the DSC 301 HD scaler (the platform files hand over to these)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from homeassistant.components import persistent_notification
from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.components.button import ButtonEntity
from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.components.select import SelectEntity
from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.components.switch import SwitchEntity
from homeassistant.const import EntityCategory, UnitOfFrequency, UnitOfTemperature
from homeassistant.core import CALLBACK_TYPE, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.event import async_call_later

from .const import CONFIRM_SECONDS, DOMAIN
from .dsc301 import (
    ANALOGUE_AUDIO_TYPES,
    ASPECTS,
    AUDIO_TYPES,
    AUTO_SWITCH,
    BY_KEY,
    FORMAT_NAMES,
    HDCP_MODES,
    HDCP_STATUS,
    HDMI_FORMATS,
    INPUT_FORMATS,
    INPUT_NAMES,
    LOCK_STATUS,
    NO_STANDARD,
    OUTPUT_RATES,
    OVERSCAN,
    PANEL_LOCK,
    PRESETS,
    SAVER_STATUS,
    SCREEN_SAVER_MODES,
    STANDARDS,
    SWITCH_EFFECTS,
    TEST_PATTERNS,
    Extron301Client,
)
from .entity import ExtronConfigEntry, ExtronEntity
from .scaler_entities import ScalerBannerSensor

# -- setup ---------------------------------------------------------------------------------


def is_dsc301(entry: ExtronConfigEntry) -> bool:
    """Whether this entry is a DSC 301 HD."""
    return isinstance(getattr(getattr(entry, "runtime_data", None), "client", None), Extron301Client)


async def setup_dsc_selects(
    entry: ExtronConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Input, auto switch, output, picture-related and per-input selects."""
    entities: list[SelectEntity] = [
        DscSelect(entry, "input", "Input", "mdi:video-input-component", INPUT_NAMES),
        DscSelect(entry, "auto_switch", "Auto switch", "mdi:swap-horizontal", AUTO_SWITCH),
        DscSelect(entry, "rate", "Output resolution", "mdi:monitor-screenshot", OUTPUT_RATES),
        DscSelect(entry, "hdmi_format", "HDMI output format", "mdi:hdmi-port", HDMI_FORMATS),
        DscSelect(entry, "effect", "Video switching effect", "mdi:transition", SWITCH_EFFECTS),
        DscSelect(entry, "test", "Test pattern", "mdi:grid", TEST_PATTERNS),
        DscSelect(entry, "saver_mode", "Screen saver mode", "mdi:monitor-shimmer", SCREEN_SAVER_MODES),
        DscSelect(entry, "panel_lock", "Front panel lock", "mdi:lock-outline", PANEL_LOCK),
        DscSelect(entry, "hdcp_mode", "HDCP mode", "mdi:shield-key-outline", HDCP_MODES),
    ]
    for number, label in INPUT_NAMES.items():
        entities.append(
            DscSelect(
                entry,
                "audio_type",
                f"{label} audio input type",
                "mdi:audio-input-rca",
                AUDIO_TYPES if number == 3 else ANALOGUE_AUDIO_TYPES,
                x=number,
            )
        )
        entities.append(
            DscSelect(entry, "aspect", f"{label} aspect ratio", "mdi:aspect-ratio", ASPECTS, x=number)
        )
    for number, label in FORMAT_NAMES.items():
        entities.append(
            DscSelect(entry, "overscan", f"{label} overscan", "mdi:arrow-expand-all", OVERSCAN, x=number)
        )
    async_add_entities(entities)


async def setup_dsc_numbers(
    entry: ExtronConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Size, position, picture, audio gain and timeouts."""
    entities: list[NumberEntity] = [
        DscNumber(entry, "width", "Image width", "mdi:arrow-expand-horizontal", 0, 4400, unit="px"),
        DscNumber(entry, "height", "Image height", "mdi:arrow-expand-vertical", 0, 4400, unit="px"),
        DscNumber(entry, "h_position", "Horizontal position", "mdi:arrow-left-right", -2200, 2200, unit="px"),
        DscNumber(entry, "v_position", "Vertical position", "mdi:arrow-up-down", -2200, 2200, unit="px"),
        DscNumber(entry, "brightness", "Brightness", "mdi:brightness-6", 0, 127, slider=True),
        DscNumber(entry, "contrast", "Contrast", "mdi:contrast-circle", 0, 127, slider=True),
        DscNumber(entry, "detail", "Detail", "mdi:image-filter-center-focus", 0, 127, slider=True),
        DscNumber(entry, "colour", "Colour", "mdi:palette", 0, 127, slider=True),
        DscNumber(entry, "tint", "Tint", "mdi:palette-swatch", 0, 127, slider=True),
        DscNumber(entry, "gain", "Audio gain", "mdi:tune-vertical", -18, 12, unit="dB", slider=True),
        DscNumber(entry, "saver_timeout", "Screen saver timeout", "mdi:timer-sand", 0, 501, unit="s", picture=False),
        DscNumber(entry, "menu_timeout", "Menu timeout", "mdi:timer-outline", 0, 501, unit="s", picture=False),
    ]
    # Analogue geometry: untested (no analogue signal was available), so off until switched on.
    for key, name, high in (
        ("phase", "Pixel phase", 63),
        ("total_pixels", "Total pixels", 4400),
        ("h_start", "Horizontal start", 4400),
        ("v_start", "Vertical start", 4400),
        ("active_pixels", "Active pixels", 4400),
        ("active_lines", "Active lines", 4400),
    ):
        entities.append(
            DscNumber(entry, key, f"{name} (untested)", "mdi:ruler", 0, high, enabled=False)
        )
    async_add_entities(entities)


async def setup_dsc_switches(
    entry: ExtronConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Freeze, mutes, input lock, HDCP and the per-input film mode and auto memory."""
    entities: list[SwitchEntity] = [
        DscSwitch(entry, "freeze", "Freeze", "mdi:pause-box-outline"),
        DscSwitch(entry, "video_mute", "Video mute", "mdi:monitor-off"),
        DscSwitch(entry, "audio_mute", "Audio mute", "mdi:volume-off"),
        DscSwitch(entry, "input_lock", "Input lock (AFL)", "mdi:lock-clock"),
        DscSwitch(entry, "hdcp_notice", "HDCP notification", "mdi:message-alert-outline"),
        DscSwitch(entry, "hdcp_input3", "HDMI input HDCP", "mdi:shield-key"),
    ]
    for number, label in INPUT_NAMES.items():
        entities.append(DscSwitch(entry, "film", f"{label} film mode", "mdi:filmstrip", x=number))
        entities.append(
            DscSwitch(entry, "auto_memory", f"{label} auto memory", "mdi:memory", x=number)
        )
    async_add_entities(entities)


async def setup_dsc_buttons(
    entry: ExtronConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Recall and save the selected input's user presets, and the (untested) Auto-Image."""
    entities: list[ButtonEntity] = []
    for preset in range(1, PRESETS + 1):
        entities.append(DscRecallButton(entry, preset))
        entities.append(DscSaveButton(entry, preset))
    for key, name in (
        ("auto_image", "Auto-Image (untested)"),
        ("auto_image_fill", "Auto-Image and fill (untested)"),
        ("auto_image_follow", "Auto-Image and follow aspect (untested)"),
    ):
        entities.append(DscImageButton(entry, key, name))
    async_add_entities(entities)


async def setup_dsc_sensors(
    entry: ExtronConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Signal, temperature, firmware, HDCP, input lock, screen saver and EDID readings."""
    entities: list[SensorEntity] = [
        DscInfoSensor(entry, "format", "Input format", "mdi:video-input-component", options=list(INPUT_FORMATS.values())),
        DscInfoSensor(entry, "standard", "Signal standard", "mdi:television-classic", options=[*STANDARDS.values(), NO_STANDARD]),
        DscInfoSensor(entry, "h_frequency", "Horizontal frequency", "mdi:sine-wave", unit=UnitOfFrequency.KILOHERTZ),
        DscInfoSensor(entry, "v_frequency", "Vertical frequency", "mdi:sine-wave", unit=UnitOfFrequency.HERTZ),
        DscTemperature(entry),
        DscStatusSensor(entry, "hdcp_input", "HDCP status (input)", "mdi:shield-key-outline", HDCP_STATUS),
        DscStatusSensor(entry, "hdcp_output", "HDCP status (output)", "mdi:shield-key-outline", HDCP_STATUS),
        DscStatusSensor(entry, "input_lock_status", "Input lock status", "mdi:lock-clock", LOCK_STATUS),
        DscStatusSensor(entry, "saver_status", "Screen saver status", "mdi:monitor-shimmer", SAVER_STATUS),
    ]
    for number in (2, 3):
        entities.append(DscEdidSensor(entry, number))
    banner = entry.runtime_data.client.banner
    for key, name, icon in (
        ("firmware", "Firmware version", "mdi:chip"),
        ("part_number", "Part number", "mdi:identifier"),
    ):
        if key in banner:
            entities.append(ScalerBannerSensor(entry, key, name, icon))
    async_add_entities(entities)


def dsc_signal_sensors(entry: ExtronConfigEntry) -> list[BinarySensorEntity]:
    """One signal-present sensor per input."""
    return [DscSignal(entry, number, label) for number, label in INPUT_NAMES.items()]


# -- selects -------------------------------------------------------------------------------------


class DscSelect(ExtronEntity, SelectEntity):
    """A setting with a list of choices."""

    def __init__(
        self,
        entry: ExtronConfigEntry,
        key: str,
        name: str,
        icon: str,
        options: dict[int, str],
        *,
        x: int | None = None,
    ) -> None:
        """Initialise."""
        setting = BY_KEY[key]
        super().__init__(entry, f"dsc_{setting.state_key(x)}")
        self._key = key
        self._x = x
        self._labels = options
        self._by_label = {label: code for code, label in options.items()}
        self._attr_name = name
        self._attr_icon = icon
        self._attr_options = list(options.values())
        if x is not None:
            self._attr_entity_category = EntityCategory.CONFIG

    @property
    def current_option(self) -> str | None:
        """Return the setting."""
        return self._labels.get(self._client.value(self._key, self._x))

    async def async_select_option(self, option: str) -> None:
        """Change the setting."""
        self._ensure_writable()
        await self._call(self._client.async_set(self._key, self._by_label[option], self._x))


# -- numbers ---------------------------------------------------------------------------------------


class DscNumber(ExtronEntity, NumberEntity):
    """A number: picture, size or position (of the selected input) or a timeout."""

    def __init__(
        self,
        entry: ExtronConfigEntry,
        key: str,
        name: str,
        icon: str,
        low: int,
        high: int,
        *,
        unit: str | None = None,
        slider: bool = False,
        picture: bool = True,
        enabled: bool = True,
    ) -> None:
        """Initialise."""
        super().__init__(entry, f"dsc_{key}")
        self._key = key
        self._picture = picture
        self._attr_name = name
        self._attr_icon = icon
        self._attr_native_min_value = low
        self._attr_native_max_value = high
        self._attr_native_step = 1
        self._attr_native_unit_of_measurement = unit
        self._attr_mode = NumberMode.SLIDER if slider else NumberMode.BOX
        self._attr_entity_registry_enabled_default = enabled
        if not picture or not enabled:
            self._attr_entity_category = EntityCategory.CONFIG

    @property
    def _value(self) -> int | None:
        return self._client.value(self._key)

    @property
    def available(self) -> bool:
        """The picture settings exist only while the selected input has a signal."""
        if not super().available:
            return False
        if self._picture and not self._client.selected_has_signal:
            return False
        return self._value is not None

    @property
    def native_value(self) -> float | None:
        """Return the value."""
        return self._value

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Say which input the value belongs to."""
        if not self._picture:
            return {}
        selected = self._client.selected_input
        return {"input": INPUT_NAMES.get(selected)}

    async def async_set_native_value(self, value: float) -> None:
        """Change the value for the selected input."""
        self._ensure_writable()
        await self._call(self._client.async_set(self._key, int(value)))


# -- switches ----------------------------------------------------------------------------------------


class DscSwitch(ExtronEntity, SwitchEntity):
    """A setting that is on or off."""

    def __init__(
        self,
        entry: ExtronConfigEntry,
        key: str,
        name: str,
        icon: str,
        *,
        x: int | None = None,
    ) -> None:
        """Initialise."""
        super().__init__(entry, f"dsc_{BY_KEY[key].state_key(x)}")
        self._key = key
        self._x = x
        self._attr_name = name
        self._attr_icon = icon
        if x is not None:
            self._attr_entity_category = EntityCategory.CONFIG

    @property
    def is_on(self) -> bool | None:
        """Return the state (a video mute of 2 also mutes the sync)."""
        value = self._client.value(self._key, self._x)
        return None if value is None else value > 0

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Turn on."""
        self._ensure_writable()
        await self._call(self._client.async_set(self._key, 1, self._x))

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn off."""
        self._ensure_writable()
        await self._call(self._client.async_set(self._key, 0, self._x))


# -- buttons -------------------------------------------------------------------------------------------


class DscRecallButton(ExtronEntity, ButtonEntity):
    """Recall a user preset of the selected input."""

    _attr_icon = "mdi:play-circle-outline"

    def __init__(self, entry: ExtronConfigEntry, preset: int) -> None:
        """Initialise."""
        super().__init__(entry, f"dsc_preset_{preset}_recall")
        self._preset = preset
        self._attr_name = f"Recall user preset {preset}"

    @property
    def available(self) -> bool:
        """Only a saved preset can be recalled."""
        info = self._client.presets.get(self._preset)
        return super().available and bool(info and info.saved)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Show the preset's name and the input it belongs to."""
        info = self._client.presets.get(self._preset)
        return {
            "preset_name": info.name if info and info.saved else None,
            "input": INPUT_NAMES.get(self._client.selected_input),
        }

    async def async_press(self) -> None:
        """Recall."""
        self._ensure_writable()
        await self._call(self._client.async_recall_preset(self._preset))


class DscSaveButton(ExtronEntity, ButtonEntity):
    """Save the selected input's settings into a user preset (a saved one is overwritten after a second press)."""

    _attr_icon = "mdi:content-save"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, entry: ExtronConfigEntry, preset: int) -> None:
        """Initialise."""
        super().__init__(entry, f"dsc_preset_{preset}_save")
        self._preset = preset
        self._armed = False
        self._cancel: CALLBACK_TYPE | None = None
        self._attr_name = f"Save user preset {preset} (double press if saved)"
        self._notification_id = f"{DOMAIN}_{entry.entry_id}_dsc_save_{preset}"

    async def async_will_remove_from_hass(self) -> None:
        """Drop a pending confirmation timer when the entity goes away."""
        if self._cancel is not None:
            self._cancel()
            self._cancel = None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Show whether the next press will go ahead."""
        return {"armed": self._armed, "preset": self._preset}

    @callback
    def _disarm(self, _now: datetime | None = None) -> None:
        if self._cancel is not None:
            self._cancel()
            self._cancel = None
        if self._armed:
            self._armed = False
            persistent_notification.async_dismiss(self.hass, self._notification_id)
            self.async_write_ha_state()

    async def async_press(self) -> None:
        """Save at once into an empty preset; into a saved one, arm first and save on the second press."""
        self._ensure_writable()
        info = self._client.presets.get(self._preset)
        if info is None:
            return
        if info.saved and not self._armed:
            self._armed = True
            self._cancel = async_call_later(self.hass, CONFIRM_SECONDS, self._disarm)
            persistent_notification.async_create(
                self.hass,
                f"Double press needed: user preset {self._preset} ({info.name}) on "
                f"{self._entry.title} is saved. Press {self._attr_name!r} a second time "
                f"within {CONFIRM_SECONDS} seconds to overwrite it with the selected input's "
                "current settings.",
                title="Extron: confirm",
                notification_id=self._notification_id,
            )
            self.async_write_ha_state()
            return
        self._disarm()
        await self._call(self._client.async_save_preset(self._preset))


class DscImageButton(ExtronEntity, ButtonEntity):
    """Run an Auto-Image on the selected input (off until switched on: untested)."""

    _attr_icon = "mdi:image-auto-adjust"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_entity_registry_enabled_default = False

    def __init__(self, entry: ExtronConfigEntry, key: str, name: str) -> None:
        """Initialise."""
        super().__init__(entry, f"dsc_{key}")
        self._key = key
        self._attr_name = name

    async def async_press(self) -> None:
        """Run it."""
        self._ensure_writable()
        await self._call(self._client.async_press_image(self._key))


# -- sensors ------------------------------------------------------------------------------------------------


class DscInfoSensor(ExtronEntity, SensorEntity):
    """A reading from the unit's general information about the selected input."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(
        self,
        entry: ExtronConfigEntry,
        key: str,
        name: str,
        icon: str,
        *,
        options: list[str] | None = None,
        unit: str | None = None,
    ) -> None:
        """Initialise."""
        super().__init__(entry, f"dsc_info_{key}")
        self._key = key
        self._attr_name = name
        self._attr_icon = icon
        if options is not None:
            self._attr_device_class = SensorDeviceClass.ENUM
            self._attr_options = options
        if unit is not None:
            self._attr_native_unit_of_measurement = unit
            self._attr_state_class = SensorStateClass.MEASUREMENT
            self._attr_suggested_display_precision = 1

    @property
    def native_value(self) -> Any:
        """Return the reading."""
        info = self._client.info_reading
        if self._key == "format":
            return INPUT_FORMATS.get(info.get("format"))
        if self._key == "standard":
            if not info:
                return None
            standard = info.get("standard")
            return NO_STANDARD if standard is None else STANDARDS.get(standard)
        return info.get(self._key)


class DscTemperature(ExtronEntity, SensorEntity):
    """The unit's internal temperature."""

    _attr_name = "Temperature"
    _attr_device_class = SensorDeviceClass.TEMPERATURE
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, entry: ExtronConfigEntry) -> None:
        """Initialise."""
        super().__init__(entry, "dsc_temperature")

    @property
    def native_value(self) -> float | None:
        """Return the temperature."""
        return self._client.temperature


class DscStatusSensor(ExtronEntity, SensorEntity):
    """A status the unit reports as a small number."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_device_class = SensorDeviceClass.ENUM

    def __init__(
        self,
        entry: ExtronConfigEntry,
        key: str,
        name: str,
        icon: str,
        labels: dict[int, str],
    ) -> None:
        """Initialise."""
        super().__init__(entry, f"dsc_{key}")
        self._key = key
        self._labels = labels
        self._attr_name = name
        self._attr_icon = icon
        self._attr_options = list(labels.values())

    @property
    def native_value(self) -> str | None:
        """Return the status."""
        client = self._client
        if self._key == "hdcp_input":
            value = client.hdcp_status.get("input")
        elif self._key == "hdcp_output":
            value = client.hdcp_status.get("output")
        else:
            value = getattr(client, self._key)
        return self._labels.get(value)


class DscEdidSensor(ExtronEntity, SensorEntity):
    """The EDID an input presents (shown only: the unit gives no answer to a change)."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_icon = "mdi:identifier"

    def __init__(self, entry: ExtronConfigEntry, number: int) -> None:
        """Initialise."""
        super().__init__(entry, f"dsc_edid{number}")
        self._number = number
        self._attr_name = f"{INPUT_NAMES[number]} EDID"

    @property
    def native_value(self) -> str | None:
        """Return "Automatic" for 0, else the unit's own number."""
        value = self._client.value("edid", self._number)
        if value is None:
            return None
        return "Automatic" if value == 0 else f"Custom {value}"


class DscSignal(ExtronEntity, BinarySensorEntity):
    """Whether an input has a signal."""

    def __init__(self, entry: ExtronConfigEntry, number: int, label: str) -> None:
        """Initialise."""
        super().__init__(entry, f"dsc_signal{number}")
        self._number = number
        self._attr_name = f"{label} signal"
        self._attr_icon = "mdi:video-input-hdmi" if number == 3 else "mdi:video-input-component"

    @property
    def is_on(self) -> bool | None:
        """Return whether there is a signal."""
        return self._client.signals.get(self._number)
