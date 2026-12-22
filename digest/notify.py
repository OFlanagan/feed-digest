"""Phone notifications for the daily briefing.

DISCORD_WEBHOOK_URL  posts the full briefing to a Discord channel (keep it secret: anyone with it can post).
NTFY_TOPIC           used when Discord isn't set or fails (https://ntfy.sh; the topic name is the password).

`python -m digest.notify` re-sends the latest saved briefing.
"""
import json
import logging
import os
import sys
from pathlib import Path

import httpx

log = logging.getLogger("notify")
logging.getLogger("httpx").setLevel(logging.WARNING)      # it logs full URLs, and the webhook URL is a secret


def site_url() -> str:
    if os.environ.get("SITE_URL"):
        return os.environ["SITE_URL"]
    repo = os.environ.get("GITHUB_REPOSITORY", "")          # "owner/name" inside GitHub Actions
    if "/" in repo:
        owner, name = repo.split("/", 1)
        return f"https://{owner.lower()}.github.io/{name}/"
    return ""


def send(title: str, message: str, click: str = "", tags: list[str] | None = None, priority: int = 3) -> bool:
    topic = os.environ.get("NTFY_TOPIC", "").strip()
    if not topic:
        return False
    body = {"topic": topic, "title": title, "message": message, "priority": priority,
            "tags": tags or []}
    if click:
        body["click"] = click
        body["actions"] = [{"action": "view", "label": "Open digest", "url": click}]
    try:
        r = httpx.post(os.environ.get("NTFY_SERVER", "https://ntfy.sh"), json=body, timeout=15)
        r.raise_for_status()
        return True
    except httpx.HTTPError as e:  # a failed notification must not fail the run
        log.warning("ntfy notification failed: %s", e)
        return False


def _link(title: str, url: str) -> str:
    title = title.replace("[", "(").replace("]", ")")[:120]
    return f"[{title}](<{url}>)" if url.startswith(("http://", "https://")) and ">" not in url else title


def discord_payload(brief: dict, top: list[dict], strong: int) -> dict:
    """`content` is what the phone alert shows; the embed holds the rest. Trimmed to Discord's size limits."""
    fields = []
    for idea in (brief.get("post_ideas") or [])[:3]:
        fields.append({"name": f"💡 {idea.get('hook', '')}"[:256], "value": idea.get("idea", "")[:700] or "-"})
    lines, size = [], 0
    for it in top[:5]:
        line = f"**{it.get('relevance')}** · {_link(it['title'], it['url'])}"
        if size + len(line) + 1 > 1024:
            continue
        lines.append(line)
        size += len(line) + 1
    if lines:
        fields.append({"name": "Top stories", "value": "\n".join(lines)})
    embed = {"title": f"Feed digest · {brief.get('date', '')}",
             "description": "\n".join(f"• {t.get('title', '')}" for t in brief.get("themes") or [])[:1000],
             "color": 0x3B5BFD, "fields": fields,
             "footer": {"text": f"{strong} stories scored 7+ in the last day"}}
    if site_url():
        embed["url"] = site_url()
    return {"content": brief.get("headline", "")[:1500] or "Today's feed digest is ready.",
            "embeds": [embed], "allowed_mentions": {"parse": []}}


def send_discord(payload: dict) -> bool:
    url = os.environ.get("DISCORD_WEBHOOK_URL", "").strip()
    if not url:
        return False
    try:
        r = httpx.post(url, params={"wait": "true"}, json=payload, timeout=15)
    except (httpx.HTTPError, httpx.InvalidURL) as e:       # never log str(e): it can contain the webhook URL
        log.warning("Discord notification failed: %s", type(e).__name__)
        return False
    if r.is_success:
        return True
    log.warning("Discord notification failed: HTTP %d %s", r.status_code, r.text[:200])
    return False


def briefing(brief: dict, top: list[dict], strong: int) -> str:
    """Send the briefing; returns the channel used, or "" if none worked."""
    if send_discord(discord_payload(brief, top, strong)):
        return "Discord"
    ideas = brief.get("post_ideas") or []
    text = [brief.get("headline", "")]
    if ideas:
        text.append(f"Post idea: {ideas[0].get('hook', '')}")
    text.append(f"{strong} stories scored 7+ in the last day.")
    ok = send(f"Feed digest · {brief.get('date', '')}", "\n".join(text),
              click=site_url(), tags=["newspaper"], priority=4)
    return "ntfy" if ok else ""


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    data = json.loads((Path(__file__).resolve().parent.parent / "docs/data/latest.json").read_text())
    if not data.get("briefing"):
        sys.exit("no briefing saved yet")
    top = data["items"]
    used = briefing(data["briefing"], top, sum(1 for it in top if (it.get("relevance") or 0) >= 7))
    log.info("sent via %s", used or "nothing")
    sys.exit(0 if used else 1)
