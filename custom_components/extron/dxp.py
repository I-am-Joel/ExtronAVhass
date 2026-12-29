"""Client for the Extron DXP DVI Pro and DXP HDMI matrix switchers (tested on a DXP 88 HDMI, firmware 1.20).

The DXP speaks the same SIS as the MAV matrices for ties, mutes, presets, groups and the lock, with
these differences, all proven on a real unit:

* it has no volume or level controls;
* the ``S`` reply has five values (3.3 V, 5 V, temperature in F, fan rpm, supply);
* each input has an EDID file (1 to 8 are the displays on the outputs, 9 to 36 are factory files,
  37 to 40 are user slots that this integration manages) and an HDCP authorisation setting;
* changes made elsewhere are announced to a connection in verbose mode 1 or 3 only, and a
  front-panel tie is announced as a bare ``Qik``;
* source and display power changes are not announced (the flags are read on the normal refresh);
* EDID slots and assignments, HDCP authorisation and the time zone reach the unit's permanent memory
  only after a delay of up to about six minutes, so after a power cut this client puts back the EDID
  choices, slot contents and HDCP authorisation that Home Assistant last knew.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from typing import Any

from .const import EDID_DEFAULT_FILE, EDID_USER_SLOTS, KIND_DXP
from .edid import EDID_SIZE, EdidError, validate
from .protocol import (
    ESC,
    INFO_COMMANDS,
    ExtronClient,
    ExtronCommandError,
    ExtronConnectionError,
    ExtronError,
    error_code,
    parse_status,
)

_LOGGER = logging.getLogger(__name__)

DXP_PART_NUMBERS = frozenset({"60-882-01"})  # the DXP 88 HDMI
STATUS_KEYS_DXP = ("v3_3", "v5", "temp_f", "fan1", "psu1")
SIGNAL_PRESENT = 3  # a digit of the 0LS reply: 0 = no sync, 3 = signal present
HDCP_NONE, HDCP_LIVE, HDCP_NOT_LIVE = 0, 1, 2

# What the unit says when a display is on the output (the status flag of the output).
DISPLAY_LIVE = "Connected - live"
DISPLAY_NOT_LIVE = "Connected - not live"
DISPLAY_NONE = "Not detected"
DISPLAY_STATES = {HDCP_LIVE: DISPLAY_LIVE, HDCP_NOT_LIVE: DISPLAY_NOT_LIVE, HDCP_NONE: DISPLAY_NONE}

_RE_EDID_ASSIGN = re.compile(r"^EdidA(\d+)\*(\d+)$")
_RE_EDID_SLOT = re.compile(r"^Edid[IS](\d+)$")
_RE_HDCP_AUTH = re.compile(r"^HdcpE(\d+)\*([01])$")

DXP_INFO_COMMANDS = tuple(
    (key, "01CP" if key == "serial" else cmd) for key, cmd in INFO_COMMANDS
)


def is_dxp(product: str | None, part_number: str | None) -> bool:
    """Whether a unit is a DXP (by the product in its copyright message, or by its part number)."""
    return bool((product or "").upper().startswith("DXP") or part_number in DXP_PART_NUMBERS)


def model_name(inputs: int, outputs: int, part_number: str | None) -> str:
    """Return the model as shown in Home Assistant, for example ``DXP 88 HDMI (60-882-01)``."""
    name = f"DXP {inputs}{outputs} HDMI" if part_number in DXP_PART_NUMBERS else f"DXP {inputs}x{outputs}"
    return name + (f" ({part_number})" if part_number else "")


def _last_number(line: str) -> int | None:
    """Return the number at the end of a reply (``32`` or ``EdidA2*32``)."""
    match = re.search(r"(\d+)\s*$", line)
    return int(match.group(1)) if match else None


def _digits(line: str, count: int) -> list[int] | None:
    digits = re.sub(r"\D", "", line)
    return [int(ch) for ch in digits[:count]] if len(digits) >= count else None


class DxpClient(ExtronClient):
    """A DXP matrix: the matrix client plus EDID files, HDCP authorisation and the source and display flags."""

    kind = KIND_DXP
    has_levels = False
    info_commands = DXP_INFO_COMMANDS
    event_verbose = 1

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        """Initialise (see ExtronClient)."""
        super().__init__(*args, **kwargs)
        self.edid_file: dict[int, int] = {}  # input -> EDID file
        self.hdcp_auth: dict[int, bool] = {}  # input -> HDCP authorisation on
        self.input_hdcp: list[int] = []
        self.output_hdcp: list[int] = []
        self.signal: list[int] = []
        self.default_edid: bytes | None = None  # file 32: what an unwritten user slot holds
        self.slot_edid: dict[int, bytes] = {}  # user slot -> its EDID
        self.file_cache: dict[int, bytes] = {}  # factory files that an input uses (they never change)
        self.display_edid: dict[int, bytes] = {}  # output -> the EDID of its display (kept by the unit when it is off)
        self.record: dict[str, dict[int, Any]] = {"edid_assign": {}, "hdcp": {}, "slots": {}}
        self.on_record: Callable[[dict[str, Any]], None] | None = None
        self.on_slot_replaced: Callable[[int, bytes], None] | None = None
        self.restored: list[str] = []  # what was put back after the last restart of the unit
        # Whether to put back what Home Assistant knew each time a connection is made (otherwise the unit's own
        # settings are taken over); with it off, what was held before a connection that found a difference is kept
        # in ``previous_record`` for the guarded button.
        self.restore_on_reconnect = True
        self.previous_record: dict[str, dict[int, Any]] | None = None
        self._flags_seen: list[int] = []
        self._restoring = False

    # -- what the unit reports about itself ---------------------------------------------------------

    def _parse_status(self, line: str) -> dict[str, float | None]:
        """Read the five-value ``S`` reply. A temperature of exactly 0.00 F is what the unit says just after a restart."""
        tokens = line.split()
        if len(tokens) != len(STATUS_KEYS_DXP):
            return dict(parse_status(line))
        try:
            numbers = [float(t) for t in tokens]
        except ValueError:
            return {}
        status: dict[str, float | None] = dict(zip(STATUS_KEYS_DXP, numbers, strict=True))
        if status["temp_f"] == 0.0:
            status["temp_f"] = self.status.get("temp_f")
        return status

    @property
    def supports_edid_files(self) -> bool:
        """EDID files are binary: they need the command connection to be a plain Ethernet stream."""
        return not self._single

    def source_present(self, number: int) -> bool | None:
        """Whether a source is sending a signal to an input (None until read)."""
        if not 1 <= number <= len(self.signal):
            return None
        return self.signal[number - 1] == SIGNAL_PRESENT or (
            1 <= number <= len(self.input_hdcp) and self.input_hdcp[number - 1] != HDCP_NONE
        )

    def display_state(self, output: int) -> str | None:
        """Return what is on an output (None until read)."""
        if not 1 <= output <= len(self.output_hdcp):
            return None
        return DISPLAY_STATES.get(self.output_hdcp[output - 1])

    def slot_in_use(self, slot: int) -> bool | None:
        """Whether a user slot holds something other than the default (None if not read)."""
        data = self.slot_edid.get(slot)
        if data is None or self.default_edid is None:
            return None
        return data != self.default_edid

    # -- raw EDID files --------------------------------------------------------------------------

    async def async_export_edid(self, number: int) -> bytes:
        """Read the 256 bytes of an EDID file (1 to 40)."""
        if not 1 <= number <= 40:
            raise ValueError(f"EDID file {number} does not exist")
        link = self._cmd
        if link is None:
            raise ExtronConnectionError("Not connected")
        if not self.supports_edid_files:
            raise ExtronError("EDID files can only be read over an Ethernet connection")
        async with self._lock:
            try:
                await link.flush()
                await link.write(f"{ESC}E{number}EDID\r")
                data = await link.read_bytes(EDID_SIZE, 3)
                await link.read_line(0.15, keep_blank=True)  # the line end after the data
            except ExtronError:
                self._spawn(self._close_links())
                raise
        return data

    async def async_import_edid(self, slot: int, data: bytes, *, keep_previous: bool = True) -> None:
        """Write an EDID into a user slot (37 to 40), checking that the unit now holds exactly that."""
        self._check_writable()
        if slot not in EDID_USER_SLOTS:
            raise ValueError(f"Only the user slots {EDID_USER_SLOTS[0]} to {EDID_USER_SLOTS[-1]} can be written")
        try:
            validate(data)
        except EdidError as err:
            raise ValueError(str(err)) from err
        link = self._cmd
        if link is None:
            raise ExtronConnectionError("Not connected")
        if not self.supports_edid_files:
            raise ExtronError("EDID files can only be written over an Ethernet connection")
        old = self.slot_edid.get(slot)
        async with self._lock:
            try:
                await link.flush()
                await link.write(f"{ESC}I{slot}EDID\r")
                await link.write(data.decode("latin-1"))
                reply = await link.read_line(3)
            except ExtronError:
                self._spawn(self._close_links())
                raise
        if reply is None or not reply.strip().startswith("EdidI"):
            code = error_code(reply or "")
            if code is not None:
                raise ExtronCommandError(code, f"writing EDID slot {slot}")
            raise ExtronError(f"Unexpected reply to an EDID write: {(reply or '').strip()!r}")
        if await self.async_export_edid(slot) != data:
            raise ExtronError(f"The unit did not keep the EDID written to slot {slot}")
        if keep_previous and old is not None and old != data and self.on_slot_replaced is not None:
            self.on_slot_replaced(slot, old)
        self.slot_edid[slot] = data
        self._remember()
        self._notify()

    # -- changes ---------------------------------------------------------------------------------------

    def _check_edid_input(self, number: int) -> None:
        self._check_input(number)

    async def async_set_edid_file(self, number: int, file: int) -> None:
        """Choose the EDID file an input tells its source (1 to 40)."""
        self._check_writable()
        self._check_edid_input(number)
        if not 1 <= file <= 40:
            raise ValueError(f"EDID file {file} does not exist")
        reply = await self._request(f"{ESC}A{number}*{file}EDID\r")
        if not reply.strip().startswith("EdidA"):
            raise ExtronError(f"Unexpected reply to an EDID choice: {reply.strip()!r}")
        self.edid_file[number] = file
        self._remember()
        self._notify()

    async def async_set_hdcp_authorisation(self, number: int, on: bool) -> None:
        """Turn an input's HDCP authorisation on or off (leave it on if the source needs HDCP)."""
        self._check_writable()
        self._check_edid_input(number)
        reply = await self._request(f"{ESC}E{number}*{int(on)}HDCP\r")
        if not reply.strip().startswith("Hdcp"):
            raise ExtronError(f"Unexpected reply to an HDCP change: {reply.strip()!r}")
        self.hdcp_auth[number] = on
        self._remember()
        self._notify()

    async def async_reset_mutes(self) -> None:
        """Unmute the video and audio of every output (the DXP has no Esc ZZ reset that was tested)."""
        self._check_writable()
        await self.async_set_mute_all(video=True, muted=False)
        await self.async_set_mute_all(video=False, muted=False)

    # -- reads -----------------------------------------------------------------------------------------

    async def _read_edid_state(self) -> None:
        """Read the EDID choices, HDCP authorisation, the source and display flags and the user slots."""
        inputs, outputs = self.inputs, self.outputs
        wires = [f"{ESC}A{i}EDID\r" for i in range(1, inputs + 1)]
        wires += [f"{ESC}E{i}HDCP\r" for i in range(1, inputs + 1)]
        wires += [f"{ESC}I*HDCP\r", f"{ESC}O*HDCP\r", "0LS"]
        lines = await self._request_many(wires, skip_with="E10")
        pos = 0
        for number in range(1, inputs + 1):
            value = _last_number(lines[pos]) if error_code(lines[pos]) is None else None
            if value is not None:
                self.edid_file[number] = value
            pos += 1
        for number in range(1, inputs + 1):
            value = _last_number(lines[pos]) if error_code(lines[pos]) is None else None
            if value in (0, 1):
                self.hdcp_auth[number] = bool(value)
            pos += 1
        for attribute, count in (("input_hdcp", inputs), ("output_hdcp", outputs), ("signal", inputs)):
            values = _digits(lines[pos], count) if error_code(lines[pos]) is None else None
            if values is not None:
                setattr(self, attribute, values)
            pos += 1
        if self.supports_edid_files:
            await self._read_edid_files()

    async def _read_edid_files(self) -> None:
        """Read file 32 (once), the four user slots, and a display's EDID when its output has just changed."""
        if self.default_edid is None:
            self.default_edid = await self.async_export_edid(EDID_DEFAULT_FILE)
        for slot in EDID_USER_SLOTS:
            self.slot_edid[slot] = await self.async_export_edid(slot)
        flags = list(self.output_hdcp)
        for output in range(1, self.outputs + 1):
            changed = len(self._flags_seen) != len(flags) or self._flags_seen[output - 1] != flags[output - 1]
            if output not in self.display_edid or (changed and flags[output - 1] != HDCP_NONE):
                self.display_edid[output] = await self.async_export_edid(output)
        self._flags_seen = flags
        for file in sorted(set(self.edid_file.values())):
            if 9 <= file <= 36 and file != EDID_DEFAULT_FILE and file not in self.file_cache:
                self.file_cache[file] = await self.async_export_edid(file)

    def edid_data(self, file: int) -> bytes | None:
        """Return the EDID held in a file, if it has been read."""
        if 1 <= file <= self.outputs:
            return self.display_edid.get(file)
        if file == EDID_DEFAULT_FILE:
            return self.default_edid
        if file in EDID_USER_SLOTS:
            return self.slot_edid.get(file)
        return self.file_cache.get(file)

    # -- remembering what Home Assistant knows ---------------------------------------------------

    def restore_record(self, record: dict[str, Any]) -> None:
        """Load what Home Assistant last knew (before the first connection)."""
        self.record = {
            "edid_assign": {int(k): int(v) for k, v in record.get("edid_assign", {}).items()},
            "hdcp": {int(k): bool(v) for k, v in record.get("hdcp", {}).items()},
            "slots": {int(k): bytes.fromhex(v) for k, v in record.get("slots", {}).items()},
        }

    def record_as_json(self) -> dict[str, Any]:
        """Return the record in a form that can be stored."""
        return {
            "edid_assign": {str(k): v for k, v in self.record["edid_assign"].items()},
            "hdcp": {str(k): v for k, v in self.record["hdcp"].items()},
            "slots": {str(k): v.hex() for k, v in self.record["slots"].items()},
        }

    def _remember(self) -> None:
        """Note the unit's EDID choices, slot contents and HDCP authorisation as the ones to put back after a restart."""
        if self._restoring:
            return
        record = {
            "edid_assign": dict(self.edid_file),
            "hdcp": dict(self.hdcp_auth),
            "slots": dict(self.slot_edid),
        }
        if record != self.record:
            self.record = record
            if self.on_record is not None:
                self.on_record(self.record_as_json())

    async def _restore_after_restart(self) -> None:
        """Put back what Home Assistant knew if the unit has lost it (it keeps some changes only after a delay).

        Slots go first (an input may use one), then the EDID choices, then HDCP authorisation. A change that is
        already in place is left alone, and a slot that was never written is not touched. If a slot now holds
        something else (another controller wrote it), that is kept as "Previous - slot N" before it is replaced.
        """
        self.restored = []
        known = {kind: dict(values) for kind, values in self.record.items()}
        if self.read_only or not any(known.values()):
            return
        self._restoring = True
        try:
            await self._put_back(known)
        finally:
            self._restoring = False
        if self.restored:
            _LOGGER.info("Put back after the unit restarted: %s", ", ".join(self.restored))

    def _pending(self, known: dict[str, dict[int, Any]]) -> list[str]:
        """Return what ``known`` holds that the unit does not (what a restore would write)."""
        pending: list[str] = []
        if self.supports_edid_files:
            for slot, wanted in sorted(known["slots"].items()):
                if slot in EDID_USER_SLOTS and wanted != self.default_edid and self.slot_edid.get(slot) != wanted:
                    pending.append(f"EDID slot {slot}")
        for number, file in sorted(known["edid_assign"].items()):
            if 1 <= number <= self.inputs and self.edid_file.get(number) != file:
                pending.append(f"EDID of input {number}")
        for number, on in sorted(known["hdcp"].items()):
            if 1 <= number <= self.inputs and self.hdcp_auth.get(number) != on:
                pending.append(f"HDCP authorisation of input {number}")
        return pending

    def pending_restore(self) -> list[str]:
        """Return what the guarded restore button would put back now."""
        if self.read_only or self.previous_record is None:
            return []
        return self._pending(self.previous_record)

    async def async_restore_previous(self) -> list[str]:
        """Put back what Home Assistant held before the last connection that found the unit different."""
        known, self.previous_record = self.previous_record, None
        self.restored = []
        if self.read_only or not known:
            return []
        self._restoring = True
        try:
            await self._put_back(known)
        finally:
            self._restoring = False
        if self.restored:
            _LOGGER.info("Put back on request: %s", ", ".join(self.restored))
        self._remember()
        self._notify()
        return list(self.restored)

    async def _put_back(self, known: dict[str, dict[int, Any]]) -> None:
        """Write what ``known`` holds wherever the unit differs."""
        if self.supports_edid_files:
            for slot, wanted in sorted(known["slots"].items()):
                if slot not in EDID_USER_SLOTS or wanted == self.default_edid:
                    continue  # nothing was written there, so there is nothing to put back
                current = self.slot_edid.get(slot)
                if current != wanted:
                    try:
                        # What is there now was not put there by Home Assistant: keep a copy unless it is the default.
                        await self.async_import_edid(slot, wanted, keep_previous=current != self.default_edid)
                    except (ValueError, ExtronError) as err:
                        _LOGGER.warning("Could not put back EDID slot %s: %s", slot, err)
                    else:
                        self.restored.append(f"EDID slot {slot}")
        for number, file in sorted(known["edid_assign"].items()):
            if 1 <= number <= self.inputs and self.edid_file.get(number) != file:
                try:
                    await self.async_set_edid_file(number, file)
                except (ValueError, ExtronError) as err:
                    _LOGGER.warning("Could not put back the EDID of input %s: %s", number, err)
                else:
                    self.restored.append(f"EDID of input {number}")
        for number, on in sorted(known["hdcp"].items()):
            if 1 <= number <= self.inputs and self.hdcp_auth.get(number) != on:
                try:
                    await self.async_set_hdcp_authorisation(number, on)
                except (ValueError, ExtronError) as err:
                    _LOGGER.warning("Could not put back HDCP authorisation of input %s: %s", number, err)
                else:
                    self.restored.append(f"HDCP authorisation of input {number}")

    async def _after_refresh(self, first: bool) -> None:
        """Read the DXP's own state; on a new connection, put back what a restart may have lost."""
        await self._read_edid_state()
        if first:
            if self.restore_on_reconnect:
                await self._restore_after_restart()
            elif self._pending(self.record):
                # Take over what the unit reports, but keep what was held until it has been recorded over.
                self.previous_record = {kind: dict(values) for kind, values in self.record.items()}
        self._remember()
        self._notify()

    # -- announcements --------------------------------------------------------------------------------

    def _dispatch_extra(self, line: str) -> bool:
        """EDID and HDCP changes made elsewhere."""
        if match := _RE_EDID_ASSIGN.match(line):
            number, file = int(match.group(1)), int(match.group(2))
            for target in range(1, self.inputs + 1) if number == 0 else (number,):
                self.edid_file[target] = file
            self._remember()
            return True
        if match := _RE_HDCP_AUTH.match(line):
            self.hdcp_auth[int(match.group(1))] = match.group(2) == "1"
            self._remember()
            return True
        if _RE_EDID_SLOT.match(line):
            self._spawn(self._read_slots())
        return False

    async def _read_slots(self) -> None:
        """Read the user slots again (after another controller wrote one)."""
        if self.supports_edid_files:
            for slot in EDID_USER_SLOTS:
                self.slot_edid[slot] = await self.async_export_edid(slot)
            self._remember()
            self._notify()
