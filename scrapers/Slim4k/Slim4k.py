import json
import re
import sys
from datetime import datetime
from xml.etree import ElementTree

from py_common import log
from py_common.deps import ensure_requirements
from py_common.proxy import StashRequests
from py_common.types import ScrapedPerformer, ScrapedScene, ScrapedTag
from py_common.util import scraper_args

ensure_requirements("lxml")
from lxml import html  # noqa: E402

requests = StashRequests()


def fetch(url: str) -> bytes | None:
    try:
        response = requests.get(url, timeout=10)
        response.raise_for_status()
    # py_common.proxy raises a bare Exception once every backend has failed
    except Exception as e:  # noqa: BLE001
        log.debug(f"Failed to fetch {url}: {e}")
        return None
    return response.content


def info_links(tree: html.HtmlElement, label: str) -> list[html.HtmlElement]:
    return tree.xpath(
        f"//div[@class='item'][starts-with(normalize-space(text()), '{label}:')]/a"
    )


def performers(tree: html.HtmlElement) -> list[ScrapedPerformer]:
    return [
        {"name": name, "urls": [link.get("href")]}
        for link in info_links(tree, "Models")
        if (name := link.text_content().strip())
    ]


def tags(tree: html.HtmlElement) -> list[ScrapedTag]:
    return [
        {"name": name}
        for label in ("Categories", "Tags")
        for link in info_links(tree, label)
        if (name := link.text_content().strip())
    ]


def duration(tree: html.HtmlElement) -> int | None:
    value = tree.xpath(
        "string(//span[starts-with(normalize-space(text()), 'Duration:')]/em)"
    ).strip()
    if not re.fullmatch(r"\d+(:\d+){1,2}", value):
        return None
    seconds = 0
    for part in value.split(":"):
        seconds = seconds * 60 + int(part)
    return seconds


def feeds(tree: html.HtmlElement) -> list[str]:
    "RSS feeds that may list the scene: its models, or else a few of its tags"
    models, tagged = (
        [
            href.replace(f"/{section}/", f"/rss/{section}/")
            for link in info_links(tree, label)
            if f"/{section}/" in (href := link.get("href") or "")
        ]
        for label, section in (("Models", "models"), ("Tags", "tags"))
    )
    # Tag feeds are a long shot, the last ones listed tend to be the least common
    return models or tagged[-3:][::-1]


def feed_date(feed: str, video_id: str) -> str | None:
    if (content := fetch(feed)) is None:
        return None
    try:
        channel = ElementTree.fromstring(content)
    except ElementTree.ParseError as e:
        log.debug(f"{feed} is not a feed: {e}")
        return None
    published = next(
        (
            item.findtext("pubDate") or ""
            for item in channel.iter("item")
            if f"/videos/{video_id}/" in (item.findtext("link") or "")
        ),
        "",
    )
    # Fri 11 Sep 2026 07:57:27 +0200
    if not (day := re.search(r"\d{1,2} \w{3} \d{4}", published)):
        return None
    try:
        return datetime.strptime(day.group(), "%d %b %Y").strftime("%Y-%m-%d")
    except ValueError:
        log.warning(f"Unexpected date '{published.strip()}' in {feed}")
        return None


def release_date(tree: html.HtmlElement, video_id: str) -> str | None:
    # The page only says "3 months ago": exact dates are in the RSS feeds, but
    # each feed only holds its 12 newest scenes so several may need checking
    return next(
        (date for feed in feeds(tree) if (date := feed_date(feed, video_id))), None
    )


def scene_from_url(url: str) -> ScrapedScene | None:
    if (content := fetch(url)) is None:
        log.error(f"Failed to fetch {url}")
        return None
    tree = html.fromstring(content)
    tree.make_links_absolute(base_url=url)
    if not (title := tree.xpath("string(//meta[@property='og:title']/@content)")):
        log.error(f"No scene found at {url}")
        return None

    canonical = tree.xpath("string(//link[@rel='canonical']/@href)") or url
    scene: ScrapedScene = {"title": title.strip(), "urls": [canonical]}
    if details := tree.xpath(
        "string(//div[@class='item'][starts-with(normalize-space(text()), 'Description:')]/em)"
    ).strip():
        scene["details"] = details
    if image := tree.xpath("string(//meta[@property='og:image']/@content)"):
        scene["image"] = image
    if (site := info_links(tree, "Site")) and (
        studio := site[0].text_content().strip()
    ):
        scene["studio"] = {"name": studio}
    if cast := performers(tree):
        scene["performers"] = cast
    if keywords := tags(tree):
        scene["tags"] = keywords
    if seconds := duration(tree):
        scene["duration"] = seconds
    if video_id := re.search(r"/videos/(\d+)/", canonical):
        if date := release_date(tree, video_id.group(1)):
            scene["date"] = date
        else:
            log.warning(f"No feed lists {canonical} any more: no date available")
    return scene


if __name__ == "__main__":
    op, args = scraper_args()
    result = None
    match op, args:
        case "scene-by-url", {"url": url} if url:
            result = scene_from_url(url)
        case _:
            log.error(f"Operation: {op}, arguments: {json.dumps(args)}")
            sys.exit(1)
    print(json.dumps(result))
