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
  title_i --ok--> [story_i] -> story_i (audio only, autoplay) --ok/home--> menu @ i
  title_i --home--> [start]
"""
import hashlib
import io
import json
import uuid
import zipfile
from pathlib import Path

from PIL import Image

from . import images, tts
from .util import AUDIO_EXTS, IMAGE_EXTS, find_file, safe_filename, sha1_file, slugify

PACK_FILE = "pack.json"


# ---------------------------------------------------------------- working folder
def load(pack_dir: Path) -> dict:
    return json.loads((pack_dir / PACK_FILE).read_text(encoding="utf-8"))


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


def build(pack_dir: Path, library_dir: Path | None = None, out: Path | None = None) -> Path:
    meta = load(pack_dir)
    st = status(pack_dir)
    if st["missing"]:
        raise RuntimeError("pack is incomplete:\n  - " + "\n  - ".join(st["missing"]))
    if not meta["stories"]:
        raise RuntimeError("pack has no story")

    assets = _Assets()
    cover_img = find_file(pack_dir, "cover", IMAGE_EXTS)
    menu_img = find_file(pack_dir, "menu", IMAGE_EXTS) or cover_img

    cover_id = meta.setdefault("uuid", str(uuid.uuid4()))
    choose_id = str(uuid.uuid4())
    start_action, menu_action = str(uuid.uuid4()), str(uuid.uuid4())
    n = len(meta["stories"])
    y_mid = max(0, (n - 1) * 100)

    stages = [
        _stage(cover_id, "Cover node", assets.image(cover_img), assets.audio(find_file(pack_dir, "cover", AUDIO_EXTS)),
               _tr(start_action), None, _control(True, True, False, False, False), 30, y_mid, square_one=True),
        _stage(choose_id, "Choisir une histoire", assets.image(menu_img), assets.audio(find_file(pack_dir, "menu", AUDIO_EXTS)),
               _tr(menu_action), None, _control(False, True, True, False, True), 465, y_mid),
    ]
    actions = [_action(start_action, "Action node", [choose_id], 250, y_mid),
               _action(menu_action, "Choisir une histoire", [], 680, y_mid)]

    for i, s in enumerate(meta["stories"]):
        d = pack_dir / s["dir"]
        title_id, story_id, story_action = str(uuid.uuid4()), str(uuid.uuid4()), str(uuid.uuid4())
        y = i * 200
        stages.append(_stage(title_id, s["title"], assets.image(find_file(d, "image", IMAGE_EXTS)),
                             assets.audio(find_file(d, "title", AUDIO_EXTS)), _tr(story_action), _tr(start_action),
                             _control(True, True, True, False, False), 900, y))
        stages.append(_stage(story_id, s["title"], None, assets.audio(find_file(d, "story", AUDIO_EXTS)),
                             _tr(menu_action, i), _tr(menu_action, i),
                             _control(False, False, True, True, True), 1335, y))
        actions[1]["options"].append(title_id)
        actions.append(_action(story_action, s["title"], [story_id], 1120, y))

    story = {"format": "v1", "title": meta["title"], "version": int(meta.get("version", 1)),
             "description": meta.get("description", ""), "nightModeAvailable": False,
             "stageNodes": stages, "actionNodes": actions}

    out_dir = Path(library_dir) if library_dir else pack_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out or out_dir / f"{safe_filename(meta['title'])}.zip"
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("story.json", json.dumps(story, ensure_ascii=False))
        thumb = io.BytesIO()
        with Image.open(cover_img) as im:
            im.convert("RGB").resize((images.WIDTH, images.HEIGHT)).save(thumb, "PNG")
        z.writestr("thumbnail.png", thumb.getvalue())
        for name, src in assets.files.items():
            data = src if isinstance(src, bytes) else src.read_bytes()
            # audio is already compressed: store it
            z.writestr(f"assets/{name}", data,
                       compress_type=zipfile.ZIP_STORED if name.endswith((".mp3", ".ogg")) else zipfile.ZIP_DEFLATED)
    write_credits(pack_dir, meta)
    save(pack_dir, meta)
    return out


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
