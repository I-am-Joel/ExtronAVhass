"""Version 0.3.2: the DXP, offline start, slider defaults, and the Status features."""

from __future__ import annotations

import asyncio

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.extron.const import DOMAIN
from custom_components.extron.dxp import DxpClient

from .sim import Sim
from .simdxp import DxpSim, make_edid

pytestmark = pytest.mark.allow_hosts(["127.0.0.1"])


def dxp_entry(port: int, **extra) -> MockConfigEntry:
    """Build an entry for the simulated DXP."""
    data = {
        "host": "127.0.0.1",
        "port": port,
        "password": "",
        "read_only": False,
        "kind": "dxp",
        "inputs": 8,
        "outputs": 8,
        "model_name": "DXP 88 HDMI (60-882-01)",
        "unit_name": "DXP-DVI-HDMI-0B-E4-EE",
        **extra,
    }
    return MockConfigEntry(domain=DOMAIN, data=data, title="Test DXP", unique_id=data["unit_name"])


async def setup_dxp(hass: HomeAssistant, sim: DxpSim, **extra) -> MockConfigEntry:
    """Set up the integration against the simulated DXP."""
    port = await sim.start()
    entry = dxp_entry(port, **extra)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def eid(hass: HomeAssistant, entry, domain: str, key: str) -> str:
    """Find an entity id from its unique id key."""
    found = er.async_get(hass).async_get_entity_id(domain, DOMAIN, f"{entry.entry_id}_{key}")
    assert found, f"no {domain} {key}"
    return found


def state(hass: HomeAssistant, entry, domain: str, key: str):
    """Return a state."""
    return hass.states.get(eid(hass, entry, domain, key))


async def choose(hass: HomeAssistant, entity: str, option: str) -> None:
    """Choose an option."""
    await hass.services.async_call("select", "select_option", {"entity_id": entity, "option": option}, blocking=True)


async def finish(hass: HomeAssistant, entry, sim) -> None:
    """Unload and stop."""
    await hass.config_entries.async_unload(entry.entry_id)
    await sim.stop()


# -- the DXP entities -------------------------------------------------------------------------


async def test_dxp_entities_and_states(hass: HomeAssistant) -> None:
    """Sources, displays, EDIDs and the HDCP switch show what the unit reports, and there are no volume controls."""
    sim = DxpSim()
    entry = await setup_dxp(hass, sim)
    assert state(hass, entry, "sensor", "out_1_display").state == "Connected - live"
    assert state(hass, entry, "sensor", "out_3_display").state == "Connected - not live"
    assert state(hass, entry, "sensor", "out_4_display").state == "Not detected"
    assert state(hass, entry, "binary_sensor", "in_1_source").state == "on"
    assert state(hass, entry, "binary_sensor", "in_2_source").state == "off"
    assert "32" in state(hass, entry, "select", "in_1_edid_file").state
    registry = er.async_get(hass)
    switch = registry.async_get(registry.async_get_entity_id("switch", DOMAIN, f"{entry.entry_id}_in_1_hdcp_auth"))
    assert switch.disabled_by is not None  # off until the owner turns it on
    assert not [e for e in registry.entities.values() if e.platform == DOMAIN and e.domain == "number"]
    assert not [e for e in registry.entities.values() if "volume" in (e.unique_id or "")]
    await finish(hass, entry, sim)


async def test_choosing_an_edid_file_and_a_profile(hass: HomeAssistant) -> None:
    """A file is chosen directly; a saved profile goes into the first empty user slot."""
    sim = DxpSim()
    entry = await setup_dxp(hass, sim)
    select = eid(hass, entry, "select", "in_1_edid_file")
    options = hass.states.get(select).attributes["options"]
    await choose(hass, select, next(o for o in options if o.startswith("9 ")))
    assert sim.edid_file[1] == 9
    await hass.services.async_call(
        DOMAIN, "save_edid_profile", {"entity_id": select, "name": "Lounge TV", "output": 2}, blocking=True
    )
    options = hass.states.get(select).attributes["options"]
    profile = next(o for o in options if "Lounge TV" in o)
    await choose(hass, select, profile)
    assert sim.slots[37] == sim.display[2]
    assert sim.edid_file[1] == 37
    await finish(hass, entry, sim)


