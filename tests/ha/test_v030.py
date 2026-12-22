"""Test the 0.3.0 features.

They are preset descriptions and contents, store/recall actions, Off, volume actions, Status sensor,
Configure that stays open, the DSC 301 HD preset scan, the card, readable errors and the buffer cap.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
import voluptuous as vol
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import ServiceValidationError

from custom_components.extron.const import DOMAIN
from custom_components.extron.presets import (
    parse_descriptions,
    resolve_slot,
    slot_label,
    summarise_routes,
    validate_description,
)
from custom_components.extron.protocol import (
    ESC,
    MAX_BUFFER,
    ExtronCommandError,
    describe_wire,
)

from .sim import Sim
from .simdsc import SimDsc
from .test_integration import call, entity_id, finish, setup, state_of
from .test_v022 import finish_dsc, setup_dsc

pytestmark = pytest.mark.allow_hosts(["127.0.0.1"])

PACKAGE = Path(__file__).resolve().parents[2] / "custom_components" / "extron"


# -- pure helpers -------------------------------------------------------------------------------


def test_describe_wire_names_what_was_attempted() -> None:
    """Errors say what was being done, not just the wire text."""
    assert describe_wire("3*20V") == "setting the volume of output 3 to 20"
    assert describe_wire("3V") == "reading the volume of output 3"
    assert describe_wire("0*16!") == "untying output 16 (video and audio)"
    assert describe_wire("0*16%") == "untying output 16 (video)"
    assert describe_wire(f"{ESC}5*17*2VC\r") == "reading what preset 5 holds (audio)"
    assert describe_wire("Qzzz").startswith("sending")


def test_command_error_text() -> None:
    """The error shows the unit's code, its meaning and what was attempted."""
    text = str(ExtronCommandError(13, "setting the volume of output 3 to 99"))
    assert text.startswith("Unit reported E13")
    assert "(setting the volume of output 3 to 99)" in text


def test_preset_helpers() -> None:
    """Descriptions are parsed, validated and resolved without Home Assistant."""
    assert parse_descriptions({"3": " Film ", "x": "bad", "99": "out", "4": ""}, 32) == {3: "Film"}
    assert validate_description("", 1, {}) == "description_required"
    assert validate_description("x" * 61, 1, {}) == "description_too_long"
    assert validate_description("12", 1, {}) == "description_numeric"
    assert validate_description("film", 2, {1: "Film"}) == "description_duplicate"
    assert validate_description("film", 1, {1: "Film"}) is None
    assert resolve_slot("film", {5: "Film"}, 32) == 5
    assert resolve_slot("7", {}, 32) == 7
    with pytest.raises(ValueError):
        resolve_slot("40", {}, 32)
    with pytest.raises(ValueError):
        resolve_slot("nothing", {}, 32)
    assert slot_label(5, True, "Film") == "05 - Saved - Film"
    assert slot_label(6, False, None) == "06 - Empty"
    assert summarise_routes({1: 2, 2: 2, 3: 0}) == "outputs 1 to 2: in 2; 3: untied"


# -- the matrix switcher ------------------------------------------------------------------------


async def test_save_reads_contents_and_records_the_store(hass: HomeAssistant) -> None:
    """After a save the unit's preset is read (video, audio, and outputs 17 to 24) and the save is recorded."""
    sim = Sim()
    entry = await setup(hass, sim)
    last = state_of(hass, entry, "sensor", "last_stored_preset")
    assert last.state == "unknown"
    sim.video[20] = 3
    sim.audio[20] = 4
    sim.video[2] = 9
    await entry.runtime_data.client.async_save_preset(5)
    await hass.async_block_till_done()
    for _ in range(50):
        if entry.runtime_data.client.presets[5].video:
            break
        await asyncio.sleep(0.1)
    held = entry.runtime_data.client.presets[5]
    assert held.video[2] == 9 and held.video[20] == 3 and held.audio[20] == 4
    assert 25 not in held.video  # the -- padding after output 24 is not an output
    assert state_of(hass, entry, "sensor", "last_stored_preset").state == "Preset 5"
    assert state_of(hass, entry, "sensor", "last_stored_preset").attributes["time"]
    status = state_of(hass, entry, "sensor", "status")
    contents = status.attributes["presets"]["contents"]["5"]
    assert contents["video"][19] == 3 and contents["audio"][19] == 4
    assert status.attributes["presets"]["contents_read"]
    await finish(hass, entry, sim)


