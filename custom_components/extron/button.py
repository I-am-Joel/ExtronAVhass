"""Preset buttons: recall, and (off by default) save and clear, which ask for a second press to overwrite."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from typing import Any

from homeassistant.components.button import ButtonEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import dt as dt_util

from .dsc_entities import is_dsc301, setup_dsc_buttons
from .entity import (
    DoublePressButton,
    ExtronConfigEntry,
    ExtronEntity,
    is_scaler,
    preset_attributes,
)

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ExtronConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the preset buttons."""
    if is_dsc301(entry):
        await setup_dsc_buttons(entry, async_add_entities)
        return
    if is_scaler(entry):
        return  # the IN1508 has no presets
    client = entry.runtime_data.client
    entities: list[ButtonEntity] = []
    entities.append(ExtronSyncClockButton(entry))
    entities.append(
        ExtronResetButton(
            entry,
            "reset_mutes",
            "Reset all mutes (double press)",
            "mdi:volume-off",
            "unmute the video and audio of every output"
            if client.audio_present
            else "unmute the video of every output",
            client.async_reset_mutes,
            enabled_by_default=True,
        )
    )
    if client.audio_present and client.has_levels:
        entities += _audio_reset_buttons(entry, client)
    if client.preset_count:
        entities.append(ExtronRefreshContentsButton(entry))
    for preset in range(1, client.preset_count + 1):
        entities.append(ExtronRecallButton(entry, preset))
        entities.append(ExtronSaveButton(entry, preset))
        entities.append(ExtronClearButton(entry, preset))
    async_add_entities(entities)


def _audio_reset_buttons(entry: ExtronConfigEntry, client: Any) -> list[ButtonEntity]:
    """Return the two resets that only mean something on a unit with an audio side."""
    return [
        ExtronResetButton(
            entry,
            "reset_input_levels",
            "Reset all input levels (double press)",
            "mdi:tune-vertical",
            "set every audio input level back to 0 dB",
            client.async_reset_input_levels,
            enabled_by_default=True,
        ),
        ExtronResetButton(
            entry,
            "reset_output_volumes",
            "Reset all output volumes (double press)",
            "mdi:volume-high",
            "set the volume of every output to 64 (the top of the unit's scale, full volume), which could be suddenly loud",
            client.async_reset_output_volumes,
            enabled_by_default=True,
        ),
    ]


class ExtronRecallButton(ExtronEntity, ButtonEntity):
    """Recall a saved preset (its ties; volume, level and mutes are not part of a preset)."""

    _attr_icon = "mdi:play-circle-outline"

    def __init__(self, entry: ExtronConfigEntry, preset: int) -> None:
        """Initialise."""
        super().__init__(entry, f"preset_{preset}_recall")
        self._preset = preset
        self._attr_name = f"Recall preset {preset}"

    @property
    def available(self) -> bool:
        """Only a saved preset can be recalled."""
        info = self._client.presets.get(self._preset)
        return super().available and bool(info and info.saved)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """The preset's name, its Home Assistant description and what it holds."""
        return preset_attributes(self._entry, self._preset)

    async def async_press(self) -> None:
        """Recall."""
        self._ensure_writable()
        await self._call(self._client.async_recall_preset(self._preset))


class _PresetChange(DoublePressButton):
    """A button that changes a preset; it asks for a second press only if the preset is saved."""

    _attr_entity_category = EntityCategory.CONFIG
    _skip_when_empty = False

    def __init__(self, entry: ExtronConfigEntry, preset: int, key: str) -> None:
        """Initialise."""
        super().__init__(entry, f"preset_{preset}_{key}")
        self._preset = preset
        self._attr_entity_registry_enabled_default = self._data.show_advanced

    def _saved(self) -> bool:
        info = self._client.presets.get(self._preset)
        return bool(info and info.saved)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Show whether the next press will go ahead, and which preset this is."""
        return {"armed": self.armed, "preset": self._preset}

    def _needs_confirmation(self) -> bool:
        return self._saved()

    def _label(self) -> str:
        info = self._client.presets.get(self._preset)
        description = self._data.preset_descriptions.get(self._preset)
        text = description or (info.name if info else "")
        return f" ({text})" if text else ""

    async def async_press(self) -> None:
        """Do nothing for an empty preset that cannot be cleared; otherwise as any double press."""
        if self._client.presets.get(self._preset) is None:
            return
        if not self._saved() and self._skip_when_empty:
            return
        await super().async_press()


class ExtronSaveButton(_PresetChange):
    """Save the current ties into a preset (overwrites after a second press if it is already saved)."""

    _attr_icon = "mdi:content-save"

    def __init__(self, entry: ExtronConfigEntry, preset: int) -> None:
        """Initialise."""
        super().__init__(entry, preset, "save")
        self._attr_name = f"Save preset {preset} (double press if saved)"

    def _warning_text(self) -> str:
        return (
            f"Preset {self._preset}{self._label()} on {self._entry.title} is saved: "
            "saving will overwrite it with the current ties."
        )

    async def _act(self) -> None:
        await self._call(self._client.async_save_preset(self._preset))


class ExtronClearButton(_PresetChange):
    """Erase a saved preset (after a second press)."""

    _attr_icon = "mdi:delete-outline"
    _skip_when_empty = True

    def __init__(self, entry: ExtronConfigEntry, preset: int) -> None:
        """Initialise."""
        super().__init__(entry, preset, "clear")
        self._attr_name = f"Clear preset {preset} (double press if saved)"

    def _warning_text(self) -> str:
        return (
            f"Preset {self._preset}{self._label()} on {self._entry.title} is saved: "
            "clearing will erase it."
        )

    async def _act(self) -> None:
        await self._call(self._client.async_clear_preset(self._preset))


class ExtronResetButton(DoublePressButton):
    """A milder reset of every mutes, levels or volumes at once. It always needs a second press."""

    _attr_entity_category = EntityCategory.CONFIG

    def __init__(
        self,
        entry: ExtronConfigEntry,
        key: str,
        name: str,
        icon: str,
        effect: str,
        action: Callable[[], Awaitable[None]],
        *,
        enabled_by_default: bool = False,
    ) -> None:
        """Initialise."""
        super().__init__(entry, key)
        self._attr_name = name
        self._attr_icon = icon
        self._effect = effect
        self._reset = action
        self._attr_entity_registry_enabled_default = (
            enabled_by_default or self._data.show_advanced
        )

    def _warning_text(self) -> str:
        return f"This will {self._effect} on {self._entry.title}."

    async def _act(self) -> None:
        await self._call(self._reset())


class ExtronRefreshContentsButton(ExtronEntity, ButtonEntity):
    """Read what every saved preset holds again (a preset saved at the front panel may not be announced)."""

    _attr_name = "Refresh preset contents"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_icon = "mdi:refresh"

    def __init__(self, entry: ExtronConfigEntry) -> None:
        """Initialise."""
        super().__init__(entry, "refresh_preset_contents")

    async def async_press(self) -> None:
        """Read the contents of every saved preset."""
        await self._call(self._client.async_read_preset_contents())


class ExtronSyncClockButton(ExtronEntity, ButtonEntity):
    """Set the unit's clock to Home Assistant's local time."""

    _attr_name = "Sync clock"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_icon = "mdi:clock-check-outline"

    def __init__(self, entry: ExtronConfigEntry) -> None:
        """Initialise."""
        super().__init__(entry, "sync_clock")

    async def async_press(self) -> None:
        """Set the clock."""
        self._ensure_writable()
        now = dt_util.now().replace(tzinfo=None, microsecond=0)
        await self._call(self._client.async_set_clock(now))
