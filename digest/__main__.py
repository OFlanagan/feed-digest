"""One run: fetch feeds -> summarize new stories -> daily briefing -> write JSON + RSS for the site.

    uv run python -m digest              # full run
    uv run python -m digest --no-llm     # fetch only (no model calls)
"""
import json
import logging
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from xml.sax.saxutils import escape
from zoneinfo import ZoneInfo

from . import article, fetch, llm, notify, prompts, resolve

ROOT = Path(__file__).resolve().parent.parent
STATE = ROOT / "state" / "items.json"      # full store, incl. raw text of not-yet-summarized items
OUT = ROOT / "docs" / "data"               # what the site (and Claude) read
BATCH = 10
MAX_PER_RUN = 150                          # cap model calls per run; the rest wait for the next run
MAX_ATTEMPTS = 3

log = logging.getLogger("digest")


def _load(path: Path, default):
    return json.loads(path.read_text()) if path.exists() else default


def _write(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1))
    tmp.replace(path)


def _sort_key(it: dict) -> str:
    return it.get("published") or it.get("fetched_at") or ""


def summarize(store: dict) -> tuple[int, int, str | None]:
    pending = [it for it in store.values()
               if (it.get("summary") is None or it.get("resummarize")) and it.get("attempts", 0) < MAX_ATTEMPTS]
    pending.sort(key=_sort_key, reverse=True)
    pending = pending[:MAX_PER_RUN]
    done, failed, model_used = 0, 0, None
    for i in range(0, len(pending), BATCH):
        chunk = pending[i:i + BATCH]
        try:
            results, model_used = prompts.triage(chunk)
        except llm.LLMError as e:
            log.warning("batch failed: %s", e)
            for it in chunk:
                it["attempts"] = it.get("attempts", 0) + 1
            failed += len(chunk)
            continue
        by_id = {r.id: r for r in results}
        for it in chunk:
            r = by_id.get(it["id"])
            if not r:
                it["attempts"] = it.get("attempts", 0) + 1
                failed += 1
                continue
            it.update(summary=r.summary, key_points=r.key_points, angle=r.angle,
                      relevance=max(0, min(10, r.relevance)), model=model_used)
            it.pop("content", None)       # raw text no longer needed once summarized
            it.pop("attempts", None)
            it.pop("resummarize", None)
            done += 1
    return done, failed, model_used


def briefing(store: dict, cfg: dict, old: dict) -> dict | None:
    tz = ZoneInfo(cfg.get("timezone", "UTC"))
    now = datetime.now(tz)
    today = now.date().isoformat()
    if old.get("date") == today or now.hour < cfg.get("briefing_hour", 6):
        return None
    since = (datetime.now(timezone.utc) - timedelta(hours=36)).isoformat()
    recent = [it for it in store.values() if it.get("summary") and _sort_key(it) >= since]
    recent.sort(key=lambda it: it.get("relevance", 0), reverse=True)
    if len(recent) < 3:
        return None
    b, model = prompts.briefing(recent[:30], cfg)
    by_id = {it["id"]: it for it in recent}
    return {"date": today, "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "model": model, "headline": b.headline,
            "themes": [t.model_dump() for t in b.themes],
            "post_ideas": [{**p.model_dump(), "sources": [
                {"title": by_id[s]["title"], "url": by_id[s]["url"]} for s in p.source_ids if s in by_id]}
                for p in b.post_ideas]}


def public(it: dict) -> dict:
    keys = ("id", "url", "title", "source", "publisher", "via", "via_url", "topic", "published",
            "fetched_at", "summary", "key_points", "angle", "relevance")
    return {k: it.get(k) for k in keys}


