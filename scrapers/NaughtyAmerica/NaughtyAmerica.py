import json
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import PurePath
from typing import Any

from py_common import log
from py_common.cache import cache_to_disk
from py_common.deps import ensure_requirements
from py_common.types import (
    Gender,
    ScrapedGallery,
    ScrapedPerformer,
    ScrapedScene,
    ScrapedStudio,
)
from py_common.util import is_own_url, scraper_args

ensure_requirements("bs4:beautifulsoup4", "cloudscraper", "requests")
import cloudscraper  # noqa: E402
import requests  # noqa: E402
from bs4 import BeautifulSoup as bs  # noqa: E402
from cloudscraper.exceptions import CloudflareException  # noqa: E402

REQUEST_ERRORS = (requests.RequestException, CloudflareException)

GENDERS_MAP: dict[str, Gender] = {
    "male": "MALE",
    "female": "FEMALE",
    "female_trans": "TRANSGENDER_FEMALE",
    "shemale": "TRANSGENDER_FEMALE",
}

SITE_NAME_TO_STUDIO_NAME_MAP = {
    "Dorm Room": "The Dorm Room",
    "Dressing Room": "The Dressing Room",
    "Gym": "The Gym",
    "Office": "The Office",
    "Spa": "The Spa",
}

# Tonight's Girlfriend belongs to La Touraine, not the Naughty America network
STUDIO_PARENTS = {
    "Naughty America": None,
    "Tonight's Girlfriend": "La Touraine",
}

# The API can't search by text, so searches look through its newest scenes: 100 per page
RECENT_PAGES = 10
MAX_RESULTS = 25
MAX_PERFORMERS = 15
MAX_PERFORMER_PAGES = 8

scraper = cloudscraper.create_scraper()
scraper.headers.update(
    {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:141.0) Gecko/20100101 Firefox/141.0",
        "Accept-Language": "en-US,en;q=0.5",
        "Accept-Encoding": "gzip, deflate",
        "Referer": "https://www.naughtyamerica.com/",
    }
)


def mapped_gender(gender: str) -> Gender | None:
    return GENDERS_MAP.get(gender)


def to_scraped_studio(site_name: str) -> ScrapedStudio:
    name = SITE_NAME_TO_STUDIO_NAME_MAP.get(site_name, site_name)
    if parent := STUDIO_PARENTS.get(name, "Naughty America"):
        return {"name": name, "parent": {"name": parent}}
    return {"name": name}


def api_scene_performers_to_scraped_scene_performers(
    performers: dict[str, list[str]],
) -> list[ScrapedPerformer]:
    "Converts API scene performers to list of ScrapedPerformer"
    return [
        {"name": name, "gender": mapped}
        if (mapped := mapped_gender(gender))
        else {"name": name}
        for gender, names in performers.items()
        for name in names
    ]


def clean_text(details: str) -> str:
    "Remove escaped backslashes and html parse the details text, preserving newlines"
    details = details.replace("\\", "")
    details = re.sub(r"<\s*/?br\s*/?\s*>", "\n", details)
    return bs(details, features="html.parser").get_text("", strip=False)


RESOLUTION_BY_DOMAIN: list[tuple[tuple[str, ...], str]] = [
    (("www.naughtyamericavr.com",), "1000x563"),
    # Pretty bad crops at this resolution so we grab the default from `resolution_for` instead
    # (("www.tonightsgirlfriend.com",), "1499x944"),
    (
        (
            "www.myfriendshotmom.com",
            "www.mysistershotfriend.com",
            "www.thundercock.com",
            "www.tonightsts.com",
        ),
        "1279x852",
    ),
]


def resolution_for(scene_url: str) -> str:
    return next(
        (
            res
            for site_domains, res in RESOLUTION_BY_DOMAIN
            if any(d in scene_url for d in site_domains)
        ),
        "1279x852",  # naughtyamerica.com's own resolution, also the default
    )


