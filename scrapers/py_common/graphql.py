from py_common import log
from py_common.config import get_config
from py_common.deps import ensure_requirements
from py_common.util import dig

ensure_requirements("requests")
import requests

config = get_config(
    default="""
# URL for your local Stash server
url = http://localhost:9999

# API key can be generated in Stash's settings page: `Settings > Security > Authentication`
api_key =
"""
)


def callGraphQL(query: str, variables: dict | None = None):
    api_key = config.api_key
    url = config.url
    if not url:
        log.error("You need to set the URL in 'config.ini'")
        return None
    elif "stashdb.org" in url:
        log.error("You need to set the URL in 'config.ini' to your own stash server")
        return None

    stash_url = f"{url}/graphql"
    headers = {
        "Accept-Encoding": "gzip, deflate",
        "Content-Type": "application/json",
        "Accept": "application/json",
        "Connection": "keep-alive",
        "DNT": "1",
        "ApiKey": api_key,
    }
    json: dict[str, str | dict] = {"query": query}
    if variables:
        json["variables"] = variables
    response = requests.post(stash_url, json=json, headers=headers)
    if response.status_code == 200:
        result = response.json()
        for error in result.get("errors") or []:
            log.error(f"[GraphQL] {error.get('message')}")
        return result.get("data")
    elif response.status_code == 401:
        if not api_key:
            log.error(
                "[GraphQL] Unable to authenticate with Stash: you need to set the API Key in 'config.ini' in the 'py_common' folder"
            )
        else:
            log.error(
                "[GraphQL] Unable to authenticate with Stash: make sure 'config.ini' in the 'py_common' folder has the correct API Key"
            )
        return None
    elif response.status_code == 404:
        log.error(
            "[GraphQL] Unable to connect to Stash: make sure 'config.ini' in the 'py_common' folder has the correct URL"
        )
        return None

    raise requests.ConnectionError(
        f"[GraphQL] Unexpected error: {response.status_code} - {response.content}"
    )


def get_gallery_path(gallery_id: str | int) -> str | None:
    query = """
    query FindGallery($id: ID!) {
        findGallery(id: $id) {
            folder {
                path
            }
            files {
                path
            }
        }
    }
        """
    variables = {"id": gallery_id}
    result = callGraphQL(query, variables) or {}
    # Galleries can either be a folder full of files or a zip file
    return dig(result, "findGallery", "folder", "path") or dig(
        result, "findGallery", "files", 0, "path"
    )
