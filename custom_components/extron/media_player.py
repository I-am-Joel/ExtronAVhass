"""One media player for the whole unit: choose an input for every output at once."""

from __future__ import annotations

from typing import Any

import voluptuous as vol
from homeassistant.components.media_player import (
    MediaPlayerEntity,
    MediaPlayerEntityFeature,
    MediaPlayerState,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import entity_platform
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import strip_video
from .const import SOURCE_MIXED, SOURCE_NONE
from .entity import (
    ExtronConfigEntry,
    ExtronEntity,
    name_to_number,
    number_to_name,
    reset_effect,
    source_options,
)
from .presets import resolve_slot

MODES = {"both": (True, True), "video": (True, False), "audio": (False, True)}

ROUTE_SCHEMA = {
    vol.Required("input"): cv.string,
    vol.Required("outputs"): vol.All(cv.ensure_list, [cv.string], vol.Length(min=1)),
    vol.Optional("mode", default="both"): vol.In(list(MODES)),
}
RECALL_SCHEMA = {vol.Required("preset"): cv.string}
STORE_SCHEMA = {
    vol.Required("preset"): cv.string,
    vol.Optional("confirm_overwrite", default=False): cv.boolean,
}
RESET_SCHEMA = {vol.Optional("confirm", default=False): cv.boolean}
CLEAR_SCHEMA = {
    vol.Required("preset"): cv.string,
    vol.Optional("confirm_overwrite", default=False): cv.boolean,
}
VOLUME_SCHEMA = {
    vol.Required("outputs"): vol.All(cv.ensure_list, [cv.string], vol.Length(min=1)),
    vol.Required("volume"): vol.All(vol.Coerce(int), vol.Range(min=0, max=64)),
}
LEVEL_SCHEMA = {
    vol.Required("input"): cv.string,
    vol.Required("level"): vol.All(vol.Coerce(int), vol.Range(min=-18, max=24)),
}
MUTE_SCHEMA = {
    vol.Required("outputs"): vol.All(cv.ensure_list, [cv.string], vol.Length(min=1)),
    vol.Required("muted"): cv.boolean,
    vol.Optional("mode", default="audio"): vol.In(list(MODES)),
}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ExtronConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the media player and the route action."""
    async_add_entities([ExtronAllOutputs(entry)])
    platform = entity_platform.async_get_current_platform()
    platform.async_register_entity_service("route", ROUTE_SCHEMA, "async_route")
    platform.async_register_entity_service("recall_preset", RECALL_SCHEMA, "async_recall_preset")
    platform.async_register_entity_service("store_preset", STORE_SCHEMA, "async_store_preset")
    platform.async_register_entity_service("clear_preset", CLEAR_SCHEMA, "async_clear_preset")
    platform.async_register_entity_service("reset_mutes", RESET_SCHEMA, "async_reset_mutes")
    platform.async_register_entity_service("reset_input_levels", RESET_SCHEMA, "async_reset_input_levels")
    platform.async_register_entity_service("reset_output_volumes", RESET_SCHEMA, "async_reset_output_volumes")
    platform.async_register_entity_service("set_volume", VOLUME_SCHEMA, "async_set_volume")
    platform.async_register_entity_service("set_input_level", LEVEL_SCHEMA, "async_set_input_level")
    platform.async_register_entity_service("set_mute", MUTE_SCHEMA, "async_set_mute")


def _lookup(candidates: list[tuple[str, int]], text: str, what: str) -> int:
    """Find a name (any case) or a plain number in a list of (name, number) pairs."""
    wanted = text.strip().casefold()
    for name, number in candidates:
        if name.casefold() == wanted:
            return number
    if wanted.isdigit() and any(number == int(wanted) for _, number in candidates):
        return int(wanted)
    raise ServiceValidationError(f"Unknown {what}: {text!r}")


def _is_all(texts: list[str]) -> bool:
    return any(text.strip().casefold() == "all" for text in texts)


class ExtronAllOutputs(ExtronEntity, MediaPlayerEntity):
    """Selecting a source ties that input (video and audio) to every output."""

    _attr_name = "All outputs"
    _attr_icon = "mdi:video-input-component"
    _attr_supported_features = MediaPlayerEntityFeature.SELECT_SOURCE

    def __init__(self, entry: ExtronConfigEntry) -> None:
        """Initialise."""
        super().__init__(entry, "all_outputs")
        self._names = [strip_video(n) for n in self._data.in_video]
        self._attr_source_list = source_options(self._names)

    @property
    def state(self) -> MediaPlayerState | None:
        """The matrix is always on while it answers."""
        return MediaPlayerState.ON if self.available else None

    @property
    def source(self) -> str | None:
        """The input feeding every output, None (the word) if none, or Mixed."""
        values = self._client.source_values()
        if None in values:
            return None
        if len(values) == 1:
            return number_to_name(self._names, values.pop())
        return SOURCE_MIXED

    async def async_select_source(self, source: str) -> None:
        """Tie the chosen input (or none) to every output, video and audio."""
        if source == SOURCE_MIXED:
            raise ServiceValidationError(
                "Mixed is only a status. Choose an input or None instead."
            )
        if source not in self._attr_source_list:
            raise ServiceValidationError(f"Unknown input: {source!r}")
        await self._call(
            self._client.async_set_tie_all(name_to_number(self._names, source))
        )

    def _input_number(self, text: str) -> int:
        """Resolve an input by name or number; "None", "Off" or 0 untie the output."""
        data = self._data
        inputs = [(n, i) for i, n in enumerate(self._names, start=1)]
        inputs += [(n, i) for i, n in enumerate(data.in_base, start=1)]
        inputs += [(SOURCE_NONE, 0), ("Off", 0)]
        if text.strip().isdigit() and int(text) == 0:
            return 0
        return _lookup(inputs, text, "input")

    def _output_numbers(self, texts: list[str]) -> list[int]:
        """Resolve outputs by name or number ("all" means every output)."""
        data = self._data
        if _is_all(texts):
            return list(range(1, self._client.outputs + 1))
        outputs = [(n, o) for o, n in enumerate(data.out_base, start=1)]
        outputs += [(strip_video(n), o) for o, n in enumerate(data.out_video, start=1)]
        outputs += [
            (n.removesuffix(" Audio"), o) for o, n in enumerate(data.out_audio, start=1)
        ]
        return [_lookup(outputs, text, "output") for text in texts]

    async def async_route(self, **kwargs: Any) -> None:
        """Tie one input to the named outputs (the action ``extron.route``); "None" or "Off" unties them."""
        input_number = self._input_number(kwargs["input"])
        chosen = self._output_numbers(kwargs["outputs"])
        video, audio = MODES[kwargs["mode"]]
        await self._call(
            self._client.async_route(input_number, chosen, video=video, audio=audio)
        )

    def _preset_number(self, text: str) -> int:
        try:
            return resolve_slot(text, self._data.preset_descriptions, self._client.preset_count)
        except ValueError as err:
            raise ServiceValidationError(str(err)) from err

    async def async_recall_preset(self, **kwargs: Any) -> None:
        """Recall a saved preset by number or by its Home Assistant description (``extron.recall_preset``)."""
        preset = self._preset_number(kwargs["preset"])
        info = self._client.presets.get(preset)
        if not (info and info.saved):
            raise ServiceValidationError(f"Preset {preset} is empty, so there is nothing to recall")
        await self._call(self._client.async_recall_preset(preset))

    async def async_store_preset(self, **kwargs: Any) -> None:
        """Save the current ties into a preset (``extron.store_preset``); a saved one needs confirm_overwrite."""
        preset = self._preset_number(kwargs["preset"])
        info = self._client.presets.get(preset)
        if info and info.saved and not kwargs["confirm_overwrite"]:
            raise ServiceValidationError(
                f"Preset {preset} is already saved. Set confirm_overwrite to true if you want to replace it."
            )
        await self._call(self._client.async_save_preset(preset))

    async def async_clear_preset(self, **kwargs: Any) -> None:
        """Erase a saved preset (``extron.clear_preset``); it needs confirm_overwrite."""
        self._ensure_writable()
        preset = self._preset_number(kwargs["preset"])
        info = self._client.presets.get(preset)
        if not (info and info.saved):
            return
        if not kwargs["confirm_overwrite"]:
            raise ServiceValidationError(
                f"Nothing was changed. This action will erase the saved preset {preset}. "
                "Set Confirm overwrite to go ahead."
            )
        await self._call(self._client.async_clear_preset(preset))

    async def _reset(self, key: str, confirm: bool) -> None:
        """Run one of the three resets (the actions need no guard, only ``confirm``)."""
        self._ensure_writable()
        if key != "reset_mutes" and not (self._client.audio_present and self._client.has_levels):
            raise ServiceValidationError("This unit has no volume or input level controls")
        if not confirm:
            raise ServiceValidationError(
                f"Nothing was changed. This action will {reset_effect(self._client, key)}. "
                "Set Confirm to go ahead."
            )
        action = {
            "reset_mutes": self._client.async_reset_mutes,
            "reset_input_levels": self._client.async_reset_input_levels,
            "reset_output_volumes": self._client.async_reset_output_volumes,
        }[key]
        await self._call(action())

    async def async_reset_mutes(self, **kwargs: Any) -> None:
        """Unmute every output (``extron.reset_mutes``)."""
        await self._reset("reset_mutes", kwargs["confirm"])

    async def async_reset_input_levels(self, **kwargs: Any) -> None:
        """Set every input level back to 0 dB (``extron.reset_input_levels``)."""
        await self._reset("reset_input_levels", kwargs["confirm"])

    async def async_reset_output_volumes(self, **kwargs: Any) -> None:
        """Set every output volume to 64 (``extron.reset_output_volumes``)."""
        await self._reset("reset_output_volumes", kwargs["confirm"])

    def _check_levels(self) -> None:
        if not self._client.has_levels:
            raise ServiceValidationError("This unit has no volume or input level controls")

    async def async_set_volume(self, **kwargs: Any) -> None:
        """Set the volume (0 to 64) of the named outputs (``extron.set_volume``)."""
        self._check_levels()
        for output in self._output_numbers(kwargs["outputs"]):
            await self._call(self._client.async_set_volume(output, kwargs["volume"]))

    async def async_set_input_level(self, **kwargs: Any) -> None:
        """Set an input's audio level (-18 to +24 dB) (``extron.set_input_level``)."""
        self._check_levels()
        number = self._input_number(kwargs["input"])
        if number == 0:
            raise ServiceValidationError("Choose an input")
        await self._call(self._client.async_set_gain(number, kwargs["level"]))

    async def async_set_mute(self, **kwargs: Any) -> None:
        """Mute or unmute the video, the audio or both of the named outputs (``extron.set_mute``)."""
        video, audio = MODES[kwargs["mode"]]
        for output in self._output_numbers(kwargs["outputs"]):
            if video:
                await self._call(self._client.async_set_mute(output, video=True, muted=kwargs["muted"]))
            if audio and self._client.audio_present:
                await self._call(self._client.async_set_mute(output, video=False, muted=kwargs["muted"]))
