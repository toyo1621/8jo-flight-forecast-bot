"""Check the files served directly by each sky Worker, before JavaScript runs."""

import json
import re
import unittest
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from xml.etree import ElementTree

import build


class SkySiteTest(unittest.TestCase):
    def test_public_homepages_and_local_rebuild(self):
        start = date(2026, 12, 30)
        with (
            TemporaryDirectory() as tmp,
            patch.object(build, "ROOT", Path(tmp)),
            patch.object(build, "almanac", return_value={"sunsetAz": 243}),
            patch.object(build, "forecasts", side_effect=OSError) as weather,
        ):
            # Even a build without a forecast must contain useful static copy.
            build.make(start, production=True)
            self.assertTrue((Path(tmp) / "dist/home/index.html").is_file())
            for site, term, clue, image in [
                ("star", "星空", "月高度", "stars.webp"),
                ("sunset", "夕焼け", "日没時刻", "sunset.webp"),
            ]:
                with self.subTest(site=site):
                    root = Path(tmp) / "dist" / site
                    url = f"https://{site}.8jo.app/"
                    html = (root / "index.html").read_text()
                    head, body = html.split("</head>")
                    self.assertIn('name="robots" content="index,follow"', head)
                    self.assertEqual(head.count('rel="canonical"'), 1)
                    self.assertIn(f'rel="canonical" href="{url}"', head)
                    self.assertIn(f'property="og:url" content="{url}"', head)
                    self.assertIn(f'property="og:image" content="{url}{image}"', head)
                    self.assertEqual(
                        (root / image).read_bytes(), (build.WEB / image).read_bytes()
                    )
                    self.assertNotIn("data:image/webp;base64,", head)
                    schema = json.loads(
                        head.split('<script type="application/ld+json">')[1].split(
                            "</script>"
                        )[0]
                    )
                    self.assertEqual(schema["@type"], "WebSite")
                    self.assertEqual(schema["url"], url)
                    self.assertEqual(schema["name"], f"八丈島の{term}スコア")
                    self.assertIn(f"<title>{schema['name']}｜", head)
                    self.assertIn(
                        f'name="description" content="{schema["description"]}"', head
                    )
                    self.assertIn("7日間", schema["description"])
                    main = body.split("</main>")[0]
                    self.assertEqual(
                        re.findall(r"<h1>(.*?)</h1>", main), [schema["name"]]
                    )
                    self.assertIn(clue, main)
                    self.assertIn("八丈島空港付近", main)
                    self.assertIn('href="https://8jo.app/">八丈島の永久無料webアプリ｜', body)
                    self.assertNotIn("SKY_", body.split("<script")[0])
                    robots = (root / "robots.txt").read_text().splitlines()
                    self.assertIn(f"Sitemap: {url}sitemap.xml", robots)
                    self.assertNotIn("Disallow: /", robots)
                    urls = ElementTree.parse(root / "sitemap.xml").findall(
                        "{*}url/{*}loc"
                    )
                    self.assertEqual([loc.text for loc in urls], [url])

            weather.side_effect = None
            weather.return_value = {"retrieved": "2026-12-30T22:00:00+09:00"}
            build.make(start)
            for site in ("star", "sunset"):
                root = Path(tmp) / "dist" / site
                html = (root / "index.html").read_text()
                self.assertIn('name="robots" content="noindex,nofollow"', html)
                self.assertIn("data:image/webp;base64,", html)
                self.assertNotIn('rel="canonical"', html)
                self.assertNotIn("application/ld+json", html)
                self.assertEqual(list(root.iterdir()), [root / "index.html"])
