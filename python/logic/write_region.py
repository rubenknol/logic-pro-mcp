"""Write an edited .mid back into Logic via the keyboard cut/paste path.

Validated mechanics (Logic 11.2.2 / macOS 15.6):
  - File ▸ Import ▸ MIDI File… (AX menu) places the .mid as a region on a NEW
    track AT THE PLAYHEAD, and the region is selected.
  - Cut (⌘X) + Paste (⌘V) moves it to the SELECTED track at the PLAYHEAD.
  - Playhead is set via the transport 'bar'/'beat' sliders (AX desc-tagged).
  - Track selected by clicking its header name field (AX frame -> CGEvent).

Sequence: set playhead -> import (new track) -> cut -> select target track ->
(playhead still set) -> paste. A leftover empty track remains for now; we
delete it in a later pass.
"""

from __future__ import annotations

import time

import ApplicationServices as AX

from . import axui, keys


def _slider(app, desc):
    for _ in range(5):  # tolerate transient AX hiccups right after activation
        s = axui.find(
            app,
            lambda e: axui.role(e) == "AXSlider" and axui.attr(e, "AXDescription") == desc,
            maxdepth=40,
        )
        if s is not None:
            return s
        time.sleep(0.2)
    return None


def _step_to(slider, target: float, max_steps: int = 256) -> float:
    """set_value on Logic's transport sliders moves ONE step toward the target
    per call (then clamps). So loop until the readout reaches it — pure AX,
    self-verifying, no focus dependency."""
    cur = None
    for _ in range(max_steps):
        cur = float(axui.attr(slider, AX.kAXValueAttribute))
        if abs(cur - target) < 0.01:
            return cur
        axui.set_value(slider, target)
        time.sleep(0.03)
    raise RuntimeError(f"slider did not reach {target} (stuck at {cur})")


def set_playhead(app, bar: int) -> float:
    """Move the playhead to the downbeat of `bar` by stepping the transport
    'bar' (and 'beat') sliders to absolute values. Pure AX value-sets —
    focus-independent (does NOT bring Logic to the foreground)."""
    b = _slider(app, "bar")
    if b is None:
        raise RuntimeError("transport 'bar' slider not found")
    got = _step_to(b, float(int(bar)))
    beat = _slider(app, "beat")
    if beat is not None:
        _step_to(beat, 1.0)
    return got


def read_position(app) -> dict:
    """Read the playhead bar/beat from the transport position display via AX.
    Clean and focus-independent (no foreground)."""
    b = _slider(app, "bar")
    be = _slider(app, "beat")
    bar = axui.attr(b, AX.kAXValueAttribute) if b is not None else None
    beat = axui.attr(be, AX.kAXValueAttribute) if be is not None else None
    return {"bar": int(bar) if bar is not None else None,
            "beat": int(beat) if beat is not None else None}


def _parent(el):
    err, p = AX.AXUIElementCopyAttributeValue(el, AX.kAXParentAttribute, None)
    return p if err == 0 else None


def _locator_groups(app):
    """Return the (start, end) cycle-locator scrubber groups: the non-Playhead
    scrubber groups that contain a 'bar' slider, ordered top-to-bottom by frame
    Y (top row = left/start locator, bottom row = right/end locator).

    Requires the locators to be shown in the Control Bar LCD (Customize Control
    Bar and Display ▸ LCD ▸ Custom ▸ Locators). Raises a clear error otherwise."""
    bars = axui.find_all(
        app,
        lambda e: axui.role(e) == "AXSlider" and axui.attr(e, "AXDescription") == "bar",
        maxdepth=40,
    )
    groups = []
    for b in bars:
        g = _parent(b)
        if g is not None and axui.attr(g, "AXDescription") != "Playhead Position":
            groups.append(g)
    if len(groups) < 2:
        raise RuntimeError(
            "cycle locator fields not found — enable them in the Control Bar LCD "
            "(right-click the Control Bar ▸ Customize Control Bar and Display ▸ "
            "LCD ▸ Custom ▸ check 'Locators (Bar/Beat)')"
        )
    groups.sort(key=lambda g: axui.frame(g)[1])
    return groups[0], groups[1]