async def test_status_sensor_describes_the_unit(hass: HomeAssistant) -> None:
    """The Status sensor carries the layout and state (type matrix, Off available), and survives the unit going away."""
    sim = Sim()
    entry = await setup(hass, sim)
    sim.video[1] = 4
    sim.panel_tie(1, 4)
    await hass.async_block_till_done()
    await asyncio.sleep(0.4)
    status = state_of(hass, entry, "sensor", "status")
    a = status.attributes
    assert status.state == "online"
    assert a["schema_version"] == 1 and a["type"] == "matrix" and a["protocol"] == "sis"
    assert a["inputs"] == 24 and a["outputs"] == 24
    assert a["features"]["off"] is True and a["features"]["audio"] is True
    assert len(a["video_routes"]) == 24 and len(a["volumes"]) == 24 and len(a["input_levels"]) == 24
    assert a["video_routes"][0] == 4
    assert a["input_names"][0].startswith("Input")
    assert set(a["last_error"]) == {"message", "time"}
    sim.drop_all()
    await sim.stop()
    for _ in range(100):
        if state_of(hass, entry, "sensor", "status").state == "offline":
            break
        await asyncio.sleep(0.1)
    off = state_of(hass, entry, "sensor", "status")
    assert off.state == "offline"
    assert off.attributes["inputs"] == 24 and off.attributes["type"] == "matrix"  # still describes the layout
    assert off.attributes["video_routes"] == [None] * 24
    await hass.config_entries.async_unload(entry.entry_id)


async def test_actions_off_all_volume_mute_and_presets(hass: HomeAssistant) -> None:
    """Off ties nothing to an output, All reaches every output, volume/level/mute and the preset actions work."""
    sim = Sim()
    entry = await setup(hass, sim)
    player = entity_id(hass, entry, "media_player", "all_outputs")
    await call(hass, DOMAIN, "route", entity_id=player, input="3", outputs=["all"])
    await hass.async_block_till_done()
    assert set(sim.video.values()) == {3} and set(sim.audio.values()) == {3}
    await call(hass, DOMAIN, "route", entity_id=player, input="Off", outputs=["4"], mode="video")
    await hass.async_block_till_done()
    assert sim.video[4] == 0 and sim.audio[4] == 3  # only the video side was untied
    await call(hass, DOMAIN, "route", entity_id=player, input="None", outputs=["4"])
    await hass.async_block_till_done()
    assert sim.video[4] == 0 and sim.audio[4] == 0
    await call(hass, DOMAIN, "set_volume", entity_id=player, outputs=["2", "3"], volume=33)
    assert sim.volume[2] == 33 and sim.volume[3] == 33
    await call(hass, DOMAIN, "set_input_level", entity_id=player, input="5", level=-6)
    assert sim.gain[5] == -6
    await call(hass, DOMAIN, "set_mute", entity_id=player, outputs=["7"], muted=True)
    assert sim.amute[7] is True and sim.vmute[7] is False
    with pytest.raises(vol.Invalid):
        await call(hass, DOMAIN, "set_volume", entity_id=player, outputs=["2"], volume=65)

    # presets: store, refuse to replace without confirmation, recall by number and by description
    await call(hass, DOMAIN, "store_preset", entity_id=player, preset="5")
    await hass.async_block_till_done()
    assert 5 in sim.presets
    with pytest.raises(ServiceValidationError, match="confirm_overwrite"):
        await call(hass, DOMAIN, "store_preset", entity_id=player, preset="5")
    with pytest.raises(ServiceValidationError, match="empty"):
        await call(hass, DOMAIN, "recall_preset", entity_id=player, preset="6")
    sim.video[1] = 9
    await call(hass, DOMAIN, "recall_preset", entity_id=player, preset="5")
    await hass.async_block_till_done()
    assert sim.video[1] == 3
    await finish(hass, entry, sim)


