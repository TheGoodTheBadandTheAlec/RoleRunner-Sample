"""Job fit scoring via configured LLM (resume anchored in BatchContext)."""

from __future__ import annotations

from dataclasses import dataclass

from client.answerer_runtime import BatchContext, llm_available, llm_backend_label, run_codex_json
from client.config_runtime import FIT_BATCH_SCHEMA_FILE, FIT_SCORE_MIN, MATCHER_BYPASS_SCORE, SCHEMA_FILE


FIT_BATCH_SIZE = 20


@dataclass
class FitResult:
    score: int
    reason: str
    dealbreakers: list[str]

    @property
    def passes(self) -> bool:
        return self.score >= FIT_SCORE_MIN


@dataclass
class FitJob:
    job_title: str
    company: str
    job_id: str
    jd_text: str


def build_fit_prompt(
    *,
    job_title: str,
    company: str,
    job_id: str,
    jd_text: str,
) -> str:
    parts = [
        "Rate how well this candidate (resume already in session) fits THIS job.",
        "Return JSON: score (1-10 integer), reason (one short paragraph), dealbreakers (array of strings).",
        "10 = strong match; 1 = poor fit. List dealbreakers only if they block applying.",
        "",
    ]
    if job_title:
        parts.append(f"Job title: {job_title}")
    if company:
        parts.append(f"Company: {company}")
    if job_id:
        parts.append(f"Job ID: {job_id}")
    if jd_text:
        parts.append(f"\nJob description:\n{jd_text[:6000]}")
    return "\n".join(parts)