def _loc_field(group, desc):
    return axui.find(
        group,
        lambda e: axui.role(e) == "AXSlider" and axui.attr(e, "AXDescription") == desc,
        maxdepth=4,
    )


def _set_locator(group, bar: int) -> int:
    """Set one locator scrubber group to the downbeat of `bar` (beat/division/
    tick → 1). Pure AX value-steps — focus-independent."""
    _step_to(_loc_field(group, "bar"), float(int(bar)))
    for d in ("beat", "division", "tick"):
        f = _loc_field(group, d)
        if f is not None:
            _step_to(f, 1.0)
    return int(axui.attr(_loc_field(group, "bar"), AX.kAXValueAttribute))


def _read_locator(group) -> dict:
    out = {}
    for d in ("bar", "beat", "division", "tick"):
        f = _loc_field(group, d)
        v = axui.attr(f, AX.kAXValueAttribute) if f is not None else None
        out[d] = int(v) if v is not None else None
    return out


def read_cycle(app) -> dict:
    """Read the cycle locators (start/end bar) via AX. Focus-independent."""
    start_g, end_g = _locator_groups(app)
    s, e = _read_locator(start_g), _read_locator(end_g)
    return {"start_bar": s["bar"], "end_bar": e["bar"], "start": s, "end": e}


def set_cycle(app, start_bar: int, end_bar: int) -> dict:
    """Set the cycle's left/right locators to the downbeats of start_bar/end_bar.
    Pure AX value-steps — focus-independent (does NOT bring Logic forward).
    Does not change the cycle on/off state; the caller can toggle that."""
    if end_bar <= start_bar:
        raise ValueError(f"end_bar ({end_bar}) must be greater than start_bar ({start_bar})")
    start_g, end_g = _locator_groups(app)
    s = _set_locator(start_g, start_bar)
    e = _set_locator(end_g, end_bar)
    return {"start_bar": s, "end_bar": e}


def set_cycle_enabled(app, on: bool) -> bool:
    """Turn cycle (loop) mode on/off via the Control Bar's Cycle checkbox.
    AXPress is focus-independent — no foreground. Returns the requested state."""
    cb = axui.find(
        app,
        lambda e: axui.role(e) == "AXCheckBox" and axui.attr(e, "AXDescription") == "Cycle",
        maxdepth=40,
    )
    if cb is None:
        raise RuntimeError("Cycle toggle not found in the Control Bar")
    cur = bool(axui.attr(cb, AX.kAXValueAttribute))
    if cur != on:
        axui.press(cb)
    return on


def _tracks_window(app):
    return axui.find(
        app,
        lambda e: axui.role(e) == "AXWindow" and (axui.title(e) or "").endswith("- Tracks"),
        maxdepth=3,
    )


def _import_button(app):
    return axui.find(app, lambda e: axui.identifier(e) == "OKButton"
                     and axui.title(e) == "Import")


def import_midi(app, name: str) -> None:
    if not axui.menu_select(app, ["File", "Import", "MIDI File…"]):
        raise RuntimeError("could not open File ▸ Import ▸ MIDI File…")

    # Wait for the dialog (Import button present).
    okb = None
    for _ in range(20):
        time.sleep(0.15)
        okb = _import_button(app)
        if okb is not None:
            break
    if okb is None:
        raise RuntimeError("import dialog did not open")

    # Select the file by type-ahead (browser has focus). Clicking a column
    # cell proved unreliable; typing the name jumps to + selects it.
    keys.type_text(name)
    time.sleep(0.5)

    # Only press Import once it's enabled — otherwise the dialog stays open
    # (modal) and any later AX call hangs. Bail + cancel if selection failed.
    okb = _import_button(app)
    enabled = bool(axui.attr(okb, AX.kAXEnabledAttribute)) if okb else False
    if not enabled:
        cancel = axui.find(app, lambda e: axui.identifier(e) == "CancelButton")
        if cancel is not None:
            axui.press(cancel)
        raise RuntimeError(
            f"could not select {name!r} (Import stayed disabled) — cancelled dialog"
        )
    axui.press(okb)
    time.sleep(0.6)

    # Confirm the dialog actually closed before doing anything else.
    if _import_button(app) is not None:
        cancel = axui.find(app, lambda e: axui.identifier(e) == "CancelButton")
        if cancel is not None:
            axui.press(cancel)
        raise RuntimeError("import dialog stayed open after pressing Import")


