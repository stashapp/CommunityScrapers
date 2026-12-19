import html
import json
import re
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, cast
from zoneinfo import ZoneInfo

from py_common import log
from py_common.deps import ensure_requirements
from py_common.types import (
    Ethnicity,
    EyeColor,
    HairColor,
    ScrapedGallery,
    ScrapedPerformer,
    ScrapedScene,
    ScrapedStudio,
    ScrapedTag,
)
from py_common.util import dig, is_own_url, scraper_args

ensure_requirements("requests", "tzdata")
import requests

# Release dates and birthdays are stored as Pacific midnight
SITE_TIMEZONE = ZoneInfo("America/Los_Angeles")

STUDIOS = {
    "arporn.com": "AR Porn",
    "blowvr.com": "Blow VR",
    "vrbangers.com": "VR Bangers",
    "vrbgay.com": "VRB Gay",
    "vrbtrans.com": "VRB Trans",
    "vrconk.com": "VR Conk",
}

# Ids from the sites' own socialItems settings
SOCIAL_URLS = {
    1: "https://twitter.com/{}",
    2: "https://www.facebook.com/{}",
    3: "https://instagram.com/{}",
}

# Official filenames: {studio}_{title}_{res}_{vrtype}.{ext}, res is oculus or \dk
FILENAME = re.compile(
    r"(?i)^(vrbangers|vrbgay|vrbtrans|vrconk)_(.+?)_(?:oculus|\dk)_.+$"
)


def parse_url(url: str) -> tuple[str, str, str] | None:
    "Host, page type and slug of a site URL"
    if match := re.search(
        r"(?:^|[/.])("
        + "|".join(map(re.escape, STUDIOS))
        + r")/(video|model)/([^/?#]+)",
        url,
    ):
        return match.group(1), match.group(2), match.group(3)
    return None


def fetch(host: str, kind: str, slug: str) -> dict[str, Any] | None:
    api_url = f"https://content.{host}/api/content/v1/{kind}/{slug}"
    try:
        res = requests.get(api_url, timeout=30)
    except requests.RequestException as e:
        log.error(f"Failed to fetch {api_url}: {e}")
        return None
    if res.status_code != 200:
        log.error(f"HTTP {res.status_code} for {api_url}")
        return None
    return dig(res.json(), "data", "item")


