# Freefall — macOS Intel Edition

A desktop AI agent for a MacBook Air 2017 (Intel, 8 GB, macOS Monterey 12.7.6; minimum 12.3).
Type or speak a command; Freefall reads the screen, plans, and uses the mouse, keyboard and files,
asking before risky steps. Local AI (bundled llama.cpp) or a free-tier remote provider.

## Status: read this first

| Item | State |
|---|---|
| Brain, agents, safety rules, memory, file tools | Unit tested on Linux |
| Real local inference through the brain (25 × 16 = 400) | Passed on Linux, same llama.cpp tag |
| UI and app↔brain link | Passed headless on Linux |
| `Freefall.dmg` | **Not built yet** — needs macOS; use the workflow below |
| Screen reading, clicking/typing, voice, permissions, Keychain, overlay, hotkeys | **Written but never run** (macOS only) |

Expect to find bugs on first launch in the last row.

## Get the DMG (no Terminal needed)

1. Create a GitHub repository and upload the contents of this folder.
2. Finder hides `.github`, so in GitHub choose **Add file → Create new file**, name it
   `.github/workflows/freefall-dmg.yml`, and paste the contents of that file (also copied at `ci-workflow.yml`).
3. **Actions → Freefall Intel DMG → Run workflow**.
4. When it is green, download the **Freefall-macOS-Intel** artifact (DMG, SHA256SUMS, build report).
   If it fails, the log of the failing step says why; no untested DMG is produced.

On an Intel Mac with developer tools instead: `pip install -r requirements.txt && make dmg`
(needs Xcode command line tools, CMake and Python 3.11).

## Install and first run

1. Open the DMG and drag **Freefall** to **Applications**.
2. The default build is ad-hoc signed, so the first time **right-click → Open → Open**.
3. Settings → grant **Accessibility**, **Screen Recording** (then reopen the app), **Microphone**, **Speech Recognition**.
4. Models → either **Download** Qwen2.5 1.5B (1.1 GB), or pick a provider, paste its API key and **Test connection**.

Ad-hoc signed apps may need permissions re-granted after each new build. A Developer ID certificate
(repository secrets `SIGN_IDENTITY`, `CERT_P12_BASE64`, `CERT_PASSWORD`, `APPLE_ID`, `APPLE_TEAM_ID`,
`APPLE_APP_PASSWORD`) enables signing and notarization.

## Optional Muse Glimmer 1.5 (30B) local model

Muse Glimmer 1.5 is available in Models as an optional manual download. Freefall downloads its
INT4 GGUF text weights and matching vision projector only after the user presses Download and
confirms. It is never downloaded or activated automatically. The package is approximately 17.4 GB.

Freefall detects installed RAM and CPU architecture. The current safety threshold is 24 GB RAM;
the Use button is disabled when the machine does not meet the check, and the local server refuses
to launch it. The 2017 Intel MacBook Air with 8 GB RAM is therefore marked NOT RUNNABLE. It can
still be downloaded manually for transfer/storage, but it will not run on that Mac. A compatible
llama.cpp build is also required. The model needs llama.cpp Muse Glimmer architecture support
(b10353 or newer); Freefall's Intel build uses a newer pinned llama.cpp source tag.

## Choosing a model — what to expect

- **Local 1.5B:** private and offline. Fine for chat and simple commands. It is unreliable for multi-step
  GUI work; in testing it repeated steps and once chose a wrong destination. It cannot see images; it gets a
  text list of screen elements. Speed on two cores will be far slower than on the build machine.
- **Remote vision model (e.g. Gemini free tier):** recommended for real computer use. Model names and free
  quotas change; edit the model field if a default stops working. Freefall asks before sending screen or
  file content, and the chat header shows LOCAL or REMOTE.
- **Ollama:** optional, installed by you; check that the current Ollama release still supports Monterey.

## Browser task support

The Browser Agent can open Chrome, Gmail, YouTube and Google search destinations directly.
Common voice commands include:

- "Open Chrome", "Open Gmail", "YouTube kholo"
- "Search YouTube for MacBook Air repair"
- "Google par MacBook Air battery search karo"
- "Open second Gmail account" (uses Gmail's account slot /u/1)
- "Open second Chrome profile" (uses Chrome's profile metadata)
- "Write email to name@example.com subject Meeting update body I will join at 10 AM"
  (opens a Gmail draft; it does not send it)

Chrome profile discovery reads only Chrome's Local State profile names and account labels. It does not
read saved passwords, cookies or browsing history. A Chrome profile and a Google account inside Gmail
are different things: use "second Chrome profile" for a separate Chrome profile, or "second Gmail account"
for Gmail's account switcher. Sending an email still requires explicit approval.

For complex websites and arbitrary multi-step GUI tasks, Freefall observes the screen and uses the
configured model to decide the next action. The bundled 1.5B local model has limited reasoning ability;
a remote vision-capable model is more reliable for complex browser workflows. Browser automation remains
subject to macOS Accessibility, Screen Recording and per-app Automation permissions.

## Safety

- Stop: red button, **Esc Esc**, or **⌘⇧.** (configurable). Global keys need Accessibility permission.
- Approval is required for delete (Trash only, never permanent), move/overwrite, shell commands, send/pay/submit-style
  buttons, risky shortcuts, and every action after outside content (web, files) has been read.
- File tools stay inside your home folder; `.ssh`, Keychains and similar are blocked.
- These rules are heuristics. An icon-only button may not be recognised as risky. Watch what it does.

## Differences from your specs

- **PyQt6, not SwiftUI** (your first spec allowed it); this let most of the logic be tested before shipping.
- **CGEvent** instead of pyautogui/pynput; **Quartz capture** instead of mss/ScreenCaptureKit (works on 12.3).
- **Apple Speech + `say`** instead of faster-whisper/edge-tts (much lighter on 8 GB). No wake word; press Mic.
  If this Mac lacks on-device recognition, audio goes to Apple unless "On-device speech only" is on.
- macOS only; no Windows/pywinauto. Start at login uses a LaunchAgent. Browser control is through
  Accessibility/OCR, not a browser extension. Attachments are text files; "Screen" attaches the screen's text.

## Layout

`main.py` app entry and kill switch · `ui.py`, `pages.py`, `overlay.py` interface · `brain.py` brain process ·
`agent_loop.py` agents and loop · `llm_client.py`, `local_model.py` models · `screen_parser.py` · `executor.py` ·
`voice_io.py` · `safety.py` · `tools.py` · `memory.py` · `permissions.py` · `scripts/`, `packaging/`, `tests/`.
