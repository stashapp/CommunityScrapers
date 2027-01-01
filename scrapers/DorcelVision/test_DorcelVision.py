import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from lxml import html

SCRAPERS_DIR = Path(__file__).resolve().parent.parent
if str(SCRAPERS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRAPERS_DIR))

from DorcelVision import DorcelVision as dv  # noqa: E402


SEARCH_HTML = """
<div class="inner-slider slider-xs">
  <a class="rolloverv2" href="/en/movies/l-inavouable" aria-label="L'Inavouable">
    <img data-src="/upload/posters/l-inavouable.jpg" />
  </a>
  <a class="rolloverv2" href="/en/movies/mona" aria-label="Mona">
    <img data-src="/upload/posters/mona.jpg" />
  </a>
</div>
"""

MOVIE_HTML = """
<html>
  <head>
    <meta property="og:title" content="L'Inavouable" />
    <meta property="og:url" content="https://www.dorcelvision.com/en/movies/l-inavouable" />
  </head>
  <body>
    <img data-src="/upload/bannerfullxl1200/l-inavouable-banner.jpg" />
    <button class="cover" data-href="/upload/covers/front.jpg"></button>
    <button class="back fix-hard" data-href="/upload/covers/back.jpg"></button>
    <div id="biography">
      <p>First paragraph.</p>
      <p>Second paragraph.</p>
    </div>
    <div class="row informations">
      <div><div><h3>Production year</h3></div><div>2024-05-15</div></div>
      <div><div><h3>Studio</h3></div><div>Marc Dorcel</div></div>
      <div><div><h3>Directed by</h3></div><div><a href="/dir">Hervé Bodilis</a></div></div>
      <span class="duration">95 min.</span>
    </div>
    <div class="casting">
      <div class="slider-xl">
        <div class="col-xs-2"><a href="/p1"><p><span>Clara Mia</span></p></a></div>
        <div class="col-xs-2"><a href="/p2"><p><span>Cherry Kiss</span></p></a></div>
      </div>
    </div>
  </body>
</html>
"""


class TestDorcelVision(unittest.TestCase):
    def test_clean_query(self):
        self.assertEqual(
            dv.clean_query("Dorcel.Vision.-.L.Inavouable.2024.1080p.mp4"),
            "L Inavouable",
        )
        self.assertEqual(
            dv.clean_query("DorcelVision - Mona [FR] (2023) Part 1.mkv"),
            "Mona",
        )
        self.assertEqual(dv.clean_query("Mona 2023.mp4"), "Mona 2023")

    def test_parse_search_results(self):
        tree = html.fromstring(SEARCH_HTML)
        results = dv.parse_search_results(tree)
        self.assertEqual(
            results,
            [
                {
                    "title": "L'Inavouable",
                    "urls": ["https://www.dorcelvision.com/en/movies/l-inavouable"],
                    "image": "https://www.dorcelvision.com/upload/posters/l-inavouable.jpg",
                },
                {
                    "title": "Mona",
                    "urls": ["https://www.dorcelvision.com/en/movies/mona"],
                    "image": "https://www.dorcelvision.com/upload/posters/mona.jpg",
                },
            ],
        )

    def test_parse_scene(self):
        tree = html.fromstring(MOVIE_HTML)
        scene = dv.parse_scene(
            tree, "https://www.dorcelvision.com/en/movies/l-inavouable"
        )
        self.assertEqual(scene["title"], "L'Inavouable")
        self.assertEqual(
            scene["urls"], ["https://www.dorcelvision.com/en/movies/l-inavouable"]
        )
        self.assertEqual(scene["details"], "First paragraph.\n\nSecond paragraph.")
        self.assertEqual(
            scene["image"],
            "https://www.dorcelvision.com/upload/bannerfullxl1200/l-inavouable-banner.jpg",
        )
        self.assertEqual(scene["date"], "2024-05-15")
        self.assertEqual(
            scene["performers"], [{"name": "Clara Mia"}, {"name": "Cherry Kiss"}]
        )
        self.assertEqual(scene["studio"], {"name": "Marc Dorcel"})
        self.assertEqual(
            scene["groups"],
            [
                {
                    "name": "L'Inavouable",
                    "urls": ["https://www.dorcelvision.com/en/movies/l-inavouable"],
                }
            ],
        )

    def test_parse_group(self):
        tree = html.fromstring(MOVIE_HTML)
        group = dv.parse_group(
            tree, "https://www.dorcelvision.com/en/movies/l-inavouable"
        )
        self.assertEqual(group["name"], "L'Inavouable")
        self.assertEqual(group["date"], "2024-05-15")
        self.assertEqual(group["duration"], "5700")
        self.assertEqual(group["studio"], {"name": "Marc Dorcel"})
        self.assertEqual(group["director"], "Hervé Bodilis")
        self.assertEqual(
            group["front_image"],
            "https://www.dorcelvision.com/upload/covers/front.jpg",
        )
        self.assertEqual(
            group["back_image"],
            "https://www.dorcelvision.com/upload/covers/back.jpg",
        )
        self.assertEqual(group["synopsis"], "First paragraph.\n\nSecond paragraph.")

    def test_pick_best_result(self):
        results = dv.parse_search_results(html.fromstring(SEARCH_HTML))
        matched = dv.pick_best_result("L Inavouable", results)
        self.assertIsNotNone(matched)
        assert matched is not None
        self.assertEqual(matched["title"], "L'Inavouable")

        ambiguous = [
            {"title": "Mona Part 1", "urls": ["https://www.dorcelvision.com/en/movies/1"]},
            {"title": "Mona Part 2", "urls": ["https://www.dorcelvision.com/en/movies/2"]},
        ]
        self.assertIsNone(dv.pick_best_result("Mona", ambiguous))
        self.assertIsNone(dv.pick_best_result("Completely Different", results))

    def test_scene_from_fragment_searches_and_fetches(self):
        results = dv.parse_search_results(html.fromstring(SEARCH_HTML))
        expected_scene = dv.parse_scene(
            html.fromstring(MOVIE_HTML),
            "https://www.dorcelvision.com/en/movies/l-inavouable",
        )
        with (
            patch.object(dv, "search_scenes", return_value=results) as mock_search,
            patch.object(dv, "scene_from_url", return_value=expected_scene) as mock_get,
        ):
            scene = dv.scene_from_fragment(
                {"files": [{"path": "/media/DorcelVision - L.Inavouable.2024.1080p.mp4"}]}
            )
            self.assertEqual(scene, expected_scene)
            mock_search.assert_called_once_with("L Inavouable")
            mock_get.assert_called_once_with(
                "https://www.dorcelvision.com/en/movies/l-inavouable"
            )


if __name__ == "__main__":
    unittest.main()
