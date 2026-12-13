import base64
import json
import re
import sys
from argparse import ArgumentParser
from collections.abc import Callable, Mapping, Sequence
from functools import cache, reduce
from inspect import currentframe
from pathlib import Path
from typing import Any, Literal, TypeVar, cast, overload
from urllib.request import Request, urlopen

_MISSING = object()

T = TypeVar("T")

ScraperOperation = Literal[
    "performer-by-name",
    "performer-by-fragment",
    "performer-by-url",
    "movie-by-url",
    "group-by-url",
    "scene-by-name",
    "scene-by-url",
    "scene-by-fragment",
    "scene-by-query-fragment",
    "gallery-by-url",
    "gallery-by-fragment",
    "image-by-url",
    "image-by-fragment",
]


@overload
def dig(
    c: Mapping[Any, Any] | Sequence[Any], *keys: str | int | tuple[str | int, ...]
) -> Any: ...
@overload
def dig(
    c: Mapping[Any, Any] | Sequence[Any],
    *keys: str | int | tuple[str | int, ...],
    default: T,
) -> T | Any: ...
def dig(
    c: Mapping[Any, Any] | Sequence[Any],
    *keys: str | int | tuple[str | int, ...],
    default: Any = None,
) -> Any:
    """
    Helper function to get a value from a nested Mapping (e.g. dict) or Sequence
    (e.g. list, tuple)

    If a key is a tuple the items will be tried in order until a value is found

    The found value is inherently untyped (it's Any), since it comes from an
    untyped nested structure - but if a typed `default` is given, the return
    type is narrowed to `type(default) | Any` instead of a bare `Any`, so a
    type checker can still catch a `default` that's obviously the wrong shape
    for how the result is used.

    :param c: Mapping or Sequence to search
    :param keys: keys to search for
    :param default: default value to return if not found at any point along the path
    :return: value if found, else `default`

    >>> obj = {"a": {"b": ["c", "d"], "f": {"g": "h"}}}
    >>> dig(obj, "a", "b", 1)
    'd'
    >>> dig(obj, "a", ("e", "f"), "g")
    'h'
    """

    def inner(d, key: str | int | tuple[str | int, ...]):
        if d is _MISSING:
            return _MISSING
        candidates = key if isinstance(key, tuple) else (key,)
        if isinstance(d, Mapping):
            return next((d[k] for k in candidates if k in d), _MISSING)
        if isinstance(d, Sequence) and not isinstance(d, (str, bytes)):
            return next(
                (
                    d[i]
                    for i in candidates
                    if isinstance(i, int) and -len(d) <= i < len(d)
                ),
                _MISSING,
            )
        return _MISSING

    result = reduce(inner, keys, c)
    return default if result is _MISSING else result


M = TypeVar("M", bound=Mapping[str, Any])


def replace_all(obj: M, key: str, replacement: Callable[[T], T]) -> M:
    """
    Helper function to recursively replace values in a nested dict, returning a new dict

    If the key refers to a list the replacement function will be called for each item

    :param obj: dict to search
    :param key: key to search for
    :param replacement: function called on the value to replace it
    :return: new dict

    >>> obj = {"a": {"b": ["c", "d"], "f": {"g": "h"}}}
    >>> replace_all(obj, "g", lambda x: x.upper()) # Replace a single item
    {'a': {'b': ['c', 'd'], 'f': {'g': 'H'}}}
    >>> replace_all(obj, "b", lambda x: x.upper()) # Replace all items in a list
    {'a': {'b': ['C', 'D'], 'f': {'g': 'h'}}}
    >>> replace_all(obj, "z", lambda x: x.upper()) # Do nothing if the key is not found
    {'a': {'b': ['c', 'd'], 'f': {'g': 'h'}}}
    """
    if not isinstance(obj, dict):
        return obj

    new = {}
    for k, v in obj.items():
        if k == key:
            if isinstance(v, list):
                new[k] = [replacement(x) for x in v]
            else:
                new[k] = replacement(v)
        elif isinstance(v, dict):
            new[k] = replace_all(v, key, replacement)
        elif isinstance(v, list):
            new[k] = [replace_all(x, key, replacement) for x in v]
        else:
            new[k] = v
    return cast(M, new)


