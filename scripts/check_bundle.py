#!/usr/bin/env python3
"""Fail unless every Mach-O in Freefall.app has an x86_64 slice that targets macOS 12.3 or older."""
import plistlib
import struct
import sys
from pathlib import Path

LIMIT = (12, 3, 0)
X86_64 = 0x01000007


def _version(value: int) -> tuple:
    return (value >> 16, (value >> 8) & 0xFF, value & 0xFF)


def macho_info(data: bytes):
    """None if not Mach-O, else {"x86_64": bool, "minos": tuple | None}."""
    if len(data) < 32:
        return None
    magic = struct.unpack(">I", data[:4])[0]
    if magic in (0xCAFEBABE, 0xCAFEBABF):  # universal
        count = struct.unpack(">I", data[4:8])[0]
        if count > 30:  # a Java class file shares the magic number
            return None
        wide = magic == 0xCAFEBABF
        for i in range(count):
            entry = 8 + i * (32 if wide else 20)
            cpu = struct.unpack(">I", data[entry:entry + 4])[0]
            if cpu == X86_64:
                offset = struct.unpack(">Q" if wide else ">I", data[entry + 8:entry + (16 if wide else 12)])[0]
                return macho_info(data[offset:])
        return {"x86_64": False, "minos": None}
    if data[:4] != b"\xcf\xfa\xed\xfe":  # thin 64-bit little endian
        return {"x86_64": False, "minos": None} if data[:4] == b"\xce\xfa\xed\xfe" else None
    cpu, _, _, ncmds = struct.unpack("<IIII", data[4:20])
    offset, minos = 32, None
    for _ in range(ncmds):
        command, size = struct.unpack("<II", data[offset:offset + 8])
        if command == 0x32:  # LC_BUILD_VERSION
            minos = _version(struct.unpack("<I", data[offset + 12:offset + 16])[0])
        elif command == 0x24:  # LC_VERSION_MIN_MACOSX
            minos = _version(struct.unpack("<I", data[offset + 8:offset + 12])[0])
        offset += max(size, 8)
    return {"x86_64": cpu == X86_64, "minos": minos}


def main(app: str) -> int:
    root = Path(app)
    plist = plistlib.loads((root / "Contents" / "Info.plist").read_bytes())
    errors = []
    if plist.get("LSMinimumSystemVersion") != "12.3":
        errors.append("Info.plist minimum system version is not 12.3")
    for key in ("NSMicrophoneUsageDescription", "NSSpeechRecognitionUsageDescription", "CFBundleIdentifier"):
        if not plist.get(key):
            errors.append(f"Info.plist is missing {key}")
    if not list(root.rglob("llama-server")):
        errors.append("llama-server is not bundled")
    if not list(root.rglob("Python*")):
        errors.append("the Python runtime is not bundled")
    checked, highest = 0, (0, 0, 0)
    for path in root.rglob("*"):
        if path.is_symlink() or not path.is_file():
            continue
        with open(path, "rb") as fh:
            head = fh.read(4)
        if head not in (b"\xcf\xfa\xed\xfe", b"\xca\xfe\xba\xbe", b"\xca\xfe\xba\xbf", b"\xce\xfa\xed\xfe"):
            continue
        info = macho_info(path.read_bytes())
        if info is None:
            continue
        checked += 1
        name = path.relative_to(root)
        if not info["x86_64"]:
            errors.append(f"{name}: no x86_64 slice")
        elif info["minos"] is None:
            errors.append(f"{name}: unknown minimum OS")
        elif info["minos"] > LIMIT:
            errors.append(f"{name}: needs macOS {'.'.join(map(str, info['minos']))}")
        else:
            highest = max(highest, info["minos"])
    if not checked:
        errors.append("no Mach-O binaries found")
    for error in errors:
        print("FAIL", error)
    if not errors:
        print(f"PASS {checked} x86_64 binaries; highest minimum OS {highest[0]}.{highest[1]} (limit 12.3)")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
