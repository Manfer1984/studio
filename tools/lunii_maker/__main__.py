"""lunii_maker: build Lunii story packs for STUdio from a character / story name.

Run `python -m lunii_maker -h` (from the tools/ folder) for the list of commands.
"""
import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

import requests

from . import audio, config, device, images, pack, quality, sources, tts
from .util import ffmpeg, parse_duration, render_zip_name, run


def _duration_arg(text: str) -> float:
    secs = parse_duration(text)
    if secs is None:
        raise argparse.ArgumentTypeError(f"not a duration: {text}")
    return float(secs)


def _print(obj):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(obj, indent=2, ensure_ascii=False))


def _pack_target(args, kind: str) -> tuple[Path, dict | None, dict | None]:
    """Resolve where a fetched file goes: explicit output, or inside a pack (cover / story)."""
    if not args.pack:
        if not args.out:
            sys.exit("give an output file, or --pack DIR with --story N / --cover")
        return Path(args.out), None, None
    pack_dir = Path(args.pack)
    meta = pack.load(pack_dir)
    if args.cover:
        return pack_dir / ("cover.png" if kind == "image" else "cover.mp3"), meta, None
    if not args.story:
        sys.exit("with --pack, give --story N (number, folder or title) or --cover")
    s = pack.story_entry(meta, args.story)
    name = "image.png" if kind == "image" else "story.mp3"
    return pack_dir / s["dir"] / name, meta, s


def cmd_config(args, cfg):
    if args.set:
        updates = {}
        for kv in args.set:
            k, _, v = kv.partition("=")
            if k not in config.DEFAULTS:
                sys.exit(f"unknown key {k}; known: {', '.join(config.DEFAULTS)}")
            updates[k] = v
        print(f"saved to {config.save(updates)}", file=sys.stderr)
        cfg = config.load()
    _print({**cfg, "_config_file": str(config.CONFIG_FILE), "_ffmpeg": ffmpeg(),
            "_tts_venv_ready": Path(cfg["tts_python"]).exists(),
            "_voice_reference_ready": Path(cfg["voice_reference"]).exists()})


def cmd_search_audio(args, cfg):
    srcs = args.sources.split(",") if args.sources else sources.ALL_SOURCES
    _print(sources.search(args.query, srcs, args.limit, cfg, args.feed, args.allow_any_license))


def cmd_podcast_shows(args, cfg):
    _print(sources.podcast_shows(args.query, args.country, args.limit))


def cmd_page_audio(args, cfg):
    _print(audio.audio_links_in_page(args.url))


def cmd_page_feeds(args, cfg):
    _print(sources.feeds_in_page(args.url))


def cmd_search_image(args, cfg):
    _print(images.search(args.query, args.limit))


def cmd_fetch_audio(args, cfg):
    out, meta, story = _pack_target(args, "audio")
    normalize = not args.no_normalize
    info = None
    if args.expected_duration is not None:
        result, info = audio.fetch_checked(args.source, out, args.expected_duration, args.index, args.allow_any_license,
                                           args.trim_start, args.trim_end, normalize, args.max_duration, cfg)
    else:
        result = audio.fetch(args.source, out, args.index, args.allow_any_license,
                             args.trim_start, args.trim_end, normalize, args.max_duration, cfg)
    if meta is not None:
        src = {"url": args.source, "license": args.license, "page": args.page}
        if story is not None:
            story["audio_source"], story["license"] = src, args.license or story.get("license")
            story["trim_start"], story["trim_end"] = args.trim_start, args.trim_end
            if args.expected_duration is not None:
                story["expected_duration"] = args.expected_duration
                story["advert_trim"] = info["advert_trim"]
        pack.save(Path(args.pack), meta)
    _print({"file": str(result), **({"check": info} if info else {})})


def cmd_fetch_image(args, cfg):
    out, meta, story = _pack_target(args, "image")
    result = images.fetch(args.source, out, args.fit, args.style)
    warnings = images.check(result)
    if meta is not None:
        src = {"url": args.source, "license": args.license, "creator": args.creator, "page": args.page}
        if story is not None:
            story["image_source"] = src
        else:
            meta["cover_image_source"] = src
        pack.save(Path(args.pack), meta)
    _print({"file": str(result), "style": args.style, "warnings": warnings})


def cmd_search_pictogram(args, cfg):
    _print(images.search_openmoji(args.keyword, args.limit))


def cmd_tts(args, cfg):
    text = Path(args.text[1:]).read_text(encoding="utf-8") if args.text.startswith("@") else args.text
    _print({"file": str(tts.synthesize([(text, Path(args.out))], cfg, args.engine)[0])})


