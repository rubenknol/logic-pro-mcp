"""On-machine smoke tests. Run from a terminal WITH Accessibility permission,
with Logic Pro open.

    PYTHONPATH=python .venv/bin/python python/smoke.py find
    PYTHONPATH=python .venv/bin/python python/smoke.py transport
    PYTHONPATH=python .venv/bin/python python/smoke.py export /tmp/lpm/region.mid
"""

import sys
import time


def main() -> None:
    cmd = sys.argv[1] if len(sys.argv) > 1 else "find"
    from logic import keys

    if cmd == "find":
        # Does macOS see Logic, and can we bring it to the front?
        ok = keys.activate()
        print(f"activate Logic (com.apple.logic10): {ok}")
        if not ok:
            print("-> Logic not found by that bundle id; tell Claude.")

    elif cmd == "transport":
        # Should start playback; run again to stop. Watch the playhead.
        print("activating Logic + sending spacebar in 1s...")
        keys.activate()
        time.sleep(1.0)
        keys.press_named("space")
        print("sent. Did the playhead start/stop?")

    elif cmd == "export":
        # Select a REGION in Logic FIRST (click it so it has a white border).
        from logic import export_region, smf

        print("exporting selected region (watch for the Save dialog)...")
        path = export_region.export_selection("region.mid")
        print(f"saved -> {path}")
        time.sleep(0.3)
        data = smf.read(path)
        print(f"parsed {data['note_count']} notes @ {data['bpm']} bpm")
        for n in data["notes"][:12]:
            print(f"  pitch {n['pitch']:>3}  beat {n['start_beat']:>6}  "
                  f"len {n['dur_beats']:>5}  vel {n['velocity']:>3}  ch {n['channel']}")

    elif cmd == "axdump":
        # Select a region, run this; it opens the save panel and dumps the
        # text fields + buttons AX can see, so we can calibrate the export.
        from logic import axui

        keys.activate()
        time.sleep(0.3)
        keys.press_named("e", ["cmd", "option"])
        time.sleep(1.0)
        app = axui.app_element()
        fields = axui.find_all(app, lambda e: axui.role(e) == "AXTextField")
        buttons = axui.find_all(app, lambda e: axui.role(e) == "AXButton")
        print(f"text fields ({len(fields)}):")
        for f in fields:
            print("   ", axui.describe(f))
        print(f"buttons ({len(buttons)}):")
        for b in buttons:
            t = axui.title(b)
            if t:
                print("   ", axui.describe(b))

    elif cmd == "importdump":
        # Opens File ▸ Import ▸ MIDI File… via the AX menu, then dumps the
        # open panel's buttons + how files appear, so we can script selection.
        from logic import axui

        app = axui.app_element()
        keys.activate()
        time.sleep(0.3)
        ok = axui.menu_select(app, ["File", "Import", "MIDI File…"])
        print(f"menu_select File>Import>MIDI File…: {ok}")
        time.sleep(1.0)
        buttons = axui.find_all(app, lambda e: axui.role(e) == "AXButton")
        print("buttons with titles:")
        for b in buttons:
            t = axui.title(b)
            if t:
                print("   ", axui.describe(b))
        # Show how region.mid appears (cell/row/text) so we can select it.
        hits = axui.find_all(
            app, lambda e: axui.attr(e, __import__("ApplicationServices").kAXValueAttribute) == "region.mid"
        )
        print(f"elements valued 'region.mid' ({len(hits)}):")
        for h in hits:
            print("   ", axui.describe(h))

    elif cmd == "demo":
        # Read selected region -> add snare backbeat (beats 2 & 4) -> record to bar 5.
        from logic import axui, export_region, smf, write_region

        app = axui.app_element()
        keys.activate()
        time.sleep(0.3)
        write_region.select_region(app, "SoCal Kit")  # ensure it's selected for ⌥⌘E
        src = export_region.export_selection("region.mid", verbose=False)
        data = smf.read(src)
        print("read:", [(n["pitch"], round(n["start_beat"], 2)) for n in data["notes"]])
        ch = data["notes"][0]["channel"] if data["notes"] else 0
        notes = list(data["notes"])
        for sb in (1.0, 3.0):  # snare (38) on beats 2 and 4
            notes.append({"pitch": 38, "start_beat": sb, "dur_beats": 0.25,
                          "velocity": 105, "channel": ch})
        notes.sort(key=lambda n: (n["start_beat"], n["pitch"]))
        print(f"transformed -> {len(notes)} notes (kick + snare backbeat)")
        r = write_region.stream_write(notes, "SoCal Kit", 5, data["bpm"])
        print("recorded:", r)

    elif cmd == "streamwrite":
        # Record region.mid's notes onto a track at a bar via IAC streaming.
        # Usage: streamwrite "SoCal Kit" 5
        from logic import smf, write_region

        track = sys.argv[2] if len(sys.argv) > 2 else "SoCal Kit"
        bar = int(sys.argv[3]) if len(sys.argv) > 3 else 5
        data = smf.read("region.mid")
        print(f"streaming {data['note_count']} notes -> {track!r} at bar {bar}")
        r = write_region.stream_write(data["notes"], track, bar, data["bpm"])
        print("done:", r)

    elif cmd == "diag2":
        # After a lane-click, does set_playhead move the REAL playhead?
        # Read the 'Playhead thumb' indicator (convertible to a bar).
        import ApplicationServices as AX

        from logic import axui, write_region

        K, C = 16492674416640, 148434069749760  # thumb units per bar / offset
        def thumb_bar(app):
            t = axui.find(app, lambda e: axui.attr(e, "AXDescription") == "Playhead thumb", maxdepth=40)
            v = axui.attr(t, AX.kAXValueAttribute) if t else None
            return None if v is None else round((v - C) / K, 3)

        app = axui.app_element()
        keys.activate()
        time.sleep(0.3)
        write_region.select_track(app, "SoCal Kit")  # lane click
        print("after lane-click: playhead bar =", thumb_bar(app))
        got = write_region.set_playhead(app, 5)
        print(f"after set_playhead(5): slider={got}, real playhead bar = {thumb_bar(app)}")

    elif cmd == "tracks":
        # List arrange tracks in order (AX), to see how many exist + names.
        from logic import axui, write_region

        app = axui.app_element()
        win = write_region._tracks_window(app) or app
        names = axui.find_all(win, lambda e: axui.role(e) == "AXTextField"
                              and axui.attr(e, "AXDescription") == "name", maxdepth=40)
        import ApplicationServices as AX
        print(f"arrange tracks ({len(names)}):")
        for i, n in enumerate(names):
            print(f"  {i}: {axui.attr(n, AX.kAXValueAttribute)!r}")

    elif cmd == "steptest":
        # Probe set_value semantics on the 'bar' slider: ask for bar 2 a few
        # times and watch how it moves.
        import ApplicationServices as AX

        from logic import axui

        app = axui.app_element()
        keys.activate()
        time.sleep(0.3)
        b = axui.find(app, lambda e: axui.role(e) == "AXSlider"
                      and axui.attr(e, "AXDescription") == "bar", maxdepth=40)
        print("start:", axui.attr(b, AX.kAXValueAttribute))
        for i in range(6):
            axui.set_value(b, 2.0)
            time.sleep(0.15)
            print(f"  after set_value(2.0) #{i+1}:", axui.attr(b, AX.kAXValueAttribute))

    elif cmd == "setph":
        # Absolute playhead set via double-click+type. Usage: setph 7
        from logic import axui, write_region

        bar = int(sys.argv[2]) if len(sys.argv) > 2 else 7
        app = axui.app_element()
        keys.activate()
        time.sleep(0.3)
        got = write_region.set_playhead(app, bar)
        print(f"asked bar {bar}, slider reads {got}  {'OK' if abs(float(got)-bar)<0.01 else 'MISMATCH'}")

    elif cmd == "phtest":
        # Does setting the 'bar' slider actually MOVE the playhead? Watch the
        # read-only 'Playhead thumb' indicator before/after.
        import ApplicationServices as AX

        from logic import axui

        app = axui.app_element()
        keys.activate()
        time.sleep(0.3)
        thumb = axui.find(app, lambda e: axui.attr(e, "AXDescription") == "Playhead thumb", maxdepth=40)
        bar_sl = axui.find(app, lambda e: axui.role(e) == "AXSlider"
                           and axui.attr(e, "AXDescription") == "bar", maxdepth=40)
        before = axui.attr(thumb, AX.kAXValueAttribute) if thumb else None
        print("playhead thumb before:", before, " bar slider:", axui.attr(bar_sl, AX.kAXValueAttribute))
        axui.set_value(bar_sl, 9.0)
        time.sleep(0.5)
        after = axui.attr(thumb, AX.kAXValueAttribute) if thumb else None
        print("playhead thumb after :", after, " bar slider:", axui.attr(bar_sl, AX.kAXValueAttribute))
        print("MOVED" if before != after else "DID NOT MOVE")

    elif cmd == "scene":
        # Read the whole timeline: export all MIDI tracks, parse, summarize.
        from logic import export_region, smf

        def to_bar(beat):
            if beat is None:
                return "-"
            return f"{int(beat // 4) + 1}.{beat % 4 + 1:g}"  # bar.beat (4/4)

        path = export_region.export_all_midi("project.mid", verbose=False)
        data = smf.read_multitrack(path)
        print(f"timeline @ {data['bpm']} bpm, {data['track_count']} non-empty MIDI tracks:")
        for t in data["tracks"]:
            print(f"  {t['name']!r}: {t['note_count']} notes, "
                  f"bars {to_bar(t['first_beat'])}–{to_bar(t['last_beat'])}")
            pitches = sorted({n['pitch'] for n in t['notes']})
            if pitches:
                print(f"      pitches: {pitches}")

    elif cmd == "pastetest":
        # Diagnose paste focus: select track, set playhead, report focused
        # element, then paste whatever is on the clipboard. Usage: pastetest "SoCal Kit" 7
        from logic import axui, write_region

        track = sys.argv[2] if len(sys.argv) > 2 else "SoCal Kit"
        bar = float(sys.argv[3]) if len(sys.argv) > 3 else 7.0
        app = axui.app_element()
        keys.activate()
        time.sleep(0.3)
        write_region.select_track(app, track)
        foc = axui.focused(app)
        print("focused after select_track:", axui.describe(foc) if foc else None)
        write_region.set_playhead(app, bar)
        keys.press_named("v", ["cmd"])
        time.sleep(0.3)
        print("pasted (check Logic)")

    elif cmd == "writeback":
        # Import region.mid and place it on a target track at a bar.
        # Usage: writeback "SoCal Kit" 7
        from logic import write_region

        track = sys.argv[2] if len(sys.argv) > 2 else "SoCal Kit"
        bar = float(sys.argv[3]) if len(sys.argv) > 3 else 7.0
        print(f"writing region.mid -> track {track!r} at bar {bar}")
        r = write_region.write_back("region.mid", track, bar)
        print("done:", r)

    elif cmd == "esc":
        keys.activate()
        time.sleep(0.2)
        keys.press_named("escape")
        print("sent escape")

    elif cmd == "playhead":
        # Set the transport 'bar' slider and report. Usage: playhead <bar>
        from logic import axui

        bar = float(sys.argv[2]) if len(sys.argv) > 2 else 5.0
        app = axui.app_element()
        bar_sl = axui.find(app, lambda e: axui.role(e) == "AXSlider"
                           and axui.attr(e, "AXDescription") == "bar", maxdepth=40)
        beat_sl = axui.find(app, lambda e: axui.role(e) == "AXSlider"
                            and axui.attr(e, "AXDescription") == "beat", maxdepth=40)
        if not bar_sl:
            print("no 'bar' slider found")
            return
        import ApplicationServices as AX
        before = axui.attr(bar_sl, AX.kAXValueAttribute)
        axui.set_value(bar_sl, bar)
        if beat_sl:
            axui.set_value(beat_sl, 1.0)
        time.sleep(0.3)
        after = axui.attr(bar_sl, AX.kAXValueAttribute)
        print(f"bar slider: {before} -> {after} (asked {bar})")

    elif cmd == "cancel":
        # Press any visible Cancel button (dismiss a stuck panel).
        from logic import axui

        app = axui.app_element()
        btn = axui.find(app, lambda e: axui.role(e) == "AXButton"
                        and axui.identifier(e) == "CancelButton")
        print("cancel:", axui.press(btn) if btn else "no CancelButton found")

    elif cmd == "fields":
        # Deep probe for the transport position display. Logic's toolbar is
        # deeply nested, so go wide/deep and show anything that looks like a
        # position (digits / role text-ish), plus window list.
        import re

        from logic import axui

        app = axui.app_element()
        wins = axui.children(app)
        print(f"windows ({len(wins)}):")
        for w in wins:
            print("   ", axui.describe(w))

        roles = {"AXTextField", "AXStaticText", "AXValueIndicator", "AXSlider"}
        hits = axui.find_all(app, lambda e: axui.role(e) in roles, maxdepth=40)
        print(f"\ntext-ish elements ({len(hits)}):")
        for h in hits:
            val = axui.attr(h, __import__("ApplicationServices").kAXValueAttribute)
            desc = axui.attr(h, "AXDescription")
            if (isinstance(val, str) and re.search(r"\d", val)) or desc:
                print(f"    {axui.role(h)} id={axui.identifier(h)!r} "
                      f"desc={desc!r} value={val!r}")

    else:
        print(__doc__)


if __name__ == "__main__":
    main()
