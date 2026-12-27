import json
import os
import re
import sys

from py_common.deps import ensure_requirements

ensure_requirements("lxml")
from lxml import html

from py_common import log
from py_common.proxy import StashRequests
from py_common.util import scraper_args

BASE = "https://www.zishy.com"
session = StashRequests()

# Words in a filename that just mean "this is the video", not part of the title
VIDEO_WORDS = {"v", "vid", "video", "mov", "movie", "clip", "ot"}


def get_page(url: str):
    res = session.get(url, timeout=30)
    res.raise_for_status()
    return html.fromstring(res.content)


def absolute(path: str) -> str:
    return path if path.startswith("http") else BASE + path


def filename_tokens(name: str) -> list[str]:
    """vonnie_bean_finale.mp4 -> ["vonnie", "bean", "finale"]"""
    name = re.sub(
        r"(\.(mp4|mkv|mov|m4v|wmv|avi|webm|zip))+$", "", name, flags=re.IGNORECASE
    )
    name = re.sub(r"^\d{5,}-", "", name)  # leading download number on gallery zips
    return [t for t in re.split(r"[-_\s.]+", name.lower()) if t]


def slug_words(url: str) -> list[str]:
    """https://www.zishy.com/albums/2397-vonnie-bean-final-thoughts -> [vonnie, bean, final, thoughts]"""
    slug = url.rstrip("/").rsplit("/", 1)[-1]
    return [w for w in re.sub(r"^\d+-", "", slug).split("-") if w]


def search(words: list[str], videos: bool = False, max_pages: int = 5) -> list[dict]:
    """
    Album search on the site; it matches the words as one phrase, so
    "jody naitos fancy freest" won't find "Jody Naitos The Fancy Freest 1"
    """
    params = {"q": " ".join(words)}
    if videos:
        params["media"] = "videos"
    res = session.get(f"{BASE}/albums", params=params, timeout=30)
    res.raise_for_status()
    albums = []
    tree = html.fromstring(res.content)
    for page in range(max_pages):
        albums.extend(search_cards(tree))
        # 24 albums to a page
        if page + 1 == max_pages or not (
            next_page := tree.xpath("//a[@rel='next']/@href")
        ):
            break
        tree = get_page(absolute(next_page[0]))
    return albums


def search_cards(tree) -> list[dict]:
    albums = []
    for card in tree.xpath("//div[@data-gallery-grid]/article"):
        href = card.xpath("./h3/a/@href") or card.xpath(".//a[@href]/@href")
        if not href or "/albums/" not in href[0]:
            continue
        meta = card.xpath("normalize-space(.//p[@class='gallery-meta'])")
        photos = re.search(r"(\d+) photo", meta)
        cover = card.xpath(".//img[contains(@class, 'cover-photo')]/@src")
        albums.append(
            {
                "url": absolute(href[0]),
                "title": card.xpath("normalize-space(./h3/a)"),
                "date": card.xpath("string(.//time/@datetime)"),
                "image": absolute(re.sub(r"\?.*$", "", cover[0])) if cover else None,
                "video_only": "video" in meta or not photos or photos.group(1) == "0",
            }
        )
    return albums


def find_candidates(
    tokens: list[str], videos: bool = False, min_words: int = 1
) -> tuple[list[dict], list[str]]:
    """
    Search with as many leading filename words as the site will match:
    "vonnie bean finale" finds nothing, "vonnie bean" finds her albums.
    Returns the albums and the leftover words, which hint at the album title
    """
    for n in range(len(tokens), min_words - 1, -1):
        if albums := search(tokens[:n], videos):
            log.debug(f"Searched for {tokens[:n]}, {len(albums)} albums")
            return albums, tokens[n:]
    return [], tokens


def album_tree(url: str):
    """Fetch an album page; a /videos/N page is followed to the album it belongs to"""
    tree = get_page(url)
    if "/videos/" in url:
        album = tree.xpath("//a[starts-with(@href, '/albums/')]/@href")
        if not album:
            log.error(f"Can't find the album for video {url}")
            return url, None
        url = absolute(album[0])
        tree = get_page(url)
    return url, tree


def performer_name(name: str, title: str) -> str:
    """
    The site lists performers in lowercase ("vonnie bean"); album titles
    usually start with the name in its proper case ("Vonnie Bean Final Thoughts")
    """
    name = " ".join(name.split())
    if (i := title.lower().find(name.lower())) >= 0:
        cased = title[i : i + len(name)]
        if cased != cased.lower():
            return cased
    if name != name.lower():
        return name
    return re.sub(r"(^|[\s\-'])(\w)", lambda m: m.group(1) + m.group(2).upper(), name)


def scrape_album(url: str, tree=None, gallery: bool = False) -> dict | None:
    if tree is None:
        url, tree = album_tree(url)
        if tree is None:
            return None
    result: dict = {"studio": {"name": "Zishy"}, "urls": [url]}

    title = tree.xpath("normalize-space(//header[@class='album-heading']/h1)")
    title = title or tree.xpath("normalize-space(//main//h1)")
    if title:
        result["title"] = title
    paragraphs = [
        p.text_content().strip()
        for p in tree.xpath("//div[@class='album-description']/p")
    ]
    if details := "\n\n".join(p for p in paragraphs if p):
        result["details"] = details
    if date := tree.xpath("string(//header[@class='album-heading']//time/@datetime)"):
        result["date"] = date
    if not gallery and (image := movie_thumb(tree)):
        result["image"] = image
    performers = [
        performer_name(a.text_content(), title)
        for a in tree.xpath("//nav[contains(@class, 'album-performers')]/a")
        if a.text_content().strip()
    ]
    if performers:
        result["performers"] = [{"name": p} for p in performers]
    return result


