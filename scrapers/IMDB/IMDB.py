import json
import re
import sys

from py_common import log
from py_common.proxy import stash_requests
from py_common.types import (
    PerformerSearchResult,
    ScrapedGroup,
    ScrapedPerformer,
    ScrapedScene,
)
from py_common.util import dig, scraper_args

API_URL = "https://caching.graphql.imdb.com/"
BASE_URL = "https://www.imdb.com"

HEADERS = {
    # The API answers 403 without the client name the site's own frontend sends
    "x-imdb-client-name": "imdb-web-next-localized",
    # Without a stated locale IMDB localises titles and release dates by the requesting IP
    "x-imdb-user-country": "US",
    "x-imdb-user-language": "en-US",
}

TITLE_QUERY = """
query Title($id: ID!) {
  title(id: $id) {
    id
    titleText { text }
    originalTitleText { text }
    releaseDate { year month day }
    plot { plotText { plainText } }
    primaryImage { url }
    genres { genres { text } }
    interests(first: 20) { edges { node { primaryText { text } } } }
    companyCredits(first: 1, filter: { categories: ["production"] }) {
      edges { node { company { companyText { text } } } }
    }
    directors: credits(first: 10, filter: { categories: ["director"] }) {
      edges { node { name { nameText { text } } } }
    }
    cast: credits(first: 50, filter: { categories: ["actor", "actress"] }) {
      edges { node { name { id nameText { text } } } }
    }
    runtime { seconds }
    ratingsSummary { aggregateRating }
  }
}
"""

NAME_QUERY = """
query Name($id: ID!) {
  name(id: $id) {
    id
    nameText { text }
    birthDate { dateComponents { year month day } }
    deathDate { dateComponents { year month day } }
    birthLocation { text }
    primaryProfessions { category { id } }
    bio { text { plainText } }
    primaryImage { url }
    height { measurement { value unit } }
    nickNames { displayableProperty { value { plainText } } }
    akas(first: 50) { edges { node { text } } }
    externalLinks(first: 20, filter: { categories: ["official"] }) {
      edges { node { url } }
    }
  }
}
"""

NAME_SEARCH_QUERY = """
query NameSearch($name: String!) {
  advancedNameSearch(
    first: 25
    constraints: {
      nameTextConstraint: { searchTerm: $name }
      explicitContentConstraint: { explicitContentFilter: INCLUDE_ADULT }
    }
  ) {
    edges {
      node {
        name {
          id
          nameText { text }
          primaryProfessions { category { text } }
          knownForV2(limit: 1) {
            credits { title { titleText { text } releaseYear { year } } }
          }
        }
      }
    }
  }
}
"""


def query(gql: str, **variables) -> dict:
    try:
        res = stash_requests.post(
            API_URL,
            json={"query": gql, "variables": variables},
            headers=HEADERS,
            timeout=15,
        )
    except Exception as e:  # noqa: BLE001 - py_common.proxy raises nothing more specific
        log.error(f"Request to IMDB failed: {e}")
        return {}
    if res.status_code != 200:
        log.error(f"HTTP {res.status_code} from IMDB: {res.text[:500]}")
        return {}
    body = res.json()
    if errors := body.get("errors"):
        log.error(f"IMDB query errors: {json.dumps(errors)}")
    return body.get("data") or {}


def nodes(connection) -> list[dict]:
    return [edge["node"] for edge in dig(connection, "edges") or [] if edge.get("node")]


def date_from_components(components) -> str | None:
    # Day and month are left null when unknown
    match dig(components, "year"), dig(components, "month"), dig(components, "day"):
        case int(year), int(month), int(day):
            return f"{year:04d}-{month:02d}-{day:02d}"
        case int(year), int(month), _:
            return f"{year:04d}-{month:02d}"
        case int(year), _, _:
            return f"{year:04d}"
        case _:
            return None


def format_duration(seconds: int) -> str:
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02d}:{seconds:02d}"


