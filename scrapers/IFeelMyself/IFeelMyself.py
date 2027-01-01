import json
import re
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from py_common import log
from py_common.deps import ensure_requirements
from py_common.types import ScrapedPerformer, ScrapedScene
from py_common.util import scraper_args

ensure_requirements("requests", "lxml")

import requests  # noqa: E402
from lxml import html  # noqa: E402

BASE = "https://ifeelmyself.com/public/main.php"
SEARCH_PAGES = 30

# Artist ID and per-artist video index, as in cover names: /23922/f16642-15vg.jpg
FILE_ID = re.compile(r"(?<![a-z\d])([fm]\d{3,5})-(\d+)", re.IGNORECASE)
COVER = re.compile(r"/(\d+)/([fm]\d+)-\d+", re.IGNORECASE)
ARTIST_LINK = re.compile(
    r"(?:artist_id=|player\.show\('\d+',\s*'|player__\d+-)([fm]\d+)", re.IGNORECASE
)
SCENE = '//table[contains(@class, "ppss-scene")]'
HEADING = './/*[contains(@class, "entryHeading")]'
BREAK = ""
BLURB = './/td[@class="blog_wide_new_text" or @class="entryBlurb"]'

session = requests.Session()
session.headers["User-Agent"] = "stash-scraper/1.0"


def fetch(url: str, **params: Any) -> html.HtmlElement | None:
    try:
        res = session.get(url, params=params, timeout=20)
        res.raise_for_status()
    except requests.RequestException as e:
        log.error(f"Request to {url} failed: {e}")
        return None
    # Served as ISO-8859-1, but the bytes are Windows-1252 (and some titles UTF-8)
    return html.fromstring(res.content.decode("cp1252", errors="replace"))


def utf8_as_cp1252(text: str) -> str:
    try:
        return text.encode("cp1252").decode("utf-8")
    except UnicodeError:
        return text


def text(el: html.HtmlElement, xpath: str) -> str | None:
    if (found := el.xpath(xpath)) and (value := found[0].text_content().strip()):
        return value
    return None


def blurb(table: html.HtmlElement) -> str | None:
    if not (found := table.xpath(BLURB)):
        return None
    # lxml rejects NUL and control characters in text, so mark breaks with a private-use one
    for br in found[0].iter("br"):
        br.tail = BREAK + (br.tail or "")
    flat = re.sub(f" ?{BREAK} ?", BREAK, " ".join(found[0].text_content().split()))
    flat = re.sub(f"{BREAK}{{2,}}", "\n\n", flat).replace(BREAK, "\n").strip()
    return utf8_as_cp1252(flat) or None


def covers(table: html.HtmlElement) -> list[str]:
    return table.xpath(
        './/img[contains(@src, "bcdn.ifeelmyself.com")]/@src | .//video/@poster'
    )


def artist_id_of(table: html.HtmlElement) -> str | None:
    # The cover is filed under one performer only, so it can't identify the one credited
    links = table.xpath(f'{HEADING}/a/@href | .//div[starts-with(@id, "player__")]/@id')
    if match := next((m for link in links if (m := ARTIST_LINK.search(link))), None):
        return match[1].upper()
    return None


def to_performer(
    table: html.HtmlElement, artist_id: str | None
) -> ScrapedPerformer | None:
    if not (name := text(table, f"{HEADING}/a[2]")):
        return None
    performer: ScrapedPerformer = {"name": name.replace("_", " ")}
    if artist_id := artist_id_of(table) or artist_id:
        performer["urls"] = [f"{BASE}?page=artist_bio&artist_id={artist_id}"]
    return performer


def to_scene(
    entries: list[html.HtmlElement], artist_id: str | None = None
) -> ScrapedScene:
    """
    Builds a scene from its entries: one per credited performer, all sharing a scene ID

    artist_id is the performer of a player page, whose heading does not link them
    """
    table = entries[0]
    scene: ScrapedScene = {"studio": {"name": "I Feel Myself"}}

    if title := text(table, f"{HEADING}/a[1]"):
        scene["title"] = utf8_as_cp1252(title)
    if date := text(
        table, './/*[@class="blog-title-right" or @class="entryDatestamp"]'
    ):
        scene["date"] = time.strftime("%Y-%m-%d", time.strptime(date, "%d %b %Y"))
    if details := blurb(table):
        scene["details"] = details
    if tags := table.xpath('.//span[@class="tags-list-item-tag"]/text()'):
        scene["tags"] = [{"name": tag} for tag in tags]

    if cover := covers(table):
        scene["image"] = cover[0]

    if (media_id := table.get("data-scene-id")) and (
        artist_id := artist_id or artist_id_of(table)
    ):
        scene["urls"] = [player_url(media_id, artist_id)]

    performers = [
        performer for entry in entries if (performer := to_performer(entry, artist_id))
    ]
    if performers := list({p["name"]: p for p in performers}.values()):
        scene["performers"] = performers

    return scene


