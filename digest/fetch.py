"""Fetch RSS/Atom feeds and Hacker News searches into plain dicts."""
import calendar
import hashlib
import html
import re
import time
from datetime import datetime, timedelta, timezone

import feedparser
import httpx

UA = "Mozilla/5.0 (compatible; feed-digest/0.1; RSS reader)"
PER_FEED = 15
_TAG = re.compile(r"<[^>]+>")


def clean(text: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(_TAG.sub(" ", text or ""))).strip()


def item_id(url: str) -> str:
    return hashlib.sha1(url.encode()).hexdigest()[:12]


def _published(entry) -> datetime | None:
    for key in ("published_parsed", "updated_parsed"):
        t = entry.get(key)
        if t:
            return datetime.fromtimestamp(calendar.timegm(t), tz=timezone.utc)
    return None


def _rss(http: httpx.Client, feed: dict, max_age_days: int) -> list:
    r = http.get(feed["url"])
    r.raise_for_status()
    parsed = feedparser.parse(r.content)
    if parsed.bozo and not parsed.entries:
        raise ValueError("not a valid RSS/Atom feed")
    return parsed.entries


def _hn(http: httpx.Client, feed: dict, max_age_days: int) -> list:
    since = int((datetime.now(timezone.utc) - timedelta(days=max_age_days)).timestamp())
    r = http.get("https://hn.algolia.com/api/v1/search", params={
        "query": feed["query"], "tags": "story",
        "numericFilters": f"points>={feed.get('min_points', 50)},created_at_i>={since}",
        "hitsPerPage": PER_FEED,
    })
    r.raise_for_status()
    out = []
    for h in r.json()["hits"]:
        hn_url = f"https://news.ycombinator.com/item?id={h['objectID']}"
        out.append({
            "link": h.get("url") or hn_url,
            "title": h.get("title", ""),
            "summary": f"{h.get('story_text') or ''} [{h.get('points')} points, "
                       f"{h.get('num_comments')} comments on HN: {hn_url}]",
            "published_parsed": time.gmtime(h["created_at_i"]),
            "via_url": hn_url if h.get("url") else None,
        })
    return out


def fetch_all(cfg: dict) -> tuple[list[dict], dict]:
    """Return (candidate items, per-feed status). Items are newest-first per feed."""
    max_age = cfg.get("max_age_days", 10)
    cutoff = datetime.now(timezone.utc) - timedelta(days=max_age)
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    items, status = [], {}
    with httpx.Client(timeout=20, follow_redirects=True, headers={"User-Agent": UA}) as http:
        for feed in cfg["feeds"]:
            if feed.get("enabled") is False:
                continue
            via = None
            try:
                fn = _hn if feed.get("type") == "hn" else _rss
                try:
                    entries = fn(http, feed, max_age)
                except Exception:
                    if not feed.get("fallback_url"):
                        raise
                    # e.g. Substack blocks cloud IPs; a Google News site search still lists the posts
                    entries = _rss(http, {**feed, "url": feed["fallback_url"]}, max_age)
                    via = "fallback"
            except Exception as e:  # one bad feed must not stop the rest
                err = (f"HTTP {e.response.status_code} {e.response.reason_phrase}"
                       if isinstance(e, httpx.HTTPStatusError) else str(e).splitlines()[0][:120])
                status[feed["name"]] = {"ok": False, "error": err, "at": now}
                continue
            entries = sorted(entries, key=lambda e: _published(e) or datetime.min.replace(tzinfo=timezone.utc),
                             reverse=True)
            kept = 0
            for e in entries[:PER_FEED]:
                url, title = e.get("link"), clean(e.get("title", ""))
                pub = _published(e)
                if not url or not title or (pub and pub < cutoff):
                    continue
                content = e["content"][0].get("value", "") if e.get("content") else ""
                item = {
                    "id": item_id(url), "url": url, "title": title,
                    "source": feed["name"], "topic": feed.get("topic"),
                    "published": pub.isoformat(timespec="seconds") if pub else None,
                    "content": clean(content or e.get("summary", ""))[:6000],
                }
                if e.get("via_url"):                      # Hacker News: article + discussion thread
                    item.update(via_url=e["via_url"], via="Hacker News")
                publisher = (e.get("source") or {}).get("title")
                if publisher and "news.google.com" in url:  # Google News: "Title - Publisher"
                    item["publisher"] = publisher
                    if title.endswith(f" - {publisher}"):
                        item["title"] = title[: -len(publisher) - 3]
                items.append(item)
                kept += 1
            status[feed["name"]] = {"ok": True, "found": len(entries), "recent": kept, "at": now,
                                    **({"via": via} if via else {})}
    return items, status
