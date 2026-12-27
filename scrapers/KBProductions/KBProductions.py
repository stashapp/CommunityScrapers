import html
import json
import re
import sys
import urllib.parse
from html.parser import HTMLParser
from unicodedata import normalize

from py_common import log
from py_common.deps import ensure_requirements
from py_common.types import (
    ScrapedGroup,
    ScrapedPerformer,
    ScrapedScene,
    ScrapedStudio,
    ScrapedTag,
)
from py_common.util import dig, guess_nationality, replace_all, scraper_args

ensure_requirements("requests")
import requests

# Maps the `site_domain` key from the API
# to studio names currently used on StashDB
studio_map = {
    "2girls1camera.com": "2 Girls 1 Camera",
    "ad4x.com": "AD4X",
    "allanal.com": "All Anal",
    "alterotic.com": "Alt Erotic",
    "amazingfilms.com": "Amazing Films",
    "analonly.com": "Anal Only",
    "beddableboys.com": "Beddable Boys",
    "baretwinks.com": "BareTwinks",
    "bemefi.com": "Bemefi",
    "benefitmonkey.com": "Benefit Monkey",
    "bestbareback.com": "Best Bareback",
    "biggulpgirls.com": "Big Gulp Girls",
    "bjraw.com": "BJ Raw",
    "blakemason.com": "Blake Mason",
    "blakemason-after-hours.com": "Blake Mason",
    "boppingbabes.com": "Bopping Babes",
    "boycrush.com": "BoyCrush",
    "collectivecorruption.com": "Collective Corruption",
    "comeinside.com": "Come Inside",
    "cosplayxgirls.com": "CosplayXGirls",
    "cougarseason.com": "Cougar Season",
    "darkshade.com": "Darkshade",
    "members.darkshade.com": "Darkshade",
    "deepthroatsirens.com": "Deepthroat Sirens",
    "dickhddaily.com": "DickHDDaily",
    "diredesires.com": "Dire Desires",
    "dirtyauditions.com": "Dirty Auditions",
    "divine-dd.com": "Divine-DD",
    "doggvision.com": "DoggVision",
    "downblousejerk.com": "Downblouse Jerk",
    "dripdropprod.net": "DripDrip",
    "edwardjames.com": "Edward James",
    "emonetwork.com": "EmoNetwork",
    "emotwinks.com": "Emo Twinks",
    "exposedemos.com": "Exposed Emos",
    "erikwil.paysite.com": "Facial Casting",
    "facialsforever.com": "Facials Forever",
    "fantasypov.com": "FantasyPOV",
    "freakmobhardcore.com": "FreakMob Hardcore",
    "freakmobmedia.com": "FreakMob Media",
    "gaylifenetwork.com": "GayLifeNetwork",
    "gogobarauditions.com": "Gogo Bar Auditions",
    "gogoworldporn.com": "GoGo World Porn",
    "gotfilled.com": "Got Filled",
    "hardwerk.com": "HardWerk",
    "hobybuchanon.com": "Hoby Buchanon",
    "homoemo.com": "Homo Emo",
    "homoscene.com": "Homo Scene",
    "inkedpov.com": "Inked POV",
    "inmelanin.com": "InMelanin",
    "inserted.com": "Inserted",
    "jamie-young.com": "Jamie Young",
    "jav888.com": "JAV888",
    "tour.javhub.com": "JavHub",
    "jizzaddiction.com": "Jizz Addiction",
    "joeschmoevideos.com": "Joe Schmoe Videos",
    "johnnyrapid.com": "Johnny Rapid",
    "labelladx.com": "La BellaDX",
    "lildsplayhouse.com": "Lil D's Playhouse",
    "slutwife.labelladx.com": "La BellaDX",
    "lady-sonia.com": "Lady Sonia",
    "legendaryx.com": "Legendary X",
    "lezkey.com": "LezKey",
    "lingerietales.com": "Lingerie Tales",
    "lollipoptwinks.com": "Lollipop Twinks",
    "lucidflix.com": "LucidFlix",
    "lukecooperx.com": "Luke CooperX",
    "machofactory.com": "Macho Factory",
    "madbros-stream.b-cdn.net": "MadBros",
    "mariskax.com": "MariskaX",
    "meanfeetfetish.com": "Mean Feet Fetish",
    "milflicious.com": "Milflicious",
    "members.hobybuchanon.com": "Hoby Buchanon",
    "nastydaddy.com": "Nasty Daddy",
    "nickmarxx.com": "Nick Marxx",
    "nikkizee.com": "Nikki Zee",
    "nylonperv.com": "Nylon Perv",
    "nympho.com": "Nympho",
    "pascalssubsluts.com": "Pascals Sub Sluts",
    "passionpov.com": "PassionPOV",
    "pervect.com": "Pervect",
    "poundedpetite.com": "Pounded Petite",
    "povperv.com": "POV Perv",
    "premium-nickmarxx.com": "Nick Marxx",
    "purgatoryx.com": "PurgatoryX",
    "queercrush.com": "QueerCrush",
    "realbikinigirls.com": "Real Bikini Girls",
    "red-xxx.com": "Red-XXX",
    "rickysroom.com": "Ricky's Room",
    "members.rickysroom.com": "Ricky's Room",
    "s3xus.com": "S3XUS",
    "seska.com": "Seska",
    "seska.paysite.com": "Seska",
    "severesexfilms.com": "Severe Sex Films",
    "sextapes.com": "SexTapes",
    "sexymodernbull.com": "Sexy Modern Bull",
    "shesbrandnew.com": "She's Brand New",
    "shehergirls.com": "SheHerGirls",
    "sidechick.com": "SIDECHICK",
    "suckthisdick.com": "Suck This Dick",
    "swallowed.com": "Swallowed",
    "teachtwinks.com": "Teach Twinks",
    "theartemixxx.com": "The ArtemiXXX",
    "topwebmodels.com": "Top Web Models",
    "topwebmodels-interviews.com": "TWM Interviews",
    "twm-porn-vault.com": "TWM Porn Vault",
    "trashyneverclassy.com": "Trashy Never Classy",
    "3rdwheel.toughlovex.com": "ToughLoveX",
    "drkarl.toughlovex.com": "ToughLoveX",
    "karlskasting.toughlovex.com": "ToughLoveX",
    "karlsworld.toughlovex.com": "ToughLoveX",
    "toughlove.toughlovex.com": "ToughLoveX",
    "trueanal.com": "True Anal",
    "twinklight.tv": "Twinklight",
    "twinkylicious.com": "Twinkylicious",
    "twmclassics.com": "TWM Classics",
    "upskirtjerk.com": "Upskirt Jerk",
    "vrhush.com": "VRHush",
    "wankitnow.com": "Wank It Now",
    "xful.com": "Xful",
    "xxxtryout.com": "XXX Tryout",
    "yesgirlz.com": "Yes Girlz",
    "yummycouple.com": "Yummy Couple",
    "z-filmz-originals.com": "Z-Filmz",
    "api.nyseedxxx.com": "NYSeed",
}

