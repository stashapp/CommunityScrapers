import json
import os
import re
import socket
import sys
from base64 import b64encode
from typing import Any
from urllib.parse import quote

import py_common.log as log
from py_common.deps import ensure_requirements
from py_common.types import ScrapedPerformer
from py_common.util import scraper_args

ensure_requirements("lxml", "cloudscraper")
import cloudscraper
from lxml import etree

scraper = cloudscraper.create_scraper()

# Cloudflare puts a JavaScript challenge in front of search_result.php (the
# performer pages themselves are served directly). cloudscraper cannot solve
# it, so challenged requests are routed through FlareSolverr when one is
# reachable. Override the location with the FLARESOLVERR_URL env var.
FLARESOLVERR_TIMEOUT_MS = 60000


def _resolve_flaresolverr_url() -> str | None:
    if env_url := os.environ.get("FLARESOLVERR_URL"):
        return env_url
    for host in ("localhost", "flaresolverr", "host.docker.internal"):
        try:
            with socket.create_connection((host, 8191), timeout=2):
                return f"http://{host}:8191/v1"
        except OSError:
            continue
    return None


FLARESOLVERR_URL = _resolve_flaresolverr_url()


class Response:
    def __init__(self, text: str, url: str, status_code: int):
        self.text = text
        self.url = url
        self.status_code = status_code


def _is_challenge(response) -> bool:
    return response.status_code in (403, 503) and (
        "cf-mitigated" in response.headers or "Just a moment" in response.text
    )


def fetch(url: str) -> Response | None:
    response = scraper.get(url)
    log.debug(f"{response.status_code} {url}")
    if not _is_challenge(response):
        return Response(response.text, response.url, response.status_code)

    if FLARESOLVERR_URL is None:
        log.error(
            "Cloudflare challenge on request and no FlareSolverr instance reachable "
            "(set FLARESOLVERR_URL or run FlareSolverr on port 8191)"
        )
        return None

    log.debug(f"Cloudflare challenge, retrying through FlareSolverr at {FLARESOLVERR_URL}")
    try:
        reply = scraper.post(
            FLARESOLVERR_URL,
            json={"cmd": "request.get", "url": url, "maxTimeout": FLARESOLVERR_TIMEOUT_MS},
            timeout=FLARESOLVERR_TIMEOUT_MS / 1000 + 10,
        ).json()
    except Exception as e:
        log.error(f"FlareSolverr request failed: {e}")
        return None
    if reply.get("status") != "ok" or "solution" not in reply:
        log.error(f"FlareSolverr error: {reply.get('message', 'unknown')}")
        return None
    solution = reply["solution"]
    return Response(solution["response"], solution["url"], solution["status"])

XPATHS = {
    "birthdate": "//span[text()='生年月日']/../p/text()",
    "career": "//span[text()='AV出演期間']/../p/text()",
    "debut": "//span[text()='デビュー作品']/../p/text()",
    "url": "//meta[@property='og:url']/@content",
    # "id": '//form[@class="add_favorite"]/@action',
    "image": "//div[@class='act-area']/div[@class=\"thumb\"]/img/@src",
    "instagram": (
        "//span[text()='ブログ']/../p/a[contains(@href,'instagram.com')]/@href"
    ),
    "measurements": (
        "//span[text()='サイズ']/../p/a/@href|//span[text()='サイズ']/../p/text()"
    ),
    "h1_kanji": '//section[@class="main-column details"]/h1/text()',
    "h1_romaji": '//section[@class="main-column details"]/h1/span/text()',
    "aliases": "//section[@class=\"main-column details\"]/h1/text()|//span[text()='別名']/following-sibling::p/text()",
    "origin": "//span[text()='出身地']/../p/a/text()",
    "name": '//section[@class="main-column details"]/h1/span/text()',
    "search_url": '../h2[@class="ttl"]/a/@href',
    "search": '//p[@class="furi"]',
    "twitter": (
        "//span[text()='ブログ']/../p/a[contains(@href,'twitter.com')]/@href|//span[text()='ブログ']/../p/a[contains(@href,'x.com')]/@href"
    ),
}

