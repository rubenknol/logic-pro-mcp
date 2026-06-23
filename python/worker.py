"""Persistent Python worker: line-delimited JSON-RPC over stdin/stdout.

The TypeScript MCP server spawns this once and keeps it warm, so CoreMIDI
ports and (later) the Accessibility tree don't get rebuilt per call.

Protocol (one JSON object per line):
  in : {"id": 1, "method": "smf.read", "params": {"path": "..."}}
  out: {"id": 1, "result": {...}}  |  {"id": 1, "error": "message"}

Methods are namespaced by module. Keep this file as a thin dispatch table;
real logic lives in logic/*.py.
"""

from __future__ import annotations

import json
import sys
import time
import traceback

from logic import smf


def _transport(params: dict) -> dict:
    """Transport control. Primary path is the MCU control surface (focus-
    independent — Logic obeys it in the background, same channel a real Mackie
    uses). Falls back to MMC, then to frontmost key commands."""
    action = params["action"]
    if action not in ("play", "stop", "record"):
        raise ValueError(f"unknown transport action: {action}")

    # MCU surface primary (the play/stop/record buttons).
    try:
        _mcu().press(action)
        return {"action": action, "ok": True, "via": "mcu"}
    except Exception as exc:
        mcu_error = str(exc)

    # MMC fallback (needs MMC input enabled in Logic).
    try:
        from logic import midiport

        sent = midiport.send_mmc(action)
        return {"action": action, "ok": True, "via": "mmc", "mcu_error": mcu_error, **sent}
    except Exception as exc:
        mmc_error = str(exc)

    # Keystroke fallback (requires Logic frontmost).
    from logic import keys

    keys.activate()
    keys.press_named("space" if action in ("play", "stop") else "r")
    return {"action": action, "ok": True, "via": "keys",
            "mcu_error": mcu_error, "mmc_error": mmc_error}


def _export_and_read(params: dict) -> dict:
    """Export the selected Logic region to the scratch .mid and parse it."""
    from logic import export_region

    name = params.get("name", "region.mid")
    path = export_region.export_selection(name, verbose=False)
    result = smf.read(path)
    result["source"] = path
    return result


def _scene(params: dict) -> dict:
    """Read the whole timeline (all MIDI tracks) as note data per track."""
    from logic import export_region

    path = export_region.export_all_midi(params.get("name", "project.mid"), verbose=False)
    return smf.read_multitrack(path)


# --- MCU control surface (persistent connection) --------------------------
_MGR = None


def _mcu():
    """Lazily open the long-lived MCU connection (shared across calls)."""
    global _MGR
    if _MGR is None:
        from logic import mcu
        _MGR = mcu.MCUManager()
    return _MGR


def _mcu_tracks(params: dict) -> dict:
    """All channels as a NUMBERED list with live state, scanned across all banks
    (so projects with >8 channels are covered). Identity is the channel number;
    the highest numbers are the output/master buses."""
    return {"channels": _mcu().all_tracks()}


def _mcu_action(action: str):
    def handler(params: dict) -> dict:
        track = params.get("track", params.get("ch"))
        if track is None:
            raise ValueError("missing 'track' (name or channel index)")
        getattr(_mcu(), action)(track)
        return {"ok": True, "action": action, "track": track}
    return handler


def _mcu_surface(params: dict) -> dict:
    return _mcu().surface_state()


def _mcu_press(params: dict) -> dict:
    button = params["button"]
    mods = params.get("mods", [])
    _mcu().press(button, mods)
    return {"ok": True, "button": button, "mods": mods}


def _mcu_set_volume(params: dict) -> dict:
    track = params.get("track", params.get("ch"))
    level = float(params["level"])
    if track is None or str(track) == "master":
        _mcu().set_master_volume(level)
        return {"ok": True, "track": "master", "level": level}
    _mcu().set_volume(track, level)
    return {"ok": True, "track": track, "level": level}


def _mcu_vpot(params: dict) -> dict:
    mgr, track = _mcu(), params.get("track", params.get("ch"))
    if "position" in params:
        reached = mgr.set_vpot_position(track, int(params["position"]))
        return {"ok": True, "track": track, "position": reached}
    mgr.vpot_turn(track, int(params.get("delta", 1)))
    return {"ok": True, "track": track, "delta": params.get("delta", 1)}


def _mcu_assignment(params: dict) -> dict:
    mode = params["mode"]
    _mcu().assignment_mode(mode)
    return {"ok": True, "mode": mode}


def _mcu_set_pan(params: dict) -> dict:
    track = params.get("track", params.get("ch"))
    value = float(params["value"])
    reached = _mcu().set_pan(track, value)
    return {"ok": True, "track": track, "value": value, "ring_position": reached}


