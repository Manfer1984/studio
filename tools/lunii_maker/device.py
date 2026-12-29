"""Lunii SD card: check, back up and repair the root folder (FAT32).

Known problem (Lunii firmware 3.1, seen seven times in 2026-12): sometimes, usually after new packs were transferred and
played, the Lunii rewrites `.md` (same content, new cluster) and rewrites the first 512-byte sector of the root folder with
only the volume label and `.md`, then zeros. A zero entry means "end of folder", so `.pi` (pack index), `.content` (packs), `.cfg` and `.logo` vanish and the
Lunii shows no story, although every file is still on the card. The next time the card is plugged in, Windows creates
"System Volume Information" in the first free entry, right after `.md`: that is a result of the wipe, not its cause
(moving it to the end did not prevent the third wipe). Once the entries are visible again there can be two of them.

    device check D:              no admin. Says whether the root folder looks healthy
    device snapshot D: [file]    admin, read-only. Saves the healthy root folder (a few KB) for `plan --snapshot`
    device image D: card.img --partial
                                 admin, read-only. Copy of only what plan/apply need (a few MB, seconds): do this first
    device image D: card.img     admin, read-only. Full copy of the whole card (8 GB, minutes): optional extra backup
    device plan card.img fix.json
                                 no admin. Works on the copy only (full or partial): builds the repaired root folder, prints the result
    device apply fix.json        admin. Writes the planned bytes, only if the card still matches the copy
    device fix D: [--backup-dir DIR] [--snapshot FILE] [--yes] [--dry-run]
                                 admin. All of the above in one step: check, partial copy, plan with the newest matching
                                 snapshot, summary, confirmation, apply, check again. Refuses (writes nothing) if the
                                 result lacks .md/.pi/.content/.cfg/.logo or the .pi size differs from the snapshot

The repair makes the hidden entries visible again (zeros -> free entries), rebuilds a lost long name (".logo", ...),
frees a duplicate "System Volume Information" and moves the remaining one to the end of the folder.
A `.md` that the Lunii left empty is restored from a backup with `device check D: --restore-md backup.md`.
"""
import ctypes
import hashlib
import json
import os
import struct
import sys
import time
from pathlib import Path

# Long names of the files the Lunii keeps in its root, by the short name Windows gives them
LUNII_NAMES = {"MD~1": ".md", "PI~1": ".pi", "CFG~1": ".cfg", "CONTEN~1": ".content", "LOGO~1": ".logo",
               "NM~1": ".nm", "BT~1": ".bt"}
SVI = "System Volume Information"
ENTRY = 32


# ------------------------------------------------------------------ FAT32 (read-only, image or any file)
PARTIAL_MAGIC = b"LUNIIPART\x01"


class PartialCopyError(ValueError):
    """A read touched bytes that the partial copy does not hold."""


class _RawFile:
    def __init__(self, f):
        self.f = f

    def read_at(self, off: int, n: int) -> bytes:
        self.f.seek(off)
        return self.f.read(n)

    def close(self):
        self.f.close()


class PartialCopy:
    """Container written by `device image --partial`: the device size, then regions (offset, length, data).
    Layout: MAGIC, region data one after the other, JSON index, trailer <QQ> (index position, index length).
    A read inside the stored regions returns the bytes; any other read raises PartialCopyError (never zeros)."""

    def __init__(self, f):
        self.f = f
        f.seek(0, 2)
        size = f.tell()
        f.seek(size - 16)
        pos, ln = struct.unpack("<QQ", f.read(16))
        f.seek(pos)
        index = json.loads(f.read(ln))
        self.device_size = index["device_size"]
        self.source = index.get("source", "")
        self.regions = [(r["offset"], r["length"], r["pos"], r.get("why", "")) for r in index["regions"]]

    def read_at(self, off: int, n: int) -> bytes:
        for o, ln, pos, _ in self.regions:          # regions are sorted and merged: no two are contiguous
            if o <= off and off + n <= o + ln:
                self.f.seek(pos + off - o)
                return self.f.read(n)
        raise PartialCopyError(
            f"bytes {off}..{off + n - 1} are not in the partial copy (it holds "
            f"{', '.join(f'{o}..{o + ln - 1} {why}' for o, ln, _, why in self.regions)}). "
            "Make a full image with `device image D: <file>` (without --partial) and plan on that")

    def close(self):
        self.f.close()


def open_source(path: Path):
    f = open(path, "rb")
    if f.read(len(PARTIAL_MAGIC)) == PARTIAL_MAGIC:
        return PartialCopy(f)
    return _RawFile(f)


def is_partial(path: Path) -> bool:
    with open(path, "rb") as f:
        return f.read(len(PARTIAL_MAGIC)) == PARTIAL_MAGIC