REGEXES = {
    # https://regex101.com/r/9k2GXw/5
    "alias": r"(?P<kanji>[^\x29\uFF09]+?)(?P<studio>[\x28\uFF08\u3010][^\x29\uFF09\u3011]+(?:[\x29\uFF09\u3011]))?\s[\x28\uFF08](?P<katakana>\w+)?\s+/\s(?P<romanized>[a-z-A-Z ]+)?[\x29\uFF09]",
    "id": r"\d+",
    "birthdate": r"(?P<year>\d{4})年(?P<month>\d{2})月(?P<day>\d{2})日",
    # https://regex101.com/r/FSqv0L/1
    "career": (
        r"(?P<start>\d{4})年?(?:\d+月)? ?(?:\d+)?日?[-~]? ?(?:(?P<end>\d+)?)?年?"
    ),
    "measurements": (
        r"(?<=T)(?P<height>\d+)? / B(?P<bust>\d+)\([^=]+=(?P<cup>\w+)\) / W(?P<waist>\d+) / H(?P<hip>\d+)"
    ),
    "url": r"https://www.minnano-av.com/actress\d+.html",
}

FORMATS = {
    "image": "https://www.minnano-av.com{IMAGE_URL_FRAGMENT}",
    "url": "https://www.minnano-av.com/actress{PERFORMER_ID}.html",
}


def reverse_first_last_name(performer_name):
    return " ".join(reversed(performer_name.split(" ")))


def convert_to_halfwidth(input: str) -> str:
    """Convert full-width characters to half-width."""
    fullwidth_range = range(0xFF01, 0xFF5E + 1)
    fullwidth_to_halfwidth_dict = {
        chr(fw_char): chr(fw_char - 0xFEE0) for fw_char in fullwidth_range
    }
    halfwidth_str = "".join(
        fullwidth_to_halfwidth_dict.get(char, char) for char in input
    )
    return halfwidth_str


def cm_to_inches(centimeters: int) -> int:
    return int(f"{centimeters / 2.54:.0f}")


def convert_bra_jp_to_us(jp_size: str) -> str:
    """
    Converts bra size from Japanese to US size.
    First it looks up the whole size in predefined chart,
    and if that fails:
        1. Band size is calculated manually.
        2. Cup size is looked up in another chart.
            1. If that fails as well, the Japanese cup size is used.
    References:
        * https://www.petitecherry.com/pages/size-guide
        * https://japanrabbit.com/blog/japanese-clothing-size-chart/
    """
    predefined_conversion_chart = {
        "65A": "30AA",
        "65B": "30A",
        "65C": "30B",
        "65D": "30C",
        "65E": "30D",
        "65F": "30E",
        "70A": "32AA",
        "70B": "32A",
        "70C": "32B",
        "70D": "32C",
        "70E": "32D",
        "70F": "32E",
        "70G": "32F",
        "70H": "32F",
        "70I": "32G",
        "75A": "34AA",
        "75B": "34A",
        "75C": "34B",
        "75D": "34C",
        "75E": "34D",
        "75F": "34E",
        "75G": "32E",
        "75H": "34F",
        "75I": "34G",
        "80B": "36A",
        "80C": "36B",
        "80D": "36C",
        "80E": "36D",
        "80F": "36E",
        "80G": "36E",
        "80H": "36F",
        "80I": "36G",
        "85C": "38B",
        "85D": "38C",
        "85E": "38D",
        "85F": "38E",
        "85G": "38E",
        "85H": "38F",
        "90D": "40C",
        "90E": "40D",
        "90F": "40E",
        "90G": "40E",
        "90H": "40F",
        "90I": "40G",
        "95E": "42C",
        "95F": "42E",
        "95G": "42E",
        "95H": "42F",
        "95I": "42G",
        "100E": "44D",
        "100F": "44E",
        "100G": "44E",
        "100H": "44F",
    }
    cup_conversion_chart = {
        "A": "AA",
        "B": "A",
        "C": "B",
        "D": "C",
        "F": "DD",
        "G": "D",
        "H": "F",
        "I": "G",
        "J": "H",
        "K": "I",
    }

    converted_size = predefined_conversion_chart.get(jp_size, None)

    if converted_size is None:
        band_size = int(jp_size[:-1])
        cup_size = jp_size[-1]
        converted_size = (
            f"{cm_to_inches(band_size)}{cup_conversion_chart.get(cup_size, cup_size)}"
        )
    return converted_size


