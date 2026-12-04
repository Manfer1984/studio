"""Search story audio in several legal / free places. Every result is a dict with at least
source, title, url (something `fetch-audio` understands) and, when known, duration (s), license, image."""
import difflib
import re
import sys
import unicodedata
from pathlib import Path

from .util import AUDIO_EXTS, http, parse_duration

ALL_SOURCES = ("podcast", "librivox", "archive", "youtube", "local")


def _norm(text: str) -> str:
    text = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", " ", text).strip()


def _matches(query: str, text: str) -> bool:
    words = [w for w in _norm(query).split() if len(w) > 2] or _norm(query).split()
    t = _norm(text)
    return all(w in t for w in words)


# ---------------------------------------------------------------- podcasts
def podcast_shows(query: str, country: str = "FR", limit: int = 5) -> list[dict]:
    r = http().get("https://itunes.apple.com/search",
                   params={"term": query, "media": "podcast", "country": country, "limit": limit}, timeout=30)
    r.raise_for_status()
    # Some publishers (e.g. Radio France) hide their feed from Apple: feed is then None,
    # use `page-feeds <publisher show page>` to find it.
    return [{"name": s.get("collectionName"), "author": s.get("artistName"),
             "feed": s.get("feedUrl"), "image": s.get("artworkUrl600"),
             "apple_url": s.get("collectionViewUrl")}
            for s in r.json().get("results", [])]


FEED_LINK_RE = re.compile(r"""(https?:)?//[^"'\s<>]+?(?:rss[^"'\s<>]*|\.xml|/feed/?)(?=["'\s<>])""", re.I)


def feeds_in_page(url: str) -> list[str]:
    """RSS feed links found in a web page (show page of a publisher)."""
    r = http().get(url, timeout=60, headers={"User-Agent": "Mozilla/5.0"})
    r.raise_for_status()
    out = []
    for m in FEED_LINK_RE.finditer(r.text):
        link = m.group(0)
        if link.startswith("//"):
            link = "https:" + link
        link = link.replace("http://", "https://", 1)
        if link not in out and not link.endswith((".css", ".js")):
            out.append(link)
    return out


def podcast_episodes(feed_url: str, query: str | None = None, limit: int = 50) -> list[dict]:
    import feedparser
    r = http().get(feed_url, timeout=60)
    r.raise_for_status()
    feed = feedparser.parse(r.content)
    show = feed.feed.get("title", "")
    show_image = (feed.feed.get("image") or {}).get("href")
    out = []
    for e in feed.entries:
        enclosure = next((l.get("href") for l in e.get("links", [])
                          if l.get("rel") == "enclosure" or (l.get("type") or "").startswith("audio")), None)
        if not enclosure:
            continue
        if query and not (_matches(query, e.get("title", "")) or _matches(query, show)):
            continue
        out.append({
            "source": "podcast", "show": show, "title": e.get("title"),
            "url": enclosure, "duration": parse_duration(e.get("itunes_duration")),
            "published": e.get("published"),
            "image": (e.get("image") or {}).get("href") or show_image,
            "license": "podcast (private use)", "page": e.get("link"),
        })
        if len(out) >= limit:
            break
    return out


def search_podcast(query: str, limit: int = 20, feed: str | None = None) -> list[dict]:
    if feed:
        if query.strip() in ("", "*", "all"):
            return podcast_episodes(feed, None, limit)
        matched = [e for e in podcast_episodes(feed, None, 10000) if _matches(query, e["title"] or "")]
        if matched:
            return matched[:limit]
        latest = podcast_episodes(feed, None, limit)
        for e in latest:
            e["note"] = f"no episode title matches '{query}': latest episodes shown"
        return latest
    results = []
    for show in [s for s in podcast_shows(query) if s["feed"]][:3]:
        try:
            results += podcast_episodes(show["feed"], query, limit)
        except Exception as e:
            print(f"warning: feed {show['feed']}: {e}", file=sys.stderr)
    return results[:limit]