def scene_image_url(scene_from_api: dict[str, Any], scene_url: str) -> str | None:
    "The API has no direct image field so we derive one from a trailer/promo URL"
    combined = (scene_from_api.get("trailers") or {}) | (
        scene_from_api.get("promo_video_data") or {}
    )
    if not (trailer_or_promo := next(iter(combined.values()), None)):
        return None
    if not (
        match := re.match(
            r".+(?:promo|\.com)/(?:nonsecure/)?([^/]+)/(?:trailers(?:/vr)?/)?([^/_]+).*",
            trailer_or_promo,
        )
    ):
        return None
    prefix, name = match.group(1), match.group(2)
    name = re.sub(r"(teaser|trailer)$", "", name.removeprefix(prefix))
    resolution = resolution_for(scene_url)
    return f"https://images4.naughtycdn.com/cms/nacmscontent/v1/scenes/{prefix}/{name}/scene/horizontal/{resolution}c.jpg"


def to_scraped_scene(scene_from_api: dict[str, Any]) -> ScrapedScene:
    "Converts Naughty America's API scene into Stash's scraper return type"
    scene_url = scene_from_api["scene_url"]
    published_date = scene_from_api["published_date"]  # "2026-01-22 08:00:00"
    scene: ScrapedScene = {
        "title": scene_from_api["title"].strip(),
        "date": published_date[:10],
        "urls": [scene_url],
        "performers": api_scene_performers_to_scraped_scene_performers(
            scene_from_api["performers"]
        ),
        "studio": to_scraped_studio(scene_from_api["site_name"]),
    }

    if synopsis := scene_from_api.get("synopsis"):
        scene["details"] = clean_text(synopsis)

    if tags := scene_from_api.get("tags"):
        # VR scenes can make use of pov and degrees as tags
        if "Virtual Reality" in tags or "VR Porn" in tags:
            if pov := scene_from_api.get("pov"):
                tags.append(f"{pov} POV")
            if degrees := scene_from_api.get("degrees"):
                tags.append(f"{degrees}°")
        scene["tags"] = [{"name": t} for t in tags]

    # older scenes have a length of 0
    if (length := scene_from_api.get("length")) and length >= 10:
        scene["duration"] = length

    if image := scene_image_url(scene_from_api, scene_url):
        scene["image"] = image
    return scene


def api_scenes(**params: int | str) -> list[dict[str, Any]] | None:
    """
    Fetches one page of scenes from the API, newest first, or None if that fails

    Its only filters are `id` and `performer` (a full name, in any case):
    it ignores any others and returns every scene instead
    """
    api_url = "https://api.naughtyapi.com/tools/scenes/scenes"
    # the API sometimes returns 405 errors, so retry with exponential backoff
    max_retries = 8
    backoff = 0.5
    for attempt in range(1, max_retries + 1):
        try:
            r = scraper.get(api_url, params=params, timeout=(3, 10))
        except REQUEST_ERRORS as e:
            log.error(f"An error has occurred with the API request: {e}")
            return None
        if r.status_code != 405:
            break
        log.warning(
            f"Received 405 response (attempt {attempt}/{max_retries}), "
            f"retrying after {backoff}s..."
        )
        time.sleep(backoff)
        backoff *= 1.2
    else:
        log.error(f"Failed to get a valid response after {max_retries} attempts")
        return None

    if r.status_code != 200:
        log.error(f"The API request failed, status code: {r.status_code}")
        return None

    try:
        return r.json()["data"]
    except (KeyError, TypeError, ValueError) as e:
        log.error(f"Invalid page content: {e}")
        if "Just a moment..." in r.text:
            log.error("Protected by Cloudflare. Retry later...")
        return None


def api_scene_from_id(scene_id: int | str) -> dict[str, Any] | None:
    if (data := api_scenes(id=scene_id)) is None:
        return None
    if len(data) == 1:
        return data[0]
    log.warning(f"Scene not found in the API for ID {scene_id}")
    return None


def id_from_url(_url: str) -> str | None:
    "Get the API ID from a URL"
    # Naughty America 3D numbers its scenes separately from the API
    if "/vr-porn-3d/" in _url:
        return None
    if match := re.search(r"/.*?(\d+)(?:\?|#|$)$", _url):
        return match.group(1)
    return None


