export default [
  [
    "Installation — once a verified build exists",
    "In About This Mac and System Report confirm MacBookAir7,2, Intel i5, 8 GB and Monterey 12.7.6 (21H1320). Leave SIP enabled.",
    "Compare Freefall-macOS-Intel-Monterey.dmg with the release checksum. Confirm the build report checks every bundled binary for x86_64 support and minimum OS ≤ 12.3. Record signing and notarization separately. Ad-hoc signing is not notarization.",
    "Mount the image, copy Freefall.app to Applications, eject and launch offline without developer Python. If Gatekeeper blocks launch, record the exact warning and stop; do not disable protections.",
    "Confirm no automatic downloads, microphone recording or unattended actions. Confirm Ask Before Every Action is on.",
  ],
  [
    "First launch and permissions",
    "Open System Preferences → Security & Privacy → Privacy. Start with permissions denied. Verify no unknown permission appears granted and unavailable tools explain what is missing.",
    "Request Screen Recording for screen reading and Accessibility for input separately. Grant only the desired capability to Freefall, quit and reopen when prompted. Verify OCR using a unique phrase in TextEdit and an approved click in a test document.",
    "Enable voice manually. Test Microphone and Speech Recognition separately. For Automation, check the specific target app after prompting. Verify a denial prevents that operation.",
    "Test Files and Folders with a harmless test file. Keep Full Disk Access off. Revoke a permission, relaunch and confirm the corresponding action fails safely.",
  ],
  [
    "Control and voice",
    "With control off, issue a browser command. No input or launch should occur. Enable control and deny a step; verify no later dependent step runs.",
    "Create two test Chrome profiles. With multiple windows open, say “Chrome kholo, mera second profile open karo, YouTube kholo aur AI agents par search karo.” Confirm profile selection, approval at each step, correct search results and a verified completion log. An ambiguous profile should prompt clarification.",
    "Compose a test Gmail message to yourself. Turn routine approvals off and deny Send. Verify Sent is unchanged. Repeat with explicit approval and verify precisely one delivery. Deny a test form submission and file deletion; verify neither occurs.",
    "Test spoken approval and rejection with a low-risk action. Ensure speech playback cannot approve its own action. Verify only one recording at a time, listening resumes after speech and typing interrupts recording.",
    "Trigger Emergency Stop during navigation and Stop All during speech. Confirm no queued input, stale approvals or resumed recording. Check activity log for accurate cancellation without secrets.",
  ],
  [
    "Models and performance",
    "Run bundled Qwen offline on CPU. In Activity Monitor record peak memory, swap and memory pressure over five requests. Verify the UI remains responsive, cancellation works and switching releases the previous model.",
    "Confirm Muse Glimmer 1.5 is NOT RUNNABLE, Use disabled, no load attempted even after relaunch. Decline download and verify zero transfer. Test progress, cancellation, integrity failure and removal with a small approved model instead.",
    "Test configured cloud providers with non-sensitive prompts, including a custom gateway without model discovery. Verify streamed and ordinary replies, Keychain retention after restart, redacted errors and no local inference during Test All Providers.",
    "Quit; verify microphone and model server stop. Repeat launch and confirm saved settings and permissions accurately reflect system state.",
  ],
];
