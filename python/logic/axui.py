"""Minimal Accessibility (AX) helpers for driving Logic's UI deterministically.

Used where blind keystrokes are too timing-sensitive (e.g. the save panel).
Requires Accessibility permission for the host process.
"""

from __future__ import annotations

import AppKit
import ApplicationServices as AX
import Quartz


def app_element(bundle_id: str = "com.apple.logic10", timeout: float = 4.0):
    apps = AppKit.NSRunningApplication.runningApplicationsWithBundleIdentifier_(bundle_id)
    if not apps:
        return None
    el = AX.AXUIElementCreateApplication(apps[0].processIdentifier())
    # Without this, an AX query made while Logic is modal/menu-tracking blocks
    # FOREVER. With it, the call returns an error after `timeout` seconds.
    AX.AXUIElementSetMessagingTimeout(el, timeout)
    return el


def attr(el, name):
    err, val = AX.AXUIElementCopyAttributeValue(el, name, None)
    return val if err == 0 else None


def children(el):
    val = attr(el, AX.kAXChildrenAttribute)
    return list(val) if val else []


def role(el):
    return attr(el, AX.kAXRoleAttribute)


def title(el):
    return attr(el, AX.kAXTitleAttribute)


def find(el, predicate, depth: int = 0, maxdepth: int = 14):
    """Depth-first search for the first element matching `predicate`."""
    if el is None or depth > maxdepth:
        return None
    try:
        if predicate(el):
            return el
    except Exception:
        pass
    for c in children(el):
        hit = find(c, predicate, depth + 1, maxdepth)
        if hit is not None:
            return hit
    return None


def find_all(el, predicate, depth: int = 0, maxdepth: int = 14, out=None):
    if out is None:
        out = []
    if el is None or depth > maxdepth:
        return out
    try:
        if predicate(el):
            out.append(el)
    except Exception:
        pass
    for c in children(el):
        find_all(c, predicate, depth + 1, maxdepth, out)
    return out


def _norm(s):
    return (s or "").replace("…", "...").rstrip(". ").strip().lower()


def child_with_title(el, t):
    """First child whose title matches `t` (ellipsis/trailing-dot insensitive)."""
    target = _norm(t)
    for c in children(el):
        if _norm(title(c)) == target:
            return c
    return None


def menu_select(app, titles, settle=0.35) -> bool:
    """Open a menu-bar path and press the leaf, e.g.
    menu_select(app, ["File", "Import", "MIDI File…"]). Pure AX, no mouse."""
    import time

    bar = attr(app, AX.kAXMenuBarAttribute)
    item = child_with_title(bar, titles[0])  # AXMenuBarItem
    if item is None:
        return False
    press(item)
    time.sleep(settle)
    for t in titles[1:]:
        menus = children(item)  # the open AXMenu
        if not menus:
            return False
        nxt = child_with_title(menus[0], t)
        if nxt is None:
            return False
        press(nxt)
        time.sleep(settle)
        item = nxt
    return True


def set_value(el, value) -> bool:
    return AX.AXUIElementSetAttributeValue(el, AX.kAXValueAttribute, value) == 0


def press(el) -> bool:
    return AX.AXUIElementPerformAction(el, AX.kAXPressAction) == 0


def identifier(el):
    return attr(el, "AXIdentifier")


def focused(app):
    """The element currently receiving keyboard input (e.g. an open sheet's
    text field) — avoids searching the whole tree for it."""
    return attr(app, AX.kAXFocusedUIElementAttribute)


def frame(el):
    """(x, y, w, h) in screen coords, or None."""
    pos = attr(el, AX.kAXPositionAttribute)
    size = attr(el, AX.kAXSizeAttribute)
    if pos is None or size is None:
        return None
    ok_p, p = AX.AXValueGetValue(pos, AX.kAXValueCGPointType, None)
    ok_s, s = AX.AXValueGetValue(size, AX.kAXValueCGSizeType, None)
    if not (ok_p and ok_s):
        return None
    return (p.x, p.y, s.width, s.height)


def click_point(x: float, y: float) -> None:
    down = Quartz.CGEventCreateMouseEvent(
        None, Quartz.kCGEventLeftMouseDown, (x, y), Quartz.kCGMouseButtonLeft)
    up = Quartz.CGEventCreateMouseEvent(
        None, Quartz.kCGEventLeftMouseUp, (x, y), Quartz.kCGMouseButtonLeft)
    Quartz.CGEventPost(Quartz.kCGHIDEventTap, down)
    Quartz.CGEventPost(Quartz.kCGHIDEventTap, up)


def double_click_point(x: float, y: float) -> None:
    for state in (1, 2):
        down = Quartz.CGEventCreateMouseEvent(
            None, Quartz.kCGEventLeftMouseDown, (x, y), Quartz.kCGMouseButtonLeft)
        Quartz.CGEventSetIntegerValueField(down, Quartz.kCGMouseEventClickState, state)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, down)
        up = Quartz.CGEventCreateMouseEvent(
            None, Quartz.kCGEventLeftMouseUp, (x, y), Quartz.kCGMouseButtonLeft)
        Quartz.CGEventSetIntegerValueField(up, Quartz.kCGMouseEventClickState, state)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, up)


def click_element(el, dx_frac: float = 0.5, dy_frac: float = 0.5) -> bool:
    """Single left-click at a fractional point inside the element's frame."""
    fr = frame(el)
    if fr is None:
        return False
    x = fr[0] + fr[2] * dx_frac
    y = fr[1] + fr[3] * dy_frac
    down = Quartz.CGEventCreateMouseEvent(
        None, Quartz.kCGEventLeftMouseDown, (x, y), Quartz.kCGMouseButtonLeft)
    up = Quartz.CGEventCreateMouseEvent(
        None, Quartz.kCGEventLeftMouseUp, (x, y), Quartz.kCGMouseButtonLeft)
    Quartz.CGEventPost(Quartz.kCGHIDEventTap, down)
    Quartz.CGEventPost(Quartz.kCGHIDEventTap, up)
    return True


def describe(el) -> str:
    return (f"{role(el)} id={identifier(el)!r} title={title(el)!r} "
            f"value={attr(el, AX.kAXValueAttribute)!r}")
