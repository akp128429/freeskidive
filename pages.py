"""Sidebar pages: agents, tasks, automations, memory, models and settings."""
from __future__ import annotations

import json
import time

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtWidgets import (QCheckBox, QComboBox, QFileDialog, QFormLayout, QHBoxLayout, QInputDialog, QLabel,
                             QLineEdit, QListWidget, QListWidgetItem, QMessageBox, QPlainTextEdit, QProgressBar,
                             QPushButton, QScrollArea, QVBoxLayout, QWidget)

import config
import permissions

ROLE = Qt.ItemDataRole.UserRole


def button(text, slot, name=""):
    b = QPushButton(text, objectName=name)
    b.clicked.connect(lambda _=False: slot())
    return b


def row(*widgets):
    box = QHBoxLayout()
    for w in widgets:
        box.addWidget(w) if w is not None else box.addStretch()
    return box


class Page(QWidget):
    title = ""

    def __init__(self, app):
        super().__init__()
        self.app = app
        self.layout_ = QVBoxLayout(self)
        self.layout_.addWidget(QLabel(self.title, objectName="title"))

    def call(self, method, params=None, then=lambda r: None):
        self.app.call(method, params, then)

    def refresh(self):
        pass


class AgentsPage(Page):
    title = "AI agents"

    def __init__(self, app):
        super().__init__(app)
        self.list = QListWidget(wordWrap=True)
        self.layout_.addWidget(QLabel("The right agent is picked automatically, and agents can hand off to each other."))
        self.layout_.addWidget(self.list)

    def refresh(self):
        def show(agents):
            self.list.clear()
            for a in agents:
                self.list.addItem(f"{a['name']} — {a['about']}\nTools: {', '.join(a['tools'])}")
        self.call("agents.list", then=show)


class TasksPage(Page):
    title = "Tasks and execution log"

    def __init__(self, app):
        super().__init__(app)
        self.list, self.detail = QListWidget(), QPlainTextEdit(readOnly=True)
        self.list.currentItemChanged.connect(self.open_task)
        self.layout_.addWidget(self.list)
        self.layout_.addWidget(self.detail)
        self.layout_.addLayout(row(None, button("Refresh", self.refresh), button("Clear history", self.clear)))

    def refresh(self):
        def show(tasks):
            self.list.clear()
            for t in tasks:
                when = time.strftime("%d %b %H:%M", time.localtime(t["created"]))
                item = QListWidgetItem(f"{when}  [{t['status']}]  {t['agent']} · {t['provider']} — {t['goal'][:90]}")
                item.setData(ROLE, t["id"])
                self.list.addItem(item)
        self.call("tasks.list", then=show)

    def open_task(self, item, _previous=None):
        if item:
            self.call("tasks.events", {"id": item.data(ROLE)}, lambda events: self.detail.setPlainText(
                "\n\n".join(f"{time.strftime('%H:%M:%S', time.localtime(e['created']))} {e['kind'].upper()}\n{e['detail']}"
                            for e in events)))

    def clear(self):
        if QMessageBox.question(self, "Clear history", "Delete all task history?") == QMessageBox.StandardButton.Yes:
            self.detail.clear()
            self.call("tasks.clear", then=lambda _: self.refresh())


class AutomationsPage(Page):
    title = "Automations"

    def __init__(self, app):
        super().__init__(app)
        self.layout_.addWidget(QLabel("Saved commands. Schedules only run while Freefall is open; risky steps still ask."))
        self.list = QListWidget()
        self.layout_.addWidget(self.list)
        self.layout_.addLayout(row(button("Add", self.add), button("Delete", self.delete), None,
                                   button("Run now", self.run, "primary")))
        self.items, self.last_run = [], {}
        self.clock = QTimer(self, interval=30_000, timeout=self.tick)
        self.clock.start()

    def refresh(self):
        def show(items):
            self.items = items
            self.list.clear()
            for a in items:
                every = f"every {a['every_minutes']} min" if a["every_minutes"] else "manual"
                item = QListWidgetItem(f"{a['name']} ({every}) — {a['prompt']}")
                item.setData(ROLE, a)
                self.list.addItem(item)
        self.call("automations.list", then=show)

    def add(self):
        name, ok = QInputDialog.getText(self, "New automation", "Name")
        if not ok or not name.strip():
            return
        prompt, ok = QInputDialog.getText(self, "New automation", "Command to run")
        if not ok or not prompt.strip():
            return
        minutes, ok = QInputDialog.getInt(self, "New automation", "Repeat every N minutes (0 = manual)", 0, 0, 1440)
        if ok:
            self.call("automations.save", {"name": name, "prompt": prompt, "every_minutes": minutes},
                      lambda _: self.refresh())

    def delete(self):
        if item := self.list.currentItem():
            self.call("automations.delete", {"id": item.data(ROLE)["id"]}, lambda _: self.refresh())

    def run(self):
        if item := self.list.currentItem():
            self.app.submit(item.data(ROLE)["prompt"])

    def tick(self):
        now = time.time()
        for a in self.items:
            if a["every_minutes"] and not self.app.busy:
                last = self.last_run.setdefault(a["id"], now)
                if now - last >= a["every_minutes"] * 60:
                    self.last_run[a["id"]] = now
                    self.app.submit(a["prompt"])
                    break


