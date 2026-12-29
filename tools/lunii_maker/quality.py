"""Quality criteria for a pack (folder or zip): C1 metadata, C2 audio, C3 images, C4 night mode.

check() returns {ok, errors, warnings}; each entry is {criterion, code, msg, fix}."""
import io
import json
import tempfile
import zipfile
from pathlib import Path

from PIL import Image

from . import audio, images, pack
from .util import AUDIO_EXTS, IMAGE_EXTS, find_file, render_zip_name

NIGHT_MAX_STORIES = 10


def _item(criterion, code, msg, fix):
    return {"criterion": criterion, "code": code, "msg": msg, "fix": fix}


def check_audio(info: dict, cfg: dict, label: str) -> tuple[list[dict], list[dict]]:
    """C2 checks of one analyze() result."""
    errors, warnings = [], []
    target, tp = float(cfg["loudness_target"]), float(cfg["true_peak"])
    lead_min, tail_min = float(cfg["lead_silence"]), float(cfg["tail_silence"])
    fix = "relancer fetch-audio / tts (normalisation), ou `upgrade --fix-audio`"
    if info["lead_silence"] < lead_min - 0.05:
        errors.append(_item("C2", "C2_LEAD_SILENCE", f"{label}: silence de début {info['lead_silence']:.2f} s < {lead_min - 0.05:.2f} s", fix))
    lufs = info.get("lufs")
    if lufs is not None:
        off = abs(lufs - target)
        if off > 3:
            errors.append(_item("C2", "C2_LOUDNESS", f"{label}: {lufs:.1f} LUFS, cible {target:g} (écart {off:.1f} LU)", fix))
        elif off > 1.5:
            warnings.append(_item("C2", "C2_LOUDNESS_NEAR", f"{label}: {lufs:.1f} LUFS, cible {target:g} (écart {off:.1f} LU)", fix))
    peak = info.get("true_peak")
    if peak is not None and peak > tp + 0.5:
        errors.append(_item("C2", "C2_TRUE_PEAK", f"{label}: true peak {peak:.1f} dBTP > {tp + 0.5:g}", fix))
    if info.get("sample_rate") not in (None, 44100):
        errors.append(_item("C2", "C2_SAMPLE_RATE", f"{label}: {info['sample_rate']} Hz au lieu de 44100", fix))
    if info["tail_silence"] < tail_min - 0.1:
        warnings.append(_item("C2", "C2_TAIL_SILENCE", f"{label}: silence de fin {info['tail_silence']:.2f} s", fix))
    return errors, warnings


def _image_items(img: Image.Image, fmt: str | None, label: str, strict: bool) -> tuple[list, list]:
    errors, warnings = [], []
    if img.size != (images.WIDTH, images.HEIGHT) or (fmt or "PNG").upper() not in ("PNG", "JPEG", "BMP"):
        item = _item("C3", "C3_SIZE", f"{label}: image {img.size[0]}x{img.size[1]} {fmt}, attendu {images.WIDTH}x{images.HEIGHT} PNG/JPEG/BMP",
                     "relancer fetch-image (conversion 320x240)")
        # a folder's image is converted by build; only a zip with a bad image is really wrong
        (errors if strict else warnings).append(item)
    for w in images.check(img):
        warnings.append(_item("C3", "C3_" + w.upper().replace(" ", "_"), f"{label}: {w}",
                              "fetch-image --style pictogram, ou un dessin sur fond noir"))
    return errors, warnings


def _analyze_all(files: dict[str, Path], cfg: dict, cache: Path | None, errors: list, warnings: list) -> dict:
    infos = {}
    for label, path in files.items():
        try:
            info = audio.analyze(path, cache)
        except RuntimeError as e:
            errors.append(_item("C2", "C2_UNREADABLE", f"{label}: {e}", "refaire l'audio"))
            continue
        if info is None:
            warnings.append(_item("C2", "C2_UNCHECKED", "audio non vérifié (ffmpeg absent)", "winget install Gyan.FFmpeg"))
            return infos
        infos[label] = info
        e, w = check_audio(info, cfg, label)
        errors += e
        warnings += w
    return infos


