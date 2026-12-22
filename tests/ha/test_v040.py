"""Version 0.4.0: guarded actions, clustered names and Back on every Configure screen."""

from __future__ import annotations

from datetime import timedelta

import pytest
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from .sim import Sim
from .simdxp import DxpSim
from .test_integration import call, enable_hidden, entity_id, finish, press_to_arm, setup, state_of
from .test_v032 import setup_dxp

pytestmark = pytest.mark.allow_hosts(["127.0.0.1"])


async def test_guard_switch_turns_itself_off(hass: HomeAssistant) -> None:
    """"Guarded: 0. Unguard for 10 seconds?" is off to begin with, allows the guarded buttons, and goes off after 10 seconds."""
    sim = Sim()
    entry = await setup(hass, sim)
    guard = entity_id(hass, entry, "switch", "guard")
    reset = entity_id(hass, entry, "button", "reset_mutes")
    assert er.async_get(hass).async_get(guard).entity_category is EntityCategory.CONFIG
    assert hass.states.get(guard).state == "off"
    assert hass.states.get(reset).state == "unavailable"
    await call(hass, "switch", "turn_on", entity_id=guard)
    assert hass.states.get(guard).state == "on"
    assert hass.states.get(reset).state != "unavailable"
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=9))
    await hass.async_block_till_done()
    assert hass.states.get(guard).state == "on"  # not yet
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=11))
    await hass.async_block_till_done()
    assert hass.states.get(guard).state == "off"
    assert hass.states.get(reset).state == "unavailable"
    await finish(hass, entry, sim)


async def test_guard_switch_off_by_hand_and_after_an_action(hass: HomeAssistant) -> None:
    """Switching it off stops the guarded actions; doing one switches it off again."""
    sim = Sim()
    entry = await setup(hass, sim)
    guard = entity_id(hass, entry, "switch", "guard")
    reset = entity_id(hass, entry, "button", "reset_mutes")
    await call(hass, "switch", "turn_on", entity_id=guard)
    await call(hass, "switch", "turn_off", entity_id=guard)
    assert hass.states.get(reset).state == "unavailable"
    sim.vmute[3] = True
    await press_to_arm(hass, reset)
    await call(hass, "button", "press", entity_id=reset)
    assert not any(sim.vmute.values())
    assert hass.states.get(guard).state == "off"
    # a second reset needs the guard again
    sim.vmute[3] = True
    await call(hass, "button", "press", entity_id=reset)
    assert sim.vmute[3] is True
    await finish(hass, entry, sim)


async def test_guard_switch_refused_when_read_only(hass: HomeAssistant) -> None:
    """A read-only unit cannot be put into the guarded state."""
    sim = Sim()
    entry = await setup(hass, sim, read_only=True)
    with pytest.raises(ServiceValidationError):
        await call(hass, "switch", "turn_on", entity_id=entity_id(hass, entry, "switch", "guard"))
    await finish(hass, entry, sim)


async def test_names_cluster_by_function(hass: HomeAssistant) -> None:
    """The names start with their function so that they sort together on the device page."""
    sim = Sim()
    entry = await setup(hass, sim, show_advanced=True)
    await enable_hidden(hass, entry)
    expected = {
        ("select", "out_1_link"): "Route: Output #01",
        ("select", "all_outputs_link"): "Route: all outputs",
        ("switch", "out_1_video_mute"): "Mute: Output #01 Video",
        ("switch", "mute_all_video"): "Mute: all video",
        ("switch", "guard"): "Guarded: 0. Unguard for 10 seconds?",
        ("number", "out_1_volume"): "Volume: Output #01 Audio (default=64)",
        ("number", "in_1_level"): "Input level: Input #01 Audio (default=0)",
        ("button", "preset_1_recall"): "Preset: recall 1",
        ("button", "preset_1_save"): "Guarded: save preset 1",
        ("button", "preset_1_clear"): "Guarded: clear preset 1",
        ("button", "reset_mutes"): "Guarded: reset all mutes",
        ("button", "sync_clock"): "Clock: sync",
        ("button", "refresh_preset_contents"): "Preset: refresh contents",
        ("sensor", "preset_1"): "Preset: contents 1",
    }
    for (domain, key), name in expected.items():
        assert state_of(hass, entry, domain, key).attributes["friendly_name"].endswith(name), (domain, key)
    await finish(hass, entry, sim)


