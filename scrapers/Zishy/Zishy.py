import json
import os
import re
import sys
import time
from urllib.parse import unquote

from py_common.deps import ensure_requirements

ensure_requirements("requests", "lxml")
import requests
from lxml import html

from py_common import log
from py_common.util import scraper_args

BASE = "https://www.zishy.com"
session = requests.Session()
session.headers["User-Agent"] = "Mozilla/5.0"

# Words in a filename that just mean "this is the video", not part of the title
VIDEO_WORDS = {"v", "vid", "video", "mov", "movie", "clip", "ot"}


def get_page(url: str):
    res = session.get(url, timeout=30)
    res.raise_for_status()
    return html.fromstring(res.content)


def filename_tokens(name: str) -> list[str]:
    """vonnie_bean_finale.mp4 -> ["vonnie", "bean", "finale"]"""
    name = re.sub(
        r"(\.(mp4|mkv|mov|m4v|wmv|avi|webm|zip))+$", "", name, flags=re.IGNORECASE
    )
    name = re.sub(r"^\d{5,}-", "", name)  # leading download number on gallery zips
    return [t for t in re.split(r"[-_\s.]+", name.lower()) if t]


def search(words: list[str]) -> list[dict]:
    """Album search on the site; it only matches when every word matches a whole word"""
    res = session.get(f"{BASE}/albums", params={"q": " ".join(words)}, timeout=30)
    res.raise_for_status()
    albums = []
    for card in html.fromstring(res.content).xpath(
        "//div[@id='albums']/div[@class='albumcover']"
    ):
        albums.append(
            {
                "url": BASE + card.xpath("./a/@href")[0],
                "title": card.xpath("normalize-space(./strong[1])"),
                # Pages that only hold a video say "1 video" instead of "N photos"
                "video_only": " video" in card.xpath("normalize-space(.)"),
            }
        )
    return albums


def find_candidates(tokens: list[str]) -> tuple[list[dict], list[str]]:
    """
    Search with as many leading filename words as the site will match:
    "vonnie bean finale" finds nothing, "vonnie bean" finds her albums.
    Returns the albums and the leftover words, which hint at the album title
    """
    for n in range(len(tokens), 0, -1):
        if albums := search(tokens[:n]):
            log.debug(f"Searched for {tokens[:n]}, {len(albums)} albums")
            return albums, tokens[n:]
    return [], tokens


def scrape_album(url: str, tree=None) -> dict:
    tree = tree if tree is not None else get_page(url)
    scene: dict = {"url": url, "studio": {"name": "Zishy"}}
    if title := tree.xpath("normalize-space(//head/title)"):
        scene["title"] = re.sub(r"\s*-\s*Zishy$", "", title)
    if details := tree.xpath("normalize-space(//div[@id='descrip'])"):
        scene["details"] = details
    date = tree.xpath("normalize-space(//div[@id='headline']/span[last()])")
    if m := re.search(r"\w{3} \d{1,2}, \d{4}", date):
        scene["date"] = time.strftime("%Y-%m-%d", time.strptime(m.group(), "%b %d, %Y"))
    if image := movie_thumb(tree):
        scene["image"] = image
    performers = [
        a.text_content().lstrip("#").strip()
        for a in tree.xpath("//span[@class='moreof']/a[not(starts-with(., '##'))]")
    ]
    if performers:
        scene["performers"] = [{"name": p} for p in performers if p]
    return scene


def movie_thumb(tree) -> str | None:
    style = tree.xpath("//div[@class='player']//@style[contains(., 'background')]")
    if style and (m := re.search(r"url\((/uploads/[^)]+)\)", style[0])):
        return BASE + m.group(1)
    return None


def word_score(hint: str, word: str) -> int:
    if hint == word:
        return 3
    # finale ~ final, finals ~ final, docu ~ documentary
    common = len(os.path.commonprefix([hint, word]))
    if common >= 4 or (common >= 3 and common == min(len(hint), len(word))):
        return 2
    # lunchvid contains lunch
    if len(word) >= 4 and word in hint:
        return 2
    return 0


def hint_score(hints: list[str], album: dict) -> int:
    # The movie thumbnail sits in a folder named after the video, which is
    # sometimes the original title ("Cami Sembrabella I love knobs")
    # Titles in search results are cut short, so use the URL slug instead
    words = set(album["url"].rsplit("/", 1)[-1].split("-")[1:])
    if album.get("thumb"):
        words |= set(re.split(r"\W+", unquote(album["thumb"]).lower().split("/")[-2]))
    words.discard("")
    score = 0
    for hint in hints:
        hint = re.sub(r"\d+$", "", hint)  # nude5, high2
        if not hint:
            continue
        if hint in VIDEO_WORDS:
            score += 1 if album["video_only"] else 0
            continue
        score += max((word_score(hint, w) for w in words), default=0)
    return score


def video_candidates(tokens: list[str]) -> list[dict]:
    """Albums that have a video, best match to the filename first"""
    albums, hints = find_candidates(tokens)
    videos = []
    for album in albums[:25]:
        tree = get_page(album["url"])
        album["thumb"] = movie_thumb(tree)
        if not album["thumb"]:
            continue
        album["tree"] = tree
        album["score"] = hint_score(hints, album)
        videos.append(album)
    videos.sort(key=lambda a: a["score"], reverse=True)
    log.debug(
        "Candidates: " + ", ".join(f"{a['title']} ({a['score']})" for a in videos)
    )
    return videos


def scene_from_fragment(fragment: dict) -> dict:
    for url in fragment.get("urls") or [fragment.get("url")]:
        if url and "zishy.com/albums/" in url:
            log.debug(f"Scene already has a Zishy URL: {url}")
            return scrape_album(url)

    files = fragment.get("files") or []
    name = files[0]["path"].replace("\\", "/").split("/")[-1] if files else ""
    name = name or fragment.get("title") or ""
    if not (tokens := filename_tokens(name)):
        log.error("No filename or title to search with")
        return {}

    videos = video_candidates(tokens)
    if not videos:
        log.info(f"No Zishy album with a video matches '{name}'")
        return {}
    best = videos[0]
    tied = len(videos) > 1 and videos[1]["score"] == best["score"]
    if len(videos) == 1 or (best["score"] > 0 and not tied):
        log.info(f"Matched '{name}' to {best['url']}")
        return scrape_album(best["url"], best["tree"])

    log.info(
        f"'{name}' could be any of {len(videos)} albums; "
        "use Zishy's search in the scrape dialog to pick one"
    )
    return {}


def search_scenes(name: str) -> list[dict]:
    """Search results for the scrape dialog: the performer's albums that have a video"""
    if not (tokens := filename_tokens(name)):
        return []
    results = []
    for album in video_candidates(tokens):
        scene = scrape_album(album["url"], album["tree"])
        results.append(
            {k: scene[k] for k in ("title", "url", "date", "image") if k in scene}
        )
    return results


if __name__ == "__main__":
    op, args = scraper_args()
    result = None
    match op, args:
        case "scene-by-fragment", fragment:
            result = scene_from_fragment(fragment)
        case "scene-by-name", {"name": name} if name:
            result = search_scenes(name)
        case _:
            log.error(f"Operation: {op}, arguments: {json.dumps(args)}")
            sys.exit(1)

    print(json.dumps(result))