def _meta_checks(meta: dict, description: str | None, errors: list):
    if not meta.get("author"):
        errors.append(_item("C1", "C1_NO_AUTHOR", "auteur / source manquant", "meta <pack> --author \"...\""))
    for k in ("age_min", "age_max"):
        v = meta.get(k)
        if v is not None and not isinstance(v, int):
            errors.append(_item("C1", "C1_AGE", f"{k} n'est pas un entier ({v!r})", f"meta <pack> --{k.replace('_', '-')} N"))
    if isinstance(meta.get("age_min"), int) and isinstance(meta.get("age_max"), int) and meta["age_max"] < meta["age_min"]:
        errors.append(_item("C1", "C1_AGE", "age_max < age_min", "meta <pack> --age-max N"))
    desc = (description if description is not None else meta.get("description") or "").strip()
    if not desc:
        errors.append(_item("C1", "C1_NO_DESCRIPTION", "description manquante", "meta <pack> --description \"1 à 3 phrases\""))
    elif desc == (meta.get("title") or "").strip():
        errors.append(_item("C1", "C1_DESCRIPTION_IS_TITLE", "la description est identique au titre", "meta <pack> --description \"1 à 3 phrases\""))
    if not isinstance(meta.get("version"), int):
        errors.append(_item("C1", "C1_VERSION", "version n'est pas un entier", "meta / upgrade"))


def _check_folder(pack_dir: Path, cfg: dict) -> tuple[list, list]:
    meta = pack.load(pack_dir)
    errors, warnings = [], []
    _meta_checks(meta, None, errors)
    try:
        render_zip_name(meta, cfg)
    except ValueError as e:
        errors.append(_item("C1", "C1_ZIP_NAME", str(e), "config --set zip_name_template=... ou meta --zip-name"))
    cache = pack_dir / pack.CACHE_FILE
    files = {}
    for stem, label in (("cover", "cover"), ("menu", "menu")):
        f = find_file(pack_dir, stem, AUDIO_EXTS)
        if f:
            files[label] = f
    for s in meta["stories"]:
        for stem in ("title", "story"):
            f = find_file(pack_dir / s["dir"], stem, AUDIO_EXTS)
            if f:
                files[f"{s['dir']}/{stem}"] = f
    infos = _analyze_all(files, cfg, cache, errors, warnings)
    for s in meta["stories"]:
        info, exp = infos.get(f"{s['dir']}/story"), s.get("expected_duration")
        if info and exp:
            diff = info["duration"] - exp
            if diff > 5:
                errors.append(_item("C2", "C2_ADVERT", f"{s['dir']}: {diff:.1f} s de plus que la durée attendue (publicité ?)",
                                    "refaire fetch-audio --expected-duration"))
            elif diff > 2:
                warnings.append(_item("C2", "C2_ADVERT_NEAR", f"{s['dir']}: {diff:.1f} s de plus que la durée attendue", "vérifier le début de l'audio"))
    imgs = {"cover": find_file(pack_dir, "cover", IMAGE_EXTS), "menu": find_file(pack_dir, "menu", IMAGE_EXTS)}
    for s in meta["stories"]:
        imgs[f"{s['dir']}/image"] = find_file(pack_dir / s["dir"], "image", IMAGE_EXTS)
    for label, path in imgs.items():
        if path:
            with Image.open(path) as im:
                e, w = _image_items(im.copy(), im.format, label, strict=False)
            errors += e
            warnings += w
    if meta.get("night_mode", True) and len(meta["stories"]) > NIGHT_MAX_STORIES:
        warnings.append(_item("C4", "C4_TOO_MANY", f"{len(meta['stories'])} histoires: le mode nuit enchaîne au plus {NIGHT_MAX_STORIES} histoires",
                              "scinder le pack ou mettre night_mode off"))
    return errors, warnings


