"""Complete Mackie Control Universal (MCU) protocol map + codecs.

Pure data and functions — no MIDI I/O, fully unit-testable. Grounded in the MCU
reverse-engineering spec (NicoG60/TouchMCU), with two corrections verified
empirically against Logic 11.2.2:
  - LED "on" velocity is 127 (the doc's "0xF7" is a typo — not a valid velocity).
  - Button release must be a real Note-Off (0x80), not Note-On vel 0, or Logic
    latches the state instead of toggling.

Everything is on MIDI channel 0 unless noted. Notes vs CCs never collide because
they are dispatched by status byte, even where the numbers coincide (e.g. note
0x30 = Channel-Left button vs CC 0x30 = V-pot ring display).
"""

from __future__ import annotations

# ---- Per-channel controls (value = base + channel, channel 0..7) ----
REC_BASE = 0x00          # notes 0x00..0x07
SOLO_BASE = 0x08         # notes 0x08..0x0F
MUTE_BASE = 0x10         # notes 0x10..0x17
SELECT_BASE = 0x18       # notes 0x18..0x1F
VPOT_PUSH_BASE = 0x20    # notes 0x20..0x27 (encoder push)
FADER_TOUCH_BASE = 0x68  # notes 0x68..0x6F faders, 0x70 master

VPOT_TURN_CC_BASE = 0x10   # CC 0x10..0x17  surface->host rotation (we SEND)
VPOT_RING_CC_BASE = 0x30   # CC 0x30..0x37  host->surface ring display (we READ)
JOG_CC = 0x3C              # CC, relative
DISPLAY_CC_BASE = 0x40     # CC 0x40..0x49 timecode digits, 0x4A/0x4B assignment

# Pitch-bend channel n = fader n (0..7); channel 8 = master fader.
MASTER_FADER_CH = 8

CHANNEL_BUTTON_BASES = {
    "rec": REC_BASE, "solo": SOLO_BASE, "mute": MUTE_BASE, "select": SELECT_BASE,
    "vpot_push": VPOT_PUSH_BASE,
}

# ---- Named single-note buttons (note bangs) ----
BUTTONS = {
    # V-pot assignment modes
    "track": 0x28, "send": 0x29, "pan": 0x2A, "plugin": 0x2B, "eq": 0x2C,
    "instrument": 0x2D,
    # fader bank / navigation
    "bank_left": 0x2E, "bank_right": 0x2F, "channel_left": 0x30,
    "channel_right": 0x31, "flip": 0x32, "global": 0x33,
    # function keys
    "f1": 0x36, "f2": 0x37, "f3": 0x38, "f4": 0x39, "f5": 0x3A, "f6": 0x3B,
    "f7": 0x3C, "f8": 0x3D,
    # global view sub-buttons
    "view_midi": 0x3E, "view_inputs": 0x3F, "view_audio": 0x40,
    "view_instruments": 0x41, "view_aux": 0x42, "view_busses": 0x43,
    "view_outputs": 0x44, "view_user": 0x45,
    # modifiers
    "shift": 0x46, "option": 0x47, "control": 0x48, "alt": 0x49,
    # automation modes
    "read_off": 0x4A, "write": 0x4B, "trim": 0x4C, "touch": 0x4D, "latch": 0x4E,
    "group": 0x4F,
    # utility
    "save": 0x50, "undo": 0x51, "cancel": 0x52, "enter": 0x53,
    # edit / global toggles
    "markers": 0x54, "nudge": 0x55, "cycle": 0x56, "drop": 0x57, "replace": 0x58,
    "click": 0x59, "solo": 0x5A,
    # transport
    "rewind": 0x5B, "forward": 0x5C, "stop": 0x5D, "play": 0x5E, "record": 0x5F,
    # navigation
    "up": 0x60, "down": 0x61, "left": 0x62, "right": 0x63, "zoom": 0x64,
    "scrub": 0x65,
    # status LEDs (host->surface feedback only)
    "smpte": 0x71, "beats": 0x72, "rude_solo": 0x73,
}
NOTE_TO_BUTTON = {note: name for name, note in BUTTONS.items()}

# Names of the 6 V-pot assignment modes, in order.
ASSIGNMENT_MODES = ("track", "send", "pan", "plugin", "eq", "instrument")


# ---- LED feedback decode (host->surface note velocity) ----
def led_state(velocity: int) -> str:
    """'on' (127), 'blink' (odd), or 'off' (0 / even)."""
    if velocity == 127:
        return "on"
    if velocity % 2 == 1:
        return "blink"
    return "off"


# ---- V-pot rotation we SEND (relative) ----
def vpot_turn_value(delta: int) -> int:
    """Encode a relative V-pot turn: +n clockwise -> 0x01..0x3F,
    -n counter-clockwise -> 0x41..0x7F. |delta| is the tick/speed count."""
    n = max(1, min(0x3F, abs(int(delta))))
    return n if delta >= 0 else (0x40 | n)


# ---- V-pot ring display we READ (host->surface) ----
def decode_vpot_ring(value: int) -> dict:
    """bit6 = center LED, bits5-4 = mode (0..3), bits3-0 = position (0..11)."""
    return {
        "center_led": bool(value & 0x40),
        "mode": (value >> 4) & 0x03,
        "position": value & 0x0F,
    }


# ---- Meter decode (host->surface channel pressure 0xD0) ----
def decode_meter(value: int) -> tuple[int, int]:
    """Returns (channel 0..7, level nibble 0..0xF). 0xE=set overload,
    0xF=clear overload, 0xC=0dB, lower = quieter."""
    return (value >> 4) & 0x0F, value & 0x0F


# ---- 7-segment display char decode (timecode/assignment) ----
def decode_7seg(value: int) -> tuple[str, bool]:
    """Returns (char, dot). bit6 = decimal point; low 6 bits map to ASCII:
    0..0x1F -> ASCII 64..95, 0x20..0x3F -> ASCII 32..63."""
    dot = bool(value & 0x40)
    c = value & 0x3F
    ascii_code = c + 64 if c < 0x20 else c
    ch = chr(ascii_code) if 32 <= ascii_code < 127 else " "
    return ch, dot


# ---- Channel button decode (host->surface or our echo) ----
def decode_channel_button(note: int):
    """If `note` is a per-channel button, return (kind, channel), else None."""
    for kind, base in CHANNEL_BUTTON_BASES.items():
        if base <= note < base + 8:
            return kind, note - base
    return None
