# common proxy functions
# - set chrome user-agent
# bypassers
# - cloudscraper (pip)
# - flaresolverr/ byparr (external)

# automatic retries with cloudscraper then (flaresolverr/ byparr) if blocked
# caches flaresolverr cookies, userAgent for subsequent requests to same host

import html
import os
import re
import time
import json
import urllib.parse
from pathlib import Path

import py_common.log as log
from py_common.cache import cache_to_disk
from py_common.deps import ensure_requirements

ensure_requirements("requests", "cloudscraper")
import requests
import cloudscraper

# Sites block the literal default python-requests User-Agent
USER_AGENT = "stash-scraper/1.0"


class RequestBackend:
    name = "backend"

    @staticmethod
    def is_blocked(res):
        if res.status_code not in (403, 503):
            return False
        body = res.text[:4096].lower()
        return any(
            marker in body
            for marker in (
                "cloudflare",
                "cf-ray",
                "cf-chl",
                "challenge-platform",
                "just a moment",
                "attention required",
            )
        )

    def request(self, method, url, **kwargs):
        raise NotImplementedError


class RequestsBackend(RequestBackend):
    name = "requests"

    def __init__(self, proxies=None, useragent=USER_AGENT):
        self.session = requests.Session()
        if proxies:
            self.session.proxies = proxies
        self.session.headers.update({"User-Agent": useragent})

    def _apply_cache(self, url):
        cache_entry = cookie_cache.get(url)
        if cache_entry:
            log.debug(f"[proxy] Using cache for {url}")
            for cookie in cache_entry["cookies"]:
                self.session.cookies.set(
                    cookie["name"],
                    cookie["value"],
                    domain=cookie["domain"],
                    path=cookie["path"],
                )
            if cache_entry["useragent"]:
                self.session.headers.update({"User-Agent": cache_entry["useragent"]})
        return bool(cache_entry)

    def request(self, method, url, **kwargs):
        self._apply_cache(url)
        try:
            res = self.session.request(method, url, **kwargs)
            if not self.is_blocked(res):
                return res
            log.warning(f"[proxy] requests blocked ({res.status_code}).")
        except requests.exceptions.RequestException as e:
            log.warning(f"[proxy] Request failed: {e}.")
        raise Exception("Requests backend failed")


class CloudscraperBackend(RequestBackend):
    name = "cloudscraper"

    def __init__(self, proxies=None):
        self.scraper = cloudscraper.create_scraper()
        if proxies:
            self.scraper.proxies = proxies

    def request(self, method, url, **kwargs):
        try:
            res = self.scraper.request(method, url, **kwargs)
            if not self.is_blocked(res):
                return res
            log.warning(f"[proxy] Cloudscraper blocked ({res.status_code}).")
        except requests.exceptions.RequestException as e:
            log.warning(f"[proxy] Cloudscraper request failed: {e}")
        raise Exception("Cloudscraper backend failed")


class FlareSolverrBackend(RequestBackend):
    name = "flaresolverr"

    def __init__(self, proxies=None):
        # FlareSolverr takes a single proxy for every scheme
        self.proxy = next(iter((proxies or {}).values()), None)

    def request(self, method, url, **kwargs):
        if check_flaresolverr(FLARESOLVERR_URL):
            log.info(f"[proxy] trying FlareSolverr for {url}")
            # HEAD is not supported
            if method == "head":
                method = "get"
                log.warning(
                    "[proxy] HEAD not supported by FlareSolverr, using GET instead"
                )
            try:
                post_data = (
                    (kwargs.get("json") or kwargs.get("data"))
                    if method == "post"
                    else None
                )
                if params := kwargs.get("params"):
                    url = requests.Request("GET", url, params=params).prepare().url
                return flaresolverr_req(
                    url,
                    method=method,
                    postData=post_data,
                    proxy=self.proxy,
                    cookies=kwargs.get("cookies"),
                )
            except Exception as e:
                log.warning(f"[proxy] FlareSolverr request failed: {e}")
        else:
            raise Exception("FlareSolverr not detected")
        raise Exception("FlareSolverr backend failed")


## END REWRITE

FLARESOLVERR_URL = os.environ.get("FLARESOLVERR_URL", "http://localhost:8191/v1")


# Raises when FlareSolverr is unreachable, so only a successful check gets cached:
# otherwise starting FlareSolverr would go unnoticed until the cache expired
@cache_to_disk(ttl=86400)
def _flaresolverr_detected(url) -> bool:
    requests.get(url, timeout=5)
    log.debug(f"[proxy] FlareSolverr detected at {url}")
    return True


def check_flaresolverr(url) -> bool:
    try:
        return _flaresolverr_detected(url)
    except requests.exceptions.RequestException:
        log.info(
            f"[proxy] FlareSolverr not detected at {url}. Requests will be used without bypassing."
        )
        return False


PROXY_URL = os.environ.get("HTTP_PROXY") or os.environ.get("HTTPS_PROXY")
if PROXY_URL:
    log.debug(f"[proxy] Proxy detected: {PROXY_URL}")


