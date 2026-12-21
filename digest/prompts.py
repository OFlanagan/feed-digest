"""Prompts and response schemas. Kept short and explicit so small open models follow them."""
from typing import List

from pydantic import BaseModel, Field

from . import llm


class ItemSummary(BaseModel):
    id: str
    summary: str = Field(description="2-3 sentence factual summary")
    key_points: List[str] = Field(description="2-4 concrete facts, numbers or claims")
    relevance: int = Field(description="0-10 usefulness as material for a LinkedIn post")
    angle: str = Field(description="one-line suggested post angle")


class Triage(BaseModel):
    items: List[ItemSummary]


def triage(items: list[dict]) -> tuple[list[ItemSummary], str]:
    system = (
        "You summarize tech news for a LinkedIn creator who writes for practitioners about: "
        "data engineering, AI engineering, and agentic development.\n"
        "For EVERY item you are given, return one entry with the same id:\n"
        "- summary: 2-3 sentences, factual, only what the item says. Never invent facts.\n"
        "- key_points: 2-4 short concrete facts, numbers or claims from the item.\n"
        "- relevance: integer 0-10. 9-10 = major release, hard data or a strong opinion engineers "
        "will debate. 5-7 = solid but routine. 0-3 = off-topic, marketing fluff, or thin content.\n"
        "- angle: one line, a specific take a practitioner could post about it."
    )
    blocks = [
        f'<item id="{it["id"]}">\n<title>{it["title"]}</title>\n<source>{it["source"]}</source>\n'
        f'<content>{(it.get("content") or "")[:2500]}</content>\n</item>'
        for it in items
    ]
    result, model = llm.ask(system, f"Process all {len(items)} items:\n\n" + "\n".join(blocks), Triage)
    return result.items, model


class Theme(BaseModel):
    title: str
    summary: str = Field(description="2 sentences on the theme across today's stories")


class PostIdea(BaseModel):
    hook: str = Field(description="opening line of a possible post, max 15 words")
    idea: str = Field(description="1-2 sentences: the point the post would make")
    source_ids: List[str] = Field(description="ids of the stories it draws on")


class Briefing(BaseModel):
    headline: str = Field(description="one sentence: the most important thing today")
    themes: List[Theme] = Field(description="2-4 themes")
    post_ideas: List[PostIdea] = Field(description="3-5 post ideas")


def briefing(items: list[dict], cfg: dict) -> tuple[Briefing, str]:
    system = (
        "You write a short morning briefing for a LinkedIn creator who writes about "
        f"{', '.join(cfg.get('topics', []))}. Use only the stories given. Identify the 2-4 themes "
        "that matter most to practitioners and propose 3-5 concrete post ideas, each citing the "
        "ids of the stories it uses."
    )
    lines = [f'[{it["id"]}] ({it.get("relevance")}/10, {it["source"]}) {it["title"]}: {it["summary"]}'
             for it in items]
    return llm.ask(system, "Today's top stories:\n" + "\n".join(lines), Briefing)