def replace_at(obj: M, *path: str, replacement: Callable[[T], T]) -> M:
    """
    Helper function to replace a value at a given path in a nested dict, returning a new dict

    If the path refers to a list the replacement function will be called for each item

    If the path does not exist, the replacement function will not be called and the dict will be returned as-is

    :param obj: dict to search
    :param path: path to search for
    :param replacement: function called on the value to replace it
    :return: new dict

    >>> obj = {"a": {"b": ["c", "d"], "f": {"g": "h"}}}
    >>> replace_at(obj, "a", "f", "g", replacement=lambda x: x.upper()) # Replace a single item
    {'a': {'b': ['c', 'd'], 'f': {'g': 'H'}}}
    >>> replace_at(obj, "a", "b", replacement=lambda x: x.upper()) # Replace all items in a list
    {'a': {'b': ['C', 'D'], 'f': {'g': 'h'}}}
    >>> replace_at(obj, "a", "z", "g", replacement=lambda x: x.upper()) # Broken path, do nothing
    {'a': {'b': ['c', 'd'], 'f': {'g': 'h'}}}
    """

    def inner(d: Any, *keys: str) -> Any:
        match keys:
            case [k] if isinstance(d, dict) and k in d:
                if isinstance(d[k], list):
                    return {**d, k: [replacement(x) for x in d[k]]}
                return {**d, k: replacement(d[k])}
            case [k, *ks] if isinstance(d, dict) and k in d:
                return {**d, k: inner(d[k], *ks)}
            case _:
                return d

    return cast(M, inner(obj, *path))


def imperial_length_to_cm(value: str) -> str:
    """
    Converts a length in feet and/or inches to centimeters.

    Each number takes the unit written after it; a unitless number counts as
    inches, except that two bare numbers ("5 7") are read as feet then inches.

    Examples handled:
    - "5'7\"" -> "170"
    - "5ft 7in" -> "170"
    - "6'" -> "183"
    - "5'5''" -> "165"
    - "5`11``" -> "180"
    - "7.5\"" -> "19"
    - "7.50" -> "19"

    :param value: The string to parse
    :return: The length in cm as a string, rounded to the nearest integer.
             Returns empty string if input is empty or if no numbers found.
    """
    pattern = r"""
        (\d+(?:\.\d+)?)           # the number, decimals included
        \s*
        (?:                       # optional unit: a number without one is inches
            (?P<inches>
                ''|’’|``          # doubled marks before single ones, so '' isn't two feet marks
                |["”″]
                |inch(?:es)?\b|in\b
            )
            |(?P<feet>
                ['’′`]
                |f(?:oo|ee)?t\b   # ft, foot, feet
            )
        )?
    """
    if not value or not (
        parts := re.findall(pattern, value, re.IGNORECASE | re.VERBOSE)
    ):
        return ""

    match parts:
        case [(feet, "", ""), (inches, "", "")]:
            inches_total = float(feet) * 12 + float(inches)
        case _:
            inches_total = sum(
                float(number) * (12 if feet_marker else 1)
                for number, _, feet_marker in parts
            )

    rounded = round(inches_total * 2.54)
    return str(rounded) if rounded > 0 else ""


def lb_to_kg(value: str) -> str:
    """
    Converts a string representing weight (pounds) to kilograms.

    Examples handled:
    - "120 lbs" -> "54"
    - "130.5" -> "59"
    - "Weight: 115 lbs" -> "52"

    :param value: The string to parse
    :return: The weight in kg as a string, rounded to the nearest integer.
             Returns empty string if input is empty or on failure.
    """
    if not value:
        return ""

    LB_IN_KG = 0.45359237

    try:
        # Try direct conversion first (fastest)
        weight = float(value)
    except ValueError:
        # Try extracting the first float number found in the string
        match = re.search(r"(\d+(\.\d+)?)", value)
        if match:
            weight = float(match.group(1))
        else:
            return ""

    weight *= LB_IN_KG
    rounded = round(weight)
    return str(rounded) if rounded > 0 else ""