def rss(items: list[dict]) -> str:
    entries = []
    for it in items:
        desc = f"{it['summary']}\n\nAngle: {it.get('angle', '')}\nRelevance: {it.get('relevance')}/10"
        if it.get("via_url"):
            desc += f"\nVia {it.get('via')}: {it['via_url']}"
        pub = it.get("published") or it.get("fetched_at")
        pubdate = datetime.fromisoformat(pub).strftime("%a, %d %b %Y %H:%M:%S +0000") if pub else ""
        entries.append(
            f"<item><title>{escape(it['title'])}</title><link>{escape(it['url'])}</link>"
            f"<guid isPermaLink=\"false\">{it['id']}</guid><category>{escape(it.get('topic') or '')}</category>"
            f"<description>{escape(desc)}</description><pubDate>{pubdate}</pubDate></item>")
    return ('<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel>'
            "<title>Feed digest</title><link>./</link>"
            "<description>Summarized industry news</description>" + "".join(entries) + "</channel></rss>")


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    use_llm = "--no-llm" not in sys.argv
    cfg = json.loads((ROOT / "feeds.json").read_text())
    store: dict = _load(STATE, {})
    now_iso = datetime.now(timezone.utc).isoformat(timespec="seconds")

    items, status = fetch.fetch_all(cfg)
    new = 0
    for it in items:
        if it["id"] not in store:
            store[it["id"]] = {**it, "fetched_at": now_iso, "summary": None}
            new += 1
        else:  # backfill fields added after a story was first stored
            known = store[it["id"]]
            for k in ("via", "via_url", "publisher"):
                if it.get(k) and not known.get(k) and not (k.startswith("via") and known.get("via")):
                    known[k] = it[k]
            if it.get("publisher") and known["title"].endswith(f" - {it['publisher']}"):
                known["title"] = it["title"]
    log.info("fetched %d candidates, %d new", len(items), new)
    # publisher URLs for Google News items (new ones, plus a backlog of older ones per run)
    resolve.resolve_google_news(sorted(store.values(), key=_sort_key, reverse=True))
    # article text for stories whose feed gave too little to summarize (new ones first, then a
    # backlog of already-summarized aggregator stories, which are re-summarized from the article)
    by_date = sorted(store.values(), key=_sort_key, reverse=True)
    fresh = [it for it in by_date if it.get("summary") is None]
    backlog = [it for it in by_date if it.get("summary") and it.get("via") and "article_text" not in it]
    article.fetch_texts(fresh + backlog)
    for it in backlog:
        if it.get("article_text"):
            it["resummarize"] = True

    done = failed = 0
    old_brief = _load(OUT / "briefing.json", {})
    brief = None
    if use_llm:
        done, failed, model = summarize(store)
        log.info("summarized %d, failed %d (model: %s)", done, failed, model)
        try:
            brief = briefing(store, cfg, old_brief)
        except llm.LLMError as e:
            log.warning("briefing failed: %s", e)

    # retention
    keep_after = (datetime.now(timezone.utc) - timedelta(days=cfg.get("retention_days", 30))).isoformat()
    store = {k: v for k, v in store.items() if (v.get("fetched_at") or "") >= keep_after}
    _write(STATE, store)

    summarized = sorted((it for it in store.values() if it.get("summary")), key=_sort_key, reverse=True)
    _write(OUT / "items.json", [public(it) for it in summarized])
    if brief:
        _write(OUT / "briefing.json", brief)
        old_brief = brief
        since24 = (datetime.now(timezone.utc) - timedelta(hours=24)).isoformat()
        day = [it for it in summarized if _sort_key(it) >= since24]
        strong = sum(1 for it in day if (it.get("relevance") or 0) >= 7)
        day.sort(key=lambda it: it.get("relevance") or 0, reverse=True)
        used = notify.briefing(brief, day, strong)
        if used:
            log.info("sent briefing notification via %s", used)
    since48 = (datetime.now(timezone.utc) - timedelta(hours=48)).isoformat()
    top = sorted((it for it in summarized if _sort_key(it) >= since48),
                 key=lambda it: it.get("relevance", 0), reverse=True)[:40]
    _write(OUT / "latest.json", {
        "generated_at": now_iso,
        "about": "Top summarized stories from the last 48 hours, highest relevance first, plus today's briefing.",
        "briefing": old_brief or None,
        "items": [public(it) for it in top]})
    (OUT / "feed.xml").write_text(rss(summarized[:60]))
    ok = sum(1 for s in status.values() if s["ok"])
    _write(OUT / "status.json", {
        "last_run": now_iso, "feeds_ok": ok, "feeds_total": len(status), "new": new,
        "summarized": done, "failed": failed,
        "pending": sum(1 for it in store.values() if it.get("summary") is None or it.get("resummarize")),
        "feeds": status})
    log.info("feeds ok %d/%d; wrote %d items", ok, len(status), len(summarized))

    # fail the workflow (GitHub emails you) when nothing could be summarized or most feeds broke
    if use_llm and failed and not done:
        log.error("no stories could be summarized this run")
        return 1
    if status and ok < len(status) / 2:
        log.error("more than half the feeds failed")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
