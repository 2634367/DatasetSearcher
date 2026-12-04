"""NITRC tools and resources (nitrc.org). There is no JSON API, and /search/
is closed to robots, so this reads the site's full RSS listing of registered
projects (title, link, description) in one request and screens it locally.
Its robots.txt asks for a 5 second crawl delay."""
import html
import re

from ..records import Page, Record, strip_html
from ..syntax import LOCAL
from .base import Provider

RSS = "https://www.nitrc.org/export/rss_sfprojects.php"
ITEM = re.compile(r"<item>(.*?)</item>", re.S)


def _tag(block, tag):
    m = re.search(rf"<{tag}>(.*?)</{tag}>", block, re.S)
    return html.unescape(m.group(1)).strip() if m else ""


class NITRC(Provider):
    name = "nitrc"
    kind = "datasets"
    mode = "enumerate"
    syntax = LOCAL
    min_interval = 5.0
    home = "https://www.nitrc.org"

    def search(self, query, token, cap):
        xml = self.get(RSS, as_json=False) or ""
        recs = []
        for b in ITEM.findall(xml):
            link = _tag(b, "link")
            m = re.search(r"/projects/([^/?#]+)", link)
            if not m:
                continue
            recs.append(Record(self.name, m.group(1), strip_html(_tag(b, "title")),
                               f"https://www.nitrc.org/projects/{m.group(1)}/",
                               strip_html(_tag(b, "description")), kind="dataset"))
        return Page(recs, None, len(recs))