def get_xpath_result(tree: Any, xpath_string: str) -> str | list[str] | None:
    _result = tree.xpath(xpath_string)
    if _result == []:
        return None
    elif len(_result) == 1:
        return _result[0]
    else:
        return _result


def performer_by_url(url, lang="EN"):
    request = fetch(url)
    if request is None:
        return None

    tree = etree.HTML(request.text)

    scrape = {}
    aliases = set()

    JAPANESE = True

    kanji_name = None
    if origin_result := get_xpath_result(tree, XPATHS["origin"]):
        if origin_result == "海外":
            JAPANESE = False

    if h1_kanji_xpath_result := get_xpath_result(tree, XPATHS["h1_kanji"]):
        # \u3010 is 【
        if "\u3010" in h1_kanji_xpath_result:
            kanji_name, _ = h1_kanji_xpath_result.split("\u3010")
        else:
            kanji_name = h1_kanji_xpath_result

    if h1_romaji_xpath_result := get_xpath_result(tree, XPATHS["h1_romaji"]):
        _, romanized_name = h1_romaji_xpath_result.split(" / ")
        if JAPANESE:
            romanized_name = reverse_first_last_name(romanized_name)

    if lang == "JP":
        if kanji_name != "":
            scrape["name"] = kanji_name
        else:
            log.debug("Kanji name XPath matched, but no value found.")
        aliases.add(romanized_name)
    else:
        if kanji_name != "":
            aliases.add(kanji_name)
        else:
            log.debug("Kanji name XPath matched, but no value found.")
        scrape["name"] = romanized_name

    if aliases_xpath_result := get_xpath_result(tree, XPATHS["aliases"]):
        for alias in aliases_xpath_result:
            if match := re.match(REGEXES["alias"], alias):
                aliases.add(match.group("kanji"))
                try:
                    if JAPANESE:
                        aliases.add(reverse_first_last_name(match.group("romanized")))
                    else:
                        aliases.add(match.group("romanized"))
                except:
                    pass

    aliases.discard(scrape["name"])  # Remove performer name from aliases list

    scrape["urls"] = []

    if self_url_result := get_xpath_result(tree, XPATHS["url"]):
        if self_url_result:
            scrape["urls"].append(self_url_result)
        else:
            log.debug("URL XPath matched, but no value found.")

    if twitter_url_result := get_xpath_result(tree, XPATHS["twitter"]):
        if twitter_url_result:
            scrape["urls"].append(twitter_url_result)
        else:
            log.debug("Twitter XPath matched, but no value found.")

    if instagram_url_result := get_xpath_result(tree, XPATHS["instagram"]):
        if instagram_url_result:
            scrape["urls"].append(instagram_url_result)
        else:
            log.debug("Instagram XPath matched, but no value found.")

    if birthdate_result := get_xpath_result(tree, XPATHS["birthdate"]):
        if match := re.search(
            REGEXES["birthdate"], convert_to_halfwidth(birthdate_result[0])
        ):
            scrape["birthdate"] = (
                match["year"] + "-" + match["month"] + "-" + match["day"]
            )
        else:
            log.debug("Birthday XPath matched, but no value found.")

    if measurements_result := get_xpath_result(tree, XPATHS["measurements"]):
        combined = "".join(measurements_result)
        if match := re.search(REGEXES["measurements"], convert_to_halfwidth(combined)):
            if lang == "JP":
                scrape["measurements"] = (
                    f"{match['bust']}{match['cup']}-{match['waist']}-{match['hip']}"
                )
            else:
                waist_in_inches, hip_in_inches = [
                    cm_to_inches(int(measurement))
                    for measurement in [match["waist"], match["hip"]]
                ]

                bra_size = convert_bra_jp_to_us(f"{match['bust']}{match['cup']}")

                scrape["measurements"] = f"{bra_size}-{waist_in_inches}-{hip_in_inches}"
            if match["height"] is not None:
                scrape["height"] = match["height"]
        else:
            log.debug("Measurements XPath matched, but no value found.")

    if career_result := get_xpath_result(tree, XPATHS["career"]):
        clean_career_result = convert_to_halfwidth(career_result).replace(" ", "")
        if match := re.match(REGEXES["career"], clean_career_result):
            groups = match.groups()
            start = match["start"] + "-" if groups[0] is not None else ""
            end = match["end"] if groups[1] is not None else ""
            scrape["career_length"] = start + end
        else:
            log.debug("Career debut XPath matched, but no value found.")

    elif debut_result := get_xpath_result(tree, XPATHS["debut"]):
        if match := re.search(REGEXES["career"], convert_to_halfwidth(debut_result)):
            groups = match.groups()
            scrape["career_length"] = (
                f"{match['start'] if groups[0] is not None else ''}-{match['end'] if groups[1] is not None else ''}"
            )
        else:
            log.debug("Career debut XPath matched, but no value found.")

    if image_result := get_xpath_result(tree, XPATHS["image"]):
        clean_url_fragment = str.replace(image_result, "?newav", "")
        if clean_url_fragment != "":
            image_url = str.format(
                FORMATS["image"], IMAGE_URL_FRAGMENT=clean_url_fragment
            )
            b64img_bytes = b64encode(scraper.get(image_url).content).decode("utf-8")
            scrape["images"] = [f"data:image/jpeg;base64,{b64img_bytes}"]
        else:
            log.debug("Image XPath matched, but no value found.")

    aliases.discard(None)
    sorted_aliases = sorted(aliases)
    pattern = re.compile(r"^(.+?)\s*\((.+?)\)$")

    split_aliases = [
        part
        for alias in sorted_aliases
        for m in [pattern.match(alias)]
        for part in (m.groups() if m else (alias,))
    ]

    scrape["aliases"] = ", ".join(split_aliases)
    if JAPANESE:
        scrape["country"] = "Japan"
        scrape["ethnicity"] = "Asian"
        scrape["hair_color"] = "Black"
        scrape["eye_color"] = "Brown"
    scrape["gender"] = "Female"

    return scrape


