"""Mackie Control (MCU) over MIDI: bidirectional track control + state readback.

Logic talks MCU on two IAC buses, configured as a 'Mackie Control' control
surface (Logic Pro > Control Surfaces > Setup):
  - we SEND commands on   'IAC Driver MCU Cmd'  (the surface's Input Port)
  - we RECEIVE feedback on 'IAC Driver MCU Fb'   (the surface's Output Port)

This replaces the fragile Accessibility path for transport-adjacent control and
track/channel state. Logic pushes feedback (it doesn't answer queries), so to
read current state we trigger a refresh (e.g. re-select a channel) then drain.

Limits: the LCD scribble-strip truncates names to ~6-7 chars — pair with the
full names from the SMF export for identity. Channels are a bank of 8; the
bank/channel buttons page to the rest.
"""

from __future__ import annotations

import threading
import time

import rtmidi

from . import mcu_protocol as P

CMD_PORT = "IAC Driver MCU Cmd"
FB_PORT = "IAC Driver MCU Fb"

# Per-channel button note bases (from the protocol map).
REC_BASE, SOLO_BASE, MUTE_BASE, SELECT_BASE = (
    P.REC_BASE, P.SOLO_BASE, P.MUTE_BASE, P.SELECT_BASE)
BANK_LEFT, BANK_RIGHT = P.BUTTONS["bank_left"], P.BUTTONS["bank_right"]
CHAN_LEFT, CHAN_RIGHT = P.BUTTONS["channel_left"], P.BUTTONS["channel_right"]

# Sysex: Logic's MCU header + command bytes.
_MCU_HDR = [0x00, 0x00, 0x66, 0x14]
_LCD_WRITE = 0x12
# Connection handshake commands (Logic gates *input* on this — without it the
# surface stays "offline: Version (unknown)" and ignores our commands).
_HS_DEVICE_QUERY = 0x00      # host -> device
_HS_CONN_QUERY = 0x01        # device -> host (we send; may be unsolicited)
_HS_CONN_REPLY = 0x02        # host -> device
_HS_CONN_CONFIRM = 0x03      # device -> host
_SERIAL = [ord(c) for c in "LPMCP01"]   # 7 ASCII bytes, echoed by the host
_CHALLENGE = [0x01, 0x02, 0x03, 0x04]   # 4 bytes; host computes a response we ignore
_LCD_CELL = 7   # chars per channel cell on the scribble strip
_LCD_ROW = 56   # chars per row (7 x 8 channels)


def _open_out(name: str) -> rtmidi.MidiOut:
    o = rtmidi.MidiOut()
    idx = next((i for i, n in enumerate(o.get_ports()) if n == name), None)
    if idx is None:
        raise RuntimeError(f"MIDI out port {name!r} not found")
    o.open_port(idx)
    return o


def _open_in(name: str) -> rtmidi.MidiIn:
    o = rtmidi.MidiIn()
    idx = next((i for i, n in enumerate(o.get_ports()) if n == name), None)
    if idx is None:
        raise RuntimeError(f"MIDI in port {name!r} not found")
    o.open_port(idx)
    o.ignore_types(sysex=False, timing=True, active_sense=True)  # we want sysex
    return o