def cmd_set_voice(args, cfg):
    src = Path(args.file)
    dest = Path(cfg["voice_reference"])
    dest.parent.mkdir(parents=True, exist_ok=True)
    ff = ffmpeg()
    if ff:  # clean mono 24 kHz wav, trimmed to 30 s (enough for cloning)
        run([ff, "-y", "-hide_banner", "-loglevel", "error", "-i", str(src), "-ac", "1", "-ar", "24000",
             "-t", "30", str(dest)])
    elif src.suffix.lower() == ".wav":
        shutil.copyfile(src, dest)
    else:
        sys.exit("non-wav recordings need ffmpeg (winget install Gyan.FFmpeg)")
    updates = {}
    if args.transcript:
        updates["voice_reference_text"] = args.transcript
    if updates:
        config.save(updates)
    _print({"voice_reference": str(dest)})


def cmd_clone_voice(args, cfg):
    files = [p for p in Path(args.samples).iterdir() if p.suffix.lower() in (".mp3", ".wav", ".m4a", ".ogg")]
    voice_id = tts.clone_elevenlabs(files, args.name)
    _print({"voice_id": voice_id, "next": "setx ELEVENLABS_VOICE_ID " + voice_id})


def cmd_scaffold(args, cfg):
    root = Path(args.root or cfg["stories_dir"])
    _print(pack.status(pack.scaffold(root, args.title, args.stories or [], args.description or "", cfg)))


def cmd_status(args, cfg):
    _print(pack.status(Path(args.pack)))


def cmd_fill(args, cfg):
    files = pack.fill(Path(args.pack), cfg, args.engine, not args.no_stories)
    _print({"generated": [str(f) for f in files], "status": pack.status(Path(args.pack))})


def _quality_exit(q: dict, force: bool) -> bool:
    return bool(q["errors"]) and not force


def cmd_build(args, cfg):
    pack_dir = Path(args.pack)
    library = None if args.no_library else Path(args.library or cfg["library_dir"])
    before = quality.check(pack_dir, cfg)
    if _quality_exit(before, args.force):
        _print({"quality": before, "built": False})
        sys.exit(1)
    out = pack.build(pack_dir, library, cfg=cfg)
    problems = pack.verify(out)
    after = quality.check(out, cfg, pack_dir=pack_dir)
    _print({"zip": str(out), "airtable": str(pack_dir / f"{out.stem}.airtable.txt"), "problems": problems,
            "quality_before": before, "quality_after": after})
    if problems or _quality_exit(after, args.force):
        sys.exit(1)


def cmd_verify(args, cfg):
    problems = pack.verify(Path(args.zip))
    q = quality.check(Path(args.zip), cfg)
    _print({"zip": args.zip, "ok": not problems and q["ok"], "problems": problems, "quality": q})
    if problems or not q["ok"]:
        sys.exit(1)


def cmd_quality(args, cfg):
    q = quality.check(Path(args.target), cfg, pack_dir=Path(args.pack) if args.pack else None)
    if args.json:
        _print(q)
    else:
        if hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(encoding="utf-8")
        for kind in ("errors", "warnings"):
            for it in q[kind]:
                print(f"[{kind[:-1]}] {it['criterion']} {it['code']}: {it['msg']}  -> {it['fix']}")
        print("OK" if q["ok"] else "ERREURS")
    if not q["ok"]:
        sys.exit(1)


def cmd_meta(args, cfg):
    pack_dir = Path(args.pack)
    meta = pack.load(pack_dir)
    if args.author is not None:
        meta["author"] = args.author
    if args.age_min is not None:
        meta["age_min"] = args.age_min
    if args.age_max is not None:
        meta["age_max"] = args.age_max
    if args.description is not None:
        meta["description"] = args.description
    if args.night_mode is not None:
        meta["night_mode"] = args.night_mode == "on"
    if args.zip_name is not None:
        meta["zip_name"] = args.zip_name or None
        render_zip_name(meta, cfg)   # ValueError on unknown placeholder
    pack.save(pack_dir, meta)
    _print({k: meta.get(k) for k in ("title", "author", "age_min", "age_max", "language", "version", "night_mode",
                                      "zip_name", "description")} | {"zip_name_rendered": render_zip_name(meta, cfg)})


def cmd_upgrade(args, cfg):
    _print(pack.upgrade(Path(args.pack), cfg, args.author, args.age_min, args.age_max, args.fix_audio, args.dry_run,
                        Path(args.library) if args.library else None))


