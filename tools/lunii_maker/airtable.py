"""Airtable description file: text to paste by hand. Written next to pack.json, never in the STUdio library,
never sent anywhere."""
from pathlib import Path

from .util import fmt_minutes, fmt_total


def _source(story: dict) -> str:
    src = story.get("audio_source")
    if isinstance(src, dict):
        return src.get("page") or src.get("url") or ""
    return src or ""


def compose(pack_dir: Path, meta: dict, zip_path: Path, description: str, cfg: dict) -> Path:
    from .pack import age_text   # pack imports this module: import lazily
    total = meta.get("total_duration")
    lines = [
        f"Titre : {meta['title']}",
        f"Auteur / Source : {meta.get('author') or ''}",
        f"Âge : {age_text(meta, cfg)}",
        f"Langue : {meta.get('language') or cfg.get('language', 'fr')}",
        f"Version : {meta.get('version', 1)}",
        f"Nombre d'histoires : {len(meta['stories'])}",
        f"Durée totale : {fmt_total(total) if total else ''}",
        f"Mode nuit : {'Oui' if meta.get('night_mode', True) else 'Non'}",
        f"Nom du fichier : {Path(zip_path).name}",
        "Description :",
        description,
        "",
        "Histoires :",
    ]
    for i, s in enumerate(meta["stories"], 1):
        d = s.get("duration")
        lines.append(f"{i}. {s['title']} | {fmt_minutes(d) if d else ''} | {_source(s)}")
    lines += ["", "Crédits :"]
    credits = pack_dir / "CREDITS.txt"
    if credits.exists():
        lines.append(credits.read_text(encoding="utf-8").strip())
    out = pack_dir / f"{Path(zip_path).stem}.airtable.txt"
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out