class MCU:
    def __init__(self):
        self.out = _open_out(CMD_PORT)
        self.inp = _open_in(FB_PORT)
        self.rec = [False] * 8
        self.solo = [False] * 8
        self.mute = [False] * 8
        self.select = [False] * 8
        self.fader = [0] * 9            # 8 channel faders + master (14-bit)
        self.vpot_ring = [None] * 8     # decoded V-pot ring per channel
        self.meter = [0] * 8            # meter level nibble (0..0xF) per channel
        self.leds = {}                  # button name -> 'on'|'off'|'blink'
        self._lcd = bytearray(b" " * 112)
        # Top row = channel names; bottom row = parameter/value display. Names
        # get their own buffer, updated by ALL top-row writes (incl. partial
        # single-cell renames). Transient button feedback also briefly lands in
        # the top row; the tracks_stable debounce waits it out for reads.
        self._namerow = bytearray(b" " * _LCD_ROW)
        self._valuerow = bytearray(b" " * _LCD_ROW)
        # Timecode/position (10 digits) + assignment (2 digits) 7-seg displays.
        self._display = bytearray(b" " * 12)

    # ---- connection ----
    def connect(self, settle: float = 0.6) -> None:
        """Announce the surface to Logic. Logic's 'Logic Control' module does NOT
        run the MCU challenge/response handshake — it treats a Host Connection
        Query as 'surface present' and responds by streaming a full state burst
        (LCD names, LED states, faders). We send the query and drain that burst
        so the state model is populated. (Version shows '(unknown)' in Logic —
        cosmetic; it does not gate command input.)"""
        self._send_sysex(_HS_CONN_QUERY, _SERIAL + _CHALLENGE)
        self.pump(settle)

    def _send_sysex(self, cmd: int, payload: list[int]) -> None:
        self.out.send_message([0xF0] + _MCU_HDR + [cmd] + payload + [0xF7])

    # ---- feedback ----
    def pump(self, duration: float = 0.4) -> None:
        """Drain feedback for `duration` seconds, updating the state model."""
        end = time.monotonic() + duration
        while time.monotonic() < end:
            m = self.inp.get_message()
            if not m:
                time.sleep(0.003)
                continue
            self._handle(m[0])

    def _handle(self, msg: list[int]) -> None:
        if not msg:
            return
        st = msg[0]
        if st == 0xF0:  # sysex
            if len(msg) >= 8 and list(msg[1:5]) == _MCU_HDR and msg[5] == _LCD_WRITE:
                self._handle_lcd(msg[6], msg[7:-1])
            return
        hi = st & 0xF0
        if hi == 0x90:  # note on -> LED / channel-button state
            self._handle_led(msg[1], msg[2])
        elif hi == 0x80:  # note off -> LED off
            self._handle_led(msg[1], 0)
        elif hi == 0xE0:  # pitch bend -> fader position (14-bit)
            ch = st & 0x0F
            if ch < len(self.fader):
                self.fader[ch] = (msg[2] << 7) | msg[1]
        elif hi == 0xB0:  # control change
            cc, val = msg[1], msg[2]
            if P.VPOT_RING_CC_BASE <= cc < P.VPOT_RING_CC_BASE + 8:
                self.vpot_ring[cc - P.VPOT_RING_CC_BASE] = P.decode_vpot_ring(val)
            elif P.DISPLAY_CC_BASE <= cc < P.DISPLAY_CC_BASE + 12:
                ch, _dot = P.decode_7seg(val)
                self._display[cc - P.DISPLAY_CC_BASE] = ord(ch) if ch else 0x20
        elif hi == 0xD0:  # channel pressure -> meter
            ch, level = P.decode_meter(msg[1])
            if ch < 8 and level <= 0xC:  # ignore overload set/clear flags (D/E/F)
                self.meter[ch] = level

    def _handle_lcd(self, off: int, payload: list[int]) -> None:
        for k, b in enumerate(payload):
            p = off + k
            if 0 <= p < len(self._lcd):
                self._lcd[p] = b
            if 0 <= p < _LCD_ROW:            # top row -> names
                self._namerow[p] = b
            elif _LCD_ROW <= p < 112:        # bottom row -> value/param display
                self._valuerow[p - _LCD_ROW] = b

    def _handle_led(self, note: int, velocity: int) -> None:
        cb = P.decode_channel_button(note)
        if cb:
            kind, ch = cb
            on = velocity == 127
            if kind == "rec":      self.rec[ch] = on
            elif kind == "solo":   self.solo[ch] = on
            elif kind == "mute":   self.mute[ch] = on
            elif kind == "select": self.select[ch] = on
            return
        name = P.NOTE_TO_BUTTON.get(note)
        if name:
            self.leds[name] = P.led_state(velocity)

    def names(self) -> list[str]:
        top = self._namerow.decode("ascii", "replace")
        return [top[i * _LCD_CELL:(i + 1) * _LCD_CELL].strip() for i in range(8)]

    def value_lines(self) -> list[str]:
        bot = self._valuerow.decode("ascii", "replace")
        return [bot[i * _LCD_CELL:(i + 1) * _LCD_CELL].strip() for i in range(8)]

    def snapshot(self) -> list[dict]:
        """Channels that look real: have a name, or any non-default state. (A
        truly empty bank slot is all-blank/all-false/fader 0 and is omitted.)"""
        names, values = self.names(), self.value_lines()
        out = []
        for i in range(8):
            active = (names[i] or self.rec[i] or self.solo[i] or self.mute[i]
                      or self.select[i] or self.fader[i] > 0)
            if active:
                ring = self.vpot_ring[i]
                out.append({"ch": i, "name": names[i],
                            "kind": "bus" if _is_bus(names[i]) else "track",
                            "rec": self.rec[i], "mute": self.mute[i],
                            "solo": self.solo[i], "sel": self.select[i],
                            "fader": self.fader[i], "value": values[i],
                            "vpot": ring["position"] if ring else None,
                            "meter": self.meter[i]})
        return out

    def timecode(self) -> str:
        """The 10-digit position/SMPTE display as Logic pushes it."""
        return self._display[:10].decode("ascii", "replace").strip()

    def assignment(self) -> str:
        """The 2-digit assignment display (shows the current V-pot mode code)."""
        return self._display[10:12].decode("ascii", "replace").strip()

    def surface_state(self) -> dict:
        """The complete surface state — everything the hardware would show."""
        return {
            "channels": self.snapshot(),
            "master_fader": self.fader[P.MASTER_FADER_CH],
            "timecode": self.timecode(),
            "assignment": self.assignment(),
            "leds": dict(self.leds),
        }

    # ---- commands ----
    def _press(self, note: int) -> None:
        """A button press = note-on vel 127 (press) then a PROPER note-off 0x80
        (release). Releasing with note-on vel 0 does NOT register as a release —
        Logic then treats the button as held and latches the state ON instead of
        toggling. Confirmed on Logic 11: 0x80 release toggles correctly."""
        self.out.send_message([0x90, note, 127])
        time.sleep(0.02)
        self.out.send_message([0x80, note, 0])

    def arm(self, ch: int) -> None:      self._press(REC_BASE + ch)
    def toggle_solo(self, ch: int) -> None:  self._press(SOLO_BASE + ch)
    def toggle_mute(self, ch: int) -> None:  self._press(MUTE_BASE + ch)
    def select_ch(self, ch: int) -> None:    self._press(SELECT_BASE + ch)

    def _button_note(self, button) -> int:
        if isinstance(button, int):
            return button
        try:
            return P.BUTTONS[button]
        except KeyError:
            raise ValueError(f"unknown MCU button: {button!r}")

    def press(self, button, mods=()) -> None:
        """Press any named MCU button (P.BUTTONS) or raw note, optionally while
        holding modifier buttons (e.g. mods=['shift']). Modifiers are held down
        around the press, mirroring real hardware chords."""
        note = self._button_note(button)
        mod_notes = [P.BUTTONS[m] for m in mods]
        for mn in mod_notes:
            self.out.send_message([0x90, mn, 127])
        self._press(note)
        for mn in reversed(mod_notes):
            self.out.send_message([0x80, mn, 0])

    def set_fader(self, ch: int, value14: int) -> None:
        """Move a fader to an absolute 14-bit position (0..16383). ch 8 = master."""
        v = max(0, min(16383, int(value14)))
        self.out.send_message([0xE0 | (ch & 0x0F), v & 0x7F, (v >> 7) & 0x7F])

    def vpot_turn(self, ch: int, delta: int) -> None:
        """Turn a V-pot by a relative amount (+CW / -CCW)."""
        self.out.send_message([0xB0, P.VPOT_TURN_CC_BASE + ch, P.vpot_turn_value(delta)])

    def vpot_push(self, ch: int) -> None:
        self._press(P.VPOT_PUSH_BASE + ch)

    def jog(self, delta: int) -> None:
        """Move the jog/scrub wheel by a relative amount."""
        self.out.send_message([0xB0, P.JOG_CC, P.vpot_turn_value(delta)])

    def refresh(self) -> None:
        """Nudge Logic to re-push state by paging banks right then left
        (net-zero), which forces a full LCD + LED redraw."""
        self._press(CHAN_RIGHT)
        self.pump(0.15)
        self._press(CHAN_LEFT)
        self.pump(0.25)

    def close(self) -> None:
        try:
            self.out.close_port()
        finally:
            self.inp.close_port()