def cmd_device(args, cfg):
    if args.action == "check":
        res = device.check(args.target, Path(args.restore_md) if args.restore_md else None,
                           Path(args.save_md) if args.save_md else None)
    elif args.action == "image":
        if not args.out:
            sys.exit(r"give the output file: device image D: C:\lunii-backup\card.img")
        res = device.image(args.target, Path(args.out), args.partial)
    elif args.action == "snapshot":
        res = device.snapshot(args.target, Path(args.out) if args.out else None)
    elif args.action == "plan":
        res = device.plan(Path(args.target), Path(args.out or Path(args.target).with_suffix(".fix.json")),
                          Path(args.snapshot) if args.snapshot else None)
    elif args.action == "fix":
        res = device.fix(args.target, Path(args.backup_dir), Path(args.snapshot) if args.snapshot else None,
                         args.yes, args.dry_run)
    else:
        res = device.apply(Path(args.target), args.drive)
    _print(res)
    if args.action == "check" and not res["ok"]:
        sys.exit(1)
    if args.action == "fix" and res["status"] not in ("healthy", "dry-run", "repaired"):
        sys.exit(1)


def main(argv=None):
    p = argparse.ArgumentParser(prog="lunii_maker", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("config", help="show settings, or save some with --set key=value")
    s.add_argument("--set", nargs="*")
    s.set_defaults(fn=cmd_config)

    s = sub.add_parser("search-audio", help="search story audio")
    s.add_argument("query")
    s.add_argument("--sources", help=f"comma list from {','.join(sources.ALL_SOURCES)} (default all)")
    s.add_argument("--feed", help="podcast RSS feed to search in (query filters episode titles; '*' lists all)")
    s.add_argument("--limit", type=int, default=20)
    s.add_argument("--allow-any-license", action="store_true", help="include non Creative Commons YouTube videos")
    s.set_defaults(fn=cmd_search_audio)

    s = sub.add_parser("podcast-shows", help="find podcast shows (and their RSS feeds) by name")
    s.add_argument("query")
    s.add_argument("--country", default="FR")
    s.add_argument("--limit", type=int, default=10)
    s.set_defaults(fn=cmd_podcast_shows)

    s = sub.add_parser("page-audio", help="list audio links found in a web page")
    s.add_argument("url")
    s.set_defaults(fn=cmd_page_audio)

    s = sub.add_parser("page-feeds", help="list podcast RSS feeds linked from a web page")
    s.add_argument("url")
    s.set_defaults(fn=cmd_page_feeds)

    s = sub.add_parser("search-image", help="search openly licensed images (Openverse, Wikimedia)")
    s.add_argument("query")
    s.add_argument("--limit", type=int, default=10)
    s.set_defaults(fn=cmd_search_image)

    s = sub.add_parser("search-pictogram", help="search OpenMoji pictograms by English keyword (CC BY-SA 4.0)")
    s.add_argument("keyword")
    s.add_argument("--limit", type=int, default=10)
    s.set_defaults(fn=cmd_search_pictogram)

    for name, fn, kind in (("fetch-audio", cmd_fetch_audio, "audio"), ("fetch-image", cmd_fetch_image, "image")):
        s = sub.add_parser(name, help=f"download {kind} (URL, local path{', archive:ID/file, YouTube, web page' if kind == 'audio' else ''}) and convert it")
        s.add_argument("source")
        s.add_argument("out", nargs="?")
        s.add_argument("--pack", help="pack folder: store the file in it and record the source")
        s.add_argument("--story", help="story number, folder or title (with --pack)")
        s.add_argument("--cover", action="store_true", help="use as the pack cover (with --pack)")
        s.add_argument("--license")
        s.add_argument("--page", help="web page of the source, for credits")
        if kind == "audio":
            s.add_argument("--index", type=int, default=0, help="which audio link when source is a page / archive item")
            s.add_argument("--trim-start", type=float, default=0, help="seconds to cut at the start")
            s.add_argument("--trim-end", type=float, default=0, help="seconds to cut at the end")
            s.add_argument("--max-duration", type=float, help="keep at most N seconds")
            s.add_argument("--no-normalize", action="store_true", help="skip loudness normalization (re-encode and start/end silence padding still apply)")
            s.add_argument("--normalize", action="store_true", help="(default, kept for compatibility: no effect)")
            s.add_argument("--expected-duration", type=_duration_arg,
                           help="duration announced by the feed (seconds or [h:]mm:ss): detects and cuts a leading advert")
            s.add_argument("--allow-any-license", action="store_true")
        else:
            s.add_argument("--creator")
            s.add_argument("--fit", choices=("crop", "pad"), default="crop")
            s.add_argument("--style", choices=images.STYLES, default="photo",
                           help="photo (default) | pictogram (200x200 on black) | pictogram-white (line-art in white)")
        s.set_defaults(fn=fn)

    s = sub.add_parser("tts", help="synthesize speech")
    s.add_argument("text", help="text, or @file.txt")
    s.add_argument("out")
    s.add_argument("--engine", choices=tts.ENGINES)
    s.set_defaults(fn=cmd_tts)

    s = sub.add_parser("set-voice", help="install your voice recording as the cloning reference")
    s.add_argument("file")
    s.add_argument("--transcript", help="what you say in the recording (optional)")
    s.set_defaults(fn=cmd_set_voice)

    s = sub.add_parser("clone-voice", help="(ElevenLabs, paid) create a cloned voice from recordings")
    s.add_argument("samples", help="folder of recordings")
    s.add_argument("--name", default="Lunii voice")
    s.set_defaults(fn=cmd_clone_voice)

    s = sub.add_parser("scaffold", help="create / extend a pack working folder")
    s.add_argument("title")
    s.add_argument("--stories", nargs="*")
    s.add_argument("--description")
    s.add_argument("--root", help="stories root (default from config)")
    s.set_defaults(fn=cmd_scaffold)

    s = sub.add_parser("status", help="show what a pack folder still misses")
    s.add_argument("pack")
    s.set_defaults(fn=cmd_status)

    s = sub.add_parser("fill", help="generate missing cover / menu / title voices (and story.txt readings)")
    s.add_argument("pack")
    s.add_argument("--engine", choices=tts.ENGINES)
    s.add_argument("--no-stories", action="store_true", help="do not read story.txt files")
    s.set_defaults(fn=cmd_fill)

    s = sub.add_parser("build", help="build the STUdio zip and put it in the library")
    s.add_argument("pack")
    s.add_argument("--library", help="output folder (default: library_dir from config)")
    s.add_argument("--no-library", action="store_true", help="write the zip in the pack folder instead")
    s.add_argument("--force", action="store_true", help="do not fail on quality errors")
    s.set_defaults(fn=cmd_build)

    s = sub.add_parser("verify", help="check a pack zip (structure + quality)")
    s.add_argument("zip")
    s.set_defaults(fn=cmd_verify)

    s = sub.add_parser("quality", help="quality criteria (metadata, audio, images, night mode) of a pack folder or zip")
    s.add_argument("target", help="pack folder or zip")
    s.add_argument("--pack", help="pack folder of a zip (enables metadata / zip name checks)")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_quality)

    s = sub.add_parser("meta", help="edit pack metadata (pack.json)")
    s.add_argument("pack")
    s.add_argument("--author", help="source / author, e.g. 'Radio France – France Inter'")
    s.add_argument("--age-min", type=int)
    s.add_argument("--age-max", type=int)
    s.add_argument("--description", help="1-3 sentences")
    s.add_argument("--night-mode", choices=("on", "off"))
    s.add_argument("--zip-name", help="zip name template for this pack ('' to reset)")
    s.set_defaults(fn=cmd_meta)

    s = sub.add_parser("upgrade", help="bring an older pack folder to the current format (uuid never changes)")
    s.add_argument("pack")
    s.add_argument("--author")
    s.add_argument("--age-min", type=int)
    s.add_argument("--age-max", type=int)
    s.add_argument("--fix-audio", action="store_true", help="re-normalize audio failing the criteria (originals kept in _orig/)")
    s.add_argument("--dry-run", action="store_true")
    s.add_argument("--library", help="library folder where the previous zip lives (default: library_dir from config)")
    s.set_defaults(fn=cmd_upgrade)

    s = sub.add_parser("device", help="check, back up and repair the Lunii card (see device.py)",
                       description=device.__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    s.add_argument("action", choices=["check", "snapshot", "image", "plan", "apply", "fix"])
    s.add_argument("target", help="drive (check, snapshot, image), card image (plan) or fix file (apply)")
    s.add_argument("out", nargs="?", help="snapshot file (snapshot), image file (image) or fix file (plan)")
    s.add_argument("--snapshot", help="plan: snapshot of the healthy card, to restore entries a wipe erased")
    s.add_argument("--partial", action="store_true",
                   help="image: copy only what plan/apply need (a few MB, seconds) instead of the whole card")
    s.add_argument("--drive", default="D:", help="Lunii drive for apply (default D:)")
    s.add_argument("--backup-dir", default=r"C:\lunii-backup", help="fix: where the copy and snapshots are")
    s.add_argument("--yes", action="store_true", help="fix: write without asking")
    s.add_argument("--dry-run", action="store_true", help="fix: copy and plan, never write")
    s.add_argument("--restore-md", help="check: put this backup into an empty .md")
    s.add_argument("--save-md", help="check: save a copy of .md here")
    s.set_defaults(fn=cmd_device)

    args = p.parse_args(argv)
    try:
        args.fn(args, config.load())
    except (RuntimeError, ValueError, PermissionError, KeyError, FileNotFoundError, OSError,
            requests.RequestException, subprocess.CalledProcessError) as e:
        sys.exit(f"error: {e}")


if __name__ == "__main__":
    main()
