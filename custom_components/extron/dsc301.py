"""Extron DSC 301 HD scaler (SIS over a serial-to-Ethernet bridge).

What was learnt from the real unit (firmware 1.02), through the bridge at 9600 baud:

* one control stream, like the IN1508, so this client builds on the IN1508 client: one
  connection, a reader task, one command at a time;
* settings are commands sent with an Escape in front and a carriage return after (the leading
  "E" in the manual is the Escape character); the plain commands (``3!``, ``1F``...) need neither;
* the picture, size and position settings belong to the *selected* input, and read as zero (or
  an error) while that input has no signal;
* with Auto switch on, the unit returns to the input that has a signal, so selecting another
  input may not last;
* the unit says ``Reconfig`` by itself when its picture settings change under it;
* the user presets act on the selected input, and cannot be cleared over serial;
* the EDID can be read but a write gets no answer, so it is read-only here.
"""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from .in1508 import (
    SELECT_TIMEOUT,
    Extron1508Client,
    Extron1508CommandError,
)
from .protocol import ExtronError, ExtronLink, ExtronTimeoutError

_LOGGER = logging.getLogger(__name__)

ESC = "\x1b"
PART_PREFIX = "60-1253"
INPUTS = 3
FORMATS = 4
PRESETS = 3
UNASSIGNED = "[unassigned]"

ERROR_TEXT = {
    10: "invalid command",
    11: "invalid preset",
    13: "value out of range",
    14: "not valid for this configuration",
    17: "not valid for the signal type on this input",
    22: "unit busy",
    25: "device not present",
    27: "not available without a signal",
}

INPUT_NAMES = {1: "Composite", 2: "RGB or YUV", 3: "HDMI"}
FORMAT_NAMES = {1: "RGB", 2: "YUV", 3: "Composite", 4: "HDMI"}
AUTO_SWITCH = {0: "Off", 1: "Highest input first", 2: "Lowest input first"}
HDMI_FORMATS = {
    0: "Auto",
    1: "DVI",
    2: "HDMI RGB full",
    3: "HDMI RGB limited",
    4: "HDMI 4:4:4 YUV full",
    5: "HDMI 4:4:4 YUV limited",
    6: "HDMI 4:2:2 YUV full",
    7: "HDMI 4:2:2 YUV limited",
}
SWITCH_EFFECTS = {0: "Cut", 1: "Fade through black"}
TEST_PATTERNS = {
    0: "Off",
    1: "Crop",
    2: "Alternating pixels",
    3: "Crosshatch",
    4: "Colour bars",
    5: "Grayscale",
    6: "Blue",
    7: "Audio test",
}
SCREEN_SAVER_MODES = {1: "Black", 2: "Blue"}
PANEL_LOCK = {0: "Off", 1: "Complete lockout", 2: "Input selection only"}
HDCP_MODES = {
    0: "Follow input",
    1: "Always encrypt",
    2: "Follow input with continuous DVI trials",
    3: "Always encrypt with continuous DVI trials",
}
AUDIO_TYPES = {
    0: "None",
    1: "Analogue 1",
    2: "Analogue 2",
    3: "Analogue 3",
    4: "LPCM 2-channel",
    5: "Multi-channel",
    6: "LPCM 2-channel (auto)",
    7: "Multi-channel (auto)",
}
ANALOGUE_AUDIO_TYPES = {code: label for code, label in AUDIO_TYPES.items() if code <= 3}
ASPECTS = {1: "Fill", 2: "Follow"}
OVERSCAN = {0: "0%", 1: "2.5%", 2: "5%"}
INPUT_FORMATS = {1: "RGB", 2: "YUV", 3: "Composite", 4: "HDMI"}
STANDARDS = {0: "No signal", 1: "NTSC", 2: "PAL", 3: "NTSC 4.43", 4: "SECAM"}
HDCP_STATUS = {0: "No device", 1: "HDCP", 2: "No HDCP"}
LOCK_STATUS = {0: "Off", 1: "On, not locked", 2: "Locked"}
SAVER_STATUS = {
    0: "Signal present",
    1: "No signal, timer running",
    2: "No signal, output off",
}
NO_STANDARD = "N/A"