def flaresolverr_req(
    url, method="get", postData=None, proxy=None, cookies=None, wait=0
) -> requests.Response:
    if proxy and "@" in proxy:
        log.warning("[proxy] Ignoring unsupported proxy for FlareSolverr")
        proxy = None
    payload = {
        "cmd": f"request.{method}",
        "url": url,
        "proxy": {"url": proxy} if proxy else None,
    }
    if postData is not None:
        payload["postData"] = postData
    # FlareSolverr only waits out challenges it recognises (Cloudflare, DDoS-Guard):
    # any other one needs time for its script to run before the page is read back
    if wait:
        payload["waitInSeconds"] = wait
    # Same dict as requests' cookies= keyword, so callers can pass one value to every backend
    if cookies:
        payload["cookies"] = [
            {"name": name, "value": value} for name, value in cookies.items()
        ]
    # Solvers give up after 60 seconds by default, a shorter wait here would beat them to it
    response = requests.post(FLARESOLVERR_URL, json=payload, timeout=90)
    if response.status_code != 200:
        raise Exception(
            f"FlareSolverr request failed with status code {response.status_code}: {response.text}"
        )
    solution = response.json().get("solution")
    req_response = requests.Response()
    req_response.status_code = solution.get("status", 200)
    body = solution.get("response", "")
    # Chrome renders non-HTML bodies (JSON, plain text) inside its own <pre> viewer
    if m := re.fullmatch(
        r"<html><head>(?:<meta [^>]*>)*</head><body><pre[^>]*>(.*)</pre>(?:<div [^>]*>.*</div>)?</body></html>",
        body,
        re.DOTALL,
    ):
        body = html.unescape(m[1])
    req_response._content = body.encode("utf-8")
    req_response.headers = solution.get("headers", {})
    req_response.url = solution.get("url", "")
    req_response.request = requests.Request(
        method, req_response.url, headers=req_response.headers
    ).prepare()
    cookie_cache.set(
        req_response.url, solution.get("cookies", []), solution.get("userAgent")
    )
    return req_response


class CookieCache:
    def __init__(self):
        self.cache = {}
        self.cache_file = Path(__file__).parent / "proxy_cache.json"
        if self.cache_file.exists():
            self.cache = json.loads(self.cache_file.read_text(encoding="utf-8"))

    def get(self, url):
        host = urllib.parse.urlparse(url).netloc
        entry = self.cache.get(host)
        if not entry:
            return None
        expiry = entry.get("expiry")
        if expiry and expiry < time.time():
            log.debug(f"[proxy] cache for {host} expired")
            del self.cache[host]
            self.update()
            return None
        return entry

    def set(self, url, cookies, useragent):
        host = urllib.parse.urlparse(url).netloc
        clearance = next((c for c in cookies if c["name"] == "cf_clearance"), None)
        self.cache[host] = {
            "cookies": cookies,
            "useragent": useragent,
            # FlareSolverr names it expiry, byparr expires
            "expiry": (clearance.get("expiry") or clearance.get("expires"))
            if clearance
            else None,
        }
        self.update()

    def update(self):
        self.cache_file.write_text(json.dumps(self.cache), encoding="utf-8")


cookie_cache = CookieCache()


class BackendManager:
    def __init__(self, backends=None):
        proxies = {"http": PROXY_URL, "https": PROXY_URL} if PROXY_URL else {}
        self.backends: list[RequestBackend]
        if not backends:
            self.backends = [
                RequestsBackend(proxies=proxies),
                CloudscraperBackend(proxies=proxies),
            ]
            if check_flaresolverr(FLARESOLVERR_URL):
                self.backends.append(FlareSolverrBackend(proxies=proxies))
        else:
            # populate backends based on name
            backend_classes = {
                "requests": RequestsBackend,
                "cloudscraper": CloudscraperBackend,
                "flaresolverr": FlareSolverrBackend,
            }
            self.backends = []
            for name in backends:
                cls = backend_classes.get(name)
                if cls:
                    self.backends.append(cls(proxies=proxies))
                else:
                    log.warning(f"[proxy] Unknown backend specified: {name}")

    def request(self, method, url, **kwargs):
        for backend in self.backends:
            try:
                return backend.request(method, url, **kwargs)
            except Exception as e:
                log.debug(f"[proxy] {backend.name} failed: {e}")
        raise Exception("All backends failed")


class StashRequests:
    def __init__(self, cloudflare=False, useragent=USER_AGENT):
        self.proxies = {"http": PROXY_URL, "https": PROXY_URL} if PROXY_URL else {}
        self.cloudflare = cloudflare
        self.useragent = useragent
        self.manager = BackendManager()

    def get(self, url, **kwargs):
        return self.manager.request("get", url, **kwargs)

    def post(self, url, **kwargs):
        return self.manager.request("post", url, **kwargs)

    def head(self, url, **kwargs):
        return self.manager.request("head", url, **kwargs)


stash_requests = StashRequests()
