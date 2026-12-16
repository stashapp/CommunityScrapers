import json
import re
import sys
from datetime import UTC, date, datetime
from urllib.parse import urlencode, urlparse

from py_common import log
from py_common.cache import cache_to_disk
from py_common.deps import ensure_requirements
from py_common.types import ScrapedPerformer, ScrapedScene, ScrapedStudio, ScrapedTag
from py_common.util import dig, scraper_args

ensure_requirements("requests")
import requests

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:79.0) Gecko/20100101 Firefox/79.0"
)
KEY_TTL = 60 * 60 * 24

# The API answers on two different methods depending on the URL shape:
# /scene/<contentId> is content.load, /product/<productId> is the platform's clip store
# which needs Store.getProductList instead: both return the same objects
STORE_FIELDS = (
    "contentProduct.contentId.title",
    "contentProduct.contentId.description",
    "contentProduct.contentId.tags.alias",
    "contentProduct.contentId.sites.publishDate",
    "contentProduct.contentId._resources.primary.url",
)

studio_map = {
    "aikoprincess": "Aiko Moe",
    "amberlilyshow": "Amber Lily Show",
    "amberspanks": "Amber Spanks",
    "americankitten": "American Kitten",
    "anastasiagree": "Anastasia Gree",
    "anisyia.xxx": "Anisyia XXX",
    "annaclaireclouds.site": "Anna Claire Clouds",
    "antonioclemens": "Antonio Clemens",
    "arabellesplayground": "Arabelle's Playground",
    "arinna-cum": "Arinna Cum",
    "aussiexxxhookups": "Aussie XXX HookUps",
    "avgguyporn": "AVGGUYPORN",
    "backalleytoonzonline": "Backalleytoonzonline",
    "bhalasada": "Bhala Sada",
    "bigjohnnyxxx": "Big Johnny XXX",
    "blackmoneyerotica": "Black Money Erotica",
    "blackpynk": "Black Pynk",
    "bohonude.art": "Boho Nude Art",
    "brandonlh": "Brandon Lee Harrington",
    "brianaleecams": "Briana Lee Cams",
    "brookelynnebriar": "Brookelynne Briar",
    "candymay": "Candy May",
    "carlhubaygay.xxx": "Carl Hubay Gay",
    "chriscardioxxx": "ChrisCardioXXX",
    "claradeemembers": "Clara Dee Members",
    "clubmaseratixxx": "Club Maserati XXX",
    "cospimps": "Cospimps",
    "cumtrainer": "Britney Swallows",
    "danidaniels": "Dani Daniels",
    "darkwetdreemz": "DarkWetDreemz",
    "deepsmashmedia": "Deep Smash Media",
    "denudeart": "DenudeArt",
    "dillionation": "Dillio Nation",
    "elouiseplease": "ElouisePlease",
    "erinelectra": "Erin Electra",
    "erospiration": "Erospiration",
    "eroticcecelia": "Erotic Cecelia",
    "euroslut.club": "Euro Slut",
    "facialcasting": "Facial Casting",
    "fallinlovia": "Fall In Lovia",
    "francescomalcom": "Francesco Malcom",
    "getyourkneesdirty": "Get Your Knees Dirty",
    "ginagerson.xxx": "Gina Gerson",
    "girlsgonewirelesss": "girlsgonewireless",
    "glamourbunnies": "Glamour Bunnies",
    "goddessdiane": "Diane Andrews",
    "hansthehornygrandpa": "Hans The Horny Grandpa",
    "hektekdesires": "Hektek Desires",
    "hentacles": "Hentacles",
    "honeybarefeet": "Miss Honey Barefeet",
    "hurricanefury": "Hurricane Fury",
    "immoralfantasy": "Immoral Fantasy",
    "irenerouse": "Irene Rouse",
    "jenysmith.net": "Jeny Smith",
    "jerkoffwithme": "Jerk Off With Me",
    "kacytgirl": "Sexy Kacy",
    "katrinporto": "Katrin Porto",
    "katya-clover": "Katya Clover",
    "kinkyrubberworld": "Kinky Rubber World",
    "klubkelli": "Klub Kelli",
    "krisskiss": "Kriss Kiss",
    "kyleenash": "Kylee Nash",
    "lasublimexxx": "La Sublime",
    "lilcandy": "LilCandy",
    "lilumoon": "Lilu Moon",
    "lilychey": "Lily Chey",
    "lisariveraxo": "LisaRiveraXO",
    "lonelymeow": "LonelyMeow",
    "lornablu.net": "Lorna Blu",
    "lynnasexworld": "Lynna Sex World",
    "masculinejason": "Masculine Jason",
    "melenamariarya": "Melena Maria Rya",
    "miamaffia.xxx": "MiaMaffia.XXX",
    "missraquel": "MissRaquel",
    "monstermalesprod": "MonsterMales",
    "mugursworld": "Mugur Porn",
    "mylifeinmiami": "My Life In Miami",
    "nancyace": "Nancy Ace",
    "nataliek.xxx": "Natalie K",
    "natashanice": "Natasha Nice",
    "naughty-lada": "Naughty Lada",
    "naughtycolombia": "Naughty Colombia",
    "niarossxxx": "Nia Ross XXX",
    "nikkojordan": "Nikko Jordan",
    "niksindian": "Niks Indian",
    "old.wondershemale": "WonderShemale",
    "onedomproductions": "One Dom Productions",
    "oopsmodels": "oopsmodels",
    "openlegsxxx": "Open Legs",
    "pastelgoddess": "PastelGoddess",
    "peccatriciproduzioni": "Pecca Trici Produzioni",
    "peghim": "Peg Him",
    "pelonasquirterqueen": "Pelona Squirter Queen",
    "pennybarber": "PennyBarber",
    "pervsmilfsnteens": "Perv Milf and Teens",
    "platinumpuzzy.net": "Platinum Puzzy",
    "porntugal": "Porntugal",
    "povprofessor": "POVProfessor",
    "psychohenessy": "Henessy",
    "puremolly": "Molly Pills",
    "pvgirls": "Porn Valley Girls",
    "realagent.xxx": "Real Agent",
    "rebeccalordproductions": "Rebecca Lord Productions",
    "redbottomxxx": "Red Bottom Productions",
    "rexringoxxx.xxx": "Rex Ringo",
    "ricporter.tv": "Ric Porter",
    "rosella-extrem": "Rosella Extrem",
    "sabrinasabrokporn": "Sabrina Sabrok Porn",
    "sallydangeloxxx": "City Girlz",
    "sam38g": "Samantha 38G",
    "samantalily.xxx": "Samanta Lily",
    "santalatina": "Santalatina",
    "sexyninarivera": "Sexy Nina Rivera",
    "shalinadevine": "Shalina Devine",
    "shootingstar4u.me": "Orgasmic Shooting Star",
    "sirberusssanctum.net": "Sir Berus's Sanctum",
    "sirenafox": "sirenafox",
    "slobjobz": "Slobjobz",
    "sluttywildthing": "Slutty Wild Thing",
    "southerncumsluts": "Southern Cum Sluts",
    "stefolino": "Stefolino",
    "sukmydick": "SukMyDick",
    "tahliaparis": "Tahlia Paris",
    "tanyatate.xxx": "Tanya Tate",
    "theamofficial": "Ass Monkey",
    "thejerkygirls": "Jerky Girls",
    "thelionxxx": "THE LION XXX",
    "thepetiteprofessorxxx": "Petite Professor XXX",
    "thiccvision": "ThiccVision",
    "throatwars": "Throat Wars",
    "ticklehotness": "Tickle Hotness",
    "trinetyguess": "Trinety Guess",
    "vinaskyxxx": "VinaSkyXXX",
    "wetwetgirls": "Wet Wet Girls",
    "womenwhosmoke": "Women Who Smoke",
    "xtcpov": "XTC POV",
    "xxxotikangelzent": "xXxOTIK ANGELZ",
    "yungdumbsluts": "Yung Dumb Sluts",
}