# (name, first code, refresh rates): the manual's table of output resolutions and rates
_RATE_ROWS: tuple[tuple[str, int, tuple[str, ...]], ...] = (
    *(
        (name, first, ("50", "60", "75"))
        for name, first in (
            ("640x480", 10),
            ("800x600", 13),
            ("852x480", 16),
            ("1024x768", 19),
            ("1024x852", 22),
            ("1024x1024", 25),
            ("1280x768", 28),
            ("1280x800", 31),
            ("1280x1024", 34),
            ("1360x765", 37),
            ("1360x768", 40),
            ("1365x768", 43),
            ("1366x768", 46),
            ("1365x1024", 49),
            ("1440x900", 52),
        )
    ),
    ("1400x1050", 55, ("50", "60")),
    ("1600x900", 57, ("50", "60")),
    ("1680x1050", 59, ("50", "60")),
    ("1600x1200", 61, ("50", "60")),
    ("1920x1200", 63, ("50", "60")),
    ("480p", 65, ("59.94", "60")),
    ("576p", 67, ("50",)),
    ("720p", 68, ("25", "29.97", "30", "50", "59.94", "60")),
    ("1080i", 74, ("50", "59.94", "60")),
    ("1080p", 77, ("23.98", "24", "25", "29.97", "30", "50", "59.94", "60")),
    ("2048x1080 (2K)", 85, ("23.98", "24", "25", "29.97", "30", "50", "59.94", "60")),
)
OUTPUT_RATES: dict[int, str] = {
    first + offset: f"{name} {rate} Hz"
    for name, first, rates in _RATE_ROWS
    for offset, rate in enumerate(rates)
}


def esc(command: str) -> str:
    """Return a command in the form the unit takes: Escape in front, carriage return after."""
    return f"{ESC}{command}\r"


class Dsc301CommandError(Extron1508CommandError):
    """The unit answered with an error code (worded for the DSC 301 HD)."""

    def __init__(self, code: int) -> None:
        """Remember the code."""
        super().__init__(code)
        self.args = (f"Unit reported E{code:02d} ({ERROR_TEXT.get(code, 'error')})",)


@dataclass(frozen=True)
class Setting:
    """One setting: how to read it, how to change it and what the unit says back.

    ``read`` and ``write`` are templates (``{x}`` is the input or format number, ``{v}`` the
    value); ``ack`` is a pattern for the unit's answer to a change.
    """

    key: str
    read: str
    write: str
    ack: str
    scope: str = ""  # "", "input" (1 to 3), "format" (1 to 4) or "hdmi" (inputs 2 and 3: EDID only)
    plain: bool = False  # sent as it is, with no Escape and no carriage return
    low: int = 0
    high: int = 1
    form: str = "{v}"  # how a value is written on the wire
    timeout: float | None = None
    reread: bool = False  # the unit may change other settings with this one: read everything again

    def numbers(self) -> tuple[int | None, ...]:
        """Return the input or format numbers the setting exists for."""
        if self.scope == "input":
            return tuple(range(1, INPUTS + 1))
        if self.scope == "format":
            return tuple(range(1, FORMATS + 1))
        if self.scope == "hdmi":
            return (2, 3)
        return (None,)

    def state_key(self, x: int | None) -> str:
        """Return the name the value is kept under."""
        return self.key if x is None else f"{self.key}{x}"

    def wire(self, template: str, x: int | None = None, value: int | None = None) -> str:
        """Build the command for a read or a change."""
        if value is None:
            shown = ""
        elif self.key == "gain" and value == 0:
            shown = "0"  # the unit takes a plain zero, and no sign
        else:
            shown = self.form.format(v=value)
        text = template.format(x=x, v=shown)
        return text if self.plain else esc(text)

    def acknowledgement(self, x: int | None, value: int) -> str:
        """Return the pattern the unit's answer to a change should match."""
        shown = self.form.format(v=value)
        return self.ack.format(x=x, v=re.escape(shown))


def _setting(key: str, read: str, write: str, ack: str, **extra: Any) -> Setting:
    return Setting(key, read, write, ack, **extra)