# Sub-brands whose `site_domain` doesn't resolve: their scenes and models
# live on a network host instead, so links point at the page's own host
NO_SITE_OF_THEIR_OWN = {
    "3rdwheel.toughlovex.com",
    "blakemason-after-hours.com",
    "boycrush.com",
    "drkarl.toughlovex.com",
    "emotwinks.com",
    "erikwil.paysite.com",
    "exposedemos.com",
    "homoemo.com",
    "homoscene.com",
    "karlskasting.toughlovex.com",
    "karlsworld.toughlovex.com",
    "lollipoptwinks.com",
    "premium-nickmarxx.com",
    "seska.paysite.com",
    "slutwife.labelladx.com",
    "toughlove.toughlovex.com",
    "topwebmodels-interviews.com",
    "twm-porn-vault.com",
    "twmclassics.com",
}


def feetinches_to_cm(feet, inches):
    return str(round((float(feet) * 12 + float(inches)) * 2.54))


def lbs_to_kg(lbs):
    return str(round(float(lbs) / 2.2046))


def to_seconds(value) -> int | None:
    "Seconds from 1810.24, '1810.24', '01:17' or '1:02:03'; None if unparseable or 0"
    parts = str(value or "").strip().split(":")
    if len(parts) > 3 or not all(re.fullmatch(r"\d+(\.\d+)?", p) for p in parts):
        return None
    return round(sum(float(p) * 60**i for i, p in enumerate(reversed(parts)))) or None


def clean_url(url: str) -> str:
    # remove any query parameters
    return re.sub(r"\?.*", "", url)


