import base64
import json
import sys

try:
    from py_common import log
    from py_common import graphql
except ModuleNotFoundError:
    print(
        "You need to download the folder 'py_common' from the community repo (CommunityScrapers/tree/master/scrapers/py_common)",
        file=sys.stderr
    )
    sys.exit()

import requests  # installed by py_common.graphql if it was missing

CONNECTION_HELP = "⚠ Can't connect to Stash: check url and api_key in py_common/config.ini"


def find_performers(name):
    query = """
    query FindPerformers($filter: FindFilterType) {
        findPerformers(filter: $filter) {
            count
            performers {
                id
                name
                alias_list
            }
        }
    }
    """
    variables = {
        "filter": {"q": name, "page": 1, "per_page": 20, "sort": "name", "direction": "ASC"}
    }
    return (graphql.callGraphQL(query, variables) or {}).get("findPerformers")


def performer_scenes(performer_id):
    query = """
    query FindScenes($filter: FindFilterType, $scene_filter: SceneFilterType) {
        findScenes(filter: $filter, scene_filter: $scene_filter) {
            scenes {
                paths { screenshot }
            }
        }
    }
    """
    variables = {
        "filter": {"page": 1, "per_page": -1, "sort": "id", "direction": "DESC"},
        "scene_filter": {
            "performers": {"value": [str(performer_id)], "modifier": "INCLUDES_ALL"}
        },
    }
    return (graphql.callGraphQL(query, variables) or {}).get("findScenes")


def download_image(session, url):
    # Return the image itself instead of its URL: Stash downloads image URLs without
    # credentials when saving, which fails when it is password protected
    try:
        response = session.get(url, timeout=30)
        response.raise_for_status()
    except requests.RequestException as e:
        log.warning(f"Could not download {url}: {e}")
        return None

    content_type = response.headers["Content-Type"]
    return f"data:{content_type};base64,{base64.b64encode(response.content).decode()}"


def announce_result_to_stash(result):
    if result is None:
        result = [] if 'query' in sys.argv else {}
    if 'query' in sys.argv:
        if isinstance(result, list):
            print(json.dumps(result))
            sys.exit(0)
        else:
            print(json.dumps([result]))
            sys.exit(0)
    else:
        if isinstance(result, list):
            if len(result) > 0:
                print(json.dumps(result[0]))
                sys.exit(0)
            else:
                print("{}")
                sys.exit(0)
        else:
            print(json.dumps(result))
            sys.exit(0)


# Allows us to simply debug the script via CLI args
if len(sys.argv) > 2 and '-d' in sys.argv:
    stdin = sys.argv[sys.argv.index('-d') + 1]
else:
    stdin = sys.stdin.read()

frag = json.loads(stdin)
performer_name = frag.get("name")
if performer_name is None:
    announce_result_to_stash(None)
else:
    performer_name = str(performer_name)

# first find the id of the performer
try:
    performers_data = find_performers(performer_name)
except requests.RequestException as e:
    log.error(f"Could not connect to Stash: {e}")
    performers_data = None

if performers_data is None and 'query' in sys.argv:
    announce_result_to_stash([{'Name': CONNECTION_HELP}])

performer_data = None
if performers_data is None or performers_data['count'] < 1:
    announce_result_to_stash(None)
elif performers_data['count'] > 1:
    for performers_data_element in performers_data['performers']:
        if str(performers_data_element['name']).lower().strip() == performer_name.lower().strip():
            performer_data = performers_data_element
            break
    if performer_data is None:
        # No match found by looking into the names, let's loop again and match with the aliases
        for performers_data_element in performers_data['performers']:
            if performer_name.lower().strip() in str(performers_data_element['alias_list']).lower().strip():
                performer_data = performers_data_element
                break
else:
    performer_data = performers_data['performers'][0]

if performer_data is None or 'id' not in performer_data or int(performer_data['id']) < 0:
    announce_result_to_stash(None)

if 'query' in sys.argv:
    # only one result: picking it fetches the images of all scenes below
    announce_result_to_stash([{'Name': performer_data['name']}])

# get all scenes with the performer
scenes_data = performer_scenes(performer_data['id']) or {'scenes': []}

images = []
with requests.Session() as session:
    session.headers['ApiKey'] = graphql.config.api_key
    for scene in scenes_data['scenes']:
        if 'paths' in scene and 'screenshot' in scene['paths'] and len(scene['paths']['screenshot']) > 0:
            image = download_image(session, scene['paths']['screenshot'])
            if image:
                images.append(image)

log.debug(f"Found {len(images)} scene covers for {performer_data['name']}")
announce_result_to_stash({'Name': performer_data['name'], 'Images': images} if images else None)
