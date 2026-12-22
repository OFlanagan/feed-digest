# feed-digest

A no-server news digest. Every 4 hours a GitHub Actions job:

1. fetches the feeds in [`feeds.json`](feeds.json) (RSS/Atom plus Hacker News searches),
2. fetches the article text when a feed gives too little (Google News, Hacker News, title-only blogs), then summarizes new stories with an open model through OpenRouter (summary, key points, a 0–10 relevance score, a post angle),
3. writes a daily briefing once a day (themes plus post ideas),
4. commits the results to `docs/data/`, which GitHub Pages serves as a static site.

Cost: $0 hosting. Models are free (`:free` on OpenRouter), with a paid fallback that costs well under $1/month at this volume.

## Outputs

| File | What it is |
|---|---|
| `docs/index.html` | The web app: filter, search, star, hide, and "Copy for Claude" |
| `docs/data/latest.json` | Top 40 stories from the last 48h plus today's briefing. Point Claude at this URL |
| `docs/data/items.json` | Every summarized story from the last 30 days |
| `docs/data/briefing.json` | The latest daily briefing |
| `docs/data/feed.xml` | RSS of the summarized stories |
| `docs/data/status.json` | Per-feed health from the last run |
| `state/items.json` | Internal store (keeps raw text until a story is summarized) |

Stories from aggregators carry two links: `url` is the original article (Google News links are decoded to the publisher's URL), and `via_url` is the aggregator page (the Google News link, or the Hacker News discussion).

Stars and hidden stories are saved in your browser only.

## Using it with Claude

- Tick stories in the web app, click **Copy for Claude**, and paste.
- Or tell Claude: *"Read https://USER.github.io/feed-digest/data/latest.json and draft a LinkedIn post on the most interesting agentic-AI story."*

## Setup

1. Push this folder to a **public** GitHub repo (free Pages needs public, or GitHub Pro for private).
2. Create an OpenRouter API key (set a credit limit on it), then add it under **Settings → Secrets and variables → Actions → New repository secret**, named `OPENROUTER_API_KEY`.
3. **Settings → Pages**: Source "Deploy from a branch", branch `main`, folder `/docs`.
4. **Actions → digest → Run workflow** to run it now. After that it runs every 4 hours.

If a run can't summarize anything, or more than half the feeds fail, the job fails and GitHub emails you.

## Phone notifications

Each morning's briefing is posted to Discord when the `DISCORD_WEBHOOK_URL` repo secret is set (channel
settings → Integrations → Webhooks). To send the latest one again: `gh workflow run digest.yml -f resend=true`.

If Discord isn't set or fails, it goes to your phone with [ntfy](https://ntfy.sh): install the ntfy app and
subscribe to the topic stored in the `NTFY_TOPIC` repo secret. Treat the topic name like a password:
anyone who knows it can read the notifications. Remove the secret to turn notifications off.

## Settings

- **Models**: repo variable `LLM_MODELS` (Settings → Variables), comma-separated and tried in order. Default: `google/gemma-4-31b-it:free,openai/gpt-oss-120b`.
- **Another provider**: set the variable `LLM_BASE_URL` to any OpenAI-compatible API.
- **Feeds and timing**: in `feeds.json`:
  - `timezone` and `briefing_hour`: when the daily briefing is written. Default 06:00 UTC.
  - `retention_days`: how long stories are kept.
  - `max_age_days`: the oldest stories that get picked up.
  - `"enabled": false`: pauses a feed.
- **Schedule**: the `cron` line in `.github/workflows/digest.yml`.

## Running locally

```bash
uv run python -m digest --no-llm                                                  # fetch only
LLM_BASE_URL=http://localhost:11434/v1 LLM_MODELS=qwen3.5:9b uv run python -m digest  # with local Ollama
python3 -m http.server -d docs 8080                                               # view the site
```
