"""0.2.2 features: the DSC 301 HD, a silent unit staying unavailable, and the queued wording changes."""

from __future__ import annotations

import asyncio

import pytest
from homeassistant.components import persistent_notification
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.extron.const import DOMAIN
from custom_components.extron.dsc301 import (
    BY_KEY,
    OUTPUT_RATES,
    Extron301Client,
    parse_info,
)
from custom_components.extron.in1508 import Extron1508Client
from custom_components.extron.protocol import ExtronClient, async_probe

from .sim import Sim
from .sim1508 import Sim1508
from .simdsc import SimDsc
from .test_integration import call, entity_id, state_of

pytestmark = pytest.mark.allow_hosts(["127.0.0.1"])


# -- pure helpers -----------------------------------------------------------------------------


def test_output_rate_table() -> None:
    """The manual's codes 10 to 92, named by resolution and rate (82 is Joel's 1080p 50 Hz)."""
    assert sorted(OUTPUT_RATES) == list(range(10, 93))
    assert OUTPUT_RATES[82] == "1080p 50 Hz"
    assert OUTPUT_RATES[84] == "1080p 60 Hz"
    assert OUTPUT_RATES[73] == "720p 60 Hz"  # the unit's default
    assert OUTPUT_RATES[10] == "640x480 50 Hz"
    assert OUTPUT_RATES[55] == "1400x1050 50 Hz" and OUTPUT_RATES[56] == "1400x1050 60 Hz"
    assert OUTPUT_RATES[65] == "480p 59.94 Hz"
    assert OUTPUT_RATES[92] == "2048x1080 (2K) 60 Hz"
    assert len(set(OUTPUT_RATES.values())) == len(OUTPUT_RATES)


def test_general_information_reading() -> None:
    """``Vid3 Typ4 StdN/A Blk0 Hrt056.3 Vrt050.0`` is split into its parts."""
    assert parse_info("Vid3 Typ4 StdN/A Blk0 Hrt056.3 Vrt050.0") == {
        "input": 3,
        "format": 4,
        "standard": None,
        "mute": 0,
        "h_frequency": 56.3,
        "v_frequency": 50.0,
    }
    assert parse_info("Vid1 Typ3 Std2 Blk0 Hrt015.6 Vrt050.0")["standard"] == 2
    assert parse_info("Chn1 Pch0 Std0") is None


def test_commands_are_written_as_the_unit_took_them() -> None:
    """Escape in front and a carriage return after, except for the plain commands; values as they read."""
    assert BY_KEY["rate"].wire("{v}RATE", None, 84) == "\x1b84RATE\r"
    assert BY_KEY["input"].wire("{v}!", None, 2) == "2!"
    assert BY_KEY["freeze"].wire("{v}F", None, 1) == "1F"
    assert BY_KEY["width"].wire("{v}HSIZ", None, 2460) == "\x1b02460HSIZ\r"
    assert BY_KEY["h_position"].wire("{v}HCTR", None, -258) == "\x1b-00258HCTR\r"
    assert BY_KEY["h_position"].wire("{v}HCTR", None, 0) == "\x1b+00000HCTR\r"
    assert BY_KEY["contrast"].wire("{v}CONT", None, 70) == "\x1b070CONT\r"
    assert BY_KEY["gain"].wire("{v}G", None, 1) == "+1G"
    assert BY_KEY["gain"].wire("{v}G", None, -3) == "-3G"
    assert BY_KEY["gain"].wire("{v}G", None, 0) == "0G"
    assert BY_KEY["audio_type"].wire("I{x}*{v}AFMT", 2, 3) == "\x1bI2*3AFMT\r"
    assert BY_KEY["overscan"].wire("{x}*{v}OSCN", 4, 0) == "\x1b4*0OSCN\r"


# -- the DSC 301 HD ----------------------------------------------------------------------------------


async def setup_dsc(hass: HomeAssistant, sim: SimDsc, **extra) -> MockConfigEntry:
    """Set up the integration against the simulated DSC 301 HD."""
    port = await sim.start()
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Test DSC",
        unique_id="dsc-test",
        data={
            "host": "127.0.0.1",
            "port": port,
            "kind": "dsc301",
            "model_name": "DSC 301 HD (60-1253-01)",
            "read_only": False,
            **extra,
        },
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def finish_dsc(hass: HomeAssistant, entry, sim: SimDsc) -> None:
    """Unload and stop."""
    await hass.config_entries.async_unload(entry.entry_id)
    await sim.stop()


