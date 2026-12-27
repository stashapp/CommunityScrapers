import html
import json
import re
import sys
from collections.abc import Iterator
from itertools import zip_longest
from pathlib import PurePath
from typing import Any
from urllib.parse import urlencode

from py_common import log
from py_common.deps import ensure_requirements
from py_common.types import (
    ScrapedGallery,
    ScrapedPerformer,
    ScrapedScene,
    ScrapedStudio,
    ScrapedTag,
)
from py_common.util import dig, find_country, is_own_url, lb_to_kg, scraper_args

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


# Both sites share one Algolia app, but each site's key is restricted to its own
# segment, and sets get moved between them:
# old playboyplus.com URLs can point at sets that now only exist on playmuses.com
DOMAINS = ["playboyplus.com", "playmuses.com"]


def domains_for(url: str) -> list[str]:
    return sorted(DOMAINS, key=lambda domain: domain not in url)


def _query(
    index: str, facet: str, value: str, headers: dict[str, str]
) -> dict[str, Any] | None:
    app_id = headers["X-Algolia-Application-Id"]
    api_URL = f"https://{app_id.lower()}-dsn.algolia.net/1/indexes/{index}/query"
    payload = {"params": f"query=&hitsPerPage=10&facetFilters={facet}:{value}"}
    log.debug(f"Asking the API for {facet} {value}... {api_URL}")
    res = requests.post(api_URL, headers=headers, json=payload).json()
    return dig(res, "hits", 0)


def _find(
    index: str, facet: str, value: str, url: str
) -> tuple[dict[str, Any], str, dict[str, str]] | None:
    for domain in domains_for(url):
        if (headers := _create_headers(domain)) and (
            hit := _query(index, facet, value, headers)
        ):
            log.debug(f"Found {facet} {value} on {domain}")
            return hit, domain, headers
    log.warning(f"Unable to find {facet} {value} on {' or '.join(DOMAINS)}")
    return None


def _create_headers(domain: str) -> dict[str, str]:
    origin = f"https://www.{domain}"
    r = requests.get(
        origin,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:140.0) Gecko/20100101 Firefox/140.0",
            "Referer": origin,
            "Origin": origin,
        },
    )
    if (script_tag := re.search(r"window.env\s+=\s(.+);", r.text, re.MULTILINE)) and (
        page_json := json.loads(script_tag.group(1))
    ):
        app_id = dig(page_json, "api", "algolia", "applicationID")
        api_key = dig(page_json, "api", "algolia", "apiKey")
    else:
        log.error(f"Failed to get Algolia key from {domain}, scraper needs updating")
        return {}

    return {
        "X-Algolia-Application-Id": app_id,
        "X-Algolia-API-Key": api_key,
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:140.0) Gecko/20100101 Firefox/140.0",
        "Referer": origin,
        "Origin": origin,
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


def photoset_image(photoset: dict[str, Any]) -> str | None:
    # The scene image covers in the API aren't actually shown on their site
    # so we use the hero image from the photoset instead
    if image := dig(photoset, "multicontent_data", "nsfw", 0, "file"):
        return f"https://transform.gammacdn.com/media/{image}"
    return None


def to_scraped_tag(res: dict[str, Any]) -> ScrapedTag:
    return {
        "name": res["name"],
    }


def to_scraped_studio(res: dict[str, Any]) -> ScrapedStudio:
    # Sets without a video have an empty studio_name, and their sitename can
    # be a subscriber tier (Playboyplus-vip) that postdates the content
    return {"name": res.get("studio_name", "").strip() or "Playboy Plus"}


def site_urls(path: str, domain: str, public: bool) -> list[str]:
    # playboyplus.com only has public pages for sets and models with a sitting
    # (its tour config sets hidePhotosetsWithoutSitting/hideModelsWithoutSitting).
    # playmuses.com redirects every public page to /en/join: re-add its www
    # URLs if it ever opens a public tour
    members = [f"https://members.{domain}/{path}"]
    if public and domain == "playboyplus.com":
        return [f"https://www.{domain}/{path}", *members]
    return members


