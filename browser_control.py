"""Deterministic Chrome profile discovery and launch helpers for macOS Monterey."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path


def profiles() -> list[dict]:
    """Read Chrome's public profile metadata; never read cookies, passwords, or browsing history."""
    local_state = Path.home() / "Library/Application Support/Google/Chrome/Local State"
    try:
        data = json.loads(local_state.read_text("utf-8"))
    except (OSError, ValueError):
        return []
    cache = data.get("profile", {}).get("info_cache", {})
    result = []
    for directory, item in cache.items():
        if not isinstance(item, dict):
            continue
        result.append({
            "directory": str(directory),
            "name": str(item.get("name") or directory),
            "email": str(item.get("user_name") or item.get("gaia_name") or ""),
        })
    return sorted(result, key=lambda p: p["directory"].lower())


def find_profile(query: str) -> dict | None:
    needle = (query or "").strip().lower()
    items = profiles()
    if not needle:
        return None
    aliases = {"first": 1, "1st": 1, "one": 1, "second": 2, "2nd": 2, "two": 2,
               "third": 3, "3rd": 3, "three": 3, "fourth": 4, "4th": 4, "four": 4}
    if needle in aliases:
        index = aliases[needle] - 1
        return items[index] if index < len(items) else None
    return next((p for p in items if needle in p["name"].lower() or needle in p["email"].lower()), None)


def open_profile(profile: dict, url: str = "chrome://newtab") -> str:
    directory = str(profile.get("directory") or "")
    if not directory or "/" in directory or directory in (".", ".."):
        raise ValueError("Invalid Chrome profile directory.")
    target = url if url.startswith(("https://", "http://", "chrome://")) else "https://" + url
    command = ["/usr/bin/open", "-na", "Google Chrome", "--args",
               f"--profile-directory={directory}", target]
    done = subprocess.run(command, capture_output=True, text=True, timeout=25)
    if done.returncode:
        raise RuntimeError(done.stderr.strip() or "Could not open the requested Chrome profile.")
    return f"Opened Chrome profile {profile.get('name') or directory}" + (
        f" ({profile['email']})" if profile.get("email") else "") + f" at {target}."
