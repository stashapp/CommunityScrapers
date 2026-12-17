import html
import json
import re
import sys
from typing import Any
from urllib.parse import quote_plus

from py_common import log
from py_common.deps import ensure_requirements
from py_common.types import (
    ScrapedGallery,
    ScrapedPerformer,
    ScrapedScene,
    ScrapedStudio,
    ScrapedTag,
)
from py_common.util import dig, find_country, scraper_args

ensure_requirements("requests")
import requests  # noqa: E402

"""
"home" seems to be a free-field text box with multiple formats, with and without commas

Formats found so far:
- "City Country"
  - https://www.playboyplus.com/en/model/view/-/122006
  - https://www.playboyplus.com/en/model/view/-/121668
- "City, Country"
  - https://www.playboyplus.com/en/model/view/-/122477
- "Country"
  - https://www.playboyplus.com/en/model/view/-/122230
  - https://www.playboyplus.com/en/model/view/-/122337

and even US is inconsistent, with state sometimes being shortened, USA/ United States
"Los Angeles CA United States" https://www.playboyplus.com/en/model/view/-/118857
"Los Angeles California USA" https://www.playboyplus.com/en/model/view/-/120984
"Ashland KY USA" https://www.playboyplus.com/en/model/view/-/118164
"""


def __raw_photoset_from_api(set_id: str, headers) -> dict[str, Any] | None:
    app_id = headers["X-Algolia-Application-Id"]
    api_URL = f"https://{app_id.lower()}-dsn.algolia.net/1/indexes/all_photosets/query"
    payload = {"params": f"query=&hitsPerPage=10&facetFilters=set_id:{set_id}"}
    log.debug(f"Asking the API... {api_URL}")
    res = requests.post(api_URL, headers=headers, json=payload).json()
    if not (_set := dig(res, "hits", 0)):
        log.warning(f"Unable to fetch photoset with ID {set_id}")
        return

    return _set


def __raw_clip_from_api(clip_id: str, headers) -> dict[str, Any] | None:
    app_id = headers["X-Algolia-Application-Id"]
    api_URL = f"https://{app_id.lower()}-dsn.algolia.net/1/indexes/all_scenes/query"
    payload = {"params": f"query=&hitsPerPage=10&facetFilters=clip_id:{clip_id}"}
    log.debug(f"Asking the API... {api_URL}")
    res = requests.post(api_URL, headers=headers, json=payload).json()
    if not (clip := dig(res, "hits", 0)):
        log.warning(f"Unable to fetch clip with ID {clip_id}")
        return

    return clip


def __raw_performer_from_api(actor_id: str, headers) -> dict[str, Any] | None:
    app_id = headers["X-Algolia-Application-Id"]
    api_URL = f"https://{app_id.lower()}-dsn.algolia.net/1/indexes/all_actors/query"
    payload = {
        "params": f"query=&hitsPerPage=10&page=0&facetFilters=actor_id:{actor_id}"
    }
    log.debug(f"Asking the API... {api_URL}")
    res = requests.post(api_URL, headers=headers, json=payload).json()
    if not (actor := dig(res, "hits", 0)):
        log.warning(f"Unable to fetch actor with ID {actor_id}")
        return

    return actor


def _create_headers() -> dict[str, str]:
    r = requests.get(
        "https://www.playboyplus.com",
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:140.0) Gecko/20100101 Firefox/140.0",
            "Referer": "https://www.playboyplus.com",
            "Origin": "https://www.playboyplus.com",
        },
    )
    if (script_tag := re.search(r"window.env\s+=\s(.+);", r.text, re.MULTILINE)) and (
        page_json := json.loads(script_tag.group(1))
    ):
        app_id = dig(page_json, "api", "algolia", "applicationID")
        api_key = dig(page_json, "api", "algolia", "apiKey")
    else:
        log.error(
            "Failed to get Algolia key from playboyplus.com, scraper needs updating"
        )
        return {}

    return {
        "X-Algolia-Application-Id": app_id,
        "X-Algolia-API-Key": api_key,
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:140.0) Gecko/20100101 Firefox/140.0",
        "Referer": "https://www.playboyplus.com",
        "Origin": "https://www.playboyplus.com",
    }


def clean_description(text: str) -> str:
    """Strip HTML tags and unescape entities from description fields.
    The PB+ API sometimes returns raw HTML (e.g. <p>...<br></p>),
    and sometimes plain text. This handles both cases safely.
    """
    if not text:
        return text
    # Replace <br> variants with a newline before stripping other tags
    text = re.sub(r"<\s*br\s*/?\s*>", "\n", text, flags=re.IGNORECASE)
    # Strip all remaining HTML tags
    text = re.sub(r"<[^>]+>", "", text)
    # Unescape HTML entities (e.g. &amp; -> &)
    text = html.unescape(text)
    return text.strip()