class Fat32:
    def __init__(self, path: Path):
        self.src = open_source(path)
        self.f = self.src
        self.boot = self.read_at(0, 512)
        b = self.boot
        if b[510:512] != b"\x55\xaa" or b[82:87] != b"FAT32":
            raise ValueError(f"{path} is not a FAT32 volume image")
        self.bps, self.spc, self.res, self.nf = struct.unpack_from("<HBHB", b, 11)
        self.fatsz, self.root = struct.unpack_from("<I", b, 36)[0], struct.unpack_from("<I", b, 44)[0]
        self.cs = self.bps * self.spc
        self.data0 = (self.res + self.nf * self.fatsz) * self.bps
        raw = self.read_at(self.res * self.bps, self.fatsz * self.bps)
        self.fat = struct.unpack(f"<{len(raw) // 4}I", raw)

    def close(self):
        self.src.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def read_at(self, off: int, n: int) -> bytes:
        return self.src.read_at(off, n)

    def cluster_offset(self, c: int) -> int:
        return self.data0 + (c - 2) * self.cs

    def chain(self, c: int) -> list[int]:
        out, seen = [], set()
        while 2 <= c < 0x0FFFFFF8 and c not in seen and c < len(self.fat):
            out.append(c)
            seen.add(c)
            c = self.fat[c] & 0x0FFFFFFF
        return out

    def guards(self) -> list[tuple[str, int, int]]:
        """Regions that plan reads and apply must find unchanged on the card: (name, offset, length)."""
        fat = self.res * self.bps
        out = [("reserved sectors", 0, fat), ("FAT1", fat, self.fatsz * self.bps)]
        if self.nf > 1:
            out.append(("FAT2", fat + self.fatsz * self.bps, self.fatsz * self.bps))
        out += [(f"root cluster {c}", self.cluster_offset(c), self.cs) for c in self.chain(self.root)]
        return out


def lfn_checksum(short: bytes) -> int:
    s = 0
    for c in short:
        s = (((s & 1) << 7) + (s >> 1) + c) & 0xFF
    return s


def make_lfn(name: str, short: bytes) -> bytes:
    """One long-name entry (names up to 13 characters)."""
    chars = [ord(c) for c in name] + [0]
    chars += [0xFFFF] * (13 - len(chars))
    e = bytearray(ENTRY)
    e[0] = 0x41
    for i, pos in enumerate(list(range(1, 11, 2)) + list(range(14, 26, 2)) + list(range(28, 32, 2))):
        e[pos:pos + 2] = chars[i].to_bytes(2, "little")
    e[11], e[13] = 0x0F, lfn_checksum(short)
    return bytes(e)


def short_name(e: bytes) -> str:
    base, ext = e[0:8].decode("latin-1").rstrip(), e[8:11].decode("latin-1").rstrip()
    return base + ("." + ext if ext else "")


def is_plausible(e: bytes) -> bool:
    """A live entry worth keeping: long-name piece, or short entry with a printable name."""
    if e[0] in (0x00, 0xE5):
        return False
    if e[11] == 0x0F:
        return True
    return e[11] & 0xC0 == 0 and all(0x20 <= c < 0x7F for c in e[0:11])


def list_names(buf: bytes) -> list[dict]:
    """Entries as Windows / the Lunii see them: stop at the first zero entry."""
    out, parts = [], []
    for i in range(0, len(buf) - ENTRY + 1, ENTRY):
        e = buf[i:i + ENTRY]
        if e[0] == 0:
            break
        if e[0] == 0xE5:
            parts = []
            continue
        if e[11] == 0x0F:
            parts.append(e)
            continue
        if e[11] & 0x08:  # volume label
            parts = []
            continue
        name = short_name(e)
        if parts and all(p[13] == lfn_checksum(e[:11]) for p in parts):
            raw = b"".join(p[1:11] + p[14:26] + p[28:32] for p in reversed(parts))
            name = raw.decode("utf-16-le").split("\x00")[0]
        cl = (struct.unpack_from("<H", e, 20)[0] << 16) | struct.unpack_from("<H", e, 26)[0]
        out.append({"name": name, "index": i // ENTRY, "cluster": cl, "size": struct.unpack_from("<I", e, 28)[0],
                    "dir": bool(e[11] & 0x10)})
        parts = []
    return out


def plan(image: Path, out: Path, snapshot: Path | None = None) -> dict:
    with Fat32(image) as vol:
        return _plan(vol, image, out, snapshot)


