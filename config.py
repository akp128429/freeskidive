"""Paths, settings, provider presets and the local model catalog. No secrets live here."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

APP_NAME = "Freefall"
BUNDLE_ID = "com.freefall.agent"
VERSION = "1.0.0"


def data_dir() -> Path:
    override = os.environ.get("FREEFALL_HOME")
    if override:
        base = Path(override)
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support" / APP_NAME
    else:
        base = Path.home() / ".freefall"
    base.mkdir(parents=True, exist_ok=True)
    return base


def models_dir() -> Path:
    d = data_dir() / "models"
    d.mkdir(parents=True, exist_ok=True)
    return d


def resource_path(*parts: str) -> Path:
    """Resolve a bundled resource both inside PyInstaller and from source."""
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    return base.joinpath(*parts)


# kind "local" = the llama.cpp server bundled inside the app.
PROVIDERS = {
    "local": {"label": "Local (bundled llama.cpp)", "base_url": "", "model": "qwen2.5-1.5b", "vision": False, "needs_key": False},
    "ollama": {"label": "Ollama (local, installed separately)", "base_url": "http://127.0.0.1:11434/v1", "model": "qwen2.5vl:3b", "vision": True, "needs_key": False},
    "gemini": {"label": "Google AI Studio (free tier)", "base_url": "https://generativelanguage.googleapis.com/v1beta/openai", "model": "gemini-flash-latest", "vision": True, "needs_key": True},
    "openrouter": {"label": "OpenRouter (free models)", "base_url": "https://openrouter.ai/api/v1", "model": "openrouter/free", "vision": False, "needs_key": True},
    "groq": {"label": "Groq (free tier)", "base_url": "https://api.groq.com/openai/v1", "model": "openai/gpt-oss-20b", "vision": False, "needs_key": True},
    "custom": {"label": "Custom OpenAI-compatible gateway", "base_url": "", "model": "", "vision": False, "needs_key": False},
}

_HF = "https://huggingface.co/Qwen"
MODEL_CATALOG = {
    "qwen2.5-0.5b": {
        "label": "Qwen2.5 0.5B Instruct (Q4_K_M) - fastest, weak at tasks",
        "file": "qwen2.5-0.5b-instruct-q4_k_m.gguf",
        "url": f"{_HF}/Qwen2.5-0.5B-Instruct-GGUF/resolve/main/qwen2.5-0.5b-instruct-q4_k_m.gguf",
        "download_gb": 0.4, "ram_gb": 1.0,
    },
    "qwen2.5-1.5b": {
        "label": "Qwen2.5 1.5B Instruct (Q4_K_M) - recommended for 8 GB",
        "file": "qwen2.5-1.5b-instruct-q4_k_m.gguf",
        "url": f"{_HF}/Qwen2.5-1.5B-Instruct-GGUF/resolve/main/qwen2.5-1.5b-instruct-q4_k_m.gguf",
        "download_gb": 1.1, "ram_gb": 2.0,
    },
    "qwen2.5-3b": {
        "label": "Qwen2.5 3B Instruct (Q4_K_M) - better, slow on 2 cores",
        "file": "qwen2.5-3b-instruct-q4_k_m.gguf",
        "url": f"{_HF}/Qwen2.5-3B-Instruct-GGUF/resolve/main/qwen2.5-3b-instruct-q4_k_m.gguf",
        "download_gb": 2.1, "ram_gb": 3.3,
    },
    "muse-glimmer-1.5": {
        "label": "Muse Glimmer 1.5 30B INT4 (text + vision) — advanced hardware only",
        "file": "Muse-Glimmer-1.5-30B-INT4-Q4_K.gguf",
        "files": [
            {"file": "Muse-Glimmer-1.5-30B-INT4-Q4_K.gguf",
             "url": "https://huggingface.co/meta-models/Muse-Glimmer-1.5-30B-GGUF/resolve/main/Muse-Glimmer-1.5-30B-INT4-Q4_K.gguf"},
            {"file": "mmproj-Muse-Glimmer-1.5-30B-INT4.gguf",
             "url": "https://huggingface.co/meta-models/Muse-Glimmer-1.5-30B-GGUF/resolve/main/mmproj-Muse-Glimmer-1.5-30B-INT4.gguf"},
        ],
        "download_gb": 17.4, "ram_gb": 24.0, "min_ram_gb": 24.0,
        "requires_llama_arch": "muse-glimmer", "vision": True,
        "warning": "30B model: requires at least 24 GB RAM and a compatible recent llama.cpp build. Not suitable for this 8 GB Intel Mac.",
    },
}

SPEEDS = {
    "deliberate": {"delay": 1.5, "glide": 0.6, "highlight": 1.2, "type_interval": 0.04},
    "balanced": {"delay": 0.5, "glide": 0.25, "highlight": 0.35, "type_interval": 0.012},
    "fast": {"delay": 0.05, "glide": 0.0, "highlight": 0.0, "type_interval": 0.002},
}

DEFAULT_SETTINGS = {
    "provider": "local",
    "providers": {k: {"base_url": v["base_url"], "model": v["model"], "vision": v["vision"]} for k, v in PROVIDERS.items()},
    "speed": "balanced",
    "mode": "auto",
    "theme": "system",
    "speak_replies": False,
    "on_device_speech_only": False,
    "show_pill": True,
    "start_at_login": False,
    "kill_hotkey": "cmd+shift+.",
    "display_index": 0,
}


def load_settings() -> dict:
    merged = json.loads(json.dumps(DEFAULT_SETTINGS))
    path = data_dir() / "settings.json"
    try:
        saved = json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        return merged
    for key, value in saved.items():
        if key == "providers" and isinstance(value, dict):
            for name, cfg in value.items():
                merged["providers"].setdefault(name, {}).update(cfg)
        elif key in merged:
            merged[key] = value
    return merged


def save_settings(settings: dict) -> None:
    clean = {k: v for k, v in settings.items() if k in DEFAULT_SETTINGS}
    for cfg in clean.get("providers", {}).values():
        cfg.pop("api_key", None)  # keys only ever go to the Keychain
    tmp = data_dir() / "settings.json.tmp"
    tmp.write_text(json.dumps(clean, indent=2), "utf-8")
    tmp.replace(data_dir() / "settings.json")
