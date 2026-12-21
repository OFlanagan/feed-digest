"""Turn Google News article links into the publisher's own URL.

Google News RSS links (news.google.com/rss/articles/CBMi...) are opaque ids. The publisher URL is
obtained the same way the Google News web page does it: read a signature + timestamp from the
article page, then ask Google's batchexecute endpoint to decode the id.
"""
import json
import logging
import re
import time

import httpx

log = logging.getLogger("resolve")
UA = "Mozilla/5.0 (compatible; feed-digest/0.1)"
_SG = re.compile(r'data-n-a-sg="([^"]+)"')
_TS = re.compile(r'data-n-a-ts="([^"]+)"')


def is_google_news(url: str) -> bool:
    return "news.google.com/rss/articles/" in (url or "") or "news.google.com/articles/" in (url or "")


def _decode(http: httpx.Client, url: str) -> str | None:
    aid = url.split("/articles/")[1].split("?")[0]
    page = http.get(f"https://news.google.com/rss/articles/{aid}").text
    sg, ts = _SG.search(page), _TS.search(page)
    if not sg or not ts:
        return None
    inner = ["garturlreq", [["X", "X", ["X", "X"], None, None, 1, 1, "US:en", None, 1, None, None, None,
                             None, None, 0, 1], "X", "X", 1, [1, 1, 1], 1, 1, None, 0, 0, None, 0],
             aid, int(ts.group(1)), sg.group(1)]
    r = http.post("https://news.google.com/_/DotsSplashUi/data/batchexecute",
                  data={"f.req": json.dumps([[["Fbv4je", json.dumps(inner), None, "generic"]]])})
    r.raise_for_status()
    body = json.loads(r.text.split("\n\n")[1])
    target = json.loads(body[0][2])[1]
    return target if isinstance(target, str) and target.startswith("http") else None


def resolve_google_news(items: list[dict], limit: int = 80) -> int:
    """Fill in the publisher URL for Google News items. Mutates items; returns how many resolved.
    Each item keeps its Google News link in `via_url`. Failures are retried on later runs (max 3)."""
    todo = [it for it in items if is_google_news(it.get("url")) and it.get("resolve_attempts", 0) < 3][:limit]
    if not todo:
        return 0
    done = 0
    with httpx.Client(timeout=20, follow_redirects=True, headers={"User-Agent": UA}) as http:
        for it in todo:
            try:
                target = _decode(http, it["url"])
            except Exception as e:  # never let link resolution break a run
                log.info("could not resolve %s: %s", it["url"][:80], str(e)[:100])
                target = None
            if target:
                it.update(via_url=it["url"], via="Google News", url=target)
                it.pop("resolve_attempts", None)
                done += 1
            else:
                it["resolve_attempts"] = it.get("resolve_attempts", 0) + 1
            time.sleep(0.3)
    log.info("resolved %d/%d Google News links", done, len(todo))
    return done