async def test_probe_recognises_a_dsc301() -> None:
    """The setup screens recognise the DSC 301 HD by its answer and part number."""
    sim = SimDsc()
    port = await sim.start()
    info = await async_probe("127.0.0.1", port)
    assert info["kind"] == "dsc301" and info["part_number"] == "60-1253-01"
    assert info["firmware"] == "1.02" and info["inputs"] == 3
    await sim.stop()


async def test_probe_still_recognises_the_in1508() -> None:
    """The DSC detection leaves the IN1508 alone."""
    sim = Sim1508()
    port = await sim.start()
    assert (await async_probe("127.0.0.1", port))["kind"] == "in1508"
    await sim.stop()


async def test_dsc_entities_show_the_unit(hass: HomeAssistant) -> None:
    """Joel's unit: HDMI selected, 1080p 50 Hz, only HDMI has a signal."""
    sim = SimDsc()
    entry = await setup_dsc(hass, sim)
    assert state_of(hass, entry, "select", "dsc_input").state == "HDMI"
    assert state_of(hass, entry, "select", "dsc_auto_switch").state == "Highest input first"
    assert state_of(hass, entry, "select", "dsc_rate").state == "1080p 50 Hz"
    assert state_of(hass, entry, "select", "dsc_hdmi_format").state == "Auto"
    assert state_of(hass, entry, "select", "dsc_effect").state == "Fade through black"
    assert state_of(hass, entry, "select", "dsc_saver_mode").state == "Blue"
    assert state_of(hass, entry, "select", "dsc_panel_lock").state == "Off"
    assert state_of(hass, entry, "select", "dsc_hdcp_mode").state == "Follow input"
    assert state_of(hass, entry, "select", "dsc_audio_type3").state == "LPCM 2-channel"
    assert state_of(hass, entry, "select", "dsc_aspect2").state == "Follow"
    assert state_of(hass, entry, "select", "dsc_overscan3").state == "2.5%"
    assert state_of(hass, entry, "select", "dsc_overscan4").state == "0%"
    assert float(state_of(hass, entry, "number", "dsc_width").state) == 1920
    assert float(state_of(hass, entry, "number", "dsc_height").state) == 1080
    assert float(state_of(hass, entry, "number", "dsc_h_position").state) == 0
    assert float(state_of(hass, entry, "number", "dsc_contrast").state) == 64
    assert float(state_of(hass, entry, "number", "dsc_menu_timeout").state) == 60
    assert float(state_of(hass, entry, "number", "dsc_saver_timeout").state) == 501
    # analogue-only settings are refused on HDMI, so they are not offered
    assert state_of(hass, entry, "number", "dsc_colour").state == "unavailable"
    assert state_of(hass, entry, "number", "dsc_gain").state == "unavailable"
    assert state_of(hass, entry, "switch", "dsc_film3").state == "off"
    assert state_of(hass, entry, "switch", "dsc_film1").state == "on"
    assert state_of(hass, entry, "switch", "dsc_hdcp_input3").state == "on"
    assert state_of(hass, entry, "binary_sensor", "dsc_signal3").state == "on"
    assert state_of(hass, entry, "binary_sensor", "dsc_signal1").state == "off"
    assert state_of(hass, entry, "sensor", "dsc_temperature").state == "32"
    assert state_of(hass, entry, "sensor", "dsc_info_format").state == "HDMI"
    assert state_of(hass, entry, "sensor", "dsc_info_standard").state == "N/A"
    assert float(state_of(hass, entry, "sensor", "dsc_info_h_frequency").state) == 56.3
    assert state_of(hass, entry, "sensor", "dsc_edid3").state == "Automatic"
    assert state_of(hass, entry, "sensor", "dsc_hdcp_input").state == "HDCP"
    assert state_of(hass, entry, "sensor", "diag_firmware").state == "1.02"
    assert state_of(hass, entry, "sensor", "diag_part_number").state == "60-1253-01"
    assert state_of(hass, entry, "binary_sensor", "connection").state == "on"
    assert state_of(hass, entry, "button", "dsc_preset_1_recall").state != "unavailable"
    assert state_of(hass, entry, "button", "dsc_preset_2_recall").state == "unavailable"
    await finish_dsc(hass, entry, sim)


