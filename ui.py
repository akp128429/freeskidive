"""Main window and controller. All widget work happens on the Qt thread via the `post` signal."""
from __future__ import annotations

import html
import os
import sys
import threading
import time
from urllib.parse import urlsplit

from PyQt6.QtCore import QEvent, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QGuiApplication
from PyQt6.QtWidgets import (QApplication, QFileDialog, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
                             QMainWindow, QMessageBox, QPlainTextEdit, QStackedWidget, QTextBrowser, QVBoxLayout,
                             QWidget)

import config
import pages
import permissions
from brain_client import BrainClient
from executor import Executor
from llm_client import LOOPBACK
from overlay import Overlay, PillBar
from pages import ROLE, button, row
from screen_parser import ScreenParser
from voice_io import Listener, Speaker

IS_MAC = sys.platform == "darwin"

THEMES = {
    "light": {"bg": "#ffffff", "side": "#f2f2f5", "text": "#1c1d21", "muted": "#6b6e78", "field": "#f7f7f9", "line": "#dcdde3"},
    "dark": {"bg": "#1c1d21", "side": "#141518", "text": "#eeeef2", "muted": "#9a9da8", "field": "#26272d", "line": "#373941"},
}


def stylesheet(c: dict) -> str:
    return f"""
    QWidget{{background:{c['bg']};color:{c['text']};font-size:13px}}
    QWidget#side, QWidget#side QListWidget, QWidget#side QLabel{{background:{c['side']}}}
    QListWidget,QTextBrowser,QPlainTextEdit,QLineEdit,QComboBox{{background:{c['field']};border:1px solid {c['line']};
      border-radius:8px;padding:5px;selection-background-color:#4f6df5;selection-color:white}}
    QListWidget::item{{padding:5px;border-radius:6px}} QListWidget::item:selected{{background:#4f6df5;color:white}}
    QPushButton{{background:{c['field']};border:1px solid {c['line']};border-radius:8px;padding:6px 12px}}
    QPushButton:disabled{{color:{c['muted']}}}
    QPushButton#primary{{background:#4f6df5;border-color:#4f6df5;color:white}}
    QPushButton#stop{{background:#e5334b;border-color:#e5334b;color:white;font-weight:bold}}
    QLabel#title{{font-size:20px;font-weight:600;padding:4px 0}} QLabel#muted{{color:{c['muted']}}}
    """


class Composer(QPlainTextEdit):
    send = pyqtSignal()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            self.send.emit()
        else:
            super().keyPressEvent(event)


