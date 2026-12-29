"""Pack working folder (scaffold / fill) and STUdio archive pack (build / verify).

Working folder layout:
    <Pack>/
      pack.json                   title, description, texts, stories + sources
      cover.png  cover.mp3        cover image + spoken pack title
      menu.mp3   [menu.png]       "choose a story" prompt (image defaults to cover.png)
      01-<slug>/ image.png title.mp3 story.mp3 [story.txt]
      CREDITS.txt                 written by build

The archive pack follows the graph STUdio's own editor produces:
  cover --ok--> [start] -> choose(menu.mp3, autoplay) --> [menu: title_1..title_n]
  title_i --ok--> [stories @ i] -> story_i (audio only, autoplay) --ok/home--> menu @ i
  title_i --home--> [start]
There is ONE shared "stories" action node [story_1..n]: it is what lets the night mode chain the stories.
Inner node ids are uuid5(pack uuid, role), so rebuilding gives the same ids.
"""
import hashlib
import io
import json
import shutil
import uuid
import zipfile
from pathlib import Path

from PIL import Image

from . import airtable, audio, images, tts
from .util import (AUDIO_EXTS, IMAGE_EXTS, find_file, fmt_minutes, fmt_total, render_zip_name, safe_filename,
                   sha1_file, slugify)

PACK_FILE = "pack.json"
CACHE_FILE = ".quality-cache.json"
SCHEMA = 2
# schema-2 fields, filled in memory when an older pack.json lacks them (age_min None = config default)
META_DEFAULTS = {"author": None, "age_min": None, "age_max": None, "language": "fr", "version": 1,
                 "night_mode": True, "zip_name": None}


# ---------------------------------------------------------------- working folder
def load(pack_dir: Path) -> dict:
    meta = json.loads((pack_dir / PACK_FILE).read_text(encoding="utf-8"))
    for k, v in META_DEFAULTS.items():
        meta.setdefault(k, v)
    return meta


def save(pack_dir: Path, meta: dict):
    (pack_dir / PACK_FILE).write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")


def scaffold(root: Path, title: str, stories: list[str], description: str = "", cfg: dict | None = None) -> Path:
    cfg = cfg or {}
    pack_dir = root / safe_filename(title)
    pack_dir.mkdir(parents=True, exist_ok=True)
    meta = load(pack_dir) if (pack_dir / PACK_FILE).exists() else {
        "title": title, "description": description or title,
        "cover_text": title, "menu_text": cfg.get("menu_text", "Choisis une histoire avec la molette."),
        "uuid": str(uuid.uuid4()), "cover_image_source": None, "stories": [],
    }
    known = {s["title"] for s in meta["stories"]}
    for name in stories:
        if name in known:
            continue
        n = len(meta["stories"]) + 1
        d = f"{n:02d}-{slugify(name)}"
        (pack_dir / d).mkdir(exist_ok=True)
        meta["stories"].append({"dir": d, "title": name, "title_text": name,
                                "audio_source": None, "image_source": None, "license": None})
    save(pack_dir, meta)
    return pack_dir


def story_entry(meta: dict, key: str) -> dict:
    """Find a story by number (1-based), dir name or title."""
    for i, s in enumerate(meta["stories"], 1):
        if key in (str(i), s["dir"], s["title"]):
            return s
    raise KeyError(f"no story '{key}' in pack")


def status(pack_dir: Path) -> dict:
    meta = load(pack_dir)
    missing = []
    if not find_file(pack_dir, "cover", IMAGE_EXTS):
        missing.append("cover image")
    for stem, label in (("cover", "cover audio"), ("menu", "menu audio")):
        if not find_file(pack_dir, stem, AUDIO_EXTS):
            missing.append(label)
    for s in meta["stories"]:
        d = pack_dir / s["dir"]
        if not find_file(d, "image", IMAGE_EXTS):
            missing.append(f"{s['dir']}: image")
        if not find_file(d, "title", AUDIO_EXTS):
            missing.append(f"{s['dir']}: title audio")
        if not find_file(d, "story", AUDIO_EXTS):
            missing.append(f"{s['dir']}: story audio" + (" (story.txt present: fill will read it)" if (d / "story.txt").exists() else ""))
    return {"pack": str(pack_dir), "title": meta["title"], "stories": len(meta["stories"]), "missing": missing}


