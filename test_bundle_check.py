import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from check_bundle import macho_info  # noqa: E402


def thin(major, minor, cpu=0x01000007):
    header = b"\xcf\xfa\xed\xfe" + struct.pack("<IIIIIII", cpu, 3, 2, 1, 24, 0, 0)
    return header + struct.pack("<IIIIII", 0x32, 24, 1, (major << 16) | (minor << 8), 0, 0)


def test_thin_and_universal():
    assert macho_info(thin(12, 0)) == {"x86_64": True, "minos": (12, 0, 0)}
    assert macho_info(thin(13, 3))["minos"] > (12, 3, 0)
    fat = struct.pack(">IIIIIII", 0xCAFEBABE, 1, 0x01000007, 3, 64, 56, 0).ljust(64, b"\0") + thin(10, 9)
    assert macho_info(fat)["minos"] == (10, 9, 0)
    assert not macho_info(thin(12, 0, cpu=0x0100000C))["x86_64"]
    assert macho_info(b"not a binary" * 5) is None
