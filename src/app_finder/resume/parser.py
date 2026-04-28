from __future__ import annotations

import logging
import re
from pathlib import Path

from app_finder.models import JobPosting

logger = logging.getLogger(__name__)

# Common tech terms to extract from resume
TECH_TERMS = {
    "python", "java", "javascript", "typescript", "go", "rust", "c++", "sql",
    "pytorch", "tensorflow", "keras", "scikit-learn", "pandas", "numpy", "scipy",
    "llm", "transformers", "bert", "gpt", "rag", "fine-tuning", "fine tuning",
    "nlp", "natural language processing", "computer vision", "deep learning",
    "machine learning", "reinforcement learning", "generative ai", "gen ai",
    "mlops", "data pipeline", "etl", "spark", "airflow", "kafka", "dbt",
    "aws", "gcp", "azure", "docker", "kubernetes", "terraform",
    "react", "node", "fastapi", "flask", "django",
    "postgresql", "mongodb", "redis", "elasticsearch",
    "langchain", "llamaindex", "hugging face", "huggingface", "openai",
}


def extract_resume_keywords(resume_path: str) -> set[str]:
    """Extract relevant keywords from a resume PDF."""
    path = Path(resume_path)
    if not path.exists():
        logger.warning(f"Resume not found at {resume_path}")
        return set()

    try:
        import pdfplumber

        with pdfplumber.open(path) as pdf:
            text = "\n".join(page.extract_text() or "" for page in pdf.pages)
    except Exception as e:
        logger.error(f"Failed to parse resume: {e}")
        return set()

    text_lower = text.lower()

    # Extract matching tech terms
    found = set()
    for term in TECH_TERMS:
        if term in text_lower:
            found.add(term)

    # Also extract 1-2 word capitalized terms (likely proper nouns / tools)
    capitalized = re.findall(r'\b[A-Z][a-zA-Z]+(?:\s[A-Z][a-zA-Z]+)?\b', text)
    for term in capitalized:
        if len(term) > 2 and term.lower() not in {"the", "and", "for", "with"}:
            found.add(term.lower())

    logger.info(f"Extracted {len(found)} keywords from resume.")
    return found


RESUME_HIT_TARGET = 8   # 8+ resume keywords matched in description = full resume score
CONFIG_HIT_TARGET = 5   # 5+ config keywords matched in description = full config score


def score_job(
    job: JobPosting,
    resume_keywords: set[str],
    config_keywords: list[str],
    target_roles: list[str],
) -> float:
    """Score a job's relevance from 0.0 to 1.0 based on keyword overlap with the job description."""
    resume_kw = {k.lower() for k in resume_keywords}
    config_kw = {k.lower() for k in config_keywords}

    job_text = " ".join([
        job.title,
        job.company,
        job.location or "",
        job.description,
    ]).lower()

    if not resume_kw and not config_kw:
        return 0.5

    # Saturating: reaching N hits already maxes out the sub-score.
    resume_hits = sum(1 for kw in resume_kw if kw in job_text)
    resume_score = min(resume_hits / RESUME_HIT_TARGET, 1.0) if resume_kw else 0.0

    config_hits = sum(1 for kw in config_kw if kw in job_text)
    config_score = min(config_hits / CONFIG_HIT_TARGET, 1.0) if config_kw else 0.0

    title_lower = job.title.lower()
    role_score = 1.0 if any(r.lower() in title_lower for r in target_roles) else 0.0

    # Weights: resume 50%, config 30%, role 20%.
    # If no resume on disk, redistribute its weight across config and role.
    if resume_kw:
        w_resume, w_config, w_role = 0.5, 0.3, 0.2
    else:
        w_resume, w_config, w_role = 0.0, 0.6, 0.4

    score = resume_score * w_resume + config_score * w_config + role_score * w_role
    return round(min(score, 1.0), 2)
