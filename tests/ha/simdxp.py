"""A simulated Extron DXP 88 HDMI, behaving as the real unit did in the probe runs."""

from __future__ import annotations

import asyncio
import re

ESC = "\x1b"
BANNER = (
    "\r\n(c) Copyright 2014, Extron Electronics, DXP DVI-HDMI, V1.20, 60-882-01\r\n"
    "Tue, 08 Dec 2026 19:10:00\r\n"
)
SIZE = 8


def make_edid(name: str = "Test TV", width: int = 1920, height: int = 1080) -> bytes:
    """Build a valid 256-byte EDID (a base block with a name and one detailed mode, and a CTA extension)."""
    base = bytearray(128)
    base[0:8] = bytes([0, 255, 255, 255, 255, 255, 255, 0])
    base[8:10] = bytes([0x1E, 0x6D])
    detail = bytearray(18)
    detail[0:2] = (14850).to_bytes(2, "little")
    h_blank, v_blank = 280, 45
    detail[2] = width & 0xFF
    detail[3] = h_blank & 0xFF
    detail[4] = ((width >> 8) << 4) | (h_blank >> 8)
    detail[5] = height & 0xFF
    detail[6] = v_blank & 0xFF
    detail[7] = ((height >> 8) << 4) | (v_blank >> 8)
    base[54:72] = detail
    base[72:90] = bytes([0, 0, 0, 0xFC, 0]) + (name.encode("ascii")[:12] + b"\n").ljust(13, b" ")
    base[126] = 1
    base[127] = (-sum(base[:127])) % 256
    extension = bytearray(128)
    video = bytes([0x90, 31, 4, 19, 32])
    audio = bytes([0x09, 0x07, 0x07])
    blocks = bytes([(2 << 5) | len(video)]) + video + bytes([(1 << 5) | len(audio)]) + audio
    extension[0] = 0x02
    extension[1] = 0x03
    extension[2] = 4 + len(blocks)
    extension[4 : 4 + len(blocks)] = blocks
    extension[127] = (-sum(extension[:127])) % 256
    return bytes(base + extension)


class Conn:
    """One client connection."""

    def __init__(self, writer: asyncio.StreamWriter) -> None:
        """Set up."""
        self.writer = writer
        self.verbose = 0
        self.buffer = ""
        self.pending_slot: int | None = None


