import json
import re
import sys
import urllib.parse
from pathlib import PureWindowsPath

from KBProductions.KBProductions import (
    clean_url,
    fetch_page_props,
    scrape_performer,
    to_scraped_scene_from_content,
)
from py_common import log
from py_common.deps import ensure_requirements
from py_common.types import ScrapedPerformer, ScrapedScene
from py_common.util import scraper_args

ensure_requirements("requests")
import requests  # noqa: E402

STUDIOS = {
    "allthoseboobs.com": "All Those Boobs",
    "allthosegirlfriends.com": "All Those Girlfriends",
    "allthosegirls.com": "All Those Girls",
    "allthosemoms.com": "All Those Moms",
    "amateur18.tv": "Amateur 18",
    "analfrench.com": "AnalFrench",
    "asianhotbunnies.com": "Asian Hot Bunnies",
    "bangmyboobies.com": "Bang My Boobies",
    "bigbreast.tv": "Big Breast TV",
    "bigmacky.com": "Big Macky",
    "bizarix.com": "Bizarix",
    "bosslesson.com": "Boss Lesson",
    "boundmybitch.com": "Bound My Bitch",
    "brasilextreme.com": "Brasil Extreme",
    "brazilianerotic.com": "Brazilian Erotic",
    "brazilpartyorgy.com": "Brazil Party Orgy",
    "bukkakeorgy.com": "Bukkake Orgy",
    "candidcrush.com": "Candid Crush",
    "castingbunnies.com": "Casting Bunnies",
    "chubbyworlds.com": "Chubby Worlds",
    "crazybeauties.com": "Crazy Beauties",
    "crazyfetishpass.com": "Crazy Fetish Pass",
    "crazymonstercock.com": "Crazy Monster Cock",
    "crazymouthmeat.com": "Crazy Mouth Meat",
    "crazyoldmoms.com": "Crazy Old Moms",
    "crazypeegirls.com": "Crazy Pee Girls",
    "crazypregnant.com": "Crazy Pregnant",
    "crazyspandexgirls.com": "Crazy Spandex Girls",
    "cumrotic.com": "CumRotic",
    "czechsuperstars.com": "Czech Superstars",
    "deep-throat.tv": "Deep Throat",
    "dildopenetrations.com": "Dildo Penetrations",
    "dirtyclinic.com": "Dirty Clinic",
    "dirtyprivate.com": "DirtyPrivate",
    "dporgasm.com": "Dp Orgasm",
    "exgfsexxx.com": "Ex Gf Sexxx",
    "extremetranny.com": "Extreme Tranny",
    "fetishtransformation.com": "Fetish Transformation",
    "firstanalteens.com": "FirstAnalTeens",
    "fistingfiles.com": "Fisting Files",
    "flexiangels.com": "Flexi Angels",
    "flexidolls.com": "Flexi Dolls",
    "flexifetishgirls.com": "Flexi Fetish Girls",
    "flexigirls.com": "Flexi Girls",
    "frenchpickups.com": "FrenchPickups",
    "fuckonstreet.com": "FuckOnStreet",
    "fuckthosechicks.com": "Fuck Those Chicks",
    "fuckthosemoms.com": "Fuck Those Moms",
    "germanpickups.com": "German Pickups",
    "germanstreets.com": "German Streets",
    "glamourinfetish.com": "Glamour in Fetish",
    "goldwinpass.com": "GoldwinPass",
    "grandpalove.com": "GrandpaLove",
    "grannyguide.com": "Granny Guide",
    "herfirstkisses.com": "Her First Kisses",
    "hotpartysex.com": "Hot Party Sex",
    "hotrubberbabes.com": "Hot Rubber Babes",
    "ilikefetish.com": "I Like Fetish",
    "ilikehandjobs.com": "I Like Handjobs",
    "indianrealporn.com": "Indian Real Porn",
    "juicynudists.com": "Juicy Nudist",
    "kellyinspandex.com": "KellyinSpandex",
    "latinlesbea.com": "Latin Lesbea",
    "latinwildparties.com": "Latin Wild Parties",
    "lederhosengangbang.com": "Lederhose Gangbang",
    "lookiamhairy.com": "Look I am Hairy",
    "lynnhd.com": "Lynn HD",
    "maturepickup.com": "Mature Pickup",
    "milfpower.com": "Milf Power",
    "mountainfuckfest.com": "Mountain Fuck Fest",
    "mybangvan.com": "MyBangVan",
    "mybitchkate.com": "MyBitchKate",
    "naughtybi.com": "Naughty Bi",
    "nylonworlds.com": "Nylon Worlds",
    "onlybreast.com": "Only Breast",
    "onlytaboo.com": "Only Taboo",
    "pervertclips.com": "Pervert Clips",
    "pornonstage.com": "Porn On Stage",
    "povmovies.com": "POV Movies",
    "preggolovers.com": "Preggo Lovers",
    "publiccrush.com": "Public Crush",
    "purekisses.com": "Pure Kisses",
    "purepee.com": "Pure Pee",
    "purolatinas.com": "Puro Latinas",
    "realgangbangs.com": "Real Gang Bang",
    "realitytaboo.com": "Reality Taboo",
    "realteendolls.com": "Real Teen Dolls",
    "rioanal.com": "Rio Anal",
    "riobang.com": "Rio Bang",
    "safarisex.com": "Safari Sex",
    "sapphiclovers.com": "Sapphic Lovers",
    "scandalonstage.com": "Scandal On Stage",
    "scandiporn.com": "Scandi Porn",
    "schoolgirllust.com": "School Girl Lust",
    "sexfair.xxx": "Sex Fair",
    "sexflexvideo.com": "Sex Flex Video",
    "sexycuckold.com": "Sexy Cuckold",
    "shinykitty.com": "ShinyKitty",
    "slipperymassage.com": "Slippery Massage",
    "smoke-city.com": "Smoke City",
    "spandexporn.com": "Spandex Porn",
    "sweetpartychicks.com": "Sweet Party Chicks",
    "thiswife.com": "This Wife",
    "virtualxporn.com": "Virtual X Porn",
    "voyeurpapy.com": "Voyeur Papy",
    "whoresinpublic.com": "WhoresInPublic",
    "wildgangbangs.com": "Wild Gangbangs",
    "wildgroupsex.com": "Wild Group SEX",
    "youngbondageteens.com": "Young Bondage Teens",
}