def has_sitting(res: dict[str, Any]) -> bool:
    return res.get("has_sitting") == 1


def update_urls(photoset: dict[str, Any], domain: str) -> list[str]:
    # Members following the public URL get sent to the members homepage
    path = f"en/update/{photoset['url_title']}/{photoset['set_id']}"
    return site_urls(path, domain, has_sitting(photoset))


def director_names(res: dict[str, Any]) -> str:
    return ", ".join(
        name for d in dig(res, "directors", default=[]) if (name := d["name"])
    )


def to_scraped_performer(
    res: dict[str, Any], domain: str, public: bool | None = None
) -> ScrapedPerformer:
    performer: ScrapedPerformer = {
        "name": res["name"],
        "gender": res["gender"],
    }

    if (actor_id := dig(res, "actor_id")) and (url_name := dig(res, "url_name")):
        path = f"en/model/view/{url_name}/{actor_id}"
        performer["urls"] = site_urls(
            path, domain, has_sitting(res) if public is None else public
        )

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

    if weight := lb_to_kg(dig(res, "attributes", "weight") or ""):
        performer["weight"] = weight

    # Unknown parts are filled in as "N/A", anywhere in the text
    if (home := dig(res, "attributes", "home")) and (
        country := find_country(re.sub(r"(?i)\bn/a\b", "", home))
    ):
        performer["country"] = country

    return performer


def listed_performers(res: dict[str, Any], domain: str) -> list[ScrapedPerformer]:
    # Performers listed on a set don't carry has_sitting, but most have a public page
    return [
        to_scraped_performer(p, domain, public=True)
        for p in dig(res, "actors", default=[])
    ]


def to_scraped_gallery(res: dict[str, Any], domain: str) -> ScrapedGallery:
    gallery: ScrapedGallery = {
        "title": photoset_title(res),
        "code": str(res["set_id"]),
        "urls": update_urls(res, domain),
        "date": res["date_online"],
        "studio": to_scraped_studio(res),
    }
    if details := photoset_details(res):
        gallery["details"] = details

    if performers := listed_performers(res, domain):
        gallery["performers"] = performers

    if tags := dig(res, "categories"):
        gallery["tags"] = [to_scraped_tag(t) for t in tags]

    if photographer := director_names(res):
        gallery["photographer"] = photographer

    return gallery


def to_scraped_scene(res: dict[str, Any], domain: str) -> ScrapedScene:
    scene: ScrapedScene = {
        "title": res["title"].strip(),
        "date": res["release_date"],
        "studio": to_scraped_studio(res),
    }
    if (length := res.get("length")) and length >= 10:
        scene["duration"] = length
    if description := dig(res, "description"):
        scene["details"] = clean_description(description)

    if performers := listed_performers(res, domain):
        scene["performers"] = performers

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

    if not (found := _find("all_photosets", "set_id", set_id, url)):
        return
    return scene_from_photoset(*found)


def scene_from_photoset(
    photoset: dict[str, Any], domain: str, api_headers: dict[str, str]
) -> ScrapedScene | None:
    set_id = str(photoset["set_id"])
    if not (clip_id := dig(photoset, "clip_id")):
        log.error("Unable to scrape: this photoset has no associated video")
        return

    if not (clip := _query("all_scenes", "clip_id", clip_id, api_headers)):
        log.warning(f"Unable to fetch clip with ID {clip_id}")
        return

    scene = to_scraped_scene(clip, domain)
    scene["title"] = photoset_title(photoset)
    scene["code"] = set_id
    scene["urls"] = update_urls(photoset, domain)

    if image := photoset_image(photoset):
        scene["image"] = image

    # The update page shows the photoset's text; the clip's description is a
    # separately edited copy (different quotes, sometimes different text)
    if details := photoset_details(photoset):
        scene["details"] = details

    return scene