async def test_dsc_analogue_and_auto_image_are_off_by_default(hass: HomeAssistant) -> None:
    """The untested settings need switching on."""
    sim = SimDsc()
    entry = await setup_dsc(hass, sim)
    registry = er.async_get(hass)
    for domain, key in (
        ("number", "dsc_phase"),
        ("number", "dsc_active_lines"),
        ("button", "dsc_auto_image"),
        ("button", "dsc_auto_image_fill"),
    ):
        item = registry.async_get(entity_id(hass, entry, domain, key))
        assert item.disabled_by is er.RegistryEntryDisabler.INTEGRATION, key
        assert "untested" in (item.original_name or "")
    save = registry.async_get(entity_id(hass, entry, "button", "dsc_preset_1_save"))
    assert save.disabled_by is None
    await finish_dsc(hass, entry, sim)


async def test_dsc_changes_reach_the_unit(hass: HomeAssistant) -> None:
    """Size, position, picture, output resolution and the switches are sent as the unit took them."""
    sim = SimDsc()
    entry = await setup_dsc(hass, sim)

    async def select(key: str, option: str) -> None:
        await call(
            hass, "select", "select_option",
            entity_id=entity_id(hass, entry, "select", key), option=option,
        )  # fmt: skip

    async def number(key: str, value: float) -> None:
        await call(
            hass, "number", "set_value",
            entity_id=entity_id(hass, entry, "number", key), value=value,
        )  # fmt: skip

    await select("dsc_rate", "1080p 60 Hz")
    assert sim.settings["RATE"] == 84
    assert state_of(hass, entry, "select", "dsc_rate").state == "1080p 60 Hz"
    await number("dsc_width", 2460)
    await number("dsc_h_position", -258)
    assert sim.picture[3]["HSIZ"] == 2460 and sim.picture[3]["HCTR"] == -258
    assert float(state_of(hass, entry, "number", "dsc_h_position").state) == -258
    await number("dsc_contrast", 70)
    assert sim.picture[3]["CONT"] == 70
    await select("dsc_hdmi_format", "HDMI RGB limited")
    await select("dsc_test", "Colour bars")
    await select("dsc_effect", "Cut")
    await select("dsc_saver_mode", "Black")
    await select("dsc_hdcp_mode", "Always encrypt")
    await select("dsc_overscan3", "5%")
    await select("dsc_aspect3", "Follow")
    await select("dsc_audio_type1", "Analogue 3")
    assert sim.settings["VTPO"] == 3 and sim.settings["TEST"] == 4 and sim.settings["SWEF"] == 0
    assert sim.settings["MSSAV"] == 1 and sim.settings["SHDCP"] == 1
    assert sim.oscn[3] == 2 and sim.aspr[3] == 2 and sim.afmt[1] == 3
    await call(hass, "switch", "turn_on", entity_id=entity_id(hass, entry, "switch", "dsc_freeze"))
    await call(hass, "switch", "turn_on", entity_id=entity_id(hass, entry, "switch", "dsc_film3"))
    await call(hass, "switch", "turn_on", entity_id=entity_id(hass, entry, "switch", "dsc_input_lock"))
    assert sim.mute["F"] == 1 and sim.film[3] == 1 and sim.settings["GLOK"] == 1
    await number("dsc_menu_timeout", 30)
    await number("dsc_saver_timeout", 120)
    assert sim.settings["MDUR"] == 30 and sim.settings["TSSAV"] == 120
    assert "Esc 84RATE" in sim.log and "Esc 02460HSIZ" in sim.log and "Esc -00258HCTR" in sim.log
    await finish_dsc(hass, entry, sim)


async def test_dsc_refuses_what_the_unit_would_refuse(hass: HomeAssistant) -> None:
    """The analogue inputs take no digital audio types; a value out of range is refused before it is sent."""
    sim = SimDsc()
    entry = await setup_dsc(hass, sim)
    client = entry.runtime_data.client
    sent = len(sim.log)
    with pytest.raises(ValueError, match="analogue"):
        await client.async_set("audio_type", 4, 1)
    with pytest.raises(ValueError, match="must be"):
        await client.async_set("width", 5000)
    with pytest.raises(ValueError, match="must be"):
        await client.async_set("rate", 9)
    with pytest.raises(ValueError, match="does not let"):
        await client.async_set("edid", 1, 3)
    assert len(sim.log) == sent
    options = state_of(hass, entry, "select", "dsc_audio_type1").attributes["options"]
    assert "LPCM 2-channel" not in options and "Analogue 2" in options
    with pytest.raises((ServiceValidationError, HomeAssistantError)):
        await call(
            hass, "number", "set_value",
            entity_id=entity_id(hass, entry, "number", "dsc_width"), value=5000,
        )  # fmt: skip
    await finish_dsc(hass, entry, sim)