def fetch_page(_url: str) -> bs | None:
    try:
        r = scraper.get(_url, timeout=(3, 5))
    except REQUEST_ERRORS as e:
        log.error(f"An error has occurred with the page request: {e}")
        return None
    if r.status_code != 200:
        log.error(f"Failed to retrieve webpage, status code: {r.status_code}")
        return None
    return bs(r.text, features="html.parser")


def image_from_page(soup: bs, _url: str) -> str | None:
    "The cover from the scene page's player or og:image, skipping lazy-load placeholders"
    candidates = [
        img.get(attr)
        for img in soup.select("img.start-card, img.playcard")
        for attr in ("data-srcset", "srcset", "src")
    ] + [meta.get("content") for meta in soup.select('meta[property="og:image"]')]
    src = next(
        (c for c in candidates if isinstance(c, str) and c.startswith(("//", "http"))),
        None,
    )
    if not src:
        return None
    return re.sub(
        r"(/nacmscontent/.+/horizontal/)\d+x\d+c\.jpg$",
        rf"\g<1>{resolution_for(_url)}c.jpg",
        f"https:{src}" if src.startswith("//") else src,
    )


def scene_from_tour_page(soup: bs, _url: str) -> ScrapedScene | None:
    "naughtyamerica.com's scene pages"
    if not (info := soup.select_one("div.scene-info")):
        return None
    scene: ScrapedScene = {
        "urls": [_url],
        "performers": [
            {"name": a.get_text(strip=True)}
            for a in info.select("div.performer-list a")
        ],
        "tags": [
            {"name": name}
            for name in dict.fromkeys(
                a.get_text(strip=True) for a in info.select("div.categories a.cat-tag")
            )
        ],
    }
    if title := info.select_one("h1.scene-title"):
        scene["title"] = title.get_text(strip=True)
    if date := info.select_one("span.entry-date"):
        # Apr 8, 2016
        scene["date"] = datetime.strptime(
            date.get_text(strip=True), "%b %d, %Y"
        ).strftime("%Y-%m-%d")
    if synopsis := soup.select_one("div.synopsis"):
        if label := synopsis.select_one("h2"):
            label.decompose()
        if details := synopsis.get_text().strip():
            scene["details"] = details
    if site := info.select_one("a.site-title"):
        scene["studio"] = to_scraped_studio(site.get_text(strip=True))
    if image := image_from_page(soup, _url):
        scene["image"] = image
    return scene


def scene_from_suite_page(soup: bs, _url: str) -> ScrapedScene | None:
    "The older template that tonightsts.com still uses"
    if not (info := soup.select_one("div.scenepage-info")):
        return None
    scene: ScrapedScene = {
        "urls": [_url],
        "tags": [
            {"name": a.get_text(strip=True)}
            for a in soup.select("div.scenepage-categories a")
        ],
    }
    if title := info.select_one("h1"):
        scene["title"] = title.get_text(strip=True)
    if cast := info.select_one("p"):
        # only some performers are links, so split the whole line instead
        if added := cast.select_one("span.scenepage-date"):
            # Added: 05-03-19
            if match := re.search(r"\d\d-\d\d-\d\d", added.get_text()):
                scene["date"] = datetime.strptime(match[0], "%m-%d-%y").strftime(
                    "%Y-%m-%d"
                )
            added.decompose()
        scene["performers"] = [
            {"name": name}
            for name in (n.strip() for n in cast.get_text().split(","))
            if name
        ]
    if (description := soup.select_one("div.scenepage-description")) and (
        details := description.get_text().strip()
    ):
        scene["details"] = details
    # <title> ends with the site's name: "... | Tonight's TS"
    if (page_title := soup.select_one("title")) and " | " in (
        text := page_title.get_text(strip=True)
    ):
        scene["studio"] = to_scraped_studio(text.rsplit(" | ", 1)[1])
    if image := image_from_page(soup, _url):
        scene["image"] = image
    return scene


def scene_from_webpage(_url: str) -> ScrapedScene | None:
    "Scrapes the live page for scenes the API doesn't have"
    if not (soup := fetch_page(_url)):
        return None
    if scene := scene_from_tour_page(soup, _url) or scene_from_suite_page(soup, _url):
        return scene
    log.error(f"Unrecognised page layout at '{_url}'")
    return None