def _plan(vol: Fat32, image: Path, out: Path, snapshot: Path | None = None) -> dict:
    base = vol.cluster_offset(vol.root)
    orig = vol.read_at(base, vol.cs)            # first cluster of the root folder (1024 entries with 32 KB clusters)
    buf = bytearray(orig)
    n = len(buf) // ENTRY
    E = lambda i: slice(i * ENTRY, (i + 1) * ENTRY)
    notes = []

    # 1. zero entries in the middle of the folder: turn them into free entries so the entries after them show again
    end = next((i for i in range(n) if buf[i * ENTRY] == 0), n)
    last = max((i for i in range(end, n) if is_plausible(buf[E(i)])), default=None)
    if last is not None:
        for i in range(end, last):
            if buf[i * ENTRY] == 0:
                buf[i * ENTRY] = 0xE5
        notes.append(f"zero entries from {end} marked free: entries up to {last} visible again")

    # 2. Lunii files that lost their long name (".logo" shown as "LOGO~1"): rebuild it in the free entry before them
    for i in range(1, n):
        e = bytes(buf[E(i)])
        if e[0] == 0:
            break
        if e[0] == 0xE5 or e[11] == 0x0F:
            continue
        sn = short_name(e)
        prev = bytes(buf[E(i - 1)])
        has_lfn = prev[11] == 0x0F and prev[0] != 0xE5 and prev[13] == lfn_checksum(e[:11])
        if sn in LUNII_NAMES and not has_lfn:
            if prev[0] in (0x00, 0xE5):
                buf[E(i - 1)] = make_lfn(LUNII_NAMES[sn], e[:11])
                notes.append(f"long name {LUNII_NAMES[sn]} rebuilt for {sn}")
            else:
                notes.append(f"warning: {sn} has no long name and no free entry before it")

    def block_start(i: int) -> int:             # first long-name entry of the short entry at index i
        while i > 0 and buf[(i - 1) * ENTRY + 11] == 0x0F and buf[(i - 1) * ENTRY] != 0xE5:
            i -= 1
        return i

    def place(block: list[bytes]) -> int | None:
        """Write a block of entries into the first free run after the last visible entry. If the run uses the
        end-of-folder zeros, the entry after it must stay a zero, so that old deleted entries do not come back."""
        free = lambda i: buf[i * ENTRY] in (0x00, 0xE5)
        visible = list_names(bytes(buf))
        pos = max((x["index"] for x in visible), default=0) + 1
        while pos + len(block) < n and not (all(free(pos + k) for k in range(len(block))) and
                                            (buf[(pos + len(block) - 1) * ENTRY] != 0 or
                                             buf[(pos + len(block)) * ENTRY] == 0)):
            pos += 1
        if pos + len(block) >= n:
            return None
        for k, e in enumerate(block):
            buf[E(pos + k)] = e
        return pos + len(block) - 1

    # 3a. Lunii files whose entries were erased, not only hidden: take them back from a snapshot of the healthy card
    if snapshot:
        snap = json.loads(Path(snapshot).read_text(encoding="utf-8"))
        if bytes.fromhex(snap["boot_sector"]) != vol.boot:
            raise ValueError(f"{snapshot} is a snapshot of another card")
        sroot = bytes.fromhex(snap["root"])
        have = {x["name"] for x in list_names(bytes(buf))}
        for x in list_names(sroot):
            if x["name"] not in LUNII_NAMES.values() or x["name"] in have or x["name"] == ".md":
                continue
            s = x["index"]
            while s > 0 and sroot[(s - 1) * ENTRY + 11] == 0x0F and sroot[(s - 1) * ENTRY] != 0xE5:
                s -= 1
            block = [sroot[i * ENTRY:(i + 1) * ENTRY] for i in range(s, x["index"] + 1)]
            cl = x["cluster"]
            if (x["dir"] or x["size"]) and not (2 <= cl < len(vol.fat) and vol.fat[cl] & 0x0FFFFFFF):
                notes.append(f"warning: {x['name']} not restored: its cluster {cl} is free on the card now")
                continue
            at = place(block)
            notes.append(f"{x['name']} restored from the snapshot at entry {at}" if at is not None
                         else f"warning: no room to restore {x['name']}")
        if ".md" not in have:
            notes.append("warning: .md has no entry on the card; the snapshot does not restore it (ask for help)")

    # 3. Windows recreates "System Volume Information" in the first free entry after a wipe, so once the hidden
    #    entries are visible again there can be two. Keep the last one, free the others (their few KB of clusters
    #    stay allocated but unused, which is harmless).
    #    A wipe can also zero only the long name of an old one, leaving a bare "SYSTEM~1" entry: that is a duplicate
    #    too, as long as a properly named one remains.
    names = list_names(bytes(buf))
    svis = [x for x in names if x["name"] == SVI]
    if svis:
        for orphan in (x for x in names if x["name"].upper() == "SYSTEM~1"):
            for i in range(block_start(orphan["index"]), orphan["index"] + 1):
                buf[i * ENTRY] = 0xE5
            notes.append(f"'SYSTEM~1' at entry {orphan['index']} (an old '{SVI}' that lost its long name) freed")
    for dup in svis[:-1]:
        for i in range(block_start(dup["index"]), dup["index"] + 1):
            buf[i * ENTRY] = 0xE5
        notes.append(f"duplicate '{SVI}' at entry {dup['index']} freed (the one at entry {svis[-1]['index']} is kept)")

    # 4. "System Volume Information" before Lunii files: move it to the end of the folder
    names = list_names(bytes(buf))
    svi = next((x for x in names if x["name"] == SVI), None)
    if svi and any(x["index"] > svi["index"] and x["name"] != ".md" for x in names):
        first = block_start(svi["index"])
        block = [bytes(buf[E(i)]) for i in range(first, svi["index"] + 1)]
        saved = bytes(buf)
        for i in range(first, svi["index"] + 1):
            buf[i * ENTRY] = 0xE5
        at = place(block)
        if at is not None:
            notes.append(f"'{SVI}' moved from entry {svi['index']} to {at}")
        else:
            buf[:] = saved
            notes.append(f"warning: no room to move '{SVI}' to the end of the folder")

    changed = [i for i in range(len(buf)) if buf[i] != orig[i]]
    after = list_names(bytes(buf))
    result = {"image": str(image), "before": [x["name"] for x in list_names(orig)],
              "after": [f"{x['name']} ({x['size']} bytes)" if not x["dir"] else x["name"] + "/" for x in after],
              "notes": notes, "changed_bytes": len(changed)}
    missing = [v for v in (".md", ".pi", ".content") if v not in [x["name"] for x in after]]
    if missing:
        result["warning"] = f"still missing after the repair: {', '.join(missing)}"
    if changed:
        lo = changed[0] // vol.bps * vol.bps
        hi = -(-(changed[-1] + 1) // vol.bps) * vol.bps
        out.write_text(json.dumps({
            "image": str(image), "offset": base + lo,
            "boot_sector": vol.boot.hex(),
            "guards": [{"name": n, "offset": o, "length": ln, "sha256": hashlib.sha256(vol.read_at(o, ln)).hexdigest()}
                       for n, o, ln in vol.guards()],
            "before": orig[lo:hi].hex(), "after": bytes(buf[lo:hi]).hex()}, indent=1), encoding="utf-8")
        result["fix_file"] = str(out)
    else:
        result["fix_file"] = None
        result["notes"].append("nothing to repair in the root folder")
    md = next((x for x in after if x["name"] == ".md"), None)
    if md and md["size"] == 0:
        result["md"] = "empty: after apply, run `device check D: --restore-md <backup of .md>`"
    return result


# ------------------------------------------------------------------ raw volume access (Windows, administrator)
def _volume(drive: str, write: bool):
    from ctypes import wintypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateFileW.restype = wintypes.HANDLE
    access = 0x80000000 | (0x40000000 if write else 0)
    h = k32.CreateFileW(rf"\\.\{drive.rstrip(':\\')}:", access, 0x3, None, 3, 0, None)
    if h == wintypes.HANDLE(-1).value:
        raise PermissionError(f"cannot open drive {drive} (error {ctypes.get_last_error()}): "
                              "run this in a PowerShell window opened with 'Run as administrator'")
    return k32, h


def _io(k32, h, pos: int, data: bytes | None = None, n: int = 0) -> bytes:
    from ctypes import wintypes
    if not k32.SetFilePointerEx(h, ctypes.c_longlong(pos), None, 0):
        raise OSError(ctypes.get_last_error(), "seek failed")
    done = wintypes.DWORD()
    if data is None:
        buf = ctypes.create_string_buffer(n)
        if not k32.ReadFile(h, buf, n, ctypes.byref(done), None) or done.value != n:
            raise OSError(ctypes.get_last_error(), "read failed")
        return buf.raw
    buf = ctypes.create_string_buffer(data, len(data))
    if not k32.WriteFile(h, buf, len(data), ctypes.byref(done), None) or done.value != len(data):
        raise OSError(ctypes.get_last_error(), "write failed")
    return b""


def image(drive: str, out: Path, partial: bool = False) -> dict:
    """Read-only copy of the whole volume, or (partial) of the regions plan and apply need."""
    k32, h = _volume(drive, write=False)
    out.parent.mkdir(parents=True, exist_ok=True)
    done, start, chunk = 0, time.time(), 4 * 1024 * 1024
    try:
        if partial:
            res = build_partial(lambda off, n: _io(k32, h, off, n=n), out, source=drive)
            res["seconds"] = round(time.time() - start, 1)
            return res
        with open(out, "wb") as dst:
            while True:
                try:
                    block = _io(k32, h, done, n=chunk)
                except OSError:
                    break  # end of the volume (last read is shorter)
                dst.write(block)
                done += len(block)
                print(f"\r{done / 2**20:,.0f} MB", end="", file=sys.stderr, flush=True)
    finally:
        k32.CloseHandle(h)
    print(file=sys.stderr)
    Fat32(out).close()  # sanity check: the copy is a FAT32 volume
    return {"image": str(out), "bytes": done, "seconds": round(time.time() - start)}


def _read_big(read, off: int, n: int, chunk: int = 4 * 2**20) -> bytes:
    return b"".join(read(off + i, min(chunk, n - i)) for i in range(0, n, chunk))


def build_partial(read, out: Path, source: str = "") -> dict:
    """Write a partial copy. `read(offset, length)` returns exactly `length` bytes of the volume (a raw device needs
    sector-aligned reads: every region here is). Regions: reserved sectors (boot sector, FSInfo, backup boot), both FATs,
    every cluster of the root folder, and the clusters of the small files `.md` / `.pi` and of the `.content` folder
    listing, which are read from the root folder as plan does."""
    boot = read(0, 512)
    if boot[510:512] != b"\x55\xaa" or boot[82:87] != b"FAT32":
        raise ValueError(f"{source} is not a FAT32 volume")
    bps, spc, res, nf = struct.unpack_from("<HBHB", boot, 11)
    fatsz, root = struct.unpack_from("<I", boot, 36)[0], struct.unpack_from("<I", boot, 44)[0]
    total = struct.unpack_from("<I", boot, 32)[0] * bps
    cs, data0 = bps * spc, (res + nf * fatsz) * bps
    wanted: list[tuple[int, int, str]] = [(0, res * bps, "reserved sectors")]
    for k in range(nf):
        wanted.append(((res + k * fatsz) * bps, fatsz * bps, f"FAT{k + 1}"))
    fat = struct.unpack(f"<{fatsz * bps // 4}I", _read_big(read, res * bps, fatsz * bps))

    def chain(c, limit=4096):
        out_, seen = [], set()
        while 2 <= c < 0x0FFFFFF8 and c not in seen and c < len(fat) and len(out_) < limit:
            out_.append(c)
            seen.add(c)
            c = fat[c] & 0x0FFFFFFF
        return out_

    rootbuf = b""
    for c in chain(root):
        wanted.append((data0 + (c - 2) * cs, cs, "root folder"))
        rootbuf += read(data0 + (c - 2) * cs, cs)
    for x in list_names(rootbuf):
        if x["name"] in (".md", ".pi", ".content"):
            n = max(1, -(-x["size"] // cs)) if not x["dir"] else 64
            for c in chain(x["cluster"], n)[:n]:
                wanted.append((data0 + (c - 2) * cs, cs, f"{x['name']}"))
    wanted.sort()
    merged: list[list] = []
    for o, ln, why in wanted:
        if merged and o <= merged[-1][0] + merged[-1][1]:
            end = max(merged[-1][0] + merged[-1][1], o + ln)
            merged[-1][1] = end - merged[-1][0]
            if why not in merged[-1][2].split(" + "):
                merged[-1][2] += " + " + why
        else:
            merged.append([o, ln, why])
    regions, pos = [], len(PARTIAL_MAGIC)
    with open(out, "wb") as dst:
        dst.write(PARTIAL_MAGIC)
        for o, ln, why in merged:
            dst.write(_read_big(read, o, ln))
            regions.append({"offset": o, "length": ln, "pos": pos, "why": why})
            pos += ln
        index = json.dumps({"version": 1, "device_size": total, "source": source, "regions": regions}).encode()
        dst.write(index)
        dst.write(struct.pack("<QQ", pos, len(index)))
    with Fat32(out) as vol:                      # sanity check: plan can read it
        vol.read_at(vol.cluster_offset(vol.root), vol.cs)
    return {"image": str(out), "partial": True, "device_bytes": total, "bytes": pos + len(index) + 16,
            "regions": [(r["offset"], r["length"], r["why"]) for r in regions]}


def partial_from_image(img: Path, out: Path) -> dict:
    """Same code path as the device, reading a full image file instead."""
    with open(img, "rb") as f:
        def read(off, n):
            f.seek(off)
            b = f.read(n)
            if len(b) != n:
                raise OSError("short read")
            return b
        return build_partial(read, out, source=str(img))


def snapshot(drive: str, out: Path | None = None) -> dict:
    """Save the root folder of a healthy card (a few KB). `plan --snapshot` uses it to bring back entries that a
    wipe erased completely. Take a new one after every transfer, once `check` says ok."""
    res = check(drive)
    if not res["ok"]:
        raise RuntimeError("the card is not healthy (run `device check`): a snapshot must be taken from a good card")
    k32, h = _volume(drive, write=False)
    try:
        boot = _io(k32, h, 0, n=512)
        bps, spc, rsv, nf = struct.unpack_from("<HBHB", boot, 11)
        fatsz, root = struct.unpack_from("<I", boot, 36)[0], struct.unpack_from("<I", boot, 44)[0]
        off = (rsv + nf * fatsz) * bps + (root - 2) * bps * spc
        data = _io(k32, h, off, n=bps * spc)       # first cluster of the root folder, as plan reads it
    finally:
        k32.CloseHandle(h)
    names = [x["name"] for x in list_names(data)]
    missing = [v for v in (".md", ".pi", ".content") if v not in names]
    if missing:
        raise RuntimeError(f"the root folder read from the card lacks {', '.join(missing)}: no snapshot saved")
    if out is None:
        out = Path(r"C:\lunii-backup") / time.strftime("snapshot-%Y-%m-%d-%H%M%S.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    md = Path(drive.rstrip(":\\") + ":\\") / ".md"
    out.write_text(json.dumps({"drive": drive, "time": time.strftime("%Y-%m-%d %H:%M:%S"), "packs": res.get("packs"),
                               "names": names, "boot_sector": boot.hex(), "root_offset": off, "root": data.hex(),
                               "md": md.read_bytes().hex()}, indent=1), encoding="utf-8")
    return {"snapshot": str(out), "names": names, "packs": res.get("packs")}


class _Dev:
    """Raw volume handle (Windows, administrator). Tests use _FileDev, which has the same methods on a plain file."""

    def __init__(self, drive: str, write: bool):
        self.k32, self.h = _volume(drive, write)

    def read(self, off: int, n: int) -> bytes:
        return _io(self.k32, self.h, off, n=n)

    def write(self, off: int, data: bytes):
        _io(self.k32, self.h, off, data=data)
        self.k32.FlushFileBuffers(self.h)

    def lock(self) -> bool:
        return bool(self.k32.DeviceIoControl(self.h, 0x90018, None, 0, None, 0, ctypes.byref(ctypes.c_ulong()), None))

    def release(self):
        self.k32.DeviceIoControl(self.h, 0x90020, None, 0, None, 0, ctypes.byref(ctypes.c_ulong()), None)  # dismount: re-read
        self.k32.DeviceIoControl(self.h, 0x9001C, None, 0, None, 0, ctypes.byref(ctypes.c_ulong()), None)  # unlock

    def close(self):
        self.k32.CloseHandle(self.h)


class _FileDev:
    def __init__(self, path: Path, write: bool = False):
        self.f = open(path, "r+b" if write else "rb")

    def read(self, off: int, n: int) -> bytes:
        self.f.seek(off)
        b = self.f.read(n)
        if len(b) != n:
            raise OSError("short read")
        return b

    def write(self, off: int, data: bytes):
        self.f.seek(off)
        self.f.write(data)
        self.f.flush()

    def lock(self) -> bool:
        return True

    def release(self):
        pass

    def close(self):
        self.f.close()


def apply(fix_file: Path, drive: str, dev_factory=None) -> dict:
    """`dev_factory(write: bool)` returns the device object; default is the raw volume of `drive`."""
    fix = json.loads(fix_file.read_text(encoding="utf-8"))
    before, after = bytes.fromhex(fix["before"]), bytes.fromhex(fix["after"])
    dev = dev_factory(True) if dev_factory else _Dev(drive, True)
    try:
        if dev.read(0, 512) != bytes.fromhex(fix["boot_sector"]):
            raise RuntimeError(f"drive {drive} is not the card of {fix['image']}: nothing written")
        if not dev.lock():
            raise RuntimeError("the card is in use: close STUdio and any File Explorer window on it, then retry")
        current = dev.read(fix["offset"], len(before))
        if current == after:
            status = "already repaired"
        elif current != before:
            raise RuntimeError("the card changed since the copy was made: make a new copy and plan again. "
                               "Nothing written")
        elif bad := [g["name"] for g in fix.get("guards", [])
                     if hashlib.sha256(_read_big(dev.read, g["offset"], g["length"])).hexdigest() != g["sha256"]]:
            raise RuntimeError(f"the card changed since the copy was made ({', '.join(bad)} differ): make a new copy "
                               "and plan again. Nothing written")
        else:
            dev.write(fix["offset"], after)
            if dev.read(fix["offset"], len(after)) != after:
                raise RuntimeError("read-back check failed: restore the copy and ask for help")
            status = "repaired"
        dev.release()
    finally:
        dev.close()
    return {"drive": drive, "status": status, "bytes": len(after)}


# ------------------------------------------------------------------ check (no admin)
def check(drive: str, restore_md: Path | None = None, save_md: Path | None = None) -> dict:
    root = Path(drive.rstrip(":\\") + ":\\")
    if not root.exists():
        raise FileNotFoundError(f"{root} not found: is the Lunii plugged in and switched on?")
    order = [e.name for e in os.scandir(root)]      # FAT returns entries in folder order
    res = {"drive": str(root), "root": order, "problems": [], "advice": []}
    md, pi, content = root / ".md", root / ".pi", root / ".content"
    if restore_md:
        backup = restore_md.read_bytes()
        if md.exists() and md.stat().st_size == 0:
            with open(md, "r+b") as f:  # hidden file: open the existing one, not a new one
                f.write(backup)
                f.truncate()
            res["advice"].append(f".md restored from {restore_md}")
        elif md.exists() and md.read_bytes() != backup:
            res["problems"].append(".md differs from the backup: not touched (only an empty .md is restored)")
    if not md.exists():
        res["problems"].append(".md missing: this is not a Lunii, or its root folder is damaged")
    elif md.stat().st_size == 0:
        res["problems"].append(".md is empty: restore it with --restore-md <backup>")
    elif save_md:
        save_md.parent.mkdir(parents=True, exist_ok=True)
        save_md.write_bytes(md.read_bytes())
        res["advice"].append(f".md saved to {save_md}")
    if not pi.exists() or not content.exists():
        res["problems"].append(".pi or .content missing: the Lunii shows no story. The files are probably still on "
                               "the card: run `device image`, then `device plan` and `device apply`")
    else:
        data = pi.read_bytes()
        uuids = [data[i:i + 16].hex() for i in range(0, len(data) - 15, 16)]
        folders = {p.name.upper() for p in content.iterdir()}
        missing = [u for u in uuids if u[-8:].upper() not in folders]
        res["packs"] = len(uuids)
        if missing:
            res["problems"].append(f"{len(missing)} pack(s) of .pi have no folder in .content")
    if SVI in order:
        # .md may follow it on purpose: the "md last" layout puts .md at the end of the first sector
        after_svi = [n for n in order[order.index(SVI) + 1:] if n in (".pi", ".content", ".cfg", ".logo")]
        if after_svi:
            res["advice"].append(f"'{SVI}' comes before {', '.join(after_svi)}: harmless by itself, but it usually "
                                 "means the Lunii wiped its root folder once. `device plan` moves it to the end")
    res["ok"] = not res["problems"]
    return res


# ------------------------------------------------------------------ fix: copy + plan + apply in one step
ADMIN_HELP = ("cannot read the card: close this window, open PowerShell with 'Run as administrator' "
              "(right click on PowerShell > Run as administrator) and run the same command again")
REQUIRED = (".md", ".pi", ".content", ".cfg", ".logo")


def check_image(path: Path) -> dict:
    """`check` for a device that is a file (tests): same verdict from the root folder, without Windows' file API."""
    with Fat32(path) as vol:
        names = {x["name"]: x for x in list_names(vol.read_at(vol.cluster_offset(vol.root), vol.cs))}
    problems = [f"{n} missing" for n in (".md", ".pi", ".content") if n not in names]
    res = {"drive": str(path), "problems": problems, "advice": []}
    if ".pi" in names:
        res["packs"] = names[".pi"]["size"] // 16
    res["ok"] = not problems
    return res


def _sizes(after: list[str]) -> dict:
    import re
    out = {}
    for a in after:
        m = re.match(r"^(.*) \((\d+) bytes\)$", a)
        out[m.group(1) if m else a.rstrip("/")] = int(m.group(2)) if m else None
    return out


def _snapshot_candidates(backup_dir: Path, snapshot: Path | None) -> list[Path]:
    if snapshot:
        return [Path(snapshot)]
    return sorted(Path(backup_dir).glob("snapshot-*.json"), reverse=True)


def fix(drive: str, backup_dir: Path = Path(r"C:\lunii-backup"), snapshot: Path | None = None, yes: bool = False,
        dry_run: bool = False, *, dev_factory=None, check_fn=None, confirm=input, interactive: bool | None = None,
        say=None, settle: float = 2.0, now=None) -> dict:
    """One-step repair: check, partial copy, plan (with the newest matching snapshot), summary, confirmation, apply,
    check again. Nothing is written to the card unless every safety rule passes. Human text goes through `say`
    (stderr by default); the returned dict is the JSON result."""
    say = say or (lambda m="": print(m, file=sys.stderr, flush=True))
    check_fn = check_fn or check
    if interactive is None:
        interactive = sys.stdin is not None and sys.stdin.isatty()
    res: dict = {"drive": drive, "status": None}

    before = check_fn(drive)
    res["check"] = before
    if before["ok"]:
        say(f"La carte {drive} est en bon état (check ok, {before.get('packs')} histoires). Rien n'est écrit.")
        res["status"] = "healthy"
        return res
    for p in before["problems"]:
        say(f"Problème : {p}")

    backup_dir = Path(backup_dir)
    stamp = (now or time.localtime)()
    letter = drive.rstrip(":\\")
    copy = backup_dir / f"lunii-{letter}-{time.strftime('%Y-%m-%d-%H%M%S', stamp)}.partial"
    backup_dir.mkdir(parents=True, exist_ok=True)
    try:
        dev = dev_factory(False) if dev_factory else _Dev(drive, False)
        try:
            info = build_partial(dev.read, copy, source=drive)
        finally:
            dev.close()
    except PermissionError as e:
        say(ADMIN_HELP)
        res.update(status="not-admin", error=str(e))
        return res
    res["copy"] = str(copy)
    say(f"Copie partielle : {copy} ({info['bytes']:,} octets)")

    with Fat32(copy) as vol:
        boot = vol.boot
    used, skipped = None, []
    for cand in _snapshot_candidates(backup_dir, snapshot):
        try:
            snap = json.loads(cand.read_text(encoding="utf-8"))
            ok = bytes.fromhex(snap["boot_sector"]) == boot
        except (OSError, ValueError, KeyError):
            ok = False
        if ok:
            used = (cand, snap)
            break
        skipped.append(str(cand))
    refusals, warnings = [], []
    if snapshot and used is None:
        refusals.append(f"{snapshot} is not a usable snapshot of this card")
    elif used is None:
        warnings.append("pas de snapshot utilisable pour cette carte: plan sans snapshot (les entrées effacées "
                        "ne pourront pas être restaurées)")
    res["snapshot"] = str(used[0]) if used else None
    if skipped:
        res["snapshots_skipped"] = skipped

    fix_file = copy.with_suffix(".fix.json")
    pl = plan(copy, fix_file, used[0] if used else None)
    res["plan"] = pl
    sizes = _sizes(pl["after"])
    pi_size = sizes.get(".pi")
    packs_pi = pi_size // 16 if pi_size is not None else None
    res["packs_from_pi"] = packs_pi
    packs_snap = snap_pi = None
    if used:
        packs_snap = used[1].get("packs")
        sroot = {x["name"]: x for x in list_names(bytes.fromhex(used[1]["root"]))}
        snap_pi = sroot[".pi"]["size"] if ".pi" in sroot else None
        if packs_snap is None and snap_pi is not None:
            packs_snap = snap_pi // 16
    res["packs_snapshot"] = packs_snap
    lacking = [n for n in REQUIRED if n not in sizes]
    if lacking:
        refusals.append(f"after the repair the root folder still lacks {', '.join(lacking)}")
    if pi_size is not None and snap_pi is not None and pi_size != snap_pi:
        refusals.append(f".pi is {pi_size} bytes ({packs_pi} packs) but the snapshot says {snap_pi} bytes "
                        f"({packs_snap} packs)")
    if not pl.get("fix_file"):
        refusals.append("nothing to repair in the root folder, yet the check fails")
    res["warnings"], res["refusals"] = warnings, refusals

    say("\nAvant :  " + ", ".join(pl["before"]))
    say("Après :  " + ", ".join(pl["after"]))
    for n in pl["notes"]:
        say(f"Note : {n}")
    say(f"Octets modifiés : {pl['changed_bytes']}")
    say(f"Histoires d'après .pi : {packs_pi} ; dans le snapshot : {packs_snap}")
    for w in warnings + ([pl["warning"]] if pl.get("warning") else []):
        say(f"ATTENTION : {w}")

    if refusals:
        for r in refusals:
            say(f"REFUS : {r}")
        say("Rien n'a été écrit sur la carte. Envoyez tout ce texte (et le JSON) à Claude.")
        res["status"] = "refused"
        return res
    if dry_run:
        say("--dry-run : rien n'est écrit.")
        res["status"] = "dry-run"
        return res
    apply_cmd = f'cd C:\\studio\\tools; python -m lunii_maker device apply "{fix_file}" --drive {drive}'
    if not yes:
        if not interactive:
            say("Pas de console interactive et pas de --yes : rien n'est écrit. Pour écrire, lancez :\n  " + apply_cmd)
            res.update(status="not-confirmed", apply_command=apply_cmd)
            return res
        if confirm(f"Écrire la réparation sur {drive} ? (oui/non) ").strip().lower() not in ("oui", "o", "yes", "y"):
            say("Annulé : rien n'est écrit.")
            res["status"] = "cancelled"
            return res

    try:
        res["apply"] = apply(fix_file, drive, dev_factory)
    except PermissionError as e:
        say(ADMIN_HELP)
        res.update(status="not-admin", error=str(e))
        return res
    except RuntimeError as e:
        say(f"ÉCHEC : {e}")
        res.update(status="apply-failed", error=str(e))
        return res
    if settle:
        time.sleep(settle)
    res["check_after"] = check_fn(drive)
    res["status"] = "repaired" if res["check_after"]["ok"] else "repaired-but-check-fails"
    say(f"Après réparation : check ok = {res['check_after']['ok']}, {res['check_after'].get('packs')} histoires. "
        "Débranchez proprement la Lunii (éjecter) avant de la rallumer.")
    return res
