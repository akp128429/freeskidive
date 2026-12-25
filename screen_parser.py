"""On-demand screen capture + Set-of-Mark element tagging (Accessibility tree and Apple Vision OCR).

CGWindowListCreateImage is used because it is the single-shot capture API available on
Monterey (SCScreenshotManager needs macOS 14).
"""
from __future__ import annotations

import base64
import hashlib
import io
import sys
import time

from PIL import Image, ImageDraw

IS_MAC = sys.platform == "darwin"

INTERACTIVE = {"AXButton", "AXTextField", "AXTextArea", "AXCheckBox", "AXRadioButton", "AXPopUpButton", "AXLink",
               "AXMenuButton", "AXComboBox", "AXMenuItem", "AXMenuBarItem", "AXTab", "AXSlider", "AXCell",
               "AXDisclosureTriangle", "AXIncrementor", "AXSearchField"}


def frame_hash(image: Image.Image) -> str:
    small = image.convert("L").resize((64, 40))
    return hashlib.sha1(bytes(p >> 3 for p in small.tobytes())).hexdigest()


def merge_elements(ax: list[dict], ocr: list[dict], limit: int = 140) -> list[dict]:
    """Keep accessibility elements and add OCR text that none of them already covers."""
    merged = list(ax)
    for item in ocr:
        cx, cy = item["x"] + item["w"] / 2, item["y"] + item["h"] / 2
        host = next((e for e in ax if e["x"] <= cx <= e["x"] + e["w"] and e["y"] <= cy <= e["y"] + e["h"]), None)
        if host is None:
            merged.append(item)
        elif not host["label"]:
            host["label"] = item["label"]
    merged = merged[:limit]
    for number, element in enumerate(merged, 1):
        element["id"] = number
    return merged


def annotate(image: Image.Image, elements: list[dict], origin, scale: float) -> str:
    draw = ImageDraw.Draw(image)
    for e in elements:
        x, y = (e["x"] - origin[0]) * scale, (e["y"] - origin[1]) * scale
        draw.rectangle([x, y, x + e["w"] * scale, y + e["h"] * scale], outline=(255, 64, 96), width=1)
        tag = str(e["id"])
        draw.rectangle([x, y, x + 7 * len(tag) + 3, y + 11], fill=(255, 64, 96))
        draw.text((x + 2, y), tag, fill=(255, 255, 255))
    buffer = io.BytesIO()
    image.convert("RGB").save(buffer, "JPEG", quality=65)
    return base64.b64encode(buffer.getvalue()).decode()


def _attr(element, name):
    from ApplicationServices import AXUIElementCopyAttributeValue
    error, value = AXUIElementCopyAttributeValue(element, name, None)
    return value if error == 0 else None


def _frame(element):
    from ApplicationServices import AXValueGetValue, kAXValueCGPointType, kAXValueCGSizeType
    position, size = _attr(element, "AXPosition"), _attr(element, "AXSize")
    if position is None or size is None:
        return None
    ok1, point = AXValueGetValue(position, kAXValueCGPointType, None)
    ok2, dims = AXValueGetValue(size, kAXValueCGSizeType, None)
    if not (ok1 and ok2) or dims.width < 2 or dims.height < 2:
        return None
    return point.x, point.y, dims.width, dims.height


def accessibility_elements(pid: int, bounds) -> list[dict]:
    from ApplicationServices import AXUIElementCreateApplication, AXUIElementSetMessagingTimeout
    app = AXUIElementCreateApplication(pid)
    AXUIElementSetMessagingTimeout(app, 0.5)
    window = _attr(app, "AXFocusedWindow") or _attr(app, "AXMainWindow")
    default = _attr(window, "AXDefaultButton") if window is not None else None
    default_frame = _frame(default) if default is not None else None
    found: list[dict] = []
    deadline = time.time() + 2.5
    menubar = _attr(app, "AXMenuBar")
    roots = [r for r in (window, menubar) if r is not None]
    queue = [(r, 0) for r in roots]
    visited = 0
    while queue and time.time() < deadline and visited < 1500 and len(found) < 120:
        element, depth = queue.pop(0)
        visited += 1
        role = str(_attr(element, "AXRole") or "")
        if role in INTERACTIVE or role == "AXStaticText":
            frame = _frame(element)
            if frame and bounds[0] <= frame[0] < bounds[0] + bounds[2] and bounds[1] <= frame[1] < bounds[1] + bounds[3]:
                label = ""
                for name in ("AXTitle", "AXDescription", "AXValue", "AXPlaceholderValue", "AXHelp"):
                    value = _attr(element, name)
                    if isinstance(value, str) and value.strip():
                        label = value.strip()
                        break
                if str(_attr(element, "AXSubrole") or "") == "AXSecureTextField":
                    label = "password field"
                found.append({"role": role[2:], "label": label.replace("\n", " ")[:120],
                              "x": frame[0], "y": frame[1], "w": frame[2], "h": frame[3],
                              "default": frame == default_frame})
        # Do not descend into closed menus; their items are not on screen.
        if depth < 14 and role != "AXMenuBarItem":
            queue.extend((child, depth + 1) for child in (_attr(element, "AXChildren") or [])[:80])
    return found