def image_data_url(response: Any) -> str | None:
    """
    Converts a fetched image response (requests, curl_cffi, ...) into a data URL,
    which Stash accepts anywhere it takes an image URL: use this for images that
    Stash can't download itself, like ones behind Cloudflare or a member cookie

    Returns None if the response is not an image, e.g. a challenge page

    >>> from types import SimpleNamespace
    >>> image_data_url(SimpleNamespace(headers={"Content-Type": "image/png; x=y"}, content=b"abc"))
    'data:image/png;base64,YWJj'
    >>> image_data_url(SimpleNamespace(headers={"Content-Type": "text/html"}, content=b"abc"))
    """
    mime = response.headers.get("Content-Type", "image/jpeg").split(";")[0].strip()
    if not mime.startswith("image/"):
        return None
    return f"data:{mime};base64,{base64.b64encode(response.content).decode()}"


def is_valid_url(url):
    """
    Checks if an URL is valid by making a HEAD request and ensuring the response code is 2xx

    >>> is_valid_url("not a url")
    False
    """
    try:
        req = Request(url, method="HEAD")
        with urlopen(req, timeout=10) as response:
            return 200 <= response.getcode() < 300
    # OSError covers URLError and timeouts, ValueError a malformed URL
    except (OSError, ValueError):
        return False


def caller_path() -> Path | None:
    """
    The file that called the function calling this one: how py_common helpers find the
    scraper they are working for, so its config and cache can be kept next to it

    Returns None when there is no such file, as in an interactive session
    """
    frame = currentframe()
    for _ in range(2):
        frame = frame and frame.f_back
    if not frame or (filename := frame.f_code.co_filename).startswith("<"):
        return None
    return Path(filename).absolute()


@cache
def own_url_patterns() -> tuple[str, ...]:
    """
    The `url:` patterns declared in this scraper's YAML file(s)

    These are read from the YAML files next to the invoked script that refer to it
    by name, and from the YAML files in the working directory that refer to it by the
    exact path Stash was given: Stash runs a script from its scraper's directory, which
    isn't the script's own when a YAML file calls another scraper's script directly
    like for example with `../Altwolia/scrape.py`
    """
    script = Path(sys.argv[0]).resolve()
    candidates = [(yml, script.name) for yml in sorted(script.parent.glob("*.yml"))]
    if Path.cwd().resolve() != script.parent:
        candidates += [(yml, sys.argv[0]) for yml in sorted(Path.cwd().glob("*.yml"))]
    patterns: list[str] = []
    for yml, needle in candidates:
        if needle not in (text := yml.read_text(encoding="utf-8")):
            continue
        url_indent = None
        for line in text.splitlines():
            if not (stripped := line.strip()) or stripped.startswith("#"):
                continue
            indent = len(line) - len(line.lstrip())
            if key := re.fullmatch(r"(-\s+)?url:(\s+&\S+)?", stripped):
                url_indent = indent + len(key.group(1) or "")
            elif (
                url_indent is not None
                and indent >= url_indent
                and stripped.startswith("- ")
            ):
                item = stripped[2:].strip().strip("'\"")
                # queryURLReplace also has a `url:` key, but its items are mappings
                if not re.match(r"[\w-]+:(\s|$)", item):
                    patterns.append(item)
            else:
                url_indent = None
    return tuple(dict.fromkeys(patterns))


def is_own_url(url: str) -> bool:
    """
    Checks if an URL matches one of this scraper's own `url:` patterns, the same
    way Stash matches them: useful for skipping the unrelated URLs (IAFD, ThePornDB, etc.)
    that can be in a fragment's `urls`
    """
    return any(pattern in url for pattern in own_url_patterns())