# Map of studios that don't list performers, but have a fixed set of performers for all scenes.
# Or sites that have a primary performer that is in all scenes but not always listed.
# These are lists in case a future studio has more than one performer in all scenes.
# Use the site name as it shows up in the URL.  Where the TLD is not .com, include the TLD (eg, .xxx)
fixed_performers = {
    "amberlilyshow": ["Amber Lily"],
    "amberspanks": ["Amber Spanks"],
    "anastasiagree": ["Anastasia Gree"],
    "anisyia.xxx": ["Anisyia"],
    "arabellesplayground": ["Arabelle Raphael"],
    "arinna-cum": ["Arinna Cum"],
    "brianaleecams": ["Briana Lee"],
    "brookelynnebriar": ["Brookelynne Briar"],
    "claradeemembers": ["Clara Dee"],
    "clubmaseratixxx": ["Maserati XXX"],
    "danidaniels": ["Dani Daniels"],
    "eroticcecelia": ["Cecelia"],
    "fallinlovia": ["Eva Lovia"],
    "francescomalcom": ["Francesco Malcom"],
    "ginagerson.xxx": ["Gina Gerson"],
    "honeybarefeet": ["Miss Honey Barefeet"],
    "hurricanefury": ["Hurricane Fury"],
    "irenerouse": ["Irene Rouse"],
    "jenysmith.net": ["Jeny Smith"],
    "kacytgirl": ["Kacy"],
    "krisskiss": ["Kriss Kiss"],
    "kyleenash": ["Kylee Nash"],
    "lilcandy": ["Lil Candy"],
    "lilumoon": ["Lilu Moon"],
    "lilychey": ["Lily Chey"],
    "lonelymeow": ["LonelyMeow"],
    "lornablu.net": ["Lorna Blu"],
    "lynnasexworld": ["Lynna Nilsson"],
    "masculinejason": ["Jason Collins"],
    "melenamariarya": ["Melena Maria Rya"],
    "nancyace": ["Nancy Ace"],
    "nataliek.xxx": ["Natalie K"],
    "natashanice": ["Natasha Nice"],
    "naughty-lada": ["Naughty Lada"],
    "niarossxxx": ["Nia Ross"],
    "nikkojordan": ["Nikko Jordan"],
    "psychohenessy": ["Alina Henessy"],
    "puremolly": ["Molly Pills"],
    "rexringoxxx.xxx": ["Rex Ringo"],
    "sabrinasabrokporn": ["Sabrina Sabrok"],
    "sallydangeloxxx": ["Sally D'angelo"],
    "sam38g": ["Samantha 38g"],
    "samantalily.xxx": ["Samanta Lily"],
    "shootingstar4u.me": ["Orgasmic Shooting Star"],
    "tahliaparis": ["Tahlia Paris"],
    "tanyatate.xxx": ["Tanya Tate"],
    "trinetyguess": ["Trinety Guess"],
    "vinaskyxxx": ["Vina Sky"],
}

