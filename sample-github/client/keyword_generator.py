"""
Keyword generator — produce Seek search keywords from an arbitrary resume via LLM.

Client-facing generator for ``client/search_keywords_runtime.py``.
Uses the same keyword rules the user specified but generates them dynamically
per-user based on their actual resume content.
"""

from __future__ import annotations

import json
import hashlib
import re
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from client.llm_client import LLMClient


KEYWORD_RULES_PROMPT = """\
Generate 21 job search keywords for a candidate to type into Seek (job platform).

CONSTRAINT: Each keyword must pull a DISTINCT result set.
- Seek's search treats shared words as overlap. Two terms sharing a common word
  (like a shared noun or qualifier) will return nearly identical results across pages.
- Therefore: avoid reusing the same word across multiple terms UNLESS the paired word
  creates a genuinely different search pool (different job family, different seniority).
- Use your judgement on when a shared word still creates distinct results vs overlap.

FORMAT:
- Each entry is something you'd TYPE INTO A SEARCH BAR: a job title, platform name,
  technology, seniority-anchored role, or industry domain.
- NOT skills, NOT competencies, NOT adjectives. Searchable terms only.
- Exactly 21 keywords.

GROUNDING:
- Every term must connect to the candidate's resume: a role held, technology used,
  domain worked in, or realistic career progression from their experience.
- Mix: specific role titles, seniority-anchored terms (Director, Head of, Manager),
  technology platforms, and domain/industry keywords.

ORDERING:
- Position 1-5: direct matches to their current/recent roles.
- Position 6-15: strong adjacent matches.
- Position 16-21: stretch/exploratory searches (realistic but broader).

Return JSON only:
{
  "keywords": ["keyword1", "keyword2", "..."]
}
"""


def build_keyword_generation_prompt(resume_text: str) -> str:
    """Build the full prompt for keyword generation."""
    return "\n".join([
        KEYWORD_RULES_PROMPT,
        "",
        "=== CANDIDATE RESUME ===",
        resume_text[:12000],
    ])


def generate_keywords(
    resume_text: str,
    llm: "LLMClient",
) -> list[str]:
    """
    Generate search keywords from a resume using the LLM.

    Args:
        resume_text: Plain text resume content.
        llm: Configured LLMClient instance.

    Returns:
        List of 21 search keywords ordered by relevance.

    Raises:
        RuntimeError: If LLM call fails or returns invalid data.
    """
    prompt = build_keyword_generation_prompt(resume_text)
    resp = llm.complete_json(
        prompt,
        schema={"keywords": ["string"]},
        temperature=0.3,
        max_tokens=512,
    )

    if not resp.ok:
        detail = (resp.error or "").strip()
        suffix = f" Details: {detail[:300]}" if detail else ""
        raise RuntimeError(
            "RoleRunner could not generate search keywords. Please try again."
            + suffix
        )

    data = resp.json_data
    if not data or "keywords" not in data:
        raise RuntimeError(
            "LLM returned invalid keyword data — expected {keywords: [...]}"
        )

    keywords = data["keywords"]
    if not isinstance(keywords, list) or len(keywords) < 15:
        raise RuntimeError(
            f"LLM returned too few keywords ({len(keywords) if isinstance(keywords, list) else 0}). "
            "Expected at least 15."
        )

    # Deduplicate while preserving order
    seen: set[str] = set()
    unique: list[str] = []
    for kw in keywords:
        kw_clean = str(kw).strip()
        if kw_clean and kw_clean.lower() not in seen:
            seen.add(kw_clean.lower())
            unique.append(kw_clean)

    return unique[:21]


def generate_search_rotation_file(
    keywords: list[str],
    output_dir: Path,
    *,
    seek_base_url: str = "https://nz.seek.com",
    location_slug: str = "All-New-Zealand",
) -> Path:
    """
    Write a generated search_keywords_generated.py for legacy sandbox tooling.

    The client runtime reads search_keywords.json directly.
    """
    from urllib.parse import quote_plus

    lines = [
        '"""Auto-generated search keywords from user resume."""',
        "",
        "from __future__ import annotations",
        "",
        "from urllib.parse import quote_plus",
        "",
        f"SEEK_BASE_URL = {json.dumps(seek_base_url)}",
        f"SEEK_LOCATION_SLUG = {json.dumps(location_slug)}",
        "",
        "SEARCH_ROTATION_ORDER: tuple[str, ...] = (",
    ]
    for kw in keywords:
        lines.append(f"    {json.dumps(kw)},")
    lines.append(")")
    lines.append("")
    lines.append("")
    lines.append("def build_search_url_for_keyword(phrase: str) -> str:")
    lines.append('    kw = quote_plus(phrase.strip())')
    lines.append('    where = quote_plus(SEEK_LOCATION_SLUG.replace("-", " "))')
    lines.append(
        '    return f"{SEEK_BASE_URL}/jobs?keywords={kw}&where={where}&sortmode=ListedDate"'
    )
    lines.append("")
    lines.append("")
    lines.append("def get_rotation_search_urls() -> list[str]:")
    lines.append("    return [build_search_url_for_keyword(kw) for kw in SEARCH_ROTATION_ORDER]")
    lines.append("")

    out = output_dir / "search_keywords_generated.py"
    out.write_text("\n".join(lines), encoding="utf-8")
    return out


def _resume_hash(resume_text: str) -> str:
    return hashlib.sha256((resume_text or "").encode("utf-8")).hexdigest()


def save_keywords_json(
    keywords: list[str],
    output_dir: Path,
    *,
    resume_text: str = "",
    resume_sha256: str = "",
) -> Path:
    """Save LLM-generated keywords plus resume metadata for runtime loading."""
    out = output_dir / "search_keywords.json"
    payload = {"keywords": keywords, "count": len(keywords)}
    if resume_sha256:
        payload["resume_sha256"] = resume_sha256
    elif resume_text:
        payload["resume_sha256"] = _resume_hash(resume_text)
    out.write_text(
        json.dumps(payload, indent=2) + "\n",
        encoding="utf-8",
    )
    return out