def build_batch_fit_prompt(jobs: list[FitJob]) -> str:
    jd_char_cap = max(1200, min(3000, 20000 // max(1, len(jobs))))
    parts = [
        "Rate how well this candidate (resume already in session) fits EACH listed Quick Apply job.",
        "Every listed job must receive LLM judgment; do not skip jobs for relevance before scoring.",
        "Return JSON: jobs (array of objects with job_id, score, reason, dealbreakers).",
        "score is a 1-10 integer. 10 = strong match; 1 = poor fit.",
        "reason must be one concise sentence specific to that job.",
        "",
        "=== JOBS TO SCORE ===",
    ]
    for index, job in enumerate(jobs, start=1):
        parts.extend([
            f"Job {index}:",
            f"job_id: {job.job_id}",
            f"title: {job.job_title}",
            f"company: {job.company}",
            "Job description:",
            (job.jd_text or "")[:jd_char_cap],
            "",
        ])
    return "\n".join(parts).strip()


def _fit_result_from_payload(payload: dict | None) -> FitResult:
    if not payload:
        return FitResult(
            score=0,
            reason=f"{llm_backend_label()} fit scoring failed",
            dealbreakers=["matcher_error"],
        )
    try:
        score = int(payload.get("score", 0))
    except (TypeError, ValueError):
        score = 0
    score = max(1, min(10, score)) if score else 0
    reason = str(payload.get("reason", "")).strip()
    raw_db = payload.get("dealbreakers") or []
    dealbreakers = [str(x) for x in raw_db] if isinstance(raw_db, list) else []
    return FitResult(score=score, reason=reason, dealbreakers=dealbreakers)


def score_jobs_batch(*, jobs: list[FitJob], batch: BatchContext) -> dict[str, FitResult]:
    if not jobs:
        return {}

    if not llm_available():
        return {
            job.job_id: FitResult(
                score=MATCHER_BYPASS_SCORE,
                reason=(
                    f"{llm_backend_label()} unavailable - matcher bypass "
                    "(set FIT_SCORE_MIN > bypass to block)"
                ),
                dealbreakers=[],
            )
            for job in jobs
        }

    # Dormant batch helper kept for controlled reintroduction only. The active
    # client run loop scores one Quick Apply role at a time; server billing for
    # the fit task is 0.5 credits per request.
    if len(jobs) > FIT_BATCH_SIZE:
        combined: dict[str, FitResult] = {}
        for start in range(0, len(jobs), FIT_BATCH_SIZE):
            chunk = jobs[start:start + FIT_BATCH_SIZE]
            combined.update(score_jobs_batch(jobs=chunk, batch=batch))
        return combined

    batch.establish_batch_anchor()
    payload = run_codex_json(
        build_batch_fit_prompt(jobs),
        FIT_BATCH_SCHEMA_FILE,
        batch=batch,
        task="fit",
    )
    by_id: dict[str, FitResult] = {}
    if isinstance(payload, dict):
        raw_jobs = payload.get("jobs")
        if isinstance(raw_jobs, list):
            for item in raw_jobs:
                if not isinstance(item, dict):
                    continue
                job_id = str(item.get("job_id", "")).strip()
                if job_id:
                    by_id[job_id] = _fit_result_from_payload(item)

    # Do not make extra paid LLM calls for missing batch items.
    # A failed/missing item should be reported as a matcher error inside the
    # already-paid batch, not silently charged as another fit request.
    for job in jobs:
        if job.job_id not in by_id:
            by_id[job.job_id] = FitResult(
                score=0,
                reason=f"{llm_backend_label()} fit scoring failed for this job",
                dealbreakers=["matcher_error"],
            )

    return by_id


def _fit_prefilter(job_title: str, jd_text: str) -> str | None:
    """Flash pre-screen: skip obviously wrong roles before the 0.5-credit fit call.

    Returns a reason string if the role should be skipped, or None to proceed
    with full fit scoring. Uses the classify task (0.025 credits).
    """
    try:
        from client.answerer_runtime import _profile_facts, _run_deepseek_json
        from pathlib import Path

        facts = _profile_facts()
        profile_summary = ", ".join(
            f"{k}={v}" for k, v in facts.items() if v
        )
        jd_snippet = (jd_text or "")[:1500]
        prompt = "\n".join([
            "Quick fit pre-screen: does this job have obvious dealbreakers",
            "that make the candidate clearly unqualified? Only flag clear mismatches",
            "like requiring a specific professional licence/registration the candidate",
            "lacks, requiring 10+ years in a specialty the candidate has zero",
            "experience in, or requiring a location/citizenship the candidate cannot meet.",
            "",
            "Do NOT flag as skip for: general skill gaps, 'nice to have' requirements,",
            "stretch roles, adjacent experience, or reasonable career pivots.",
            "",
            f"CANDIDATE: {profile_summary}",
            f"JOB TITLE: {job_title}",
            f"JD SNIPPET: {jd_snippet}",
            "",
            'Return JSON: {"decision":"score"|"skip","reason":"one sentence"}',
        ])
        result = _run_deepseek_json(
            prompt,
            schema_path=Path(__file__).parent / "schemas" / "classify.json",
            task="classify",
        )
        if result and isinstance(result, dict):
            if result.get("decision") == "skip":
                return str(result.get("reason", "Pre-filter: obvious mismatch"))
    except Exception:
        pass
    return None


def score_job(
    *,
    job_title: str,
    company: str,
    job_id: str,
    jd_text: str,
    batch: BatchContext,
) -> FitResult:
    if not llm_available():
        return FitResult(
            score=MATCHER_BYPASS_SCORE,
            reason=(
                f"{llm_backend_label()} unavailable — matcher bypass "
                "(set FIT_SCORE_MIN > bypass to block)"
            ),
            dealbreakers=[],
        )

    skip_reason = _fit_prefilter(job_title, jd_text)
    if skip_reason:
        return FitResult(
            score=1,
            reason=f"Pre-filter skip: {skip_reason}",
            dealbreakers=["prefilter_skip"],
        )

    batch.establish_batch_anchor()
    payload = run_codex_json(
        build_fit_prompt(
            job_title=job_title,
            company=company,
            job_id=job_id,
            jd_text=jd_text,
        ),
        SCHEMA_FILE,
        batch=batch,
        task="fit",
    )
    return _fit_result_from_payload(payload)
