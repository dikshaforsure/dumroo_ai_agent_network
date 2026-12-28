"""Looks up if a study that somebody names was ever published. Crossref is a free public list of published research.

Only the title and the authors are sent. Nothing that comes back is shown to an AI, so a text there can't influence the judge.
"""
import re
import threading
import time
import unicodedata
from difflib import SequenceMatcher

import httpx

CROSSREF = "https://api.crossref.org/works"
SAME_TITLE = 0.9  # small differences, such as a typing mistake, are fine
LONG_ENOUGH = 4   # words of a title that may stand for a longer one, because people leave out the second half
one_at_a_time = threading.Lock()  # Crossref refuses callers who ask for a lot at once.


def is_published(title: str, authors: list[str]) -> bool | None:
    """None means that nobody can say, because Crossref did not answer. That must never count against an agent."""
    try:
        return any(_same(title, authors, *found) for found in _search(title, authors))
    except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
        return None


def _get(asked: dict) -> dict:
    with one_at_a_time:
        for wait in (2, 0):
            reply = httpx.get(CROSSREF, params=asked, timeout=30, headers={"User-Agent": "agent-network"})
            if reply.status_code not in (429, 500, 502, 503, 504):
                break
            time.sleep(wait)
    return reply.raise_for_status().json()


def _search(title: str, authors: list[str]):
    """The titles and the family names of the authors of each study that could be the one. Each way to search misses a few, so there are two."""
    who = " ".join(authors)[:200]
    for asked in ({"query.title": title[:400]} | ({"query.author": who} if who else {}), {"query.bibliographic": f"{title[:400]} {who}".strip()}):
        for study in _get(asked | {"rows": 10, "select": "title,subtitle,author"})["message"]["items"]:
            for name in study.get("title") or []:
                yield [name, *(f"{name} {more}" for more in study.get("subtitle") or [])], [a.get("family") or a.get("name") or "" for a in study.get("author") or []]


def _same(title: str, authors: list[str], titles: list[str], families: list[str]) -> bool:
    asked = _words(title)
    if not any(_same_title(asked, _words(name)) for name in titles):
        return False
    given = {word for author in authors for word in _words(author)}
    return not given or not any(families) or any(set(_words(family)) <= given for family in families if _words(family))


def _same_title(one: list[str], other: list[str]) -> bool:
    short, long = sorted((one, other), key=len)
    if len(short) >= LONG_ENOUGH and long[:len(short)] == short:
        return True
    return bool(short) and SequenceMatcher(None, " ".join(one), " ".join(other), autojunk=False).ratio() >= SAME_TITLE


def _words(text: str) -> list[str]:
    plain = "".join(c for c in unicodedata.normalize("NFKD", re.sub(r"<[^>]*>", "", text)) if not unicodedata.combining(c))
    return re.findall(r"\w+", plain.casefold())
