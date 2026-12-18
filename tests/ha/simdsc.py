"""A simulated Extron DSC 301 HD, behaving as the real unit did in the probe runs (firmware 1.02)."""

from __future__ import annotations

import asyncio
import re

PICTURE = ("CONT", "BRIT", "HDET", "COLR", "TINT")
SIZES = ("HSIZ", "VSIZ")
POSITIONS = ("HCTR", "VCTR")
GEOMETRY = ("PHAS", "TPIX", "HSRT", "VSRT", "APIX", "ALIN")
NAMES = {"HSIZ": "Hsiz", "VSIZ": "Vsiz", "HCTR": "Hctr", "VCTR": "Vctr", "CONT": "Cont", "BRIT": "Brit", "HDET": "Hdet", "COLR": "Colr", "TINT": "Tint"}


class SimDsc:
    """Three inputs (only HDMI has a signal), Auto switch, user presets and the output settings."""

    def __init__(self) -> None:
        """Set up the unit as Joel's was."""
        self.input = 3
        self.signals = {1: False, 2: False, 3: True}
        self.silent: set[str] = set()  # commands the unit never answers
        self.odd: dict[str, str] = {}  # commands answered with something unexpected
        self.log: list[str] = []
        self.writers: list[asyncio.StreamWriter] = []
        self.server: asyncio.AbstractServer | None = None
        self.port = 0
        self.picture = {
            n: {"CONT": 64, "BRIT": 64, "HDET": 64, "COLR": 64, "TINT": 64,
                "HCTR": 0, "VCTR": 0, "HSIZ": 1920, "VSIZ": 1080, "GAIN": 0}
            for n in (1, 2, 3)
        }  # fmt: skip
        self.presets: dict[int, dict[int, tuple[str, dict[str, int]] | None]] = {
            n: {1: None, 2: None, 3: None} for n in (1, 2, 3)
        }
        self.presets[3][1] = ("USER PRESET 01", {**self.picture[3], "HSIZ": 2460, "HCTR": -258})
        self.mute = {"B": 0, "Z": 0, "F": 0}
        self.settings: dict[str, int] = {
            "AUSW": 1, "RATE": 82, "VTPO": 0, "SWEF": 1, "TEST": 0, "MSSAV": 2, "TSSAV": 501,
            "MDUR": 60, "X": 0, "SHDCP": 0, "NHDCP": 0, "E3HDCP": 1, "GLOK": 0,
        }  # fmt: skip
        self.afmt = {1: 1, 2: 2, 3: 4}
        self.aspr = {1: 1, 2: 2, 3: 1}
        self.film = {1: 1, 2: 1, 3: 0}
        self.amem = {1: 1, 2: 1, 3: 1}
        self.oscn = {1: 0, 2: 0, 3: 1, 4: 0}
        self.edid = {2: 0, 3: 0}
        self.geometry = dict.fromkeys(GEOMETRY, 0)
        self.announce_on_afmt = False

    # -- the server ---------------------------------------------------------------------------

    async def start(self) -> int:
        """Start listening."""
        self.server = await asyncio.start_server(self.handle, "127.0.0.1", 0)
        self.port = self.server.sockets[0].getsockname()[1]
        return self.port

    async def stop(self) -> None:
        """Stop."""
        for writer in list(self.writers):
            writer.close()
        if self.server:
            self.server.close()
            await self.server.wait_closed()

    def drop_all(self) -> None:
        """Close every connection."""
        for writer in list(self.writers):
            writer.close()

    def say(self, writer: asyncio.StreamWriter, *lines: str) -> None:
        """Send reply lines."""
        for line in lines:
            writer.write((line + "\r\n").encode("latin-1"))

    def announce(self, *lines: str) -> None:
        """Say something to every connection (a change made elsewhere)."""
        for writer in self.writers:
            self.say(writer, *lines)

    async def handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        """Serve one client (the unit sends nothing on connect)."""
        self.writers.append(writer)
        buffer = ""
        try:
            while data := await reader.read(1024):
                buffer += data.decode("latin-1")
                while buffer:
                    if buffer[0] == "\x1b":
                        if "\r" not in buffer:
                            break
                        text, buffer = buffer[1:].split("\r", 1)
                        key = "Esc " + text
                    else:
                        match = re.match(
                            r"\*Q|0Q|[123]!|[012]X|[01][FBZ]|2B|[+-]?\d{1,2}G|1\*\d[.,]|[AQNIGBZFX!]|.",
                            buffer,
                            re.DOTALL,
                        )
                        assert match
                        key = match.group(0)
                        if key[0] in "0123+-*" and len(buffer) < 2 and key != "*Q":
                            break
                        text, buffer = key, buffer[len(key):]
                    self.log.append(key)
                    reply = self.answer(key, text)
                    if reply is not None:
                        self.say(writer, reply)
                        if key == "Esc " + text and text.endswith("AFMT") and self.announce_on_afmt:
                            self.say(writer, "Reconfig")
        except (ConnectionError, OSError):
            pass
        finally:
            if writer in self.writers:
                self.writers.remove(writer)
            writer.close()

    def writes(self) -> list[str]:
        """Return the logged commands that change something."""
        read = re.compile(
            r"(?:[IQN!BZFXG]|\*Q|Esc (?:[A-Z]+|E3HDCP|[IO]\dHDCP|1\*\dPNAM|0LS|20STAT|41STAT"
            r"|[IA]?\d(?:AFMT|ASPR|FILM|AMEM|OSCN|EDID)|IAFMT))"
        )
        return [entry for entry in self.log if not read.fullmatch(entry)]

    # -- helpers --------------------------------------------------------------------------------

    @property
    def values(self) -> dict[str, int]:
        """The selected input's picture values."""
        return self.picture[self.input]

    def fmt(self, key: str, value: int) -> str:
        """Return the form a read gives."""
        if key in POSITIONS:
            return f"{value:+06d}"
        if key in SIZES:
            return f"{value:05d}"
        return f"{value:03d}"

    def change_input(self, number: int) -> None:
        """Do what the unit does by itself when an input is selected (Auto switch overrides it)."""
        auto = self.settings["AUSW"]
        if auto and not (auto == 1 and number == max(n for n, s in self.signals.items() if s)):
            if self.signals[number]:
                self.input = number
            return
        self.input = number

    def front_panel_input(self, number: int) -> None:
        """Another input chosen at the front panel."""
        self.input = number
        self.announce(f"In{number} All", "Reconfig")

    # -- the commands ----------------------------------------------------------------------------

    def answer(self, key: str, text: str) -> str | None:
        """Answer one command (None: silence)."""
        if key in self.silent or text in self.silent:
            return None
        if key in self.odd:
            return self.odd[key]
        if key.startswith("Esc "):
            return self.escape(text)
        return self.plain(text)

    def plain(self, text: str) -> str:
        """Handle the commands that are sent as they are."""
        if text == "I":
            std = "N/A" if self.signals[self.input] else "0"
            return f"Vid{self.input} Typ{ {1: 3, 2: 1, 3: 4}[self.input] } Std{std} Blk{self.mute['B']} Hrt{'056.3' if self.signals[self.input] else '000.0'} Vrt{'050.0' if self.signals[self.input] else '000.0'}"
        if text == "Q":
            return "1.02"
        if text == "*Q":
            return "1.02.0003"
        if text == "N":
            return "60-1253-01"
        if text == "!":
            return str(self.input)
        if m := re.fullmatch(r"([123])!", text):
            self.change_input(int(m.group(1)))
            return f"In{m.group(1)} All"
        if m := re.fullmatch(r"([012])([BFZ])", text):
            self.mute[m.group(2)] = int(m.group(1))
            return {"B": "Vmt", "F": "Frz", "Z": "Amt"}[m.group(2)] + m.group(1)
        if text in self.mute:
            return str(self.mute[text])
        if m := re.fullmatch(r"([012])X", text):
            self.settings["X"] = int(m.group(1))
            return f"Exe{m.group(1)}"
        if text == "X":
            return str(self.settings["X"])
        if text == "G":
            if self.input == 3:
                return "E17"
            gain = self.values["GAIN"]
            return f"{gain:+03d}" if gain else "00"
        if m := re.fullmatch(r"([+-]?\d{1,2})G", text):
            if self.input == 3:
                return "E17"
            gain = int(m.group(1))
            if not -18 <= gain <= 12:
                return "E13"
            self.values["GAIN"] = gain
            return f"Aud{gain:+03d}" if gain else "Aud00"
        if m := re.fullmatch(r"1\*(\d)([.,])", text):
            slot, action = int(m.group(1)), m.group(2)
            if slot not in (1, 2, 3):
                return "E13"
            if action == ",":
                self.presets[self.input][slot] = (f"User Preset {slot:02d}", dict(self.values))
                return f"1Spr{slot}"
            saved = self.presets[self.input][slot]
            if saved is None:
                return "E11"
            self.values.update(saved[1])
            return f"1Rpr{slot}"
        if m := re.fullmatch(r"([12]\*)?A", text):
            return "Img" + (m.group(1) or "")[:1]
        return "E10"

    def escape(self, text: str) -> str:
        """Handle the commands that start with Escape (and end with a carriage return)."""
        v = self.values
        s = self.settings
        if m := re.fullmatch(r"([+-]?\d+)(CONT|BRIT|HDET|COLR|TINT|HSIZ|VSIZ|HCTR|VCTR)", text):
            number, name = int(m.group(1)), m.group(2)
            if name in ("COLR", "TINT") and self.input == 3:
                return "E17"
            if not self.signals[self.input]:
                return "E27"
            high = {"HSIZ": 4400, "VSIZ": 4400, "HCTR": 2200, "VCTR": 2200}.get(name, 127)
            if abs(number) > high or (number < 0 and name not in POSITIONS):
                return "E13"
            v[name] = number
            return f"{NAMES[name]}{self.input}*{self.fmt(name, number)}"
        if m := re.fullmatch(r"(CONT|BRIT|HDET|COLR|TINT|HSIZ|VSIZ|HCTR|VCTR)", text):
            name = m.group(1)
            if name in ("COLR", "TINT") and self.input == 3:
                return "E17"
            if not self.signals[self.input]:
                return self.fmt(name, 0) if name in ("CONT", "BRIT", "HDET", "HSIZ", "VSIZ") else "E27"
            return self.fmt(name, v[name])
        if m := re.fullmatch(r"(PHAS|TPIX|HSRT|VSRT|APIX|ALIN)", text):
            return "E27" if not self.signals[self.input] else str(self.geometry[m.group(1)])
        if m := re.fullmatch(r"(\d+)(PHAS|TPIX|HSRT|VSRT|APIX|ALIN)", text):
            if not self.signals[self.input]:
                return "E27"
            self.geometry[m.group(2)] = int(m.group(1))
            return f"{m.group(2).title()}{self.input}*{int(m.group(1))}"
        if text == "0LS":
            return "*".join("1" if self.signals[n] else "0" for n in (1, 2, 3))
        if text == "20STAT":
            return "32"
        if text == "41STAT":
            return "0"
        if text == "SSSAV":
            return "0"
        if m := re.fullmatch(r"[IO]\dHDCP", text):
            return "1" if self.signals[3] else "0"
        if m := re.fullmatch(r"1\*(\d)PNAM", text):
            saved = self.presets[self.input][int(m.group(1))]
            return saved[0] if saved else "[unassigned]"
        # settings that are one number
        table = (
            ("AUSW", r"AUSW", r"([012])AUSW", "Ausw"),
            ("VTPO", r"VTPO", r"([0-7])VTPO", "Vtpo"),
            ("SWEF", r"SWEF", r"([01])SWEF", "Swef"),
            ("TEST", r"TEST", r"([0-7])TEST", "Test"),
            ("MSSAV", r"MSSAV", r"M([12])SSAV", "SsavM"),
            ("TSSAV", r"TSSAV", r"T(\d+)SSAV", "SsavT"),
            ("MDUR", r"MDUR", r"(\d+)MDUR", "Mdur"),
            ("SHDCP", r"SHDCP", r"S([0-3])HDCP", "HdcpS"),
            ("NHDCP", r"NHDCP", r"N([01])HDCP", "HdcpN"),
            ("GLOK", r"GLOK", r"([01])GLOK", "Glok"),
        )
        for name, read, write, tag in table:
            if text == read:
                return f"{s[name]:03d}" if name in ("TSSAV", "MDUR") else str(s[name])
            if m := re.fullmatch(write, text):
                number = int(m.group(1))
                if name in ("TSSAV", "MDUR") and number > 501:
                    return "E13"
                s[name] = number
                return f"{tag}{number}"
        if text == "RATE":
            return str(s["RATE"])
        if m := re.fullmatch(r"(\d\d)RATE", text):
            code = int(m.group(1))
            if not 10 <= code <= 92:
                return "E13"
            s["RATE"] = code
            return f"Rate{code}"
        if text == "E3HDCP":
            return str(s["E3HDCP"])
        if m := re.fullmatch(r"E3\*([01])HDCP", text):
            s["E3HDCP"] = int(m.group(1))
            return f"HdcpE3*{m.group(1)}"
        if m := re.fullmatch(r"I(\d)AFMT", text):
            return str(self.afmt[int(m.group(1))])
        if m := re.fullmatch(r"I(\d)\*(\d)AFMT", text):
            number, value = int(m.group(1)), int(m.group(2))
            if number < 3 and value > 3:
                return "E14"
            self.afmt[number] = value
            return f"AfmtI{number}*{value}"
        for name, store, high in (("ASPR", self.aspr, 2), ("FILM", self.film, 1), ("AMEM", self.amem, 1)):
            if m := re.fullmatch(rf"(\d){name}", text):
                return str(store[int(m.group(1))])
            if m := re.fullmatch(rf"(\d)\*(\d){name}", text):
                if int(m.group(2)) > high:
                    return "E13"
                store[int(m.group(1))] = int(m.group(2))
                return f"{name.title()}{m.group(1)}*{m.group(2)}"
        if m := re.fullmatch(r"(\d)OSCN", text):
            return str(self.oscn[int(m.group(1))])
        if m := re.fullmatch(r"(\d)\*(\d)OSCN", text):
            self.oscn[int(m.group(1))] = int(m.group(2))
            return f"Oscn{m.group(1)}*{m.group(2)}"
        if m := re.fullmatch(r"A(\d)EDID", text):
            return f"{self.edid[int(m.group(1))]:02d}"
        return "E10"
