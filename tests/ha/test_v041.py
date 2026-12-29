"""Version 0.4.1: a refused password asks for reauthentication, and putting DXP settings back is a choice."""

from __future__ import annotations

import asyncio

import pytest
from homeassistant.config_entries import SOURCE_REAUTH
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from custom_components.extron.const import DOMAIN
from custom_components.extron.protocol import ExtronClient

from .sim import Sim
from .simdxp import DxpSim, make_edid
from .test_integration import call, entity_id, finish, make_entry, press_to_arm, setup
from .test_v032 import dxp_entry, wait_until

pytestmark = pytest.mark.allow_hosts(["127.0.0.1"])


async def test_client_stops_after_two_refusals_and_calls_back() -> None:
    """The client does not retry a refused password for ever: it stops and tells whoever is listening, once."""
    sim = Sim(password="secret")
    port = await sim.start()
    client = ExtronClient("127.0.0.1", port, 24, 24, password="wrong", reconnect_delay=0.05)
    calls: list[int] = []
    client.on_auth_failed = lambda: calls.append(1)
    await client.async_start()
    try:
        assert await wait_until(lambda: calls, 100)
        await asyncio.sleep(0.5)  # a loop that went on would call again, or still be running
        assert calls == [1]
        assert client._task is not None and client._task.done()
        assert client.available is False and "password" in (client.last_error or "")
    finally:
        await client.async_stop()
        await sim.stop()


async def test_client_keeps_trying_while_nobody_is_listening() -> None:
    """During set-up there is no callback, and the set-up itself deals with the password (as before)."""
    sim = Sim(password="secret")
    port = await sim.start()
    client = ExtronClient("127.0.0.1", port, 24, 24, password="wrong", reconnect_delay=0.05)
    await client.async_start()
    try:
        await asyncio.sleep(0.5)
        assert client._task is not None and not client._task.done()
    finally:
        await client.async_stop()
        await sim.stop()


async def test_changed_password_on_a_running_unit_starts_reauth(hass: HomeAssistant) -> None:
    """The unit's password is changed while Home Assistant is running: Home Assistant asks for the new one."""
    sim = Sim(password="secret")
    entry = await setup(hass, sim, password="secret")
    client = entry.runtime_data.client
    client._reconnect_delay = 0.05
    sim.password = "changed"
    sim.drop_all()
    assert await wait_until(
        lambda: any(f["context"]["source"] == SOURCE_REAUTH for f in hass.config_entries.flow.async_progress_by_handler(DOMAIN)),
        100,
    )
    assert client._task.done()
    flows = [f for f in hass.config_entries.flow.async_progress_by_handler(DOMAIN) if f["context"]["source"] == SOURCE_REAUTH]
    assert len(flows) == 1
    await finish(hass, entry, sim)


async def test_a_unit_that_is_still_correct_does_not_start_reauth(hass: HomeAssistant) -> None:
    """A dropped connection with the right password reconnects as before and asks for nothing."""
    sim = Sim(password="secret")
    entry = await setup(hass, sim, password="secret")
    client = entry.runtime_data.client
    client._reconnect_delay = 0.05
    sim.drop_all()
    assert await wait_until(lambda: client.available and client.sessions >= 2, 100)
    assert not hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    await finish(hass, entry, sim)


async def _dxp(hass: HomeAssistant, sim: DxpSim, options: dict | None):
    """Set up the simulated DXP with the given options (None for an entry from before the option existed)."""
    port = await sim.start()
    entry = dxp_entry(port)
    entry.add_to_hass(hass)
    if options is not None:
        hass.config_entries.async_update_entry(entry, options=options)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    entry.runtime_data.client._reconnect_delay = 0.2
    return entry


async def test_a_unit_set_up_before_keeps_putting_settings_back(hass: HomeAssistant) -> None:
    """No saved value means on: the update changes nothing for a DXP that is already added."""
    sim = DxpSim()
    entry = await _dxp(hass, sim, None)
    client = entry.runtime_data.client
    assert client.restore_on_reconnect is True
    data = make_edid("Projector", 1920, 1200)
    await client.async_import_edid(38, data)
    sim.power_cut()
    assert await wait_until(lambda: sim.slots[38] == data)
    assert any("slot 38" in item for item in client.restored)
    await finish(hass, entry, sim)


async def test_a_new_unit_takes_over_what_the_unit_reports(hass: HomeAssistant) -> None:
    """With the option off, a change made elsewhere while Home Assistant was away is not undone."""
    sim = DxpSim()
    entry = await _dxp(hass, sim, {"restore_on_reconnect": False})
    client = entry.runtime_data.client
    assert client.restore_on_reconnect is False
    data = make_edid("Projector", 1920, 1200)
    await client.async_import_edid(38, data)
    await client.async_set_hdcp_authorisation(4, False)
    other = make_edid("Someone else", 1280, 720)
    sim.slots[37] = other  # another controller writes a slot
    sim.hdcp_auth[5] = False  # and changes an authorisation
    sim.drop_all()
    assert await wait_until(lambda: client.sessions >= 2 and client.available)
    await asyncio.sleep(0.5)
    assert client.restored == []
    assert sim.slots[37] == other and sim.hdcp_auth[5] is False  # their changes stand
    assert client.record["slots"][37] == other and client.record["hdcp"][5] is False  # and are now what is known
    await finish(hass, entry, sim)


