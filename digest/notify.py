"""Phone push notifications via ntfy (https://ntfy.sh). Free; no account needed.

Set NTFY_TOPIC to a long random topic name (kept secret: anyone who knows it can read the messages)
and subscribe to the same topic in the ntfy app. Optional: NTFY_SERVER for a self-hosted server.
"""
import logging
import os

import httpx

log = logging.getLogger("notify")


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


def briefing(brief: dict, top_count: int) -> bool:
    ideas = brief.get("post_ideas") or []
    lines = [brief.get("headline", "")]
    if ideas:
        lines.append(f"Post idea: {ideas[0].get('hook', '')}")
    lines.append(f"{top_count} stories scored 7+ in the last day.")
    return send(f"Feed digest · {brief.get('date', '')}", "\n".join(lines),
                click=site_url(), tags=["newspaper"])
