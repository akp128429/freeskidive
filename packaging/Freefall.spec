# PyInstaller spec: x86_64 Freefall.app with Python, the brain and llama-server inside.
import os

root = os.path.abspath(os.path.join(SPECPATH, ".."))
identity = os.environ.get("SIGN_IDENTITY") or None
entitlements = os.path.join(SPECPATH, "entitlements.plist")

a = Analysis(
    [os.path.join(root, "main.py")],
    pathex=[root],
    binaries=[(os.path.join(root, "build", "llama-server"), "bin")],
    hiddenimports=["brain", "ui", "browser_control", "objc", "AppKit", "Foundation", "Quartz", "ApplicationServices", "Vision",
                   "Speech", "AVFoundation", "Security"],
    excludes=["tkinter", "numpy", "pytest"],
)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="Freefall", console=False, upx=False,
          target_arch="x86_64", codesign_identity=identity, entitlements_file=entitlements if identity else None)
coll = COLLECT(exe, a.binaries, a.datas, name="Freefall", upx=False)
app = BUNDLE(
    coll,
    name="Freefall.app",
    bundle_identifier="com.freefall.agent",
    version="1.0.0",
    info_plist={
        "CFBundleName": "Freefall",
        "CFBundleDisplayName": "Freefall",
        "CFBundleShortVersionString": "1.0.0",
        "CFBundleVersion": "1",
        "LSMinimumSystemVersion": "12.3",
        "NSHighResolutionCapable": True,
        "NSMicrophoneUsageDescription": "Freefall records your voice only after you press the Mic button.",
        "NSSpeechRecognitionUsageDescription": "Freefall turns your spoken command into text.",
        "NSDesktopFolderUsageDescription": "Freefall opens Desktop files when your task asks for it.",
        "NSDocumentsFolderUsageDescription": "Freefall opens Documents files when your task asks for it.",
        "NSDownloadsFolderUsageDescription": "Freefall opens Downloads files when your task asks for it.",
    },
)