# Catch-all passes that sell the whole catalogue and are no brand of their own
UMBRELLA_SITES = {"extrememoviepass.com", "realporn.xxx", "vidzflix.com"}

# Brands that only redirect to the hub or run another CMS:
# their scenes and models are linked on the host they were scraped from instead
NO_SITE_OF_THEIR_OWN = {
    "analfrench.com",
    "dirtyprivate.com",
    "fetishtransformation.com",
    "frenchpickups.com",
    "germanpickups.com",
    "germanstreets.com",
    "indianrealporn.com",
    "kellyinspandex.com",
    "lynnhd.com",
    "mybitchkate.com",
    "pornonstage.com",
    "scandalonstage.com",
    "scandiporn.com",
    "sexfair.xxx",
    "shinykitty.com",
}

# What the file name of a scene starts with for the brands
# that share their scenes with other tours
FILE_PREFIXES = {
    "atb": "allthoseboobs.com",
    "atg": "allthosegirls.com",
    "atgf": "allthosegirlfriends.com",
    "atm": "allthosemoms.com",
    "be": "brazilianerotic.com",
    "biz": "bizarix.com",
    "bl": "bosslesson.com",
    "bm": "bigmacky.com",
    "bmb": "bangmyboobies.com",
    "bpo": "brazilpartyorgy.com",
    "buo": "bukkakeorgy.com",
    "cmc": "crazymonstercock.com",
    "cmm": "crazymouthmeat.com",
    "cpg": "crazypeegirls.com",
    "cr": "cumrotic.com",
    "csg": "crazyspandexgirls.com",
    "cum": "cumrotic.com",
    "dc": "dirtyclinic.com",
    "dt": "deep-throat.tv",
    "exgfs": "exgfsexxx.com",
    "fat": "firstanalteens.com",
    "fd": "flexidolls.com",
    "ffg": "flexifetishgirls.com",
    "fg": "flexigirls.com",
    "fos": "fuckonstreet.com",
    "ft": "fetishtransformation.com",
    "ftc": "fuckthosechicks.com",
    "ftm": "fuckthosemoms.com",
    "gg": "grannyguide.com",
    "gif": "glamourinfetish.com",
    "gp": "germanpickups.com",
    "gpl": "grandpalove.com",
    "gwp": "goldwinpass.com",
    "hrb": "hotrubberbabes.com",
    "kellyinspandex": "kellyinspandex.com",
    "mbv": "mybangvan.com",
    "nw": "nylonworlds.com",
    "ob": "onlybreast.com",
    "ot": "onlytaboo.com",
    "pk": "purekisses.com",
    "pls": "preggolovers.com",
    "povm": "povmovies.com",
    "pvc": "pervertclips.com",
    "rgb": "realgangbangs.com",
    "rp": "onlytaboo.com",
    "rta": "realitytaboo.com",
    "rtd": "realteendolls.com",
    "sc": "sexycuckold.com",
    "sf": "sexfair.xxx",
    "sfv": "sexflexvideo.com",
    "sl": "sapphiclovers.com",
    "sm": "slipperymassage.com",
    "sos": "scandalonstage.com",
    "sp": "scandiporn.com",
    "spp": "spandexporn.com",
    "vxp": "virtualxporn.com",
    "wgs": "wildgroupsex.com",
    "wip": "whoresinpublic.com",
}