def api_scene_by_url(_url: str) -> ScrapedScene | None:
    if (scene_id := id_from_url(_url)) and (api_scene := api_scene_from_id(scene_id)):
        return to_scraped_scene(api_scene)
    return None


def with_cover(scene: ScrapedScene) -> ScrapedScene:
    "Scenes without trailers still show their cover on the page"
    if "image" in scene or not (urls := scene.get("urls")):
        return scene
    if (soup := fetch_page(urls[0])) and (image := image_from_page(soup, urls[0])):
        return {**scene, "image": image}
    return scene


def scene_by_url(_url: str) -> ScrapedScene | None:
    "Scrapes a scene from the API, falling back to the live page if the API doesn't have it"
    if not (scene := api_scene_by_url(_url)):
        return scene_from_webpage(_url)
    return with_cover(scene)


@cache_to_disk(ttl=60 * 60)
def recent_scenes() -> list[dict[str, Any]]:
    with ThreadPoolExecutor(max_workers=5) as pool:
        pages = list(
            pool.map(lambda page: api_scenes(page=page), range(1, RECENT_PAGES + 1))
        )
    if not all(pages):
        # raising keeps an incomplete list out of the cache and shows an error in Stash
        raise ConnectionError("Unable to get the newest scenes from the API")
    return [scene for page in pages for scene in page or []]


def words_in(text: str) -> list[str]:
    return re.findall(r"[^\W_]+", re.sub(r"['’]", "", text.lower()))


def file_codes(scene_from_api: dict[str, Any]) -> set[str]:
    "The name shared by a scene's videos: psexcubbibrock2 for psexcubbibrock2_8kvr265.mp4"
    return {
        re.sub(r"(teaser|trailer)$", "", PurePath(video).stem.lower().split("_")[0])
        for key in ("trailers", "promo_video_data")
        for video in (scene_from_api.get(key) or {}).values()
    }


def scenes_with(performers: set[str], page: int = 1) -> dict[str, list[dict[str, Any]]]:
    "One page of each performer's scenes, no matter how old they are"
    names = sorted(performers)[:MAX_PERFORMERS]
    with ThreadPoolExecutor(max_workers=5) as pool:
        found = list(
            pool.map(lambda name: api_scenes(performer=name, page=page), names)
        )
    if None in found:
        raise ConnectionError("Unable to search the API by performer")
    return {name: scenes or [] for name, scenes in zip(names, found, strict=True)}


def known_performers() -> dict[str, list[str]]:
    "Performers of the newest scenes, with the words in their names"
    return {
        name: words_in(name)
        for scene in recent_scenes()
        for names in scene["performers"].values()
        for name in names
        if words_in(name)
    }


def performers_in_code(code: str) -> set[str]:
    "Performers whose first name is in a file code, unless only inside a longer one: dan in jordan"
    firsts = {
        name: first
        for name, (first, *_) in known_performers().items()
        if len(first) > 2 and first in code
    }

    def spans(first: str) -> list[tuple[int, int]]:
        return [
            (m.start(), m.start() + len(first))
            for m in re.finditer(f"(?={re.escape(first)})", code)
        ]

    matched = {span for first in set(firsts.values()) for span in spans(first)}
    return {
        name
        for name, first in firsts.items()
        if any(
            not any(s <= start and end <= e and e - s > end - start for s, e in matched)
            for start, end in spans(first)
        )
    }


def scenes_by_file_name(file_name: str) -> list[dict[str, Any]]:
    "Scenes with exactly this file code, which contains first names: mfhmavaxander2rem"
    code = re.split(r"[_.]", file_name.strip().lower())[0]
    if found := [s for s in recent_scenes() if code in file_codes(s)]:
        return found
    if not re.fullmatch(r"[a-z0-9]{7,}", code):
        return []
    performers = performers_in_code(code)
    for page in range(1, MAX_PERFORMER_PAGES + 1):
        by_performer = scenes_with(performers, page)
        scenes = {s["id"]: s for found in by_performer.values() for s in found}
        if found := [s for s in scenes.values() if code in file_codes(s)]:
            return found
        # only a full page can have another one after it
        performers = {name for name, found in by_performer.items() if len(found) == 100}
        if not performers:
            break
    return []


