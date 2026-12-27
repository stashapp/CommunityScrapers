import json
import re
import sys
from pathlib import Path

try:
    from py_common import log
    from py_common import graphql
except ModuleNotFoundError:
    print(
        "You need to download the folder 'py_common' from the community repo (CommunityScrapers/tree/master/scrapers/py_common)",
        file=sys.stderr
    )
    sys.exit()

MAX_TITLE_LENGTH = 25


def scene_screenshot(scene_id):
    query = """
    query FindScene($id: ID!) {
        findScene(id: $id) {
            paths { screenshot }
        }
    }
    """
    result = graphql.callGraphQL(query, {"id": str(scene_id)}) or {}
    return ((result.get("findScene") or {}).get("paths") or {}).get("screenshot")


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
                id
                title
                files { path }
                paths { screenshot }
            }
        }
    }
    """
    variables = {
        "filter": {"page": 1, "per_page": 20, "sort": "id", "direction": "DESC"},
        "scene_filter": {
            "performers": {"value": [str(performer_id)], "modifier": "INCLUDES_ALL"}
        },
    }
    return (graphql.callGraphQL(query, variables) or {}).get("findScenes")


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

regex_obj_parse_name_with_scene = re.compile(
    r"(.*?) - Scene (\d+)\. (.*)", re.IGNORECASE | re.MULTILINE)

parsed_name = regex_obj_parse_name_with_scene.search(performer_name)


if parsed_name:
    # scene id already available, get scene directly
    performer_name = parsed_name.group(1)
    scene_id = parsed_name.group(2)
    log.debug(f"Using scene {scene_id} to get performer image")
    screenshot = scene_screenshot(scene_id)
    performer = {'Name': performer_name,
                 'Image': screenshot,
                 'Images': [screenshot]}
    announce_result_to_stash(performer)
else:
    # search for scenes with the performer

    # first find the id of the performer
    performers_data = find_performers(performer_name)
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

    # get all scenes with the performer
    scenes_data = performer_scenes(performer_data['id'])

    image_candidates = []
    for scene in scenes_data['scenes']:
        if 'paths' in scene and 'screenshot' in scene['paths'] and len(scene['paths']['screenshot']) > 0:
            if 'query' in sys.argv:
                scene_title = scene.get("title")
                if not scene_title and scene["files"]:
                    scene_title = Path(scene["files"][0]["path"]).name
                scene_title = scene_title or ""
                image_candidates.append(
                    {
                        'Name': f'{performer_name} - Scene {scene["id"]}. {scene_title[0:MAX_TITLE_LENGTH]}',
                        'Image': scene['paths']['screenshot'],
                        'Images': [scene['paths']['screenshot']]
                    }
                )
    announce_result_to_stash(image_candidates)
