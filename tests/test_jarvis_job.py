"""Unit tests for Phase J1 job link voice commands and confirmation flow in jarvis.py."""

from unittest.mock import patch
import pytest

import jarvis


@pytest.fixture(autouse=True)
def reset_pending():
    jarvis.PENDING.update(action=None, tool=None, arg_hash=None, description=None, args={}, expires=0.0, wake_heard=False)
    yield
    jarvis.PENDING.update(action=None, tool=None, arg_hash=None, description=None, args={}, expires=0.0, wake_heard=False)


def test_job_link_arms_domain_confirmation():
    reply = jarvis.handle_command(
        "check job link https://boards.greenhouse.io/stripe/jobs/99",
        wake_heard=True,
    )
    assert reply is not None
    assert "boards.greenhouse.io" in reply
    assert "Say yes within fifteen seconds" in reply
    assert jarvis.PENDING["action"] == "job_eval"
    assert jarvis.PENDING["args"]["hostname"] == "boards.greenhouse.io"
    assert jarvis.PENDING["args"]["url"] == "https://boards.greenhouse.io/stripe/jobs/99"


def test_job_link_refuses_without_wake_heard():
    reply = jarvis.handle_command(
        "check job link https://boards.greenhouse.io/stripe/jobs/99",
        wake_heard=False,
    )
    assert reply is not None
    assert "need the wake phrase first" in reply
    assert jarvis.PENDING["action"] is None


def test_job_link_cancels_on_cancel_word():
    # 1. Arm
    jarvis.handle_command("check job https://jobs.lever.co/figma/1", wake_heard=True)
    assert jarvis.PENDING["action"] == "job_eval"

    # 2. Cancel
    reply = jarvis.handle_command("cancel", wake_heard=True)
    assert reply == "Cancelled."
    assert jarvis.PENDING["action"] is None


def test_job_link_runs_on_confirmed():
    # 1. Arm
    jarvis.handle_command("evaluate job link https://boards.greenhouse.io/stripe/1", wake_heard=True)

    fake_result = {
        "status": "OK",
        "spoken_summary": "This is a Backend role at Stripe in Bangalore. You match on all skills.",
    }

    # 2. Confirm with 'yes'
    with patch("job_assistant.runner.process_job_link_j1", return_value=fake_result) as mock_runner:
        reply = jarvis.handle_command("yes", wake_heard=True)
        mock_runner.assert_called_once_with("https://boards.greenhouse.io/stripe/1", headless=False)

    assert "Stripe in Bangalore" in reply
    assert jarvis.PENDING["action"] is None


def test_job_link_rejects_unsafe_scheme_immediately():
    reply = jarvis.handle_command("check job link javascript:alert(1)", wake_heard=True)
    assert "I can't open that URL" in reply
    assert "Refused scheme" in reply
    assert jarvis.PENDING["action"] is None


def test_job_link_rejects_private_ip_immediately():
    reply = jarvis.handle_command("check job link http://127.0.0.1:8000/internal", wake_heard=True)
    assert "I can't open that URL" in reply
    assert "Refused private or loopback IP" in reply
    assert jarvis.PENDING["action"] is None
