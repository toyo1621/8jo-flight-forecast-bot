"""Check the custom domain, visible links and assets of the 8jo.app home page."""

import json
import re
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree

from home import WEB, build_home


class HomeTest(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name) / "home"
        build_home(self.root, "a" * 40)
        self.html = (self.root / "index.html").read_text(encoding="utf-8")

    def test_discovery(self):
        head, body = self.html.split("</head>")
        self.assertIn('name="robots" content="index,follow"', head)
        self.assertNotIn("noindex", head)
        self.assertEqual(head.count('rel="canonical"'), 1)
        self.assertIn('rel="canonical" href="https://8jo.app/"', head)
        self.assertIn('property="og:url" content="https://8jo.app/"', head)
        schema = json.loads(
            head.split('<script type="application/ld+json">')[1].split("</script>")[0]
        )
        self.assertEqual(schema["@type"], "WebSite")
        self.assertEqual(schema["url"], "https://8jo.app/")
        self.assertEqual(schema["name"], "八丈島の永久無料webアプリ")
        self.assertIn(f'property="og:site_name" content="{schema["name"]}"', head)
        self.assertIn(f'property="og:title" content="{schema["name"]}｜', head)
        self.assertEqual(re.findall(r"<h1>(.*?)</h1>", body), [schema["name"]])
        self.assertIn(f"<title>{schema['name']}｜", head)
        for tag in ('name="description"', 'property="og:description"'):
            self.assertIn(f'{tag} content="{schema["description"]}"', head)
        self.assertIn(
            "Sitemap: https://8jo.app/sitemap.xml",
            (self.root / "robots.txt").read_text().splitlines(),
        )
        urls = ElementTree.parse(self.root / "sitemap.xml").findall("{*}url/{*}loc")
        self.assertEqual([node.text for node in urls], ["https://8jo.app/"])

    def test_four_services_and_trends_have_direct_links(self):
        self.assertEqual(
            re.findall(r'<a class="card" href="([^"]+)"', self.html),
            [
                "https://flights.8jo.app/",
                "https://38score.8jo.app/",
                "https://sunset.8jo.app/",
                "https://star.8jo.app/",
            ],
        )
        for path in (
            "flights.8jo.app/wind/",
            "flights.8jo.app/visibility/",
            "38score.8jo.app/trends/",
        ):
            self.assertIn(f'href="https://{path}"', self.html)

    def test_assets_and_release_identity(self):
        self.assertIn('href="favicon.svg"', self.html)
        self.assertEqual(
            ElementTree.parse(self.root / "favicon.svg").getroot().tag,
            "{http://www.w3.org/2000/svg}svg",
        )
        self.assertIn('url("sunset.webp")', self.html)
        self.assertIn(
            'property="og:image" content="https://8jo.app/sunset.webp"', self.html
        )
        self.assertEqual(
            (self.root / "sunset.webp").read_bytes(), (WEB / "sunset.webp").read_bytes()
        )
        self.assertEqual(
            json.loads((self.root / "version.json").read_text()),
            {"code_version": "a" * 40},
        )