def squash(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


def find_by_old_id(old_id: str) -> str | None:
    "Current URL of a scene from the retired tour, which kept its old file name as its description"
    # The search only finds an underscored name when the underscores are kept,
    # and any other name only when they are not
    keywords = {re.sub(sep, " ", old_id) for sep in (r"[\s.-]+", r"[\s._-]+")}
    slugs = {
        x["slug"]
        for keyword in keywords
        for x in requests.get(
            "https://extrememoviepass.com/api/site/search",
            params={"keyword": keyword, "per_page": 50},
        )
        .json()
        .get("data", [])
        if squash(x.get("description") or "") == squash(old_id)
    }
    slugs = list(slugs)
    if len(slugs) != 1:
        log.debug(f"Found {len(slugs)} scenes for the old identifier '{old_id}'")
        return None
    return f"https://extrememoviepass.com/videos/{slugs[0]}"


def scene_brand(raw_scene: dict, host: str) -> str | None:
    "The brand a scene belongs to, or None when the page gives no way to tell"
    # Every scene is sold on several sites and `site_domain` is just a random one
    # of them, so only the tour it is viewed on, a lone candidate or the file
    # name kept as its description identifies it definitively
    if host not in UMBRELLA_SITES:
        return host
    brands = set(raw_scene.get("site_domains") or []) - UMBRELLA_SITES
    if len(brands) == 1:
        return brand if (brand := brands.pop()) in STUDIOS else None
    # Some prefixes are reused for unrelated series, which the brand does not sell
    if (
        prefix := re.match(r"[a-z]+", (raw_scene.get("description") or "").lower())
    ) and (brand := FILE_PREFIXES.get(prefix[0])) in brands:
        return brand
    return None


def scene_from_url(url: str) -> ScrapedScene | None:
    if old := re.search(r"/t\d+/scenes/(.+?)_vids\.html", url):
        if not (found := find_by_old_id(old[1])):
            log.error(f"Unable to find the scene that used to be '{old[1]}'")
            return None
        url = found
    url = re.sub(r"//www\.", "//", clean_url(url))
    if not (props := fetch_page_props(url)) or not (content := props.get("content")):
        return None

    scene = to_scraped_scene_from_content(content, url)
    scene["urls"] = [url]

    host = urllib.parse.urlparse(url).netloc
    brand = scene_brand(content, host)
    site = host if not brand or brand in NO_SITE_OF_THEIR_OWN else brand
    if brand:
        scene["studio"] = {"name": STUDIOS[brand], "urls": [f"https://{site}"]}
    else:
        scene.pop("studio", None)
    for performer, model in zip(
        scene.get("performers", []), content.get("models_thumbs") or []
    ):
        performer["urls"] = [f"https://{site}/models/{model['slug']}"]

    return scene


def scene_from_fragment(fragment: dict) -> ScrapedScene | None:
    names = [
        fragment.get("code"),
        *(PureWindowsPath(f["path"]).stem for f in fragment.get("files") or []),
    ]
    for name in filter(None, names):
        # Downloads can carry a resolution or format after the identifier
        for _ in range(3):
            if not re.search(r"[\s_.-]", name := name.strip()):
                break
            if found := find_by_old_id(name):
                return scene_from_url(found)
            name = re.sub(r"[\s_.-]+[^\s_.-]*$", "", name)
    log.error(f"No scene has an old identifier matching any of {names}")
    return None


def performer_from_url(url: str) -> ScrapedPerformer | None:
    url = re.sub(r"//www\.", "//", clean_url(url))
    if performer := scrape_performer(url):
        performer["urls"] = [url]
    return performer


if __name__ == "__main__":
    op, args = scraper_args()

    match op, args:
        case "scene-by-url", {"url": url} if url:
            result = scene_from_url(url)
        case "scene-by-fragment", args:
            result = scene_from_fragment(args)
        case "performer-by-url", {"url": url} if url:
            result = performer_from_url(url)
        case _:
            log.error(f"Invalid operation: {op}")
            sys.exit(1)

    print(json.dumps(result))