# IMDB writes birthplaces as e.g. "Toronto, Ontario, Canada"; stash's country
# field expects an ISO 3166-1 alpha-2 code. Unmapped countries pass through
# by name.
COUNTRY_CODES = {
    "usa": "US",
    "united states": "US",
    "puerto rico": "PR",
    "uk": "GB",
    "england": "GB",
    "scotland": "GB",
    "wales": "GB",
    "northern ireland": "GB",
    "ireland": "IE",
    "canada": "CA",
    "mexico": "MX",
    "brazil": "BR",
    "argentina": "AR",
    "chile": "CL",
    "colombia": "CO",
    "venezuela": "VE",
    "peru": "PE",
    "cuba": "CU",
    "france": "FR",
    "germany": "DE",
    "west germany": "DE",
    "east germany": "DE",
    "italy": "IT",
    "spain": "ES",
    "portugal": "PT",
    "netherlands": "NL",
    "belgium": "BE",
    "switzerland": "CH",
    "austria": "AT",
    "greece": "GR",
    "sweden": "SE",
    "norway": "NO",
    "denmark": "DK",
    "finland": "FI",
    "iceland": "IS",
    "poland": "PL",
    "czech republic": "CZ",
    "czechoslovakia": "CZ",
    "slovakia": "SK",
    "hungary": "HU",
    "romania": "RO",
    "bulgaria": "BG",
    "ukraine": "UA",
    "russia": "RU",
    "soviet union": "RU",
    "ussr": "RU",
    "estonia": "EE",
    "latvia": "LV",
    "lithuania": "LT",
    "croatia": "HR",
    "serbia": "RS",
    "yugoslavia": "RS",
    "slovenia": "SI",
    "australia": "AU",
    "new zealand": "NZ",
    "japan": "JP",
    "china": "CN",
    "hong kong": "HK",
    "taiwan": "TW",
    "south korea": "KR",
    "korea": "KR",
    "india": "IN",
    "pakistan": "PK",
    "thailand": "TH",
    "vietnam": "VN",
    "philippines": "PH",
    "indonesia": "ID",
    "malaysia": "MY",
    "singapore": "SG",
    "israel": "IL",
    "turkey": "TR",
    "iran": "IR",
    "egypt": "EG",
    "south africa": "ZA",
}


def country_from_location(location: str) -> str | None:
    country = location.split(",")[-1].strip()
    if not country:
        return None
    return COUNTRY_CODES.get(country.lower(), country)


def name_url(name_id: str) -> str:
    return f"{BASE_URL}/name/{name_id}/"


def title_url(title_id: str) -> str:
    return f"{BASE_URL}/title/{title_id}/"


def to_scraped_performer(name: dict) -> ScrapedPerformer:
    performer: ScrapedPerformer = {
        "name": name["nameText"]["text"],
        "urls": [name_url(name["id"])],
    }

    if birthdate := date_from_components(dig(name, "birthDate", "dateComponents")):
        performer["birthdate"] = birthdate

    if death_date := date_from_components(dig(name, "deathDate", "dateComponents")):
        performer["death_date"] = death_date

    # actress/actor credit category is the only gender signal IMDB exposes
    professions = [
        dig(p, "category", "id") for p in name.get("primaryProfessions") or []
    ]
    if "actress" in professions:
        performer["gender"] = "FEMALE"
    elif "actor" in professions:
        performer["gender"] = "MALE"

    if (birth_location := dig(name, "birthLocation", "text")) and (
        country := country_from_location(birth_location)
    ):
        performer["country"] = country

    if bio := dig(name, "bio", "text", "plainText"):
        performer["details"] = bio

    if image := dig(name, "primaryImage", "url"):
        performer["images"] = [image]

    performer["urls"].extend(
        url for link in nodes(name.get("externalLinks")) if (url := link.get("url"))
    )

    alias_texts = [
        dig(nick, "displayableProperty", "value", "plainText")
        for nick in name.get("nickNames") or []
    ] + [aka.get("text") for aka in nodes(name.get("akas"))]
    if aliases := sorted(
        {
            a.strip()
            for text in alias_texts
            if text
            for a in text.split(",")
            if a.strip()
        }
    ):
        performer["aliases"] = ", ".join(aliases)

    match dig(name, "height", "measurement"):
        case {"value": int(cm) | float(cm), "unit": "CENTIMETER"}:
            performer["height"] = str(round(cm))

    return performer


def performer_from_url(url: str) -> ScrapedPerformer | None:
    if not (name_id := re.search(r"nm\d+", url)):
        log.error(f"No IMDB name id in {url}")
        return None
    if not (name := dig(query(NAME_QUERY, id=name_id.group()), "name")) or not dig(
        name, "nameText", "text"
    ):
        log.error(f"Could not find performer {name_id.group()}")
        return None
    return to_scraped_performer(name)


def to_search_result(name: dict) -> PerformerSearchResult:
    result: PerformerSearchResult = {
        "name": name["nameText"]["text"],
        "urls": [name_url(name["id"])],
    }
    # Same hints IMDB shows under each search result, e.g. "Actor, The French Connection (1971)"
    credit = dig(name, "knownForV2", "credits", 0, "title", default={})
    known_for = dig(credit, "titleText", "text")
    if known_for and (year := dig(credit, "releaseYear", "year")):
        known_for = f"{known_for} ({year})"
    profession = dig(name, "primaryProfessions", 0, "category", "text")
    if hints := [hint for hint in (profession, known_for) if hint]:
        result["disambiguation"] = ", ".join(hints)
    return result