async def test_slot_needs_two_choices_to_replace(hass: HomeAssistant) -> None:
    """Replacing a slot in use warns first, names what it holds, and keeps the old EDID as a Previous profile."""
    sim = DxpSim()
    sim.slots[37] = make_edid("Old Box", 1280, 720)
    entry = await setup_dxp(hass, sim)
    select = eid(hass, entry, "select", "in_1_edid_file")
    await hass.services.async_call(DOMAIN, "save_edid_profile", {"entity_id": select, "name": "New", "output": 3}, blocking=True)
    slot = eid(hass, entry, "select", "slot_37_profile")
    with pytest.raises(HomeAssistantError, match="again within"):
        await choose(hass, slot, "New")
    assert sim.slots[37] != sim.display[3]
    await choose(hass, slot, "New")
    assert sim.slots[37] == sim.display[3]
    assert "Previous - slot 37" in hass.states.get(slot).attributes["options"]
    old = sim.slots[37]
    assert old == sim.display[3]
    with pytest.raises(HomeAssistantError, match='holds "New"'):  # undo: the slot now holds New, so it warns first
        await choose(hass, slot, "Previous - slot 37")
    await choose(hass, slot, "Previous - slot 37")
    assert sim.slots[37] == make_edid("Old Box", 1280, 720)
    with pytest.raises(HomeAssistantError, match="only says what the slot holds"):
        await choose(hass, slot, "Empty")
    await finish(hass, entry, sim)


async def test_profile_service_rules(hass: HomeAssistant) -> None:
    """Exactly one source, and a name that is not reserved."""
    sim = DxpSim()
    entry = await setup_dxp(hass, sim)
    select = eid(hass, entry, "select", "in_1_edid_file")
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(DOMAIN, "save_edid_profile", {"entity_id": select, "name": "x"}, blocking=True)
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN, "save_edid_profile", {"entity_id": select, "name": "Empty", "output": 1}, blocking=True
        )
    await hass.services.async_call(DOMAIN, "save_edid_profile", {"entity_id": select, "name": "A", "file": 9}, blocking=True)
    await hass.services.async_call(DOMAIN, "delete_edid_profile", {"entity_id": select, "name": "A"}, blocking=True)
    await finish(hass, entry, sim)


async def test_hdcp_switch(hass: HomeAssistant) -> None:
    """The HDCP authorisation switch writes to the unit once it is enabled."""
    sim = DxpSim()
    entry = await setup_dxp(hass, sim)
    registry = er.async_get(hass)
    registry.async_update_entity(eid(hass, entry, "switch", "in_1_hdcp_auth"), disabled_by=None)
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    switch = eid(hass, entry, "switch", "in_1_hdcp_auth")
    assert hass.states.get(switch).state == "on"
    await hass.services.async_call("switch", "turn_off", {"entity_id": switch}, blocking=True)
    assert sim.hdcp_auth[1] is False
    await finish(hass, entry, sim)


async def test_status_features(hass: HomeAssistant) -> None:
    """The Status sensor tells the card there are no volume controls and that EDID is present."""
    sim = DxpSim()
    entry = await setup_dxp(hass, sim)
    status = next(s for s in hass.states.async_all("sensor") if "features" in s.attributes)
    features = status.attributes["features"]
    assert features["edid"] is True and features["volume"] is False
    await finish(hass, entry, sim)


# -- restart handling and announcements (the client alone) -------------------------------------------


async def make_client(sim: DxpSim) -> DxpClient:
    """Start a DXP client."""
    port = await sim.start()
    client = DxpClient("127.0.0.1", port, 8, 8, reconnect_delay=0.2)
    await client.async_start()
    assert await client.async_wait_ready(10)
    return client


async def wait_until(check, tries: int = 150) -> bool:
    """Wait for a condition."""
    for _ in range(tries):
        if check():
            return True
        await asyncio.sleep(0.1)
    return False


async def test_power_cut_puts_back_edid_slots_and_hdcp() -> None:
    """After a power cut the unit forgets the choices that were not yet in permanent memory; the client re-applies them."""
    sim = DxpSim()
    client = await make_client(sim)
    try:
        data = make_edid("Projector", 1920, 1200)
        await client.async_import_edid(38, data)
        await client.async_set_edid_file(2, 38)
        await client.async_set_edid_file(3, 12)
        await client.async_set_hdcp_authorisation(4, False)
        sim.power_cut()
        assert sim.edid_file[2] == 32 and sim.hdcp_auth[4] is True
        assert await wait_until(lambda: client.restored != [] and sim.hdcp_auth[4] is False)
        assert sim.slots[38] == data
        assert sim.edid_file[2] == 38 and sim.edid_file[3] == 12
        assert any("slot 38" in item for item in client.restored)
    finally:
        await client.async_stop()
        await sim.stop()


async def test_a_slot_written_elsewhere_is_kept_as_previous() -> None:
    """If another controller has put something in a slot, putting ours back keeps that as the Previous copy."""
    sim = DxpSim()
    client = await make_client(sim)
    replaced: list[int] = []
    client.on_slot_replaced = lambda slot, old: replaced.append(slot)
    try:
        await client.async_import_edid(37, make_edid("Mine", 1920, 1080))
        sim.slots[37] = make_edid("Someone else", 1280, 720)
        sim.drop_all()
        assert await wait_until(lambda: sim.slots[37] == client.record["slots"][37])
        assert 37 in replaced
    finally:
        await client.async_stop()
        await sim.stop()