# Some sites only work with the `tour.` subdomain: their bare host 404s
def tour_url(url: str) -> str:
    tour_domain = (
        "nympho",
        "allanal",
        "analonly",
        "2girls1camera",
        "biggulpgirls",
        "deepthroatsirens",
        "facialsforever",
        "mariskax",
        "poundedpetite",
        "povperv",
        "purgatoryx",
        "seska",
        "swallowed",
        "shesbrandnew",
        "topwebmodels",
        "toughlovex",
        "trueanal",
    )
    # anchored so archived copies (web.archive.org/web/.../https://site/...) stay as given
    return re.sub(
        rf"^(https?://)(?:www\.)?({'|'.join(tour_domain)})\.", r"\1tour.\2.", url
    )


# BareTwinks' old tour URLs redirect to the scene's page on the current site
def follow_legacy_redirect(url: str) -> str:
    if re.match(r"https?://[^/]*baretwinks\.com/bare-twinks-watch/", url):
        return requests.head(url, allow_redirects=True).url
    return url


def fix_url(url: str) -> str:
    url = url.replace("suckthisdick.com", "hobybuchanon.com")
    url = url.replace("api.nyseedxxx.com", "nyseedxxx.com")
    return tour_url(url)


PARAGRAPH, LINE = "\f", "\v"
PARAGRAPH_TAGS = {"p", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote"}
LINE_TAGS = {"div", "li"}
# These style their descriptions with white-space: pre-line or pre-wrap
SHOWS_NEWLINES = ("edwardjames.com", "sextapes.com")


def strip_tags(markup: str, page_url: str) -> str:
    shows_newlines = any(site in page_url for site in SHOWS_NEWLINES)

    class ToPlainText(HTMLParser):
        def __init__(self):
            super().__init__()
            self.reset()
            self.strict = False
            self.convert_charrefs = True
            self.text = []

        def handle_starttag(self, tag, attrs):
            if tag == "br":
                self.text.append("\n")

        def handle_endtag(self, tag):
            if tag in PARAGRAPH_TAGS:
                self.text.append(PARAGRAPH)
            elif tag in LINE_TAGS:
                self.text.append(LINE)

        def handle_data(self, data):
            # Most sites show the newlines in their text as spaces
            self.text.append(data if shows_newlines else re.sub(r"\s*\n\s*", " ", data))

        def get_data(self):
            # block boundaries do not stack the way consecutive <br>s do
            return re.sub(
                r"[ \n\f\v]*[\n\f\v][ \n\f\v]*",
                lambda run: (
                    "\n\n" if PARAGRAPH in run[0] or run[0].count("\n") > 1 else "\n"
                ),
                "".join(self.text),
            )

    s = ToPlainText()
    # Some sites escape their markup, which would otherwise come out as visible tags
    s.feed(html.unescape(markup).replace("\r\n", "\n"))
    s.close()
    return normalize("NFKD", s.get_data()).strip()


def fetch_page_props(url: str) -> dict | None:
    r = requests.get(url)

    if r.status_code != 200:
        log.error(f"Failed to fetch page HTML: {r.status_code}")
        return None

    matches = re.findall(
        r'(?:<script id="__NEXT_DATA__" type="application\/json">({.+})<\/script>)',
        r.text,
        re.MULTILINE,
    )
    if not matches:
        log.error("Could not find JSON data on page")
        return None

    parsed_json = json.loads(matches[0])

    if not (content := dig(parsed_json, "props", "pageProps")):
        log.error("Could not find page props in JSON data")

    return content


def site_url(site: str, page_url: str) -> str:
    if site in NO_SITE_OF_THEIR_OWN:
        return f"https://{urllib.parse.urlparse(page_url).netloc}"
    return f"https://{site}"


def make_performer_url(slug: str, site: str, page_url: str) -> str:
    paths = {"jamie-young.com": "girls", "pascalssubsluts.com": "sluts"}
    path = paths.get(site, "models")
    return f"{site_url(site, page_url)}/{path}/{slug}"


def get_studio(site: str, page_url: str) -> ScrapedStudio:
    name = studio_map.get(site, site)
    studio: ScrapedStudio = {
        "name": name,
        "urls": [site_url(site, page_url)],
    }
    if name == "Suck This Dick":
        studio["parent"] = get_studio("hobybuchanon.com", page_url)
    return studio


def get_code(site: str, raw_scene: dict) -> str | None:
    # A prefix without a number (bbb_lezlie_robert01) is just the brand, not a code
    if (scene_code := dig(raw_scene, "scene_code")) and (
        match := re.match(r"^([^_]*\d[^_]*)", scene_code)
    ):
        return match.group(1)

    if (trailer := dig(raw_scene, "trailer_url")) and (
        match := re.search(r"^(\w{2,3}\d{4})", trailer.split("/")[-1])
    ):
        return match.group(1)

    if _id := dig(raw_scene, "id"):
        return str(_id)


def looks_like_image(url: str) -> bool:
    # Some CDNs serve images from extensionless paths with a generic content-type
    # so we sniff the magic bytes instead of trusting the URL
    try:
        r = requests.get(url, headers={"Range": "bytes=0-11"}, timeout=5)
    except requests.RequestException:
        return False
    header = r.content
    return (
        header.startswith((b"\xff\xd8\xff", b"\x89PNG", b"GIF8"))
        or header[8:12] == b"WEBP"
    )


def torso_variant(url: str) -> str:
    # Convert a thumbnail URL to a torso variant URL
    torso_image_url = re.sub(r"^(.*)(\.jpg)", r"\1_torso\2", url)
    # if it exists, use the torso variant, otherwise fall back to the original URL
    r = requests.head(torso_image_url)
    if r.status_code == 200:
        return torso_image_url
    return url


def to_scraped_performer(raw_performer: dict, page_url: str) -> ScrapedPerformer:
    # Convert dict keys to lower case because, of couse, they can come in differently depending on studio.
    raw_performer = {key.lower(): value for key, value in raw_performer.items()}
    # The gay network hubs keep the stats as label/value pairs and omit gender and site_domain
    raw_performer |= {
        label.lower(): value for label, value in raw_performer.get("fields") or []
    }
    site = raw_performer.get("site_domain") or urllib.parse.urlparse(page_url).netloc

    # Studios that do not use units for measurements, but are obviously not metric.
    STUDIO_USES_IMPERIAL = [
        "blakemason.com",
        "joeschmoevideos.com",
        "jizzaddiction.com",
        "shehergirls.com",
    ]

    performer: ScrapedPerformer = {
        "name": raw_performer["name"],
        "urls": [make_performer_url(raw_performer["slug"], site, page_url)],
    }
    tags: list[ScrapedTag] = []

    if gender := raw_performer.get("gender"):
        performer["gender"] = gender

    if image := raw_performer.get("thumb") or raw_performer.get("thumbnail"):
        image = re.sub(r"^//", "https://", image)
        performer["images"] = [torso_variant(image)]

    if details := strip_tags(
        raw_performer.get("bio") or raw_performer.get("details") or "", page_url
    ):
        performer["details"] = details

    if (birthdate := raw_performer.get("birthdate")) and birthdate != "1969-12-31":
        performer["birthdate"] = birthdate

    if measurements := raw_performer.get("measurements"):
        # replace | with - for bra|waist|hips format
        measurements = measurements.replace("|", "-")
        performer["measurements"] = measurements

    if eye_color := raw_performer.get("eyes"):
        performer["eye_color"] = eye_color

    if ethnicity := dig(raw_performer, ("ethnicity", "race")):
        performer["ethnicity"] = ethnicity

    # Some sites entity-encode the feet/inch marks: 5&#039;8&quot;
    height = html.unescape(raw_performer.get("height") or "")
    if h := re.match(r"(\d+)\s*cm", height):
        performer["height"] = h.group(1)
    elif h := re.match(r"(\d+)\D+(\d+).+", height):
        height_cm = feetinches_to_cm(h.group(1), h.group(2))
        performer["height"] = str(height_cm)
    elif h := re.match(r"^(\d+)'$", height):
        performer["height"] = feetinches_to_cm(h.group(1), 0)
    elif h := re.match(r"^(\d\.\d\d)$", height):
        height_cm = float(h.group(1)) * 100
        performer["height"] = str(height_cm)
    elif h := re.match(r"^\d+$", height):
        performer["height"] = h.group(0)

    if (weight_lb := raw_performer.get("weight")) and (
        w := re.match(r"(\d+)\slbs?", weight_lb)
    ):
        weight_kg = round(float(w.group(1)) / 2.2046)
        performer["weight"] = str(weight_kg)
    elif (weight_kg := raw_performer.get("weight")) and (
        w := re.match(r"(\d+)\skg", weight_kg)
    ):
        performer["weight"] = str(w.group(1))
    elif (weight_nounits := raw_performer.get("weight")) and (
        w := re.match(r"^([\d\.]+)$", weight_nounits)
    ):
        performer["weight"] = (
            lbs_to_kg(w.group(1)) if site in STUDIO_USES_IMPERIAL else str(w.group(1))
        )

    if (penis_nounits := raw_performer.get("dick size")) and (
        s := re.match(r"^([\d\.]+)$", penis_nounits)
    ):
        performer["penis_length"] = (
            feetinches_to_cm(0, s.group(1))
            if site in STUDIO_USES_IMPERIAL
            else str(s.group(1))
        )

    if circumcised := raw_performer.get("cut / uncut"):
        performer["circumcised"] = circumcised.capitalize()

    if hair_color := raw_performer.get("hair"):
        performer["hair_color"] = hair_color

    if country := raw_performer.get("born"):
        performer["country"] = guess_nationality(country)

    if twitter := raw_performer.get("twitter", "").removeprefix("@"):
        performer["urls"].append(f"https://twitter.com/{twitter}")

    if instagram := raw_performer.get("instagram", "").removeprefix("@"):
        performer["urls"].append(f"https://www.instagram.com/{instagram}")

    if "orientation" in raw_performer:
        tags.append({"name": raw_performer["orientation"]})
    if "sexual positions" in raw_performer:
        for x in raw_performer["sexual positions"].split(" "):
            tags.append({"name": x})
    if "body" in raw_performer:
        tags.append({"name": raw_performer["body"]})
    if "pubic" in raw_performer:
        tags.append({"name": raw_performer["pubic"] + " Pubes"})
    if tags:
        performer["tags"] = tags

    return performer


def to_scraped_group(raw_movie: dict, page_url: str) -> ScrapedGroup:
    movie: ScrapedGroup = {
        "name": raw_movie["title"],
    }

    if date := raw_movie.get("publish_date"):
        movie["date"] = date[:10].replace("/", "-")

    if duration := to_seconds(raw_movie.get("videos_duration")):
        movie["duration"] = str(duration)

    if cover := raw_movie.get("trailer_screencap"):
        movie["front_image"] = cover

    site = raw_movie["site_domain"]
    movie["studio"] = get_studio(site, page_url)

    # There is no reliable way to construct a movie URL from the data

    return movie


def to_scraped_scene_from_content(raw_scene: dict, page_url: str) -> ScrapedScene:
    log.debug(f"Raw scene data: {json.dumps(raw_scene)}")
    site = raw_scene["site_domain"]
    scene: ScrapedScene = {}

    if title := (raw_scene.get("title") or "").strip():
        scene["title"] = title
    if date := raw_scene.get("publish_date"):
        scene["date"] = date[:10].replace("/", "-")
    if details := strip_tags(raw_scene.get("description") or "", page_url):
        scene["details"] = details
    if code := get_code(site, raw_scene):
        scene["code"] = code
    if duration := to_seconds(raw_scene.get("seconds_duration")) or to_seconds(
        raw_scene.get("videos_duration")
    ):
        scene["duration"] = duration
    if models := raw_scene.get("models_thumbs"):
        scene["performers"] = [
            {
                "name": x["name"],
                **(
                    {"images": [re.sub(r"^//", "https://", thumb)]}
                    if (thumb := x.get("thumb"))
                    else {}
                ),
                "urls": [make_performer_url(x["slug"], site, page_url)],
            }
            for x in models
        ]
    if tags := raw_scene.get("tags"):
        # add fixed tag "Virtual Reality" for VR studios
        if site in ("vrhush.com") and "Virtual Reality" not in tags:
            tags.append("Virtual Reality")
        scene["tags"] = [{"name": x} for x in tags]

    scene["studio"] = get_studio(site, page_url)
    # PurgatoryX splits its catalogue into "Heaven" and "Hell" series, tagged
    # as such; StashDB models them as child studios of PurgatoryX
    if site == "purgatoryx.com" and (
        series := next(
            (t for t in raw_scene.get("tags", []) if t in ("Heaven", "Hell")), None
        )
    ):
        scene["studio"] = {"name": series, "parent": get_studio(site, page_url)}

    # trailer seems to give the best quality image (2024/08/28)
    # trailer_screencap is what's shown on most sites
    # extra_thumbnails has the best sizes and in most cases the first one is the same as thumb
    # thumb is a good fallback if extra_thumbnails is not available
    # final fallback is special_thumbnails
    cover_candidates = filter(
        None,
        (
            dig(raw_scene, "trailer"),
            dig(raw_scene, "poster_url"),
            dig(raw_scene, "trailer_screencap"),
            dig(raw_scene, "extra_thumbnails", 0),
            dig(raw_scene, "thumb"),
            dig(raw_scene, "special_thumbnails", 0),
        ),
    )
    # No animated scene covers
    img_exts = (".jpg", ".jpeg", ".png")

    if scene_cover := next(
        (
            x
            for x in cover_candidates
            if type(x) is str and (x.endswith(img_exts) or looks_like_image(x))
        ),
        None,
    ):
        scene["image"] = re.sub(r"^//", "https://", scene_cover)

    # There is no reliable way to construct a scene URL from the data

    return scene


def to_scraped_scene_from_video(raw_scene: dict, page_url: str) -> ScrapedScene:
    # A different format is in the wild that uses the "video" element in the JSON provided in the script
    # This format uses a different structure than the "content" element that most sites employ.
    # Currently only NYSeed and MadBros use this format, and their performer sub-objects
    # already differ (NYSeed has username/gender, MadBros doesn't), so this section may be
    # under rapid revision as more sites become known
    site = urllib.parse.urlparse(raw_scene["thumbnail"]["url"]).netloc
    scene: ScrapedScene = {}

    if title := (raw_scene.get("title") or "").strip():
        scene["title"] = title
    if date := raw_scene.get("createdAt"):
        scene["date"] = date[:10].replace("/", "-")
    if details := strip_tags(raw_scene.get("description") or "", page_url):
        scene["details"] = details
    if scene_id := dig(raw_scene, ("id", "_id")):
        scene["code"] = str(scene_id)
    if duration := to_seconds(raw_scene.get("duration")) or to_seconds(
        dig(raw_scene, "video", "duration")
    ):
        scene["duration"] = duration
    if models := raw_scene.get("performers"):
        scene["performers"] = [
            ScrapedPerformer(name=x["name"], image=x["avatar"]) for x in models
        ]
    if tags := raw_scene.get("categories"):
        scene["tags"] = [{"name": x["name"]} for x in tags]

    studio = get_studio(site, page_url)
    # The thumbnail CDN host used to identify the studio isn't a real, browsable
    # site URL - use the domain the scene was actually requested from instead
    studio["urls"] = [f"https://{urllib.parse.urlparse(page_url).netloc}"]
    scene["studio"] = studio
    scene["image"] = raw_scene["thumbnail"]["url"]

    return scene


def scrape_scene(url: str) -> ScrapedScene | None:
    if not (props := fetch_page_props(url)):
        return None

    scene: ScrapedScene = {}
    if content := props.get("content"):
        # Members-only parts of a shoot are public only in the trailer page's
        # related_scenes, so they're addressed as <trailer url>#<content id>
        if (part := urllib.parse.urlparse(url).fragment) and part != str(content["id"]):
            content = next(
                (x for x in content.get("related_scenes", []) if str(x["id"]) == part),
                None,
            )
            if not content:
                log.error(f"No related scene with id {part} on this page")
                return None
        scene = to_scraped_scene_from_content(content, url)
    if video := props.get("video"):
        scene = to_scraped_scene_from_video(video, url)
    scene["urls"] = [url]

    # some sites nest the playlist under "data", others (PurgatoryX) put it at the top level
    if playlist := dig(props, "playlist", "data", 0) or (
        dig(props, "playlist", "title") and props["playlist"]
    ):
        scene["groups"] = [to_scraped_group(playlist, url)]

    return scene


def scrape_performer(url: str) -> ScrapedPerformer | None:
    if not (props := fetch_page_props(url)):
        return None

    # jamie-young.com calls it "girl", and wraps the owner's own page in a result list
    raw_performer = props.get("model") or dig(props, "girl", "data", 0) or props["girl"]
    return to_scraped_performer(raw_performer, url)


if __name__ == "__main__":
    op, args = scraper_args()

    result = None
    match op, args:
        case "scene-by-url", {"url": url} if url:
            result = scrape_scene(tour_url(clean_url(follow_legacy_redirect(url))))
        case "performer-by-url", {"url": url} if url:
            result = scrape_performer(tour_url(clean_url(url)))
        case _:
            log.error(f"Invalid operation: {op}")
            sys.exit(1)

    if result:
        result = replace_all(result, "url", fix_url)
        result = replace_all(result, "urls", fix_url)
    print(json.dumps(result))
