import json
import re
import sys

from py_common import log
from py_common.deps import ensure_requirements
from py_common.types import ScrapedScene
from py_common.util import dig, scraper_args

ensure_requirements("requests")
import requests


def fetch_video(url: str) -> dict | None:
    r = requests.get(url)
    if r.status_code != 200:
        log.error(f"Failed to fetch page HTML: {r.status_code}")
        return None
    if not (
        match := re.search(
            r'<script id="__NEXT_DATA__" type="application/json">(.+?)</script>',
            r.text,
        )
    ):
        log.error("Could not find JSON data on page")
        return None
    if not (video := dig(json.loads(match.group(1)), "props", "pageProps", "video")):
        log.error("Could not find video in page props")
    return video


def scene_from_url(url: str) -> ScrapedScene | None:
    if not (raw := fetch_video(url)):
        return None

    scene: ScrapedScene = {
        "urls": [url],
        "studio": {"name": "MadBros", "urls": ["https://madbrosx.com"]},
    }
    if title := (raw.get("title") or "").strip():
        scene["title"] = title
    if date := raw.get("createdAt"):
        scene["date"] = date[:10]
    # Line breaks in descriptions aren't shown on the site
    if details := " ".join((raw.get("description") or "").split()):
        scene["details"] = details
    if duration := raw.get("duration"):
        scene["duration"] = round(duration)
    if performers := raw.get("performers"):
        scene["performers"] = [
            {"name": p["name"], **({"images": [a]} if (a := p.get("avatar")) else {})}
            for p in performers
        ]
    if categories := raw.get("categories"):
        scene["tags"] = [{"name": c["name"]} for c in categories]
    if image := dig(raw, "thumbnail", "url"):
        scene["image"] = image
    return scene


if __name__ == "__main__":
    op, args = scraper_args()

    result = None
    match op, args:
        case "scene-by-url", {"url": url} if url:
            result = scene_from_url(url)
        case _:
            log.error(f"Invalid operation: {op}")
            sys.exit(1)

    print(json.dumps(result))
