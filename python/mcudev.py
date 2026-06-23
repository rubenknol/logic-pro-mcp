"""Dev harness for the MCU control-surface layer — drive Logic DIRECTLY,
without the MCP server and WITHOUT restarting Claude. Edit mcu.py, re-run this.

    PYTHONPATH=python .venv/bin/python python/mcudev.py surface
    PYTHONPATH=python .venv/bin/python python/mcudev.py tracks
    PYTHONPATH=python .venv/bin/python python/mcudev.py press cycle
    PYTHONPATH=python .venv/bin/python python/mcudev.py press play shift
    PYTHONPATH=python .venv/bin/python python/mcudev.py fader 3 0.4      # track 3 -> 0.4
    PYTHONPATH=python .venv/bin/python python/mcudev.py pan 3 0.0
    PYTHONPATH=python .venv/bin/python python/mcudev.py center 3
    PYTHONPATH=python .venv/bin/python python/mcudev.py mute 3           # also solo/arm/select
    PYTHONPATH=python .venv/bin/python python/mcudev.py locate 11        # show resolved strip
    PYTHONPATH=python .venv/bin/python python/mcudev.py monitor 5        # live feedback log
    PYTHONPATH=python .venv/bin/python python/mcudev.py burst            # measure move-bursts
    PYTHONPATH=python .venv/bin/python python/mcudev.py raw 90 5E 7F 80 5E 00   # raw MIDI

Works alongside a running MCP server (shared IAC ports, multiple clients OK) —
the server's persistent worker even keeps Logic's surface connection warm.
"""

from __future__ import annotations

import json
import sys
import time

import rtmidi

CMD_PORT = "IAC Driver MCU Cmd"
FB_PORT = "IAC Driver MCU Fb"


def _port(cls, name):
    o = cls()
    o.open_port(next(i for i, n in enumerate(o.get_ports()) if n == name))
    return o


def monitor(secs: float) -> None:
    """Log every feedback message (decoded class) — for diagnostics."""
    mi = _port(rtmidi.MidiIn, FB_PORT)
    mi.ignore_types(sysex=False, timing=True, active_sense=True)
    print(f"monitoring {FB_PORT} for {secs}s ...", flush=True)
    end = time.monotonic() + secs
    while time.monotonic() < end:
        m = mi.get_message()
        if m:
            print("  " + " ".join(f"{b:02X}" for b in m[0][:16]), flush=True)
        else:
            time.sleep(0.003)
    mi.close_port()


def burst() -> None:
    """Measure the structural-feedback burst size for each nav action (this is
    the bank-move signal). Run with transport STOPPED."""
    from logic import mcu_protocol as P
    mi = _port(rtmidi.MidiIn, FB_PORT)
    mi.ignore_types(sysex=False, timing=True, active_sense=True)
    mo = _port(rtmidi.MidiOut, CMD_PORT)

    def count(t):
        s = mt = tc = 0
        end = time.monotonic() + t
        while time.monotonic() < end:
            m = mi.get_message()
            if m:
                st = m[0][0]; hi = st & 0xF0
                if hi == 0xD0: mt += 1
                elif hi == 0xB0 and 0x40 <= m[0][1] <= 0x4B: tc += 1
                else: s += 1
            else:
                time.sleep(0.002)
        return s, mt, tc

    print("idle baseline:", count(0.6))
    for name in ("channel_right", "channel_left", "bank_right", "bank_left"):
        n = P.BUTTONS[name]
        mo.send_message([0x90, n, 127]); time.sleep(0.02); mo.send_message([0x80, n, 0])
        print(f"{name:14} -> structural/meter/timecode = {count(0.6)}")
    mi.close_port(); mo.close_port()


def raw(hexbytes) -> None:
    mo = _port(rtmidi.MidiOut, CMD_PORT)
    mo.send_message([int(h, 16) for h in hexbytes])
    time.sleep(0.1); mo.close_port()
    print("sent", hexbytes)


def main() -> None:
    args = sys.argv[1:]
    cmd = args[0] if args else "surface"
    if cmd == "monitor":
        return monitor(float(args[1]) if len(args) > 1 else 5.0)
    if cmd == "burst":
        return burst()
    if cmd == "raw":
        return raw(args[1:])
    if cmd in ("help", "-h", "--help"):
        print(__doc__); return

    from logic.mcu import MCUManager
    m = MCUManager()
    time.sleep(0.6)  # connect + drain initial burst
    try:
        if cmd == "surface":
            print(json.dumps(m.surface_state(), indent=2))
        elif cmd == "tracks":
            print(json.dumps(m.all_tracks(), indent=2))
        elif cmd == "press":
            m.press(args[1], args[2:]); print("pressed", args[1], list(args[2:]))
        elif cmd == "fader":
            m.set_volume(int(args[1]), float(args[2])); print("ok")
        elif cmd == "pan":
            print("pan reached ring", m.set_pan(int(args[1]), float(args[2])))
        elif cmd == "center":
            m.assignment_mode("pan"); time.sleep(0.1); m.vpot_push(int(args[1]))
            print("centered track", args[1])
        elif cmd in ("mute", "solo", "arm", "select"):
            getattr(m, cmd)(int(args[1])); print("ok", cmd, args[1])
        elif cmd == "locate":
            print("track", args[1], "-> strip", m._locate(int(args[1])))
        else:
            print(__doc__)
        time.sleep(0.3)
    finally:
        m.close()


if __name__ == "__main__":
    main()
