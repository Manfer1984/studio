"""Image search (Openverse, Wikimedia Commons) and conversion to the Lunii 320x240 format."""
import io
import json
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageOps, ImageStat

from .util import http

WIDTH, HEIGHT = 320, 240


STYLES = ("photo", "pictogram", "pictogram-white")
PICTO_SIZE = 200
BORDER_PX = 8
BORDER_MAX_LUMA = 40        # mean luminance of the 8 px border above this: background not black
DARK_LUMA = 30
DARK_MIN_SHARE = 0.35       # share of pixels darker than DARK_LUMA below this: not on black
COLOUR_MIN_SHARE = 0.01     # a colour counts when it covers at least this share after quantize(32)
MAX_COLOURS = 12
EDGE_MAX_MEAN = 25          # FIND_EDGES mean above this: too detailed
FLOOD_TOLERANCE = 40
OPENMOJI_JSON_URL = "https://raw.githubusercontent.com/hfg-gmuend/openmoji/master/data/openmoji.json"
OPENMOJI_RAW = "https://raw.githubusercontent.com/hfg-gmuend/openmoji/master/{kind}/618x618/{hex}.png"
OPENMOJI_CACHE = Path.home() / ".lunii_maker" / "cache" / "openmoji.json"


def _has_alpha(img: Image.Image) -> bool:
    return img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info)


def _dominant_border_colour(img: Image.Image) -> tuple:
    w, h = img.size
    pix = img.load()
    pts = [pix[x, 0] for x in range(w)] + [pix[x, h - 1] for x in range(w)] + \
          [pix[0, y] for y in range(h)] + [pix[w - 1, y] for y in range(h)]
    return max(set(pts), key=pts.count)


