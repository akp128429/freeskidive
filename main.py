"""Freefall entry point.

  main.py             desktop app (UI, overlay, hotkeys)
  main.py --brain     the reasoning process (started automatically by the app)
  main.py --ui-smoke  build the UI, talk to the brain, print PASS/FAIL, exit (used by CI)
"""
from __future__ import annotations

import sys
import time

ESCAPE, DOUBLE_TAP_SECONDS = 53, 0.5
HOTKEY_MODS = {"cmd": 1 << 20, "shift": 1 << 17, "alt": 1 << 19, "ctrl": 1 << 18}


class KillSwitch:
    """Esc twice quickly, or the configured hotkey."""

    def __init__(self, stop, hotkey):
        self.stop, self.hotkey, self.last_escape = stop, hotkey, 0.0

    def key(self, code: int, flags: int, now: float) -> bool:
        from executor import KEYCODES
        from safety import normalize_keys
        if code == ESCAPE:
            fired = now - self.last_escape <= DOUBLE_TAP_SECONDS
            self.last_escape = 0.0 if fired else now
        else:
            names = normalize_keys(self.hotkey())
            wanted = sum(HOTKEY_MODS.get(n, 0) for n in set(names))
            main = next((n for n in names if n not in HOTKEY_MODS), None)
            held = flags & sum(HOTKEY_MODS.values())
            fired = bool(wanted) and KEYCODES.get(main) == code and held == wanted
        if fired:
            self.stop()
        return fired


def install_monitors(window) -> list:
    """Global monitors need the Accessibility permission to see keys in other apps."""
    if sys.platform != "darwin":
        return []
    import AppKit
    import Quartz
    from executor import EVENT_TAG

    switch = KillSwitch(window.stop_all, lambda: window.settings["kill_hotkey"])

    def handle(event):
        source = event.CGEvent()
        if source is not None and Quartz.CGEventGetIntegerValueField(source, Quartz.kCGEventSourceUserData) == EVENT_TAG:
            return
        if not event.isARepeat():
            switch.key(event.keyCode(), int(event.modifierFlags()), time.monotonic())

    def local(event):
        handle(event)
        return event

    mask = AppKit.NSEventMaskKeyDown
    return [AppKit.NSEvent.addGlobalMonitorForEventsMatchingMask_handler_(mask, handle),
            AppKit.NSEvent.addLocalMonitorForEventsMatchingMask_handler_(mask, local)]


def main() -> int:
    if "--brain" in sys.argv:
        import brain
        return brain.main()

    from PyQt6.QtCore import QTimer
    from PyQt6.QtWidgets import QApplication

    import ui

    app = QApplication(sys.argv)
    app.setApplicationName("Freefall")
    app.setQuitOnLastWindowClosed(False)
    app.setStyle("Fusion")
    window = ui.MainWindow()
    app.aboutToQuit.connect(window.client.close)
    monitors = install_monitors(window)

    if "--ui-smoke" in sys.argv:
        outcome = {"code": 1}

        def done(ok, result):
            passed = ok and result.get("status") == "ok" and result.get("llama")
            outcome["code"] = 0 if passed else 1
            print(("PASS" if passed else "FAIL") + f" app <-> brain: {result}", flush=True)
            window.shutdown()
            app.quit()

        window.client.request("ping", callback=lambda ok, r: window.post.emit(lambda: done(ok, r)))
        QTimer.singleShot(60_000, app.quit)
        app.exec()
        return outcome["code"]

    window.show()
    code = app.exec()
    del monitors
    return code


if __name__ == "__main__":
    sys.exit(main())