def scenes_by_name(name: str) -> list[ScrapedScene]:
    "Searches titles, studios, performers and tags, or else file names"
    if not (query := words_in(name)):
        return []
    phrase = f" {' '.join(query)} "
    # The API only finds performers by their full name:
    # use those that the newest scenes know, or else try the whole query
    performers = {
        performer
        for performer, words in known_performers().items()
        if len(words) > 1 and f" {' '.join(words)} " in phrase
    }
    if not performers and 2 <= len(query) <= 4 and "_" not in name:
        performers = {name.strip()}
    scenes = {s["id"]: s for s in recent_scenes()}
    for found in scenes_with(performers).values():
        scenes |= {s["id"]: s for s in found}

    def score(scene: dict[str, Any]) -> tuple[float, bool, bool, int, str]:
        cast = [p for names in scene["performers"].values() for p in names]
        title = words_in(scene["title"])
        studio = words_in(to_scraped_studio(scene["site_name"])["name"])
        main = title + studio + words_in(" ".join(cast))
        tags = words_in(" ".join(scene.get("tags") or []))

        def matches(words: list[str]) -> int:
            return sum(any(w.startswith(q) for w in words) for q in query)

        return (
            matches(main + tags) / len(query),
            query == studio,
            phrase in f" {' '.join(title)} ",
            matches(main),
            scene["published_date"],
        )

    scored = sorted(((score(s), s) for s in scenes.values()), key=lambda x: x[0])[::-1]
    # Long queries such as file names can have words that no scene has
    best = scored[0][0][0] if scored else 0
    needed = 1 if best == 1 else 2 / 3
    found = [s for rank, s in scored if rank[0] >= needed][:MAX_RESULTS]
    if not found and len(name.split()) == 1:
        found = scenes_by_file_name(name)
    if not found:
        log.info(f"'{name}' not found: only the newest scenes can be searched by title")
    return [to_scraped_scene(s) for s in found]


def scene_by_fragment(fragment: dict[str, Any]) -> ScrapedScene | None:
    "Scrapes a URL of this scraper's, or else matches the site's own download names, if those that match agree on one scene"
    for url in fragment.get("urls") or []:
        if is_own_url(url) and (scene := scene_by_url(url)):
            return scene
    file_names = {
        re.split(r"[\\/]", file.get("path") or "")[-1]
        for file in fragment.get("files") or []
    }
    found = {s["id"]: s for name in file_names for s in scenes_by_file_name(name)}
    if len(found) == 1:
        return with_cover(to_scraped_scene(*found.values()))
    log.info(f"{len(found)} scenes found for {sorted(file_names)}")
    return None


def to_scraped_gallery(scene: ScrapedScene) -> ScrapedGallery:
    "A scene and its gallery are the same thing here - just drop scene-only fields"
    gallery: ScrapedGallery = {}
    if title := scene.get("title"):
        gallery["title"] = title
    if urls := scene.get("urls"):
        gallery["urls"] = urls
    if date := scene.get("date"):
        gallery["date"] = date
    if details := scene.get("details"):
        gallery["details"] = details
    if studio := scene.get("studio"):
        gallery["studio"] = studio
    if tags := scene.get("tags"):
        gallery["tags"] = tags
    if performers := scene.get("performers"):
        gallery["performers"] = performers
    return gallery


def gallery_by_url(_url: str) -> ScrapedGallery | None:
    if scene := api_scene_by_url(_url) or scene_from_webpage(_url):
        return to_scraped_gallery(scene)
    return None


if __name__ == "__main__":
    op, args = scraper_args()

    log.debug(f"args: {args}")
    match op, args:
        case "gallery-by-url", {"url": url} if url:
            result = gallery_by_url(url)
        case "scene-by-url", {"url": url} if url:
            result = scene_by_url(url)
        case "scene-by-name", {"name": name} if name:
            result = scenes_by_name(name)
        case "scene-by-fragment" | "scene-by-query-fragment", args:
            result = scene_by_fragment(args)
        case _:
            log.error(f"Operation: {op}, arguments: {json.dumps(args)}")
            sys.exit(1)

    print(json.dumps(result))