# Map of studios that don't list tags, but have a fixed set of tags for all scenes.
# Or sites that have tags, but don't include the obvious ones since it applies to every scene
# Use the site name as it shows up in the URL.  Where the TLD is not .com, include the TLD (eg, .xxx)

default_tags = {
    "anastasiagree": ["BBW", "Brown Hair (Female)", "Solo Female", "White Woman"],
    "anisyia.xxx": ["Fake Tits", "Brown Hair (Female)", "Long Hair", "White Woman"],
    "arabellesplayground": ["Big Tits", "Natural Tits", "White Woman"],
    "arinna-cum": ["Blonde Hair (Female)", "White Woman"],
    "bohonude.art": ["Softcore", "Solo Female"],
    "brookelynnebriar": ["Brown Hair (Female)", "Natural Tits", "White Woman"],
    "brianaleecams": [
        "Brown Hair (Female)",
        "Natural Tits",
        "White Woman",
        "Long Hair",
        "Natural Tits",
    ],
    "carlhubaygay.xxx": ["Mature", "Gay", "White Man"],
    "claradeemembers": ["Brown Hair (Female)", "Natural Tits", "White Woman"],
    "clubmaseratixxx": [
        "Brown Hair (Female)",
        "Natural Tits",
        "Big Tits",
        "Black Woman",
    ],
    "danidaniels": ["Brown Hair (Female)", "Natural Tits", "White Woman"],
    "darkwetdreemz": ["Natural Tits", "Black Woman"],
    "erinelectra": ["Natural Tits", "White Woman", "White Man", "Twosome (Straight)"],
    "eroticcecelia": ["Solo Female", "Softcore"],
    "facialcasting": ["Facial", "Cumshot"],
    "getyourkneesdirty": ["Small Dick", "Cumshot", "White Man", "Blowjob"],
    "ginagerson.xxx": ["Blonde Hair (Female)", "White Woman", "Natural Tits"],
    "irenerouse": [
        "Brown Hair (Female)",
        "Long Hair",
        "White Woman",
        "Natural Tits",
        "Solo Female",
    ],
    "jenysmith.net": [
        "Brown Hair (Female)",
        "Long Hair",
        "White Woman",
        "Natural Tits",
    ],
    "kacytgirl": ["Blonde Hair (Female)", "Trans Woman", "White Woman"],
    "klubkelli": ["Redistribution"],
    "krisskiss": ["White Woman", "Brown Hair (Female)", "Long Hair"],
    "kyleenash": ["Fake Tits", "Solo Female", "MILF", "White Woman"],
    "lilcandy": ["White Woman", "Natural Tits"],
    "lilumoon": ["White Woman", "Natural Tits", "Brown Hair (Female)", "Long Hair"],
    "lilychey": ["White Woman", "Natural Tits", "Brown Hair (Female)", "Long Hair"],
    "lonelymeow": ["Asian Woman", "Natural Tits", "Black Hair (Female)", "Long Hair"],
    "lornablu.net": ["Mature", "Blonde Hair (Female)", "White Woman", "Natural Tits"],
    "lynnasexworld": ["Blonde Hair (Female)", "White Woman", "Fake Tits"],
    "masculinejason": ["Bald", "White Man", "Gay", "Tattoos"],
    "melenamariarya": [
        "White Woman",
        "Natural Tits",
        "Brown Hair (Female)",
        "Long Hair",
    ],
    "miamaffia.xxx": ["Trans Woman", "White Woman", "Tattoos", "Long Hair"],
    "nancyace": ["White Woman", "Blonde Hair (Female)", "Long Hair", "Natural Tits"],
    "nataliek.xxx": [
        "White Woman",
        "Blonde Hair (Female)",
        "Long Hair",
        "MILF",
        "Natural Tits",
    ],
    "natashanice": ["White Woman", "Brown Hair (Female)", "Long Hair", "Natural Tits"],
    "naughty-lada": [
        "White Woman",
        "Brown Hair (Female)",
        "MILF",
        "Big Tits",
        "Natural Tits",
    ],
    "niarossxxx": ["Black Woman", "Black Hair (Female)", "Natural Tits"],
    "niksindian": ["South Asian Woman"],
    "peccatriciproduzioni": [
        "Mature",
        "Brown Hair (Female)",
        "White Woman",
        "Natural Tits",
    ],
    "peghim": ["Pegging", "Toys", "Anal Toys", "Strap-on"],
    "platinumpuzzy.net": ["BBW"],
    "psychohenessy": [
        "White Woman",
        "Brown Hair (Female)",
        "Long Hair",
        "Natural Tits",
    ],
    "puremolly": ["White Woman", "Blonde Hair (Female)", "Long Hair", "Natural Tits"],
    "rexringoxxx.xxx": ["Black Male"],
    "sabrinasabrokporn": [
        "White Woman",
        "Blonde Hair (Female)",
        "Long Hair",
        "Fake Tits",
    ],
    "sallydangeloxxx": [
        "White Woman",
        "Blonde Hair (Female)",
        "Long Hair",
        "Fake Tits",
        "Mature",
    ],
    "sam38g": [
        "White Woman",
        "Red Head",
        "Long Hair",
        "Natural Tits",
        "Big Tits",
        "Solo Female",
    ],
    "samantalily.xxx": ["White Woman", "Big Tits", "Natural Tits"],
    "santalatina": ["Latina Woman", "Black Hair (Female)", "Long Hair", "Natural Tits"],
    "shalinadevine": ["White Woman", "Blonde Hair (Female)", "Long Hair", "Fake Tits"],
    "shootingstar4u.me": ["White Woman", "Blonde Hair (Female)", "Natural Tits"],
    "sirberusssanctum.net": ["Black Man", "Black Hair (Male)"],
    "sluttywildthing": [
        "White Woman",
        "Brown Hair (Female)",
        "Long Hair",
        "Natural Tits",
    ],
    "tahliaparis": ["White Woman", "Fake Tits", "Blonde Hair (Female)"],
    "tanyatate.xxx": ["White Woman", "Fake Tits", "Blonde Hair (Female)"],
    "ticklehotness": ["Tickling"],
    "trinetyguess": ["BBW", "Solo Female", "White Woman"],
    "vinaskyxxx": ["Asian Woman", "Natural Tits", "Black Hair (Female)", "Long Hair"],
    "womenwhosmoke": ["Smoking"],
    "xtcpov": ["POV"],
}

