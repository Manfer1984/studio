import io
import json
import struct
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from lunii_maker import device
from .test_device_partial import tiny_fat32


def lunii_card(path: Path) -> int:
    """tiny_fat32 plus .cfg (cluster 6) and .logo (cluster 7), a 32-byte .pi (2 packs)."""
    data0 = tiny_fat32(path)
    raw = bytearray(path.read_bytes())

    def entry(name, attr, cl, size):
        e = bytearray(32)
        e[0:11] = name
        e[11] = attr
        struct.pack_into("<H", e, 20, cl >> 16)
        struct.pack_into("<H", e, 26, cl & 0xFFFF)
        struct.pack_into("<I", e, 28, size)
        return bytes(e)

    root = [device.make_lfn(".md", b"MD         "), entry(b"MD         ", 0x22, 3, 5),
            device.make_lfn(".pi", b"PI         "), entry(b"PI         ", 0x22, 4, 32),
            device.make_lfn(".content", b"CONTEN~1   "), entry(b"CONTEN~1   ", 0x12, 5, 0),
            device.make_lfn(".cfg", b"CFG        "), entry(b"CFG        ", 0x22, 6, 4),
            device.make_lfn(".logo", b"LOGO       "), entry(b"LOGO       ", 0x22, 7, 4)]
    raw[data0:data0 + 512] = b"".join(root).ljust(512, b"\0")
    for k in range(2):
        struct.pack_into("<2I", raw, (32 + k * 8) * 512 + 24, 0x0FFFFFFF, 0x0FFFFFFF)
    path.write_bytes(bytes(raw))
    return data0


def snapshot_of(card: Path, out: Path, packs=2):
    raw = card.read_bytes()
    data0 = 48 * 512
    root = raw[data0:data0 + 512]
    out.write_text(json.dumps({"boot_sector": raw[:512].hex(), "root": root.hex(), "packs": packs}))


class Fix(unittest.TestCase):
    def setUp(self):
        self._d = tempfile.TemporaryDirectory()
        self.d = Path(self._d.name)
        self.card = self.d / "card.img"
        self.data0 = lunii_card(self.card)
        self.backup = self.d / "bk"
        self.backup.mkdir()
        self.out = []

    def tearDown(self):
        self._d.cleanup()

    def wipe(self):
        raw = bytearray(self.card.read_bytes())
        raw[self.data0 + 2 * 32:self.data0 + 512] = bytes(512 - 64)   # zeros after .md
        self.card.write_bytes(bytes(raw))

    def run_fix(self, **kw):
        kw.setdefault("interactive", True)
        return device.fix("D:", self.backup, dev_factory=lambda w: device._FileDev(self.card, w),
                          check_fn=lambda d: device.check_image(self.card), say=self.out.append, settle=0,
                          now=lambda: time.struct_time((2026, 12, 30, 12, 0, 0, 0, 0, 0)), **kw)

    def test_healthy_no_write(self):
        before = self.card.read_bytes()
        r = self.run_fix()
        self.assertEqual(r["status"], "healthy")
        self.assertEqual(self.card.read_bytes(), before)
        self.assertEqual(list(self.backup.iterdir()), [])

    def test_declined_then_yes(self):
        snapshot_of(self.card, self.backup / "snapshot-2026-12-29-000000.json")
        self.wipe()
        wiped = self.card.read_bytes()
        r = self.run_fix(confirm=lambda p: "non")
        self.assertEqual(r["status"], "cancelled")
        self.assertEqual(self.card.read_bytes(), wiped)
        self.assertTrue((self.backup / "lunii-D-2026-12-30-120000.partial").exists())
        r = self.run_fix(yes=True)
        self.assertEqual(r["status"], "repaired")
        self.assertTrue(r["check_after"]["ok"])
        self.assertEqual(r["packs_from_pi"], 2)
        self.assertNotEqual(self.card.read_bytes(), wiped)
        print("\n" + "\n".join(self.out))
        print(json.dumps({k: r[k] for k in ("status", "packs_from_pi", "packs_snapshot", "snapshot")}, indent=1))

    def test_confirm_oui(self):
        snapshot_of(self.card, self.backup / "snapshot-2026-12-29-000000.json")
        self.wipe()
        self.assertEqual(self.run_fix(confirm=lambda p: "OUI")["status"], "repaired")

    def test_dry_run_never_writes(self):
        snapshot_of(self.card, self.backup / "snapshot-2026-12-29-000000.json")
        self.wipe()
        wiped = self.card.read_bytes()
        self.assertEqual(self.run_fix(dry_run=True, yes=True)["status"], "dry-run")
        self.assertEqual(self.card.read_bytes(), wiped)

    def test_non_interactive_without_yes(self):
        snapshot_of(self.card, self.backup / "snapshot-2026-12-29-000000.json")
        self.wipe()
        wiped = self.card.read_bytes()
        r = self.run_fix(interactive=False)
        self.assertEqual(r["status"], "not-confirmed")
        self.assertIn("device apply", r["apply_command"])
        self.assertEqual(self.card.read_bytes(), wiped)

    def test_snapshot_pi_size_mismatch_refused(self):
        snapshot_of(self.card, self.backup / "snapshot-2026-12-29-000000.json")
        snapshot_of_raw = self.backup / "snapshot-2026-12-29-000000.json"
        snap = json.loads(snapshot_of_raw.read_text())
        root = bytearray(bytes.fromhex(snap["root"]))
        root[3 * 32 + 28] = 48
        snap["root"] = root.hex()
        snapshot_of_raw.write_text(json.dumps(snap))
        raw = bytearray(self.card.read_bytes())            # only what follows .pi is wiped: .pi stays at 32 bytes
        raw[self.data0 + 4 * 32:self.data0 + 512] = bytes(512 - 128)
        self.card.write_bytes(bytes(raw))
        wiped = self.card.read_bytes()
        r = self.run_fix(yes=True)
        self.assertEqual(r["status"], "refused")
        self.assertTrue(any("snapshot says 48" in x for x in r["refusals"]))
        self.assertEqual(self.card.read_bytes(), wiped)

    def test_other_card_snapshot_refused_when_explicit(self):
        snap = self.backup / "snap.json"
        snapshot_of(self.card, snap)
        d = json.loads(snap.read_text())
        d["boot_sector"] = "00" * 512
        snap.write_text(json.dumps(d))
        self.wipe()
        wiped = self.card.read_bytes()
        r = self.run_fix(yes=True, snapshot=snap)
        self.assertEqual(r["status"], "refused")
        self.assertEqual(self.card.read_bytes(), wiped)

    def test_no_snapshot_missing_pi_refused(self):
        self.wipe()
        wiped = self.card.read_bytes()
        r = self.run_fix(yes=True)
        self.assertEqual(r["status"], "refused")
        self.assertTrue(any(".pi" in x for x in r["refusals"]))
        self.assertEqual(self.card.read_bytes(), wiped)

    def test_not_admin(self):
        self.wipe()

        def deny(write):
            raise PermissionError("denied")
        r = device.fix("D:", self.backup, dev_factory=deny, check_fn=lambda d: device.check_image(self.card),
                       say=self.out.append, interactive=True)
        self.assertEqual(r["status"], "not-admin")
        self.assertTrue(any("Run as administrator" in x for x in self.out))


if __name__ == "__main__":
    unittest.main()
