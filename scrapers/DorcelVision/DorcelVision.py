import json
import re
import sys
import unicodedata
from difflib import SequenceMatcher
from pathlib import PurePath
from typing import Any
from urllib.parse import urljoin

from py_common.deps import ensure_requirements

ensure_requirements("lxml")
from lxml import html

from py_common import log
from py_common.proxy import StashRequests
from py_common.types import (
    ScrapedGroup,
    ScrapedPerformer,
    ScrapedScene,
    SceneSearchResult,
)
from py_common.util import is_own_url, scraper_args

BASE_URL = "https://www.dorcelvision.com"
SEARCH_URL = f"{BASE_URL}/en/search/contentsAjax"

_session: StashRequests | None = None

_VIDEO_EXT_RE = re.compile(
    r"\.(mp4|mkv|avi|wmv|mov|m4v|webm|flv|ts|iso)$", re.IGNORECASE
)
_NOISE_RE = re.compile(
    r"""
    \[[^\]]*\]
    |\([^)]*\)
    |\b(?:2160p|1080p|720p|480p|360p|4k|uhd|fhd|hd|sd|xxx|x264|x265|h264|h265|hevc|avc|aac|ac3|webrip|web-dl|dvdrip|bdrip|bluray|uncensored|french|english)\b
    |\b(?:cd|part|pt|scene)\s*\d+\b
    """,
    re.IGNORECASE | re.VERBOSE,
)
_STUDIO_PREFIX_RE = re.compile(
    r"^(?:dorcel\s*vision|dorcelvision|dorcel\s*club|dorcelclub|marc\s*dorcel|dorcel)\s*[-:]\s*",
    re.IGNORECASE,
)


def get_session() -> StashRequests:
    global _session
    if _session is None:
        _session = StashRequests()
    return _session


def fetch_tree(url: str, params: dict[str, str] | None = None) -> html.HtmlElement | None:
    """Fetch a URL and parse its HTML body."""
    res = get_session().get(url, params=params, timeout=30)
    if not res.ok:
        log.error(f"HTTP {res.status_code} fetching {url}")
        return None
    return html.fromstring(res.content)


def first_text(tree: html.HtmlElement, xpath: str) -> str:
    """Return the first normalized string matching `xpath`, or empty string."""
    values = tree.xpath(xpath)
    if not values:
        return ""
    first = values[0]
    text = first.text_content() if hasattr(first, "text_content") else str(first)
    return " ".join(text.split())


def absolute_url(path: str) -> str:
    """Resolve a relative DorcelVision path against BASE_URL."""
    return urljoin(BASE_URL, path.strip()) if path.strip() else ""


def normalize_text(text: str) -> str:
    """Normalize text for fuzzy title comparison (ASCII, lowercase, alphanumeric)."""
    decomposed = unicodedata.normalize("NFKD", text)
    ascii_text = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return " ".join(re.findall(r"[a-z0-9]+", ascii_text.lower()))


def clean_query(raw: str) -> str:
    """
    Strip file extensions, studio prefixes, and release tags from a filename or title.

    >>> clean_query("Dorcel.Vision.-.L.Inavouable.2024.1080p.mp4")
    'L Inavouable'
    >>> clean_query("DorcelVision - Mona [FR] (2023) Part 1.mkv")
    'Mona'
    """
    text = _VIDEO_EXT_RE.sub("", raw.strip())
    text = re.sub(r"[._]+", " ", text)
    text = _NOISE_RE.sub(" ", text)
    text = " ".join(text.split())
    text = _STUDIO_PREFIX_RE.sub("", text)
    # Release names can put the distributor after the year, before resolution.
    text = re.sub(
        r"\b((?:19|20)\d{2})\s+(?:marc\s+)?dorcel(?:\s*(?:club|vision))?$",
        r"\1",
        text,
        flags=re.IGNORECASE,
    )
    # Remove trailing standalone release year only if at least two words remain
    without_year = re.sub(r"\s+(?:19|20)\d{2}$", "", text).strip()
    return without_year if len(without_year.split()) >= 2 else text.strip()


def parse_date(raw: str) -> str | None:
    """Parse YYYY-MM-DD (or bare year) from the Production year field."""
    text = raw.strip()
    if m := re.search(r"\b(\d{4}-\d{2}-\d{2})\b", text):
        return m.group(1)
    if m := re.fullmatch(r"((?:19|20)\d{2})", text):
        return f"{m.group(1)}-01-01"
    return None


