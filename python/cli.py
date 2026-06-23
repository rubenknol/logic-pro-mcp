"""Standalone tester — exercise the integration core WITHOUT the MCP layer.

    python3 python/cli.py read  "Untitled 4.mid"
    python3 python/cli.py write out.mid          # writes a demo 1-bar backbeat
    python3 python/cli.py roundtrip "Untitled 4.mid" out.mid

This is the fastest debug loop: if it works here, the MCP tool is just a
thin wrapper. Run it against a region you exported from Logic.
"""

from __future__ import annotations

import json
import sys

from logic import smf

# GM drum map (matches Logic's Drum Kit Designer): kick / snare / closed hat
DEMO_BACKBEAT = [
    {"pitch": 36, "start_beat": 0.0, "dur_beats": 0.25, "velocity": 110, "channel": 9},
    {"pitch": 38, "start_beat": 1.0, "dur_beats": 0.25, "velocity": 100, "channel": 9},
    {"pitch": 36, "start_beat": 2.0, "dur_beats": 0.25, "velocity": 110, "channel": 9},
    {"pitch": 38, "start_beat": 3.0, "dur_beats": 0.25, "velocity": 100, "channel": 9},
    *[
        {"pitch": 42, "start_beat": i * 0.5, "dur_beats": 0.2, "velocity": 80, "channel": 9}
        for i in range(8)
    ],
]


def main() -> None:
    cmd = sys.argv[1] if len(sys.argv) > 1 else "help"
    if cmd == "read":
        print(json.dumps(smf.read(sys.argv[2]), indent=2))
    elif cmd == "write":
        print(json.dumps(smf.write(sys.argv[2], DEMO_BACKBEAT), indent=2))
    elif cmd == "roundtrip":
        data = smf.read(sys.argv[2])
        print(f"read {data['note_count']} notes @ {data['bpm']} bpm, {data['ppq']} ppq")
        out = smf.write(sys.argv[3], data["notes"], data["ppq"], data["bpm"])
        back = smf.read(sys.argv[3])
        ok = back["note_count"] == data["note_count"]
        print(f"wrote {out['note_count']} -> re-read {back['note_count']}  "
              f"{'OK ✅' if ok else 'MISMATCH ❌'}")
    else:
        print(__doc__)


if __name__ == "__main__":
    main()