def __default_parser(**kwargs: Any) -> ArgumentParser:
    parser = ArgumentParser(**kwargs)
    # Some scrapers can take extra arguments so we can
    # do rudimentary configuration in the YAML file
    parser.add_argument("extra", nargs="*")
    subparsers = parser.add_subparsers(dest="operation", required=True)

    # "Scrape with..." and the subsequent search box
    subparsers.add_parser(
        "performer-by-name", help="Search for performers"
    ).add_argument("--name", help="Performer name to search for")

    # The results of performer-by-name will be passed to this
    pbf = subparsers.add_parser("performer-by-fragment", help="Scrape a performer")
    # Technically there's more information in this fragment,
    # but in 99.9% of cases we only need the URL or the name
    pbf.add_argument("--url", help="Scene URL")
    pbf.add_argument("--name", help="Performer name to search for")

    # Filling in an URL and hitting the "Scrape" icon
    subparsers.add_parser(
        "performer-by-url", help="Scrape a performer by their URL"
    ).add_argument("--url")

    # Filling in an URL and hitting the "Scrape" icon
    subparsers.add_parser(  # DEPRECATED, USE group-by-url instead
        "movie-by-url", help="Scrape a movie by its URL"
    ).add_argument("--url")

    subparsers.add_parser(
        "group-by-url", help="Scrape a group by its URL"
    ).add_argument("--url")

    # The looking glass search icon
    # name field is guaranteed to be filled by Stash
    subparsers.add_parser("scene-by-name", help="Scrape a scene by name").add_argument(
        "--name", help="Name to search for"
    )

    # Filling in an URL and hitting the "Scrape" icon
    subparsers.add_parser(
        "scene-by-url", help="Scrape a scene by its URL"
    ).add_argument("--url")

    # "Scrape with..."
    sbf = subparsers.add_parser("scene-by-fragment", help="Scrape a scene")
    sbf.add_argument("-u", "--url")
    sbf.add_argument("--id")
    sbf.add_argument("--title")  # Title will be filename if not set in Stash
    sbf.add_argument("--date")
    sbf.add_argument("--details")
    sbf.add_argument("--urls", nargs="+")

    # Tagger view or search box
    sbqf = subparsers.add_parser("scene-by-query-fragment", help="Scrape a scene")
    sbqf.add_argument("-u", "--url")
    sbqf.add_argument("--id")
    sbqf.add_argument("--title")  # Title will be filename if not set in Stash
    sbqf.add_argument("--code")
    sbqf.add_argument("--details")
    sbqf.add_argument("--director")
    sbqf.add_argument("--date")
    sbqf.add_argument("--urls", nargs="+")

    # Filling in an URL and hitting the "Scrape" icon
    subparsers.add_parser(
        "gallery-by-url", help="Scrape a gallery by its URL"
    ).add_argument("--url", help="Gallery URL")

    # "Scrape with..."
    gbf = subparsers.add_parser("gallery-by-fragment", help="Scrape a gallery")
    gbf.add_argument("-u", "--url")
    gbf.add_argument("--id")
    gbf.add_argument("--title")
    gbf.add_argument("--date")
    gbf.add_argument("--details")
    gbf.add_argument("--urls", nargs="+")

    subparsers.add_parser(
        "image-by-url", help="Scrape an image by its URL"
    ).add_argument("--url", help="Image URL")

    ibf = subparsers.add_parser("image-by-fragment", help="Scrape an image")
    ibf.add_argument("-u", "--url")
    ibf.add_argument("--id")
    ibf.add_argument("--title")
    ibf.add_argument("--date")
    ibf.add_argument("--details")
    ibf.add_argument("--urls", nargs="+")

    return parser


def scraper_args(**kwargs: Any) -> tuple[ScraperOperation, dict[str, Any]]:
    """
    Helper function to parse arguments for a scraper

    This allows scrapers to be called from the command line without
    piping JSON to stdin but also from Stash

    Returns a tuple of the operation and the parsed arguments: operation is one of
    - performer-by-name
    - performer-by-fragment
    - performer-by-url
    - movie-by-url
    - group-by-url
    - scene-by-name
    - scene-by-url
    - scene-by-fragment
    - scene-by-query-fragment
    - gallery-by-url
    - gallery-by-fragment
    - image-by-url
    - image-by-fragment

    A scraper can be configured to take extra arguments by adding them to the YAML file:
    ```yaml
    sceneByName:
      action: script
      script:
        - python
        - my-scraper.py
        - extra
        - args
        - scene-by-name
    ```

    When called from Stash through the above configuration this function would return:
    ```python
    ("scene-by-name", {"extra": ["extra", "args"], "name": "scene name"})
    ```
    """

    parser = __default_parser(**kwargs)
    args = vars(parser.parse_args())

    # If stdin is not connected to a TTY the script is being executed by Stash
    if not sys.stdin.isatty():
        try:
            stash_fragment = json.load(sys.stdin)
            args.update(stash_fragment)
        except json.decoder.JSONDecodeError:
            # This would only happen if Stash passed invalid JSON
            sys.exit(69)

    return args.pop("operation"), args


