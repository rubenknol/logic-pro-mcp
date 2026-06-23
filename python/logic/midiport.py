"""Virtual MIDI port (CoreMIDI via python-rtmidi).

Two uses:
  1. Streaming write fallback: play notes into a record-armed Logic track
     through IAC Driver Bus 1 (validated as visible to Logic 11.2.2).
  2. Transport via MMC, only if key commands prove unreliable.

This is the secondary write path. The primary write path is the SMF
drag-and-drop round-trip (see smf.py + drag.py), which keeps the target
track's instrument and needs no real-time recording.
"""

from __future__ import annotations

import time

import rtmidi

DRUM_CHANNEL = 9  # MIDI channel 10, zero-indexed

# MMC (MIDI Machine Control) real-time sysex commands.
# Wire format: F0 7F <device> 06 <cmd> F7 ; device 0x7F = all-call (broadcast).
# Logic must have "Listen to MMC Input" enabled
# (Project Settings > Synchronization > MIDI).
MMC_DEVICE_ALL = 0x7F
MMC = {
    "stop": 0x01,
    "play": 0x02,
    "deferred_play": 0x03,
    "fast_forward": 0x04,
    "rewind": 0x05,
    "record": 0x06,        # record strobe (punch in)
    "record_exit": 0x07,   # punch out
    "pause": 0x09,
}


def open_output(port_substring: str = "IAC") -> rtmidi.MidiOut:
    out = rtmidi.MidiOut()
    for idx, name in enumerate(out.get_ports()):
        if port_substring.lower() in name.lower():
            out.open_port(idx)
            return out
    # No matching hardware/IAC port: open a virtual one Logic can be pointed at.
    out.open_virtual_port("logic-pro-mcp")
    return out


# Kept open across calls — the worker is persistent, so we don't rebuild the
# CoreMIDI port (and risk truncating a sysex on GC) on every transport hit.
_MMC_OUT: rtmidi.MidiOut | None = None


def _mmc_out() -> rtmidi.MidiOut:
    global _MMC_OUT
    if _MMC_OUT is None:
        _MMC_OUT = open_output("IAC")
    return _MMC_OUT


def send_mmc(command: str, device: int = MMC_DEVICE_ALL) -> dict:
    """Send a single MMC transport command (focus-independent — pure MIDI)."""
    if command not in MMC:
        raise ValueError(f"unknown MMC command: {command}")
    out = _mmc_out()
    # F0 7F <device> 06 <cmd> F7
    #    └ universal real-time sysex ID
    out.send_message([0xF0, 0x7F, device, 0x06, MMC[command], 0xF7])
    return {"command": command, "byte": MMC[command]}


def stream_notes(out: rtmidi.MidiOut, notes: list[dict], bpm: float = 120.0) -> None:
    """Play a note list in real time. Caller arms the target track + records.

    Blocks for the duration of the pattern. Schedules by wall clock against
    beat positions; fine for capture-then-quantize, not sample-accurate.
    """
    sec_per_beat = 60.0 / bpm
    events: list[tuple[float, list[int]]] = []
    for n in notes:
        ch = int(n.get("channel", DRUM_CHANNEL))
        start = n["start_beat"] * sec_per_beat
        end = (n["start_beat"] + n["dur_beats"]) * sec_per_beat
        vel = int(n.get("velocity", 100))
        events.append((start, [0x90 | ch, n["pitch"], vel]))
        events.append((end, [0x80 | ch, n["pitch"], 0]))
    events.sort(key=lambda e: e[0])

    t0 = time.monotonic()
    for when, msg in events:
        delay = when - (time.monotonic() - t0)
        if delay > 0:
            time.sleep(delay)
        out.send_message(msg)
