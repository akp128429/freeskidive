"""Turn validated actions into real CGEvent input, with speed profiles and an abort flag."""
from __future__ import annotations

import subprocess
import sys
import threading

import config
from safety import normalize_keys

IS_MAC = sys.platform == "darwin"
EVENT_TAG = 0x46464C4C  # marks our own events so they never trigger the Esc+Esc kill switch

# US ANSI virtual key codes
KEYCODES = dict(zip("asdfghjklzxcvbqweryt", [0, 1, 2, 3, 5, 4, 38, 40, 37, 6, 7, 8, 9, 11, 12, 13, 14, 15, 16, 17]))
KEYCODES.update({"1": 18, "2": 19, "3": 20, "4": 21, "5": 23, "6": 22, "7": 26, "8": 28, "9": 25, "0": 29,
                 "o": 31, "u": 32, "i": 34, "p": 35, "n": 45, "m": 46, "=": 24, "-": 27, "[": 33, "]": 30, "'": 39,
                 ";": 41, "\\": 42, ",": 43, "/": 44, ".": 47, "`": 50, "return": 36, "tab": 48, "space": 49,
                 "delete": 51, "escape": 53, "left": 123, "right": 124, "down": 125, "up": 126, "home": 115,
                 "end": 119, "pageup": 116, "pagedown": 121, "forwarddelete": 117, "f1": 122, "f2": 120, "f3": 99,
                 "f4": 118, "f5": 96})
MODIFIERS = {"cmd": 1 << 20, "shift": 1 << 17, "alt": 1 << 19, "ctrl": 1 << 18, "fn": 1 << 23}


class Aborted(Exception):
    pass


def parse_hotkey(keys) -> tuple[int, int]:
    names = normalize_keys(keys)
    flags, code = 0, None
    for name in names:
        if name in MODIFIERS:
            flags |= MODIFIERS[name]
        elif name in KEYCODES and code is None:
            code = KEYCODES[name]
        else:
            raise ValueError(f"Unsupported key combination: {'+'.join(names)}")
    if code is None:
        raise ValueError("A hotkey needs one non-modifier key.")
    return code, flags