SETTINGS: tuple[Setting, ...] = (
    # --- the whole unit ---
    _setting("input", "!", "{v}!", r"In{v} All", plain=True, low=1, high=3, timeout=SELECT_TIMEOUT, reread=True),
    _setting("auto_switch", "AUSW", "{v}AUSW", "Ausw{v}", high=2, reread=True),
    _setting("rate", "RATE", "{v}RATE", "Rate{v}", low=10, high=92, timeout=SELECT_TIMEOUT, reread=True),
    _setting("hdmi_format", "VTPO", "{v}VTPO", "Vtpo{v}", high=7),
    _setting("effect", "SWEF", "{v}SWEF", "Swef{v}"),
    _setting("test", "TEST", "{v}TEST", "Test{v}", high=7),
    _setting("saver_mode", "MSSAV", "M{v}SSAV", "SsavM{v}", low=1, high=2),
    _setting("saver_timeout", "TSSAV", "T{v}SSAV", r"SsavT\d+", high=501),
    _setting("menu_timeout", "MDUR", "{v}MDUR", r"Mdur\d+", high=501),
    _setting("panel_lock", "X", "{v}X", "Exe{v}", plain=True, high=2),
    _setting("hdcp_mode", "SHDCP", "S{v}HDCP", "HdcpS{v}", high=3),
    _setting("hdcp_notice", "NHDCP", "N{v}HDCP", "HdcpN{v}"),
    _setting("hdcp_input3", "E3HDCP", "E3*{v}HDCP", r"HdcpE3\*{v}"),
    _setting("input_lock", "GLOK", "{v}GLOK", "Glok{v}", reread=True),
    _setting("freeze", "F", "{v}F", "Frz{v}", plain=True),
    _setting("video_mute", "B", "{v}B", "Vmt{v}", plain=True, high=2),
    _setting("audio_mute", "Z", "{v}Z", "Amt{v}", plain=True),
    # --- each input ---
    _setting("audio_type", "I{x}AFMT", "I{x}*{v}AFMT", r"AfmtI{x}\*{v}", scope="input", high=7, reread=True),
    _setting("aspect", "{x}ASPR", "{x}*{v}ASPR", r"Aspr{x}\*{v}", scope="input", low=1, high=2),
    _setting("film", "{x}FILM", "{x}*{v}FILM", r"Film{x}\*{v}", scope="input"),
    _setting("auto_memory", "{x}AMEM", "{x}*{v}AMEM", r"Amem{x}\*{v}", scope="input"),
    _setting("edid", "A{x}EDID", "", "", scope="hdmi"),
    # --- each input format ---
    _setting("overscan", "{x}OSCN", "{x}*{v}OSCN", r"Oscn{x}\*{v}", scope="format", high=2),
    # --- the selected input: picture, size and position ---
    _setting("width", "HSIZ", "{v}HSIZ", r"Hsiz\d\*\d+", high=4400, form="{v:05d}"),
    _setting("height", "VSIZ", "{v}VSIZ", r"Vsiz\d\*\d+", high=4400, form="{v:05d}"),
    _setting("h_position", "HCTR", "{v}HCTR", r"Hctr\d\*[+-]?\d+", low=-2200, high=2200, form="{v:+06d}"),
    _setting("v_position", "VCTR", "{v}VCTR", r"Vctr\d\*[+-]?\d+", low=-2200, high=2200, form="{v:+06d}"),
    _setting("brightness", "BRIT", "{v}BRIT", r"Brit\d\*\d+", high=127, form="{v:03d}"),
    _setting("contrast", "CONT", "{v}CONT", r"Cont\d\*\d+", high=127, form="{v:03d}"),
    _setting("detail", "HDET", "{v}HDET", r"Hdet\d\*\d+", high=127, form="{v:03d}"),
    _setting("colour", "COLR", "{v}COLR", r"Colr\d\*\d+", high=127, form="{v:03d}"),
    _setting("tint", "TINT", "{v}TINT", r"Tint\d\*\d+", high=127, form="{v:03d}"),
    _setting("gain", "G", "{v}G", r"Aud[+-]?\d+", plain=True, low=-18, high=12, form="{v:+d}"),
    # --- the selected input, analogue only (untested: no analogue signal was available) ---
    _setting("phase", "PHAS", "{v}PHAS", r"Phas\d\*\d+", high=63),
    _setting("total_pixels", "TPIX", "{v}TPIX", r"Tpix\d\*\d+", high=4400),
    _setting("h_start", "HSRT", "{v}HSRT", r"Hsrt\d\*\d+", high=4400),
    _setting("v_start", "VSRT", "{v}VSRT", r"Vsrt\d\*\d+", high=4400),
    _setting("active_pixels", "APIX", "{v}APIX", r"Apix\d\*\d+", high=4400),
    _setting("active_lines", "ALIN", "{v}ALIN", r"Alin\d\*\d+", high=4400),
)
BY_KEY = {setting.key: setting for setting in SETTINGS}
# Picture, size and position: the unit has them only for the selected input, and only with a signal.
SELECTED_INPUT_KEYS = frozenset(
    {
        "width", "height", "h_position", "v_position", "brightness", "contrast",
        "detail", "colour", "tint", "gain", "phase", "total_pixels", "h_start",
        "v_start", "active_pixels", "active_lines",
    }
)  # fmt: skip

