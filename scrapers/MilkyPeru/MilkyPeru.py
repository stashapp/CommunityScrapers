import json
import re
import sys
from functools import cache

from py_common import log
from py_common.deps import ensure_requirements
from py_common.types import ScrapedPerformer, ScrapedScene
from py_common.util import image_data_url, scraper_args

ensure_requirements("requests")
import requests  # noqa: E402

SITE = "https://milkyperu.com"


@cache
def session() -> requests.Session:
    "A session past the age gate, which guards the API and the images alike"
    s = requests.Session()
    s.headers["User-Agent"] = "stash-scraper/1.0"
    # The gate refuses confirmations that do not come from its own page
    s.post(f"{SITE}/api/edad", headers={"Origin": SITE}).raise_for_status()
    return s


def api(path: str, **params: str) -> dict | None:
    res = session().get(f"{SITE}/api/public/{path}", params=params)
    if res.status_code != 200:
        log.error(f"Request for '{path}' failed: HTTP {res.status_code}")
        return None
    return res.json()


def image(path: str | None) -> str | None:
    # Stash cannot download these itself as it would not send the age cookie
    return image_data_url(session().get(f"{SITE}{path}")) if path else None


def page(url: str, kind: str) -> tuple[str, str] | None:
    "The language prefix and slug of a page on the site"
    if match := re.search(rf"milkyperu\.com/(en/)?{kind}/([^/?#]+)", url):
        return match[1] or "", match[2]
    log.error(f"Not a {kind} page: {url}")
    return None


def scene_from_url(url: str) -> ScrapedScene | None:
    if not (found := page(url, "trailer")):
        return None
    prefix, slug = found
    if not (raw := api(f"trailers/{slug}", lang=prefix.strip("/") or "es")):
        return None

    scene: ScrapedScene = {
        "title": raw["title"],
        "urls": [f"{SITE}/{prefix}trailer/{raw['slug']}"],
        "studio": {"name": "Milky Peru"},
        "performers": [
            {"name": m["name"], "urls": [f"{SITE}/{prefix}modelo/{m['slug']}"]}
            for m in raw.get("models") or []
        ],
        "tags": [
            {"name": t["name"]}
            for t in (raw.get("categories") or []) + (raw.get("tags") or [])
        ],
    }
    if details := (raw.get("description") or "").strip():
        scene["details"] = details
    if published := raw.get("publishedAt"):
        scene["date"] = published[:10]
    if cover := image((raw.get("thumb") or {}).get("url")):
        scene["image"] = cover
    return scene


def scene_search(name: str) -> list[ScrapedScene]:
    found = api("trailers", q=name, lang="es") or {}
    return [
        {"title": raw["title"], "urls": [f"{SITE}/trailer/{raw['slug']}"]}
        for raw in found.get("items") or []
    ]


def performer_from_url(url: str) -> ScrapedPerformer | None:
    if not (found := page(url, "modelo")):
        return None
    prefix, slug = found
    if not (raw := api(f"models/{slug}", lang=prefix.strip("/") or "es")):
        return None

    performer: ScrapedPerformer = {
        "name": raw["name"],
        "urls": [f"{SITE}/{prefix}modelo/{raw['slug']}"],
    }
    if details := (raw.get("bio") or "").strip():
        performer["details"] = details
    if country := (raw.get("location") or "").strip():
        # A country code the site capitalises like a word: "Pe"
        performer["country"] = country.upper() if len(country) == 2 else country
    if portrait := image((raw.get("image") or {}).get("url")):
        performer["images"] = [portrait]
    return performer


if __name__ == "__main__":
    op, args = scraper_args()

    match op, args:
        case "scene-by-url" | "scene-by-query-fragment", {"url": url} if url:
            result = scene_from_url(url)
        case "scene-by-name", {"name": name} if name:
            result = scene_search(name)
        case "performer-by-url", {"url": url} if url:
            result = performer_from_url(url)
        case _:
            log.error(f"Invalid operation: {op}")
            sys.exit(1)

    print(json.dumps(result))
