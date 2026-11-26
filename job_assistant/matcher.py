"""Job qualification matching and private markdown note logger for Alfred."""

import json
import os
from datetime import datetime
from typing import Any
from job_assistant.data_dir import get_job_matches_path, get_profile_path


def load_profile(profile_path: str | None = None) -> dict[str, Any]:
    """Load profile.json if present, or return fallback candidate facts."""
    p_path = profile_path or get_profile_path()
    if os.path.exists(p_path):
        try:
            with open(p_path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {
        "personal": {},
        "india_job_market": {
            "notice_period_days": 30,
            "preferred_locations": ["Chennai", "Bangalore", "Remote"],
        },
        "experience_summary": {
            "total_years_experience": 2.5,
            "primary_role": "Backend Engineer",
            "skills": ["Python", "FastAPI", "PostgreSQL", "Docker", "Redis", "Playwright"],
        },
    }


def evaluate_job_match(job_data: dict[str, Any], profile: dict[str, Any] | None = None) -> dict[str, Any]:
    """Compare extracted job requirements against candidate facts.

    Never extracts or leaks candidate private identity details.
    """
    prof = profile if profile is not None else load_profile()
    exp_summary = prof.get("experience_summary", {})
    candidate_skills = [s.strip().lower() for s in exp_summary.get("skills", []) if s.strip()]
    candidate_exp = float(exp_summary.get("total_years_experience") or 0.0)

    job_skills = [s.strip() for s in job_data.get("required_skills", []) if s.strip()]
    matched_skills = []
    missing_skills = []

    for js in job_skills:
        js_lower = js.lower()
        if any(cs in js_lower or js_lower in cs for cs in candidate_skills):
            matched_skills.append(js)
        else:
            missing_skills.append(js)

    min_exp = job_data.get("min_experience_years")
    exp_ok = True if min_exp is None else (candidate_exp >= float(min_exp))

    total_skills = len(job_skills)
    matched_count = len(matched_skills)

    if total_skills == 0:
        match_level = "Good match" if exp_ok else "Partial match"
    else:
        ratio = matched_count / total_skills
        if ratio >= 0.8 and exp_ok:
            match_level = "Strong match"
        elif ratio >= 0.5:
            match_level = "Good match"
        elif ratio > 0.0 or exp_ok:
            match_level = "Partial match"
        else:
            match_level = "Low match"

    # Spoken summary: strictly max 3 short sentences
    role = job_data.get("role_title") or "the role"
    company = job_data.get("company") or "this company"
    location = job_data.get("location") or ""
    loc_part = f" in {location}" if location else ""

    sentences = []
    sentences.append(f"This is a {role} position at {company}{loc_part}")

    if matched_skills and missing_skills:
        m_str = ", ".join(matched_skills[:2])
        miss_str = ", ".join(missing_skills[:2])
        sentences.append(f"You match on {m_str}, but they also ask for {miss_str}")
    elif matched_skills and not missing_skills:
        sentences.append("You match on all listed technical skills")
    elif missing_skills and not matched_skills:
        sentences.append(f"It asks for skills not in your profile, including {', '.join(missing_skills[:2])}")
    else:
        sentences.append("The requirements generally align with your background")

    cand_str = f"{int(candidate_exp)}" if candidate_exp.is_integer() else f"{candidate_exp:.1f}"
    min_exp_str = f"{int(min_exp)}" if min_exp is not None and float(min_exp).is_integer() else f"{min_exp}"

    if min_exp is not None and not exp_ok:
        sentences.append(f"Overall it's a {match_level.lower()}, though they ask for {min_exp_str} years and you have {cand_str}")
    else:
        sentences.append(f"Overall, it looks like a {match_level.lower()}")

    spoken_summary = ". ".join(sentences[:3]) + "."

    return {
        "role_title": role,
        "company": company,
        "location": location,
        "match_level": match_level,
        "matched_skills": matched_skills,
        "missing_skills": missing_skills,
        "min_experience_years": min_exp,
        "candidate_experience_years": candidate_exp,
        "spoken_summary": spoken_summary,
    }


def save_job_match_note(job_data: dict[str, Any], evaluation: dict[str, Any],
                       target_file: str | None = None) -> str:
    """Append a structured match note to job_matches.md.

    PRIVACY GUARANTEE: Never writes personal values from profile.json
    (no candidate name, phone, email, current salary, or address).
    """
    path = target_file or get_job_matches_path()
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)

    today = datetime.now().strftime("%Y-%m-%d %H:%M")
    role = evaluation.get("role_title", "Unknown Role")
    company = evaluation.get("company", "Unknown Company")
    domain = job_data.get("domain", "")
    url = job_data.get("url", "")
    match_level = evaluation.get("match_level", "Unknown")
    matched = ", ".join(evaluation.get("matched_skills", [])) or "None identified"
    missing = ", ".join(evaluation.get("missing_skills", [])) or "None"
    min_exp = evaluation.get("min_experience_years")
    cand_exp = evaluation.get("candidate_experience_years")
    exp_str = f"{min_exp} years required (Candidate: {cand_exp} years)" if min_exp is not None else "Not specified"
    loc = evaluation.get("location") or "Not specified"

    entry = (
        f"\n## {role} at {company}\n"
        f"- **Date:** {today}\n"
        f"- **Domain:** {domain}\n"
        f"- **Link:** {url}\n"
        f"- **Match Level:** {match_level}\n"
        f"- **Matching Skills:** {matched}\n"
        f"- **Missing Skills:** {missing}\n"
        f"- **Experience:** {exp_str}\n"
        f"- **Location:** {loc}\n"
    )

    with open(path, "a", encoding="utf-8") as f:
        f.write(entry)

    return path