_DIGITS = r"([+-]?\d+)"
_RE_INFO = re.compile(
    r"^Vid(\d)\s+Typ(\d)\s+Std(\S+)\s+Blk(\d)\s+Hrt(\S+)\s+Vrt(\S+)$"
)
_RE_SIGNALS = re.compile(r"^(\d)\*(\d)\*(\d)$")
_RE_TEMPERATURE = re.compile(r"^(?:Stat20\s*)?(-?\d+)$")
# Lines the unit volunteers: any of them means "look again shortly".
_ANNOUNCE = re.compile(
    r"^(Reconfig|Hplg\S*|In\d All|Frz[01]|Vmt\d|Amt[01]|Exe\d)$"
)
IMAGE_COMMANDS = {"auto_image": "A", "auto_image_fill": "1*A", "auto_image_follow": "2*A"}


def parse_info(line: str) -> dict[str, Any] | None:
    """Parse ``Vid3 Typ4 StdN/A Blk0 Hrt056.3 Vrt050.0`` (the unit's general information)."""
    match = _RE_INFO.match(line.strip())
    if not match:
        return None
    vid, typ, std, blk, hrt, vrt = match.groups()

    def number(text: str) -> float | None:
        try:
            return float(text)
        except ValueError:
            return None

    return {
        "input": int(vid),
        "format": int(typ),
        "standard": int(std) if std.isdigit() else None,
        "mute": int(blk),
        "h_frequency": number(hrt),
        "v_frequency": number(vrt),
    }


def is_dsc301_info(line: str) -> bool:
    """Whether the unit's answer to ``I`` is the DSC 301 HD's."""
    return _RE_INFO.match(line.strip()) is not None


async def async_describe_dsc301(link: ExtronLink) -> dict[str, Any] | None:
    """Describe a DSC 301 HD on this connection (it has just answered ``I``), or None if it is not one."""
    info: dict[str, Any] = {
        "kind": "dsc301",
        "product": "DSC 301 HD",
        "inputs": INPUTS,
        "outputs": 1,
    }
    for wire, key in (("N", "part_number"), ("Q", "firmware")):
        await link.write(wire)
        reply = await link.read_line(3)
        if reply is None:
            raise ExtronTimeoutError("No answer from the unit")
        info[key] = reply.strip()
    if not str(info["part_number"]).startswith(PART_PREFIX):
        return None
    return info


@dataclass
class UserPreset:
    """What one of the selected input's user presets holds."""

    saved: bool
    name: str


# What a user preset stores that can be read back: picture, size and position (the unit has these
# only for the selected input and only while it has a signal).
SCAN_KEYS = (
    "contrast", "brightness", "detail", "colour", "tint",
    "h_position", "v_position", "width", "height",
)  # fmt: skip
# The ones that are put back after the scan (colour and tint read E17 on HDMI and are not written).
RESTORE_KEYS = ("contrast", "brightness", "detail", "h_position", "v_position", "width", "height")
SCAN_RECALL_SECONDS = 2.0  # the unit needs a moment to settle after a recall


@dataclass
class ScannedPreset:
    """One user preset of one input as read by "Refresh user presets"."""

    name: str
    saved: bool
    values: dict[str, int] | None = None  # None: not readable (no signal on that input)
    note: str = ""