def ocr_elements(cg_image, bounds) -> list[dict]:
    import Vision
    request = Vision.VNRecognizeTextRequest.alloc().init()
    request.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelFast)
    request.setUsesLanguageCorrection_(False)
    handler = Vision.VNImageRequestHandler.alloc().initWithCGImage_options_(cg_image, {})
    handler.performRequests_error_([request], None)
    results = []
    for observation in request.results() or []:
        candidates = observation.topCandidates_(1)
        if not candidates:
            continue
        box = observation.boundingBox()  # normalised, origin bottom-left
        results.append({"role": "Text", "label": str(candidates[0].string())[:120],
                        "x": bounds[0] + box.origin.x * bounds[2],
                        "y": bounds[1] + (1 - box.origin.y - box.size.height) * bounds[3],
                        "w": box.size.width * bounds[2], "h": box.size.height * bounds[3]})
    return results


def display_bounds(index: int):
    import Quartz
    _, displays, count = Quartz.CGGetActiveDisplayList(8, None, None)
    display = displays[index if 0 <= index < count else 0]
    rect = Quartz.CGDisplayBounds(display)
    return rect.origin.x, rect.origin.y, rect.size.width, rect.size.height


def capture(bounds):
    import Quartz
    rect = Quartz.CGRectMake(*bounds)
    cg_image = Quartz.CGWindowListCreateImage(rect, Quartz.kCGWindowListOptionOnScreenOnly,
                                              Quartz.kCGNullWindowID, Quartz.kCGWindowImageDefault)
    if cg_image is None:
        raise RuntimeError("Screen capture failed.")
    width, height = Quartz.CGImageGetWidth(cg_image), Quartz.CGImageGetHeight(cg_image)
    stride = Quartz.CGImageGetBytesPerRow(cg_image)
    data = Quartz.CGDataProviderCopyData(Quartz.CGImageGetDataProvider(cg_image))
    image = Image.frombuffer("RGBA", (width, height), bytes(data), "raw", "BGRA", stride, 1)
    return cg_image, image


class ScreenParser:
    def __init__(self, settings: dict, target_pid):
        self.settings = settings
        self.target_pid = target_pid  # callable returning (pid, name) of the app being controlled
        self.last: dict = {}

    def observe(self, vision: bool) -> dict:
        if not IS_MAC:
            return {"error": "Screen reading is only available on macOS."}
        import permissions
        if permissions.status("screen") != "granted":
            permissions.request("screen")
            return {"error": "Screen Recording permission is off. Enable Freefall under System Preferences → "
                             "Security & Privacy → Privacy → Screen Recording, then reopen the app."}
        if permissions.status("accessibility") != "granted":
            permissions.request("accessibility")
            return {"error": "Accessibility permission is off. Enable Freefall under System Preferences → "
                             "Security & Privacy → Privacy → Accessibility, then try again."}
        import objc
        with objc.autorelease_pool():
            pid, name = self.target_pid()
            bounds = display_bounds(self.settings.get("display_index", 0))
            cg_image, image = capture(bounds)
            elements = merge_elements(accessibility_elements(pid, bounds) if pid else [],
                                      ocr_elements(cg_image, bounds))
            digest = frame_hash(image)
            result = {"front_app": name, "pid": pid, "elements": elements, "hash": digest,
                      "origin": [bounds[0], bounds[1]]}
            image.thumbnail((1280, 800))
            result["scale"] = image.width / bounds[2]
            if vision:
                result["image"] = annotate(image, elements, bounds[:2], result["scale"])
            del cg_image, image  # release the large buffers right away
        self.last = result
        return result
