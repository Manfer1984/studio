"""Lunii SD card: check, back up and repair the root folder (FAT32).

Known problem (Lunii firmware 3.1 on a 2.x device, seen three times in 2026-12): after a new pack has been transferred and
the Lunii is played, it rewrites `.md` and leaves zeros in every entry after `.md` in the first 512-byte sector of the root
folder. A zero entry means "end of folder", so `.pi` (pack index), `.content` (packs), `.cfg` and `.logo` vanish and the
Lunii shows no story, although every file is still on the card. The next time the card is plugged in, Windows creates
"System Volume Information" in the first free entry, right after `.md`: that is a result of the wipe, not its cause
(moving it to the end did not prevent the third wipe). Once the entries are visible again there can be two of them.

    device check D:              no admin. Says whether the root folder looks healthy
    device snapshot D: [file]    admin, read-only. Saves the healthy root folder (a few KB) for `plan --snapshot`
    device image D: card.img     admin, read-only. Full copy of the card: always do this before a repair
    device plan card.img fix.json
                                 no admin. Works on the copy only: builds the repaired root folder, prints the result
    device apply fix.json        admin. Writes the planned bytes, only if the card still matches the copy

The repair makes the hidden entries visible again (zeros -> free entries), rebuilds a lost long name (".logo", ...),
frees a duplicate "System Volume Information" and moves the remaining one to the end of the folder.
A `.md` that the Lunii left empty is restored from a backup with `device check D: --restore-md backup.md`.
"""
import ctypes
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
class Fat32:
    def __init__(self, path: Path):
        self.f = open(path, "rb")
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
        self.f.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def read_at(self, off: int, n: int) -> bytes:
        self.f.seek(off)
        return self.f.read(n)

    def cluster_offset(self, c: int) -> int:
        return self.data0 + (c - 2) * self.cs

    def chain(self, c: int) -> list[int]:
        out, seen = [], set()
        while 2 <= c < 0x0FFFFFF8 and c not in seen and c < len(self.fat):
            out.append(c)
            seen.add(c)
            c = self.fat[c] & 0x0FFFFFFF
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


def image(drive: str, out: Path) -> dict:
    """Read-only copy of the whole volume."""
    k32, h = _volume(drive, write=False)
    out.parent.mkdir(parents=True, exist_ok=True)
    done, start, chunk = 0, time.time(), 4 * 1024 * 1024
    try:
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
    Fat32(out)  # sanity check: the copy is a FAT32 volume
    return {"image": str(out), "bytes": done, "seconds": round(time.time() - start)}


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


def apply(fix_file: Path, drive: str) -> dict:
    fix = json.loads(fix_file.read_text(encoding="utf-8"))
    before, after = bytes.fromhex(fix["before"]), bytes.fromhex(fix["after"])
    k32, h = _volume(drive, write=True)
    try:
        if _io(k32, h, 0, n=512) != bytes.fromhex(fix["boot_sector"]):
            raise RuntimeError(f"drive {drive} is not the card of {fix['image']}: nothing written")
        if not k32.DeviceIoControl(h, 0x90018, None, 0, None, 0, ctypes.byref(ctypes.c_ulong()), None):
            raise RuntimeError("the card is in use: close STUdio and any File Explorer window on it, then retry")
        current = _io(k32, h, fix["offset"], n=len(before))
        if current == after:
            status = "already repaired"
        elif current != before:
            raise RuntimeError("the card changed since the copy was made: make a new copy and plan again. "
                               "Nothing written")
        else:
            _io(k32, h, fix["offset"], data=after)
            k32.FlushFileBuffers(h)
            if _io(k32, h, fix["offset"], n=len(after)) != after:
                raise RuntimeError("read-back check failed: restore the copy and ask for help")
            status = "repaired"
        k32.DeviceIoControl(h, 0x90020, None, 0, None, 0, ctypes.byref(ctypes.c_ulong()), None)  # dismount: re-read
        k32.DeviceIoControl(h, 0x9001C, None, 0, None, 0, ctypes.byref(ctypes.c_ulong()), None)  # unlock
    finally:
        k32.CloseHandle(h)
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