class MemoryPage(Page):
    title = "Memory"

    def __init__(self, app):
        super().__init__(app)
        self.search = QLineEdit(placeholderText="Search memory")
        self.search.textChanged.connect(lambda _: self.refresh())
        self.list = QListWidget(wordWrap=True)
        self.layout_.addWidget(self.search)
        self.layout_.addWidget(self.list)
        self.layout_.addLayout(row(button("Add", self.add), button("Delete", self.delete), None,
                                   button("Export…", self.export), button("Import…", self.import_)))

    def refresh(self):
        def show(facts):
            self.list.clear()
            for f in facts:
                item = QListWidgetItem(f["content"])
                item.setData(ROLE, f["id"])
                self.list.addItem(item)
        self.call("memory.list", {"query": self.search.text()}, show)

    def add(self):
        text, ok = QInputDialog.getText(self, "Remember", "Fact to remember")
        if ok and text.strip():
            self.call("memory.add", {"text": text}, lambda _: self.refresh())

    def delete(self):
        if item := self.list.currentItem():
            self.call("memory.delete", {"id": item.data(ROLE)}, lambda _: self.refresh())

    def export(self):
        path, _ = QFileDialog.getSaveFileName(self, "Export", "freefall-export.json", "JSON (*.json)")
        if path:
            def write(data):
                with open(path, "w", encoding="utf-8") as fh:
                    json.dump(data, fh, indent=2)
            self.call("export", then=write)

    def import_(self):
        path, _ = QFileDialog.getOpenFileName(self, "Import", "", "JSON (*.json)")
        if not path:
            return
        try:
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Import failed", str(exc))
            return
        self.call("import", {"data": data}, lambda _: (self.refresh(), self.app.load_history()))