async def test_dsc_auto_switch_and_an_input_without_signal(hass: HomeAssistant) -> None:
    """With Auto switch on the unit returns to the input with a signal; with it off, an input without one has no picture settings."""
    sim = SimDsc()
    entry = await setup_dsc(hass, sim)
    select = entity_id(hass, entry, "select", "dsc_input")
    await call(hass, "select", "select_option", entity_id=select, option="Composite")
    assert hass.states.get(select).state == "HDMI"  # the unit snapped back
    await call(
        hass, "select", "select_option",
        entity_id=entity_id(hass, entry, "select", "dsc_auto_switch"), option="Off",
    )  # fmt: skip
    await call(hass, "select", "select_option", entity_id=select, option="Composite")
    assert hass.states.get(select).state == "Composite"
    assert state_of(hass, entry, "number", "dsc_width").state == "unavailable"
    assert state_of(hass, entry, "number", "dsc_contrast").state == "unavailable"
    assert state_of(hass, entry, "number", "dsc_menu_timeout").state == "60"  # not a picture setting
    assert state_of(hass, entry, "sensor", "dsc_info_format").state == "Composite"
    await call(hass, "select", "select_option", entity_id=select, option="HDMI")
    assert float(state_of(hass, entry, "number", "dsc_width").state) == 1920
    await finish_dsc(hass, entry, sim)


async def test_dsc_user_presets(hass: HomeAssistant) -> None:
    """Recall acts at once; saving into an empty slot acts at once, into a saved one on the second press."""
    sim = SimDsc()
    entry = await setup_dsc(hass, sim)
    recall1 = entity_id(hass, entry, "button", "dsc_preset_1_recall")
    save1 = entity_id(hass, entry, "button", "dsc_preset_1_save")
    save2 = entity_id(hass, entry, "button", "dsc_preset_2_save")
    await call(hass, "button", "press", entity_id=recall1)
    assert "1*1." in sim.log
    assert sim.picture[3]["HSIZ"] == 2460  # preset 1 holds his 4:3 sizing
    assert float(state_of(hass, entry, "number", "dsc_width").state) == 2460
    await call(hass, "button", "press", entity_id=save2)
    assert "1*2," in sim.log and sim.presets[3][2] is not None
    assert state_of(hass, entry, "button", "dsc_preset_2_recall").state != "unavailable"
    before = list(sim.log)
    await call(hass, "button", "press", entity_id=save1)  # saved: only arms
    assert sim.log == before or "1*1," not in sim.log[len(before) :]
    assert hass.states.get(save1).attributes["armed"] is True
    notes = persistent_notification._async_get_or_create_notifications(hass)
    assert any("Double press needed" in n["message"] for n in notes.values())
    await call(hass, "button", "press", entity_id=save1)
    assert "1*1," in sim.log and hass.states.get(save1).attributes["armed"] is False
    assert "(double press if saved)" in hass.states.get(save1).attributes["friendly_name"]
    await finish_dsc(hass, entry, sim)


async def test_dsc_front_panel_change_appears(hass: HomeAssistant) -> None:
    """The unit says Reconfig by itself when it changes: the settings are read again."""
    sim = SimDsc()
    entry = await setup_dsc(hass, sim)
    sim.picture[3]["CONT"] = 80
    sim.announce("Reconfig")
    for _ in range(40):
        if float(state_of(hass, entry, "number", "dsc_contrast").state) == 80:
            break
        await asyncio.sleep(0.1)
    assert float(state_of(hass, entry, "number", "dsc_contrast").state) == 80
    await finish_dsc(hass, entry, sim)


async def test_dsc_read_only_and_reconnect(hass: HomeAssistant) -> None:
    """Read-only refuses changes; a dropped connection comes back by itself."""
    sim = SimDsc()
    entry = await setup_dsc(hass, sim)
    client = entry.runtime_data.client
    sim.drop_all()
    for _ in range(100):
        if not client.available:
            break
        await asyncio.sleep(0.05)
    for _ in range(200):
        if client.available:
            break
        await asyncio.sleep(0.1)
    assert client.available
    await finish_dsc(hass, entry, sim)

    sim = SimDsc()
    entry = await setup_dsc(hass, sim, read_only=True)
    with pytest.raises(ServiceValidationError):
        await call(hass, "switch", "turn_on", entity_id=entity_id(hass, entry, "switch", "dsc_freeze"))
    with pytest.raises(ServiceValidationError):
        await call(hass, "button", "press", entity_id=entity_id(hass, entry, "button", "dsc_preset_2_save"))
    assert sim.writes() == []
    await finish_dsc(hass, entry, sim)