def _clean_flat_art(img: Image.Image) -> Image.Image:
    """Best effort for art without alpha: background (dominant border colour) -> black, smooth, 8 colours."""
    img = img.convert("RGB")
    bg = _dominant_border_colour(img)
    w, h = img.size
    seeds = [(0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1), (w // 2, 0), (w // 2, h - 1), (0, h // 2), (w - 1, h // 2)]
    for xy in seeds:
        px = img.getpixel(xy)
        if max(abs(a - b) for a, b in zip(px, bg)) <= FLOOD_TOLERANCE and px != (0, 0, 0):
            ImageDraw.floodfill(img, xy, (0, 0, 0), thresh=FLOOD_TOLERANCE)
    img = img.filter(ImageFilter.MedianFilter(5))
    return img.quantize(8).convert("RGB")


def _pictogram(img: Image.Image, white: bool) -> Image.Image:
    if _has_alpha(img):
        rgba = img.convert("RGBA")
        if white:  # black line-art -> white shape through the alpha channel
            canvas = Image.new("RGBA", rgba.size, (255, 255, 255, 0))
            canvas.putalpha(rgba.split()[-1])
            rgba = canvas
        flat = Image.new("RGB", rgba.size, (0, 0, 0))
        flat.paste(rgba, mask=rgba.split()[-1])
    else:
        flat = _clean_flat_art(img)
        if white:  # dark lines on a (now black) background were lost: invert luminance of the original instead
            gray = ImageOps.autocontrast(ImageOps.exif_transpose(img).convert("L"))
            flat = ImageOps.invert(gray).convert("RGB")
    flat = ImageOps.contain(flat, (PICTO_SIZE, PICTO_SIZE), Image.LANCZOS)
    out = Image.new("RGB", (WIDTH, HEIGHT), (0, 0, 0))
    out.paste(flat, ((WIDTH - flat.width) // 2, (HEIGHT - flat.height) // 2))
    return out


def to_lunii(src: bytes | Path, out: Path, fit: str = "crop", style: str = "photo") -> Path:
    """Convert any image to a 320x240 PNG. fit=crop (fill, center crop) or fit=pad (letterbox on black).
    style=pictogram / pictogram-white: 200x200 centred on black (fit is ignored)."""
    if style not in STYLES:
        raise ValueError(f"unknown style {style}; use one of {', '.join(STYLES)}")
    img = Image.open(io.BytesIO(src) if isinstance(src, bytes) else src)
    img = ImageOps.exif_transpose(img)
    if style != "photo":
        img = _pictogram(img, style == "pictogram-white")
    elif img.mode in ("RGBA", "LA", "P"):
        img = img.convert("RGBA")
        bg = Image.new("RGB", img.size, (0, 0, 0))
        bg.paste(img, mask=img.split()[-1])
        img = bg
    else:
        img = img.convert("RGB")
    if style == "photo":
        if fit == "pad":
            img = ImageOps.pad(img, (WIDTH, HEIGHT), Image.LANCZOS, color=(0, 0, 0))
        else:
            img = ImageOps.fit(img, (WIDTH, HEIGHT), Image.LANCZOS)
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(out, "PNG", optimize=True)
    return out


def check(img: Image.Image | Path) -> list[str]:
    """Quality warnings for a Lunii image (a wrong size / format is an error, handled by quality.py)."""
    if not isinstance(img, Image.Image):
        img = Image.open(img)
    rgb = img.convert("RGB")
    gray = rgb.convert("L")
    w, h = gray.size
    b = min(BORDER_PX, w // 2, h // 2)
    mask = Image.new("L", (w, h), 255)
    mask.paste(0, (b, b, w - b, h - b))
    warnings = []
    if ImageStat.Stat(gray, mask).mean[0] > BORDER_MAX_LUMA:
        warnings.append("background not black")
    hist = gray.histogram()
    if sum(hist[:DARK_LUMA]) / (w * h) < DARK_MIN_SHARE:
        warnings.append("not on black")
    q = rgb.quantize(32)
    counts = [c for c in q.histogram() if c]
    if sum(1 for c in counts if c / (w * h) >= COLOUR_MIN_SHARE) > MAX_COLOURS:
        warnings.append("too many colours")
    if ImageStat.Stat(gray.filter(ImageFilter.FIND_EDGES)).mean[0] > EDGE_MAX_MEAN:
        warnings.append("too detailed")
    return warnings


def fetch(url_or_path: str, out: Path, fit: str = "crop", style: str = "photo") -> Path:
    p = Path(url_or_path)
    if p.exists():
        return to_lunii(p, out, fit, style)
    r = http().get(url_or_path, timeout=60)
    r.raise_for_status()
    return to_lunii(r.content, out, fit, style)


def _openmoji_data(cache: Path = OPENMOJI_CACHE) -> list[dict]:
    if not cache.exists():
        r = http().get(OPENMOJI_JSON_URL, timeout=60)
        r.raise_for_status()
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_bytes(r.content)
    return json.loads(cache.read_text(encoding="utf-8"))


def search_openmoji(keyword: str, limit: int = 10, data: list[dict] | None = None) -> list[dict]:
    """Match an English keyword against OpenMoji annotation and tags (data: pre-loaded openmoji.json)."""
    if data is None:
        data = _openmoji_data()
    q = keyword.strip().lower()
    if not q:
        return []
    scored = []
    for e in data:
        ann = (e.get("annotation") or "").lower()
        tags = [t.strip().lower() for t in (e.get("tags") or "").replace(";", ",").split(",") if t.strip()]
        tags += [t.strip().lower() for t in (e.get("openmoji_tags") or "").split(",") if t.strip()]
        words = ann.replace(":", " ").split()
        if ann == q:
            score = 100
        elif q in words:
            score = 70
        elif q in tags:
            score = 50
        elif q in ann:
            score = 30
        elif any(q in t for t in tags):
            score = 15
        else:
            continue
        if e.get("skintone") or e.get("skintone_combination"):
            score -= 10
        scored.append((-score, len(ann), e))
    scored.sort(key=lambda t: t[:2])
    out = []
    for _, _, e in scored[:limit]:
        hx = e["hexcode"]
        out.append({
            "source": "openmoji",
            "hexcode": hx,
            "emoji": e.get("emoji"),
            "annotation": e.get("annotation"),
            "url": OPENMOJI_RAW.format(kind="color", hex=hx),
            "url_black": OPENMOJI_RAW.format(kind="black", hex=hx),
            "license": "CC BY-SA 4.0",
            "license_url": "https://creativecommons.org/licenses/by-sa/4.0/",
            "creator": "OpenMoji",
            "page": f"https://openmoji.org/library/emoji-{hx}/",
        })
    return out


def _cc_name(code, version) -> str:
    code = (code or "").upper()
    if code in ("PDM",):
        return "Public Domain Mark"
    return f"{code if code.startswith('CC') else 'CC ' + code} {version or ''}".strip()


def search_openverse(query: str, limit: int = 10) -> list[dict]:
    r = http().get(
        "https://api.openverse.org/v1/images/",
        params={"q": query, "page_size": limit, "mature": "false"},
        timeout=30,
    )
    r.raise_for_status()
    out = []
    for it in r.json().get("results", []):
        out.append({
            "source": "openverse",
            "title": it.get("title"),
            "url": it.get("url"),
            "thumbnail": it.get("thumbnail"),
            "width": it.get("width"),
            "height": it.get("height"),
            "creator": it.get("creator"),
            "license": _cc_name(it.get("license"), it.get("license_version")),
            "license_url": it.get("license_url"),
            "page": it.get("foreign_landing_url"),
        })
    return out


def search_wikimedia(query: str, limit: int = 10) -> list[dict]:
    r = http().get(
        "https://commons.wikimedia.org/w/api.php",
        params={
            "action": "query", "format": "json", "generator": "search",
            "gsrsearch": f"filetype:bitmap {query}", "gsrnamespace": 6, "gsrlimit": limit,
            "prop": "imageinfo", "iiprop": "url|extmetadata|size", "iiurlwidth": 640,
        },
        timeout=30,
    )
    r.raise_for_status()
    pages = (r.json().get("query") or {}).get("pages", {})
    out = []
    for page in sorted(pages.values(), key=lambda p: p.get("index", 0)):
        info = (page.get("imageinfo") or [{}])[0]
        meta = info.get("extmetadata", {})
        out.append({
            "source": "wikimedia",
            "title": page.get("title"),
            "url": info.get("thumburl") or info.get("url"),
            "thumbnail": info.get("thumburl"),
            "width": info.get("width"),
            "height": info.get("height"),
            "creator": (meta.get("Artist") or {}).get("value"),
            "license": (meta.get("LicenseShortName") or {}).get("value"),
            "license_url": (meta.get("LicenseUrl") or {}).get("value"),
            "page": info.get("descriptionurl"),
        })
    return out


def search(query: str, limit: int = 10) -> list[dict]:
    results = []
    for fn in (search_openverse, search_wikimedia):
        try:
            results += fn(query, limit)
        except Exception as e:  # one source down must not break the other
            results.append({"source": fn.__name__.replace("search_", ""), "error": str(e)})
    return results
