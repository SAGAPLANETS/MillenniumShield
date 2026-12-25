import re
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

from millenniumshield.web.library import render_chapter


class Library(SimpleTestCase):
    def test_chapter_links(self):
        docs = sorted((Path(settings.ROOT) / "knowledge_base").glob("[0-9]*.md"))
        self.assertEqual(len(docs), 10)
        pages = [render_chapter(docs, i) for i in range(len(docs))]
        checked = 0
        for page in pages:
            for url in re.findall(r'href="([^"]+)"', page):
                if url.startswith(("https://", "http://")):
                    continue
                link = re.fullmatch(r"/knowledge/\?book=(\d+)(?:#([\w-]+))?", url)
                self.assertIsNotNone(link, url)
                target = pages[int(link[1])]
                if link[2]:
                    self.assertIn(link[2], re.findall(r'id="([^"]+)"', target))
                checked += 1
        self.assertGreater(checked, 40)
