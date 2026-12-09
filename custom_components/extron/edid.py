"""EDID helpers: checking, decoding and text conversion.

An EDID is the small block of data a display (or an input) uses to tell a source what it can show.
This integration only handles 256-byte EDIDs (a base block plus one extension block), which is what
the DXP holds in each of its EDID files. This module has no Home Assistant imports so it can be
tested alone.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

EDID_SIZE = 256
BLOCK_SIZE = 128
HEADER = bytes([0x00, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0x00])
MAX_FILE_BYTES = 4096  # largest file or pasted text that will be considered
_HEX_TOKEN = re.compile(r"(?<![0-9A-Fa-f])[0-9A-Fa-f]{2}(?![0-9A-Fa-f])")


class EdidError(ValueError):
    """The EDID is not usable."""


@dataclass(frozen=True)
class EdidInfo:
    """What can be read from an EDID."""

    monitor_name: str | None
    manufacturer: str | None
    resolution: str | None  # the preferred mode, for example "1920x1080"
    refresh: float | None  # Hz of the preferred mode
    blocks: int

    @property
    def summary(self) -> str:
        """A short description such as ``Yamaha 1920x1080 @ 60 Hz``."""
        parts = [self.monitor_name or self.manufacturer or "Unknown"]
        if self.resolution:
            parts.append(self.resolution + (f" @ {self.refresh:.0f} Hz" if self.refresh else ""))
        return " ".join(parts)


def validate(data: bytes) -> None:
    """Raise EdidError unless this is a 256-byte EDID with the right header and checksums."""
    if len(data) != EDID_SIZE:
        raise EdidError(f"An EDID must be {EDID_SIZE} bytes; this one is {len(data)}")
    if data[: len(HEADER)] != HEADER:
        raise EdidError("The EDID does not start with the standard header")
    if data[126] != 1:
        raise EdidError("The EDID does not say it has exactly one extension block")
    for index in range(EDID_SIZE // BLOCK_SIZE):
        if sum(data[index * BLOCK_SIZE : (index + 1) * BLOCK_SIZE]) % 256:
            raise EdidError(f"Checksum of block {index + 1} is wrong")


def is_blank(data: bytes) -> bool:
    """Say whether this is the all-FF block a unit returns when nothing is there (an output with no display)."""
    return bool(data) and all(byte == 0xFF for byte in data)


def parse_hex(text: str) -> bytes:
    """Turn pasted hex text (spaces, commas, new lines, 0x prefixes or none) into bytes."""
    cleaned = re.sub(r"0[xX]", " ", text)
    tokens = _HEX_TOKEN.findall(cleaned)
    if not tokens:
        # one unbroken run of hex digits
        run = re.sub(r"[^0-9A-Fa-f]", "", cleaned)
        if len(run) % 2 or not run:
            raise EdidError("No hex data found")
        return bytes.fromhex(run)
    if re.sub(r"[0-9A-Fa-f\s,;:\-]", "", cleaned):
        raise EdidError("The text contains characters that are not hex")
    return bytes(int(token, 16) for token in tokens)


def parse_bytes_or_text(raw: bytes) -> bytes:
    """Read an imported file: 256 raw bytes, or hex text."""
    if len(raw) > MAX_FILE_BYTES:
        raise EdidError("That file is too large to be an EDID")
    if len(raw) == EDID_SIZE and raw[: len(HEADER)] == HEADER:
        return raw
    try:
        text = raw.decode("ascii")
    except UnicodeDecodeError as err:
        raise EdidError("The file is neither a 256-byte EDID nor hex text") from err
    return parse_hex(text)


def to_hex(data: bytes) -> str:
    """Format as 16 bytes per line, upper case."""
    return "\n".join(data[i : i + 16].hex(" ").upper() for i in range(0, len(data), 16))


def decode(data: bytes) -> EdidInfo:
    """Read the name, maker and preferred mode from an EDID (best effort; never raises on odd data)."""
    if len(data) < BLOCK_SIZE or data[: len(HEADER)] != HEADER:
        return EdidInfo(None, None, None, None, 0)
    code = (data[8] << 8) | data[9]
    letters = [(code >> shift) & 0x1F for shift in (10, 5, 0)]
    maker = "".join(chr(64 + value) for value in letters if 1 <= value <= 26) or None
    name = None
    resolution = refresh = None
    for offset in (54, 72, 90, 108):
        block = data[offset : offset + 18]
        if block[0] == 0 and block[1] == 0:
            if block[3] == 0xFC and name is None:
                name = block[5:18].split(b"\n")[0].decode("ascii", errors="replace").strip() or None
        elif resolution is None:
            clock = (block[0] | (block[1] << 8)) * 10_000
            h_active = block[2] | ((block[4] & 0xF0) << 4)
            h_blank = block[3] | ((block[4] & 0x0F) << 8)
            v_active = block[5] | ((block[7] & 0xF0) << 4)
            v_blank = block[6] | ((block[7] & 0x0F) << 8)
            interlaced = bool(block[17] & 0x80)
            resolution = f"{h_active}x{v_active * 2 if interlaced else v_active}"
            total = (h_active + h_blank) * (v_active + v_blank)
            if total:
                refresh = clock / total  # for an interlaced mode this is the field rate (for example 60 for 1080i60)
    return EdidInfo(name, maker, resolution, refresh, data[126] + 1 if len(data) > 126 else 1)


# ----------------------------------------------------------------------
# Supported modes (from the CTA-861 extension block and the detailed timings)
# ----------------------------------------------------------------------

# Video identification codes: VIC -> (width, height, interlaced, hertz). Only the commonly used ones are listed;
# the rest are shown as "VIC n".
_VICS: dict[int, tuple[int, int, bool, int]] = {
    1: (640, 480, False, 60),
    2: (720, 480, False, 60),
    3: (720, 480, False, 60),
    4: (1280, 720, False, 60),
    5: (1920, 1080, True, 60),
    6: (1440, 480, True, 60),
    7: (1440, 480, True, 60),
    14: (1440, 480, False, 60),
    15: (1440, 480, False, 60),
    16: (1920, 1080, False, 60),
    17: (720, 576, False, 50),
    18: (720, 576, False, 50),
    19: (1280, 720, False, 50),
    20: (1920, 1080, True, 50),
    21: (1440, 576, True, 50),
    22: (1440, 576, True, 50),
    29: (1440, 576, False, 50),
    30: (1440, 576, False, 50),
    31: (1920, 1080, False, 50),
    32: (1920, 1080, False, 24),
    33: (1920, 1080, False, 25),
    34: (1920, 1080, False, 30),
    39: (1920, 1080, True, 50),
    40: (1920, 1080, True, 100),
    41: (1280, 720, False, 100),
    46: (1920, 1080, True, 120),
    47: (1280, 720, False, 120),
    60: (1280, 720, False, 24),
    61: (1280, 720, False, 25),
    62: (1280, 720, False, 30),
    63: (1920, 1080, False, 120),
    64: (1920, 1080, False, 100),
    93: (3840, 2160, False, 24),
    94: (3840, 2160, False, 25),
    95: (3840, 2160, False, 30),
    96: (3840, 2160, False, 50),
    97: (3840, 2160, False, 60),
    98: (4096, 2160, False, 24),
    99: (4096, 2160, False, 25),
    100: (4096, 2160, False, 30),
    101: (4096, 2160, False, 50),
    102: (4096, 2160, False, 60),
}
# The 21:9 (64:27) formats: VIC -> (width, height, hertz). Several share a resolution with a 16:9 format, so they are
# listed apart, as for example "1920x1080p (21:9)".
_WIDE_VICS: dict[int, tuple[int, int, int]] = {
    **{vic: (1280, 720, hz) for vic, hz in zip(range(65, 72), (24, 25, 30, 50, 60, 100, 120), strict=True)},
    **{vic: (1920, 1080, hz) for vic, hz in zip(range(72, 79), (24, 25, 30, 50, 60, 100, 120), strict=True)},
    **{vic: (1680, 720, hz) for vic, hz in zip(range(79, 86), (24, 25, 30, 50, 60, 100, 120), strict=True)},
    **{vic: (2560, 1080, hz) for vic, hz in zip(range(86, 93), (24, 25, 30, 50, 60, 100, 120), strict=True)},
    **{vic: (3840, 2160, hz) for vic, hz in zip(range(103, 108), (24, 25, 30, 50, 60), strict=True)},
}
_AUDIO_FORMATS = {
    1: "LPCM",
    2: "Dolby Digital",
    3: "MPEG-1",
    4: "MP3",
    5: "MPEG-2",
    6: "AAC",
    7: "DTS",
    8: "ATRAC",
    9: "DSD",
    10: "Dolby Digital Plus",
    11: "DTS-HD",
    12: "Dolby TrueHD",
    13: "DST",
    14: "WMA Pro",
}


def _data_blocks(data: bytes) -> list[tuple[int, bytes]]:
    """Return the (tag, payload) of each data block in the first CTA-861 extension block."""
    if len(data) < 2 * BLOCK_SIZE or data[BLOCK_SIZE] != 0x02:
        return []
    block = data[BLOCK_SIZE : 2 * BLOCK_SIZE]
    end = min(block[2], BLOCK_SIZE - 1) if block[2] >= 4 else 4
    blocks = []
    position = 4
    while position < end:
        tag, length = block[position] >> 5, block[position] & 0x1F
        blocks.append((tag, bytes(block[position + 1 : position + 1 + length])))
        position += 1 + length
    return blocks


def supported_video(data: bytes) -> list[str]:
    """List the video modes an EDID advertises, such as ``1920x1080p: 24, 50, 60 Hz`` (largest first).

    An interlaced mode shows its full height (1080i, not 540) and its field rate (1080i at 60 Hz). A 21:9 mode
    is marked, for example ``1920x1080p (21:9): 60 Hz``.
    """
    if len(data) < BLOCK_SIZE or data[: len(HEADER)] != HEADER:
        return []
    modes: dict[tuple[int, int, bool, bool], set[int]] = {}
    unknown: set[int] = set()
    for tag, payload in _data_blocks(data):
        if tag != 2:
            continue
        for byte in payload:
            vic = byte & 0x7F if (byte & 0x7F) <= 64 and byte & 0x80 else byte
            if vic in _VICS:
                width, height, interlaced, hertz = _VICS[vic]
                modes.setdefault((width, height, interlaced, False), set()).add(hertz)
            elif vic in _WIDE_VICS:
                width, height, hertz = _WIDE_VICS[vic]
                modes.setdefault((width, height, False, True), set()).add(hertz)
            else:
                unknown.add(vic)
    detailed = [data[offset : offset + 18] for offset in (54, 72, 90, 108)]
    if len(data) >= 2 * BLOCK_SIZE and data[BLOCK_SIZE] == 0x02 and data[BLOCK_SIZE + 2] >= 4:
        start = BLOCK_SIZE + data[BLOCK_SIZE + 2]
        detailed += [data[offset : offset + 18] for offset in range(start, 2 * BLOCK_SIZE - 18, 18)]
    for block in detailed:
        if len(block) < 18 or (block[0] == 0 and block[1] == 0):
            continue
        width = block[2] | ((block[4] & 0xF0) << 4)
        height = block[5] | ((block[7] & 0xF0) << 4)
        total = (width + (block[3] | ((block[4] & 0x0F) << 8))) * (height + (block[6] | ((block[7] & 0x0F) << 8)))
        if width and height and total:
            interlaced = bool(block[17] & 0x80)
            # The detailed timing describes one field of an interlaced mode: double its lines for the picture height.
            hertz = round((block[0] | (block[1] << 8)) * 10_000 / total)
            modes.setdefault((width, height * 2 if interlaced else height, interlaced, False), set()).add(hertz)
    lines = [
        f"{width}x{height}{'i' if interlaced else 'p'}{' (21:9)' if wide else ''}: "
        f"{', '.join(str(h) for h in sorted(rates))} Hz"
        for (width, height, interlaced, wide), rates in sorted(
            modes.items(), key=lambda item: (-item[0][0] * item[0][1], item[0][2], item[0][3])
        )
    ]
    if unknown:
        lines.append("Other modes (VIC " + ", ".join(str(v) for v in sorted(unknown)) + ")")
    return lines


def supported_audio(data: bytes) -> list[str]:
    """List the audio formats an EDID advertises, such as ``LPCM 2ch`` or ``Dolby Digital 6ch``."""
    formats: list[str] = []
    for tag, payload in _data_blocks(data):
        if tag != 1:
            continue
        for index in range(0, len(payload) - 2, 3):
            code = (payload[index] >> 3) & 0x0F
            channels = (payload[index] & 0x07) + 1
            formats.append(f"{_AUDIO_FORMATS.get(code, f'Format {code}')} {channels}ch")
    return formats


def max_pcm_channels(data: bytes) -> int | None:
    """Return the most channels of plain (LPCM) audio the EDID advertises, or None if it lists no audio."""
    counts = [
        (payload[index] & 0x07) + 1
        for tag, payload in _data_blocks(data)
        if tag == 1
        for index in range(0, len(payload) - 2, 3)
        if (payload[index] >> 3) & 0x0F == 1
    ]
    return max(counts) if counts else None