async def test_panel_tie_is_announced_as_qik() -> None:
    """A front-panel tie arrives as a bare Qik: the ties are read again."""
    sim = DxpSim()
    client = await make_client(sim)
    try:
        assert client.video[5] in (None, 0)
        sim.panel_tie(5, 3)
        assert await wait_until(lambda: client.video[5] == 3)
    finally:
        await client.async_stop()
        await sim.stop()


async def test_flags_are_read_on_the_refresh() -> None:
    """Sources and displays are read on the normal refresh; nothing is polled on its own."""
    sim = DxpSim()
    client = await make_client(sim)
    try:
        assert client.source_present(1) is True and client.source_present(2) is False
        assert client.display_state(3) == "Connected - not live"
        sim.out_hdcp[3] = 1
        sim.signal[1] = 3
        await client._after_refresh(False)
        assert client.source_present(2) is True and client.display_state(4) == "Connected - live"
    finally:
        await client.async_stop()
        await sim.stop()


async def test_edid_write_is_verified_and_validated() -> None:
    """Bad data is refused before anything is sent; good data is read back."""
    sim = DxpSim()
    client = await make_client(sim)
    try:
        before = list(sim.log)
        with pytest.raises(ValueError):
            await client.async_import_edid(37, b"\x00" * 256)
        with pytest.raises(ValueError):
            await client.async_import_edid(12, make_edid())
        assert sim.log == before
        await client.async_import_edid(37, make_edid("Good"))
        assert sim.slots[37] == make_edid("Good")
        assert client.slot_in_use(37) is True and client.slot_in_use(38) is False
    finally:
        await client.async_stop()
        await sim.stop()


# -- slider defaults, offline start and the other scalers ---------------------------------------


async def test_slider_names_carry_their_defaults(hass: HomeAssistant) -> None:
    """MAV volume and level sliders show their factory defaults in the name."""
    from .test_integration import setup

    sim = Sim()
    entry = await setup(hass, sim)
    registry = er.async_get(hass)
    names = [e.original_name for e in er.async_entries_for_config_entry(registry, entry.entry_id)]
    assert any(n and n.startswith("Volume: ") and n.endswith("(default=64)") for n in names)
    assert any(n and n.startswith("Input level: ") and n.endswith("(default=0)") for n in names)
    await hass.config_entries.async_unload(entry.entry_id)
    await sim.stop()


async def test_offline_start_from_the_saved_layout(hass: HomeAssistant) -> None:
    """With the unit off, a unit that has been set up before still starts, and comes alive when it appears."""
    sim = DxpSim()
    entry = await setup_dxp(hass, sim)
    await finish(hass, entry, sim)  # the layout is saved; now nothing answers
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.runtime_data.started_offline is True
    assert entry.runtime_data.client.available is False
    assert state(hass, entry, "sensor", "out_1_display") is not None
    await hass.config_entries.async_unload(entry.entry_id)


async def test_first_ever_setup_with_the_unit_off_fails_cleanly(hass: HomeAssistant) -> None:
    """Nothing is known about a unit that has never answered, so setup is retried later (nothing is invented)."""
    entry = dxp_entry(1)  # nothing listens here
    entry.add_to_hass(hass)
    assert not await hass.config_entries.async_setup(entry.entry_id)


async def test_offline_start_then_reload_when_the_names_differ(hass: HomeAssistant) -> None:
    """A unit set up offline from stale names is loaded again once it answers with different ones."""
    from homeassistant.helpers.storage import Store

    sim = DxpSim()
    entry = await setup_dxp(hass, sim)
    await finish(hass, entry, sim)
    store = Store(hass, 1, f"{DOMAIN}_unit_{entry.entry_id}")
    saved = await store.async_load()
    assert saved["layout"]["in_names"]
    saved["layout"]["in_names"] = {**saved["layout"]["in_names"], "1": "Old name"}
    await store.async_save(saved)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.runtime_data.started_offline is True
    assert "Old name" in state(hass, entry, "binary_sensor", "in_1_source").name
    await sim.start()  # the unit is switched on
    assert await wait_until(lambda: getattr(getattr(entry, "runtime_data", None), "started_offline", True) is False, 600)
    await hass.async_block_till_done()
    assert "Old name" not in state(hass, entry, "binary_sensor", "in_1_source").name
    await hass.config_entries.async_unload(entry.entry_id)
    await sim.stop()