def _check_zip(zip_path: Path, cfg: dict, pack_dir: Path | None) -> tuple[list, list]:
    errors, warnings = [], []
    meta = pack.load(pack_dir) if pack_dir else None
    with zipfile.ZipFile(zip_path) as z:
        story = json.loads(z.read("story.json"))
        stages = {s["uuid"]: s for s in story.get("stageNodes", [])}
        actions = {a["id"]: a for a in story.get("actionNodes", [])}
        # C1
        if meta:
            _meta_checks(meta, story.get("description", ""), errors)
            try:
                if render_zip_name(meta, cfg) != zip_path.stem:
                    errors.append(_item("C1", "C1_ZIP_NAME", f"nom du zip '{zip_path.stem}' != '{render_zip_name(meta, cfg)}'",
                                        "rebuild, ou config zip_name_template"))
            except ValueError as e:
                errors.append(_item("C1", "C1_ZIP_NAME", str(e), "config --set zip_name_template=..."))
        else:
            desc = (story.get("description") or "").strip()
            if not desc:
                errors.append(_item("C1", "C1_NO_DESCRIPTION", "description manquante", "meta --description puis rebuild"))
            elif desc == (story.get("title") or "").strip():
                errors.append(_item("C1", "C1_DESCRIPTION_IS_TITLE", "la description est identique au titre", "meta --description puis rebuild"))
            if not isinstance(story.get("version"), int):
                errors.append(_item("C1", "C1_VERSION", "version n'est pas un entier", "rebuild"))
        # C2 / C3
        with tempfile.TemporaryDirectory(prefix="lunii-q-") as tmp:
            files = {}
            for st in stages.values():
                if st.get("audio") and f"assets/{st['audio']}" in z.namelist():
                    p = Path(tmp) / st["audio"]
                    p.write_bytes(z.read(f"assets/{st['audio']}"))
                    files[f"{st['name']} ({st['audio'][:8]})"] = p
                if st.get("image") and f"assets/{st['image']}" in z.namelist():
                    with Image.open(io.BytesIO(z.read(f"assets/{st['image']}"))) as im:
                        e, w = _image_items(im.copy(), im.format, f"{st['name']} (image)", strict=True)
                    errors += e
                    warnings += w
            _analyze_all(files, cfg, (pack_dir / pack.CACHE_FILE) if pack_dir else None, errors, warnings)
    # C4
    night = bool(story.get("nightModeAvailable"))
    if meta and meta.get("night_mode", True) and not night:
        errors.append(_item("C4", "C4_NIGHT_FLAG", "night_mode est activé mais nightModeAvailable est faux", "rebuild"))
    story_stages = [s for s in stages.values() if s.get("audio") and not s.get("image")]
    multi = [a for a in actions.values() if len(a["options"]) > 1]
    if night and not multi:
        errors.append(_item("C4", "C4_NO_ACTION", "mode nuit sans noeud d'action à plusieurs options", "rebuild"))
    if len(story_stages) > 1:
        ids = {s["uuid"] for s in story_stages}
        best = max((set(a["options"]) for a in multi), key=lambda o: len(ids & o), default=set())
        for s in story_stages:
            if s["uuid"] not in best:
                errors.append(_item("C4", "C4_NOT_SHARED", f"l'histoire '{s['name']}' n'est pas dans le noeud d'action partagé des histoires", "rebuild"))
    for s in stages.values():
        t = s.get("okTransition")
        a = actions.get(t["actionNode"]) if t else None
        if a and 0 <= t["optionIndex"] < len(a["options"]) and a["options"][t["optionIndex"]] == s["uuid"]:
            errors.append(_item("C4", "C4_SELF_LOOP", f"'{s['name']}': ok mène à elle-même", "rebuild"))
    if night and len(story_stages) > NIGHT_MAX_STORIES:
        warnings.append(_item("C4", "C4_TOO_MANY", f"{len(story_stages)} histoires: le mode nuit enchaîne au plus {NIGHT_MAX_STORIES} histoires",
                              "scinder le pack ou mettre night_mode off"))
    return errors, warnings


def check(target: Path, cfg: dict, pack_dir: Path | None = None) -> dict:
    """quality of a pack folder, or of a zip (pack_dir: its pack folder, enables the metadata / zip name checks)."""
    target = Path(target)
    if target.is_dir():
        errors, warnings = _check_folder(target, cfg)
    else:
        errors, warnings = _check_zip(target, cfg, Path(pack_dir) if pack_dir else None)
    unchecked = [w for w in warnings if w["code"] == "C2_UNCHECKED"][:1]
    warnings = [w for w in warnings if w["code"] != "C2_UNCHECKED"] + unchecked
    return {"ok": not errors, "errors": errors, "warnings": warnings}
