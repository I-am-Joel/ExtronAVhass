"""What a unit last told Home Assistant, kept so that a unit which is off can still be set up.

One small file per unit in ``.storage``: its names and layout (so the entities can be created with the right
names while it is off) and, for a DXP, the EDID choices, slot contents and HDCP authorisation to put back
after the unit restarts.
"""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.storage import Store

from .const import DOMAIN

STORE_VERSION = 1
SAVE_DELAY = 5  # seconds: changes close together are written once


def layout_signature(layout: dict[str, Any]) -> tuple[Any, ...]:
    """Return what the entities were built from: if this changes, the entry is loaded again so they match the unit."""
    return (
        tuple(sorted((layout.get("in_names") or {}).items())),
        tuple(sorted((layout.get("out_names") or {}).items())),
        layout.get("preset_count", 0),
        tuple(layout.get("status_keys") or ()),
        tuple(layout.get("info_keys") or ()),
        tuple(sorted(layout.get("banner") or {})),
    )


class UnitStore:
    """The saved layout (and, for a DXP, the saved record) of one unit."""

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        """Set up (nothing is read until async_load)."""
        self._store: Store[dict[str, Any]] = Store(hass, STORE_VERSION, f"{DOMAIN}_unit_{entry_id}")
        self.layout: dict[str, Any] = {}
        self.dxp: dict[str, Any] = {}

    async def async_load(self) -> None:
        """Read what was saved."""
        stored = await self._store.async_load() or {}
        self.layout = dict(stored.get("layout", {}))
        self.dxp = dict(stored.get("dxp", {}))

    def _data(self) -> dict[str, Any]:
        return {"layout": self.layout, "dxp": self.dxp}

    @callback
    def save_layout(self, layout: dict[str, Any]) -> None:
        """Remember the layout the unit last reported."""
        if layout != self.layout:
            self.layout = layout
            self._store.async_delay_save(self._data, SAVE_DELAY)

    @callback
    def save_dxp(self, record: dict[str, Any]) -> None:
        """Remember the DXP's EDID choices, slot contents and HDCP authorisation."""
        if record != self.dxp:
            self.dxp = record
            self._store.async_delay_save(self._data, SAVE_DELAY)

    async def async_flush(self) -> None:
        """Write now what is waiting to be written."""
        if self.layout or self.dxp:
            await self._store.async_save(self._data())

    async def async_remove(self) -> None:
        """Delete the file (the entry was removed)."""
        await self._store.async_remove()
