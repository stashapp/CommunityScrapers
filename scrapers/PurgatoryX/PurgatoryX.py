import json
import re
import sys

from KBProductions.scrape import performer_from_url, scene_from_url
from py_common import log
from py_common.types import ScrapedScene
from py_common.util import replace_all, scraper_args


# The bare host 404s; anchored so archived copies stay as given
def tour_url(url: str) -> str:
    return re.sub(r"^(https?://)(?:www\.)?purgatoryx\.", r"\1tour.purgatoryx.", url)


# The catalogue is split into "Heaven" and "Hell" series, tagged as such;
# StashDB models them as child studios of PurgatoryX
def purgatoryx(scene: ScrapedScene) -> ScrapedScene:
    if (studio := scene.get("studio")) and (
        series := next(
            (
                name
                for t in scene.get("tags", [])
                if (name := t["name"]) in ("Heaven", "Hell")
            ),
            None,
        )
    ):
        scene["studio"] = {"name": series, "parent": studio}
    return scene


if __name__ == "__main__":
    op, args = scraper_args()

    result = None
    match op, args:
        case "scene-by-url", {"url": url} if url:
            if scene := scene_from_url(tour_url(url)):
                result = purgatoryx(scene)
        case "performer-by-url", {"url": url} if url:
            result = performer_from_url(tour_url(url))
        case _:
            log.error(f"Invalid operation: {op}")
            sys.exit(1)

    if result:
        result = replace_all(result, "urls", tour_url)
    print(json.dumps(result))