def markdown_to_text(markdown: str) -> str:
    # The article markdown only ever uses h2 subheads, single-line blockquotes,
    # *italics* and backslash escapes; a single newline is rendered as <br>
    text = re.sub(r"(?m)^(?:##|>) ", "", markdown)
    text = re.sub(r"(?<!\\)\*(.+?)(?<!\\)\*", r"\1", text)
    text = re.sub(r"\\(.)", r"\1", text)
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def photoset_title(photoset: dict[str, Any]) -> str:
    # Sets restyled as editorial "sittings" show this heading as their title
    # instead of the model name kept in the legacy title field
    return (
        dig(photoset, "sitting", "EditorialFeatureOpen", "heading") or photoset["title"]
    ).strip()


def photoset_details(photoset: dict[str, Any]) -> str | None:
    # The update page renders the sitting article, which supersedes the legacy
    # description and is the only text on newer sets
    if sections := dig(photoset, "sitting", "EditorialSitting", "sections"):
        return "\n\n".join(
            text
            for s in sections
            if (text := markdown_to_text(s.get("markdown") or ""))
        )
    if description := dig(photoset, "description"):
        return clean_description(description)
    return None


def to_scraped_tag(res: dict[str, Any]) -> ScrapedTag:
    return {
        "name": res["name"],
    }


def to_scraped_studio(res: dict[str, Any]) -> ScrapedStudio:
    # Sets without a video have an empty studio_name, and their sitename can
    # be a subscriber tier (Playboyplus-vip) that postdates the content
    return {"name": res.get("studio_name", "").strip() or "Playboy Plus"}


def update_urls(photoset: dict[str, Any]) -> list[str]:
    # Members following the public URL get sent to the members homepage
    path = f"en/update/{photoset['url_title']}/{photoset['set_id']}"
    return [
        f"https://www.playboyplus.com/{path}",
        f"https://members.playboyplus.com/{path}",
    ]


def director_names(res: dict[str, Any]) -> str:
    return ", ".join(
        name for d in dig(res, "directors", default=[]) if (name := d["name"])
    )


def to_scraped_performer(res: dict[str, Any]) -> ScrapedPerformer:
    performer: ScrapedPerformer = {
        "name": res["name"],
        "gender": res["gender"],
    }

    if (actor_id := dig(res, "actor_id")) and (url_name := dig(res, "url_name")):
        performer["urls"] = [
            f"https://www.playboyplus.com/en/model/view/{url_name}/{actor_id}",
            f"https://members.playboyplus.com/en/model/view/{url_name}/{actor_id}",
        ]

    if details := dig(res, "description"):
        performer["details"] = clean_description(details)

    # PB+ uses /media/ as the CDN path prefix, not /actors/ like other Gamma sites.
    # multicontent_data.nsfw is the primary image source despite pictures also existing,
    # because pictures can contain broken legacy URLs (e.g. 119840/119840_500x750.jpg)
    # while multicontent_data consistently points to the current CDN-hosted hero images.
    # modelHeroMobile (1000x1600 portrait) is the correct variant for performer images —
    # modelHero is a wide banner crop (1920x810) not suitable as a performer thumbnail.
    # Fallback to pictures only if multicontent_data is absent.
    if nsfw := dig(res, "multicontent_data", "nsfw"):
        if img := next(
            (e["file"] for e in nsfw if e.get("name") == "modelHeroMobile"), None
        ):
            performer["images"] = [f"https://transform.gammacdn.com/media/{img}"]
    elif (pictures := dig(res, "pictures")) and (
        main_pic := list(pictures.values())[-1]
    ):
        performer["images"] = [f"https://transform.gammacdn.com/media{main_pic}"]

    if eye_color := dig(res, "attributes", "eye_color"):
        performer["eye_color"] = eye_color

    if hair_color := dig(res, "attributes", "hair_color"):
        performer["hair_color"] = "Brunette" if hair_color == "Brown" else hair_color

    if height := dig(res, "attributes", "height"):
        performer["height"] = height

    if (weight := dig(res, "attributes", "weight")) and (weight := float(weight)):
        # Weight is in lbs
        performer["weight"] = str(round(float(weight) * 0.453))

    # Unknown parts are filled in as "N/A", anywhere in the text
    if (home := dig(res, "attributes", "home")) and (
        country := find_country(re.sub(r"(?i)\bn/a\b", "", home))
    ):
        performer["country"] = country

    return performer


def to_scraped_gallery(res: dict[str, Any]) -> ScrapedGallery:
    gallery: ScrapedGallery = {
        "title": photoset_title(res),
        "code": str(res["set_id"]),
        "urls": update_urls(res),
        "date": res["date_online"],
        "studio": to_scraped_studio(res),
    }
    if details := photoset_details(res):
        gallery["details"] = details

    if performers := dig(res, "actors"):
        gallery["performers"] = [to_scraped_performer(p) for p in performers]

    if tags := dig(res, "categories"):
        gallery["tags"] = [to_scraped_tag(t) for t in tags]

    if photographer := director_names(res):
        gallery["photographer"] = photographer

    return gallery