def _mcu_vpot_center(params: dict) -> dict:
    """V-pot push = reset the V-pot's parameter to default (centers pan). The
    reliable way to zero a pan; ring-converge is nonlinear vs the real value."""
    track = params.get("track", params.get("ch"))
    _mcu().assignment_mode("pan")
    time.sleep(0.1)
    _mcu().vpot_push(track)
    return {"ok": True, "track": track, "action": "center"}


def _record_to_track(params: dict) -> dict:
    """Stream notes into Logic, recording them onto a track at a bar."""
    from logic import write_region

    notes = params.get("notes")
    if notes is None and params.get("path"):
        notes = smf.read(params["path"])["notes"]
    return write_region.stream_write(
        notes, params["track"], int(params["bar"]), params.get("bpm", 120.0),
        quantize=params.get("quantize", "1/16 Note"),
        transport=lambda action: _mcu().press(action),
    )


def _playhead_position(params: dict) -> dict:
    """Read the playhead bar/beat via AX (clean, focus-independent — no foreground)."""
    from logic import axui, write_region
    app = axui.app_element()
    if app is None:
        raise RuntimeError("Logic not running")
    return write_region.read_position(app)


def _playhead_goto(params: dict) -> dict:
    """Move the playhead to a bar via AX (focus-independent — no foreground)."""
    from logic import axui, write_region
    app = axui.app_element()
    if app is None:
        raise RuntimeError("Logic not running")
    write_region.set_playhead(app, int(params["bar"]))
    return {"ok": True, "requested_bar": int(params["bar"]),
            "position": write_region.read_position(app)}


def _cycle_read(params: dict) -> dict:
    """Read the cycle locators (start/end bar) via AX (focus-independent)."""
    from logic import axui, write_region
    app = axui.app_element()
    if app is None:
        raise RuntimeError("Logic not running")
    return write_region.read_cycle(app)


def _cycle_set(params: dict) -> dict:
    """Set the cycle locators to start_bar/end_bar via AX (focus-independent),
    optionally toggling cycle on/off."""
    from logic import axui, write_region
    app = axui.app_element()
    if app is None:
        raise RuntimeError("Logic not running")
    result = write_region.set_cycle(app, int(params["start_bar"]), int(params["end_bar"]))
    if "enable" in params and params["enable"] is not None:
        result["cycle_enabled"] = write_region.set_cycle_enabled(app, bool(params["enable"]))
    return {"ok": True, **result}


HANDLERS = {
    "ping": lambda p: {"pong": True},
    "smf.read": lambda p: smf.read(p["path"]),
    "smf.write": lambda p: smf.write(
        p["path"], p["notes"], p.get("ppq", 480), p.get("bpm", 120.0)
    ),
    "region.export_and_read": _export_and_read,
    "region.scene": _scene,
    "region.record_to_track": _record_to_track,
    "transport": _transport,
    "mcu.tracks": _mcu_tracks,
    "mcu.surface": _mcu_surface,
    "mcu.connect": lambda p: (_mcu().announce(), {"ok": True})[1],
    "mcu.arm": _mcu_action("arm"),
    "mcu.solo": _mcu_action("solo"),
    "mcu.mute": _mcu_action("mute"),
    "mcu.select": _mcu_action("select"),
    "mcu.press": _mcu_press,
    "mcu.set_volume": _mcu_set_volume,
    "mcu.set_pan": _mcu_set_pan,
    "mcu.center_pan": _mcu_vpot_center,
    "mcu.vpot": _mcu_vpot,
    "mcu.assignment": _mcu_assignment,
    "mcu.jog": lambda p: (_mcu().jog(int(p.get("delta", 1))), {"ok": True})[1],
    "playhead.position": _playhead_position,
    "playhead.goto": _playhead_goto,
    "cycle.read": _cycle_read,
    "cycle.set": _cycle_set,
}


def main() -> None:
    # Open the MCU connection eagerly so it's live before commands and can catch
    # Logic's startup handshake. Non-fatal: smf-only usage still works without it.
    try:
        _mcu()
        print("[worker] MCU connection opened — listening for Logic's surface init",
              file=sys.stderr, flush=True)
    except Exception as exc:
        print(f"[worker] MCU connect deferred (will retry on first mcu.* call): {exc}",
              file=sys.stderr, flush=True)

    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
            handler = HANDLERS.get(req["method"])
            if handler is None:
                raise ValueError(f"unknown method: {req['method']}")
            result = handler(req.get("params", {}))
            resp = {"id": req.get("id"), "result": result}
        except Exception as exc:  # report, never crash the loop
            resp = {
                "id": req.get("id") if "req" in dir() else None,
                "error": f"{exc}\n{traceback.format_exc()}",
            }
        sys.stdout.write(json.dumps(resp) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
