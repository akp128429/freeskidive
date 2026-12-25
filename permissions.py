"""macOS privacy permissions, Keychain storage and the Monterey login item."""
from __future__ import annotations

import os
import plistlib
import subprocess
import sys
from pathlib import Path

import config

IS_MAC = sys.platform == "darwin"

PERMISSIONS = {
    "accessibility": ("Accessibility", "Lets Freefall read buttons and fields, click and type, and hear Esc+Esc.", "Privacy_Accessibility"),
    "screen": ("Screen Recording", "Lets Freefall see the screen when a task needs it. Reopen the app after enabling.", "Privacy_ScreenCapture"),
    "microphone": ("Microphone", "Used only while you hold a voice conversation with the mic button.", "Privacy_Microphone"),
    "speech": ("Speech Recognition", "Turns your recorded voice into text.", "Privacy_SpeechRecognition"),
    "files": ("Files and Folders", "macOS asks the first time a task opens Desktop, Documents or Downloads.", "Privacy_FilesAndFolders"),
}


def status(name: str) -> str:
    """'granted', 'denied', 'not asked' or 'unknown'. Never guesses 'granted'."""
    if not IS_MAC:
        return "unknown"
    try:
        if name == "accessibility":
            from ApplicationServices import AXIsProcessTrusted
            return "granted" if AXIsProcessTrusted() else "denied"
        if name == "screen":
            import Quartz
            return "granted" if Quartz.CGPreflightScreenCaptureAccess() else "denied"
        if name == "microphone":
            import AVFoundation
            code = AVFoundation.AVCaptureDevice.authorizationStatusForMediaType_(AVFoundation.AVMediaTypeAudio)
            return {0: "not asked", 1: "denied", 2: "denied", 3: "granted"}.get(code, "unknown")
        if name == "speech":
            import Speech
            code = Speech.SFSpeechRecognizer.authorizationStatus()
            return {0: "not asked", 1: "denied", 2: "denied", 3: "granted"}.get(code, "unknown")
    except Exception:  # a failed query must never read as granted
        return "unknown"
    return "unknown"


def request(name: str, done=lambda: None) -> None:
    if not IS_MAC:
        return
    if name == "accessibility":
        from ApplicationServices import AXIsProcessTrustedWithOptions, kAXTrustedCheckOptionPrompt
        AXIsProcessTrustedWithOptions({kAXTrustedCheckOptionPrompt: True})
    elif name == "screen":
        import Quartz
        Quartz.CGRequestScreenCaptureAccess()
    elif name == "microphone":
        import AVFoundation
        AVFoundation.AVCaptureDevice.requestAccessForMediaType_completionHandler_(
            AVFoundation.AVMediaTypeAudio, lambda granted: done())
    elif name == "speech":
        import Speech
        Speech.SFSpeechRecognizer.requestAuthorization_(lambda code: done())


def open_settings(name: str) -> None:
    if IS_MAC:
        subprocess.Popen(["/usr/bin/open", f"x-apple.systempreferences:com.apple.preference.security?{PERMISSIONS[name][2]}"])


# ---- Keychain -----------------------------------------------------------
def _query(account: str) -> dict:
    import Security
    return {Security.kSecClass: Security.kSecClassGenericPassword, Security.kSecAttrService: config.BUNDLE_ID,
            Security.kSecAttrAccount: account}


def set_secret(account: str, value: str) -> None:
    if not IS_MAC:
        raise RuntimeError("API keys can only be stored on macOS (Keychain).")
    import Foundation
    import Security
    Security.SecItemDelete(_query(account))
    if value:
        data = value.encode()
        item = {**_query(account), Security.kSecValueData: Foundation.NSData.dataWithBytes_length_(data, len(data))}
        code, _ = Security.SecItemAdd(item, None)
        if code != 0:
            raise RuntimeError(f"Keychain error {code}")


def get_secret(account: str) -> str:
    if not IS_MAC:
        return os.environ.get("FREEFALL_API_KEY", "")
    import Security
    query = {**_query(account), Security.kSecReturnData: True, Security.kSecMatchLimit: Security.kSecMatchLimitOne}
    code, data = Security.SecItemCopyMatching(query, None)
    return bytes(data).decode() if code == 0 and data is not None else ""


# ---- login item (LaunchAgent works on Monterey; SMAppService needs 13) --
def set_login_item(enabled: bool) -> None:
    if not IS_MAC:
        return
    plist = Path.home() / "Library" / "LaunchAgents" / f"{config.BUNDLE_ID}.plist"
    if not enabled:
        plist.unlink(missing_ok=True)
        return
    if not getattr(sys, "frozen", False):
        raise RuntimeError("Start at login is only available in the installed app.")
    plist.parent.mkdir(parents=True, exist_ok=True)
    with open(plist, "wb") as fh:
        plistlib.dump({"Label": config.BUNDLE_ID, "ProgramArguments": [sys.executable], "RunAtLoad": True}, fh)