def find_country(place: str) -> str | None:
    """
    Finds the country in a free-text place such as a birthplace or a nationality

    Understands country names, demonyms and US states, with or without commas

    >>> find_country("Berlin, Germany")
    'Germany'
    >>> find_country("Prague Czech Republic")
    'Czech Republic'
    >>> find_country("Albuquerque New Mexico")
    'USA'
    >>> find_country("Bexley, U.K.")
    'United Kingdom'
    >>> find_country("Chicago IL")
    'USA'
    >>> find_country("Mexico, MO")
    'USA'
    >>> find_country("Rio de Janeiro")
    """
    parts = [part.strip() for part in place.replace(".", "").split(",")]
    # Places go from specific to general, so the country is at the end
    for i, part in reversed(list(enumerate(parts))):
        # A lone two-letter code is as likely an ISO country code (CA, DE, IN) as a state
        if i and part.lower() in _US_state_codes:
            return "USA"
        words = part.split()
        # Lowercase state codes are ordinary words: "de", "la", "in"
        if (
            len(words) > 1
            and words[-1].isupper()
            and words[-1].lower() in _US_state_codes
        ):
            return "USA"
        # Longest first so that "New Mexico" is not mistaken for Mexico
        for start in range(len(words)):
            if (tail := " ".join(words[start:]).lower()) in _countries:
                return _countries[tail]


def guess_nationality(country: str) -> str:
    """
    Tries to guess the country from a string

    Returns the original string if no match is found

    >>> guess_nationality("Los Angeles, CA")
    'USA'
    >>> guess_nationality("CA")
    'CA'
    >>> guess_nationality("Dominican")
    'Dominican Republic'
    >>> guess_nationality("Riga Latvia")
    'Latvia'
    >>> guess_nationality("Sevastopol Crimea")
    'Sevastopol Crimea'
    """
    return find_country(country) or country


US_states = [
    "AK",
    "AL",
    "AR",
    "AZ",
    "CA",
    "CO",
    "CT",
    "DC",
    "DE",
    "FL",
    "GA",
    "HI",
    "IA",
    "ID",
    "IL",
    "IN",
    "KS",
    "KY",
    "LA",
    "MA",
    "MD",
    "ME",
    "MI",
    "MN",
    "MO",
    "MS",
    "MT",
    "NC",
    "ND",
    "NE",
    "NH",
    "NJ",
    "NM",
    "NV",
    "NY",
    "OH",
    "OK",
    "OR",
    "PA",
    "RI",
    "SC",
    "SD",
    "TN",
    "TX",
    "UT",
    "VA",
    "VT",
    "WA",
    "WI",
    "WV",
    "WY",
    "Alabama",
    "Alaska",
    "Arizona",
    "Arkansas",
    "California",
    "Colorado",
    "Connecticut",
    "Delaware",
    "Florida",
    "Georgia",
    "Hawaii",
    "Idaho",
    "Illinois",
    "Indiana",
    "Iowa",
    "Kansas",
    "Kentucky",
    "Louisiana",
    "Maine",
    "Maryland",
    "Massachusetts",
    "Michigan",
    "Minnesota",
    "Mississippi",
    "Missouri",
    "Montana",
    "Nebraska",
    "Nevada",
    "New Hampshire",
    "New Jersey",
    "New Mexico",
    "New York",
    "North Carolina",
    "North Dakota",
    "Ohio",
    "Oklahoma",
    "Oregon",
    "Pennsylvania",
    "Rhode Island",
    "South Carolina",
    "South Dakota",
    "Tennessee",
    "Texas",
    "Utah",
    "Vermont",
    "Virginia",
    "Washington",
    "West Virginia",
    "Wisconsin",
    "Wyoming",
]