def html_to_text(markup: str) -> str:
    "What the browser renders: source whitespace collapses, <br> and paragraphs break"
    text = re.sub(r"[ \t\r\n]+", " ", markup)
    text = re.sub(r"(?i)<br\s*/?>", "\n", text)
    text = re.sub(r"(?i)</?(?:p|div|h[1-6]|ul|ol|li)\b[^>]*>", "\n\n", text)
    text = html.unescape(re.sub(r"<[^>]+>", "", text))
    text = re.sub(r" *\n *", "\n", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def to_date(timestamp: int | str | None) -> str | None:
    if not timestamp:
        return None
    return datetime.fromtimestamp(int(timestamp), SITE_TIMEZONE).date().isoformat()


def to_studio(host: str) -> ScrapedStudio:
    return {"name": STUDIOS[host], "urls": [f"https://{host}"]}


def image_url(host: str, item: dict[str, Any], *keys: str) -> str | None:
    if permalink := next(
        (p for key in keys if (p := dig(item, key, "permalink"))), None
    ):
        return f"https://content.{host}{permalink}"
    return None


def to_scraped_gallery(host: str, video: dict[str, Any]) -> ScrapedGallery:
    gallery: ScrapedGallery = {
        "title": video["title"].strip(),
        "urls": [f"https://{host}/video/{video['slug']}/"],
        "studio": to_studio(host),
    }
    if date := to_date(video.get("publishedAt")):
        gallery["date"] = date
    if details := html_to_text(video.get("description") or ""):
        gallery["details"] = details
    if tags := [
        ScrapedTag(name=c["name"].strip()) for c in video.get("categories") or []
    ]:
        gallery["tags"] = tags
    if performers := [
        ScrapedPerformer(
            name=m["title"].strip(), urls=[f"https://{host}/model/{m['slug']}/"]
        )
        for m in video.get("models") or []
    ]:
        gallery["performers"] = performers
    return gallery


def to_scraped_scene(host: str, video: dict[str, Any]) -> ScrapedScene:
    scene: ScrapedScene = {
        "title": video["title"].strip(),
        "urls": [f"https://{host}/video/{video['slug']}/"],
        "studio": to_studio(host),
    }
    if date := to_date(video.get("publishedAt")):
        scene["date"] = date
    if details := html_to_text(video.get("description") or ""):
        scene["details"] = details
    if image := image_url(host, video, "heroImg", "poster"):
        scene["image"] = image
    if duration := dig(video, "videoSettings", "duration"):
        scene["duration"] = int(duration)
    if tags := [
        ScrapedTag(name=c["name"].strip()) for c in video.get("categories") or []
    ]:
        scene["tags"] = tags
    if performers := [
        ScrapedPerformer(
            name=m["title"].strip(), urls=[f"https://{host}/model/{m['slug']}/"]
        )
        for m in video.get("models") or []
    ]:
        scene["performers"] = performers
    return scene


def metric(value: str, unit: str) -> str | None:
    "'5'8\" (or 172 cm)' and a bare '170' are both given, imperial values always carry the metric one"
    if match := re.search(rf"(\d+(?:\.\d+)?)\s*{unit}\b", value):
        return match.group(1)
    if re.fullmatch(r"\d+(?:\.\d+)?", value.strip()):
        return value.strip()
    return None


def to_scraped_performer(host: str, model: dict[str, Any]) -> ScrapedPerformer:
    performer: ScrapedPerformer = {
        "name": model["title"].strip(),
        "urls": [f"https://{host}/model/{model['slug']}/"]
        + [
            SOCIAL_URLS[social["id"]].format(handle)
            for social in model.get("socialItems") or []
            if social.get("id") in SOCIAL_URLS
            and (handle := (social.get("value") or "").strip().lstrip("@"))
        ],
    }
    info = {
        field["label"]: value
        for field in model.get("modelInformation") or []
        if (value := str(field.get("value") or "").strip())
    }
    if (birthday := info.get("Birthday", "")).isdigit() and (
        birthdate := to_date(birthday)
    ):
        performer["birthdate"] = birthdate
    if height := metric(info.get("Height", ""), "cm"):
        performer["height"] = height
    if weight := metric(info.get("Weight", ""), "kg"):
        performer["weight"] = weight
    if measurements := info.get("Measurements"):
        performer["measurements"] = measurements
    if tattoos := info.get("Tattoos"):
        performer["tattoos"] = tattoos
    if piercings := info.get("Piercings"):
        performer["piercings"] = piercings
    if country := info.get("Country of origin"):
        performer["country"] = country
    if ethnicity := info.get("Ethnicity"):
        performer["ethnicity"] = cast(Ethnicity, ethnicity)
    if eye_color := info.get("Eye Color"):
        performer["eye_color"] = cast(EyeColor, eye_color)
    if hair_color := info.get("Hair Color"):
        performer["hair_color"] = cast(HairColor, hair_color)
    if aliases := info.get("Aka"):
        performer["aliases"] = aliases
    if image := image_url(host, model, "featuredImage", "faceImage"):
        performer["images"] = [image]
    if details := html_to_text(model.get("description") or ""):
        performer["details"] = details
    if tags := [ScrapedTag(name=t["label"].strip()) for t in model.get("tags") or []]:
        performer["tags"] = tags
    return performer


def from_url(url: str, kind: str) -> tuple[str, dict[str, Any]] | None:
    if not (parsed := parse_url(url)) or parsed[1] != kind:
        log.error(f"Not a {kind} URL: {url}")
        return None
    host, _, slug = parsed
    if not (item := fetch(host, "videos" if kind == "video" else "models", slug)):
        return None
    return host, item


def scene_from_url(url: str) -> ScrapedScene | None:
    if found := from_url(url, "video"):
        return to_scraped_scene(*found)
    return None


def gallery_from_url(url: str) -> ScrapedGallery | None:
    if found := from_url(url, "video"):
        return to_scraped_gallery(*found)
    return None


def performer_from_url(url: str) -> ScrapedPerformer | None:
    if found := from_url(url, "model"):
        return to_scraped_performer(*found)
    return None


def url_from_fragment(fragment: dict[str, Any]) -> str | None:
    "An own URL, or one built from an official filename"
    if url := next(
        (u for u in fragment.get("urls") or [] if is_own_url(u) and "/video/" in u),
        None,
    ):
        return url
    names = [Path(f["path"]).name for f in fragment.get("files") or [] if f.get("path")]
    for name in names + [fragment.get("title") or ""]:
        if match := FILENAME.match(name):
            return f"https://{match.group(1).lower()}.com/video/{match.group(2).replace('_', '-')}/"
    return None


if __name__ == "__main__":
    op, args = scraper_args()
    result = None
    match op, args:
        case "scene-by-url", {"url": url} if url:
            result = scene_from_url(url)
        case "scene-by-fragment", fragment:
            if url := url_from_fragment(fragment):
                result = scene_from_url(url)
            else:
                log.error("No own URL or official filename in the fragment")
        case "gallery-by-url", {"url": url} if url:
            result = gallery_from_url(url)
        case "performer-by-url", {"url": url} if url:
            result = performer_from_url(url)
        case _:
            log.error(f"Operation: {op}, arguments: {json.dumps(args)}")
            sys.exit(1)

    print(json.dumps(result))