# ---------------------------------------------------------------- LibriVox
def search_librivox(query: str, limit: int = 20, language: str = "French") -> list[dict]:
    r = http().get("https://librivox.org/api/feed/audiobooks/",
                   params={"title": query, "format": "json", "extended": 1, "limit": 20}, timeout=60)
    if r.status_code == 404:
        return []
    r.raise_for_status()
    out = []
    for book in r.json().get("books", []):
        if language and book.get("language") and book["language"].lower() != language.lower():
            continue
        for sec in book.get("sections", []):
            out.append({
                "source": "librivox", "show": book.get("title"),
                "title": sec.get("title") or book.get("title"),
                "url": sec.get("listen_url"), "duration": parse_duration(sec.get("playtime")),
                "license": "Public domain (LibriVox)", "page": book.get("url_librivox"),
                "reader": ", ".join(rd.get("display_name", "") for rd in sec.get("readers", [])),
            })
    return out[:limit]


# ---------------------------------------------------------------- archive.org
def search_archive(query: str, limit: int = 20, language: str = "fre") -> list[dict]:
    from .audio import archive_files
    q = f"title:({query}) AND mediatype:audio"
    if language:
        q += f" AND (language:{language} OR language:french OR language:fr)"
    r = http().get("https://archive.org/advancedsearch.php",
                   params={"q": q, "fl[]": ["identifier", "title", "licenseurl", "creator"],
                           "rows": 8, "output": "json"}, timeout=60)
    r.raise_for_status()
    out = []
    for doc in r.json()["response"]["docs"]:
        ident = doc["identifier"]
        try:
            files = archive_files(ident)
        except Exception:
            continue
        for f in files:
            out.append({
                "source": "archive", "show": doc.get("title"), "title": f["title"],
                "url": f"archive:{ident}/{f['name']}", "duration": parse_duration(f["duration"]),
                "license": doc.get("licenseurl") or "see page", "page": f"https://archive.org/details/{ident}",
            })
        if len(out) >= limit:
            break
    return out[:limit]


# ---------------------------------------------------------------- YouTube
def search_youtube(query: str, limit: int = 8, allow_any_license: bool = False) -> list[dict]:
    import yt_dlp
    with yt_dlp.YoutubeDL({"quiet": True, "skip_download": True, "noplaylist": True,
                           "extract_flat": False, "ignoreerrors": True}) as ydl:
        info = ydl.extract_info(f"ytsearch{limit}:{query}", download=False)
    out = []
    for v in (info or {}).get("entries", []) or []:
        if not v:
            continue
        lic = v.get("license") or "standard YouTube license"
        is_cc = "creative commons" in lic.lower()
        if not is_cc and not allow_any_license:
            continue
        out.append({
            "source": "youtube", "show": v.get("channel"), "title": v.get("title"),
            "url": v.get("webpage_url"), "duration": v.get("duration"),
            "image": v.get("thumbnail"), "license": lic, "page": v.get("webpage_url"),
        })
    return out


# ---------------------------------------------------------------- local folder
def search_local(query: str, folder: str, limit: int = 20) -> list[dict]:
    root = Path(folder)
    if not root.exists():
        return []
    files = [p for p in root.rglob("*") if p.suffix.lower() in AUDIO_EXTS + (".m4a",)]
    q = _norm(query)
    scored = []
    for p in files:
        name = _norm(str(p.relative_to(root)))
        score = 1.0 if _matches(query, name) else difflib.SequenceMatcher(None, q, name).ratio()
        scored.append((score, p))
    scored.sort(key=lambda t: -t[0])
    return [{"source": "local", "title": p.stem, "url": str(p), "score": round(s, 2),
             "license": "local file"} for s, p in scored[:limit] if s >= 0.35]


def search(query: str, sources=ALL_SOURCES, limit: int = 20, cfg: dict | None = None,
           feed: str | None = None, allow_any_license: bool = False) -> list[dict]:
    cfg = cfg or {}
    results = []
    for src in sources:
        try:
            if src == "podcast":
                results += search_podcast(query, limit, feed)
            elif src == "librivox":
                results += search_librivox(query, limit)
            elif src == "archive":
                results += search_archive(query, limit)
            elif src == "youtube":
                results += search_youtube(query, min(limit, 10), allow_any_license)
            elif src == "local":
                results += search_local(query, cfg.get("local_audio_dir", ""), limit)
            else:
                print(f"warning: unknown source {src}", file=sys.stderr)
        except Exception as e:
            results.append({"source": src, "error": str(e)})
    return results
