# NVG Network scraper

Covers all netvideogirls.com brands: NetVideoGirls.com, CastingCouch-HD.com, NetGirl.com.

**REQUIRES [MANUAL CONFIGURATION](#configuration-and-options)**

## Requirements

- Active netvideogirls.com membership
- [Cookie value(s)](#configuration-and-options) from logged-in session
- `py_common` scraper library (should be auto-installed)

## Configuration and options

Upon first run, the scraper will create a `config.ini` file in this directory (and fail because the config lacks cookies). Edit `config.ini` as follows:

### `COOKIE`

A `Cookie` header string that includes at least a value for `session_id`. All other cookies will be ignored. You can grab this in various ways while viewing a `vip.netvideogirls.com` page, including:

- Copying and pasting from the Chrome network tools `Request` tab `Cookie:` value
- Using [Cookie-Editor](https://cookie-editor.com/) extension and exporting as "Header String"

#### Example

```ini
COOKIE = XSRF-TOKEN=eyJpdpdlkulkfdakl;session_id=6664206967
```

### `CREATE_MARKERS` and `CREATE_MISSING_TAGS`

See [Scene markers](#scene-markers).

#### Example

```ini
CREATE_MARKERS = True
CREATE_MISSING_TAGS = True
```

## Features

### Scene markers

When enabled (`CREATE_MARKERS = True`), _when run in `sceneByFragment` mode_, **even without you accepting scraped metadata**, the scraper will create a Stash marker for each timestamped marker in NVG's metadata for the video.

`sceneByFragment` is used when you click the `Scrape with...` button in the Stash scene Edit tab or when selecting `NVG Network` as the `Source` in the `Tagger` mode of the scene list view. It is _NOT_ used when you click the `Scrape` button next to a URL on the Stash scene Edit tab or when scraping from a `stash-box` instance. A useful workflow is to grab data from the URL or a `stash-box` instance and then use one of these techniques to add markers.

If, and only if, `CREATE_MISSING_TAGS = True`, the scraper will create Stash tags that don't already exist, as needed for markers. Otherwise, if a marker name from the official metadata does not exist in your Stash instance, that marker will not be created.

**NOTE**: More likely than not, you want these enabled, but they are disabled by default in order to avoid unexpected or unwanted behavior.

### Male performer extraction

NVG often includes particular tags in order to identify the male performer(s) in a scene. When a known male performer tag is attached to a scene, the scraper will return that performer's name as one of the scene's performers. It will convert the tag name to the performer's full stage name when known, e.g. tag `lawson` emits performer `Lawson Jones`.

### Automatic additional tags

Upon initial release, the studio always titles scenes "omg the latest [nvg|cchd|ng]". When this title is used, the scraper emits the `Unknown Title` tag, as the studio almost always sets a "real" title in a week or so.

The scraper always emits the `Members Only` tag because all of this studio's metadata requires member login.
