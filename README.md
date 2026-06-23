# logic-pro-mcp

An MCP server that lets an AI assistant operate **Apple Logic Pro** — transport,
mixing, a full Mackie Control surface, playhead positioning, and MIDI region
read/write.

## Why it exists

Logic is the least scriptable major DAW: no AppleScript API and no plugin SDK
that reaches project data. This server stitches together the macOS channels that
*do* work — and deliberately favours the ones that **don't force Logic to the
foreground**:

- **MMC over MIDI** for transport (play/stop/record in the background).
- **Mackie Control (MCU) over MIDI** for the mixer and control surface —
  channels addressed by number, like real hardware.
- **Accessibility (AX) value reads/sets** for playhead position (focus-independent).
- **SMF round-trip + IAC streaming** for reading and writing region note data.

## Architecture

```
Claude ⇄ MCP server (TypeScript) ⇄ JSON-RPC over stdio ⇄ Python worker
        src/index.ts  src/bridge.ts                       python/worker.py
                                                            ├── logic/mcu.py          Mackie Control surface (persistent)
                                                            ├── logic/mcu_protocol.py MCU byte map + codecs
                                                            ├── logic/midiport.py     MMC + IAC streaming (rtmidi)
                                                            ├── logic/write_region.py playhead + record-to-track
                                                            ├── logic/export_region.py region export (AX)
                                                            ├── logic/smf.py          SMF read/write (mido)
                                                            ├── logic/axui.py         Accessibility helpers
                                                            └── logic/keys.py         CGEvent keys (fallback)
```

TypeScript owns only the MCP protocol. **Python owns all MIDI and macOS-native
work**, and is testable standalone via `python/cli.py` and `python/mcudev.py`.

## Supported operations

- **Transport** — play / stop / record over MMC (background, no foreground).
- **Tracks** — list all channels (numbered, scanned across banks) with live
  state: arm, mute, solo, select, fader, pan, meter.
- **Track control** — arm / mute / solo / select any channel by number.
- **Mixing** — set volume (precise), pan, or center-pan, per channel or master.
- **Surface** — read full control-surface state (faders, V-pots, meters,
  timecode, lit buttons) and press any Mackie button with modifiers.
- **Playhead** — read position and go-to-bar via AX (focus-independent).
- **MIDI content** — read the selected region or whole timeline as note data;
  record notes onto a track at a bar (IAC streaming); write notes to a `.mid`.

## Installation

```bash
npm install
python3 -m venv .venv && .venv/bin/pip install -r python/requirements.txt
npm run build
```

**macOS setup:**

1. Grant **Accessibility** permission to the worker's host process
   (System Settings ▸ Privacy & Security ▸ Accessibility).
2. Create two **IAC Driver** buses in Audio MIDI Setup: `IAC Driver MCU Cmd`
   and `IAC Driver MCU Fb`, plus `IAC Driver Bus 1` for note streaming.
3. In Logic ▸ Settings ▸ MIDI: enable **MMC input** ("Listen to MMC Input"),
   add a **Mackie Control** surface using `MCU Cmd` as Input and `MCU Fb` as
   Output, and filter both MCU buses out of track inputs.

**Register with an MCP client** — point it at `node /ABSOLUTE/PATH/dist/index.js`
and set `LOGIC_MCP_PYTHON=/ABSOLUTE/PATH/.venv/bin/python` so the worker uses the
venv. (`dist/` is gitignored — run `npm run build` after cloning.)