def performer_by_name(search: str) -> list[PerformerSearchResult]:
    data = query(NAME_SEARCH_QUERY, name=search)
    return [
        to_search_result(name)
        for node in nodes(dig(data, "advancedNameSearch"))
        if (name := node.get("name"))
        and name.get("id")
        and dig(name, "nameText", "text")
    ]


def fetch_title(url: str) -> dict | None:
    if not (title_id := re.search(r"tt\d+", url)):
        log.error(f"No IMDB title id in {url}")
        return None
    # Unknown ids still answer 200, with every field null
    if not (title := dig(query(TITLE_QUERY, id=title_id.group()), "title")) or not dig(
        title, "titleText", "text"
    ):
        log.error(f"Could not find title {title_id.group()}")
        return None
    return title


def tag_names(title: dict) -> list[str]:
    tags = [dig(i, "primaryText", "text") for i in nodes(title.get("interests"))]
    tags += [g.get("text") for g in dig(title, "genres", "genres") or []]
    unique_tags: dict[str, str] = {}
    for tag in tags:
        if tag:
            unique_tags.setdefault(tag.lower(), tag)
    return list(unique_tags.values())


def director_names(title: dict) -> list[str]:
    return [
        director
        for credit in nodes(title.get("directors"))
        if (director := dig(credit, "name", "nameText", "text"))
    ]


def studio_name(title: dict) -> str | None:
    return next(
        (
            studio
            for credit in nodes(title.get("companyCredits"))
            if (studio := dig(credit, "company", "companyText", "text"))
        ),
        None,
    )


def to_scraped_scene(title: dict) -> ScrapedScene:
    name = title["titleText"]["text"]
    url = title_url(title["id"])
    scene: ScrapedScene = {
        "title": name,
        "code": title["id"],
        "urls": [url],
        "groups": [{"name": name, "urls": [url]}],
    }
    if date := date_from_components(title.get("releaseDate")):
        scene["date"] = date
    if details := dig(title, "plot", "plotText", "plainText"):
        scene["details"] = details
    if image := dig(title, "primaryImage", "url"):
        scene["image"] = image
    if studio := studio_name(title):
        scene["studio"] = {"name": studio}
    if directors := director_names(title):
        scene["director"] = ", ".join(directors)
    if tags := tag_names(title):
        scene["tags"] = [{"name": tag} for tag in tags]
    performers: list[ScrapedPerformer] = [
        {"name": performer, "urls": [name_url(cast["name"]["id"])]}
        for cast in nodes(title.get("cast"))
        if (performer := dig(cast, "name", "nameText", "text"))
    ]
    if performers:
        scene["performers"] = performers
    return scene


def to_scraped_group(title: dict) -> ScrapedGroup:
    name = title["titleText"]["text"]
    group: ScrapedGroup = {"name": name, "urls": [title_url(title["id"])]}
    if date := date_from_components(title.get("releaseDate")):
        group["date"] = date
    if synopsis := dig(title, "plot", "plotText", "plainText"):
        group["synopsis"] = synopsis
    if image := dig(title, "primaryImage", "url"):
        group["front_image"] = image
    if studio := studio_name(title):
        group["studio"] = {"name": studio}
    if directors := director_names(title):
        group["director"] = ", ".join(directors)
    if tags := tag_names(title):
        group["tags"] = [{"name": tag} for tag in tags]
    if (
        original_title := dig(title, "originalTitleText", "text")
    ) and original_title != name:
        group["aliases"] = original_title
    if rating := dig(title, "ratingsSummary", "aggregateRating"):
        group["rating"] = str(rating)
    if seconds := dig(title, "runtime", "seconds"):
        group["duration"] = format_duration(seconds)
    return group


if __name__ == "__main__":
    op, args = scraper_args()
    result = None
    match op, args:
        case "performer-by-url", {"url": url} if url:
            result = performer_from_url(url)
        case "performer-by-name", {"name": name} if name:
            result = performer_by_name(name)
        case "scene-by-url", {"url": url} if url:
            result = (title := fetch_title(url)) and to_scraped_scene(title)
        case "group-by-url" | "movie-by-url", {"url": url} if url:
            result = (title := fetch_title(url)) and to_scraped_group(title)
        case _:
            log.error(f"Operation: {op}, arguments: {json.dumps(args)}")
            sys.exit(1)
    print(json.dumps(result))