class DxpSim:
    """Ties, mutes, lock, presets, names, EDID files, HDCP authorisation and the source and display flags."""

    def __init__(self) -> None:
        """Set up the state of a unit that has just been switched on."""
        self.log: list[str] = []
        self.conns: list[Conn] = []
        self.server: asyncio.AbstractServer | None = None
        self.port = 0
        self.banner = True
        self.signal = [3, 0, 0, 0, 0, 0, 0, 0]
        self.in_hdcp = [1, 0, 0, 0, 0, 0, 0, 0]
        self.out_hdcp = [1, 1, 2, 0, 0, 0, 0, 0]  # live, live, connected but not live, nothing
        self.temp = 73.4
        self.display = {o: make_edid(f"Display {o}", 1920, 1080) for o in range(1, SIZE + 1)}
        self.factory = {n: make_edid(f"Factory {n}", 1280, 720) for n in range(9, 37)}
        self.factory[32] = make_edid("Default", 1920, 1080)
        self.video = {o: o if o <= 4 else 0 for o in range(1, SIZE + 1)}
        self.audio = dict(self.video)
        self.vmute = dict.fromkeys(range(1, SIZE + 1), False)
        self.amute = dict.fromkeys(range(1, SIZE + 1), False)
        self.lock = 2
        self.presets: dict[int, tuple[dict[int, int], dict[int, int]]] = {}
        self.reset_memory()

    def reset_memory(self) -> None:
        """Reset what a power cut loses: the EDID choices, slots and HDCP authorisation go back to the factory state."""
        self.edid_file = dict.fromkeys(range(1, SIZE + 1), 32)
        self.hdcp_auth = dict.fromkeys(range(1, SIZE + 1), True)
        self.slots = dict.fromkeys(range(37, 41), self.factory[32])

    # -- test controls -------------------------------------------------------------------------

    async def start(self) -> int:
        """Start."""
        self.server = await asyncio.start_server(self.handle, "127.0.0.1", self.port)
        self.port = self.server.sockets[0].getsockname()[1]
        return self.port

    async def stop(self) -> None:
        """Stop."""
        for conn in list(self.conns):
            conn.writer.close()
        if self.server:
            self.server.close()
            await self.server.wait_closed()
            self.server = None

    def drop_all(self) -> None:
        """Close every connection."""
        for conn in list(self.conns):
            conn.writer.close()

    def power_cut(self) -> None:
        """Lose what had not reached permanent memory, and drop every connection."""
        self.reset_memory()
        self.temp = 0.0
        self.drop_all()

    def panel_tie(self, output: int, source: int) -> None:
        """Make a front-panel tie: the DXP tells verbose 1 and 3 connections with a bare Qik."""
        self.video[output] = self.audio[output] = source
        self.event("Qik")

    def writes(self) -> list[str]:
        """Return the commands that changed something."""
        return [c for c in self.log if re.search(r"EDID|HDCP|\*[!%$&]|\*[01][BZ]|[.,]$", c) and not re.fullmatch(r"ESC[AE]\dEDID|ESCE\dHDCP|ESCE\d+EDID", c)]

    # -- I/O ---------------------------------------------------------------------------------------

    def event(self, text: str, source: Conn | None = None) -> None:
        """Tell the connections that asked for announcements (verbose 1 or 3)."""
        for conn in self.conns:
            if conn is not source and conn.verbose in (1, 3):
                conn.writer.write((text + "\r\n").encode("latin-1"))

    async def handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        """Serve one client."""
        conn = Conn(writer)
        self.conns.append(conn)
        if self.banner:
            writer.write(BANNER.encode())
        try:
            while True:
                data = await reader.read(1024)
                if not data:
                    break
                conn.buffer += data.decode("latin-1")
                self.process(conn)
        except (ConnectionError, OSError):
            pass
        finally:
            if conn in self.conns:
                self.conns.remove(conn)
            writer.close()

    def send(self, conn: Conn, text: str) -> None:
        """Send one reply line."""
        conn.writer.write((text + "\r\n").encode("latin-1"))

    def process(self, conn: Conn) -> None:
        """Parse as many complete commands as the buffer holds."""
        while conn.buffer:
            if conn.pending_slot is not None:
                if len(conn.buffer) < 256:
                    return
                data, conn.buffer = conn.buffer[:256], conn.buffer[256:]
                self.slots[conn.pending_slot] = data.encode("latin-1")
                self.log.append(f"WRITE{conn.pending_slot}")
                self.send(conn, f"EdidI{conn.pending_slot}")
                self.event(f"EdidI{conn.pending_slot}", conn)
                conn.pending_slot = None
                continue
            if conn.buffer[0] == ESC:
                if "\r" not in conn.buffer:
                    return
                body, conn.buffer = conn.buffer[1:].split("\r", 1)
                self.log.append("ESC" + body)
                self.esc(conn, body)
                continue
            match = re.match(
                r"0LS|0Q|(?:\d+\*\d+[!%$&])+|\d+\*[!%$&]|[01]\*[BZ]|\d+\*[01][BZ]|\d+[,.]|\dX|[QNISX]",
                conn.buffer,
            )
            if not match:
                conn.buffer = conn.buffer[1:]
                continue
            text, conn.buffer = match.group(0), conn.buffer[match.end() :]
            self.log.append(text)
            self.plain(conn, text)

    # -- plain commands -----------------------------------------------------------------------

    def tie_line(self, o: int, i: int, kind: str) -> str:
        """Apply one tie and return the reply."""
        if kind in "!%&":
            self.video[o] = i
        if kind in "!$":
            self.audio[o] = i
        return f"Out{o} In{i} {({'!': 'All', '%': 'Vid', '&': 'RGB', '$': 'Aud'})[kind]}"

    def ties(self, table: dict[int, int], tag: str) -> str:
        """Build a tie list."""
        return " ".join(str(table[o]) for o in range(1, SIZE + 1)) + " - - - - - - - -" + tag

    def plain(self, conn: Conn, text: str) -> None:
        """Handle a plain (no-escape) command."""
        if text == "0LS":
            self.send(conn, "".join(str(v) for v in self.signal))
        elif text == "0Q":
            self.send(conn, "3.16-1.18(1.81-DXP Series)-1.20*(1.82-DXP Series)")
        elif text == "Q":
            self.send(conn, "1.20")
        elif text == "N":
            self.send(conn, "60-882-01")
        elif text == "I":
            self.send(conn, "V08X08 A08X08")
        elif text == "X":
            self.send(conn, str(self.lock))
        elif text == "S":
            self.send(conn, f"3.31 4.90 {self.temp:07.2f} 03120 1")
        elif m := re.fullmatch(r"(\d)X", text):
            self.lock = int(m.group(1))
            self.send(conn, f"Exe{self.lock}")
        elif m := re.fullmatch(r"([01])\*([BZ])", text):
            table = self.vmute if m.group(2) == "B" else self.amute
            for o in table:
                table[o] = m.group(1) == "1"
            self.send(conn, ("Vmt" if m.group(2) == "B" else "Amt") + m.group(1))
        elif m := re.fullmatch(r"(\d+)\*([01])([BZ])", text):
            table = self.vmute if m.group(3) == "B" else self.amute
            table[int(m.group(1))] = m.group(2) == "1"
            self.send(conn, f"{'Vmt' if m.group(3) == 'B' else 'Amt'} {m.group(1)}*{m.group(2)}")
        elif m := re.fullmatch(r"(\d)\*([!%$&])", text):
            for o in range(1, SIZE + 1):
                self.tie_line(o, int(m.group(1)), m.group(2))
            self.send(conn, f"In{m.group(1)} All")
            self.event(f"In{m.group(1)} All", conn)
        elif re.fullmatch(r"(?:\d+\*\d+[!%$&])+", text):
            reply = ""
            for i, o, kind in re.findall(r"(\d+)\*(\d+)([!%$&])", text):
                reply = self.tie_line(int(o), int(i), kind)
            self.send(conn, reply)
            self.event(reply, conn)
        elif m := re.fullmatch(r"(\d+),", text):
            self.presets[int(m.group(1))] = (dict(self.video), dict(self.audio))
            self.send(conn, f"Spr{int(m.group(1)):02d}")
        elif m := re.fullmatch(r"(\d+)\.", text):
            if int(m.group(1)) not in self.presets:
                self.send(conn, "E11")
                return
            self.video, self.audio = (dict(t) for t in self.presets[int(m.group(1))])
            self.send(conn, f"Rpr{int(m.group(1)):02d}")
            self.event("Qik")
        else:
            self.send(conn, "E10")

    # -- escape commands -----------------------------------------------------------------------

    def esc(self, conn: Conn, body: str) -> None:
        """Handle one escape command."""
        send = lambda text: self.send(conn, text)
        info = {
            "CN": "DXP-DVI-HDMI-0B-E4-EE",
            "CI": "192.168.0.253",
            "CS": "255.255.0.0",
            "CG": "192.168.0.1",
            "CH": "00-05-A6-0B-E4-EE",
            "DH": "0",
            "CC": "002",
            "CT": "Tue, 08 Dec 2026 19:10:00",
            "CZ": "+00:00",
            "CX": "2",
            "0TC": "00030",
            "01CP": "9600,N,8,1",
        }
        if body in info:
            send(info[body])
        elif body == "DF":
            conn.writer.write(b"6094848 Bytes Left\r\n\r\n")
        elif body == "CV":
            send(str(conn.verbose))
        elif m := re.fullmatch(r"([0-3])CV", body):
            conn.verbose = int(m.group(1))
            send(f"Vrb{m.group(1)}")
        elif m := re.fullmatch(r"0\*1\*([12])VC", body):
            send(self.ties(self.video if m.group(1) == "1" else self.audio, " Vid" if m.group(1) == "1" else " Aud"))
        elif re.fullmatch(r"\d+\*1\*[12]VC", body):
            send("E11")
        elif body == "VM":
            send("".join(str(int(self.vmute[o]) + 2 * int(self.amute[o])) for o in range(1, SIZE + 1)))
        elif body in ("I", "O"):
            send("0 0 0 0 0 0 0 0")
        elif m := re.fullmatch(r"(\d+)N([IO])", body):
            send(("Input #" if m.group(2) == "I" else "Output #") + m.group(1))
        elif m := re.fullmatch(r"E([1-8])HDCP", body):
            send(str(int(self.hdcp_auth[int(m.group(1))])))
        elif m := re.fullmatch(r"E([1-8])\*([01])HDCP", body):
            self.hdcp_auth[int(m.group(1))] = m.group(2) == "1"
            send(f"HdcpE{m.group(1)}*{m.group(2)}")
            self.event(f"HdcpE{m.group(1)}*{m.group(2)}", conn)
        elif body == "I*HDCP":
            send(" ".join(str(v) for v in self.in_hdcp))
        elif body == "O*HDCP":
            send(" ".join(str(v) for v in self.out_hdcp))
        elif m := re.fullmatch(r"A([1-8])EDID", body):
            send(f"{self.edid_file[int(m.group(1))]:02d}")
        elif m := re.fullmatch(r"A([1-8])\*(\d+)EDID", body):
            n = int(m.group(2))
            if not 1 <= n <= 40:
                send("E13")
                return
            self.edid_file[int(m.group(1))] = n
            send(f"EdidA{m.group(1)}*{n:02d}")
            self.event(f"EdidA{m.group(1)}*{n:02d}", conn)
        elif m := re.fullmatch(r"E(\d+)EDID", body):
            n = int(m.group(1))
            if not 1 <= n <= 40:
                send("E13")
                return
            conn.writer.write(self.edid(n) + b"\r\n")
        elif m := re.fullmatch(r"I(\d+)EDID", body):
            if int(m.group(1)) in self.slots:
                conn.pending_slot = int(m.group(1))
            else:
                send("E13")
        else:
            send("E10")

    def edid(self, n: int) -> bytes:
        """Return the 256 bytes of an EDID file."""
        if n <= SIZE:
            return self.display[n]
        if n >= 37:
            return self.slots[n]
        return self.factory[n]
