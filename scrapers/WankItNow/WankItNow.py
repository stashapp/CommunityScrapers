import json
import re
import sys

from KBProductions.scrape import performer_from_url, scene_from_url
from py_common import log
from py_common.types import ScrapedScene
from py_common.util import scraper_args


# Older scenes are titled `Model "Title"`, sometimes with a suffix after the
# closing quote or with the closing quote missing; the prefix is free text
# that doesn't always match a listed model's name
def wankitnow(scene: ScrapedScene) -> ScrapedScene:
    if (title := scene.get("title")) and (
        match := re.fullmatch(r'[^"]+ "([^"]+)"?(.*)', title)
    ):
        scene["title"] = "".join(match.groups())
    return scene


if __name__ == "__main__":
    op, args = scraper_args()

    result = None
    match op, args:
        case "scene-by-url", {"url": url} if url:
            if scene := scene_from_url(url):
                result = wankitnow(scene)
        case "performer-by-url", {"url": url} if url:
            result = performer_from_url(url)
        case _:
            log.error(f"Invalid operation: {op}")
            sys.exit(1)

    print(json.dumps(result))