def player_url(media_id: str, artist_id: str) -> str:
    return f"{BASE}?page=flash_player&out=bkg&media_id={media_id}&artist_id={artist_id}"


def search(
    keyword: str, match: Callable[[html.HtmlElement], bool], pages: int
) -> list[html.HtmlElement]:
    "All matching entries on the first results page that has any"
    for offset in range(0, pages * 10, 10):
        page = fetch(
            BASE, page="quick_search", view_by="news", keyword=keyword, offset=offset
        )
        if page is None or not (tables := page.xpath(SCENE)):
            return []
        if found := [table for table in tables if match(table)]:
            return found
    return []


def is_scene(media_id: str) -> Callable[[html.HtmlElement], bool]:
    return lambda table: (
        table.get("data-scene-id") == media_id
        and not table.xpath('.//img[@class="blog-photo-preview"]')
    )


def entries_by_title(media_id: str, title: str | None) -> list[html.HtmlElement]:
    "Search lists a scene once per performer; an artist search only shows their own"
    return search(title, is_scene(media_id), 1) if title else []


def player_ids(url: str) -> tuple[str, str] | None:
    if ids := COVER.search(url):
        return ids[1], ids[2].upper()
    query = parse_qs(urlparse(url).query)
    if (media_id := query.get("media_id")) and (artist_id := query.get("artist_id")):
        return media_id[0], artist_id[0].upper()
    return None


def scene_from_url(url: str) -> ScrapedScene | None:
    if not (ids := player_ids(url)):
        log.error(f"No media_id and artist_id in {url}")
        return None
    media_id, artist_id = ids
    if COVER.search(url):
        url = player_url(media_id, artist_id)

    page = fetch(url)
    player = next(iter(page.xpath(SCENE)), None) if page is not None else None
    title = text(player, f"{HEADING}/a[1]") if player is not None else None

    # Player pages credit one performer, and older ones have no blurb or cover
    if entries := entries_by_title(media_id, title):
        return to_scene(entries, artist_id)
    if player is not None and player.xpath(BLURB):
        return to_scene([player], artist_id)
    if entries := search(artist_id, is_scene(media_id), SEARCH_PAGES):
        return to_scene(entries, artist_id)
    if player is not None:
        log.warning(f"Scene {media_id} not found in search, details and cover missing")
        return to_scene([player], artist_id)
    log.error(f"No scene found at {url}")
    return None


def scene_from_file_id(artist_id: str, index: str) -> ScrapedScene | None:
    cover = re.compile(rf"/{artist_id}-{index}[a-z]*\.jpg$", re.IGNORECASE)

    def has_cover(table: html.HtmlElement) -> bool:
        return any(
            cover.search(src) for src in table.xpath(".//img/@src | .//video/@poster")
        )

    if found := search(artist_id, has_cover, SEARCH_PAGES):
        media_id = found[0].get("data-scene-id") or ""
        title = text(found[0], f"{HEADING}/a[1]")
        return to_scene(entries_by_title(media_id, title) or found[:1])
    log.error(f"No scene with cover {artist_id}-{index} among {artist_id}'s videos")
    return None


def scene_from_fragment(args: dict[str, Any]) -> ScrapedScene | None:
    urls = [args.get("url"), *(args.get("urls") or [])]
    if url := next(
        (u for u in urls if u and "ifeelmyself.com" in u and player_ids(u)), None
    ):
        return scene_from_url(url)

    names = [Path(f["path"]).name for f in args.get("files") or []] + [
        args.get("title") or ""
    ]
    if match := next((m for name in names if (m := FILE_ID.search(name))), None):
        artist_id, index = match.groups()
        log.debug(f"Looking for video {index} by {artist_id}")
        return scene_from_file_id(artist_id.lower(), index)

    log.error(f"No IFM artist ID in {names}; expected a filename like f16642-15_hd.mp4")
    return None


if __name__ == "__main__":
    op, args = scraper_args()
    match op, args:
        case "scene-by-url", {"url": url}:
            result = scene_from_url(url)
        case "scene-by-fragment" | "scene-by-query-fragment", args:
            result = scene_from_fragment(args)
        case _:
            log.error(f"Operation: {op}, arguments: {json.dumps(args)}")
            sys.exit(1)

    print(json.dumps(result))