## At least one studio has seriously managed to mess up their tags by not splitting them properly.
## Do what we can to break the mess of a single tag they return with spaces.  It might not be
## perfect but it's better than what's returned by the API.
tags_need_splitting = [
    "rexringoxxx.xxx",
]


def api_call(domain: str, keys: list[str], method: str, params: dict) -> dict | None:
    """One /sapi/ call. Returns the `response` object, or None if anything failed."""
    url = f"https://{domain}/sapi/{keys[0]}/{keys[1]}/{method}?" + urlencode(
        {"_method": method, "tz": "1", **params}
    )
    headers = {"User-Agent": USER_AGENT, "Referer": f"https://{domain}/"}
    try:
        response = requests.get(url, headers=headers, timeout=(3, 10))
        payload = response.json()
    except (requests.RequestException, ValueError) as exc:
        log.error(f"{method} request failed: {exc}")
        return None
    if not payload.get("status"):
        log.error(f"{method} refused the request: {payload.get('reason') or payload}")
        return None
    return payload.get("response")


def extract_api_keys(page_url: str) -> list[str] | None:
    try:
        page = requests.get(
            page_url, headers={"User-Agent": USER_AGENT}, timeout=(3, 10)
        ).text
    except requests.RequestException as exc:
        log.warning(f"Could not fetch {page_url}: {exc}")
        return None

    init = re.search(r"_fox_init(.+?)</script>", page, re.DOTALL)
    key1 = re.search(r'ah":"([a-zA-Z0-9_-]+)"', init.group(1)) if init else None
    key2 = re.search(r'aet":(\d+),"', init.group(1)) if init else None
    if not (key1 and key2):
        log.warning(f"No API identification in {page_url}")
        return None
    return [key1.group(1)[::-1], key2.group(1)]  # the first key is stored reversed


