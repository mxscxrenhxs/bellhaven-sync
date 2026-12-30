"""Read every Bellhaven community from the website.

The directory is not the whole list: a new community can be linked from the home page only. So this
follows community links from every page it finds, then checks the total against the counts the site
itself states. If the numbers don't add up, `complete` is False and nothing is reported as missing.
"""
import html
import re
import time
import urllib.error
import urllib.request
from urllib.parse import urljoin, urlparse

from .config import CARE_TYPES

START = ["/", "/about", "/communities"]


def fetch(url, tries=3):
    for n in range(tries):
        try:
            with urllib.request.urlopen(url, timeout=30) as r:
                return r.read().decode("utf-8")
        except (urllib.error.URLError, TimeoutError) as e:
            if getattr(e, "code", 500) < 500 or n == tries - 1:
                raise
            time.sleep(1 + n)


def _text(fragment):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", fragment))).strip()


def parse_community(page, url):
    fields = dict((_text(k), v) for k, v in re.findall(r"<dt>(.*?)</dt>\s*<dd>(.*?)</dd>", page, re.S))
    title = re.search(r"<h1>(.*?)</h1>", page, re.S)
    lines = [_text(x) for x in re.split(r"<br\s*/?>", fields.get("Address", ""))]
    place = re.match(r"(.+), ([A-Z]{2}) (\d{5})", lines[-1]) if len(lines) >= 2 else None
    if not title or not place:
        raise ValueError("could not read a name and address from " + url)
    care = [_text(b) for b in re.findall(r'<span[^>]*class="[^"]*\bbadge\b[^"]*"[^>]*>(.*?)</span>', fields.get("Care Offerings", ""), re.S)]
    return {
        "slug": urlparse(url).path.rstrip("/").split("/")[-1], "url": url, "name": _text(title.group(1)),
        "street": lines[0], "city": place.group(1), "state": place.group(2), "zip": place.group(3),
        "care": care,
        "administrator": _text(fields.get("Administrator", "")), "phone": _text(fields.get("Phone", "")),
    }


def scrape(base, get=fetch):
    queue, seen, communities, from_directory, warnings, notices = [base + p for p in START], set(), {}, set(), [], []
    claimed_total = listed = None
    while queue:
        url = queue.pop(0)
        if url in seen:
            continue
        seen.add(url)
        path = urlparse(url).path
        try:
            page = get(url)
            if path.startswith("/communities/"):
                c = parse_community(page, url)
                communities[c["slug"]] = c
                if not c["care"] or set(c["care"]) - set(CARE_TYPES):
                    notices.append("%s has care offerings this tool doesn't know (%s). Add them to CARE_TYPES in config.py." % (c["name"], ", ".join(c["care"]) or "none"))
                continue
        except (urllib.error.URLError, TimeoutError, ValueError) as e:
            warnings.append("Skipped %s: %s" % (url, e))
            continue
        m = re.search(r"serve (\d+) communities", page)
        claimed_total = int(m.group(1)) if m else claimed_total
        m = re.search(r"(\d+) communities listed", page)
        listed = int(m.group(1)) if m else listed
        for href in re.findall(r'href="([^"#]+)"', page):
            link = urljoin(url, html.unescape(href))
            if link.startswith(base + "/communities"):
                if urlparse(link).path.startswith("/communities/") and path == "/communities":
                    from_directory.add(link)
                queue.append(link)
    if listed is None or len(from_directory) != listed:
        warnings.append("Directory says %s communities, found links to %d." % (listed, len(from_directory)))
    if claimed_total is None or len(communities) != claimed_total:
        warnings.append("Home page says %s communities, read %d." % (claimed_total, len(communities)))
    complete = not warnings
    if not complete:
        warnings.append("Nothing was marked as missing in this scan.")
    return {"communities": sorted(communities.values(), key=lambda c: c["name"]),
            "complete": complete, "warnings": warnings + notices}