def file_stems(fragment: dict[str, Any]) -> list[str]:
    return [
        PurePath(path).stem
        for f in fragment.get("files") or []
        if (path := f.get("path"))
    ]


def normalize(text: str) -> str:
    # Download filenames drop accented letters instead of transliterating them
    return re.sub(r"[^A-Za-z0-9]", "", text).lower()


# <TitleNoSpaces>_s01_<Performer1>[_<Performer2>]_2160p_h264, where only
# the first two performers of the set are named
DOWNLOAD_FILENAME = re.compile(
    r"(?P<title>[A-Za-z0-9]+)_s\d+_(?P<performers>.+)_\d+p_\w+"
)


def photoset_from_filename(
    stem: str,
) -> tuple[dict[str, Any], str, dict[str, str]] | None:
    if not (parts := DOWNLOAD_FILENAME.fullmatch(stem)):
        return None
    title = normalize(parts["title"])
    names = parts["performers"].split("_")
    performers = [normalize(name) for name in names]
    query = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", names[0])
    log.debug(f"Searching for '{title}' with {performers} from filename {stem}")

    candidates = [
        (hit, domain)
        for hit, domain in search_all(
            "all_photosets", query, numericFilters="clip_id>0", hitsPerPage="1000"
        )
        if normalize(hit["title"]) == title
        and [normalize(a["name"]) for a in hit.get("actors", [])[:2]] == performers
    ]
    match candidates:
        case [(photoset, domain)] if headers := _create_headers(domain):
            return photoset, domain, headers
        case []:
            log.warning(f"No set matches the filename {stem}")
        case _:
            ids = ", ".join(str(hit["set_id"]) for hit, _ in candidates)
            log.warning(f"Filename {stem} matches several sets: {ids}")
    return None


def scene_from_fragment(fragment: dict[str, Any]) -> ScrapedScene | None:
    for url in fragment.get("urls") or []:
        if is_own_url(url) and (scene := scene_from_url(url)):
            return scene
    for stem in file_stems(fragment):
        if (found := photoset_from_filename(stem)) and (
            scene := scene_from_photoset(*found)
        ):
            return scene
    log.error("No Playboy Plus or Playmuses URL or download filename in the fragment")
    return None


def gallery_from_url(url: str) -> ScrapedGallery | None:
    if not (match := re.search(r"/(\d+)$", url)):
        log.error(
            "Can't get the ID of the gallery. "
            "Are you sure that URL is from a site that uses Algolia?"
        )
        return None
    set_id = match.group(1)

    log.debug(f"Scraping set ID {set_id}")

    if not (found := _find("all_photosets", "set_id", set_id, url)):
        return
    photoset, domain, _ = found

    return to_scraped_gallery(photoset, domain)


# Photoset zips are named after the set's set_path, which can't be filtered on,
# but it is the first part of the record's objectID
OBJECT_ID_SUFFIXES = {
    "playboyplus.com": ["870-870"],
    "playmuses.com": ["910-909", "909-909"],
}


def photoset_from_set_path(set_path: str) -> tuple[dict[str, Any], str] | None:
    for domain, suffixes in OBJECT_ID_SUFFIXES.items():
        if not (headers := _create_headers(domain)):
            continue
        app_id = headers["X-Algolia-Application-Id"]
        for suffix in suffixes:
            api_URL = f"https://{app_id.lower()}-dsn.algolia.net/1/indexes/all_photosets/{set_path}-{suffix}"
            log.debug(f"Asking the API for set_path {set_path}... {api_URL}")
            if (res := requests.get(api_URL, headers=headers)).ok:
                return res.json(), domain
    log.warning(f"Unable to find set_path {set_path} on {' or '.join(DOMAINS)}")
    return None


