"""Drive Logic's MIDI export to a known path (selection or whole project).

Flow (Logic 11.2.2 / macOS 15.6):
  - Selection:  ⌥⌘E                              -> "Save MIDI File as:" panel
  - All tracks: File ▸ Export ▸ All MIDI Tracks…  -> same panel
  Then via Accessibility (ids found by dumping the tree):
        filename field  id='saveAsNameTextField'
        save button     id='OKButton'

Folder strategy: we DON'T navigate (AX-driven Go-to-Folder won't confirm).
The panel remembers its last folder; we always save the basename into a known
scratch dir (repo root), so the output path is deterministic.

Requires Accessibility permission for the host process.
"""

from __future__ import annotations

import os
import time

import ApplicationServices as AX

from . import axui, keys

SETTLE = 0.6

# Repo root: logic/ -> python/ -> <root>. The save panel defaults here.
SCRATCH_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))


def _by_id(app, ident):
    return axui.find(app, lambda e: axui.identifier(e) == ident)


def _save_panel_to(app, name: str, verbose: bool) -> str:
    """Once a "Save MIDI File as:" panel is open, save the basename to
    SCRATCH_DIR and return the full path."""
    path = os.path.join(SCRATCH_DIR, name)
    if os.path.exists(path):
        os.remove(path)  # avoid the "replace existing?" sheet

    field = save = None
    for _ in range(20):
        time.sleep(0.15)
        field = _by_id(app, "saveAsNameTextField")
        save = _by_id(app, "OKButton")
        if field is not None and save is not None:
            break
    if field is None or save is None:
        raise RuntimeError("save panel not found (is a region selected for ⌥⌘E?)")

    axui.set_value(field, name)
    time.sleep(0.2)
    if verbose:
        print(f"  filename: {axui.attr(field, AX.kAXValueAttribute)!r} -> {SCRATCH_DIR}")
    # Dismiss with a REAL click (not AXPress): AXPress leaves Logic with no
    # key window afterwards, so subsequent keystrokes (transport!) die.
    if not axui.click_element(save):
        axui.press(save)
    time.sleep(SETTLE)

    replace = axui.find(
        app, lambda e: axui.role(e) == "AXButton" and axui.title(e) == "Replace"
    )
    if replace is not None:
        axui.press(replace)
        time.sleep(SETTLE)

    if not os.path.exists(path):
        raise RuntimeError(f"export did not produce {path}")
    return path


def export_selection(name: str = "region.mid", verbose: bool = True) -> str:
    """Export the selected region(s) to SCRATCH_DIR/<name>."""
    name = os.path.basename(name)
    app = axui.app_element()
    if app is None:
        raise RuntimeError("Logic not running (com.apple.logic10 not found)")
    keys.activate()
    time.sleep(0.3)
    keys.press_named("e", ["cmd", "option"])  # ⌥⌘E
    return _save_panel_to(app, name, verbose)


def export_all_midi(name: str = "project.mid", verbose: bool = True) -> str:
    """Export ALL MIDI tracks (the whole arrangement) to SCRATCH_DIR/<name>."""
    name = os.path.basename(name)
    app = axui.app_element()
    if app is None:
        raise RuntimeError("Logic not running (com.apple.logic10 not found)")
    keys.activate()
    time.sleep(0.3)
    if not axui.menu_select(app, ["File", "Export", "All MIDI Tracks as MIDI File…"]):
        raise RuntimeError("could not open File ▸ Export ▸ All MIDI Tracks as MIDI File…")
    return _save_panel_to(app, name, verbose)
