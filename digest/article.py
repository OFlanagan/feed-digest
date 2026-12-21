"""Fetch the article itself when a feed gives too little text to summarize.

Google News items carry only a headline, Hacker News items only a points/comments line, and some
blogs publish title-only feeds. For those we download the article page and extract its main text.
"""
import logging
import time

import httpx
import trafilatura

log = logging.getLogger("article")
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131 Safari/537.36"
THIN = 600          # characters of feed text below which we fetch the article
MAX_BYTES = 3_000_000
SKIP_HOSTS = ("news.google.com", "youtube.com", "youtu.be", "x.com", "twitter.com", "linkedin.com")


def needs_text(it: dict) -> bool:
    url = it.get("url") or ""
    return (len(it.get("content") or "") < THIN and "article_text" not in it
            and url.startswith("http") and not any(h in url for h in SKIP_HOSTS)
            and not url.lower().endswith(".pdf"))


def _extract(http: httpx.Client, url: str) -> str | None:
    r = http.get(url)
    r.raise_for_status()
    if "html" not in r.headers.get("content-type", "") or len(r.content) > MAX_BYTES:
        return None
    return trafilatura.extract(r.text, url=url, favor_precision=True, include_comments=False,
                               include_tables=False, deduplicate=True)


def fetch_texts(items: list[dict], limit: int = 60) -> int:
    """Fill `content` from the article page for thin items. Mutates items; returns how many got text.
    Every attempted item gets article_text=True/False so it is never fetched twice."""
    todo = [it for it in items if needs_text(it)][:limit]
    got = 0
    with httpx.Client(timeout=15, follow_redirects=True, headers={
            "User-Agent": UA, "Accept": "text/html,application/xhtml+xml", "Accept-Language": "en"}) as http:
        for it in todo:
            try:
                text = _extract(http, it["url"])
            except Exception as e:  # paywalls, bot walls, timeouts: keep the feed text
                log.info("no text for %s: %s", it["url"][:80], str(e).splitlines()[0][:80] if str(e) else type(e).__name__)
                text = None
            if text and len(text) > len(it.get("content") or "") + 200:
                feed_text = (it.get("content") or "").strip()
                # keep short feed context (e.g. HN points line) after the article body
                it["content"] = (text[:6000] + (f"\n\n[{feed_text}]" if feed_text else ""))[:6500]
                it["article_text"] = True
                got += 1
            else:
                it["article_text"] = False
            time.sleep(0.2)
    if todo:
        log.info("fetched article text for %d/%d thin stories", got, len(todo))
    return got
