import json
import re
import sys
from typing import Any, cast
from urllib.parse import urljoin

from py_common import log
from py_common.deps import ensure_requirements
from py_common.proxy import StashRequests
from py_common.types import (
    Ethnicity,
    EyeColor,
    Gender,
    HairColor,
    ScrapedGroup,
    ScrapedPerformer,
    ScrapedScene,
    ScrapedTag,
)
from py_common.util import find_country, imperial_length_to_cm, lb_to_kg, scraper_args

ensure_requirements("lxml")
from lxml import html  # noqa: E402

GENDERS: dict[str, Gender] = {"Male": "MALE", "Female": "FEMALE"}

requests = StashRequests()


def gate_token(tree: html.HtmlElement) -> str:
    return tree.xpath(
        "string(//form[input[@name='_bb_gate']]/input[@name='csrf']/@value)"
    )


def fetch(url: str) -> html.HtmlElement | None:
    try:
        response = requests.get(url, timeout=10)
        response.raise_for_status()
        # The age gate is tied to the session, a preset cookie does not pass it
        if csrf := gate_token(html.fromstring(response.content)):
            response = requests.post(
                response.url,
                data={"_bb_gate": "1", "csrf": csrf, "age_confirm": "1"},
                timeout=10,
            )
            response.raise_for_status()
    # py_common.proxy raises a bare Exception once every backend has failed
    except Exception as e:  # noqa: BLE001
        log.error(f"Failed to fetch {url}: {e}")
        return None
    tree = html.fromstring(response.content)
    if gate_token(tree):
        log.error(f"Unable to pass the age gate for {url}")
        return None
    tree.make_links_absolute(base_url=response.url)
    return tree


def line_text(element: html.HtmlElement) -> str:
    return " ".join(element.text_content().split())


def multiline_text(element: html.HtmlElement) -> str:
    "Keeps <br> as line breaks, so <br><br> still separates paragraphs"
    # A private-use character marks each <br>: lxml rejects control characters
    for br in element.xpath(".//br"):
        br.tail = "" + (br.tail or "")
    lines = element.text_content().split("")
    return "\n".join(" ".join(line.split()) for line in lines).strip()


def first_text(tree: html.HtmlElement, xpath: str) -> str | None:
    return next((text for el in tree.xpath(xpath) if (text := line_text(el))), None)


def json_ld(tree: html.HtmlElement, kind: str) -> dict[str, Any]:
    for script in tree.xpath("//script[@type='application/ld+json']/text()"):
        try:
            data = json.loads(script)
        except json.JSONDecodeError:
            continue
        if isinstance(data, dict) and data.get("@type") == kind:
            return data
    return {}


def canonical(tree: html.HtmlElement) -> str | None:
    return tree.xpath("string(//link[@rel='canonical']/@href)") or None


def poster(tree: html.HtmlElement) -> str | None:
    # lxml does not count poster among the links it makes absolute
    if (
        src := tree.xpath("string(//video[contains(@class, 'scene-player')]/@poster)")
    ) and (base := canonical(tree)):
        return urljoin(base, src)
    return None


def tags(links: list[html.HtmlElement]) -> list[ScrapedTag]:
    return [{"name": name} for link in links if (name := line_text(link))]


def performers(links: list[html.HtmlElement]) -> list[ScrapedPerformer]:
    return [
        {"name": name, "urls": [href]}
        for link in links
        if (name := line_text(link)) and (href := link.get("href"))
    ]


def to_scraped_group(tree: html.HtmlElement) -> ScrapedGroup:
    group: ScrapedGroup = {}
    movie = json_ld(tree, "Movie")
    if name := first_text(tree, "//div[@class='movie-meta']/h1"):
        group["name"] = name
    if url := canonical(tree):
        group["urls"] = [url]
    if date := movie.get("datePublished"):
        group["date"] = date
    if minutes := re.fullmatch(r"PT(\d+)M", movie.get("duration") or ""):
        group["duration"] = str(int(minutes.group(1)) * 60)
    if synopsis := first_text(tree, "//div[@class='synopsis']"):
        group["synopsis"] = synopsis
    if studio := first_text(tree, "//a[@class='studio-pill']"):
        group["studio"] = {"name": studio}
    if categories := tags(
        tree.xpath("//div[@class='movie-meta']//a[contains(@href, '/category/')]")
    ):
        group["tags"] = categories
    if cover := poster(tree):
        group["front_image"] = cover
    return group


