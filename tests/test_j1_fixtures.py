"""Integration tests for Phase J1 using local ATS HTML fixtures."""

import os
import threading
from http.server import HTTPServer, SimpleHTTPRequestHandler
import pytest

from job_assistant import runner
from job_assistant.url_safety import UnsafeURLError


class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, format, *args):
        # Silence HTTP access logs during test runs
        pass


@pytest.fixture(scope="module")
def ats_server():
    fixtures_dir = os.path.join(os.path.dirname(__file__), "fixtures", "ats")
    server = HTTPServer(("127.0.0.1", 0), lambda *args, **kwargs: QuietHandler(*args, directory=fixtures_dir, **kwargs))
    port = server.server_port
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base_url = f"http://127.0.0.1:{port}"
    yield base_url
    server.shutdown()
    server.server_close()


@pytest.fixture
def test_profile():
    return {
        "personal": {
            "legal_first_name": "YasarSecretName",
            "phone": "+91-9876543210",
            "email": "confidential@personal.com",
            "current_city": "Chennai",
        },
        "india_job_market": {
            "notice_period_days": 30,
            "current_ctc_lpa": 12.0,
            "expected_ctc_lpa": 16.0,
            "preferred_locations": ["Chennai", "Bangalore", "Remote"],
        },
        "experience_summary": {
            "total_years_experience": 2.5,
            "primary_role": "Backend Engineer",
            "skills": ["Python", "FastAPI", "PostgreSQL", "Docker", "Redis", "Playwright"],
        },
    }


def test_j1_greenhouse_fixture(ats_server, test_profile, tmp_path):
    target_data_dir = str(tmp_path / "alfred_data")
    url = f"{ats_server}/greenhouse.html"

    # Confirmed callback
    confirmed_hosts = []
    def mock_confirm(host):
        confirmed_hosts.append(host)
        return True

    res = runner.process_job_link_j1(
        url,
        confirm_callback=mock_confirm,
        profile=test_profile,
        data_dir=target_data_dir,
        headless=True,
        allow_localhost_for_testing=True,
    )

    assert res["status"] == "OK"
    assert confirmed_hosts == ["127.0.0.1"]
    assert "Senior Backend Engineer" in res["job_data"]["role_title"]
    assert "Stripe" in res["job_data"]["company"]
    assert "Python" in res["job_data"]["required_skills"]
    assert "FastAPI" in res["job_data"]["required_skills"]
    assert "Docker" in res["job_data"]["required_skills"]

    # Spoken summary must be max 3 sentences
    summary = res["spoken_summary"]
    sentences = [s.strip() for s in summary.split(". ") if s.strip()]
    assert len(sentences) <= 3
    assert "Stripe" in summary

    # Verify job_matches.md was created
    matches_file = os.path.join(target_data_dir, "job_matches.md")
    assert os.path.exists(matches_file)
    with open(matches_file, "r", encoding="utf-8") as f:
        matches_content = f.read()

    assert "Senior Backend Engineer at Stripe" in matches_content
    # Strict privacy verification: personal profile data must not leak into matches file
    assert "YasarSecretName" not in matches_content
    assert "confidential@personal.com" not in matches_content
    assert "+91-9876543210" not in matches_content


def test_j1_lever_fixture(ats_server, test_profile, tmp_path):
    target_data_dir = str(tmp_path / "alfred_data")
    url = f"{ats_server}/lever.html"

    res = runner.process_job_link_j1(
        url,
        confirm_callback=lambda host: True,
        profile=test_profile,
        data_dir=target_data_dir,
        headless=True,
        allow_localhost_for_testing=True,
    )

    assert res["status"] == "OK"
    assert "Python Platform Engineer" in res["job_data"]["role_title"]
    assert "Figma" in res["job_data"]["company"]
    assert "Playwright" in res["job_data"]["required_skills"]


def test_j1_google_forms_fixture(ats_server, test_profile, tmp_path):
    target_data_dir = str(tmp_path / "alfred_data")
    url = f"{ats_server}/google_forms.html"

    res = runner.process_job_link_j1(
        url,
        confirm_callback=lambda host: True,
        profile=test_profile,
        data_dir=target_data_dir,
        headless=True,
        allow_localhost_for_testing=True,
    )

    assert res["status"] == "OK"
    assert "Python Developer" in res["job_data"]["role_title"]
    assert "Swiggy" in res["job_data"]["company"]
    assert "Python" in res["job_data"]["required_skills"]


def test_j1_login_wall_halts_and_warns(ats_server, test_profile, tmp_path):
    target_data_dir = str(tmp_path / "alfred_data")
    url = f"{ats_server}/login_wall.html"

    res = runner.process_job_link_j1(
        url,
        confirm_callback=lambda host: True,
        profile=test_profile,
        data_dir=target_data_dir,
        headless=True,
        allow_localhost_for_testing=True,
    )

    assert res["status"] == "LOGIN_REQUIRED"
    assert "requires a login" in res["message"]
    assert "requires a login" in res["spoken_summary"]
    assert "I do not automate logins" in res["spoken_summary"]


def test_j1_domain_confirmation_rejection(ats_server, test_profile, tmp_path):
    target_data_dir = str(tmp_path / "alfred_data")
    url = f"{ats_server}/greenhouse.html"

    # User rejects opening domain
    res = runner.process_job_link_j1(
        url,
        confirm_callback=lambda host: False,
        profile=test_profile,
        data_dir=target_data_dir,
        headless=True,
        allow_localhost_for_testing=True,
    )

    assert res["status"] == "CANCELLED"
    assert "Cancelled" in res["message"]


def test_j1_refuses_localhost_without_testing_flag():
    with pytest.raises(UnsafeURLError, match="Refused private or loopback IP address"):
        runner.process_job_link_j1("http://127.0.0.1:8000/job", allow_localhost_for_testing=False)
