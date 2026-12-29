"""Config, reconfigure, re-authentication and options flows for the Extron integration."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.core import callback
from homeassistant.helpers.selector import (
    BooleanSelector,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from . import begin_deferred_reload, end_deferred_reload, refresh_seconds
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
    CONF_RESTORE_ON_RECONNECT,
    CONF_REFRESH_SECONDS,
    CONF_SHOW_ADVANCED,
    CONF_UNIT_NAME,
    DEFAULT_PORT,
    DOMAIN,
    KIND_DSC301,
    KIND_DXP,
    KIND_IN1508,
    MAX_REFRESH,
    MIN_REFRESH,
    SOURCE_MIXED,
    SOURCE_NONE,
)
from .dxp import model_name as dxp_model_name
from .dxp_entities import profile_lines
from .edid_store import async_get_store
from .entity import ExtronData, ScalerData
from .notes import model_notes
from .presets import (
    parse_descriptions,
    serialise_descriptions,
    slot_label,
    validate_description,
)
from .protocol import (
    ExtronAuthError,
    ExtronConnectionError,
    ExtronError,
    ExtronTimeoutError,
    async_probe,
)

CONF_NAME = "name"


def _model_name(info: Mapping[str, Any]) -> str:
    product = info.get("product", "Matrix switcher")
    part = info.get("part_number")
    if info.get("kind") in (KIND_IN1508, KIND_DSC301):
        return f"{product}" + (f" ({part})" if part else "")
    if info.get("kind") == KIND_DXP:
        return dxp_model_name(info["inputs"], info["outputs"], part)
    return f"{product} {info['inputs']}x{info['outputs']}" + (
        f" ({part})" if part else ""
    )


KIND_LABELS = {
    KIND_IN1508: "IN1508 scaling switcher",
    KIND_DSC301: "DSC 301 HD scaler",
    KIND_DXP: "DXP matrix",
}


def kind_label(kind: str | None) -> str:
    """Name a unit type in words for error messages (anything else is a matrix switcher)."""
    return KIND_LABELS.get(kind or "", "matrix switcher")


class ExtronConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle setup, reconfiguration and re-authentication."""

    VERSION = 1

    def __init__(self) -> None:
        """Initialise."""
        self._reauth_entry: ConfigEntry | None = None
        self._placeholders: dict[str, str] = {"reason": "", "expected": "", "found": ""}
        self._pending: tuple[dict[str, Any], dict[str, Any]] = ({}, {})

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> ExtronOptionsFlow:
        """Return the options flow."""
        return ExtronOptionsFlow()

    async def _probe(
        self, user_input: Mapping[str, Any], errors: dict[str, str]
    ) -> dict[str, Any] | None:
        """Connect to the unit; fill ``errors`` and return None if it cannot be used."""
        try:
            return await async_probe(
                user_input[CONF_HOST].strip(),
                int(user_input.get(CONF_PORT, DEFAULT_PORT)),
                user_input.get(CONF_PASSWORD, "") or "",
            )
        except ExtronAuthError as err:
            errors["base"] = "invalid_auth"
            self._placeholders["reason"] = str(err)
        except (ExtronConnectionError, ExtronTimeoutError) as err:
            errors["base"] = "cannot_connect"
            self._placeholders["reason"] = str(err)
        except ExtronError as err:
            errors["base"] = "not_extron"
            self._placeholders["reason"] = str(err)
        return None

    def _schema(self, defaults: Mapping[str, Any], *, with_name: bool) -> vol.Schema:
        fields: dict[Any, Any] = {}
        if with_name:
            fields[
                vol.Required(
                    CONF_NAME, default=defaults.get(CONF_NAME, "Extron AV")
                )
            ] = TextSelector()
        fields[
            vol.Required(CONF_HOST, default=defaults.get(CONF_HOST, vol.UNDEFINED))
        ] = TextSelector()
        fields[
            vol.Required(CONF_PORT, default=defaults.get(CONF_PORT, DEFAULT_PORT))
        ] = NumberSelector(
            NumberSelectorConfig(min=1, max=65535, step=1, mode=NumberSelectorMode.BOX)
        )
        fields[vol.Optional(CONF_PASSWORD, default=defaults.get(CONF_PASSWORD, ""))] = (
            TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))
        )
        fields[
            vol.Required(CONF_READ_ONLY, default=defaults.get(CONF_READ_ONLY, False))
        ] = BooleanSelector()
        return vol.Schema(fields)

    def _entry_data(
        self, user_input: Mapping[str, Any], info: Mapping[str, Any]
    ) -> dict[str, Any]:
        return {
            CONF_HOST: user_input[CONF_HOST].strip(),
            CONF_PORT: int(user_input[CONF_PORT]),
            CONF_PASSWORD: user_input.get(CONF_PASSWORD, "") or "",
            CONF_READ_ONLY: bool(user_input.get(CONF_READ_ONLY, False)),
            CONF_INPUTS: info["inputs"],
            CONF_OUTPUTS: info["outputs"],
            CONF_MODEL_NAME: _model_name(info),
            CONF_UNIT_NAME: info.get("unit_name", ""),
            CONF_KIND: info.get("kind", ""),
            CONF_AUDIO: bool(info.get("audio", True)),
        }

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the unit's address."""
        errors: dict[str, str] = {}
        if user_input is not None:
            info = await self._probe(user_input, errors)
            if info is not None:
                await self.async_set_unique_id(
                    info.get("unit_name")
                    or f"{user_input[CONF_HOST]}:{user_input[CONF_PORT]}"
                )
                self._abort_if_unique_id_configured()
                # A DXP added now takes over what the unit reports; one set up earlier keeps putting settings back.
                options = {CONF_RESTORE_ON_RECONNECT: False} if info.get("kind") == KIND_DXP else {}
                return self.async_create_entry(
                    title=user_input[CONF_NAME].strip() or "Extron AV",
                    data=self._entry_data(user_input, info),
                    options=options,
                )
        return self.async_show_form(
            step_id="user",
            data_schema=self._schema(user_input or {}, with_name=True),
            errors=errors,
            description_placeholders=self._placeholders,
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change the address, password or read-only setting of an existing unit."""
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            info = await self._probe(user_input, errors)
            if info is not None:
                expected = entry.data.get(CONF_KIND) or ""
                found = info.get("kind") or ""
                if expected != found:
                    errors["base"] = "wrong_type"
                    self._placeholders["expected"] = kind_label(expected)
                    self._placeholders["found"] = kind_label(found)
                    self._placeholders["reason"] = _model_name(info)
                elif (name := info.get("unit_name")) and entry.unique_id and name != entry.unique_id:
                    if (info.get("inputs"), info.get("outputs")) != (
                        entry.data.get(CONF_INPUTS),
                        entry.data.get(CONF_OUTPUTS),
                    ):
                        errors["base"] = "different_model"
                        self._placeholders["expected"] = str(entry.data.get(CONF_MODEL_NAME, ""))
                        self._placeholders["found"] = _model_name(info)
                    else:
                        # Same type and size, different name: ask whether it is the same unit.
                        self._pending = (dict(user_input), info)
                        return await self.async_step_confirm_same_unit()
                else:
                    return self.async_update_reload_and_abort(
                        entry, data_updates=self._entry_data(user_input, info)
                    )
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self._schema(user_input or entry.data, with_name=False),
            errors=errors,
            description_placeholders=self._placeholders,
        )

    async def async_step_confirm_same_unit(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Let the user say whether the unit is the same one when its name differs from the stored name."""
        entry = self._get_reconfigure_entry()
        user, info = self._pending
        new_name = str(info.get("unit_name"))
        if user_input is not None:
            if user_input.get("same_unit"):
                return self.async_update_reload_and_abort(
                    entry,
                    unique_id=new_name,
                    data_updates=self._entry_data(user, info),
                )
            return await self.async_step_reconfigure()
        return self.async_show_form(
            step_id="confirm_same_unit",
            data_schema=vol.Schema({vol.Required("same_unit", default=False): BooleanSelector()}),
            description_placeholders={
                "old_name": str(entry.unique_id),
                "new_name": new_name,
                "model": _model_name(info),
            },
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Ask for the password when the unit wants one that is missing or wrong."""
        self._reauth_entry = self._get_reauth_entry()
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the password again."""
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            candidate = {
                **entry.data,
                CONF_PASSWORD: user_input.get(CONF_PASSWORD, "") or "",
            }
            info = await self._probe(candidate, errors)
            if info is not None:
                return self.async_update_reload_and_abort(
                    entry, data_updates={CONF_PASSWORD: candidate[CONF_PASSWORD]}
                )
        schema = vol.Schema(
            {
                vol.Optional(CONF_PASSWORD, default=""): TextSelector(
                    TextSelectorConfig(type=TextSelectorType.PASSWORD)
                )
            }
        )
        return self.async_show_form(
            step_id="reauth_confirm", data_schema=schema, errors=errors
        )


def _parse_names(text: str, defaults: list[str]) -> tuple[list[str], str | None]:
    """One name per line; a blank line keeps the default. Returns (names, error key)."""
    lines = [line.strip() for line in text.replace("\r", "").split("\n")]
    while lines and lines[-1] == "" and len(lines) > len(defaults):
        lines.pop()
    if len(lines) != len(defaults):
        return defaults, "wrong_count"
    names = [line or default for line, default in zip(lines, defaults, strict=True)]
    if len({n.casefold() for n in names}) != len(names):
        return names, "duplicate_names"
    if {n.casefold() for n in names} & {
        SOURCE_NONE.casefold(),
        SOURCE_MIXED.casefold(),
    }:
        return names, "reserved_name"
    return names, None


class ExtronOptionsFlow(OptionsFlow):
    """Configure: a menu that stays open. Every screen saves as you go and returns to the menu."""

    def __init__(self) -> None:
        """Initialise."""
        self._result = "Nothing changed yet."
        self._slot = 0
        self._options: dict[str, Any] | None = None

    # -- helpers
    @property
    def _opts(self) -> dict[str, Any]:
        if self._options is None:
            self._options = dict(self.config_entry.options)
        return self._options

    def _is_scaler(self) -> bool:
        return isinstance(getattr(self.config_entry, "runtime_data", None), ScalerData)

    def _is_dxp(self) -> bool:
        return self.config_entry.data.get(CONF_KIND) == KIND_DXP

    def _save(self) -> None:
        """Save what has been changed so far (the reload waits until Configure closes)."""
        begin_deferred_reload(self.hass, self.config_entry)
        self.hass.config_entries.async_update_entry(self.config_entry, options=dict(self._opts))

    @callback
    def async_remove(self) -> None:
        """Configure closed (Finish or the cross): reload once if anything was saved."""
        end_deferred_reload(self.hass, self.config_entry)

    def _back_field(self) -> dict[Any, Any]:
        return {vol.Optional("back", default=False): BooleanSelector()}

    def _menu(self) -> ConfigFlowResult:
        if self._is_scaler():
            options = ["settings", "about", "finish"]
        else:
            options = ["names", "presets", "settings", "about", "finish"]
            if self.config_entry.data.get(CONF_KIND) == KIND_DXP:
                options.insert(2, "edid_profiles")
        return self.async_show_menu(
            step_id="init",
            menu_options=options,
            description_placeholders={"result": self._result},
        )

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Show the menu."""
        if getattr(self.config_entry, "runtime_data", None) is None:
            return self.async_abort(reason="unit_unavailable")
        begin_deferred_reload(self.hass, self.config_entry)
        return self._menu()

    async def async_step_finish(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Close Configure (everything was saved as you went)."""
        return self.async_create_entry(data=dict(self._opts))

    # -- names
    def _name_specs(self, data: ExtronData) -> tuple[tuple[str, list[str]], ...]:
        return (
            (CONF_INPUT_NAMES, [f"{n} Video" for n in data.in_base]),
            (CONF_AUDIO_INPUT_NAMES, [f"{n} Audio" for n in data.in_base]),
            (CONF_OUTPUT_NAMES, [f"{n} Video" for n in data.out_base]),
            (CONF_AUDIO_OUTPUT_NAMES, [f"{n} Audio" for n in data.out_base]),
        )

    def _current_names(self, key: str, defaults: list[str]) -> list[str]:
        saved = list(self._opts.get(key) or [])
        saved += [""] * (len(defaults) - len(saved))
        return [s or d for s, d in zip(saved, defaults, strict=False)]

    async def async_step_names(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Show every name, one per line."""
        data = self.config_entry.runtime_data
        specs = self._name_specs(data)
        errors: dict[str, str] = {}
        if user_input is not None:
            if user_input.get("back"):
                self._result = "Names: left as they were."
                return self._menu()
            parsed: dict[str, list[str]] = {}
            for key, defaults in specs:
                names, error = _parse_names(user_input[key], defaults)
                if error:
                    errors[key] = error
                else:
                    parsed[key] = [n if n != d else "" for n, d in zip(names, defaults, strict=True)]
            if not errors:
                self._opts.update(parsed)
                self._save()
                self._result = "Names saved."
                return self._menu()
        typed = user_input or {}
        multiline = TextSelector(TextSelectorConfig(multiline=True))
        fields: dict[Any, Any] = {}
        for key, defaults in specs:
            fields[
                vol.Required(key, default=typed.get(key, "\n".join(self._current_names(key, defaults))))
            ] = multiline
        fields.update(self._back_field())
        return self.async_show_form(step_id="names", data_schema=vol.Schema(fields), errors=errors)

    # -- presets
    async def async_step_presets(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Pick a preset to describe."""
        data = self.config_entry.runtime_data
        client = data.client
        if user_input is not None:
            if user_input.get("back"):
                return self._menu()
            self._slot = int(user_input["slot"])
            return await self.async_step_preset_edit()
        descriptions = parse_descriptions(self._opts.get(CONF_PRESET_DESCRIPTIONS), client.preset_count)
        options = []
        for slot in range(1, client.preset_count + 1):
            info = client.presets.get(slot)
            saved = None if info is None else info.saved
            options.append(
                SelectOptionDict(value=str(slot), label=slot_label(slot, saved, descriptions.get(slot)))
            )
        if not options:
            self._result = "This unit has no presets."
            return self._menu()
        schema = vol.Schema(
            {
                vol.Required("slot", default=options[0]["value"]): SelectSelector(
                    SelectSelectorConfig(options=options)
                ),
                **self._back_field(),
            }
        )
        return self.async_show_form(step_id="presets", data_schema=schema)

    async def async_step_preset_edit(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Describe one preset (empty text forgets the description)."""
        client = self.config_entry.runtime_data.client
        descriptions = parse_descriptions(self._opts.get(CONF_PRESET_DESCRIPTIONS), client.preset_count)
        errors: dict[str, str] = {}
        if user_input is not None and "description" in user_input:
            if user_input.get("back"):
                return await self.async_step_presets()
            text = str(user_input["description"]).strip()
            if not text:
                descriptions.pop(self._slot, None)
                done = f"Description of preset {self._slot} removed."
            else:
                error = validate_description(text, self._slot, descriptions)
                if error:
                    errors["description"] = error
                else:
                    descriptions[self._slot] = text
                    done = f"Preset {self._slot} described as \"{text}\"."
            if not errors:
                self._opts[CONF_PRESET_DESCRIPTIONS] = serialise_descriptions(descriptions)
                self._save()
                self._result = done
                return await self.async_step_presets()
        schema = vol.Schema(
            {
                vol.Optional("description", default=descriptions.get(self._slot, "")): TextSelector(),
                **self._back_field(),
            }
        )
        return self.async_show_form(
            step_id="preset_edit",
            data_schema=schema,
            errors=errors,
            description_placeholders={"slot": str(self._slot)},
        )

    # -- settings
    async def async_step_settings(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Refresh interval and (matrix switchers) the advanced controls."""
        if user_input is not None:
            if user_input.get("back"):
                return self._menu()
            self._opts[CONF_REFRESH_SECONDS] = int(user_input[CONF_REFRESH_SECONDS])
            if not self._is_scaler():
                self._opts[CONF_SHOW_ADVANCED] = bool(user_input[CONF_SHOW_ADVANCED])
            if self._is_dxp():
                self._opts[CONF_RESTORE_ON_RECONNECT] = bool(user_input[CONF_RESTORE_ON_RECONNECT])
            self._save()
            self._result = "Settings saved."
            return self._menu()
        fields: dict[Any, Any] = {
            vol.Required(CONF_REFRESH_SECONDS, default=refresh_seconds(self._opts)): NumberSelector(
                NumberSelectorConfig(min=MIN_REFRESH, max=MAX_REFRESH, step=1, mode=NumberSelectorMode.BOX)
            )
        }
        if not self._is_scaler():
            fields[vol.Required(CONF_SHOW_ADVANCED, default=bool(self._opts.get(CONF_SHOW_ADVANCED)))] = (
                BooleanSelector()
            )
        if self._is_dxp():
            fields[
                vol.Required(CONF_RESTORE_ON_RECONNECT, default=bool(self._opts.get(CONF_RESTORE_ON_RECONNECT, True)))
            ] = BooleanSelector()
        fields.update(self._back_field())
        return self.async_show_form(step_id="settings", data_schema=vol.Schema(fields))

    # -- EDID profiles
    async def async_step_edid_profiles(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """List the saved EDID profiles with the modes each offers."""
        if user_input is not None:
            return self._menu()
        store = await async_get_store(self.hass)
        return self.async_show_form(
            step_id="edid_profiles",
            data_schema=vol.Schema({vol.Optional("back", default=True): BooleanSelector()}),
            description_placeholders={"profiles": profile_lines(store)},
        )

    # -- about
    async def async_step_about(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Show notes about this model."""
        if user_input is not None:
            return self._menu()
        notes = model_notes(self.config_entry.data.get(CONF_KIND))
        return self.async_show_form(
            step_id="about",
            data_schema=vol.Schema({vol.Optional("back", default=True): BooleanSelector()}),
            description_placeholders={"notes": notes},
        )