def movie_thumb(tree) -> str | None:
    poster = tree.xpath(
        "//section[contains(@class, 'album-videos')]//a[contains(@class, 'video-card')]/img/@src"
    )
    return absolute(poster[0]) if poster else None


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
    # Titles in search results can be cut short, so use the URL slug as well
    words = set(slug_words(album["url"]))
    words |= set(re.split(r"\W+", album["title"].lower()))
    words.discard("")
    score = 0
    for hint in hints:
        if hint.isdigit():
            # Part numbers tell "fancy-freest-1" from "fancy-freest-2"
            score += 3 if hint in words else 0
            continue
        hint = re.sub(r"\d+$", "", hint)  # nude5, high2
        if not hint:
            continue
        if hint in VIDEO_WORDS:
            score += 1 if album["video_only"] else 0
            continue
        score += max((word_score(hint, w) for w in words), default=0)
    return score


def ranked_candidates(
    tokens: list[str], videos: bool, min_words: int = 1
) -> list[dict]:
    """Albums matching the filename (only those with a video if asked), best first"""
    albums, hints = find_candidates(tokens, videos, min_words)
    for album in albums:
        album["score"] = hint_score(hints, album)
    albums.sort(key=lambda a: a["score"], reverse=True)
    log.debug(
        "Candidates: " + ", ".join(f"{a['title']} ({a['score']})" for a in albums)
    )
    return albums


def pick(albums: list[dict]) -> dict | None:
    """The best album, if the choice is clear"""
    if not albums:
        return None
    best = albums[0]
    tied = len(albums) > 1 and albums[1]["score"] == best["score"]
    if len(albums) == 1 or (best["score"] > 0 and not tied):
        return best
    return None


def existing_url(fragment: dict) -> str | None:
    for url in fragment.get("urls") or [fragment.get("url")]:
        if url and re.search(r"zishy\.com/(albums|videos)/", url):
            return url
    return None


def fragment_name(fragment: dict) -> str:
    files = fragment.get("files") or []
    path = files[0]["path"] if files else fragment.get("path") or ""
    name = path.replace("\\", "/").split("/")[-1]
    return name or fragment.get("title") or ""


def scene_from_fragment(fragment: dict) -> dict | None:
    if url := existing_url(fragment):
        log.debug(f"Scene already has a Zishy URL: {url}")
        return scrape_album(url)

    # Scene files are named like vonnie_bean_finale.mp4: the performer plus a
    # word that often has nothing to do with the album title
    name = fragment_name(fragment)
    if not (tokens := filename_tokens(name)):
        log.error("No filename or title to search with")
        return None

    # A one-word search matches unrelated files: "big" finds 48 albums
    videos = ranked_candidates(tokens, videos=True, min_words=2)
    if not videos:
        log.info(f"No Zishy album with a video matches '{name}'")
        return None
    if best := pick(videos):
        log.info(f"Matched '{name}' to {best['url']}")
        return scrape_album(best["url"])

    log.info(
        f"'{name}' could be any of {len(videos)} albums; "
        "use Zishy's search in the scrape dialog to pick one"
    )
    return None


def gallery_from_fragment(fragment: dict) -> dict | None:
    if url := existing_url(fragment):
        log.debug(f"Gallery already has a Zishy URL: {url}")
        return scrape_album(url, gallery=True)

    # Downloaded zips are named after the album's URL slug, either
    #   700882454-agos-firenze-waking-up-es-hard.zip (the number is not the album ID)
    #   jody-naitos-fancy-freest-1-2048.zip (the number is the image size)
    name = fragment_name(fragment)
    if not (tokens := filename_tokens(name)):
        log.error("No filename or title to search with")
        return None
    slugs = [tokens]
    if len(tokens) > 1 and re.fullmatch(r"\d{3,5}", tokens[-1]):
        slugs.insert(0, tokens[:-1])

    # Newer albums have no ID in their URL, so the slug may be the URL
    for slug in slugs:
        url = f"{BASE}/albums/{'-'.join(slug)}"
        res = session.get(url, timeout=30)
        if res.ok and "/albums/" in res.url:
            log.info(f"Matched '{name}' to {res.url}")
            return scrape_album(res.url, html.fromstring(res.content), gallery=True)

    albums, best = [], None
    for slug in slugs:
        albums = ranked_candidates(slug, videos=False, min_words=2)
        exact = [a for a in albums if slug_words(a["url"]) == slug]
        if best := (exact[0] if len(exact) == 1 else pick(albums)):
            break
    if best:
        log.info(f"Matched '{name}' to {best['url']}")
        return scrape_album(best["url"], gallery=True)

    log.info(f"No single Zishy album matches '{name}'")
    return None


def search_scenes(name: str) -> list[dict]:
    """Search results for the scrape dialog: the matching albums that have a video"""
    if not (tokens := filename_tokens(name)):
        return []
    return [
        {k: album[k] for k in ("title", "url", "date", "image") if album.get(k)}
        for album in ranked_candidates(tokens, videos=True)
    ]


if __name__ == "__main__":
    op, args = scraper_args()
    result = None
    match op, args:
        case "scene-by-url" | "scene-by-query-fragment", {"url": url} if url:
            result = scrape_album(url)
        case "gallery-by-url", {"url": url} if url:
            result = scrape_album(url, gallery=True)
        case "scene-by-fragment", fragment:
            result = scene_from_fragment(fragment)
        case "gallery-by-fragment", fragment:
            result = gallery_from_fragment(fragment)
        case "scene-by-name", {"name": name} if name:
            result = search_scenes(name)
        case _:
            log.error(f"Operation: {op}, arguments: {json.dumps(args)}")
            sys.exit(1)

    print(json.dumps(result))