class ModelsPage(Page):
    title = "Models"

    def __init__(self, app):
        super().__init__(app)
        s = app.settings
        form = QFormLayout()
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        self.provider = QComboBox()
        for key, info in config.PROVIDERS.items():
            self.provider.addItem(info["label"], key)
        self.provider.setCurrentIndex(self.provider.findData(s["provider"]))
        self.url, self.model = QLineEdit(), QLineEdit()
        self.url.setPlaceholderText("https://gateway.example.com/v1")
        self.url.setToolTip("Enter the API base/prefix only. Freefall appends /chat/completions and /models.")
        self.model.setPlaceholderText("Exact model ID from your provider")
        self.model.setToolTip("Use the exact model identifier shown by your gateway/provider.")
        self.key = QLineEdit(echoMode=QLineEdit.EchoMode.Password)
        self.vision = QCheckBox("Model accepts images (send annotated screenshots)")
        for label, widget in (("Provider", self.provider), ("Base URL", self.url), ("Model", self.model),
                              ("API key", self.key), ("", self.vision)):
            form.addRow(label, widget)
        self.layout_.addLayout(form)
        self.info = QLabel(wordWrap=True)
        self.info.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.layout_.addWidget(self.info)
        self.layout_.addLayout(row(None, button("Test connection", self.test), button("Save", self.save, "primary")))
        self.layout_.addLayout(row(button("Test all providers (except bundled local)", self.test_all)))
        self.layout_.addWidget(QLabel("Local models (downloads are always manual; nothing downloads automatically)"))
        self.list = QListWidget(wordWrap=True)
        self.list.currentRowChanged.connect(lambda _: self.update_hardware_note())
        self.hardware_note = QLabel(wordWrap=True)
        self.progress = QProgressBar(visible=False)
        self.use_button = button("Use this model", self.use)
        self.layout_.addWidget(self.list)
        self.layout_.addWidget(self.hardware_note)
        self.layout_.addWidget(self.progress)
        self.layout_.addLayout(row(button("Download", self.download), button("Cancel", lambda: self.call("models.cancel")),
                                   button("Remove", self.remove), None, self.use_button))
        self.provider.currentIndexChanged.connect(lambda _: self.load_fields())
        self.load_fields()

    def load_fields(self):
        kind = self.provider.currentData()
        cfg = self.app.settings["providers"][kind]
        local = kind == "local"
        self.url.setText(cfg.get("base_url", ""))
        self.model.setText(cfg.get("model", ""))
        self.vision.setChecked(cfg.get("vision", False))
        for widget in (self.url, self.key, self.vision):
            widget.setEnabled(not local)
        self.key.clear()
        saved = bool(not local and permissions.get_secret(kind))
        self.key.setPlaceholderText("Saved in Keychain (type to replace)" if saved else "Stored in the macOS Keychain")
        self.info.setText("Runs entirely on this Mac. Nothing leaves your computer." if local else
                          "Local server on this Mac." if kind == "ollama" else
                          "REMOTE: prompts go to this provider. Freefall asks before sharing screen/file content. "
                          "Base URL must be the API prefix, not the full /chat/completions URL. "
                          "Example: https://api.example.com/v1. Custom gateways must implement OpenAI Chat Completions. "
                          "Model IDs are provider-specific; copy the exact ID. HTTP 503/429 usually means temporary "
                          "provider capacity/rate limits, not necessarily a bad key.")

    def save(self):
        kind = self.provider.currentData()
        self.app.settings["provider"] = kind
        self.app.settings["providers"][kind] = {"base_url": self.url.text().strip(), "model": self.model.text().strip(),
                                                "vision": self.vision.isChecked()}
        try:
            if self.key.text().strip():
                permissions.set_secret(kind, self.key.text().strip())
        except RuntimeError as exc:
            QMessageBox.warning(self, "Keychain", str(exc))
        config.save_settings(self.app.settings)
        self.load_fields()
        self.app.update_provider_label()

    def test(self):
        self.save()
        self.info.setText("Testing…")

        def done(ok, result):
            if ok:
                listed = result.get("model_listed")
                note = (" Model ID was not found in the optional catalog; verify the exact ID."
                        if listed is False else
                        " Chat works; this gateway does not expose a compatible /models catalog."
                        if listed is None else "")
                self.info.setText(f"Connection successful: {result['label']}. Test reply: {result['reply']}.{note}")
            else:
                self.info.setText(f"Failed: {result}")
        self.app.client.request("test_provider", {"provider": self.app.provider_params()},
                                lambda ok, r: self.app.post.emit(lambda: done(ok, r)))

    def test_all(self):
        providers = []
        for kind, cfg in self.app.settings["providers"].items():
            if kind == "local":
                continue
            item = {"kind": kind, **cfg}
            try:
                item["api_key"] = permissions.get_secret(kind)
            except Exception as exc:
                QMessageBox.warning(self, "Keychain", f"{kind}: {exc}")
                return
            if config.PROVIDERS.get(kind, {}).get("needs_key") and not item["api_key"]:
                item["_missing_key"] = True
            providers.append(item)

        self.info.setText("Testing configured cloud providers one by one…")
        self.app.client.request("test_providers", {"providers": providers},
            lambda ok, result: self.app.post.emit(lambda: self.show_provider_results(ok, result)))

    def show_provider_results(self, ok, result):
        if not ok:
            self.info.setText(f"Provider test failed: {result}")
            return
        lines = []
        for item in result:
            if item.get("status") == "ok":
                state = "PASS"
                listed = item.get("model_listed")
                extra = (" · /models catalog unavailable (chat works)" if listed is None else
                         " · model ID not listed" if listed is False else "")
                lines.append(f"{state} — {item['label']}: {item['reply']}{extra}")
            else:
                lines.append(f"FAIL — {item['label']}: {item.get('error', 'Unknown error')}")
        report = "\n".join(lines) or "No cloud providers configured."
        self.info.setText(report.replace("\n", "<br>"))
        QMessageBox.information(self, "Cloud provider test results", report)

    def refresh(self):
        def show(models):
            self.list.clear()
            for m in models:
                mark = "Installed" if m["installed"] else "Not downloaded"
                hardware = m.get("hardware") or {}
                if hardware and not hardware.get("compatible"):
                    mark += " · NOT RUNNABLE ON THIS MAC"
                item = QListWidgetItem(f"{m['label']}\n{mark} · download {m['download_gb']} GB · approx RAM {m['ram_gb']} GB")
                item.setData(ROLE, m)
                self.list.addItem(item)
            if self.list.count():
                self.list.setCurrentRow(0)
            self.update_hardware_note()
        self.call("models.list", then=show)

    def update_hardware_note(self):
        m = self.selected()
        if not m:
            self.hardware_note.setText("")
            self.use_button.setEnabled(False)
            return
        hardware = m.get("hardware")
        if hardware and not hardware.get("compatible"):
            reasons = " ".join(hardware.get("reasons", []))
            self.hardware_note.setText("NOT COMPATIBLE WITH THIS MAC. " + reasons +
                " You may still download it manually for storage/transfer, but Freefall will not start it here.")
            self.hardware_note.setStyleSheet("color: #d97706;")
            self.use_button.setEnabled(False)
        else:
            self.hardware_note.setText("Hardware check: compatible. Download remains manual; selecting Use will not download anything.")
            self.hardware_note.setStyleSheet("")
            self.use_button.setEnabled(True)

    def selected(self):
        item = self.list.currentItem()
        return item.data(ROLE) if item else None

    def download(self):
        m = self.selected()
        if not m or m["installed"]:
            return
        detail = f"Download approximately {m['download_gb']} GB from Hugging Face?"
        if m.get("warning"):
            detail += "\n\n" + m["warning"] + "\n\nThis model will NOT be loaded or activated automatically."
        if QMessageBox.question(self, "Download model", detail) \
                != QMessageBox.StandardButton.Yes:
            return
        self.progress.setVisible(True)
        self.progress.setValue(0)

        def done(ok, result):
            self.progress.setVisible(False)
            if not ok:
                QMessageBox.warning(self, "Download", str(result))
            self.refresh()
        self.app.client.request("models.download", {"model": m["id"]},
                                lambda ok, r: self.app.post.emit(lambda: done(ok, r)))

    def on_progress(self, done, total):
        if total:
            self.progress.setValue(int(done * 100 / total))

    def remove(self):
        if (m := self.selected()) and m["installed"]:
            self.call("models.delete", {"model": m["id"]}, lambda _: self.refresh())

    def use(self):
        if m := self.selected():
            hardware = m.get("hardware")
            if hardware and not hardware.get("compatible"):
                QMessageBox.warning(self, "Hardware not compatible",
                    "Freefall will not activate this model on this Mac. Download is optional, but use is disabled.")
                return
            self.provider.setCurrentIndex(self.provider.findData("local"))
            self.model.setText(m["id"])
            self.save()