def to_scraped_scene(res: dict[str, Any]) -> ScrapedScene:
    scene: ScrapedScene = {
        "title": res["title"].strip(),
        "date": res["release_date"],
        "studio": to_scraped_studio(res),
    }
    if (length := res.get("length")) and length >= 10:
        scene["duration"] = length
    if description := dig(res, "description"):
        scene["details"] = clean_description(description)

    if performers := dig(res, "actors"):
        scene["performers"] = [to_scraped_performer(p) for p in performers]

    if tags := dig(res, "categories"):
        scene["tags"] = [to_scraped_tag(t) for t in tags]

    if director := director_names(res):
        scene["director"] = director

    return scene


def scene_from_url(url: str) -> ScrapedScene | None:
    # All of their public URLs are for photosets so we need to scrape that
    # first in order to get access to the clip_id we need to scrape the scene
    if not (match := re.search(r"/(\d+)$", url)):
        log.error(
            "Can't get the ID of the Scene. "
            "Are you sure that URL is from a site that uses Algolia?"
        )
        return None
    set_id = match.group(1)

    log.debug(f"Scraping set ID {set_id}")

    if not (api_headers := _create_headers()):
        return None

    if not (photoset := __raw_photoset_from_api(set_id, api_headers)):
        return

    if not (clip_id := dig(photoset, "clip_id")):
        log.error("Unable to scrape: this photoset has no associated video")
        return

    if not (clip := __raw_clip_from_api(clip_id, api_headers)):
        return

    scene = to_scraped_scene(clip)
    scene["title"] = photoset_title(photoset)
    scene["code"] = set_id
    scene["urls"] = update_urls(photoset)

    # Image workaround: the scene image covers in the API aren't actually shown
    # on their site so we fall back to using the hero image from the photoset
    if image := dig(photoset, "multicontent_data", "nsfw", 0, "file"):  # type: ignore
        scene["image"] = f"https://transform.gammacdn.com/media/{image}"

    # The update page shows the photoset's text; the clip's description is a
    # separately edited copy (different quotes, sometimes different text)
    if details := photoset_details(photoset):
        scene["details"] = details

    return scene


def gallery_from_url(url: str) -> ScrapedGallery | None:
    if not (match := re.search(r"/(\d+)$", url)):
        log.error(
            "Can't get the ID of the gallery. "
            "Are you sure that URL is from a site that uses Algolia?"
        )
        return None
    set_id = match.group(1)

    log.debug(f"Scraping set ID {set_id}")

    if not (api_headers := _create_headers()):
        return None

    if not (photoset := __raw_photoset_from_api(set_id, api_headers)):
        return

    return to_scraped_gallery(photoset)


def performer_from_url(url: str) -> ScrapedPerformer | None:
    if not (match := re.search(r"/(\d+)$", url)):
        log.error(
            "Can't get the ID of the performer. "
            "Are you sure that URL is from a site that uses Algolia?"
        )
        return None
    actor_id = match.group(1)

    log.debug(f"Performer ID: {actor_id}")

    if not (api_headers := _create_headers()):
        return None
    if not (actor := __raw_performer_from_api(actor_id, api_headers)):
        return

    return to_scraped_performer(actor)


def performer_search(query: str) -> list[ScrapedPerformer]:
    if not (api_headers := _create_headers()):
        return []
    app_id = api_headers["X-Algolia-Application-Id"]
    api_URL = f"https://{app_id.lower()}-dsn.algolia.net/1/indexes/all_actors/query"
    payload = {"params": f"query={quote_plus(query)}&hitsPerPage=20"}
    log.debug(f"Searching performers for '{query}'... {api_URL}")
    res = requests.post(api_URL, headers=api_headers, json=payload).json()
    hits = res.get("hits") or []
    if not hits:
        log.warning(f"No performers found for query: {query}")
        return []
    return [to_scraped_performer(hit) for hit in hits]


def main_scraper():
    """
    Takes arguments from stdin or from the command line and dumps output as JSON to stdout
    """
    op, args = scraper_args()
    result = None
    match op, args:
        case "gallery-by-url" | "gallery-by-fragment", {"url": url} if url:
            result = gallery_from_url(url)
        case "scene-by-url", {"url": url} if url:
            result = scene_from_url(url)
        case "performer-by-url", {"url": url}:
            result = performer_from_url(url)
        case "performer-by-name", {"name": name} if name:
            result = performer_search(name)
        case _:
            log.error(f"Operation: {op}, arguments: {json.dumps(args)}")
            sys.exit(1)
    print(json.dumps(result))


if __name__ == "__main__":
    main_scraper()