@cache_to_disk(ttl=KEY_TTL)
def api_keys(domain: str) -> list[str] | None:
    return extract_api_keys(f"https://{domain}/")


def keys_for(domain: str, page_url: str) -> list[str] | None:
    return api_keys(domain) or extract_api_keys(page_url)


def load_scene(domain: str, keys: list[str], scene_id: str) -> dict | None:
    response = api_call(
        domain,
        keys,
        "content.load",
        {
            "filter[id][fields][0]": "id",
            "filter[id][values][0]": scene_id,
            "transitParameters[v1]": "ykYa8ALmUD",
            "transitParameters[preset]": "scene",
        },
    )
    return dig(response or {}, "collection", 0)


def load_store_product(
    domain: str, keys: list[str], product_id: str
) -> tuple[dict, str] | None:
    response = api_call(
        domain,
        keys,
        "Store.getProductList",
        {
            "limit": "1",
            "filter[id][fields][0]": "id",
            "filter[id][values][0]": product_id,
            "metaFields[contentProduct][contentId][resources][primary]": "primary..origin",
            **{f"fields[{i}]": f for i, f in enumerate(STORE_FIELDS)},
        },
    )
    wrapped = dig(response or {}, "collection", 0, "contentProduct", "collection") or {}
    contents = dig(next(iter(wrapped.values()), {}), "contentId", "collection") or {}
    if not contents:
        log.error(f"No content behind store product {product_id}")
        return None
    content_id, content = next(iter(contents.items()))
    return content, content_id


