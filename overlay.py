"""Click-through annotation layer and the floating pill bar."""
from __future__ import annotations

import sys

from PyQt6.QtCore import QPointF, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QGuiApplication, QPainter, QPen
from PyQt6.QtWidgets import QComboBox, QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget

IS_MAC = sys.platform == "darwin"


def float_on_mac(widget: QWidget, click_through: bool) -> None:
    """Keep above all Spaces, and keep our own chrome out of the screenshots."""
    if not IS_MAC:
        return
    import AppKit
    import objc
    window = objc.objc_object(c_void_p=int(widget.winId())).window()
    if window is None:
        return
    window.setSharingType_(AppKit.NSWindowSharingNone)
    window.setLevel_(AppKit.NSStatusWindowLevel)
    window.setCollectionBehavior_(AppKit.NSWindowCollectionBehaviorCanJoinAllSpaces
                                  | AppKit.NSWindowCollectionBehaviorFullScreenAuxiliary)
    window.setHidesOnDeactivate_(False)
    window.setCanHide_(False)  # stays visible when the app hides during a task
    if click_through:
        window.setIgnoresMouseEvents_(True)
        window.setHasShadow_(False)


class Overlay(QWidget):
    """Draws targets, boxes, arrows and callouts. Coordinates are global screen points."""

    def __init__(self):
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
                         | Qt.WindowType.Tool | Qt.WindowType.WindowTransparentForInput
                         | Qt.WindowType.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.shapes: list[dict] = []
        self.timer = QTimer(self, singleShot=True, timeout=self.clear)

    def show_shapes(self, shapes: list[dict], seconds: float) -> None:
        valid = [s for s in shapes if isinstance(s.get("x"), (int, float)) and isinstance(s.get("y"), (int, float))]
        if not valid:
            return
        screen = QGuiApplication.screenAt(QPointF(valid[0]["x"], valid[0]["y"]).toPoint()) or QGuiApplication.primaryScreen()
        self.setGeometry(screen.geometry())
        self.shapes = valid
        self.show()
        float_on_mac(self, True)
        self.update()
        self.timer.start(int(seconds * 1000))

    def clear(self) -> None:
        self.shapes = []
        self.hide()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        accent = QColor(255, 72, 104)
        painter.setFont(QFont(self.font().family(), 12, QFont.Weight.DemiBold))
        for shape in self.shapes:
            point = QPointF(self.mapFromGlobal(QPointF(shape["x"], shape["y"]).toPoint()))
            painter.setPen(QPen(accent, 3))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            if shape["type"] == "target":
                painter.drawEllipse(point, 18, 18)
                painter.drawEllipse(point, 4, 4)
            else:
                painter.drawRoundedRect(QRectF(point.x() - 40, point.y() - 16, 80, 32), 6, 6)
            if shape.get("text"):
                tip = point + QPointF(22, 24)
                width = painter.fontMetrics().horizontalAdvance(shape["text"][:60]) + 16
                box = QRectF(tip.x() + 20, tip.y() + 14, width, 24)
                painter.drawLine(box.topLeft(), tip)
                painter.drawLine(tip, tip + QPointF(9, 2))
                painter.drawLine(tip, tip + QPointF(2, 9))
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(accent)
                painter.drawRoundedRect(box, 6, 6)
                painter.setPen(QColor("white"))
                painter.drawText(box, Qt.AlignmentFlag.AlignCenter, shape["text"][:60])


class PillBar(QWidget):
    stop_clicked = pyqtSignal()
    mic_clicked = pyqtSignal()
    open_clicked = pyqtSignal()
    command = pyqtSignal(str)
    speed_changed = pyqtSignal(str)

    def __init__(self, speed: str):
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
                         | Qt.WindowType.Tool)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self._drag = None
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        frame = QFrame(objectName="pill")
        frame.setStyleSheet(
            "#pill{background:#17181c;border:1px solid #33353d;border-radius:20px}"
            "QLabel{color:#f2f2f5} QPushButton{color:#f2f2f5;background:#2a2c33;border:0;border-radius:10px;padding:5px 10px}"
            "QComboBox,QLineEdit{color:#f2f2f5;background:#2a2c33;border:0;border-radius:8px;padding:4px 8px}"
            "QPushButton#stop{background:#e5334b;font-weight:bold}")
        outer.addWidget(frame)
        row = QHBoxLayout(frame)
        row.setContentsMargins(14, 7, 8, 7)
        self.status = QLabel("Ready")
        self.status.setFixedWidth(190)
        self.entry = QLineEdit(placeholderText="Quick command…")
        self.entry.setFixedWidth(190)
        self.entry.returnPressed.connect(self._submit)
        self.speed = QComboBox()
        self.speed.addItems(["deliberate", "balanced", "fast"])
        self.speed.setCurrentText(speed)
        self.speed.currentTextChanged.connect(self.speed_changed)
        self.mic = QPushButton("Mic")
        self.mic.clicked.connect(self.mic_clicked)
        show = QPushButton("Open")
        show.clicked.connect(self.open_clicked)
        stop = QPushButton("STOP", objectName="stop")
        stop.clicked.connect(self.stop_clicked)
        for widget in (self.status, self.entry, self.speed, self.mic, show, stop):
            row.addWidget(widget)

    def _submit(self) -> None:
        text = self.entry.text().strip()
        if text:
            self.entry.clear()
            self.command.emit(text)

    def set_status(self, text: str) -> None:
        self.status.setText(self.status.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, 188))
        self.status.setToolTip(text)

    def present(self) -> None:
        if not self.isVisible():
            self.adjustSize()
            area = QGuiApplication.primaryScreen().availableGeometry()
            if self.pos().isNull():
                self.move(area.center().x() - self.width() // 2, area.bottom() - self.height() - 24)
            self.show()
        float_on_mac(self, False)

    def mousePressEvent(self, event) -> None:
        self._drag = event.globalPosition().toPoint() - self.pos()

    def mouseMoveEvent(self, event) -> None:
        if self._drag is not None:
            self.move(event.globalPosition().toPoint() - self._drag)

    def mouseReleaseEvent(self, _event) -> None:
        self._drag = None
