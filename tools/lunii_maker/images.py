"""Image search (Openverse, Wikimedia Commons) and conversion to the Lunii 320x240 format."""
import io
from pathlib import Path

from PIL import Image, ImageOps

from .util import http

WIDTH, HEIGHT = 320, 240


def to_lunii(src: bytes | Path, out: Path, fit: str = "crop") -> Path:
    """Convert any image to a 320x240 PNG. fit=crop (fill, center crop) or fit=pad (letterbox on black)."""
    img = Image.open(io.BytesIO(src) if isinstance(src, bytes) else src)
    img = ImageOps.exif_transpose(img)
    if img.mode in ("RGBA", "LA", "P"):
        img = img.convert("RGBA")
        bg = Image.new("RGB", img.size, (0, 0, 0))
        bg.paste(img, mask=img.split()[-1])
        img = bg
    else:
        img = img.convert("RGB")
    if fit == "pad":
        img = ImageOps.pad(img, (WIDTH, HEIGHT), Image.LANCZOS, color=(0, 0, 0))
    else:
        img = ImageOps.fit(img, (WIDTH, HEIGHT), Image.LANCZOS)
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(out, "PNG", optimize=True)
    return out


def fetch(url_or_path: str, out: Path, fit: str = "crop") -> Path:
    p = Path(url_or_path)
    if p.exists():
        return to_lunii(p, out, fit)
    r = http().get(url_or_path, timeout=60)
    r.raise_for_status()
    return to_lunii(r.content, out, fit)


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