@dataclass
class UserPresetScan:
    """Every input's user presets, in one place."""

    time: datetime | None = None
    inputs: dict[int, dict[int, ScannedPreset]] = field(default_factory=dict)


class Extron301Client(Extron1508Client):
    """Keeps a DSC 301 HD's state up to date and carries out changes."""

    PRODUCT = "DSC 301 HD"
    _error_class = Dsc301CommandError
    _announce = _ANNOUNCE

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        """Initialise (nothing connects until async_start)."""
        super().__init__(*args, **kwargs)
        self.data: dict[str, int | None] = {}
        self.info_reading: dict[str, Any] = {}
        self.signals: dict[int, bool] = {}
        self.temperature: int | None = None
        self.hdcp_status: dict[str, int | None] = {}
        self.input_lock_status: int | None = None
        self.saver_status: int | None = None
        self.presets: dict[int, UserPreset] = {}
        self.scan = UserPresetScan()
        self.scanning = False
        self._scan_task: asyncio.Task | None = None

    # -- what the entities ask --------------------------------------------------

    @property
    def selected_input(self) -> int | None:
        """The input the unit is showing."""
        return self.data.get("input")

    @property
    def selected_has_signal(self) -> bool:
        """Whether the selected input has a signal (its picture settings exist only then)."""
        return bool(self.signals.get(self.selected_input or 0))

    def value(self, key: str, x: int | None = None) -> int | None:
        """Return the last value read or set."""
        return self.data.get(BY_KEY[key].state_key(x))

    def diagnostic_state(self) -> dict[str, Any]:
        """Everything worth having in a diagnostics download."""
        return {
            "values": dict(sorted(self.data.items())),
            "signals": {str(n): s for n, s in sorted(self.signals.items())},
            "information": dict(self.info_reading),
            "temperature": self.temperature,
            "hdcp_status": dict(self.hdcp_status),
            "input_lock_status": self.input_lock_status,
            "screen_saver_status": self.saver_status,
            "presets": {str(n): p.saved for n, p in sorted(self.presets.items())},
            "left_out_reads": sorted(
                wire.replace(ESC, "Esc ").strip()
                for wire, strikes in self._strikes.items()
                if strikes >= 2
            ),
        }

    # -- changes ---------------------------------------------------------------------

    def _check_writable(self) -> None:
        super()._check_writable()
        if self.scanning and asyncio.current_task() is not self._scan_task:
            raise ValueError(
                "The user presets are being read: wait until that has finished (about a minute)"
            )

    def _settle(self) -> None:
        """Read the state again after the unit goes quiet (not in the middle of a scan)."""
        if not self.scanning:
            super()._settle()

    async def async_set(self, key: str, value: int, x: int | None = None) -> None:
        """Change one setting (``x`` is the input or format it belongs to)."""
        self._check_writable()
        setting = BY_KEY[key]
        if not setting.write:
            raise ValueError("The unit does not let this setting be changed")
        if not setting.low <= value <= setting.high:
            raise ValueError(
                f"{key.replace('_', ' ').capitalize()} must be {setting.low} to {setting.high}"
            )
        if key == "audio_type" and x in (1, 2) and value > 3:
            raise ValueError("The analogue inputs take only the analogue audio types")
        await self._request(
            setting.wire(setting.write, x, value),
            setting.acknowledgement(x, value),
            setting.timeout,
        )
        self.data[setting.state_key(x)] = value
        self._notify()
        if setting.reread:
            await self._read_state()

    async def async_press_image(self, key: str) -> None:
        """Run an Auto-Image on the selected input (untested: it needs an analogue signal)."""
        self._check_writable()
        await self._request(IMAGE_COMMANDS[key], r"Img[12]?", SELECT_TIMEOUT)
        await self._read_state()

    async def async_recall_preset(self, preset: int) -> None:
        """Recall a user preset of the selected input."""
        self._check_writable()
        self._check_preset(preset)
        await self._request(f"1*{preset}.", rf"1Rpr{preset}", SELECT_TIMEOUT)
        await self._read_state()

    async def async_save_preset(self, preset: int) -> None:
        """Save the selected input's settings into one of its user presets."""
        self._check_writable()
        self._check_preset(preset)
        await self._request(f"1*{preset},", rf"1Spr{preset}", SELECT_TIMEOUT)
        await self._read_state()

    @staticmethod
    def _check_preset(preset: int) -> None:
        if not 1 <= preset <= PRESETS:
            raise ValueError(f"The unit has user presets 1 to {PRESETS}")

    def start_user_preset_scan(self) -> None:
        """Start the scan in the background (it takes about a minute) and lock the other controls at once."""
        self._check_writable()
        if self.scanning:
            raise ValueError("The user presets are already being read")
        self.scanning = True
        self._notify()
        task = asyncio.create_task(self._scan_in_background())
        self._background.add(task)
        task.add_done_callback(self._background.discard)

    async def _scan_in_background(self) -> None:
        try:
            await self.async_refresh_user_presets(_started=True)
        except (ExtronError, ValueError) as err:
            _LOGGER.warning("Reading the DSC 301 HD user presets failed: %s", err)
            self._record_error(f"Reading the user presets failed: {err}")

    async def async_refresh_user_presets(self, *, _started: bool = False) -> None:
        """Read what every input's user presets hold, then put everything back.

        The unit shows a user preset's settings only by recalling it on its own input, so the scan
        switches Auto switch off, selects each input in turn, recalls each assigned preset where
        that input has a signal, reads the picture, size and position, and finally puts back the
        selected input, its live picture, size and position, and Auto switch. An input without a
        signal gives only the preset names. Nothing is saved and nothing is cleared.
        """
        if not _started:
            self._check_writable()
            if self.scanning:
                raise ValueError("The user presets are already being read")
            self.scanning = True
        self._scan_task = asyncio.current_task()
        self._notify()
        original_input = self.selected_input
        original_auto = self.value("auto_switch")
        original: dict[str, int | None] = {}
        had_signal = False
        try:
            await self._read_state()
            original_input = self.selected_input
            original_auto = self.value("auto_switch")
            had_signal = self.selected_has_signal
            original = {key: self.value(key) for key in RESTORE_KEYS}
            if original_input not in (1, 2, 3):
                raise ExtronError("The selected input could not be read, so the presets were not read")
            if original_auto:
                await self.async_set("auto_switch", 0)
            result = UserPresetScan(inputs={})
            for number in range(1, INPUTS + 1):
                result.inputs[number] = await self._scan_input(number)
            result.time = datetime.now(UTC)
            self.scan = result
        finally:
            await self._restore_after_scan(original_input, original_auto, original, had_signal)
            self.scanning = False
            self._scan_task = None
            self._notify()

    async def _scan_input(self, number: int) -> dict[int, ScannedPreset]:
        """Select an input and read its user presets."""
        found: dict[int, ScannedPreset] = {}
        await self._request(f"{number}!", rf"In{number} All", SELECT_TIMEOUT)
        selected = await self._read_number("!", re.compile(rf"^{_DIGITS}$"))
        if selected != number:
            for preset in range(1, PRESETS + 1):
                found[preset] = ScannedPreset("", False, None, "the input could not be selected")
            return found
        width = await self._read_number(esc("HSIZ"), re.compile(rf"^{_DIGITS}$"))
        has_signal = bool(width)
        for preset in range(1, PRESETS + 1):
            name = await self._read_text(esc(f"1*{preset}PNAM"), r".+")
            if name is None or name == UNASSIGNED:
                found[preset] = ScannedPreset("", False)
                continue
            if not has_signal:
                found[preset] = ScannedPreset(
                    name, True, None, "no signal on this input, so its settings cannot be read"
                )
                continue
            await self._request(f"1*{preset}.", rf"1Rpr{preset}", SELECT_TIMEOUT)
            await asyncio.sleep(SCAN_RECALL_SECONDS)
            values: dict[str, int] = {}
            for key in SCAN_KEYS:
                read = await self._read_number(
                    BY_KEY[key].wire(BY_KEY[key].read), re.compile(rf"^{_DIGITS}$")
                )
                if read is not None:
                    values[key] = read
            found[preset] = ScannedPreset(name, True, values)
        return found

    async def _restore_after_scan(
        self,
        input_number: int | None,
        auto: int | None,
        original: dict[str, int | None],
        had_signal: bool,
    ) -> None:
        """Put the unit back as it was; a failure here is logged and never hides an earlier error."""
        try:
            if input_number in (1, 2, 3):
                shown = await self._read_number("!", re.compile(rf"^{_DIGITS}$"))
                if shown != input_number:
                    await self._request(f"{input_number}!", rf"In{input_number} All", SELECT_TIMEOUT)
                    await asyncio.sleep(SCAN_RECALL_SECONDS)
            if had_signal:
                await self._read_state()  # what the last recall left on the unit
                for key in RESTORE_KEYS:
                    value = original.get(key)
                    if value is not None and self.value(key) != value:
                        await self.async_set(key, value)
            if auto is not None:
                await self.async_set("auto_switch", auto)
            await self._read_state()
        except (ExtronError, ValueError, OSError) as err:
            _LOGGER.warning("Could not put the DSC 301 HD back after reading its presets: %s", err)
            self._record_error(f"Could not put everything back after reading the presets: {err}")

    # -- reads -------------------------------------------------------------------------

    async def _read_text(self, wire: str, shape: str) -> str | None:
        """Read one line of text; None if the unit does not offer it now."""
        if self._quarantined(wire):
            return None
        try:
            return (await self._request(wire, shape)).strip()
        except Extron1508CommandError:
            return None

    async def _read_state(self) -> None:
        """Read everything the unit holds.

        Reads that went silent while the unit answered nothing else come last, so one deaf read
        cannot hide the evidence that the unit is alive.
        """
        self._heard = False
        steps: list[tuple[str, Callable[[], Awaitable[None]]]] = []

        def add(wire: str, step: Callable[[], Awaitable[None]]) -> None:
            steps.append((wire, step))

        def read_setting(setting: Setting, x: int | None) -> None:
            wire = setting.wire(setting.read, x)
            pattern = re.compile(rf"^{_DIGITS}$")

            async def step() -> None:
                self.data[setting.state_key(x)] = await self._read_number(wire, pattern)

            add(wire, step)

        for setting in SETTINGS:
            if setting.key in SELECTED_INPUT_KEYS:
                continue
            for x in setting.numbers():
                read_setting(setting, x)
        for setting in SETTINGS:
            if setting.key in SELECTED_INPUT_KEYS:
                read_setting(setting, None)

        async def read_info() -> None:
            line = await self._read_text("I", r"Vid\d.*")
            parsed = parse_info(line) if line else None
            if parsed is not None:
                self.info_reading = parsed

        async def read_signals() -> None:
            line = await self._read_text(esc("0LS"), r"\d\*\d\*\d")
            match = _RE_SIGNALS.match(line or "")
            if match:
                self.signals = {n: match.group(n) == "1" for n in (1, 2, 3)}

        async def read_temperature() -> None:
            line = await self._read_text(esc("20STAT"), r"(?:Stat20\s*)?-?\d+")
            match = _RE_TEMPERATURE.match(line or "")
            self.temperature = int(match.group(1)) if match else None

        def read_status(wire: str, store: Callable[[int | None], None]) -> None:
            async def step() -> None:
                store(await self._read_number(esc(wire), re.compile(r"^(\d)$")))

            add(esc(wire), step)

        add("I", read_info)
        add(esc("0LS"), read_signals)
        add(esc("20STAT"), read_temperature)
        read_status("I3HDCP", lambda v: self.hdcp_status.__setitem__("input", v))
        read_status("O1HDCP", lambda v: self.hdcp_status.__setitem__("output", v))
        read_status("41STAT", lambda v: setattr(self, "input_lock_status", v))
        read_status("SSSAV", lambda v: setattr(self, "saver_status", v))
        for preset in range(1, PRESETS + 1):
            add(esc(f"1*{preset}PNAM"), self._preset_reader(preset))

        steps.sort(key=lambda item: item[0] in self._suspects)
        for _wire, step in steps:
            await step()
        self._notify()

    def _preset_reader(self, preset: int) -> Callable[[], Awaitable[None]]:
        async def step() -> None:
            name = await self._read_text(esc(f"1*{preset}PNAM"), r".+")
            if name is None:
                self.presets.pop(preset, None)
            else:
                self.presets[preset] = UserPreset(name != UNASSIGNED, name)

        return step
