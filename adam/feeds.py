import json
import re
from datetime import UTC, datetime, time, timedelta
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from http.client import HTTPException
from urllib.error import URLError
from urllib.parse import urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from xml.etree.ElementTree import ParseError
from zoneinfo import ZoneInfo

from defusedxml import ElementTree
from defusedxml.common import DefusedXmlException

from .core import canonical_url, identifier, instant, timestamp

MAX_BYTES = 2_000_000
MAX_ITEMS = 100
ATOM = "{http://www.w3.org/2005/Atom}"
DC = "{http://purl.org/dc/elements/1.1/}"
DATE_ONLY = re.compile(r"\d{4}-\d{2}-\d{2}")


class TextExtractor(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []

    def handle_data(self, data):
        self.parts.append(data)


def plain_text(value, limit):
    parser = TextExtractor()
    parser.feed(value)
    parser.close()
    return " ".join(" ".join(parser.parts).split())[:limit]


class AllowlistedRedirects(HTTPRedirectHandler):
    def __init__(self, hosts):
        self.hosts = hosts

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        safe = canonical_url(newurl, self.hosts)
        return super().redirect_request(req, fp, code, msg, headers, safe)


def fetch(source):
    return fetch_url(source["url"], source["hosts"])


def fetch_url(url, hosts):
    request = Request(canonical_url(url, hosts),
                      headers={"User-Agent": "ADAM-RSS/1.0", "Accept-Encoding": "identity"})
    with build_opener(AllowlistedRedirects(hosts)).open(request, timeout=12) as response:
        body = response.read(MAX_BYTES + 1)
    if len(body) > MAX_BYTES:
        raise ValueError("Feed exceeds byte limit")
    return body


def published_range(value, timezone):
    if not value:
        return None, None
    if DATE_ONLY.fullmatch(value):
        day = datetime.fromisoformat(value).date()
        tz = ZoneInfo(timezone)
        return (datetime.combine(day, time.min, tz).astimezone(UTC),
                datetime.combine(day + timedelta(days=1), time.min, tz).astimezone(UTC))
    try:
        result = instant(value)
    except ValueError:
        try:
            result = parsedate_to_datetime(value)
        except (ValueError, OverflowError):
            return None, None
        if result.tzinfo is None:
            return None, None
        result = result.astimezone(UTC)
    return result, result


def child_text(item, *tags):
    for tag in tags:
        child = item.find(tag)
        if child is not None:
            value = " ".join(child.itertext()).strip()
            if value:
                return value
    return ""


def parse_feed(body, source, observed):
    root = ElementTree.fromstring(body, forbid_dtd=True)
    if root.tag == f"{ATOM}feed":
        items = root.findall(f"{ATOM}entry")
        namespace = ATOM
    elif root.tag == "rss" and root.find("channel") is not None:
        items = root.findall("channel/item")
        namespace = ""
    else:
        raise ValueError("Unsupported RSS or Atom document")
    entries = {}
    for item in items[:MAX_ITEMS]:
        if namespace:
            link = next((node.get("href", "") for node in item.findall(f"{ATOM}link")
                         if node.get("rel", "alternate") == "alternate"), "")
            raw_date = child_text(item, f"{ATOM}published")
            updated = child_text(item, f"{ATOM}updated")
            summary = child_text(item, f"{ATOM}summary")
        else:
            link = child_text(item, "link")
            raw_date = child_text(item, "pubDate", f"{DC}date")
            updated = ""
            summary = child_text(item, "description")
        title = plain_text(child_text(item, f"{namespace}title"), 300)
        if not link or not title:
            continue
        try:
            url = canonical_url(urljoin(source["url"], link), source["hosts"])
            earliest, latest = published_range(raw_date, source["timezone"])
        except ValueError:
            continue
        key = identifier([source["id"], url, title, raw_date, updated])
        entries[key] = {
            "id": key,
            "source_id": source["id"],
            "topic": source["topic"],
            "url": url,
            "published_from": timestamp(earliest) if earliest else None,
            "published_through": timestamp(latest) if latest else None,
            "updated_at": updated or None,
            "observed_at": timestamp(observed),
            "title": title,
            # Press feeds may carry whole articles; only their headline and link are ever used.
            "excerpt": "" if source.get("press") else plain_text(summary, 700),
        }
    if items and not entries:
        raise ValueError("Feed contains no usable entries")
    return list(entries.values())


def read_sources(sources, now, loader=fetch):
    entries, status = {}, {}
    for source in sources:
        key = source["id"]
        try:
            items = parse_feed(loader(source), source, now)
        except (URLError, OSError, HTTPException, ParseError, DefusedXmlException, ValueError) as error:
            status[key] = {"state": "error", "kind": type(error).__name__}
            continue
        status[key] = {"state": "ok", "items": len(items)}
        entries.update((item["id"], item) for item in items)
    return entries, status


def public_observation(entry, markers=None):
    # The markers that matched the (discarded) title are kept so a source+marker base rate can be
    # built later. An empty list marks an observation recorded since capture began, as opposed to
    # an older one with no markers field at all.
    record = {key: value for key, value in entry.items() if key not in {"id", "title", "excerpt"}}
    if markers is not None:
        record["markers"] = list(markers)
    return record


def govuk_publication(entry, loader=fetch_url):
    parts = urlsplit(entry["url"])
    if parts.hostname != "www.gov.uk" or not entry["updated_at"]:
        return None
    url = f"https://www.gov.uk/api/content{parts.path}"
    try:
        document = json.loads(loader(url, ["www.gov.uk"]))
        if (document["title"].casefold() != entry["title"].casefold()
                or document["base_path"] != parts.path or document.get("withdrawn_notice")):
            return None
        first = instant(document["first_published_at"])
        last = max(first, instant(entry["updated_at"]), instant(document["public_updated_at"]))
    except (URLError, OSError, HTTPException, ValueError, TypeError, KeyError):
        return None
    return timestamp(first), timestamp(last), url