async def test_dxp_names_cluster_by_function(hass: HomeAssistant) -> None:
    """The DXP's EDID, HDCP, source and display controls are named by function too."""
    sim = DxpSim()
    entry = await setup_dxp(hass, sim)
    registry = er.async_get(hass)
    names = {
        i.original_name
        for i in er.async_entries_for_config_entry(registry, entry.entry_id)
        if i.original_name
    }
    assert any(n.startswith("EDID: ") for n in names)
    assert any(n.startswith("HDCP: ") for n in names)
    assert any(n.startswith("Source: ") and n.endswith(" present") for n in names)
    assert any(n.startswith("Display: ") for n in names)
    assert not any(n.endswith(" EDID") or n.endswith(" HDCP authorisation") for n in names)
    await sim.stop()
    await hass.config_entries.async_unload(entry.entry_id)


async def test_every_configure_screen_goes_back(hass: HomeAssistant) -> None:
    """About and EDID profiles now have a Back like the other screens, and the menu keeps Finish."""
    sim = DxpSim()
    entry = await setup_dxp(hass, sim)
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    fid = flow["flow_id"]
    assert flow["type"] is FlowResultType.MENU and "finish" in flow["menu_options"]
    for step in ("about", "edid_profiles", "settings", "names", "presets"):
        shown = await hass.config_entries.options.async_configure(fid, {"next_step_id": step})
        assert shown["type"] is FlowResultType.FORM, step
        assert "back" in shown["data_schema"].schema, step
        back = await hass.config_entries.options.async_configure(fid, {"back": True})
        assert back["type"] is FlowResultType.MENU, step
    done = await hass.config_entries.options.async_configure(fid, {"next_step_id": "finish"})
    assert done["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    await sim.stop()
    await hass.config_entries.async_unload(entry.entry_id)


async def test_actions_need_confirm_but_not_the_guard(hass: HomeAssistant) -> None:
    """The reset and clear actions work from scripts without the guard switch, but only with confirm."""
    sim = Sim()
    entry = await setup(hass, sim)
    player = entity_id(hass, entry, "media_player", "all_outputs")
    guard = entity_id(hass, entry, "switch", "guard")
    assert hass.states.get(guard).state == "off"
    sim.vmute[3] = sim.amute[7] = True
    sim.gain[5] = 3
    sim.volume[5] = 40
    for service in ("reset_mutes", "reset_input_levels", "reset_output_volumes"):
        with pytest.raises(ServiceValidationError, match=r"Nothing was changed.*Set Confirm to go ahead"):
            await call(hass, "extron", service, entity_id=player)
    assert sim.vmute[3] is True and sim.gain[5] == 3 and sim.volume[5] == 40
    for service in ("reset_mutes", "reset_input_levels", "reset_output_volumes"):
        await call(hass, "extron", service, entity_id=player, confirm=True)
    assert not any(sim.vmute.values()) and not any(sim.amute.values())
    assert sim.gain[5] == 0 and sim.volume[5] == 64
    assert hass.states.get(guard).state == "off"
    await finish(hass, entry, sim)


async def test_clear_preset_action(hass: HomeAssistant) -> None:
    """Clearing a saved preset needs confirm_overwrite; an empty one is left alone."""
    sim = Sim()
    entry = await setup(hass, sim)
    player = entity_id(hass, entry, "media_player", "all_outputs")
    await entry.runtime_data.client.async_save_preset(5)
    await hass.async_block_till_done()
    with pytest.raises(ServiceValidationError, match=r"erase the saved preset 5.*Confirm overwrite"):
        await call(hass, "extron", "clear_preset", entity_id=player, preset="5")
    assert 5 in sim.presets
    await call(hass, "extron", "clear_preset", entity_id=player, preset="5", confirm_overwrite=True)
    assert 5 not in sim.presets
    await call(hass, "extron", "clear_preset", entity_id=player, preset="5")  # already empty: nothing to do
    await finish(hass, entry, sim)


async def test_actions_refused_when_read_only(hass: HomeAssistant) -> None:
    """A read-only unit refuses the new actions even with confirm."""
    sim = Sim()
    entry = await setup(hass, sim, read_only=True)
    player = entity_id(hass, entry, "media_player", "all_outputs")
    with pytest.raises(ServiceValidationError):
        await call(hass, "extron", "reset_mutes", entity_id=player, confirm=True)
    await finish(hass, entry, sim)
