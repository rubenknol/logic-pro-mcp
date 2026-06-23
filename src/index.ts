// logic-pro-mcp — MCP server entry point.
// Thin orchestration: tools validate input, then delegate to the Python
// worker (which owns all MIDI + macOS-native work). See python/worker.py.

import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { StdioServerTransport } from "@modelcontextprotocol/sdk/server/stdio.js";
import { z } from "zod";
import { PythonBridge } from "./bridge.js";

const bridge = new PythonBridge();

const server = new McpServer({
  name: "logic-pro-mcp",
  version: "0.1.0",
});

// --- Transport (synthetic key commands; Logic must be frontmost) ----------
server.tool(
  "logic_transport",
  "Control Logic's transport (play/stop/record) via key commands.",
  { action: z.enum(["play", "stop", "record"]) },
  async ({ action }) => {
    const r = await bridge.call("transport", { action });
    return { content: [{ type: "text", text: JSON.stringify(r) }] };
  }
);

// --- Read the SELECTED region's MIDI (live, fully automated) ---------------
// Select a region in Logic, then call this: it fires ⌥⌘E, drives the save
// panel via Accessibility, and returns the parsed note data. ✅ working.
server.tool(
  "midi_read_region",
  "Read the currently-selected Logic region: exports it via ⌥⌘E and returns " +
    "tempo-independent note data (pitch, start_beat, dur_beats, velocity, channel). " +
    "A region must be selected in Logic first.",
  {},
  async () => {
    const r = await bridge.call("region.export_and_read", {});
    return { content: [{ type: "text", text: JSON.stringify(r, null, 2) }] };
  }
);

// --- Write edited MIDI back to a .mid (SMF round-trip, WRITE half) ---------
// Produces a .mid ready to drag onto the target track (drop on the region's
// start bar to replace it in place — validated behaviour in Logic 11.2.2).
const NoteSchema = z.object({
  pitch: z.number().int(),
  start_beat: z.number(),
  dur_beats: z.number(),
  velocity: z.number().int().default(100),
  channel: z.number().int().default(9),
});

server.tool(
  "midi_write_region",
  "Write edited note data to a .mid for re-import into Logic.",
  {
    path: z.string(),
    notes: z.array(NoteSchema),
    ppq: z.number().int().default(480),
    bpm: z.number().default(120),
  },
  async ({ path, notes, ppq, bpm }) => {
    const r = await bridge.call("smf.write", { path, notes, ppq, bpm });
    return { content: [{ type: "text", text: JSON.stringify(r) }] };
  }
);

// --- Read the whole timeline (all MIDI tracks) -----------------------------
server.tool(
  "logic_scene",
  "Read the entire arrangement: every MIDI track with its notes and bar " +
    "ranges. Use this to see what's currently on the timeline.",
  {},
  async () => {
    const r = await bridge.call("region.scene", {});
    return { content: [{ type: "text", text: JSON.stringify(r, null, 2) }] };
  }
);

// --- Record notes onto a track (IAC streaming write) -----------------------
// Sets the playhead, arms the target track, records the notes in via a
// virtual MIDI port. Lands on the named track at the given bar. ✅ working.
server.tool(
  "midi_record_to_track",
  "Write notes into Logic by recording them onto a track at a bar (streams " +
    "via IAC while Logic records). Notes are tempo-independent beats. " +
    "Cycle mode must be off (the tool turns it off).",
  {
    track: z.string().describe("Exact track name, e.g. 'SoCal Kit'"),
    bar: z.number().int().describe("1-based bar to record at"),
    notes: z.array(NoteSchema),
    bpm: z.number().default(120),
  },
  async ({ track, bar, notes, bpm }) => {
    const r = await bridge.call("region.record_to_track", { track, bar, notes, bpm });
    return { content: [{ type: "text", text: JSON.stringify(r) }] };
  }
);

// --- Track list + state via the MCU control surface (MIDI, no Accessibility) -
server.tool(
  "logic_tracks",
  "List every channel as a NUMBERED list with live state (record-arm, mute, " +
    "solo, selected, fader, pan/V-pot, meter), scanned across all banks so " +
    "projects with more than 8 channels are covered. Tracks are addressed by " +
    "number (1-based), like a hardware control surface — there are no names. " +
    "The highest numbers are the output/master buses.",
  {},
  async () => {
    const r = await bridge.call("mcu.tracks", {});
    return { content: [{ type: "text", text: JSON.stringify(r, null, 2) }] };
  }
);

// --- Control a track over the MCU surface (focus-independent) ----------------
server.tool(
  "logic_track_control",
  "Toggle a track's record-arm/mute/solo, or select it, via the control " +
    "surface. 'track' is the 1-based channel number (the surface banks to it " +
    "automatically). These are toggles (arm/mute/solo flip state).",
  {
    track: z.number().int().min(1).describe("1-based channel number"),
    action: z.enum(["arm", "mute", "solo", "select"]),
  },
  async ({ track, action }) => {
    const r = await bridge.call(`mcu.${action}`, { track });
    return { content: [{ type: "text", text: JSON.stringify(r) }] };
  }
);