def gallery_from_fragment(fragment: dict[str, Any]) -> ScrapedGallery | None:
    for url in fragment.get("urls") or []:
        if is_own_url(url) and (gallery := gallery_from_url(url)):
            return gallery
    for stem in file_stems(fragment):
        if stem.isdigit() and (found := photoset_from_set_path(stem)):
            return to_scraped_gallery(*found)
    log.error("No Playboy Plus or Playmuses URL or zip filename in the fragment")
    return None


def performer_from_url(url: str) -> ScrapedPerformer | None:
    if not (match := re.search(r"/(\d+)$", url)):
        log.error(
            "Can't get the ID of the performer. "
            "Are you sure that URL is from a site that uses Algolia?"
        )
        return None
    actor_id = match.group(1)

    log.debug(f"Performer ID: {actor_id}")

    if not (found := _find("all_actors", "actor_id", actor_id, url)):
        return
    actor, domain, _ = found

    return to_scraped_performer(actor, domain)


def search_site(
    index: str, query: str, domain: str, **params: str
) -> list[tuple[dict[str, Any], str]]:
    if not (api_headers := _create_headers(domain)):
        return []
    app_id = api_headers["X-Algolia-Application-Id"]
    api_URL = f"https://{app_id.lower()}-dsn.algolia.net/1/indexes/{index}/query"
    payload = {"params": urlencode({"query": query, "hitsPerPage": 20, **params})}
    log.debug(f"Searching {domain} {index} for '{query}'... {api_URL}")
    res = requests.post(api_URL, headers=api_headers, json=payload).json()
    return [(hit, domain) for hit in res.get("hits") or []]


def search_all(
    index: str, query: str, **params: str
) -> Iterator[tuple[dict[str, Any], str]]:
    # Interleaving keeps each site's best matches near the top
    ranked = zip_longest(*(search_site(index, query, d, **params) for d in DOMAINS))
    return (entry for tier in ranked for entry in tier if entry)


def performer_search(query: str) -> list[ScrapedPerformer]:
    # Models can appear on both sites under the same actor_id, so the first
    # listing wins
    results: dict[str, ScrapedPerformer] = {}
    for hit, domain in search_all("all_actors", query):
        results.setdefault(str(hit["actor_id"]), to_scraped_performer(hit, domain))
    if not results:
        log.warning(f"No performers found for query: {query}")
    return list(results.values())


def to_scene_search_result(photoset: dict[str, Any], domain: str) -> ScrapedScene:
    result: ScrapedScene = {
        "title": photoset_title(photoset),
        "code": str(photoset["set_id"]),
        "date": photoset["date_online"],
        "urls": update_urls(photoset, domain),
        "studio": to_scraped_studio(photoset),
    }
    if image := photoset_image(photoset):
        result["image"] = image
    if details := photoset_details(photoset):
        result["details"] = details
    if performers := listed_performers(photoset, domain):
        result["performers"] = performers
    return result


def scene_search(query: str) -> list[ScrapedScene]:
    # Update pages are photosets; only those with a video can be scraped as scenes
    results = [
        to_scene_search_result(hit, domain)
        for hit, domain in search_all(
            "all_photosets", query, numericFilters="clip_id>0"
        )
    ]
    if not results:
        log.warning(f"No scenes found for query: {query}")
    return results


if __name__ == "__main__":
    op, args = scraper_args()
    result = None
    match op, args:
        case "gallery-by-url", {"url": url} if url:
            result = gallery_from_url(url)
        case "gallery-by-fragment", args:
            result = gallery_from_fragment(args)
        case "scene-by-url", {"url": url} if url:
            result = scene_from_url(url)
        case "scene-by-name", {"name": name} if name:
            result = scene_search(name)
        case "scene-by-fragment" | "scene-by-query-fragment", args:
            result = scene_from_fragment(args)
        case "performer-by-url", {"url": url}:
            result = performer_from_url(url)
        case "performer-by-name", {"name": name} if name:
            result = performer_search(name)
        case _:
            log.error(f"Operation: {op}, arguments: {json.dumps(args)}")
            sys.exit(1)
    print(json.dumps(result))
