import json
import re
import sys
import unicodedata
from urllib.parse import quote

from py_common import log
from py_common.config import get_config
from py_common.deps import ensure_requirements
from py_common.types import ScrapedScene
from py_common.util import dig, scraper_args

ensure_requirements("requests")
import requests

config = get_config(
    default="""
# URL of your Shoko server
url = http://localhost:8111

# Username and password for your Shoko server
username = Default
password =
"""
)

SHOKO_URL = str(config.url).rstrip("/")
TIMEOUT = 30


def login() -> requests.Session | None:
    credentials = {
        "user": str(config.username),
        "pass": str(config.password),
        "device": "Stash Scan",
    }
    res = requests.post(f"{SHOKO_URL}/api/auth", json=credentials, timeout=TIMEOUT)
    if res.status_code == 401:
        log.error("Shoko rejected the username/password set in 'config.ini'")
        return None
    res.raise_for_status()
    session = requests.Session()
    session.headers["apikey"] = res.json()["apikey"]
    return session


def studio_cast(shoko: requests.Session, series_id: int) -> dict | None:
    try:
        res = shoko.get(
            f"{SHOKO_URL}/api/v3/Series/{series_id}/Cast",
            params={"roleType": "Studio"},
            timeout=TIMEOUT,
        )
        res.raise_for_status()
    except requests.RequestException as e:
        log.warning(f"Failed to fetch studio data: {e}")
        return None
    return dig(res.json(), 0, "Staff")


def scene_from_fragment(fragment: dict) -> ScrapedScene | None:
    if not (path := dig(fragment, "files", 0, "path")):
        log.error("Scene has no file to look up in Shoko")
        return None
    filename = unicodedata.normalize("NFC", re.split(r"[\\/]", path)[-1])

    if not (shoko := login()):
        return None

    res = shoko.get(
        f"{SHOKO_URL}/api/ep/getbyfilename?filename={quote(filename, safe='')}",
        timeout=TIMEOUT,
    )
    if res.status_code == 404:
        log.info(f"'{filename}' is not matched in Shoko")
        return None
    res.raise_for_status()
    episode = res.json()
    log.debug(f"Found episode: {episode}")

    res = shoko.get(
        f"{SHOKO_URL}/api/serie/fromep", params={"id": episode["id"]}, timeout=TIMEOUT
    )
    res.raise_for_status()
    series = res.json()
    log.debug(f"Found series: {series}")

    title_parts = [
        series.get("name"),
        str(number).zfill(2) if (number := episode.get("epnumber")) else None,
        episode.get("name"),
    ]
    tags = [*series.get("tags", []), "ShokoAPI", "Hentai"]
    scene: ScrapedScene = {
        "title": " ".join(p for p in title_parts if p),
        "tags": [{"name": tag} for tag in tags],
    }
    if details := series.get("summary"):
        scene["details"] = details
    if date := episode.get("air"):
        scene["date"] = date
    if cover := dig(series, "art", "thumb", 0, "url"):
        scene["image"] = f"{SHOKO_URL}{cover}"
    if (
        (staff := studio_cast(shoko, series["id"]))
        and (name := staff.get("Name"))
        and (staff_id := staff.get("ID"))
    ):
        scene["studio"] = {
            "name": name,
            "image": f"{SHOKO_URL}/api/v3/Image/AniDB/Staff/{staff_id}",
        }
    return scene


if __name__ == "__main__":
    op, args = scraper_args()
    result = None
    match op, args:
        case "scene-by-fragment", fragment:
            try:
                result = scene_from_fragment(fragment)
            except requests.RequestException as e:
                log.error(f"Request to Shoko failed: {e}")
        case _:
            log.error(f"Operation: {op}, arguments: {json.dumps(args)}")
            sys.exit(1)

    print(json.dumps(result))