def _squash(s: str) -> str:
    return "".join(s.lower().split())


def _is_bus(name: str) -> bool:
    """Heuristic: is this channel an output/master/aux bus rather than a track?
    Matches Logic's surface labels (names are truncated, e.g. 'St Out' for
    'Stereo Out', 'Master'). Best-effort — a track literally named like a bus
    could be misclassified."""
    n = " ".join(name.strip().lower().split())
    if not n:
        return False
    return (n == "master"
            or n.startswith(("st out", "stereo", "out", "output", "bus", "aux")))


class BankNavigator:
    """Number-based channel addressing over the 8-strip MCU window. No names —
    identity is POSITION (a real control surface shows numbers, not names).

    The crux: detect whether a bank/channel nav actually MOVED the window. On a
    real move Logic redraws the whole window (re-sends faders/LEDs/V-pots/
    scribble) — a big feedback burst — even if the channels' values are
    identical. At the ends, a clamped no-op press emits ~nothing. So we detect
    movement by the SIZE of the feedback burst, not by comparing values. This is
    robust for identical/duplicated channels, which value-comparison can't tell
    apart.

    Injected I/O for testability:
      read_strips() -> list of 8 strip state dicts
      nav(button)   -> press a nav button + settle (let the redraw arrive)
      activity()    -> monotonically increasing count of *structural* feedback
                       messages (faders/LEDs/V-pots/scribble; NOT meters/timecode)
    """

    MOVE_THRESHOLD = 4  # a window redraw is many msgs; a transient flash is few

    def __init__(self, read_strips, nav, activity):
        self._read_strips = read_strips
        self._nav = nav
        self._activity = activity

    def _moved(self, button: str) -> bool:
        before = self._activity()
        self._nav(button)
        return (self._activity() - before) >= self.MOVE_THRESHOLD

    def home(self, max_banks: int = 32) -> None:
        """Bank fully left until a press no longer redraws -> offset 0."""
        for _ in range(max_banks):
            if not self._moved("bank_left"):
                return

    def locate(self, index: int) -> int:
        """Strip index (0..7) for absolute 0-based channel `index`, banking from
        home and counting EFFECTIVE single-channel moves so Logic's end-clamp
        (which stops the window early) yields the correct strip."""
        self.home()
        offset = 0
        for _ in range(index):
            if self._moved("channel_right"):
                offset += 1
            else:
                break  # clamped at the right end
        strip = index - offset
        if not 0 <= strip < 8:
            raise ValueError(f"channel index {index} unreachable (offset {offset})")
        return strip

    def all_strips(self) -> list[dict]:
        """Every channel (absolute 0-based index + live state), left to right.
        Single-steps right, capturing each newly-revealed rightmost channel."""
        self.home()
        out = [dict(s, index=i) for i, s in enumerate(self._read_strips())]
        offset = 0
        for _ in range(512):
            if not self._moved("channel_right"):
                break
            offset += 1
            out.append(dict(self._read_strips()[7], index=offset + 7))
        return out