def parse_duration_seconds(raw: str) -> str | None:
    """
    Convert duration labels such as '90 min.' into seconds string for ScrapedGroup.

    >>> parse_duration_seconds("90 min.")
    '5400'
    >>> parse_duration_seconds("1h 30m")
    '5400'
    """
    if m := re.search(r"(\d+)\s*min\.?", raw, re.IGNORECASE):
        return str(int(m.group(1)) * 60)
    hours = re.search(r"(\d+)\s*h", raw, re.IGNORECASE)
    minutes = re.search(r"(\d+)\s*m", raw, re.IGNORECASE)
    if hours or minutes:
        total = (int(hours.group(1)) * 3600 if hours else 0) + (
            int(minutes.group(1)) * 60 if minutes else 0
        )
        return str(total) if total > 0 else None
    return None


def _info_field(tree: html.HtmlElement, label: str) -> str:
    return first_text(
        tree,
        f'//div[@class="row informations"]/div/div/h3[contains(., "{label}")]'
        "/parent::div/following-sibling::div",
    )


def _biography(tree: html.HtmlElement) -> str:
    paragraphs = [
        " ".join(el.text_content().split())
        for el in tree.xpath('//div[@id="biography"]/*')
    ]
    return "\n\n".join(p for p in paragraphs if p)


def parse_search_results(tree: html.HtmlElement) -> list[SceneSearchResult]:
    """Extract candidate movies from a DorcelVision contentsAjax response."""
    results: list[SceneSearchResult] = []
    seen_urls: set[str] = set()
    cards = tree.xpath(
        '//div[contains(@class, "inner-slider") and contains(@class, "slider-xs")]'
        '//a[contains(@class, "rolloverv2")]'
    )
    for card in cards:
        href = first_text(card, "./@href")
        title = first_text(card, "./@aria-label")
        if not href or not title:
            continue
        url = absolute_url(href)
        if url in seen_urls:
            continue
        seen_urls.add(url)
        item: SceneSearchResult = {"title": title, "urls": [url]}
        if img := first_text(card, "./img/@data-src"):
            item["image"] = absolute_url(img)
        results.append(item)
    return results


def parse_scene(tree: html.HtmlElement, page_url: str) -> ScrapedScene:
    """Parse a DorcelVision movie page into a ScrapedScene."""
    title = first_text(tree, '//meta[@property="og:title"]/@content')
    og_url = first_text(tree, '//meta[@property="og:url"]/@content') or page_url
    scene: ScrapedScene = {}
    if title:
        scene["title"] = title
        scene["groups"] = [{"name": title, "urls": [og_url]}]
    if og_url:
        scene["urls"] = [og_url]
    if details := _biography(tree):
        scene["details"] = details
    if banner := first_text(
        tree, '(//img[contains(@data-src, "/bannerfullxl1200/")]/@data-src)[1]'
    ):
        scene["image"] = absolute_url(banner)
    if date := parse_date(_info_field(tree, "Production year")):
        scene["date"] = date
    performers: list[ScrapedPerformer] = [
        {"name": name}
        for el in tree.xpath(
            '//div[contains(@class, "casting")]//div[contains(@class, "slider-xl")]'
            '//div[@class="col-xs-2"]//a/p/span'
        )
        if (name := " ".join(el.text_content().split()))
    ]
    if performers:
        scene["performers"] = performers
    if studio := _info_field(tree, "Studio"):
        scene["studio"] = {"name": studio}
    return scene


def parse_group(tree: html.HtmlElement, page_url: str) -> ScrapedGroup:
    """Parse a DorcelVision movie page into a ScrapedGroup."""
    og_url = first_text(tree, '//meta[@property="og:url"]/@content') or page_url
    group: ScrapedGroup = {}
    if name := first_text(tree, '//meta[@property="og:title"]/@content'):
        group["name"] = name
    if og_url:
        group["urls"] = [og_url]
    if date := parse_date(_info_field(tree, "Production year")):
        group["date"] = date
    if duration := parse_duration_seconds(
        first_text(tree, '//div[contains(@class, "informations")]//span[@class="duration"]')
    ):
        group["duration"] = duration
    if studio := _info_field(tree, "Studio"):
        group["studio"] = {"name": studio}
    if director := first_text(
        tree,
        '//div[contains(@class, "informations")]//h3[contains(., "Directed by")]'
        "/parent::div/following-sibling::div/a",
    ):
        group["director"] = director
    if front := first_text(tree, '//button[@class="cover"]/@data-href'):
        group["front_image"] = absolute_url(front)
    if back := first_text(tree, '//button[@class="back fix-hard"]/@data-href'):
        group["back_image"] = absolute_url(back)
    if synopsis := _biography(tree):
        group["synopsis"] = synopsis
    return group