def performer_by_name(name: str, lang="EN", retry=True) -> list[ScrapedPerformer]:
    queryURL = f"https://www.minnano-av.com/search_result.php?search_scope=actress&search_word={quote(name)}"

    result = fetch(queryURL)
    if result is None:
        return []
    tree = etree.HTML(result.text)

    if re.search(REGEXES["url"], result.url):
        return [{"name": name, "urls": [result.url]}]
    elif search_result := get_xpath_result(tree, XPATHS["search"]):
        performer_list = []
        if not isinstance(search_result, list):
            search_result = [search_result]

        for node in search_result:
            node_value = (node.text or "").strip()
            if " / " not in node_value:
                continue

            _, romanized_name = node_value.split(" / ")
            performer: ScrapedPerformer = {"name": romanized_name}
            if url_result := get_xpath_result(node, XPATHS["search_url"]):
                if isinstance(url_result, list):
                    url_result = url_result[0]
                url = ""
                if match := re.search(REGEXES["id"], url_result):
                    url = str.format(FORMATS["url"], PERFORMER_ID=match[0])
                performer["urls"] = [url]
            performer_list.append(performer)
        return performer_list

    if not retry:
        return []

    modified_name = reverse_first_last_name(name)
    return performer_by_name(modified_name, lang=lang, retry=False)


if __name__ == "__main__":
    op, args = scraper_args(prog="Minnano-AV")
    result = None
    log.debug(f"{op}: {json.dumps(args)}")
    lang = "JP" if "JP" in args.get("extra", []) else "EN"
    match op, args:
        case "performer-by-url", {"url": url}:
            result = performer_by_url(url, lang)
        case "performer-by-name", {"name": name}:
            result = performer_by_name(name, lang)
        case "performer-by-fragment", {"url": url}:
            result = performer_by_url(url, lang)
        case _:
            log.error(f"Unknown operation {op}")
            sys.exit(1)

    print(json.dumps(result))
