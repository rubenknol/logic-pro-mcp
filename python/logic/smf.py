"""Standard MIDI File read/write for the Logic round-trip.

The whole point of this module: turn an opaque Logic region (which the macOS
Accessibility API will NOT show us) into plain note data the model can reason
about, and turn edited note data back into a .mid that Logic re-imports.

Notes are expressed in *beats* (quarter notes), not raw ticks, so edits are
tempo- and resolution-independent. A note:
    {"pitch": 38, "start_beat": 1.0, "dur_beats": 0.5, "velocity": 100, "channel": 9}
"""

from __future__ import annotations

import mido


def read(path: str) -> dict:
    """Parse a .mid into a tempo-independent note list.

    Merges all tracks into one stream (Logic exports a single region as one
    track, but multi-track files are flattened so callers see every note).
    """
    mid = mido.MidiFile(path)
    ppq = mid.ticks_per_beat

    tempo_us = 500000  # default 120 BPM until a set_tempo says otherwise
    numerator, denominator = 4, 4

    notes: list[dict] = []
    # pitch+channel -> (start_tick, velocity) for the currently-open note
    open_notes: dict[tuple[int, int], tuple[int, int]] = {}

    for track in mid.tracks:
        abs_tick = 0
        for msg in track:
            abs_tick += msg.time
            if msg.type == "set_tempo":
                tempo_us = msg.tempo
            elif msg.type == "time_signature":
                numerator, denominator = msg.numerator, msg.denominator
            elif msg.type == "note_on" and msg.velocity > 0:
                open_notes[(msg.note, msg.channel)] = (abs_tick, msg.velocity)
            elif msg.type == "note_off" or (msg.type == "note_on" and msg.velocity == 0):
                key = (msg.note, msg.channel)
                if key in open_notes:
                    start_tick, vel = open_notes.pop(key)
                    notes.append(
                        {
                            "pitch": msg.note,
                            "start_beat": round(start_tick / ppq, 6),
                            "dur_beats": round((abs_tick - start_tick) / ppq, 6),
                            "velocity": vel,
                            "channel": msg.channel,
                        }
                    )

    notes.sort(key=lambda n: (n["start_beat"], n["pitch"]))
    return {
        "ppq": ppq,
        "bpm": round(60_000_000 / tempo_us, 3),
        "time_signature": [numerator, denominator],
        "note_count": len(notes),
        "notes": notes,
    }


def read_multitrack(path: str) -> dict:
    """Parse a multi-track .mid (e.g. 'All MIDI Tracks' export) keeping tracks
    separate, each with its name and note list — a snapshot of the timeline."""
    mid = mido.MidiFile(path)
    ppq = mid.ticks_per_beat

    tempo_us = 500000
    # Read tempo from any track first (Logic puts it on the tempo track).
    for track in mid.tracks:
        for msg in track:
            if msg.type == "set_tempo":
                tempo_us = msg.tempo
                break

    out_tracks = []
    for track in mid.tracks:
        name = None
        notes: list[dict] = []
        open_notes: dict[tuple[int, int], tuple[int, int]] = {}
        abs_tick = 0
        for msg in track:
            abs_tick += msg.time
            if msg.type == "track_name":
                name = msg.name
            elif msg.type == "note_on" and msg.velocity > 0:
                open_notes[(msg.note, msg.channel)] = (abs_tick, msg.velocity)
            elif msg.type == "note_off" or (msg.type == "note_on" and msg.velocity == 0):
                key = (msg.note, msg.channel)
                if key in open_notes:
                    start_tick, vel = open_notes.pop(key)
                    notes.append({
                        "pitch": msg.note,
                        "start_beat": round(start_tick / ppq, 6),
                        "dur_beats": round((abs_tick - start_tick) / ppq, 6),
                        "velocity": vel,
                        "channel": msg.channel,
                    })
        if not notes and name is None:
            continue  # skip the empty tempo/conductor track
        notes.sort(key=lambda n: (n["start_beat"], n["pitch"]))
        out_tracks.append({
            "name": name,
            "note_count": len(notes),
            "first_beat": notes[0]["start_beat"] if notes else None,
            "last_beat": notes[-1]["start_beat"] if notes else None,
            "notes": notes,
        })

    return {
        "ppq": ppq,
        "bpm": round(60_000_000 / tempo_us, 3),
        "track_count": len(out_tracks),
        "tracks": out_tracks,
    }


def write(path: str, notes: list[dict], ppq: int = 480, bpm: float = 120.0) -> dict:
    """Build a single-track .mid from a note list, ready to drag into Logic."""
    mid = mido.MidiFile(ticks_per_beat=ppq)
    track = mido.MidiTrack()
    mid.tracks.append(track)
    track.append(mido.MetaMessage("set_tempo", tempo=int(60_000_000 / bpm), time=0))

    # Expand to (tick, kind, note) events, then sort and delta-encode.
    events: list[tuple[int, int, mido.Message]] = []
    for n in notes:
        ch = int(n.get("channel", 9))  # default channel 10 (drums)
        start = int(round(n["start_beat"] * ppq))
        end = start + int(round(n["dur_beats"] * ppq))
        vel = int(n.get("velocity", 100))
        events.append((start, 1, mido.Message("note_on", note=n["pitch"], velocity=vel, channel=ch)))
        events.append((end, 0, mido.Message("note_off", note=n["pitch"], velocity=0, channel=ch)))

    # Sort by tick, note_off before note_on at the same tick to avoid stuck notes.
    events.sort(key=lambda e: (e[0], e[1]))

    prev = 0
    for tick, _, msg in events:
        msg.time = tick - prev
        prev = tick
        track.append(msg)

    mid.save(path)
    return {"path": path, "note_count": len(notes), "ppq": ppq, "bpm": bpm}
