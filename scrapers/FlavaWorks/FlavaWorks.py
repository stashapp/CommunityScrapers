import json
import re
import sys
from datetime import datetime
from typing import Any
from urllib.parse import urljoin, urlparse

from py_common import log
from py_common.deps import ensure_requirements
from py_common.types import ScrapedPerformer, ScrapedScene, ScrapedStudio
from py_common.util import is_own_url, scraper_args

ensure_requirements("requests", "lxml")
import requests  # noqa: E402
from lxml import html  # noqa: E402

NETWORK: ScrapedStudio = {"name": "FlavaWorks Entertainment"}
SITES = {
    "www.rawrods.com": "Raw Rods",
    "www.thugboy.com": "Thug Boy",
    "www.cocodorm.com": "Cocodorm",
    "www.mixitupboy.com": "Mix It Up Boy",
    "www.papicock.com": "Papi Cock",
    "www.rawrio.com": "Raw Rio",
    "www.flavamen.com": "FlavaMen",
    # All-access hub with its own release dates and edits of the subsites' scenes
    "www.flavaflix.com": "FlavaFlix",
}

session = requests.Session()


def host_of(url: str) -> str:
    host = urlparse(url).netloc.lower()
    return host if host.startswith("www.") else f"www.{host}"


def scene_id(url: str) -> str | None:
    return (match := re.search(r"/scene/(\d+)", url)) and match.group(1)


def fetch(url: str) -> html.HtmlElement | None:
    try:
        response = session.get(url, timeout=(3, 15))
        # Laravel age gate: the encrypted age_verified cookie it sets is per domain
        if gate := html.fromstring(response.content).xpath(
            "//form[contains(@action, '/age-gate/confirm')]"
        ):
            form = gate[0]
            response = session.post(
                urljoin(url, form.get("action")),
                data={
                    i.get("name"): i.get("value") for i in form.xpath(".//input[@name]")
                },
                timeout=(3, 15),
            )
    except requests.RequestException as e:
        log.error(f"Failed to fetch '{url}': {e}")
        return None
    if response.status_code != 200:
        log.debug(f"Fetching '{url}' returned status {response.status_code}")
        return None
    return html.fromstring(response.content)


def search(host: str, query: str) -> list[dict[str, Any]]:
    try:
        response = session.get(
            f"https://{host}/api/search/scenes", params={"q": query}, timeout=(3, 15)
        )
        return response.json().get("results", [])
    except (requests.RequestException, ValueError) as e:
        log.warning(f"Searching {host} for '{query}' failed: {e}")
        return []


def to_seconds(runtime: str) -> int | None:
    if not re.fullmatch(r"\d+(:\d+){1,2}", runtime):
        return None
    seconds = 0
    for part in runtime.split(":"):
        seconds = seconds * 60 + int(part)
    return seconds


def details_text(block: html.HtmlElement) -> str:
    for br in block.xpath(".//br"):
        br.tail = "\n" + (br.tail or "")
    if paragraphs := block.xpath("./p"):
        text = "\n\n".join(p.text_content().strip() for p in paragraphs)
    else:
        text = block.text_content()
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def meta_value(tree: html.HtmlElement, label: str) -> str:
    return tree.xpath(
        f"string(//div[@class='meta-item'][span[@class='meta-label']='{label}']"
        "/span[contains(@class, 'meta-value')])"
    ).strip()


def studio_of(host: str) -> ScrapedStudio:
    return {"name": name, "parent": NETWORK} if (name := SITES.get(host)) else NETWORK


def parse_scene(tree: html.HtmlElement, url: str) -> ScrapedScene:
    scene: ScrapedScene = {"studio": studio_of(host_of(url))}
    canonical = next(iter(tree.xpath("//meta[@property='og:url']/@content")), url)
    scene["urls"] = [canonical]
    if title := tree.xpath("string(//h1[@class='scene-title'])").strip():
        scene["title"] = title
    if code := scene_id(canonical):
        scene["code"] = code
    if released := meta_value(tree, "Released"):
        try:
            scene["date"] = datetime.strptime(released, "%B %d, %Y").strftime(
                "%Y-%m-%d"
            )
        except ValueError:
            log.warning(f"Unrecognised release date '{released}'")
    if (runtime := to_seconds(meta_value(tree, "Runtime"))) and runtime >= 10:
        scene["duration"] = runtime
    if (description := tree.xpath("//div[@class='scene-description']")) and (
        details := details_text(description[0])
    ):
        scene["details"] = details
    if image := tree.xpath("//meta[@property='og:image']/@content"):
        scene["image"] = image[0]
    if performers := [
        ScrapedPerformer(name=name, urls=[urljoin(canonical, chip.get("href"))])
        for chip in tree.xpath("//a[@class='performer-chip']")
        if (name := chip.xpath("string(span[@class='performer-name'])").strip())
    ]:
        scene["performers"] = performers
    return scene


def scene_from_url(url: str) -> ScrapedScene | None:
    if not (sid := scene_id(url)):
        log.error(f"No scene id in '{url}'")
        return None
    # Members area links need a login, the public page has the same scene
    url = f"https://{host_of(url)}/scene/{sid}"
    if (tree := fetch(url)) is None:
        log.error(f"Could not load '{url}'")
        return None
    if not tree.xpath("//h1[@class='scene-title']"):
        log.error(f"No scene found on '{url}'")
        return None
    return parse_scene(tree, url)


def scene_search(query: str) -> list[ScrapedScene]:
    results: list[ScrapedScene] = []
    for host in SITES:
        for hit in search(host, query):
            if not (sid := str(hit.get("id", ""))):
                continue
            result: ScrapedScene = {
                "title": hit.get("name", "").strip(),
                "urls": [f"https://{host}/scene/{sid}"],
                "code": sid,
                "image": f"https://{host}/og/s/{sid}.jpg",
                "studio": studio_of(host),
            }
            if performers := [
                p.strip() for p in hit.get("meta", "").split(",") if p.strip()
            ]:
                result["performers"] = [ScrapedPerformer(name=p) for p in performers]
            results.append(result)
    return results


def scene_from_fragment(fragment: dict[str, Any]) -> ScrapedScene | None:
    urls = [fragment.get("url"), *(fragment.get("urls") or [])]
    if url := next((u for u in urls if u and is_own_url(u) and scene_id(u)), None):
        return scene_from_url(url)
    log.error("No FlavaWorks scene URL in the fragment")
    return None


if __name__ == "__main__":
    op, args = scraper_args()
    result = None
    match op, args:
        case "scene-by-url", {"url": url} if url:
            result = scene_from_url(url)
        case "scene-by-name", {"name": name} if name:
            result = scene_search(name)
        case "scene-by-fragment" | "scene-by-query-fragment", args:
            result = scene_from_fragment(args)
        case _:
            log.error(f"Operation: {op}, arguments: {json.dumps(args)}")
            sys.exit(1)

    print(json.dumps(result))
