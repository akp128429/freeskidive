"""Brain-side tools: files, folders, web and shell. Every function returns text or raises ToolError."""
from __future__ import annotations

import os
import shutil
import signal
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser
from pathlib import Path

from llm_client import _SSL, Cancelled


class ToolError(Exception):
    pass


BLOCKED = (".ssh", ".gnupg", ".aws", "Library/Keychains", "Library/Cookies", "Library/LaunchAgents")


def safe_path(raw: str) -> Path:
    if not str(raw or "").strip():
        raise ToolError("A path is required.")
    home = Path.home().resolve()
    path = Path(os.path.expanduser(str(raw)))
    if not path.is_absolute():
        path = home / path
    path = path.resolve()
    if path != home and home not in path.parents:
        raise ToolError("Freefall only works with files inside your home folder.")
    rel = path.relative_to(home).as_posix()
    if any(rel == b or rel.startswith(b + "/") for b in BLOCKED) or path.name in (".zshrc", ".zprofile", ".bash_profile", ".env"):
        raise ToolError(f"Access to {rel} is blocked for safety.")
    return path


def list_dir(path: str) -> str:
    p = safe_path(path or "~")
    if not p.is_dir():
        raise ToolError(f"Not a folder: {p}")
    entries = sorted(p.iterdir(), key=lambda e: e.name.lower())
    names = [e.name + ("/" if e.is_dir() else "") for e in entries if not e.name.startswith(".")]
    return f"{p} ({len(names)} items):\n" + "\n".join(names[:150])


def read_file(path: str) -> str:
    p = safe_path(path)
    if not p.is_file():
        raise ToolError(f"No such file: {p}")
    if p.stat().st_size > 2_000_000:
        raise ToolError("File is larger than 2 MB.")
    data = p.read_bytes()
    if b"\0" in data[:4096]:
        raise ToolError("This looks like a binary file.")
    return data.decode("utf-8", "replace")[:8000]


def write_file(path: str, content: str) -> str:
    p = safe_path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content or "", "utf-8")
    return f"Wrote {p.stat().st_size} bytes to {p}"


def move_file(source: str, destination: str) -> str:
    src, dst = safe_path(source), safe_path(destination)
    if not src.exists():
        raise ToolError(f"No such file: {src}")
    if dst.is_dir():
        dst = dst / src.name
    if dst.exists():
        raise ToolError(f"Destination already exists: {dst}")
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(src), str(dst))
    return f"Moved {src} to {dst}"


def trash_file(path: str) -> str:
    """Recoverable delete only. Nothing is ever permanently removed."""
    p = safe_path(path)
    if not p.exists():
        raise ToolError(f"No such file: {p}")
    if p == Path.home().resolve() or p.parent == Path.home().resolve() and p.name in ("Desktop", "Documents", "Downloads", "Library"):
        raise ToolError("Refusing to trash a system folder.")
    trash = Path.home() / (".Trash" if sys.platform == "darwin" else ".freefall-trash")
    trash.mkdir(exist_ok=True)
    target = trash / p.name
    if target.exists():
        target = trash / f"{p.stem} {int(time.time())}{p.suffix}"
    shutil.move(str(p), str(target))
    return f"Moved {p} to the Trash"


def search_files(query: str, path: str = "~") -> str:
    root = safe_path(path or "~")
    needle = (query or "").lower()
    if not needle:
        raise ToolError("A search query is required.")
    found, deadline = [], time.time() + 8
    for folder, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if not d.startswith(".") and d not in ("Library", "node_modules")]
        found += [os.path.join(folder, n) for n in files + dirs if needle in n.lower()]
        if len(found) >= 50 or time.time() > deadline:
            break
    return "\n".join(found[:50]) or "No matching files."


class _Text(HTMLParser):
    SKIP = {"script", "style", "noscript", "svg", "head", "nav", "footer"}

    def __init__(self):
        super().__init__()
        self.depth, self.parts, self.links, self.href, self.anchor = 0, [], [], None, []

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.depth += 1
        if tag == "a" and "result__a" in (dict(attrs).get("class") or ""):
            self.href, self.anchor = dict(attrs).get("href"), []

    def handle_endtag(self, tag):
        if tag in self.SKIP and self.depth:
            self.depth -= 1
        if tag == "a" and self.href:
            self.links.append((" ".join(self.anchor), self.href))
            self.href = None

    def handle_data(self, data):
        if self.href:
            self.anchor.append(data.strip())
        if not self.depth and data.strip():
            self.parts.append(data.strip())


def _get(url: str) -> _Text:
    if urllib.parse.urlsplit(url).scheme not in ("http", "https"):
        raise ToolError("Only http and https URLs can be fetched.")
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 12_7) Freefall/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=20, context=_SSL) as resp:
            body = resp.read(1_500_000).decode(resp.headers.get_content_charset() or "utf-8", "replace")
    except (urllib.error.URLError, OSError, ValueError, LookupError) as exc:
        raise ToolError(f"Could not fetch {url}: {exc}") from exc
    parser = _Text()
    parser.feed(body)
    return parser


def fetch_url(url: str) -> str:
    if "://" not in (url or ""):
        url = "https://" + (url or "")
    return "\n".join(_get(url).parts)[:6000] or "The page had no readable text."


def web_search(query: str) -> str:
    page = _get("https://html.duckduckgo.com/html/?q=" + urllib.parse.quote_plus(query or ""))
    results = []
    for title, href in page.links[:6]:
        target = urllib.parse.parse_qs(urllib.parse.urlsplit(href).query).get("uddg", [href])[0]
        results.append(f"{title}\n{target}")
    if not results:
        raise ToolError("The search returned no results (the search site may be rate limiting).")
    return "\n\n".join(results)


def run_command(command: str, cancel: threading.Event, cwd: str = "~") -> str:
    """Only ever called after explicit user approval (see safety.assess)."""
    if not command:
        raise ToolError("No command given.")
    proc = subprocess.Popen(["/bin/sh", "-c", command], cwd=safe_path(cwd or "~"), stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, start_new_session=True)
    deadline = time.time() + 120
    while True:
        try:
            out, _ = proc.communicate(timeout=0.3)
            break
        except subprocess.TimeoutExpired:
            if cancel.is_set() or time.time() > deadline:
                os.killpg(proc.pid, signal.SIGKILL)
                proc.communicate()
                if cancel.is_set():
                    raise Cancelled()
                raise ToolError("Command timed out after 120 seconds.")
    text = out.decode("utf-8", "replace")[-4000:]
    if proc.returncode != 0:
        raise ToolError(f"Exit code {proc.returncode}:\n{text}")
    return text or "(command succeeded with no output)"
