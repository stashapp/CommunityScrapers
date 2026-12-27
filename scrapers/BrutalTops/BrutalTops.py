import base64
import io
import json
import re
import sys
from email.utils import parsedate_to_datetime
from urllib.parse import urljoin

from py_common import log
from py_common.deps import ensure_requirements
from py_common.types import ScrapedScene
from py_common.util import scraper_args

ensure_requirements("lxml", "PIL:pillow", "requests")
import requests
from lxml import html
from PIL import Image


def clean(text: str) -> str:
    return re.sub(r"\s+", " ", text.replace("\xa0", " ")).strip()


def get(url: str) -> requests.Response:
    response = requests.get(url, timeout=30)
    response.raise_for_status()
    return response


def upload_date(image_urls: list[str]) -> str | None:
    """
    The pages show no release date: the Last-Modified header of the cover and
    first gallery image is the closest thing available (the site updates weekly,
    mostly on Thursdays). Re-uploaded covers only move the date later, so the
    earliest one wins
    """
    dates = []
    for image_url in image_urls:
        try:
            response = requests.head(image_url, timeout=30, allow_redirects=True)
            response.raise_for_status()
            if modified := response.headers.get("Last-Modified"):
                dates.append(parsedate_to_datetime(modified))
        except (requests.RequestException, ValueError, TypeError) as e:
            log.warning(f"Could not get a date from {image_url}: {e}")
    return min(dates).strftime("%Y-%m-%d") if dates else None


def stitch_cover(strip_urls: list[str]) -> str | None:
    """
    The site's cover is several 1200x400 strips stacked on top of each other:
    download them and join them into one image
    """
    try:
        strips = [
            Image.open(io.BytesIO(get(u).content)).convert("RGB") for u in strip_urls
        ]
        width = max(s.width for s in strips)
        cover = Image.new("RGB", (width, sum(s.height for s in strips)))
        y = 0
        for strip in strips:
            cover.paste(strip, (0, y))
            y += strip.height
        buffer = io.BytesIO()
        cover.save(buffer, "JPEG", quality=92)
        return "data:image/jpeg;base64," + base64.b64encode(buffer.getvalue()).decode()
    except (requests.RequestException, OSError, ValueError) as e:
        log.warning(f"Could not stitch the cover image: {e}")
        return None


def scene_from_url(url: str) -> ScrapedScene:
    tree = html.fromstring(get(url).content)

    page_title = clean(" ".join(tree.xpath("//title/text()")))
    session = m.group(1) if (m := re.search(r"Session\s+(\d+)", page_title)) else None

    info = tree.xpath('//td[contains(@class, "updateTxt")]')
    info = info[0] if info else None

    scene: ScrapedScene = {
        "urls": [f"http://www.brutaltops.com/fhg{session}.php" if session else url],
        "studio": {"name": "Brutal Tops", "parent": {"name": "CMNM.net"}},
    }

    title = ""
    if info is not None:
        texts = [t for t in info.xpath(".//text()") if t.strip()]
        title = clean(texts[0]).strip('"') if texts else ""
    if session:
        scene["code"] = session
    if title or session:
        scene["title"] = title or f"Session {session}"

    if info is not None:
        paragraphs = [
            clean(t)
            for t in info.xpath(
                './/span[contains(@style, "text-align: justify")]//text()'
            )
        ]
        if details := "\n\n".join(p for p in paragraphs if p):
            scene["details"] = details

        tags = clean(
            " : ".join(
                info.xpath(
                    './/span[contains(@style, "#F00")]//text()[normalize-space()]'
                )
            )
        )
        if tag_names := [t.strip() for t in tags.split(":") if t.strip()]:
            scene["tags"] = [{"name": t} for t in tag_names]

    tops = tree.xpath(
        '//td[contains(@class, "titleTxt")][span[contains(., "TOP")]]/span[last()]/text()'
    )
    if tops:
        names = re.sub(r"^\s*TOPS?:\s*", "", clean(tops[-1]), flags=re.IGNORECASE)
        scene["performers"] = [
            {"name": n.strip()}
            for n in re.split(r"\s+(?:&|and)\s+", names, flags=re.IGNORECASE)
            if n.strip()
        ]

    strips = [
        urljoin(url, src)
        for src in tree.xpath('//img[@width="1200" and @height="400"]/@src')
        if re.search(r"session\d+/\w+\.jpg$", src)
    ]
    full = tree.xpath('(//a[contains(@href, "/fullsize/")]/@href)[1]')
    if strips and (cover := stitch_cover(strips)):
        scene["image"] = cover
    elif full:
        scene["image"] = urljoin(url, full[0])
    elif strips:
        scene["image"] = strips[0]

    date_sources = [urljoin(url, u) for u in (strips[:1] + full[:1])]
    if date := upload_date(date_sources):
        scene["date"] = date

    return scene


if __name__ == "__main__":
    op, args = scraper_args()
    match op, args:
        case "scene-by-url", {"url": url} if url:
            result = scene_from_url(url)
        case _:
            log.error(f"Not implemented: {op}")
            sys.exit(1)
    print(json.dumps(result))