class MainWindow(QMainWindow):
    post = pyqtSignal(object)  # run a callable on the UI thread

    def __init__(self):
        super().__init__()
        self.settings = config.load_settings()
        self.post.connect(lambda fn: fn())
        self.busy = False
        self.conversation_id = None
        self.messages: list[dict] = []
        self.attachments: list[dict] = []
        self.plan_text = ""
        self.last_prompt = ""
        self.dialog: QMessageBox | None = None
        self.approval_voice_timer = QTimer(self, interval=120, timeout=self.poll_approval_voice)
        self.approval_voice_active = False
        self.hidden_for_task = False
        self.target = (None, "")

        self.overlay = Overlay()
        self.pill = PillBar(self.settings["speed"])
        self.listener, self.speaker = Listener(), Speaker()
        self.continuous_voice = False
        self.parser = ScreenParser(self.settings, self.target_app)
        self.executor = Executor(self.settings, self.parser,
                                 lambda shapes, seconds: self.post.emit(lambda: self.overlay.show_shapes(shapes, seconds)))
        self.client = BrainClient(lambda msg: self.post.emit(lambda: self.on_event(msg)), self.on_call)
        self.render_timer = QTimer(self, singleShot=True, interval=80, timeout=self.render)
        self.mic_timer = QTimer(self, interval=100, timeout=self.poll_mic)

        self.build()
        self.apply_theme()
        self.client.start()
        self.load_history()
        self.update_provider_label()
        if self.settings["show_pill"]:
            self.pill.present()

    # ---- layout ----------------------------------------------------------
    def build(self):
        self.setWindowTitle("Freefall")
        self.resize(1040, 680)
        root = QWidget()
        self.setCentralWidget(root)
        outer = QHBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)

        side = QWidget(objectName="side")
        side.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        side.setFixedWidth(230)
        side_layout = QVBoxLayout(side)
        side_layout.addWidget(button("+  New conversation", self.new_conversation, "primary"))
        self.nav = QListWidget()
        for name in ("Chat", "AI agents", "Tasks", "Automations", "Memory", "Models", "Settings"):
            self.nav.addItem(name)
        self.nav.setFixedHeight(230)
        side_layout.addWidget(self.nav)
        side_layout.addWidget(QLabel("Chat history"))
        self.search = QLineEdit(placeholderText="Search")
        self.search.textChanged.connect(lambda _: self.load_history())
        side_layout.addWidget(self.search)
        self.history = QListWidget()
        self.history.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.history.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.history.itemClicked.connect(self.open_conversation)
        side_layout.addWidget(self.history)
        side_layout.addWidget(button("Delete conversation", self.delete_conversation))
        outer.addWidget(side)

        self.stack = QStackedWidget()
        outer.addWidget(self.stack)
        chat = QWidget()
        layout = QVBoxLayout(chat)
        self.provider_label = QLabel(objectName="muted")
        layout.addWidget(self.provider_label)
        self.view = QTextBrowser()
        self.view.setOpenLinks(False)
        layout.addWidget(self.view, 1)
        self.status = QLabel("Ready", objectName="muted", wordWrap=True)
        layout.addWidget(self.status)
        layout.addLayout(row(button("Copy response", self.copy_response), button("Retry", self.retry), None))
        self.composer = Composer(placeholderText="Ask anything, or tell Freefall what to do on this Mac…")
        self.composer.setFixedHeight(76)
        self.composer.send.connect(self.send_clicked)
        layout.addWidget(self.composer)
        self.mic_button = button("Mic", self.toggle_mic)
        self.send_button = button("Send", self.send_clicked, "primary")
        self.stop_button = button("Stop", self.stop_all, "stop")
        layout.addLayout(row(self.mic_button, button("Screen", self.attach_screen), button("Attach file", self.attach_file),
                             None, self.stop_button, self.send_button))
        self.stack.addWidget(chat)
        self.pages = [pages.AgentsPage(self), pages.TasksPage(self), pages.AutomationsPage(self),
                      pages.MemoryPage(self), pages.ModelsPage(self), pages.SettingsPage(self)]
        for page in self.pages:
            self.stack.addWidget(page)
        self.nav.currentRowChanged.connect(self.show_page)
        self.nav.setCurrentRow(0)
        self.pages[2].refresh()

        self.pill.stop_clicked.connect(self.stop_all)
        self.pill.mic_clicked.connect(self.toggle_mic)
        self.pill.open_clicked.connect(self.bring_up)
        self.pill.command.connect(self.submit)
        self.pill.speed_changed.connect(lambda v: self.set_setting("speed", v))

    def show_page(self, index):
        self.stack.setCurrentIndex(index)
        if index > 0:
            self.pages[index - 1].refresh()

    def apply_theme(self):
        theme = self.settings["theme"]
        if theme == "system":
            dark = False
            if IS_MAC:
                import Foundation
                dark = Foundation.NSUserDefaults.standardUserDefaults().stringForKey_("AppleInterfaceStyle") == "Dark"
            theme = "dark" if dark else "light"
        QApplication.instance().setStyleSheet(stylesheet(THEMES[theme]))

    def set_setting(self, key, value):
        self.settings[key] = value
        config.save_settings(self.settings)
        if key == "theme":
            self.apply_theme()
        if key == "show_pill":
            self.pill.present() if value else self.pill.hide()

    # ---- brain plumbing ---------------------------------------------------
    def call(self, method, params=None, then=lambda r: None):
        def done(ok, result):
            then(result) if ok else self.set_status(str(result))
        self.client.request(method, params, lambda ok, r: self.post.emit(lambda: done(ok, r)))

    def provider_params(self) -> dict:
        kind = self.settings["provider"]
        params = {"kind": kind, **self.settings["providers"][kind]}
        if kind != "local":
            params["api_key"] = permissions.get_secret(kind)
        return params

    def update_provider_label(self):
        kind = self.settings["provider"]
        host = urlsplit(self.settings["providers"][kind].get("base_url", "")).hostname
        where = "LOCAL" if kind == "local" or host in LOOPBACK else "REMOTE"
        self.provider_label.setText(f"{where} AI · {config.PROVIDERS[kind]['label']} · {self.settings['providers'][kind]['model']}")

    def on_call(self, name: str, args: dict) -> dict:
        """Runs on a background thread."""
        if name == "approve":
            return {"approved": self.ask_approval(args.get("title", ""), args.get("detail", ""))}
        self.post.emit(self.hide_for_task)
        time.sleep(0.4)
        if name == "observe":
            try:
                return self.parser.observe(bool(args.get("vision")))
            except Exception as exc:
                return {"error": f"Screen reading failed: {exc}"}
        if name == "execute":
            result = self.executor.execute(args)
            if args.get("action") in ("open_app", "open_url"):
                self.target = (None, "")
            return result
        return {"ok": False, "message": "Unknown request"}

    def target_app(self):
        """The app to control: whatever is frontmost, or the last non-Freefall app."""
        import AppKit
        app = AppKit.NSWorkspace.sharedWorkspace().frontmostApplication()
        if app is not None and app.processIdentifier() != os.getpid():
            self.target = (app.processIdentifier(), str(app.localizedName()))
        return self.target

    def ask_approval(self, title: str, detail: str) -> bool:
        event, answer = threading.Event(), [False]

        def show():
            if self.executor.abort.is_set():
                event.set()
                return
            box = QMessageBox(QMessageBox.Icon.Warning, "Freefall — approval needed", title)
            box.setInformativeText(detail[:1500])
            box.setTextFormat(Qt.TextFormat.PlainText)
            allow = box.addButton("Allow once", QMessageBox.ButtonRole.AcceptRole)
            deny = box.addButton("Deny", QMessageBox.ButtonRole.RejectRole)
            box.setDefaultButton(deny)
            box.setEscapeButton(deny)
            box.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint)
            box.setInformativeText((detail[:1250] + "\\n\\nVoice approval: say “Yes, allow” or “No, deny”.")[:1500])

            def finished(_):
                answer[0] = box.clickedButton() is allow and not self.executor.abort.is_set()
                self.approval_voice_timer.stop()
                self.approval_voice_active = False
                if self.listener.recording:
                    self.listener.cancel()
                self.dialog = None
                event.set()

            box.finished.connect(finished)
            self.dialog = box
            self.activate()
            box.open()
            if permissions.status("microphone") == "granted" and permissions.status("speech") == "granted":
                try:
                    self.listener.start()
                    self.approval_voice_active = True
                    self.approval_voice_timer.start()
                    self.set_status("Approval needed — say “Yes, allow” or “No, deny”.")
                except Exception as exc:
                    self.set_status(f"Approval needed — voice unavailable: {exc}")

        self.post.emit(show)
        event.wait()
        time.sleep(0.3)
        return answer[0]

    def poll_approval_voice(self):
        """Listen only while an approval dialog is open; cannot grant macOS privacy permissions."""
        if not self.approval_voice_active or not self.dialog:
            self.approval_voice_timer.stop()
            return
        try:
            if self.listener.poll():
                self.approval_voice_timer.stop()
                self.approval_voice_active = False

                def recognized(text, error):
                    def apply():
                        if not self.dialog or self.executor.abort.is_set():
                            return
                        phrase = " ".join((text or "").lower().replace(".", " ").replace(",", " ").split())
                        yes = any(p in phrase for p in ("yes allow", "allow once", "haan allow", "haan karo", "approve"))
                        no = any(p in phrase for p in ("no deny", "deny", "cancel", "nahi", "mat karo", "stop"))
                        if yes or no:
                            label = "Allow once" if yes else "Deny"
                            target = next((button for button in self.dialog.buttons() if button.text() == label), None)
                            if target:
                                target.click()
                        else:
                            self.set_status("Not understood. Say “Yes, allow” or “No, deny”.")
                            self.restart_approval_voice()
                    self.post.emit(apply)
                self.listener.finish(recognized, self.settings["on_device_speech_only"])
        except Exception as exc:
            self.approval_voice_timer.stop()
            self.approval_voice_active = False
            self.set_status(f"Approval voice input failed: {exc}")

    def restart_approval_voice(self):
        if not self.dialog or self.executor.abort.is_set():
            return
        try:
            self.listener.start()
            self.approval_voice_active = True
            self.approval_voice_timer.start()
        except Exception:
            self.approval_voice_active = False

    def activate(self):
        if IS_MAC:
            import AppKit
            AppKit.NSApplication.sharedApplication().activateIgnoringOtherApps_(True)

    def hide_for_task(self):
        """Get out of the way before looking at or touching another app (repeated after approvals)."""
        if not (self.busy and IS_MAC):
            return
        import AppKit
        self.hidden_for_task = True
        self.pill.present()  # also marks it as not hideable, so STOP stays reachable
        application = AppKit.NSApplication.sharedApplication()
        if application.isActive():
            application.hide_(None)

    def bring_up(self):
        self.showNormal()
        self.raise_()
        self.activate()
        self.activateWindow()

    def on_event(self, msg):
        name = msg.get("name")
        if name == "token" and self.messages:
            self.messages[-1]["content"] += msg["text"]
            self.render_timer.start() if not self.render_timer.isActive() else None
        elif name == "status":
            self.set_status(msg["text"])
        elif name == "agent":
            self.set_status(f"{msg['agent']} is working…")
        elif name == "provider":
            self.conversation_id = msg.get("conversation_id")
            self.set_status(f"Using {'local' if msg.get('local') else 'remote'} AI: {msg['text']}")
        elif name in ("step", "plan") and self.messages:
            line = msg["text"] if name == "step" else "Plan: " + " → ".join(msg["steps"])
            self.messages[-1]["content"] += line + "\n"
            self.render()
        elif name == "download":
            self.pages[4].on_progress(msg["done"], msg["total"])
        elif name == "crashed":
            self.set_busy(False)
            self.set_status("The brain process stopped; it restarts on your next request.")

    # ---- chat --------------------------------------------------------------
    def set_status(self, text):
        self.status.setText(text)
        self.pill.set_status(text)

    def set_busy(self, busy):
        self.busy = busy
        self.send_button.setEnabled(not busy)

    def send_clicked(self):
        text = self.composer.toPlainText().strip()
        if text and not self.busy:
            self.composer.clear()
            self.submit(text)

    def submit(self, text: str):
        if self.busy:
            self.set_status("Still working. Press Stop first.")
            return
        if self.listener.recording:
            self.listener.cancel()
            self.mic_timer.stop()
        self.speaker.stop()
        self.executor.abort.clear()
        self.parser.last = {}  # never reuse a previous task's target app
        if IS_MAC:
            self.target_app()
        self.last_prompt = text
        attachments, self.attachments = self.attachments, []
        self.messages += [{"role": "user", "content": text}, {"role": "assistant", "content": ""}]
        self.set_busy(True)
        self.set_status("Thinking…")
        self.render()
        params = {"text": text, "conversation_id": self.conversation_id, "mode": self.settings["mode"],
                  "speed": self.settings["speed"], "attachments": attachments}
        try:
            params["provider"] = self.provider_params()
        except Exception as exc:
            self.finished(False, f"Keychain: {exc}")
            return
        self.client.request("run", params, lambda ok, r: self.post.emit(lambda: self.finished(ok, r)))

    def finished(self, ok, result):
        self.set_busy(False)
        if not self.messages:
            self.messages = [{"role": "assistant", "content": ""}]
        if ok:
            self.conversation_id = result["conversation_id"]
            self.messages[-1]["content"] = result["answer"]
            self.set_status("Ready")
            if self.settings["speak_replies"]:
                self.speaker.speak(result["answer"].split("\n\n")[0])
        else:
            self.messages[-1]["content"] += f"\n⚠ {result}"
            self.set_status(str(result))
        if self.hidden_for_task:
            self.hidden_for_task = False
            if ok:  # leave the app the task opened in front; the bar shows the outcome
                self.set_status("Done: " + result["answer"].split("\n")[0])
            else:
                self.bring_up()
            if not self.settings["show_pill"]:
                self.pill.hide()
                self.bring_up()
        self.render()
        self.load_history()
        if self.continuous_voice:
            QTimer.singleShot(900, self._resume_voice_after_reply)

    def _resume_voice_after_reply(self):
        """Resume hands-free listening after the AI has finished speaking."""
        if not self.continuous_voice or self.busy:
            return
        if self.speaker.proc and self.speaker.proc.poll() is None:
            QTimer.singleShot(500, self._resume_voice_after_reply)
            return
        self.start_listening()

    def stop_all(self):
        self.executor.abort.set()
        self.speaker.stop()
        self.listener.cancel()
        self.mic_timer.stop()
        self.approval_voice_timer.stop()
        self.approval_voice_active = False
        self.continuous_voice = False
        self.mic_button.setText("Mic")
        self.pill.mic.setText("Mic")
        self.overlay.clear()
        if self.dialog:
            self.dialog.reject()
        if self.busy:
            self.client.request("stop")
        self.set_status("Stopped")

    def retry(self):
        if self.last_prompt:
            self.submit(self.last_prompt)

    def copy_response(self):
        reply = next((m["content"] for m in reversed(self.messages) if m["role"] == "assistant"), "")
        QGuiApplication.clipboard().setText(reply)
        self.set_status("Copied")

    def render(self):
        parts = []
        for m in self.messages:
            who = "You" if m["role"] == "user" else "Freefall"
            body = html.escape(m["content"] or "…").replace("\n", "<br>")
            parts.append(f"<p><b>{who}</b><br>{body}</p>")
        self.view.setHtml("".join(parts) or "<p>Hello. Type a command, or press Mic and speak.</p>"
                          "<p>Try: <i>Open Safari and search for MacBook care tips</i></p>")
        self.view.verticalScrollBar().setValue(self.view.verticalScrollBar().maximum())

    def new_conversation(self):
        if not self.busy:
            self.conversation_id, self.messages, self.attachments = None, [], []
            self.nav.setCurrentRow(0)
            self.render()

    def load_history(self):
        def show(items):
            self.history.clear()
            for c in items:
                item = QListWidgetItem(c["title"])
                item.setData(ROLE, c["id"])
                self.history.addItem(item)
            if not self.messages:
                self.render()
        self.call("conversations.list", {"query": self.search.text()}, show)

    def open_conversation(self, item):
        if self.busy:
            return
        cid = item.data(ROLE)

        def show(messages):
            self.conversation_id, self.messages = cid, messages
            self.nav.setCurrentRow(0)
            self.render()
        self.call("conversations.messages", {"id": cid}, show)

    def delete_conversation(self):
        item = self.history.currentItem()
        if item and not self.busy and QMessageBox.question(self, "Delete", f"Delete '{item.text()}'?") \
                == QMessageBox.StandardButton.Yes:
            cid = item.data(ROLE)
            self.call("conversations.delete", {"id": cid}, lambda _: (
                self.new_conversation() if cid == self.conversation_id else None, self.load_history()))

    def attach_file(self):
        path, _ = QFileDialog.getOpenFileName(self, "Attach a text file")
        if not path:
            return
        try:
            with open(path, "rb") as fh:
                data = fh.read(200_000)
        except OSError as exc:
            self.set_status(str(exc))
            return
        if b"\0" in data[:4096]:
            self.set_status("Only text files can be attached.")
            return
        self.attachments.append({"name": os.path.basename(path), "content": data.decode("utf-8", "replace")})
        self.set_status(f"Attached {os.path.basename(path)}")

    def attach_screen(self):
        if not IS_MAC:
            self.set_status("Screen capture is only available on macOS.")
            return
        import AppKit
        AppKit.NSApplication.sharedApplication().hide_(None)

        def grab():
            try:
                obs = self.parser.observe(False)
            except Exception as exc:
                obs = {"error": str(exc)}

            def done():
                self.bring_up()
                if obs.get("error"):
                    self.set_status(obs["error"])
                    return
                text = "\n".join(e["label"] for e in obs["elements"] if e["label"])
                self.attachments.append({"name": f"screen text of {obs['front_app']}", "content": text})
                self.set_status(f"Screen text from {obs['front_app']} will be sent with your next message.")
            self.post.emit(done)

        QTimer.singleShot(600, lambda: threading.Thread(target=grab, daemon=True).start())

    # ---- voice -------------------------------------------------------------
    def toggle_mic(self):
        """Toggle hands-free voice mode; one click enables/disables the full session."""
        if self.continuous_voice:
            self.continuous_voice = False
            self.listener.cancel()
            self.mic_timer.stop()
            self.mic_button.setText("Mic")
            self.pill.mic.setText("Mic")
            self.set_status("Voice mode off")
            return
        for name in ("microphone", "speech"):
            state = permissions.status(name)
            if state == "not asked":
                permissions.request(name, lambda: self.post.emit(self.toggle_mic))
                return
            if state == "denied":
                self.set_status(f"{permissions.PERMISSIONS[name][0]} permission is denied. Enable it in Settings.")
                permissions.open_settings(name)
                return
        self.continuous_voice = True
        self.start_listening()

    def start_listening(self):
        """Start the next utterance while continuous voice mode remains enabled."""
        if not self.continuous_voice or self.busy or self.listener.recording:
            return
        try:
            self.listener.start()
        except RuntimeError as exc:
            self.continuous_voice = False
            self.mic_button.setText("Mic")
            self.pill.mic.setText("Mic")
            self.set_status(str(exc))
            return
        self.mic_button.setText("Voice ON · Listening")
        self.pill.mic.setText("Voice ON")
        self.set_status("Voice mode ON — listening. Press Voice ON to turn it off.")
        self.mic_timer.start()

    def poll_mic(self):
        if self.listener.poll():
            self.finish_mic()

    def finish_mic(self):
        self.mic_timer.stop()
        self.mic_button.setText("Voice ON · Processing" if self.continuous_voice else "Mic")
        self.pill.mic.setText("Voice ON" if self.continuous_voice else "Mic")
        self.set_status("Transcribing…")

        def done(text, error):
            def apply():
                if text:
                    self.submit(text)
                else:
                    self.set_status(error)
                    if self.continuous_voice:
                        QTimer.singleShot(700, self.start_listening)
            self.post.emit(apply)
        self.listener.finish(done, self.settings["on_device_speech_only"])

    def changeEvent(self, event):
        if event.type() == QEvent.Type.ActivationChange and self.isActiveWindow() and self.stack.currentIndex() == 6:
            self.pages[5].refresh()
        super().changeEvent(event)

    def shutdown(self):
        self.stop_all()
        self.client.close()
        self.pill.close()
        self.overlay.close()

    def closeEvent(self, event):
        self.shutdown()
        event.accept()
        QApplication.instance().quit()