def select_track(app, name: str) -> None:
    """Select a track by clicking its LANE (empty workspace) rather than its
    header. The lane click selects the track AND focuses the workspace, which
    is required for a region paste (a header click only focuses the track
    list, where ⌘V does nothing). It moves the playhead — callers re-set it."""
    win = _tracks_window(app) or app
    f = axui.find(
        win,
        lambda e: axui.role(e) == "AXTextField"
        and axui.attr(e, "AXDescription") == "name"
        and axui.attr(e, AX.kAXValueAttribute) == name,
        maxdepth=40,
    )
    if f is None:
        raise RuntimeError(f"track header for {name!r} not found")
    fr = axui.frame(f)  # (x, y, w, h) of the name field
    if fr is None:
        raise RuntimeError(f"no frame for track {name!r}")
    # Click well to the right of the header, into the empty workspace lane,
    # on this track's row.
    axui.click_point(fr[0] + 1100, fr[1] + fr[3] / 2)
    time.sleep(0.3)


def _bar_value(app) -> float:
    b = _slider(app, "bar")
    return float(axui.attr(b, AX.kAXValueAttribute)) if b is not None else -1.0


def ensure_cycle_off(app) -> None:
    """Cycle mode makes Record jump to the cycle locators instead of the
    playhead. Turn it off (toggle 'C') if the Cycle indicator reads on."""
    ind = axui.find(app, lambda e: axui.attr(e, "AXDescription") == "Cycle", maxdepth=40)
    val = axui.attr(ind, AX.kAXValueAttribute) if ind is not None else 0
    if val:  # 0/None == off
        keys.press_named("c")
        time.sleep(0.2)


def select_region(app, region_name: str) -> None:
    """Select a region by clicking its name label in the workspace (a single
    click selects it without moving the playhead). Needed before ⌥⌘E export."""
    win = _tracks_window(app) or app
    r = axui.find(
        win,
        lambda e: axui.role(e) == "AXTextField"
        and axui.attr(e, "AXDescription") == region_name
        and not axui.attr(e, AX.kAXValueAttribute),  # region label: value is None
        maxdepth=40,
    )
    if r is None:
        raise RuntimeError(f"region labelled {region_name!r} not found in workspace")
    axui.click_element(r)
    time.sleep(0.3)


def select_track_header(app, name: str) -> None:
    """Select a track by single-clicking its header name (does NOT move the
    playhead). Enough to make it the record target."""
    win = _tracks_window(app) or app
    f = axui.find(
        win,
        lambda e: axui.role(e) == "AXTextField"
        and axui.attr(e, "AXDescription") == "name"
        and axui.attr(e, AX.kAXValueAttribute) == name,
        maxdepth=40,
    )
    if f is None:
        raise RuntimeError(f"track header for {name!r} not found")
    axui.click_element(f)
    time.sleep(0.3)


def quantize_selected_region(app, division: str = "1/16 Note") -> str:
    """Set the SELECTED region's non-destructive Region Quantize (inspector) to
    `division`. Logic's MIDI export honours this, so it cleanly snaps the ~0.1-
    beat real-time record offset to the grid. Requires Logic frontmost with the
    Inspector open and a region selected. Self-verifying: returns the value the
    popup reads back. Anchors on the 'Quantize' label popup and takes its right-
    hand neighbour (the value control) so it survives inspector layout shifts."""
    popups = axui.find_all(app, lambda e: axui.role(e) == "AXPopUpButton", maxdepth=40)
    label = next(
        (e for e in popups if axui.attr(e, AX.kAXValueAttribute) == "Quantize"), None
    )
    if label is None:
        raise RuntimeError("Quantize label popup not found (Inspector open? region selected?)")
    lfr = axui.frame(label)
    value_popup, best = None, 1e9
    for e in popups:
        fr = axui.frame(e)
        if fr and abs(fr[1] - lfr[1]) < 4 and fr[0] > lfr[0] and fr[0] < best:
            best, value_popup = fr[0], e
    if value_popup is None:
        raise RuntimeError("Quantize value popup not found next to its label")
    axui.press(value_popup)
    time.sleep(0.4)
    menu = axui.find(value_popup, lambda e: axui.role(e) == "AXMenu", maxdepth=3) \
        or axui.find(app, lambda e: axui.role(e) == "AXMenu", maxdepth=40)
    item = next((c for c in axui.children(menu) if axui.title(c) == division), None) \
        if menu else None
    if item is None:
        keys.press_named("escape")
        raise RuntimeError(f"Quantize menu item {division!r} not found")
    axui.press(item)
    time.sleep(0.3)
    return axui.attr(value_popup, AX.kAXValueAttribute)


