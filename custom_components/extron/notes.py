"""Model notes shown under Configure > About."""

from __future__ import annotations

from .const import KIND_DSC301, KIND_DXP, KIND_IN1508


def _join(*lines: str) -> str:
    """Separate the lines with blank lines (Markdown paragraphs)."""
    return "\n\n".join(lines)


SERIAL = "Serial settings 9600, 8 data bits, no parity, 1 stop bit, no flow control."

DSC301 = _join(
    
        SERIAL,
        "Tested as working on firmware 1.02.",
        "Picture, size and position settings belong to the selected input and are available only while it has a signal.",
        "While Auto switch is on, the device returns to the input that has a signal, so choosing another input may not last.",
        "Changing the output resolution can blank the display until it is set back.",
        "EDID is shown but cannot be changed.",
        "Analogue picture settings and Auto-Image are untested.",
        'Reading the user presets ("Refresh user presets") recalls each preset in turn, reads it, then puts the input, Auto switch and live settings back. The other controls are unavailable while it runs.',
)

IN1508 = _join(
    
        SERIAL,
        "Tested as working on firmware 2.25.",
        "Picture settings belong to the selected input.",
)

MATRIX = _join(
    
        "Over Ethernet the default port is 23; through a serial bridge use its address and port, with the serial settings 9600, 8 data bits, no parity, 1 stop bit, no flow control.",
        "Tested as working on a MAV Plus 1616 SVA and a MAV Plus 2424 (firmware V2.03).",
        'Preset descriptions are kept in Home Assistant only; nothing is written to the unit.',
        'An output can be untied with "None" or "Off".',
)


DXP = _join(
    "The default Ethernet port is 23; serial settings are 9600, 8 data bits, no parity, 1 stop bit, no flow control.",
    "Tested as working on a DXP 88 HDMI, firmware V1.20.",
    "The Home Assistant integration is the authority on EDID configurations; it manages user EDID slots 37–40 and may overwrite them after a warning if a slot is in use; it never writes to the 36 factory EDID files.",
    "Some settings reach the unit's permanent memory only after a delay of up to about 6 minutes; after a power cut the integration re-applies the EDID choices and settings it manages.",
    "A display in standby, unplugged or switched off at the mains still shows its last EDID on its output, so that output's EDID file stays unchanged.",
    "Preset descriptions are kept in Home Assistant only, not written to the unit.",
)


def model_notes(kind: str | None) -> str:
    """Return the notes for a unit kind."""
    if kind == KIND_DXP:
        return DXP
    if kind == KIND_DSC301:
        return DSC301
    if kind == KIND_IN1508:
        return IN1508
    return MATRIX