// --- Full surface state (everything the Mackie hardware would display) -------
server.tool(
  "logic_surface",
  "Read the complete control-surface state over MIDI: every channel (name, " +
    "value display, rec/mute/solo/select, fader, V-pot ring, meter), the master " +
    "fader, the timecode/position display, the current V-pot assignment, and all " +
    "lit buttons (play, cycle, click, automation modes, etc.).",
  {},
  async () => {
    const r = await bridge.call("mcu.surface", {});
    return { content: [{ type: "text", text: JSON.stringify(r, null, 2) }] };
  }
);

// --- Mixing: volume / pan via the surface ------------------------------------
server.tool(
  "logic_mixer",
  "Set a channel's volume/pan via the control surface. 'track' is the 1-based " +
    "channel number or 'master' (volume only). Actions: 'volume' (value 0.0-1.0 " +
    "of fader travel, precise); 'center' (reset pan to exact dead-center via " +
    "V-pot push); 'pan' (value 0=hard left .. 0.5=center .. 1=hard right, mapped " +
    "to Logic's 11-position pan ring — correct but coarse ~11 steps; use " +
    "'center' for an exact true-center).",
  {
    action: z.enum(["volume", "pan", "center"]),
    track: z.union([z.number().int().min(1), z.literal("master")]).describe("1-based channel number, or 'master'"),
    value: z.number().min(0).max(1).optional().describe("required for volume/pan; ignored for center"),
  },
  async ({ action, track, value }) => {
    let method: string, params: Record<string, unknown>;
    if (action === "volume") { method = "mcu.set_volume"; params = { track, level: value ?? 0.76 }; }
    else if (action === "center") { method = "mcu.center_pan"; params = { track }; }
    else { method = "mcu.set_pan"; params = { track, value: value ?? 0.5 }; }
    const r = await bridge.call(method, params);
    return { content: [{ type: "text", text: JSON.stringify(r) }] };
  }
);

// --- Press any MCU button (the "do anything a Mackie can" escape hatch) -------
server.tool(
  "logic_surface_button",
  "Press any Mackie Control button by name, optionally holding modifiers. " +
    "Buttons include transport (play/stop/record/rewind/forward), edit/global " +
    "(cycle/click/markers/nudge/drop/replace/solo), navigation (bank_left/" +
    "bank_right/channel_left/channel_right/flip/zoom/up/down/left/right/scrub), " +
    "assignment (track/send/pan/plugin/eq/instrument), automation (read_off/" +
    "write/trim/touch/latch/group), utility (save/undo/cancel/enter), and " +
    "function keys f1-f8. Modifiers: shift/option/control/alt.",
  {
    button: z.string().describe("MCU button name, e.g. 'play', 'cycle', 'save', 'f1'"),
    mods: z.array(z.string()).optional().describe("held modifiers: shift/option/control/alt"),
  },
  async ({ button, mods }) => {
    const r = await bridge.call("mcu.press", { button, mods: mods ?? [] });
    return { content: [{ type: "text", text: JSON.stringify(r) }] };
  }
);

// --- Playhead position read + go-to-bar (via AX, focus-independent) ----------
server.tool(
  "logic_position",
  "Read the current playhead position (bar and beat) from Logic's transport " +
    "display. Focus-independent — does not bring Logic to the foreground.",
  {},
  async () => {
    const r = await bridge.call("playhead.position", {});
    return { content: [{ type: "text", text: JSON.stringify(r) }] };
  }
);

server.tool(
  "logic_goto_bar",
  "Move the playhead to the downbeat of a given bar (1-based). Focus-" +
    "independent — does not bring Logic to the foreground. Returns the " +
    "resulting position.",
  { bar: z.number().int().min(1).describe("1-based bar number") },
  async ({ bar }) => {
    const r = await bridge.call("playhead.goto", { bar });
    return { content: [{ type: "text", text: JSON.stringify(r) }] };
  }
);

// --- Cycle (loop) locators (via AX, focus-independent) -----------------------
server.tool(
  "logic_cycle",
  "Read or set the cycle (loop) region. With no start/end, reads the current " +
    "locators. With start_bar and end_bar (1-based), sets the loop to span those " +
    "bars (downbeat to downbeat) and optionally turns cycle on/off via 'enable'. " +
    "Focus-independent — does not bring Logic to the foreground. Requires the " +
    "locators to be shown in the Control Bar LCD.",
  {
    start_bar: z.number().int().min(1).optional().describe("1-based start bar (left locator)"),
    end_bar: z.number().int().min(2).optional().describe("1-based end bar (right locator)"),
    enable: z.boolean().optional().describe("turn cycle mode on (true) or off (false)"),
  },
  async ({ start_bar, end_bar, enable }) => {
    if (start_bar === undefined && end_bar === undefined) {
      const r = await bridge.call("cycle.read", {});
      return { content: [{ type: "text", text: JSON.stringify(r) }] };
    }
    if (start_bar === undefined || end_bar === undefined) {
      return {
        content: [{ type: "text", text: JSON.stringify({ error: "provide both start_bar and end_bar to set the cycle" }) }],
        isError: true,
      };
    }
    const r = await bridge.call("cycle.set", { start_bar, end_bar, enable });
    return { content: [{ type: "text", text: JSON.stringify(r) }] };
  }
);

const transport = new StdioServerTransport();
await server.connect(transport);
process.stderr.write("logic-pro-mcp running on stdio\n");