class SettingsPage(Page):
    title = "Settings and permissions"

    def __init__(self, app):
        super().__init__(app)
        s = app.settings
        body = QWidget()
        inner = QVBoxLayout(body)
        scroll = QScrollArea(widgetResizable=True)
        scroll.setWidget(body)
        self.layout_.addWidget(scroll)
        self.status_labels = {}
        for key, (name, why, _) in permissions.PERMISSIONS.items():
            label = QLabel(wordWrap=True)
            self.status_labels[key] = (label, name, why)
            inner.addWidget(label)
            buttons = [None, button("Open System Preferences", lambda k=key: permissions.open_settings(k))]
            if key != "files":
                buttons.insert(1, button("Request", lambda k=key: permissions.request(
                    k, lambda: app.post.emit(self.refresh))))
            inner.addLayout(row(*buttons))
        form = QFormLayout()
        self.speed, self.mode, self.theme = QComboBox(), QComboBox(), QComboBox()
        self.speed.addItems(config.SPEEDS)
        self.mode.addItems(["auto", "chat", "agent"])
        self.theme.addItems(["system", "light", "dark"])
        self.hotkey = QLineEdit(s["kill_hotkey"])
        for label, combo, key in (("Speed", self.speed, "speed"), ("Mode", self.mode, "mode"), ("Theme", self.theme, "theme")):
            combo.setCurrentText(s[key])
            combo.currentTextChanged.connect(lambda v, k=key: app.set_setting(k, v))
            form.addRow(label, combo)
        self.hotkey.editingFinished.connect(lambda: app.set_setting("kill_hotkey", self.hotkey.text().strip()))
        form.addRow("Stop hotkey (also Esc twice)", self.hotkey)
        for key, label in (("speak_replies", "Read replies aloud"), ("on_device_speech_only", "On-device speech only"),
                           ("show_pill", "Show floating bar"), ("start_at_login", "Start at login")):
            box = QCheckBox(label, checked=s[key])
            box.toggled.connect(lambda v, k=key, b=box: self.toggle(k, v, b))
            form.addRow("", box)
        inner.addLayout(form)
        inner.addWidget(QLabel(f"Data folder: {config.data_dir()}", wordWrap=True))
        inner.addStretch()

    def toggle(self, key, value, box):
        if key == "start_at_login":
            try:
                permissions.set_login_item(value)
            except (RuntimeError, OSError) as exc:
                QMessageBox.warning(self, "Start at login", str(exc))
                box.blockSignals(True)
                box.setChecked(False)
                box.blockSignals(False)
                return
        self.app.set_setting(key, value)

    def refresh(self):
        for key, (label, name, why) in self.status_labels.items():
            state = "asked when needed" if key == "files" else permissions.status(key)
            label.setText(f"<b>{name}</b> — {state}<br>{why}")