class Executor:
    def __init__(self, settings: dict, parser, overlay=lambda shapes, seconds: None):
        self.settings, self.parser, self.overlay = settings, parser, overlay
        self.abort = threading.Event()

    def _wait(self, seconds: float) -> None:
        if self.abort.wait(seconds) or self.abort.is_set():
            raise Aborted()

    def _post(self, event) -> None:
        import Quartz
        if self.abort.is_set():
            raise Aborted()
        Quartz.CGEventSetIntegerValueField(event, Quartz.kCGEventSourceUserData, EVENT_TAG)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, event)

    def _move(self, x: float, y: float, glide: float) -> None:
        import Quartz
        start = Quartz.CGEventGetLocation(Quartz.CGEventCreate(None))
        steps = max(1, int(glide / 0.016))
        for i in range(1, steps + 1):
            t = i / steps
            ease = t * t * (3 - 2 * t)
            point = (start.x + (x - start.x) * ease, start.y + (y - start.y) * ease)
            self._post(Quartz.CGEventCreateMouseEvent(None, Quartz.kCGEventMouseMoved, point, Quartz.kCGMouseButtonLeft))
            if glide:
                self._wait(0.016)

    def _click(self, x: float, y: float, button: str = "left", count: int = 1) -> None:
        import Quartz
        down, up, which = ((Quartz.kCGEventRightMouseDown, Quartz.kCGEventRightMouseUp, Quartz.kCGMouseButtonRight)
                           if button == "right" else
                           (Quartz.kCGEventLeftMouseDown, Quartz.kCGEventLeftMouseUp, Quartz.kCGMouseButtonLeft))
        for n in range(1, count + 1):
            events = [Quartz.CGEventCreateMouseEvent(None, kind, (x, y), which) for kind in (down, up)]
            for event in events:  # build both first so a button is never left held down
                Quartz.CGEventSetIntegerValueField(event, Quartz.kCGMouseEventClickState, n)
                Quartz.CGEventSetIntegerValueField(event, Quartz.kCGEventSourceUserData, EVENT_TAG)
            if self.abort.is_set():
                raise Aborted()
            for event in events:
                Quartz.CGEventPost(Quartz.kCGHIDEventTap, event)

    def _key(self, code: int, flags: int = 0) -> None:
        import Quartz
        for down in (True, False):
            event = Quartz.CGEventCreateKeyboardEvent(None, code, down)
            Quartz.CGEventSetFlags(event, flags)
            Quartz.CGEventSetIntegerValueField(event, Quartz.kCGEventSourceUserData, EVENT_TAG)
            Quartz.CGEventPost(Quartz.kCGHIDEventTap, event)

    def _type(self, text: str, interval: float) -> None:
        import Quartz
        for char in text:
            if self.abort.is_set():
                raise Aborted()
            if char == "\n":
                self._key(KEYCODES["return"])
            else:
                units = len(char.encode("utf-16-le")) // 2
                for down in (True, False):
                    event = Quartz.CGEventCreateKeyboardEvent(None, 0, down)
                    Quartz.CGEventSetFlags(event, 0)
                    Quartz.CGEventKeyboardSetUnicodeString(event, units, char)
                    Quartz.CGEventSetIntegerValueField(event, Quartz.kCGEventSourceUserData, EVENT_TAG)
                    Quartz.CGEventPost(Quartz.kCGHIDEventTap, event)
            self._wait(interval)

    def _refocus(self) -> str:
        """Input must land in the app that was observed (and approved), nowhere else."""
        import AppKit
        pid = self.parser.last.get("pid")
        if not pid:
            return ""
        front = lambda: AppKit.NSWorkspace.sharedWorkspace().frontmostApplication().processIdentifier()
        if front() != pid:
            app = AppKit.NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
            if app is None:
                return "The target app is no longer running."
            app.activateWithOptions_(AppKit.NSApplicationActivateIgnoringOtherApps)
            self._wait(0.5)
            if front() != pid:
                return "The front app changed, so I did not send any input."
        return ""

    def execute(self, action: dict) -> dict:
        try:
            return self._execute(action)
        except Aborted:
            return {"ok": False, "message": "Stopped by the user."}
        except (ValueError, KeyError, TypeError) as exc:
            return {"ok": False, "message": str(exc)}

    def _execute(self, action: dict) -> dict:
        kind = action.get("action")
        speed = config.SPEEDS.get(self.settings.get("speed"), config.SPEEDS["balanced"])
        if self.abort.is_set():
            raise Aborted()
        ok = lambda message: {"ok": True, "message": message}
        if kind == "wait":
            self._wait(1.5)
            return ok("Waited.")
        if not IS_MAC:
            return {"ok": False, "message": "Desktop control is only available on macOS."}
        if kind in ("open_app", "open_url"):
            if kind == "open_app":
                name = str(action.get("app") or action.get("text") or "")
                command = ["/usr/bin/open", "-a", name]
            else:
                url = str(action.get("url") or "")
                name = url if ":" in url else "https://" + url
                command = ["/usr/bin/open", name]
            if not name or name.startswith("-"):
                return {"ok": False, "message": "Nothing to open."}
            done = subprocess.run(command, capture_output=True, text=True, timeout=20)
            if done.returncode != 0:
                return {"ok": False, "message": done.stderr.strip() or f"Could not open {name}"}
            self._wait(max(1.2, speed["delay"]))
            return ok(f"Opened {name}")

        x, y = action.get("x"), action.get("y")
        if kind == "draw_overlay":
            self.overlay([{"type": "box", "x": x, "y": y, "text": str(action.get("text") or "Here")}], 4.0)
            return ok("Highlighted on screen.")

        import permissions
        if permissions.status("accessibility") != "granted":
            return {"ok": False, "message": "Accessibility permission is not granted."}
        problem = self._refocus()
        if problem:
            return {"ok": False, "message": problem}

        if kind in ("click", "double_click", "right_click"):
            if not isinstance(x, (int, float)) or not isinstance(y, (int, float)):
                return {"ok": False, "message": "No click position."}
            if speed["highlight"]:
                self.overlay([{"type": "target", "x": x, "y": y, "text": f"{kind.replace('_', ' ')}"}], speed["highlight"] + 0.2)
                self._wait(speed["highlight"])
            self._move(x, y, speed["glide"])
            self._click(x, y, "right" if kind == "right_click" else "left", 2 if kind == "double_click" else 1)
            message = f"Sent {kind} at ({int(x)}, {int(y)})."
        elif kind == "type":
            text = str(action.get("text") or "")
            if not text:
                return {"ok": False, "message": "No text to type."}
            self._type(text[:5000], speed["type_interval"])
            message = f"Typed {len(text[:5000])} characters."
        elif kind == "hotkey":
            code, flags = parse_hotkey(action.get("keys"))
            self._key(code, flags)
            message = "Pressed " + "+".join(normalize_keys(action.get("keys")))
        elif kind == "scroll":
            import Quartz
            amount = max(1, min(20, int(action.get("amount") or 5)))
            direction = str(action.get("direction") or "down").lower()
            vertical = {"up": amount, "down": -amount}.get(direction, 0)
            horizontal = {"left": amount, "right": -amount}.get(direction, 0)
            self._post(Quartz.CGEventCreateScrollWheelEvent(None, Quartz.kCGScrollEventUnitLine, 2, vertical, horizontal))
            message = f"Scrolled {direction}."
        else:
            return {"ok": False, "message": f"Unsupported action: {kind}"}
        self._wait(speed["delay"])
        return ok(message + " Check the screen to confirm the effect.")
