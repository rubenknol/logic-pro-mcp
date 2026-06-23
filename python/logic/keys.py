"""Synthetic key commands via CGEvent (Quartz).

Transport and editing are driven by Logic's key commands rather than MMC:
zero setup, no project-setting dependency. Logic must be the frontmost app
for the keystroke to land, so callers should activate() first.

(Posting to Logic's PID via CGEventPostToPid was tried to avoid the
foreground requirement, but Logic only dispatches key commands through its
responder chain while it is the active app — backgrounded, it ignores them.
For focus-independent transport use MMC over CoreMIDI; see midiport.py.)

Requires Accessibility permission for whatever process hosts this worker
(grant in System Settings > Privacy & Security > Accessibility).
"""

from __future__ import annotations

import Quartz
from AppKit import NSWorkspace, NSRunningApplication

# US-keyboard virtual keycodes for the few keys we need by default.
KEYCODES = {
    "space": 49,
    "return": 36,
    "r": 15,
    "escape": 53,
    "e": 14,  # Export Selection as MIDI File = ⌥⌘E
    "g": 5,   # Go to Folder in save panel = ⌘⇧G
    "a": 0,   # Select all (filename field)
    "x": 7,   # Cut
    "c": 8,   # Copy
    "v": 9,   # Paste
}

# CGEvent modifier flags
MODS = {
    "cmd": Quartz.kCGEventFlagMaskCommand,
    "shift": Quartz.kCGEventFlagMaskShift,
    "option": Quartz.kCGEventFlagMaskAlternate,
    "control": Quartz.kCGEventFlagMaskControl,
}


def activate(bundle_id: str = "com.apple.logic10") -> bool:
    """Bring Logic to the front so keystrokes are delivered to it."""
    apps = NSRunningApplication.runningApplicationsWithBundleIdentifier_(bundle_id)
    if not apps:
        return False
    apps[0].activateWithOptions_(1 << 1)  # NSApplicationActivateIgnoringOtherApps
    return True


def press(keycode: int, modifiers: list[str] | None = None) -> None:
    flags = 0
    for m in modifiers or []:
        flags |= MODS[m]
    down = Quartz.CGEventCreateKeyboardEvent(None, keycode, True)
    up = Quartz.CGEventCreateKeyboardEvent(None, keycode, False)
    if flags:
        Quartz.CGEventSetFlags(down, flags)
        Quartz.CGEventSetFlags(up, flags)
    Quartz.CGEventPost(Quartz.kCGHIDEventTap, down)
    Quartz.CGEventPost(Quartz.kCGHIDEventTap, up)


def press_named(name: str, modifiers: list[str] | None = None) -> None:
    press(KEYCODES[name], modifiers)


def type_text(text: str) -> None:
    """Type an arbitrary string into the focused field (e.g. a save-panel path).

    Uses CGEventKeyboardSetUnicodeString so we don't need per-character
    keycode mapping — works for paths, filenames, accented chars.
    """
    down = Quartz.CGEventCreateKeyboardEvent(None, 0, True)
    Quartz.CGEventKeyboardSetUnicodeString(down, len(text), text)
    Quartz.CGEventPost(Quartz.kCGHIDEventTap, down)
    up = Quartz.CGEventCreateKeyboardEvent(None, 0, False)
    Quartz.CGEventKeyboardSetUnicodeString(up, len(text), text)
    Quartz.CGEventPost(Quartz.kCGHIDEventTap, up)