async def test_restore_button_puts_back_what_was_held(hass: HomeAssistant) -> None:
    """After a power cut with the option off, the guarded button puts back what Home Assistant held, once."""
    sim = DxpSim()
    entry = await _dxp(hass, sim, {"restore_on_reconnect": False})
    client = entry.runtime_data.client
    data = make_edid("Projector", 1920, 1200)
    await client.async_import_edid(38, data)
    await client.async_set_edid_file(2, 38)
    await client.async_set_hdcp_authorisation(4, False)
    sim.power_cut()
    assert await wait_until(lambda: client.sessions >= 2 and client.available and client.previous_record is not None)
    await asyncio.sleep(0.5)
    assert client.restored == [] and sim.slots[38] != data and sim.hdcp_auth[4] is True
    button = entity_id(hass, entry, "button", "restore_saved")
    assert hass.states.get(button).state == "unavailable"  # guarded
    await hass.async_block_till_done()
    await press_to_arm(hass, button)
    attrs = hass.states.get(button).attributes
    assert attrs["effect"].startswith("Will put back:") and "EDID slot 38" in attrs["effect"]
    await call(hass, "button", "press", entity_id=button)
    assert sim.slots[38] == data and sim.edid_file[2] == 38 and sim.hdcp_auth[4] is False
    assert any("slot 38" in item for item in client.restored)
    assert client.pending_restore() == [] and client.previous_record is None  # used up
    await finish(hass, entry, sim)


async def test_restore_button_with_nothing_held_does_nothing(hass: HomeAssistant) -> None:
    """Pressed when the unit already matches, the button changes nothing."""
    sim = DxpSim()
    entry = await _dxp(hass, sim, {"restore_on_reconnect": False})
    button = entity_id(hass, entry, "button", "restore_saved")
    await press_to_arm(hass, button)
    assert hass.states.get(button).attributes["effect"] == "Nothing to put back."
    before = list(sim.writes())
    await call(hass, "button", "press", entity_id=button)
    assert sim.writes() == before
    await finish(hass, entry, sim)


async def test_only_the_dxp_has_the_restore_button_and_option(hass: HomeAssistant) -> None:
    """A matrix switcher that is not a DXP has neither."""
    sim = Sim()
    entry = await setup(hass, sim)
    from homeassistant.helpers import entity_registry as er

    assert er.async_get(hass).async_get_entity_id("button", DOMAIN, f"{entry.entry_id}_restore_saved") is None
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    shown = await hass.config_entries.options.async_configure(flow["flow_id"], {"next_step_id": "settings"})
    assert "restore_on_reconnect" not in [str(k) for k in shown["data_schema"].schema]
    await hass.config_entries.options.async_configure(flow["flow_id"], {"back": True})
    await hass.config_entries.options.async_configure(flow["flow_id"], {"next_step_id": "finish"})
    await finish(hass, entry, sim)


async def test_settings_screen_shows_and_saves_the_option(hass: HomeAssistant) -> None:
    """Settings shows the tick box on for a unit with no saved value, and saves a change."""
    sim = DxpSim()
    entry = await _dxp(hass, sim, None)
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    fid = flow["flow_id"]
    shown = await hass.config_entries.options.async_configure(fid, {"next_step_id": "settings"})
    marker = next(k for k in shown["data_schema"].schema if str(k) == "restore_on_reconnect")
    assert marker.default() is True
    assert "back" in shown["data_schema"].schema
    menu = await hass.config_entries.options.async_configure(
        fid, {"refresh_seconds": 60, "show_advanced": False, "restore_on_reconnect": False}
    )
    assert menu["type"] is FlowResultType.MENU
    done = await hass.config_entries.options.async_configure(fid, {"next_step_id": "finish"})
    assert done["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert entry.options["restore_on_reconnect"] is False
    await sim.stop()
    await hass.config_entries.async_unload(entry.entry_id)


async def test_a_dxp_added_now_has_the_option_off(hass: HomeAssistant) -> None:
    """A DXP added through the screen saves the option as off; another matrix switcher saves nothing."""
    sim = DxpSim()
    port = await sim.start()
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    created = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {"name": "DXP", "host": "127.0.0.1", "port": port, "password": "", "read_only": False},
    )
    assert created["type"] is FlowResultType.CREATE_ENTRY
    assert created["result"].options == {"restore_on_reconnect": False}
    await hass.async_block_till_done()
    await sim.stop()
    await hass.config_entries.async_unload(created["result"].entry_id)

    plain = Sim()
    port = await plain.start()
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    created = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {"name": "Matrix", "host": "127.0.0.1", "port": port, "password": "", "read_only": False},
    )
    assert created["type"] is FlowResultType.CREATE_ENTRY
    assert dict(created["result"].options) == {}
    await hass.async_block_till_done()
    await plain.stop()
    await hass.config_entries.async_unload(created["result"].entry_id)


def test_make_entry_is_importable() -> None:
    """Keep the shared helper in use (the entry for the plain simulator)."""
    assert make_entry(1).data["host"] == "127.0.0.1"
