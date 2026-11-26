"""Tests for job qualification matcher and private markdown note logger."""

import os
from job_assistant import matcher


def test_evaluate_job_match_strong_match():
    custom_profile = {
        "personal": {
            "legal_first_name": "Yasar",
            "phone": "+91-9876543210",
            "email": "yasar@example.com",
            "current_city": "Chennai",
        },
        "india_job_market": {
            "current_ctc_lpa": 12.0,
        },
        "experience_summary": {
            "total_years_experience": 3.0,
            "skills": ["Python", "FastAPI", "Docker", "PostgreSQL"],
        },
    }
    job_data = {
        "role_title": "Backend Python Developer",
        "company": "Stripe",
        "location": "Bangalore",
        "required_skills": ["Python", "FastAPI"],
        "min_experience_years": 2.0,
    }

    eval_result = matcher.evaluate_job_match(job_data, profile=custom_profile)
    assert eval_result["match_level"] == "Strong match"
    assert eval_result["matched_skills"] == ["Python", "FastAPI"]
    assert eval_result["missing_skills"] == []

    # Voice summary must be at most 3 short sentences
    summary = eval_result["spoken_summary"]
    sentences = [s.strip() for s in summary.split(". ") if s.strip()]
    assert len(sentences) <= 3
    assert "Stripe" in summary
    assert "Backend Python Developer" in summary


def test_evaluate_job_match_with_missing_skills_and_exp_gap():
    custom_profile = {
        "experience_summary": {
            "total_years_experience": 2.0,
            "skills": ["Python", "Django"],
        },
    }
    job_data = {
        "role_title": "Lead Platform Engineer",
        "company": "Swiggy",
        "location": "Bangalore",
        "required_skills": ["Python", "Kubernetes", "Golang"],
        "min_experience_years": 5.0,
    }

    eval_result = matcher.evaluate_job_match(job_data, profile=custom_profile)
    assert eval_result["match_level"] in ("Partial match", "Low match")
    assert "Python" in eval_result["matched_skills"]
    assert "Kubernetes" in eval_result["missing_skills"]
    assert "Golang" in eval_result["missing_skills"]

    summary = eval_result["spoken_summary"]
    sentences = [s.strip() for s in summary.split(". ") if s.strip()]
    assert len(sentences) <= 3


def test_save_job_match_note_never_includes_personal_profile_values(tmp_path):
    target_note = str(tmp_path / "job_matches.md")

    # Private profile with personal identifiable data
    secret_profile = {
        "personal": {
            "legal_first_name": "YasarConfidentialName",
            "phone": "+91-9999988888",
            "email": "private_secret_email@personal.com",
            "address": "123 Secret Home Street, Chennai",
        },
        "india_job_market": {
            "current_ctc_lpa": 12.5,
            "expected_ctc_lpa": 18.0,
        },
        "experience_summary": {
            "total_years_experience": 2.5,
            "skills": ["Python", "FastAPI"],
        },
    }

    job_data = {
        "role_title": "Senior Python Engineer",
        "company": "Acme Tech",
        "domain": "acme.careers.com",
        "url": "https://acme.careers.com/jobs/42",
        "location": "Remote",
        "required_skills": ["Python", "FastAPI", "Redis"],
        "min_experience_years": 3.0,
    }

    eval_res = matcher.evaluate_job_match(job_data, profile=secret_profile)
    note_path = matcher.save_job_match_note(job_data, eval_res, target_file=target_note)

    assert os.path.exists(note_path)
    with open(note_path, "r", encoding="utf-8") as f:
        content = f.read()

    # Required fields must be in the markdown note
    assert "Senior Python Engineer at Acme Tech" in content
    assert "acme.careers.com" in content
    assert "https://acme.careers.com/jobs/42" in content
    assert "Redis" in content  # missing skill

    # PRIVACY ASSERTIONS: None of candidate's personal data may ever appear in the note
    assert "YasarConfidentialName" not in content
    assert "+91-9999988888" not in content
    assert "private_secret_email@personal.com" not in content
    assert "123 Secret Home Street" not in content
    assert "12.5" not in content
    assert "18.0" not in content