async def test_dsc_diagnostics(hass: HomeAssistant) -> None:
    """The download names the left-out reads and holds no address."""
    from custom_components.extron.diagnostics import async_get_config_entry_diagnostics

    sim = SimDsc()
    entry = await setup_dsc(hass, sim)
    data = await async_get_config_entry_diagnostics(hass, entry)
    assert data["state"]["values"]["rate"] == 82
    assert data["state"]["left_out_reads"] == []
    assert data["entry"]["data"]["host"] == "**REDACTED**"
    await finish_dsc(hass, entry, sim)


async def test_dsc_unanswered_read_is_left_out_not_fatal() -> None:
    """One read the unit never answers is left out while it answers the rest."""
    sim = SimDsc()
    sim.silent = {"Esc HDET"}
    port = await sim.start()
    client = Extron301Client(
        "127.0.0.1", port, reconnect_delay=0.1, request_timeout=0.3, refresh_interval=30
    )
    await client.async_start()
    try:
        assert await client.async_wait_ready(30)
        assert client.available
        assert client.value("detail") is None and client.value("contrast") == 64
        assert any("HDET" in item for item in client.diagnostic_state()["left_out_reads"])
    finally:
        await client.async_stop()
        await sim.stop()


async def test_dsc_silent_unit_stays_unavailable() -> None:
    """A unit that answers nothing (switched off behind its bridge) is never "available" with no data."""
    sim = SimDsc()
    port = await sim.start()
    sim.silent = _everything_but({"N", "Q"})  # it gives its identity and then nothing
    client = Extron301Client(
        "127.0.0.1", port, reconnect_delay=0.05, request_timeout=0.2, refresh_interval=30
    )
    await client.async_start()
    try:
        await asyncio.sleep(8)
        assert not client.available
    finally:
        await client.async_stop()
        await sim.stop()


# -- a silent unit stays unavailable (the 0.2.1 flaw) ----------------------------------------------------


class _everything_but(set):  # noqa: N801 - reads like a set literal
    """A "set" of silenced commands that holds everything except the ones named."""

    def __init__(self, allowed: set[str]) -> None:
        super().__init__()
        self.allowed = allowed

    def __contains__(self, item: object) -> bool:
        return item not in self.allowed


async def test_in1508_silent_unit_stays_unavailable() -> None:
    """The unit answers its identity but then nothing: in 0.2.1 every read was left out within 13 seconds."""
    sim = Sim1508()
    port = await sim.start()
    sim.silent = {"I", "B", "Z", "F", "V", "5#", "4#", "=", "C", "Y", "^", "D", "T", "G", "9#", "H"}
    client = Extron1508Client(
        "127.0.0.1", port, reconnect_delay=0.05, request_timeout=0.2, refresh_interval=30
    )
    await client.async_start()
    try:
        await asyncio.sleep(10)
        assert not client.available
        assert all(strikes < 2 for strikes in client._strikes.values())
    finally:
        await client.async_stop()
        await sim.stop()


async def test_in1508_one_deaf_read_first_is_still_left_out() -> None:
    """A read that is silent while the unit answers everything else is left out, even when it comes first."""
    sim = Sim1508()
    sim.silent = {"B"}  # the first of the refresh's reads after the status
    port = await sim.start()
    client = Extron1508Client(
        "127.0.0.1", port, reconnect_delay=0.05, request_timeout=0.2, refresh_interval=30
    )
    await client.async_start()
    try:
        assert await client.async_wait_ready(20)
        assert client.available and client.video_mute is None and client.volume == 100
    finally:
        await client.async_stop()
        await sim.stop()


async def test_matrix_serial_silent_unit_stays_unavailable() -> None:
    """A matrix switcher behind a serial bridge that goes silent (switched off) is not "available"."""
    sim = Sim(16, banner=False)
    port = await sim.start()
    client = ExtronClient("127.0.0.1", port, 16, 16, reconnect_delay=0.05, request_timeout=0.2)
    await client.async_start()
    try:
        assert await client.async_wait_ready(10)
        sim.mute_replies = True  # the unit is switched off; the bridge still takes the connection
        sim.drop_all()
        await asyncio.sleep(10)
        assert not client.available
        assert not client.quarantined
        sim.mute_replies = False  # and when it comes back, it is read in full again
        for _ in range(100):
            if client.available:
                break
            await asyncio.sleep(0.2)
        assert client.available and not client.quarantined
    finally:
        await client.async_stop()
        await sim.stop()