def store_listing_date(domain: str, keys: list[str], product_id: str) -> str | None:
    "The day a product went on sale: the API only returns it when no fields are requested"
    response = api_call(
        domain,
        keys,
        "Store.getProductList",
        {
            "limit": "1",
            "filter[id][fields][0]": "id",
            "filter[id][values][0]": product_id,
        },
    )
    if listed_at := dig(response or {}, "collection", 0, "listedAt"):
        return datetime.fromtimestamp(int(listed_at), UTC).date().isoformat()
    return None


def scraped_performers(
    domain: str, keys: list[str], content_id: str, site: str
) -> list[ScrapedPerformer]:
    response = api_call(
        domain,
        keys,
        "model.getModelContent",
        {"fields[0]": "modelId.stageName", "transitParameters[contentId]": content_id},
    )
    performers: list[ScrapedPerformer] = [
        {"name": name.strip()}
        for entry in (dig(response or {}, "collection") or {}).values()
        for model in (dig(entry, "modelId", "collection") or {}).values()
        if (name := model.get("stageName"))
    ]
    seen = {p["name"].casefold() for p in performers}
    performers.extend(
        {"name": name}
        for name in fixed_performers.get(site, [])
        if name.casefold() not in seen
    )
    return performers


def scraped_tags(content: dict, site: str) -> list[ScrapedTag]:
    aliases = [
        alias
        for tag in (dig(content, "tags", "collection") or {}).values()
        if (alias := tag.get("alias"))
    ]
    # One studio returns every tag as a single space-separated blob
    if site in tags_need_splitting:
        aliases = [word for alias in aliases for word in alias.split(" ")]

    tags: list[ScrapedTag] = []
    seen: set[str] = set()
    for name in [*aliases, *default_tags.get(site, [])]:
        if (name := name.strip()) and name.casefold() not in seen:
            seen.add(name.casefold())
            tags.append({"name": name})
    return tags


def to_scene(content: dict, content_id: str, site: str) -> ScrapedScene:
    studio: ScrapedStudio = {"name": studio_map.get(site, site)}
    scene: ScrapedScene = {
        "title": (content.get("title") or "").strip(),
        "details": (content.get("description") or "").strip(),
        "studio": studio,
        "tags": scraped_tags(content, site),
    }
    if image := dig(content, "_resources", "primary", 0, "url"):
        scene["image"] = image
    published = dig(content, "sites", "collection", content_id, "publishDate")
    try:
        scene["date"] = date.fromisoformat(published[:10]).isoformat()
    except (TypeError, ValueError):
        log.debug(f"No usable publishDate for content {content_id}: {published!r}")
    return scene


def scene_from_url(url: str) -> ScrapedScene | None:
    domain = urlparse(url).netloc
    # The lookup tables are keyed on the site name as it appears in the URL,
    # with the TLD kept for anything that is not .com
    site = re.sub(r"www\.|\.com", "", domain)

    if not (match := re.search(r"/(\d+)/*", url)):
        log.error(f"Error with the ID ({url}): are you sure that your URL is correct?")
        return None
    if not (keys := keys_for(domain, url)):
        log.error("There is a problem with getting API identification")
        return None

    object_id = match.group(1)
    is_product = "/product/" in url
    if is_product:
        if not (resolved := load_store_product(domain, keys, object_id)):
            return None
        content, content_id = resolved
    elif content := load_scene(domain, keys, object_id):
        content_id = object_id
    else:
        return None

    scene = to_scene(content, content_id, site)
    # Store-only content has no publishDate: the store listing date is the closest thing
    if (
        is_product
        and "date" not in scene
        and (listed := store_listing_date(domain, keys, object_id))
    ):
        scene["date"] = listed
    if performers := scraped_performers(domain, keys, content_id, site):
        scene["performers"] = performers
    return scene


def main() -> None:
    op, args = scraper_args()
    match op, args:
        case "scene-by-url", {"url": url} if url:
            result = scene_from_url(url)
        case _:
            log.error(f"Operation: {op}, arguments: {json.dumps(args)}")
            sys.exit(1)

    print(json.dumps(result))


if __name__ == "__main__":
    main()
