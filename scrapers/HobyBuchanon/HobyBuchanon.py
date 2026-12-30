import json
import sys

from KBProductions.scrape import performer_from_url, scene_from_url
from py_common import log
from py_common.types import ScrapedScene
from py_common.util import scraper_args


def hobybuchanon(scene: ScrapedScene) -> ScrapedScene:
    if (studio := scene.get("studio")) and studio["name"] == "Suck This Dick":
        studio["parent"] = {
            "name": "Hoby Buchanon",
            "urls": ["https://hobybuchanon.com"],
        }
    return scene


if __name__ == "__main__":
    op, args = scraper_args()

    result = None
    match op, args:
        case "scene-by-url", {"url": url} if url:
            if scene := scene_from_url(url):
                result = hobybuchanon(scene)
        case "performer-by-url", {"url": url} if url:
            result = performer_from_url(url)
        case _:
            log.error(f"Invalid operation: {op}")
            sys.exit(1)

    print(json.dumps(result))