def search_scenes(query: str) -> list[SceneSearchResult]:
    """Query DorcelVision's AJAX search endpoint."""
    cleaned = query.strip()
    if not cleaned:
        return []
    tree = fetch_tree(SEARCH_URL, params={"query": cleaned})
    return parse_search_results(tree) if tree is not None else []


def scene_from_url(url: str) -> ScrapedScene | None:
    tree = fetch_tree(url)
    return parse_scene(tree, url) if tree is not None else None


def group_from_url(url: str) -> ScrapedGroup | None:
    tree = fetch_tree(url)
    return parse_group(tree, url) if tree is not None else None


def score_match(query: str, candidate_title: str) -> float:
    """Score similarity between a normalized query and a candidate title."""
    norm_q = normalize_text(query)
    norm_c = normalize_text(candidate_title)
    if not norm_q or not norm_c:
        return 0.0
    if norm_q == norm_c:
        return 1.0
    q_tokens = set(norm_q.split())
    c_tokens = set(norm_c.split())
    overlap = len(q_tokens & c_tokens) / max(len(q_tokens), len(c_tokens))
    ratio = SequenceMatcher(None, norm_q, norm_c).ratio()
    return 0.5 * overlap + 0.5 * ratio


def pick_best_result(
    query: str, results: list[SceneSearchResult], min_score: float = 0.72
) -> SceneSearchResult | None:
    """
    Pick a confident match from search results for unattended bulk scanning.

    Returns None when results are ambiguous or below threshold.
    """
    if not results:
        return None
    scored = sorted(
        ((score_match(query, r["title"]), r) for r in results),
        key=lambda pair: pair[0],
        reverse=True,
    )
    best_score, best = scored[0]
    if best_score < min_score:
        return None
    if len(scored) > 1 and best_score < 1.0 and (best_score - scored[1][0]) < 0.12:
        return None
    return best


def _fragment_queries(fragment: dict[str, Any]) -> list[str]:
    raw_candidates: list[str] = []
    if title := fragment.get("title"):
        raw_candidates.append(title)
    for file_entry in fragment.get("files") or []:
        if path := file_entry.get("path"):
            raw_candidates.append(PurePath(path).stem)
    if path := fragment.get("path"):
        raw_candidates.append(PurePath(path).stem)

    queries: list[str] = []
    for raw in raw_candidates:
        cleaned = clean_query(raw)
        if cleaned and cleaned not in queries:
            queries.append(cleaned)
    return queries


def _fragment_own_url(fragment: dict[str, Any]) -> str | None:
    urls = list(fragment.get("urls") or [])
    if url := fragment.get("url"):
        urls.append(url)
    return next((u for u in urls if isinstance(u, str) and is_own_url(u)), None)


def scene_from_fragment(fragment: dict[str, Any]) -> ScrapedScene | None:
    """Resolve a scene fragment via existing URL or search + confident match."""
    if url := _fragment_own_url(fragment):
        log.debug(f"Scraping existing DorcelVision URL: {url}")
        return scene_from_url(url)

    queries = _fragment_queries(fragment)
    if not queries:
        log.warning("No title or filename provided in fragment")
        return None

    for query in queries:
        results = search_scenes(query)
        if not results:
            continue
        if best := pick_best_result(query, results):
            target_url = (best.get("urls") or [best.get("url")])[0]
            if target_url:
                log.info(f"Matched '{query}' -> '{best['title']}' ({target_url})")
                return scene_from_url(target_url)
        log.info(
            f"Ambiguous or low-confidence match for '{query}' "
            f"({len(results)} result(s))"
        )
    return None


def main() -> None:
    op, args = scraper_args()
    result: Any = None
    match op, args:
        case "scene-by-url", {"url": url} if url:
            result = scene_from_url(url)
        case "group-by-url", {"url": url} if url:
            result = group_from_url(url)
        case "scene-by-name", {"name": name} if name:
            result = search_scenes(name)
        case "scene-by-query-fragment", fragment:
            if url := _fragment_own_url(fragment) or fragment.get("url") or (
                (fragment.get("urls") or [None])[0]
            ):
                result = scene_from_url(url)
        case "scene-by-fragment", fragment:
            result = scene_from_fragment(fragment)
        case _:
            log.error(f"Operation: {op}, arguments: {json.dumps(args)}")
            sys.exit(1)

    print(json.dumps(result))


if __name__ == "__main__":
    main()
