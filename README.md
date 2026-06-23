# logic-pro-mcp

An MCP server for automating **Apple Logic Pro** production — reading and
writing MIDI regions, transport control, and arrangement editing — from an AI
assistant.

## Why this is hard (and how we get around it)

Logic Pro is the least scriptable major DAW: **no AppleScript API, no plugin
SDK that reaches project data.** Region MIDI content is *not* exposed by the
macOS Accessibility API. So automation is a stitch of macOS-level channels:

| Channel | Latency | Used for |
|---|---|---|
| **CoreMIDI** (virtual port / MMC) | <1 ms | streaming notes into an armed track |
| **CGEvent** (synthetic key commands) | <2 ms | transport, editing, cutting, repeating |
| **Accessibility (AX)** | ~15 ms | reading track/transport state, locating UI |
| **AppleScript** | ~200 ms | app lifecycle only (open/save/bounce) |

The one thing none of this gives us is the actual notes in a region. We solve
that with a **Standard MIDI File round-trip**, validated on Logic 11.2.2 /
macOS 15.6:

- **Read:** select region → `File ▸ Export ▸ Selection as MIDI File` → parse
  the `.mid` (`mido`). The model now *sees* every note as beats/velocity.
- **Write:** edit notes in code → write a `.mid` → **drag onto the target
  track**. Dropping on a region's start bar **replaces it in place** (no delete
  step); dropping on an empty bar appends. This keeps the track's instrument.

## Architecture

```
Claude ⇄ MCP (TypeScript)  ⇄  JSON-RPC over stdio  ⇄  Python worker
   src/index.ts  src/bridge.ts          python/worker.py
                                          ├── logic/smf.py           mido — SMF read/write       ✅ working
                                          ├── logic/keys.py          pyobjc — CGEvent keys + typing
                                          ├── logic/export_region.py ⌥⌘E + save-panel automation  (read)
                                          ├── logic/write_region.py  import + cut/paste path     (write)
                                          └── logic/midiport.py      rtmidi — IAC streaming (fallback)
```

TypeScript owns only the MCP protocol. **Python owns all MIDI + macOS-native
work** and is fully testable standalone via `python/cli.py` — if it works
there, the MCP tool is a thin wrapper.

## Validated assumptions (Logic 11.2.2 / macOS 15.6)

- ✅ SMF export round-trips with intact timing/velocity/length and correct GM
  drum mapping (36=kick verified against a real export).
- ✅ Drag onto an existing software-instrument track keeps its instrument.
- ✅ Drop on occupied start bar = replace; empty bar = append.
- ✅ Export has a direct key command: **⌥⌘E** ("Selection as MIDI File"). The
  save panel is driven via Accessibility: filename field `id=saveAsNameTextField`,
  Save button `id=OKButton`. Setting a path-bearing name does NOT navigate, and
  AX-driven Go-to-Folder won't confirm (a set value isn't in "editing" state) —
  so we don't navigate: the panel remembers its folder and we save the basename
  into a known scratch dir. **READ works fully automated end-to-end.**
- ✅ **Write-back via IAC streaming** (the working path): set playhead → arm
  target track → Record → stream notes through IAC Bus 1 → stop. Lands on the
  armed track at the playhead. ~0.1-beat real-time offset → quantize to clean.
- ⚠️ **Cycle mode must be OFF** — when on, Record ignores the playhead and jumps
  to the cycle locators (with a 1-bar count-in). The tool forces it off.
- ⚠️ ⌘V paste lands at the **last workspace click**, NOT the playhead — which is
  why the import→cut→paste write path was abandoned for IAC streaming.
- ✅ IAC Driver Bus 1 visible to Logic as a MIDI input.
- ⚠️ Logic exports drums on channel 1, not 10 — preserve the source channel.

## Setup

```bash
npm install
python3 -m venv .venv && .venv/bin/pip install -r python/requirements.txt
npm run build
```

Grant **Accessibility** permission (System Settings ▸ Privacy & Security ▸
Accessibility) to whatever process hosts the worker, for key commands to land.

### Try the core without the MCP layer

```bash
.venv/bin/python python/cli.py read "Untitled 4.mid"
.venv/bin/python python/cli.py roundtrip "Untitled 4.mid" out.mid
```

### Register with an MCP client

Point the client at `node /ABSOLUTE/PATH/dist/index.js`. Set
`LOGIC_MCP_PYTHON=/ABSOLUTE/PATH/.venv/bin/python` so the worker uses the venv.

## Roadmap

**Milestone 1 — drum MIDI read+fix (WORKING end-to-end).** READ
(`midi_read_region`), full-timeline read (`logic_scene`), and WRITE
(`midi_record_to_track`, via IAC streaming) all work on real hardware. The
read→edit→write loop is closed. Remaining polish: auto-quantize the recorded
region to remove the ~0.1-beat streaming offset; clean up leftover empty
tracks from older code paths.

**Milestone 2 — transport + "repeat this chorus".** Cycle/marquee selection +
Arrangement-track region repeat via key commands; marker navigation.

**Milestone 3 — general MIDI iteration.** Read any instrument region, propose
edits, write back; humanize/quantize-with-feel helpers.

**Milestone 4 — real-time streaming write** (`logic/midiport.py`) as an
alternative to drag for generative passes into an armed track.

## Tools (current)

- `logic_transport` — play / stop / record
- `midi_read_region` — read the selected region's notes (⌥⌘E + AX save panel)
- `logic_scene` — read every MIDI track's notes + bar ranges (whole timeline)
- `midi_record_to_track` — write notes onto a track at a bar (IAC streaming)
- `midi_write_region` — low-level: write notes to a `.mid` file
