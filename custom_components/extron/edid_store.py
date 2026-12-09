"""Saved EDID profiles, kept in Home Assistant (not on the unit).

Profiles are shared by every DXP set up in Home Assistant. They live in ``.storage/extron_edid_profiles``.
Before a user slot is overwritten, the EDID it held is saved as "Previous - slot N", so a write can always
be undone. These profiles are separate from the Kramer integration's.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.storage import Store

from .const import DOMAIN
from .edid import EdidError, to_hex, validate

STORE_KEY = "extron_edid_profiles"
STORE_VERSION = 1
MAX_NAME = 40
CUSTOM = "Custom"
PREVIOUS = "Previous - slot {number}"
PREVIOUS_PREFIX = "Previous - "


class EdidStoreError(ValueError):
    """A profile could not be saved, found or removed."""


def check_name(name: str) -> str:
    """Return the trimmed name, or raise EdidStoreError if it cannot be used."""
    text = " ".join(name.split())
    if not text:
        raise EdidStoreError("Enter a name.")
    if len(text) > MAX_NAME:
        raise EdidStoreError(f"Keep the name to {MAX_NAME} characters or fewer.")
    if text.casefold() in (CUSTOM.casefold(), "empty"):
        raise EdidStoreError(f'"{text}" is reserved: it describes a slot, not a saved profile.')
    return text


class EdidStore:
    """Saved profiles (one EDID each)."""

    def __init__(self, hass: HomeAssistant) -> None:
        """Set up (nothing is read until async_load)."""
        self._store: Store[dict[str, Any]] = Store(hass, STORE_VERSION, STORE_KEY)
        self.profiles: dict[str, dict[str, Any]] = {}
        self._listeners: list[Callable[[], None]] = []

    async def async_load(self) -> None:
        """Read the saved profiles."""
        stored = await self._store.async_load() or {}
        self.profiles = dict(stored.get("profiles", {}))

    async def _save(self) -> None:
        await self._store.async_save({"profiles": self.profiles})
        for listener in list(self._listeners):
            listener()

    @callback
    def add_listener(self, listener: Callable[[], None]) -> Callable[[], None]:
        """Call ``listener`` whenever a profile changes; returns a remover."""
        self._listeners.append(listener)
        return lambda: self._listeners.remove(listener) if listener in self._listeners else None

    # -- names ---------------------------------------------------------

    def profile_names(self) -> list[str]:
        """Return the saved profile names, sorted (the automatic "Previous" copies last)."""
        return sorted(self.profiles, key=lambda n: (n.startswith(PREVIOUS_PREFIX), n.casefold()))

    def _find(self, name: str) -> str | None:
        wanted = " ".join(name.split()).casefold()
        return next((key for key in self.profiles if key.casefold() == wanted), None)

    # -- profiles ------------------------------------------------------

    def get(self, name: str) -> bytes:
        """Return the EDID of a profile."""
        key = self._find(name)
        if key is None:
            raise EdidStoreError(f'There is no EDID profile named "{name}".')
        return bytes.fromhex(self.profiles[key]["hex"])

    def match(self, data: bytes) -> str | None:
        """Return the name of the profile that holds exactly this EDID, if any (your own before "Previous" copies)."""
        text = data.hex()
        for name in self.profile_names():
            if self.profiles[name]["hex"] == text:
                return name
        return None

    async def async_add(self, name: str, data: bytes, source: str, note: str = "") -> str:
        """Save an EDID under a name; the name must be new."""
        clean = check_name(name)
        if clean.startswith(PREVIOUS_PREFIX):
            raise EdidStoreError(f'Names starting "{PREVIOUS_PREFIX}" are used for the automatic undo copies.')
        if self._find(clean):
            raise EdidStoreError(f'A profile named "{clean}" already exists. Choose another name.')
        try:
            validate(data)
        except EdidError as err:
            raise EdidStoreError(str(err)) from err
        self.profiles[clean] = self._record(data, source, note)
        await self._save()
        return clean

    async def async_keep_previous(self, slot: int, data: bytes) -> None:
        """Remember the EDID a user slot held before it was overwritten (replaces the last copy for that slot)."""
        try:
            validate(data)
        except EdidError:
            return  # nothing worth keeping (an unreadable EDID)
        self.profiles[PREVIOUS.format(number=slot)] = self._record(data, "previous", "")
        await self._save()

    async def async_delete(self, name: str) -> None:
        """Forget a profile (the unit is not changed)."""
        key = self._find(name)
        if key is None:
            raise EdidStoreError(f'There is no EDID profile named "{name}".')
        del self.profiles[key]
        await self._save()

    @staticmethod
    def _record(data: bytes, source: str, note: str) -> dict[str, Any]:
        return {
            "hex": data.hex(),
            "source": source,
            "note": note,
            "created": datetime.now(UTC).isoformat(timespec="seconds"),
        }

    def hex_text(self, name: str) -> str:
        """Return a profile as readable hex text (for showing in a screen)."""
        return to_hex(self.get(name))


async def async_get_store(hass: HomeAssistant) -> EdidStore:
    """Return the shared store, reading it the first time."""
    key = f"{DOMAIN}_edid_store"
    store: EdidStore | None = hass.data.get(key)
    if store is None:
        store = EdidStore(hass)
        await store.async_load()
        hass.data[key] = store
    return store