def to_scraped_scene(
    tree: html.HtmlElement, group: ScrapedGroup | None
) -> ScrapedScene:
    scene: ScrapedScene = {}
    if title := first_text(tree, "//div[@class='movie-meta']/h1"):
        scene["title"] = title
    if url := canonical(tree):
        scene["urls"] = [url]
    if details := first_text(tree, "//div[@class='synopsis']"):
        scene["details"] = details
    if cover := poster(tree):
        scene["image"] = cover
    if cast_list := performers(
        tree.xpath("//h3[normalize-space()='Performers']/following-sibling::div[1]/a")
    ):
        scene["performers"] = cast_list
    if categories := tags(
        tree.xpath("//h3[normalize-space()='Tags']/following-sibling::div[1]/a")
    ):
        scene["tags"] = categories
    if group:
        scene["groups"] = [group]
        # Scene pages carry neither, they come from the movie the scene belongs to
        if date := group.get("date"):
            scene["date"] = date
        if studio := group.get("studio"):
            scene["studio"] = studio
    return scene


def height(value: str) -> str:
    if cm := re.search(r"(\d+)\s*cm", value):
        return cm.group(1)
    return imperial_length_to_cm(value)


def to_scraped_performer(tree: html.HtmlElement) -> ScrapedPerformer | None:
    if not (name := first_text(tree, "//div[@class='performer-info']/h1")):
        return None
    performer: ScrapedPerformer = {"name": name}
    person = json_ld(tree, "Person")
    facts = {
        line_text(dt): line_text(dd)
        for dt in tree.xpath("//dl[@class='fact-grid']/dt")
        for dd in dt.xpath("following-sibling::dd[1]")
    }

    socials = [
        re.sub(r"\?refid=.*", "", href)
        for href in tree.xpath("//div[@class='social-row']/a/@href")
        # A referral link for the site's partner, not the performer's own page
        if "sheer.com" not in href
    ]
    if urls := [url for url in (canonical(tree), *socials) if url]:
        performer["urls"] = urls
    if gender := GENDERS.get(
        first_text(tree, "//div[@class='stat-secondary']/span[1]") or ""
    ):
        performer["gender"] = gender
    if birthdate := person.get("birthDate"):
        performer["birthdate"] = birthdate
    if country := find_country(facts.get("Birthplace", "")) or find_country(
        facts.get("Nationality", "")
    ):
        performer["country"] = country
    if ethnicity := facts.get("Ethnicity"):
        performer["ethnicity"] = cast(Ethnicity, ethnicity)
    if hair_color := facts.get("Hair"):
        performer["hair_color"] = cast(HairColor, hair_color)
    if eye_color := facts.get("Eyes"):
        performer["eye_color"] = cast(EyeColor, eye_color)
    if cm := height(facts.get("Height", "")):
        performer["height"] = cm
    if kg := lb_to_kg(facts.get("Weight", "")):
        performer["weight"] = kg
    # "36H Fake": the breast type is repeated in its own row
    if measurements := re.sub(r"\s+(Fake|Natural)$", "", facts.get("Measurements", "")):
        performer["measurements"] = measurements
    if (fake_tits := facts.get("Bust")) in ("Fake", "Natural"):
        performer["fake_tits"] = fake_tits
    if tattoos := facts.get("Tattoos"):
        performer["tattoos"] = tattoos
    if piercings := facts.get("Piercings"):
        performer["piercings"] = piercings
    if career := re.search(r"(\d{4})\s*-\s*(\d{4})?", facts.get("Career", "")):
        performer["career_start"] = career.group(1)
        if career_end := career.group(2):
            performer["career_end"] = career_end
    if (bio := tree.xpath("//div[@class='performer-info']/p[@class='text-soft']")) and (
        details := multiline_text(bio[0])
    ):
        performer["details"] = details
    if image := tree.xpath("string(//div[@class='photo']/img/@src)"):
        performer["images"] = [image]
    return performer


def group_from_url(url: str) -> ScrapedGroup | None:
    if (tree := fetch(url)) is None:
        return None
    return to_scraped_group(tree) or None


def scene_from_url(url: str) -> ScrapedScene | None:
    if (tree := fetch(url)) is None:
        return None
    movie_url = tree.xpath(
        "string(//div[@class='movie-meta']/div[@class='sub']/a[contains(@href, '/movie/')]/@href)"
    )
    return (
        to_scraped_scene(tree, group_from_url(movie_url) if movie_url else None) or None
    )


def performer_from_url(url: str) -> ScrapedPerformer | None:
    if (tree := fetch(url)) is None:
        return None
    return to_scraped_performer(tree)


if __name__ == "__main__":
    op, args = scraper_args()
    result = None
    match op, args:
        case "scene-by-url", {"url": url} if url:
            result = scene_from_url(url)
        case "group-by-url", {"url": url} if url:
            result = group_from_url(url)
        case "performer-by-url", {"url": url} if url:
            result = performer_from_url(url)
        case _:
            log.error(f"Operation: {op}, arguments: {json.dumps(args)}")
            sys.exit(1)
    print(json.dumps(result))
