import json
import struct
import tempfile
import time
import unittest
from pathlib import Path

from lunii_maker import device

SEVENTH = Path(r"C:\lunii-backup\lunii-D-2026-12-30-seventh.img")
SNAPSHOT = Path(r"C:\lunii-backup\snapshot-2026-12-29-232845.json")


def tiny_fat32(path: Path):
    """A 1 MB FAT32 volume: 512-byte sectors, 1 sector/cluster, 32 reserved, 2 FATs of 8 sectors, root at cluster 2."""
    bps, spc, res, nf, fatsz, total = 512, 1, 32, 2, 8, 2048
    img = bytearray(total * bps)
    struct.pack_into("<HBHB", img, 11, bps, spc, res, nf)
    struct.pack_into("<I", img, 32, total)
    struct.pack_into("<II", img, 36, fatsz, 0)
    struct.pack_into("<I", img, 44, 2)
    img[82:87] = b"FAT32"
    img[510:512] = b"\x55\xaa"
    fat = [0x0FFFFFF8, 0xFFFFFFFF, 0x0FFFFFFF, 0x0FFFFFFF, 0x0FFFFFFF, 0x0FFFFFFF]  # root=2, .md=3, .pi=4, .content=5
    for k in range(nf):
        struct.pack_into(f"<{len(fat)}I", img, (res + k * fatsz) * bps, *fat)
    data0 = (res + nf * fatsz) * bps

    def entry(name, attr, cl, size):
        e = bytearray(32)
        e[0:11] = name
        e[11] = attr
        struct.pack_into("<H", e, 20, cl >> 16)
        struct.pack_into("<H", e, 26, cl & 0xFFFF)
        struct.pack_into("<I", e, 28, size)
        return bytes(e)

    root = [device.make_lfn(".md", b"MD         "), entry(b"MD         ", 0x22, 3, 5),
            device.make_lfn(".pi", b"PI         "), entry(b"PI         ", 0x22, 4, 16),
            device.make_lfn(".content", b"CONTEN~1   "), entry(b"CONTEN~1   ", 0x12, 5, 0)]
    img[data0:data0 + 32 * len(root)] = b"".join(root)
    img[data0 + 512:data0 + 517] = b"hello"
    img[data0 + 1024:data0 + 1040] = bytes(range(16))
    img[data0 + 5000:data0 + 5010] = b"NOTCOPIED!"       # cluster 11: outside every region
    path.write_bytes(bytes(img))
    return data0


class PartialContainer(unittest.TestCase):
    def test_roundtrip_and_out_of_region(self):
        with tempfile.TemporaryDirectory() as d:
            img, part = Path(d, "t.img"), Path(d, "t.part")
            data0 = tiny_fat32(img)
            info = device.partial_from_image(img, part)
            self.assertTrue(device.is_partial(part))
            self.assertLess(part.stat().st_size, img.stat().st_size)
            full = img.read_bytes()
            with device.Fat32(part) as vol:
                self.assertEqual(vol.read_at(0, 512), full[:512])
                self.assertEqual(vol.read_at(data0, 1024), full[data0:data0 + 1024])   # root + .md merged region
                self.assertEqual(vol.read_at(data0 + 1024, 16), bytes(range(16)))     # .pi
                with self.assertRaises(device.PartialCopyError):
                    vol.read_at(data0 + 5000, 10)
                with self.assertRaises(device.PartialCopyError):
                    vol.read_at(data0 + 3 * 512, 2000)          # starts inside, runs outside
                with self.assertRaises(device.PartialCopyError):
                    vol.read_at(len(full) - 512, 512)
            self.assertEqual(info["device_bytes"], len(full))

    def test_plan_same_on_partial_and_full(self):
        with tempfile.TemporaryDirectory() as d:
            img, part = Path(d, "t.img"), Path(d, "t.part")
            data0 = tiny_fat32(img)
            raw = bytearray(img.read_bytes())
            raw[data0 + 5 * 32:data0 + 6 * 32] = bytes(32)   # wipe .content's entries: zero after .pi
            raw[data0 + 4 * 32:data0 + 5 * 32] = bytes(32)
            img.write_bytes(bytes(raw))
            device.partial_from_image(img, part)
            a = device.plan(img, Path(d, "a.json"))
            b = device.plan(part, Path(d, "b.json"))
            self.assertEqual({k: v for k, v in a.items() if k not in ("image", "fix_file")},
                             {k: v for k, v in b.items() if k not in ("image", "fix_file")})

    def test_guards_in_fix_file(self):
        with tempfile.TemporaryDirectory() as d:
            img = Path(d, "t.img")
            data0 = tiny_fat32(img)
            raw = bytearray(img.read_bytes())
            raw[data0 + 3 * 32:data0 + 4 * 32] = bytes(32)
            img.write_bytes(bytes(raw))
            r = device.plan(img, Path(d, "a.json"))
            self.assertTrue(r["fix_file"])
            names = [g["name"] for g in json.loads(Path(r["fix_file"]).read_text())["guards"]]
            self.assertEqual(names, ["reserved sectors", "FAT1", "FAT2", "root cluster 2"])


@unittest.skipUnless(SEVENTH.exists() and SNAPSHOT.exists(), "seventh image not on this machine")
class PartialSeventh(unittest.TestCase):
    def test_identical_plan(self):
        with tempfile.TemporaryDirectory() as d:
            part = Path(d, "seventh.part")
            t = time.time()
            info = device.partial_from_image(SEVENTH, part)
            secs = time.time() - t
            print(f"\npartial copy of the seventh image: {info['bytes']:,} bytes in {secs:.1f} s; "
                  f"regions {info['regions']}")
            full = device.plan(SEVENTH, Path(d, "full.fix.json"), SNAPSHOT)
            small = device.plan(part, Path(d, "part.fix.json"), SNAPSHOT)
            strip = lambda r: {k: v for k, v in r.items() if k not in ("image", "fix_file")}
            self.assertEqual(strip(full), strip(small))
            fa = json.loads(Path(d, "full.fix.json").read_text())
            fb = json.loads(Path(d, "part.fix.json").read_text())
            fa.pop("image"), fb.pop("image")
            self.assertEqual(fa, fb)
            self.assertEqual(full["changed_bytes"], 13)


if __name__ == "__main__":
    unittest.main()