def fill(pack_dir: Path, cfg: dict, engine: str | None = None, include_stories: bool = True) -> list[Path]:
    """Generate every missing voice file with TTS. Never overwrites existing files."""
    meta = load(pack_dir)
    items = []
    if not find_file(pack_dir, "cover", AUDIO_EXTS):
        items.append((meta.get("cover_text") or meta["title"], pack_dir / "cover.mp3"))
    if not find_file(pack_dir, "menu", AUDIO_EXTS):
        items.append((meta.get("menu_text") or cfg["menu_text"], pack_dir / "menu.mp3"))
    for s in meta["stories"]:
        d = pack_dir / s["dir"]
        if not find_file(d, "title", AUDIO_EXTS):
            items.append((s.get("title_text") or s["title"], d / "title.mp3"))
        if include_stories and not find_file(d, "story", AUDIO_EXTS) and (d / "story.txt").exists():
            items.append(((d / "story.txt").read_text(encoding="utf-8"), d / "story.mp3"))
    return tts.synthesize(items, cfg, engine)


# ---------------------------------------------------------------- archive pack
def _control(wheel, ok, home, pause, autoplay):
    return {"wheel": wheel, "ok": ok, "home": home, "pause": pause, "autoplay": autoplay}


def _stage(uid, name, image, audio, ok, home, controls, x, y, square_one=False):
    node = {"uuid": uid, "type": "stage", "name": name, "position": {"x": x, "y": y},
            "image": image, "audio": audio, "okTransition": ok, "homeTransition": home,
            "controlSettings": controls}
    if square_one:
        node["squareOne"] = True
    return node


def _action(aid, name, options, x, y):
    return {"id": aid, "name": name, "position": {"x": x, "y": y}, "options": options}


def _tr(action_id, index=0):
    return {"actionNode": action_id, "optionIndex": index}


class _Assets:
    """Collects asset files, named by SHA1 like STUdio's ArchiveStoryPackWriter."""

    def __init__(self):
        self.files: dict[str, bytes | Path] = {}

    def image(self, path: Path | None) -> str | None:
        if path is None:
            return None
        with Image.open(path) as im:
            ok = im.size == (images.WIDTH, images.HEIGHT) and path.suffix.lower() in (".png", ".jpg", ".jpeg", ".bmp")
        if ok:
            return self._add_path(path)
        # wrong size or format: convert on the fly (the source file is left untouched)
        tmp = Path(str(path) + ".lunii.png")
        try:
            images.to_lunii(path, tmp)
            data = tmp.read_bytes()
        finally:
            tmp.unlink(missing_ok=True)
        name = hashlib.sha1(data).hexdigest() + ".png"
        self.files[name] = data
        return name

    def audio(self, path: Path | None) -> str | None:
        return self._add_path(path) if path else None

    def _add_path(self, path: Path) -> str:
        name = sha1_file(path) + path.suffix.lower().replace(".jpeg", ".jpg").replace(".oga", ".ogg")
        self.files[name] = path
        return name


def _rid(meta: dict, role: str) -> str:
    return str(uuid.uuid5(uuid.UUID(meta["uuid"]), role))


def age_text(meta: dict, cfg: dict) -> str:
    amin = meta.get("age_min")
    if amin is None:
        amin = cfg.get("age_min", 3)
    amax = meta.get("age_max")
    return f"{amin}+" if amax is None else f"{amin}-{amax}"


def compose_description(meta: dict, cfg: dict) -> str:
    """French STUdio description: pack description, story list with durations, then a summary line."""
    desc = (meta.get("description") or "").strip()
    items = []
    for i, s in enumerate(meta["stories"], 1):
        d = s.get("duration")
        items.append(f"{i}. {s['title']}" + (f" ({fmt_minutes(d)})" if d else ""))
    lines = []
    if items:
        lines.append("Histoires : " + " ; ".join(items))
    summary = [f"Âge : {age_text(meta, cfg)}"]
    if meta.get("total_duration"):
        summary.append(f"Durée totale : {fmt_total(meta['total_duration'])}")
    if meta.get("author"):
        summary.append(f"Source : {meta['author']}")
    summary.append("Mode nuit : " + ("oui" if meta.get("night_mode", True) else "non"))
    lines.append(" · ".join(summary))
    return (desc + "\n\n" if desc else "") + "\n".join(lines)