_US_state_codes = {s.lower() for s in US_states if len(s) == 2}

demonyms = {
    # https://en.wikipedia.org/wiki/List_of_adjectival_and_demonymic_forms_for_countries_and_nations
    "abkhaz": "Abkhazia",
    "abkhazian": "Abkhazia",
    "afghan": "Afghanistan",
    "african american": "USA",
    "albanian": "Albania",
    "algerian": "Algeria",
    "american samoan": "American Samoa",
    "american": "USA",
    "andorran": "Andorra",
    "angolan": "Angola",
    "anguillan": "Anguilla",
    "antarctic": "Antarctica",
    "antiguan": "Antigua and Barbuda",
    "argentine": "Argentina",
    "argentinian": "Argentina",
    "armenian": "Armenia",
    "aruban": "Aruba",
    "australian": "Australia",
    "austrian": "Austria",
    "azerbaijani": "Azerbaijan",
    "azeri": "Azerbaijan",
    "bahamian": "Bahamas",
    "bahraini": "Bahrain",
    "bangladeshi": "Bangladesh",
    "barbadian": "Barbados",
    "barbudan": "Antigua and Barbuda",
    "basotho": "Lesotho",
    "belarusian": "Belarus",
    "belgian": "Belgium",
    "belizean": "Belize",
    "beninese": "Benin",
    "beninois": "Benin",
    "bermudan": "Bermuda",
    "bermudian": "Bermuda",
    "bhutanese": "Bhutan",
    "biot": "British Indian Ocean Territory",
    "bissau-guinean": "Guinea-Bissau",
    "bolivian": "Bolivia",
    "bonaire": "Bonaire",
    "bonairean": "Bonaire",
    "bosnian": "Bosnia and Herzegovina",
    "botswanan": "Botswana",
    "bouvet island": "Bouvet Island",
    "brazilian": "Brazil",
    "british virgin island": "Virgin Islands, British",
    "british": "United Kingdom",
    "bruneian": "Brunei",
    "bulgarian": "Bulgaria",
    "burkinabé": "Burkina Faso",
    "burmese": "Burma",
    "burundian": "Burundi",
    "cabo verdean": "Cabo Verde",
    "cambodian": "Cambodia",
    "cameroonian": "Cameroon",
    "canadian": "Canada",
    "cantonese": "Hong Kong",
    "caymanian": "Cayman Islands",
    "central african": "Central African Republic",
    "chadian": "Chad",
    "channel island": "Guernsey",
    "chilean": "Chile",
    "chinese": "China",
    "christmas island": "Christmas Island",
    "cocos island": "Cocos (Keeling) Islands",
    "colombian": "Colombia",
    "comoran": "Comoros",
    "comorian": "Comoros",
    "congolese": "Congo",
    "cook island": "Cook Islands",
    "costa rican": "Costa Rica",
    "croatian": "Croatia",
    "cuban": "Cuba",
    "curaçaoan": "Curaçao",
    "cypriot": "Cyprus",
    "czech": "Czech Republic",
    "danish": "Denmark",
    "djiboutian": "Djibouti",
    "dominican": "Dominican Republic",
    "dutch": "Netherlands",
    "ecuadorian": "Ecuador",
    "egyptian": "Egypt",
    "emirati": "United Arab Emirates",
    "emiri": "United Arab Emirates",
    "emirian": "United Arab Emirates",
    "english people": "England",
    "english": "England",
    "equatoguinean": "Equatorial Guinea",
    "equatorial guinean": "Equatorial Guinea",
    "eritrean": "Eritrea",
    "estonian": "Estonia",
    "ethiopian": "Ethiopia",
    "european": "European Union",
    "falkland island": "Falkland Islands",
    "faroese": "Faroe Islands",
    "fijian": "Fiji",
    "filipino": "Philippines",
    "finnish": "Finland",
    "formosan": "Taiwan",
    "french guianese": "French Guiana",
    "french polynesian": "French Polynesia",
    "french southern territories": "French Southern Territories",
    "french": "France",
    "futunan": "Wallis and Futuna",
    "gabonese": "Gabon",
    "gambian": "Gambia",
    "georgian": "Georgia",
    "german": "Germany",
    "ghanaian": "Ghana",
    "gibraltar": "Gibraltar",
    "greek": "Greece",
    "greenlandic": "Greenland",
    "grenadian": "Grenada",
    "guadeloupe": "Guadeloupe",
    "guamanian": "Guam",
    "guatemalan": "Guatemala",
    "guinean": "Guinea",
    "guyanese": "Guyana",
    "haitian": "Haiti",
    "heard island": "Heard Island and McDonald Islands",
    "hellenic": "Greece",
    "herzegovinian": "Bosnia and Herzegovina",
    "honduran": "Honduras",
    "hong kong": "Hong Kong",
    "hong konger": "Hong Kong",
    "hungarian": "Hungary",
    "icelandic": "Iceland",
    "indian": "India",
    "indonesian": "Indonesia",
    "iranian": "Iran",
    "iraqi": "Iraq",
    "irish": "Ireland",
    "israeli": "Israel",
    "israelite": "Israel",
    "italian": "Italy",
    "ivorian": "Ivory Coast",
    "jamaican": "Jamaica",
    "jan mayen": "Jan Mayen",
    "japanese": "Japan",
    "jordanian": "Jordan",
    "kazakh": "Kazakhstan",
    "kazakhstani": "Kazakhstan",
    "kenyan": "Kenya",
    "kirghiz": "Kyrgyzstan",
    "kirgiz": "Kyrgyzstan",
    "kiribati": "Kiribati",
    "korean": "South Korea",
    "kosovan": "Kosovo",
    "kosovar": "Kosovo",
    "kuwaiti": "Kuwait",
    "kyrgyz": "Kyrgyzstan",
    "kyrgyzstani": "Kyrgyzstan",
    "lao": "Lao People's Democratic Republic",
    "laotian": "Lao People's Democratic Republic",
    "latvian": "Latvia",
    "lebanese": "Lebanon",
    "lettish": "Latvia",
    "liberian": "Liberia",
    "libyan": "Libya",
    "liechtensteiner": "Liechtenstein",
    "lithuanian": "Lithuania",
    "luxembourg": "Luxembourg",
    "luxembourgish": "Luxembourg",
    "macanese": "Macau",
    "macedonian": "North Macedonia",
    "magyar": "Hungary",
    "mahoran": "Mayotte",
    "malagasy": "Madagascar",
    "malawian": "Malawi",
    "malaysian": "Malaysia",
    "maldivian": "Maldives",
    "malian": "Mali",
    "malinese": "Mali",
    "maltese": "Malta",
    "manx": "Isle of Man",
    "marshallese": "Marshall Islands",
    "martinican": "Martinique",
    "martiniquais": "Martinique",
    "mauritanian": "Mauritania",
    "mauritian": "Mauritius",
    "mcdonald islands": "Heard Island and McDonald Islands",
    "mexican": "Mexico",
    "moldovan": "Moldova",
    "monacan": "Monaco",
    "mongolian": "Mongolia",
    "montenegrin": "Montenegro",
    "montserratian": "Montserrat",
    "monégasque": "Monaco",
    "moroccan": "Morocco",
    "motswana": "Botswana",
    "mozambican": "Mozambique",
    "myanma": "Myanmar",
    "namibian": "Namibia",
    "nauruan": "Nauru",
    "nepalese": "Nepal",
    "nepali": "Nepal",
    "netherlandic": "Netherlands",
    "new caledonian": "New Caledonia",
    "new zealand": "New Zealand",
    "ni-vanuatu": "Vanuatu",
    "nicaraguan": "Nicaragua",
    "nigerian": "Nigeria",
    "nigerien": "Niger",
    "niuean": "Niue",
    "norfolk island": "Norfolk Island",
    "northern irish": "Northern Ireland",
    "northern marianan": "Northern Mariana Islands",
    "norwegian": "Norway",
    "omani": "Oman",
    "pakistani": "Pakistan",
    "palauan": "Palau",
    "palestinian": "Palestine",
    "panamanian": "Panama",
    "papua new guinean": "Papua New Guinea",
    "papuan": "Papua New Guinea",
    "paraguayan": "Paraguay",
    "persian": "Iran",
    "peruvian": "Peru",
    "philippine": "Philippines",
    "pitcairn island": "Pitcairn Islands",
    "polish": "Poland",
    "portuguese": "Portugal",
    "puerto rican": "Puerto Rico",
    "qatari": "Qatar",
    "romanian": "Romania",
    "russian": "Russia",
    "rwandan": "Rwanda",
    "saba": "Saba",
    "saban": "Saba",
    "sahraouian": "Western Sahara",
    "sahrawi": "Western Sahara",
    "sahrawian": "Western Sahara",
    "salvadoran": "El Salvador",
    "sammarinese": "San Marino",
    "samoan": "Samoa",
    "saudi arabian": "Saudi Arabia",
    "saudi": "Saudi Arabia",
    "scottish": "Scotland",
    "senegalese": "Senegal",
    "serbian": "Serbia",
    "seychellois": "Seychelles",
    "sierra leonean": "Sierra Leone",
    "singapore": "Singapore",
    "singaporean": "Singapore",
    "slovak": "Slovakia",
    "slovene": "Slovenia",
    "slovenian": "Slovenia",
    "solomon island": "Solomon Islands",
    "somali": "Somalia",
    "somalilander": "Somaliland",
    "south african": "South Africa",
    "south georgia island": "South Georgia and the South Sandwich Islands",
    "south ossetian": "South Ossetia",
    "south sandwich island": "South Georgia and the South Sandwich Islands",
    "south sudanese": "South Sudan",
    "spanish": "Spain",
    "sri lankan": "Sri Lanka",
    "sudanese": "Sudan",
    "surinamese": "Suriname",
    "svalbard resident": "Svalbard",
    "swati": "Eswatini",
    "swazi": "Eswatini",
    "swedish": "Sweden",
    "swiss": "Switzerland",
    "syrian": "Syrian Arab Republic",
    "taiwanese": "Taiwan",
    "tajikistani": "Tajikistan",
    "tanzanian": "Tanzania",
    "thai": "Thailand",
    "timorese": "Timor-Leste",
    "tobagonian": "Trinidad and Tobago",
    "togolese": "Togo",
    "tokelauan": "Tokelau",
    "tongan": "Tonga",
    "trinidadian": "Trinidad and Tobago",
    "tunisian": "Tunisia",
    "turkish": "Turkey",
    "turkmen": "Turkmenistan",
    "turks and caicos island": "Turks and Caicos Islands",
    "tuvaluan": "Tuvalu",
    "ugandan": "Uganda",
    "ukrainian": "Ukraine",
    "uruguayan": "Uruguay",
    "uzbek": "Uzbekistan",
    "uzbekistani": "Uzbekistan",
    "vanuatuan": "Vanuatu",
    "vatican": "Vatican City State",
    "venezuelan": "Venezuela",
    "vietnamese": "Vietnam",
    "wallis and futuna": "Wallis and Futuna",
    "wallisian": "Wallis and Futuna",
    "welsh": "Wales",
    "yemeni": "Yemen",
    "zambian": "Zambia",
    "zimbabwean": "Zimbabwe",
    "åland island": "Åland Islands",
    "united states": "USA",
    **{s.lower(): "USA" for s in US_states if len(s) > 2},
}

_countries = {
    # Demonyms go last so that Georgia stays the US state
    **{name.lower(): name for name in demonyms.values()},
    "czechia": "Czech Republic",
    "great britain": "United Kingdom",
    "holland": "Netherlands",
    "korea": "South Korea",
    "the netherlands": "Netherlands",
    "uk": "United Kingdom",
    "united states of america": "USA",
    "us": "USA",
    **demonyms,
}