class MCUManager:
    """Long-lived MCU connection for the worker. Opens the ports once, listens
    via an rtmidi callback (no polling), keeps a thread-safe state model, and
    auto-answers Logic's handshake (device-query 0x00 -> 0x01; reply 0x02 ->
    0x03). Commands send a proper note-on/note-off pair. A real control surface
    stays connected for the whole session — so does this."""

    def __init__(self):
        self._m = MCU()
        self._lock = threading.Lock()
        self._last_rx = 0.0
        self._fb_count = 0   # structural-feedback counter (bank-move detector)
        self._stop = threading.Event()
        self._m.inp.set_callback(self._on_midi)
        self.announce()
        # Self-healing keepalive: if no feedback has arrived recently the
        # connection is likely dormant (Logic not up yet, or it dropped the
        # surface) — re-announce to (re)establish it. This is what lets the
        # order be "open Claude, then open Logic": the manager is already
        # listening and re-announcing when Logic finally initializes the surface.
        self._ka = threading.Thread(target=self._keepalive, daemon=True)
        self._ka.start()

    def _keepalive(self) -> None:
        while not self._stop.wait(4.0):
            if time.monotonic() - self._last_rx > 6.0:
                try:
                    self.announce()
                except Exception:
                    pass

    def _on_midi(self, event, data=None):
        msg, _dt = event
        if not msg:
            return
        self._last_rx = time.monotonic()
        # Count "structural" feedback (faders/LEDs/V-pots/scribble) but NOT
        # meters (channel pressure) or the timecode display, which stream on
        # their own. A bank move triggers a big structural burst; this is how
        # the navigator tells a real move from a clamped no-op.
        st = msg[0]
        hi = st & 0xF0
        is_meter = hi == 0xD0
        is_timecode = hi == 0xB0 and len(msg) > 1 and 0x40 <= msg[1] <= 0x4B
        if not is_meter and not is_timecode:
            self._fb_count += 1
        with self._lock:
            self._m._handle(msg)
        # Handshake: keep the connection alive without polling.
        if msg[0] == 0xF0 and list(msg[1:5]) == _MCU_HDR:
            cmd = msg[5]
            if cmd == _HS_DEVICE_QUERY:
                self._m._send_sysex(_HS_CONN_QUERY, _SERIAL + _CHALLENGE)
            elif cmd == _HS_CONN_REPLY:
                self._m._send_sysex(_HS_CONN_CONFIRM, _SERIAL)

    def announce(self) -> None:
        self._m._send_sysex(_HS_CONN_QUERY, _SERIAL + _CHALLENGE)

    def snapshot(self) -> list[dict]:
        with self._lock:
            return self._m.snapshot()

    def surface_state(self) -> dict:
        with self._lock:
            return self._m.surface_state()

    @staticmethod
    def _stable_key(snap: list[dict]):
        # Structure + toggle state, EXCLUDING fader (faders/meters jitter during
        # playback and would otherwise never settle).
        return tuple((d["ch"], d["name"], d["rec"], d["mute"], d["solo"], d["sel"])
                     for d in snap)

    def tracks_stable(self, timeout: float = 2.5, settle: float = 0.4) -> list[dict]:
        """A trustworthy read: nudge Logic to (re)push state, then wait until the
        snapshot has been UNCHANGED for `settle` seconds before returning — so a
        cold/just-connected read doesn't return a mid-burst, half-populated, or
        stale-name-row state. Times out to best-effort after `timeout`."""
        self.announce()  # ask Logic to re-push current state
        deadline = time.monotonic() + timeout
        last_key = None
        last_change = time.monotonic()
        snap = self.snapshot()
        while time.monotonic() < deadline:
            snap = self.snapshot()
            key = self._stable_key(snap)
            now = time.monotonic()
            if key != last_key:
                last_key, last_change = key, now
            elif snap and (now - last_change) >= settle:
                break  # non-empty and quiet for `settle` -> settled
            time.sleep(0.05)
        return snap

    # ---- channel addressing by NUMBER (position), banking as needed ----
    def _read_strips(self) -> list[dict]:
        """The 8 visible strips with their RELIABLE live state (no LCD names —
        those flash-pollute; identity is the channel number)."""
        with self._lock:
            m = self._m
            return [{"rec": m.rec[i], "mute": m.mute[i], "solo": m.solo[i],
                     "sel": m.select[i], "fader": m.fader[i],
                     "vpot": (m.vpot_ring[i] or {}).get("position"),
                     "meter": m.meter[i]}
                    for i in range(8)]

    def _nav(self, button: str) -> None:
        """Press a bank/channel nav button and wait for Logic's redraw burst to
        arrive (so the structural-feedback counter reflects whether it moved)."""
        self._m.press(button)
        time.sleep(0.35)

    def _activity(self) -> int:
        return self._fb_count

    def _navigator(self) -> BankNavigator:
        return BankNavigator(self._read_strips, self._nav, self._activity)

    def all_tracks(self) -> list[dict]:
        """Every channel (1-based number + live state), left to right — covers
        projects with more than 8 channels by banking across the surface."""
        chans = self._navigator().all_strips()
        for c in chans:
            c["track"] = c.pop("index") + 1   # 1-based channel number
        return chans

    def _locate(self, track) -> int:
        """Strip index (0..7) for 1-based channel `track`, banking the surface so
        that strip IS the target. Identity is the number — no names."""
        try:
            num = int(track)
        except (TypeError, ValueError):
            raise ValueError(f"address tracks by NUMBER (1-based); got {track!r}")
        if num < 1:
            raise ValueError("track number is 1-based (must be >= 1)")
        return self._navigator().locate(num - 1)

    # channel actions (track = 1-based channel number)
    def arm(self, track):     self._m.arm(self._locate(track))
    def solo(self, track):    self._m.toggle_solo(self._locate(track))
    def mute(self, track):    self._m.toggle_mute(self._locate(track))
    def select(self, track):  self._m.select_ch(self._locate(track))

    # full surface controls
    def press(self, button, mods=()):
        """Press any MCU button by name (transport, banking, assignment,
        function keys, automation, utility, ...) with optional modifiers."""
        self._m.press(button, mods)

    def assignment_mode(self, mode: str):
        """Set what the V-pots edit: one of P.ASSIGNMENT_MODES."""
        if mode not in P.ASSIGNMENT_MODES:
            raise ValueError(f"mode must be one of {P.ASSIGNMENT_MODES}")
        self._m.press(mode)

    def set_volume(self, track, level: float):
        """Set a channel fader to `level` (0.0..1.0 of fader travel)."""
        self._m.set_fader(self._locate(track), round(max(0.0, min(1.0, level)) * 16383))

    def set_master_volume(self, level: float):
        self._m.set_fader(P.MASTER_FADER_CH, round(max(0.0, min(1.0, level)) * 16383))

    def vpot_turn(self, track, delta: int):
        self._m.vpot_turn(self._locate(track), delta)

    def vpot_push(self, track):
        self._m.vpot_push(self._locate(track))

    def jog(self, delta: int):
        self._m.jog(delta)

    def set_pan(self, track, value: float) -> int | None:
        """Set pan via the V-pot. value 0.0 (hard left) .. 0.5 (center) .. 1.0
        (hard right). Logic's pan ring uses positions 1..11 (1=L, 6=center,
        11=R; 0 = no LED), so map into that range. Selects Pan assignment mode
        first so the V-pots actually edit pan."""
        self._m.press("pan")
        time.sleep(0.1)
        strip = self._locate(track)
        target = 1 + round(max(0.0, min(1.0, value)) * 10)
        return self._converge_vpot(strip, target)

    def set_vpot_position(self, track, target: int) -> int | None:
        return self._converge_vpot(self._locate(track), target)

    def _converge_vpot(self, strip: int, target: int, max_steps: int = 140) -> int | None:
        """Converge a V-pot (already-located strip) to ring `position` (0..11) by
        stepping and reading feedback — relative encoders can't be set absolutely,
        so we close the loop like the playhead slider. The ring is coarse (~12
        ticks per visible position), so an extreme can take ~70 single ticks."""
        cur = None
        for _ in range(max_steps):
            with self._lock:
                ring = self._m.vpot_ring[strip]
            cur = ring["position"] if ring else None
            if cur is not None and cur == target:
                return cur
            self._m.vpot_turn(strip, 1 if (cur is None or cur < target) else -1)
            time.sleep(0.03)
        return cur

    def close(self) -> None:
        self._stop.set()
        try:
            self._m.inp.cancel_callback()
        except Exception:
            pass
        self._m.close()
