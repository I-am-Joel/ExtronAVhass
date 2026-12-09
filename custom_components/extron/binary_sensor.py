"""Connection sensor."""

from __future__ import annotations

from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .dsc_entities import dsc_signal_sensors, is_dsc301
from .dxp_entities import dxp_binary_sensors, is_dxp
from .entity import ExtronConfigEntry, ExtronEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ExtronConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the connection sensor."""
    client = entry.runtime_data.client
    entities: list[BinarySensorEntity] = [ExtronConnection(entry)]
    if is_dsc301(entry):
        entities.extend(dsc_signal_sensors(entry))
    for key, label in (
        ("psu1", "Primary power supply"),
        ("psu2", "Secondary power supply"),
    ):
        reports = getattr(client, "reports", None)
        if reports("status", key) if reports else key in client.status:
            entities.append(ExtronSupply(entry, key, label))
    if is_dxp(entry):
        entities.extend(dxp_binary_sensors(entry))
    async_add_entities(entities)


class ExtronConnection(ExtronEntity, BinarySensorEntity):
    """On while the unit is answering."""

    _attr_name = "Connection"
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, entry: ExtronConfigEntry) -> None:
        """Initialise."""
        super().__init__(entry, "connection")

    @property
    def available(self) -> bool:
        """Always available: it reports the state of the link itself."""
        return True

    @property
    def is_on(self) -> bool:
        """Return whether the unit is answering."""
        return self._client.available

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Describe the unit and the latest problem."""
        client = self._client
        return {
            "firmware": client.banner.get("firmware"),
            "part_number": client.banner.get("part_number"),
            "login": client.privilege or None,
            "read_only": client.read_only,
            "last_reply": client.last_reply.isoformat() if client.last_reply else None,
            "last_error": client.last_error,
            "last_error_time": client.last_error_time.isoformat()
            if client.last_error_time
            else None,
        }


class ExtronSupply(ExtronEntity, BinarySensorEntity):
    """A power supply: a problem is reported when it is not working."""

    _attr_device_class = BinarySensorDeviceClass.PROBLEM
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, entry: ExtronConfigEntry, key: str, label: str) -> None:
        """Initialise."""
        super().__init__(entry, f"diag_{key}")
        self._key = key
        self._attr_name = label

    @property
    def is_on(self) -> bool | None:
        """Return True if the supply reports a fault (the unit answers 1 for a good one)."""
        value = self._client.status.get(self._key)
        return None if value is None else int(value) != 1