def measure_durations(pack_dir: Path, meta: dict) -> None:
    """Fill each story's `duration` and the pack's `total_duration` (needs ffmpeg; unchanged without it)."""
    total, known = 0.0, True
    for s in meta["stories"]:
        f = find_file(pack_dir / s["dir"], "story", AUDIO_EXTS)
        info = None
        if f:
            try:
                info = audio.analyze(f, pack_dir / CACHE_FILE)
            except RuntimeError:
                info = None
        if info:
            s["duration"] = round(info["duration"], 1)
        if s.get("duration"):
            total += s["duration"]
        else:
            known = False
    if total and (known or meta.get("total_duration") is None):
        meta["total_duration"] = round(total, 1)


def _content_hash(meta: dict, roles: list[str]) -> str:
    """Hash of what ends up in the pack (metadata, assets, graph shape); random ids and the version excluded."""
    data = {k: meta.get(k) for k in ("title", "description", "author", "age_min", "age_max", "language",
                                      "night_mode", "cover_text", "menu_text")}
    data["stories"] = [(s["title"], s.get("title_text")) for s in meta["stories"]]
    data["assets"] = roles
    data["graph"] = ["shared-stories-node", len(meta["stories"])]
    return hashlib.sha1(json.dumps(data, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def build(pack_dir: Path, library_dir: Path | None = None, out: Path | None = None, cfg: dict | None = None) -> Path:
    """Write the zip (library_dir, or the pack folder), the .airtable.txt next to pack.json, and update pack.json
    (version, content_hash, last_zip, durations)."""
    if cfg is None:
        from . import config
        cfg = config.load()
    meta = load(pack_dir)
    st = status(pack_dir)
    if st["missing"]:
        raise RuntimeError("pack is incomplete:\n  - " + "\n  - ".join(st["missing"]))
    if not meta["stories"]:
        raise RuntimeError("pack has no story")

    assets = _Assets()
    cover_img = find_file(pack_dir, "cover", IMAGE_EXTS)
    menu_img = find_file(pack_dir, "menu", IMAGE_EXTS) or cover_img

    meta.setdefault("uuid", str(uuid.uuid4()))
    cover_id = meta["uuid"]
    choose_id = _rid(meta, "choose")
    start_action, menu_action, stories_action = (_rid(meta, r) for r in ("start_action", "menu_action", "stories_action"))
    n = len(meta["stories"])
    y_mid = max(0, (n - 1) * 100)

    roles = []
    def asset(kind, path):
        name = assets.image(path) if kind == "image" else assets.audio(path)
        roles.append(f"{kind}:{name}")
        return name

    stages = [
        _stage(cover_id, "Cover node", asset("image", cover_img), asset("audio", find_file(pack_dir, "cover", AUDIO_EXTS)),
               _tr(start_action), None, _control(True, True, False, False, False), 30, y_mid, square_one=True),
        _stage(choose_id, "Choisir une histoire", asset("image", menu_img), asset("audio", find_file(pack_dir, "menu", AUDIO_EXTS)),
               _tr(menu_action), None, _control(False, True, True, False, True), 465, y_mid),
    ]
    actions = [_action(start_action, "Action node", [choose_id], 250, y_mid),
               _action(menu_action, "Choisir une histoire", [], 680, y_mid),
               _action(stories_action, "Histoires", [], 1120, y_mid)]

    for i, s in enumerate(meta["stories"]):
        d = pack_dir / s["dir"]
        title_id, story_id = _rid(meta, f"title_{i + 1}"), _rid(meta, f"story_{i + 1}")
        y = i * 200
        stages.append(_stage(title_id, s["title"], asset("image", find_file(d, "image", IMAGE_EXTS)),
                             asset("audio", find_file(d, "title", AUDIO_EXTS)), _tr(stories_action, i), _tr(start_action),
                             _control(True, True, True, False, False), 900, y))
        stages.append(_stage(story_id, s["title"], None, asset("audio", find_file(d, "story", AUDIO_EXTS)),
                             _tr(menu_action, i), _tr(menu_action, i),
                             _control(False, False, True, True, True), 1335, y))
        actions[1]["options"].append(title_id)
        actions[2]["options"].append(story_id)

    # version: bump only when the content changed since the last build
    new_hash = _content_hash(meta, roles)
    stored = meta.get("content_hash")
    version = int(meta.get("version") or 1)
    if stored is not None and stored != new_hash:
        version += 1
    meta["version"], meta["content_hash"] = version, new_hash
    measure_durations(pack_dir, meta)
    meta["schema"] = SCHEMA

    story = {"format": "v1", "title": meta["title"], "version": version,
             "description": compose_description(meta, cfg), "nightModeAvailable": bool(meta.get("night_mode", True)),
             "stageNodes": stages, "actionNodes": actions}

    stem = render_zip_name(meta, cfg)
    out_dir = Path(library_dir) if library_dir else pack_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out or out_dir / f"{stem}.zip"
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("story.json", json.dumps(story, ensure_ascii=False))
        tmp = Path(str(pack_dir / "cover") + ".thumb.png")
        try:
            images.to_lunii(cover_img, tmp)   # crop to fit, no distortion
            z.writestr("thumbnail.png", tmp.read_bytes())
        finally:
            tmp.unlink(missing_ok=True)
        for name, src in assets.files.items():
            data = src if isinstance(src, bytes) else src.read_bytes()
            # audio is already compressed: store it
            z.writestr(f"assets/{name}", data,
                       compress_type=zipfile.ZIP_STORED if name.endswith((".mp3", ".ogg")) else zipfile.ZIP_DEFLATED)
    # drop the previous version's zip, only if it sits in the library and has another name
    last = meta.get("last_zip")
    if last and library_dir:
        lp, lib = Path(last), Path(library_dir)
        try:
            if lp.exists() and lp.parent.resolve() == lib.resolve() and lp.resolve() != Path(out).resolve():
                lp.unlink()
        except OSError:
            pass
    meta["last_zip"] = str(out)
    write_credits(pack_dir, meta)
    airtable.compose(pack_dir, meta, Path(out), story["description"], cfg)
    save(pack_dir, meta)
    return out


def upgrade(pack_dir: Path, cfg: dict, author: str | None = None, age_min: int | None = None,
            age_max: int | None = None, fix_audio: bool = False, dry_run: bool = False,
            library: Path | None = None) -> dict:
    """Bring an older pack.json to schema 2 without touching its uuid. Returns a report of what changed."""
    meta = load(pack_dir)
    raw = json.loads((pack_dir / PACK_FILE).read_text(encoding="utf-8"))
    changes = []
    if raw.get("schema") != SCHEMA:
        changes.append("schema -> 2")
    for k in META_DEFAULTS:
        if k not in raw:
            changes.append(f"{k} defaulted")
    meta["schema"] = SCHEMA
    if author is not None:
        meta["author"] = author
        changes.append(f"author = {author}")
    if age_min is not None:
        meta["age_min"] = age_min
        changes.append(f"age_min = {age_min}")
    elif meta.get("age_min") is None:
        meta["age_min"] = int(cfg.get("age_min", 3))
    if age_max is not None:
        meta["age_max"] = age_max
        changes.append(f"age_max = {age_max}")
    if "content_hash" not in raw:
        meta["content_hash"] = "legacy"   # the next build is a new version
        changes.append("content_hash = legacy (next build bumps the version)")
    lib = Path(library or cfg["library_dir"])
    old_zip = lib / f"{safe_filename(meta['title'])}.zip"
    if not meta.get("last_zip") and old_zip.exists():
        meta["last_zip"] = str(old_zip)
        changes.append(f"last_zip = {old_zip}")
    fixed = []
    if fix_audio:
        fixed = _fix_audio(pack_dir, meta, cfg, dry_run)
    if not dry_run:
        save(pack_dir, meta)
    return {"pack": str(pack_dir), "uuid": meta.get("uuid"), "dry_run": dry_run, "changes": changes,
            "audio_fixed" if not dry_run else "audio_to_fix": fixed}


def _audio_files(pack_dir: Path, meta: dict) -> list[Path]:
    files = [find_file(pack_dir, "cover", AUDIO_EXTS), find_file(pack_dir, "menu", AUDIO_EXTS)]
    for s in meta["stories"]:
        d = pack_dir / s["dir"]
        files += [find_file(d, "title", AUDIO_EXTS), find_file(d, "story", AUDIO_EXTS)]
    return [f for f in files if f]


def _fix_audio(pack_dir: Path, meta: dict, cfg: dict, dry_run: bool) -> list[str]:
    from . import quality
    done = []
    for f in _audio_files(pack_dir, meta):
        info = audio.analyze(f, pack_dir / CACHE_FILE)
        if info is None:
            return done   # no ffmpeg
        errs, _ = quality.check_audio(info, cfg, f.name)
        if not errs:
            continue
        rel = f.relative_to(pack_dir)
        done.append(str(rel))
        if dry_run:
            continue
        orig = pack_dir / "_orig" / (rel.parent if str(rel.parent) != "." else Path("_root")) / f.name
        if not orig.exists():       # originals are moved once and never overwritten
            orig.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(f), str(orig))
        audio.normalize(orig, f.with_suffix(".mp3"), cfg=cfg)
    return done


def write_credits(pack_dir: Path, meta: dict):
    lines = [f"{meta['title']}", "", "Private use only.", ""]
    if meta.get("cover_image_source"):
        lines.append(f"Cover image: {json.dumps(meta['cover_image_source'], ensure_ascii=False)}")
    for s in meta["stories"]:
        lines.append(f"- {s['title']}")
        for key in ("audio_source", "image_source", "license"):
            if s.get(key):
                lines.append(f"    {key}: {json.dumps(s[key], ensure_ascii=False)}")
    (pack_dir / "CREDITS.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")


def verify(zip_path: Path) -> list[str]:
    """Return a list of problems (empty = OK)."""
    problems = []
    with zipfile.ZipFile(zip_path) as z:
        names = set(z.namelist())
        if "story.json" not in names:
            return ["story.json missing"]
        story = json.loads(z.read("story.json"))
        if not isinstance(story.get("version"), int):
            problems.append("version missing")
        stages = {s["uuid"]: s for s in story.get("stageNodes", [])}
        actions = {a["id"]: a for a in story.get("actionNodes", [])}
        if sum(1 for s in stages.values() if s.get("squareOne")) != 1:
            problems.append("exactly one stage must have squareOne")
        for s in stages.values():
            label = f"stage '{s.get('name')}'"
            if set(s.get("controlSettings", {})) != {"wheel", "ok", "home", "pause", "autoplay"}:
                problems.append(f"{label}: incomplete controlSettings")
            for kind in ("image", "audio"):
                asset = s.get(kind)
                if asset is None:
                    continue
                if f"assets/{asset}" not in names:
                    problems.append(f"{label}: {kind} {asset} not in zip")
                    continue
                exts = IMAGE_EXTS if kind == "image" else AUDIO_EXTS
                if not asset.lower().endswith(exts):
                    problems.append(f"{label}: unsupported {kind} format {asset}")
                if kind == "image":
                    with Image.open(io.BytesIO(z.read(f"assets/{asset}"))) as im:
                        if im.size != (images.WIDTH, images.HEIGHT):
                            problems.append(f"{label}: image is {im.size}, must be 320x240")
            for tr in ("okTransition", "homeTransition"):
                t = s.get(tr)
                if t is None:
                    continue
                a = actions.get(t["actionNode"])
                if a is None:
                    problems.append(f"{label}: {tr} to unknown action")
                elif not 0 <= t["optionIndex"] < len(a["options"]):
                    problems.append(f"{label}: {tr} optionIndex {t['optionIndex']} out of range")
        for a in actions.values():
            for o in a["options"]:
                if o not in stages:
                    problems.append(f"action '{a.get('name')}': option {o} is not a stage")
    return problems