async def test_configure_stays_open_and_describes_presets(hass: HomeAssistant) -> None:
    """Preset descriptions are saved as you go, shown on the entities, usable in actions; the unit reloads once."""
    sim = Sim()
    entry = await setup(hass, sim)
    await entry.runtime_data.client.async_save_preset(5)
    await hass.async_block_till_done()
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    fid = flow["flow_id"]
    page = await hass.config_entries.options.async_configure(fid, {"next_step_id": "presets"})
    assert page["step_id"] == "presets"
    page = await hass.config_entries.options.async_configure(fid, {"slot": "5"})
    assert page["step_id"] == "preset_edit" and page["description_placeholders"] == {"slot": "5"}
    bad = await hass.config_entries.options.async_configure(fid, {"description": "12"})
    assert bad["errors"] == {"description": "description_numeric"}
    page = await hass.config_entries.options.async_configure(fid, {"description": "Film night"})
    assert page["step_id"] == "presets"  # back at the picker, still open
    assert entry.options["preset_descriptions"] == {"5": "Film night"}
    page = await hass.config_entries.options.async_configure(fid, {"slot": "6"})
    dup = await hass.config_entries.options.async_configure(fid, {"description": "film NIGHT"})
    assert dup["errors"] == {"description": "description_duplicate"}
    back = await hass.config_entries.options.async_configure(fid, {"description": "x", "back": True})
    assert back["step_id"] == "presets"
    menu = await hass.config_entries.options.async_configure(fid, {"back": True})
    assert menu["type"] is FlowResultType.MENU
    done = await hass.config_entries.options.async_configure(fid, {"next_step_id": "finish"})
    assert done["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    recall = hass.states.get(entity_id(hass, entry, "button", "preset_5_recall"))
    assert recall.attributes["description"] == "Film night"
    sensor = state_of(hass, entry, "sensor", "preset_5")
    assert sensor.attributes["description"] == "Film night"
    player = entity_id(hass, entry, "media_player", "all_outputs")
    sim.video[1] = 9
    await call(hass, DOMAIN, "recall_preset", entity_id=player, preset="film night")
    await hass.async_block_till_done()
    assert sim.video[1] != 9
    await finish(hass, entry, sim)


async def test_closing_configure_with_the_cross_still_reloads(hass: HomeAssistant) -> None:
    """Changes saved in an open Configure take effect even if it is closed without Finish."""
    sim = Sim()
    entry = await setup(hass, sim)
    old = entry.runtime_data
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    fid = flow["flow_id"]
    await hass.config_entries.options.async_configure(fid, {"next_step_id": "presets"})
    await hass.config_entries.options.async_configure(fid, {"slot": "2"})
    await hass.config_entries.options.async_configure(fid, {"description": "Radio"})
    assert entry.runtime_data is old  # not reloaded yet
    hass.config_entries.options.async_abort(fid)
    await hass.async_block_till_done()
    for _ in range(50):
        if entry.runtime_data is not old:
            break
        await asyncio.sleep(0.1)
    assert entry.runtime_data is not old and entry.runtime_data.preset_descriptions == {2: "Radio"}
    await finish(hass, entry, sim)


async def test_guarded_button_says_what_it_will_do(hass: HomeAssistant) -> None:
    """The guarded save button's "effect" attribute names the preset it would overwrite."""
    sim = Sim()
    entry = await setup(hass, sim, show_advanced=True)
    from .test_integration import enable_hidden

    await enable_hidden(hass, entry)
    await entry.runtime_data.client.async_save_preset(5)
    await hass.async_block_till_done()
    save = entity_id(hass, entry, "button", "preset_5_save")
    from .test_integration import press_to_arm

    await press_to_arm(hass, save)
    effect = hass.states.get(save).attributes["effect"]
    assert effect.startswith("Overwrites the saved preset 5") and "current ties" in effect
    await finish(hass, entry, sim)


# -- the DSC 301 HD -----------------------------------------------------------------------------


async def test_dsc_refresh_user_presets_scans_and_restores(hass: HomeAssistant) -> None:
    """The scan reads every assigned user preset, shows "Last read", locks the controls, and puts everything back."""
    sim = SimDsc()
    entry = await setup_dsc(hass, sim)
    before = dict(sim.picture[3])
    sensor_id = entity_id(hass, entry, "sensor", "dsc_user_presets")
    assert hass.states.get(sensor_id).state == "Not read yet"
    refresh = entity_id(hass, entry, "button", "dsc_refresh_user_presets")
    await call(hass, "button", "press", entity_id=refresh)
    for _ in range(300):
        await asyncio.sleep(0.1)
        if hass.states.get(sensor_id).state.startswith("Last read"):
            break
    state = hass.states.get(sensor_id)
    assert state.state.startswith("Last read ")
    inputs = state.attributes["inputs"]
    preset1 = inputs["3"]["presets"]["1"]
    assert preset1["assigned"] is True and preset1["name"] == "USER PRESET 01"
    assert preset1["values"]["width"] == 2460
    assert inputs["1"]["presets"]["1"]["assigned"] is False
    assert sim.input == 3 and sim.picture[3] == before  # live state restored exactly
    assert not any(c.endswith(",") for c in sim.log)  # nothing was saved while scanning
    recall = hass.states.get(entity_id(hass, entry, "button", "dsc_preset_1_recall"))
    assert recall.attributes["contents"]["width"] == 2460 and recall.attributes["last_read"].startswith("Last read")
    await finish_dsc(hass, entry, sim)


async def test_dsc_status_sensor(hass: HomeAssistant) -> None:
    """The scaler's Status sensor says what kind of unit it is."""
    sim = SimDsc()
    entry = await setup_dsc(hass, sim)
    status = state_of(hass, entry, "sensor", "status")
    assert status.attributes["type"] == "scaler" and status.attributes["schema_version"] == 1
    await finish_dsc(hass, entry, sim)


# -- the card and the package -------------------------------------------------------------------


def test_card_and_manifest() -> None:
    """The card ships with the integration under its own name; the manifest says 0.4.0."""
    card = (PACKAGE / "www" / "extronav-matrix-panel-card.js").read_text()
    assert 'const CARD_TYPE = "extronav-matrix-panel-card";' in card
    assert 'callService("extron"' in card and "kramer" not in card.lower()
    assert "I/O MODE" in card and "Show volume settings panel" in card
    assert (PACKAGE / "www" / "FONT-LICENCES.md").read_text().count("Barlow") >= 2
    manifest = json.loads((PACKAGE / "manifest.json").read_text())
    assert manifest["version"] == "0.4.0" and "http" in manifest["after_dependencies"]


async def test_card_is_served_once(hass: HomeAssistant) -> None:
    """With a web server the card's one file is served and added to the frontend (only once)."""
    from unittest.mock import AsyncMock, MagicMock, patch

    from custom_components.extron import card

    hass.http = MagicMock()
    hass.http.async_register_static_paths = AsyncMock()
    with patch.object(card, "add_extra_js_url") as add:
        await card.async_register_card(hass)
        await card.async_register_card(hass)
    hass.http.async_register_static_paths.assert_awaited_once()
    assert add.call_count == 1 and "extronav-matrix-panel-card.js?v=0.4.0" in add.call_args.args[1]


# -- the read buffer ----------------------------------------------------------------------------


async def test_flooding_unit_cannot_grow_the_buffer() -> None:
    """A unit that floods the connection is kept to the newest MAX_BUFFER characters."""
    from custom_components.extron.protocol import ExtronLink

    finished = asyncio.Event()

    async def flood(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await asyncio.sleep(1.0)  # after the link has finished opening
        writer.write(b"x" * (MAX_BUFFER * 3))
        await writer.drain()
        await finished.wait()  # stay connected until the test has finished reading
        writer.close()

    server = await asyncio.start_server(flood, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    link = ExtronLink("127.0.0.1", port)
    try:
        await link.open()
        for _ in range(40):
            await link._fill(0.1)
            if len(link._text) >= MAX_BUFFER:
                break
        assert len(link._text) <= MAX_BUFFER
    finally:
        await link.close()
        finished.set()
        server.close()
        await server.wait_closed()


async def test_address_and_port_sensors_and_rename_then_reconfigure(hass: HomeAssistant) -> None:
    """Check the address and port sensors, and that renaming the unit keeps its identity.

    The configured address and port are sensors, and Reconfigure to a new port still works afterwards and updates the sensors.
    """
    sim = Sim()
    entry = await setup(hass, sim)
    assert state_of(hass, entry, "sensor", "configured_host").state == "127.0.0.1"
    assert state_of(hass, entry, "sensor", "configured_port").state == str(sim.port)
    hass.config_entries.async_update_entry(entry, title="Lounge matrix")  # the user renames the unit
    await hass.async_block_till_done()
    sim2 = Sim()
    port2 = await sim2.start()
    result = await entry.start_reconfigure_flow(hass)
    done = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"host": "127.0.0.1", "port": port2, "password": "", "read_only": False}
    )
    assert done["type"] is FlowResultType.ABORT and done["reason"] == "reconfigure_successful"
    await hass.async_block_till_done()
    assert entry.title == "Lounge matrix"
    assert state_of(hass, entry, "sensor", "configured_port").state == str(port2)
    await hass.config_entries.async_unload(entry.entry_id)
    await sim.stop()
    await sim2.stop()


async def test_dsc_address_sensor(hass: HomeAssistant) -> None:
    """Scalers show their configured address and port too."""
    sim = SimDsc()
    entry = await setup_dsc(hass, sim)
    assert state_of(hass, entry, "sensor", "configured_host").state == "127.0.0.1"
    await finish_dsc(hass, entry, sim)


def test_card_has_separate_steps() -> None:
    """Volume and input level each have their own step setting."""
    card = (PACKAGE / "www" / "extronav-matrix-panel-card.js").read_text()
    assert "volume_step" in card and "level_step" in card
    assert "Input level step per press" in card and "Output volume step per press" in card


async def test_reconfigure_says_why_it_refuses(hass: HomeAssistant) -> None:
    """A wrong unit type or a different unit is explained in the form, and the entry is left alone."""
    from .test_integration import make_entry

    sim = Sim()
    port = await sim.start()
    entry = make_entry(port, kind="in1508", unit_name="IN1508-unit")  # set up as an IN1508 ...
    entry.add_to_hass(hass)  # ... but a matrix answers (not started: only Reconfigure is exercised)
    result = await entry.start_reconfigure_flow(hass)
    form = {"host": "127.0.0.1", "port": port, "password": "", "read_only": False}
    wrong = await hass.config_entries.flow.async_configure(result["flow_id"], form)
    assert wrong["type"] is FlowResultType.FORM and wrong["errors"] == {"base": "wrong_type"}
    assert wrong["description_placeholders"]["expected"] == "IN1508 scaling switcher"
    assert wrong["description_placeholders"]["found"] == "matrix switcher"
    assert entry.data["kind"] == "in1508" and entry.data["unit_name"] == "IN1508-unit"
    await sim.stop()

    sim = Sim()
    port = await sim.start()
    other = make_entry(port, unit_name="Some-other-name")
    other.add_to_hass(hass)
    other = hass.config_entries.async_update_entry(other, unique_id="Some-other-name") or other
    result = await other.start_reconfigure_flow(hass)
    ask = await hass.config_entries.flow.async_configure(result["flow_id"], {**form, "port": port})
    assert ask["type"] is FlowResultType.FORM and ask["step_id"] == "confirm_same_unit"
    assert ask["description_placeholders"]["old_name"] == "Some-other-name"
    assert ask["description_placeholders"]["new_name"] != "Some-other-name"
    # unticked: nothing changes and the Reconfigure form comes back
    again = await hass.config_entries.flow.async_configure(result["flow_id"], {"same_unit": False})
    assert again["step_id"] == "reconfigure" and other.unique_id == "Some-other-name"
    ask = await hass.config_entries.flow.async_configure(result["flow_id"], {**form, "port": port})
    done = await hass.config_entries.flow.async_configure(result["flow_id"], {"same_unit": True})
    assert done["type"] is FlowResultType.ABORT and done["reason"] == "reconfigure_successful"
    await hass.async_block_till_done()
    assert other.unique_id != "Some-other-name" and other.title == "Test Extron"
    await hass.config_entries.async_unload(other.entry_id)
    await sim.stop()

    # a different size is a different model: refused with the reason
    sim = Sim()
    port = await sim.start()
    small = make_entry(port, unit_name="Tiny", inputs=8, outputs=8)
    small.add_to_hass(hass)
    hass.config_entries.async_update_entry(small, unique_id="Tiny")
    result = await small.start_reconfigure_flow(hass)
    refused = await hass.config_entries.flow.async_configure(result["flow_id"], {**form, "port": port})
    assert refused["errors"] == {"base": "different_model"}
    await sim.stop()