def stream_write(notes: list[dict], target_track: str, bar: int, bpm: float = 120.0,
                 quantize: str | None = "1/16 Note", transport=None) -> dict:
    """Record `notes` onto `target_track` at `bar` by streaming them via IAC
    while Logic records — no import/cut/paste, lands on the armed track.

    `transport(action)` starts/stops the transport ('record'/'stop'). Defaults
    to MMC, but the worker injects the MCU surface buttons (focus-independent
    and the proven-reliable path)."""
    from . import midiport

    if transport is None:
        transport = lambda action: midiport.send_mmc(action)

    app = axui.app_element()
    if app is None:
        raise RuntimeError("Logic not running")
    keys.activate()
    time.sleep(0.3)

    # NOTE: caller is responsible for cycle mode being off — if it's on, Record
    # jumps to the cycle locators instead of the playhead.
    # Lane-click selects the target track (and focuses the workspace). It moves
    # the playhead, so set it afterwards.
    select_track(app, target_track)
    set_playhead(app, bar)

    out = midiport.open_output("IAC")

    # Start recording via the surface (focus-independent), not a synthetic R —
    # sidesteps the post-export bug where R/space leak to Finder instead of
    # reaching Logic. VERIFY it started (the playhead must move).
    b0 = _bar_value(app)
    transport("record")
    recording = False
    for _ in range(8):
        time.sleep(0.2)
        if abs(_bar_value(app) - b0) > 0.02:  # playhead moved -> transport running
            recording = True
            break
    if not recording:
        try:
            out.close_port()
        except Exception:
            pass
        raise RuntimeError("recording did not start (MMC record had no effect)")

    # Wait until the playhead reaches the target bar (covers the count-in),
    # then stream.
    started_at = None
    for _ in range(80):
        b = _bar_value(app)
        if b >= bar - 0.05:
            started_at = b
            break
        time.sleep(0.1)
    midiport.stream_notes(out, notes, bpm)
    time.sleep(0.3)
    transport("stop")  # focus-independent stop (no synthetic space)
    try:
        out.close_port()
    except Exception:
        pass

    # Auto-quantize the just-recorded (now-selected) region to snap the real-
    # time record offset to the grid. Non-fatal: a recording is never lost if
    # the inspector control can't be reached.
    quantized = None
    if quantize:
        keys.activate()
        time.sleep(0.3)
        try:
            quantized = quantize_selected_region(app, quantize)
        except Exception as exc:
            quantized = f"skipped: {exc}"

    return {"track": target_track, "bar": bar, "note_count": len(notes),
            "record_started_bar": started_at, "quantized": quantized}


def write_back(name: str, target_track: str, bar: float) -> dict:
    app = axui.app_element()
    if app is None:
        raise RuntimeError("Logic not running")
    keys.activate()
    time.sleep(0.3)

    # Import lands the region on a throwaway track at the current playhead;
    # we cut it and paste it where we actually want it, so the pre-import
    # playhead is irrelevant.
    import_midi(app, name)
    keys.press_named("x", ["cmd"])  # cut imported region
    time.sleep(0.3)
    select_track(app, target_track)  # lane-click: selects track + focuses workspace
    got = set_playhead(app, bar)  # reliable absolute set, AFTER the lane click
    keys.press_named("v", ["cmd"])  # paste at playhead on the selected track
    time.sleep(0.3)
    return {"imported": name, "track": target_track, "bar": bar, "playhead": got}
