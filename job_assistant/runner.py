"""High-level Phase J1 job application reader and evaluation orchestrator."""

from typing import Any, Callable
from job_assistant.browser import fetch_job_page_j1
from job_assistant.data_dir import get_data_dir
from job_assistant.matcher import evaluate_job_match, load_profile, save_job_match_note
from job_assistant.url_safety import validate_job_url


def process_job_link_j1(
    url: str,
    confirm_callback: Callable[[str], bool] | None = None,
    profile: dict[str, Any] | None = None,
    data_dir: str | None = None,
    headless: bool = True,
    allow_localhost_for_testing: bool = False,
    browser_fetcher: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Execute Phase J1 job link evaluation.

    1. Validates URL (SSRF prevention & scheme check).
    2. Asks for domain confirmation: 'This job link is from {hostname}. Should I open it?'
    3. Opens in isolated browser profile with downloads blocked.
    4. Detects login walls (refuses automated logins).
    5. Evaluates qualifications against profile.json.
    6. Saves private match note to job_matches.md (without personal profile data).
    7. Returns spoken summary (max 3 sentences) and structured results.
    """
    # 1. Validate URL
    norm_url, hostname = validate_job_url(url, allow_localhost_for_testing=allow_localhost_for_testing)

    # 2. Domain confirmation gate
    if confirm_callback is not None:
        confirmed = confirm_callback(hostname)
        if not confirmed:
            return {
                "status": "CANCELLED",
                "message": "Cancelled.",
                "spoken_summary": "Cancelled opening the job link.",
            }

    # 3. Fetch page using isolated browser (or mock fetcher in unit tests)
    fetcher = browser_fetcher or fetch_job_page_j1
    d_dir = data_dir or get_data_dir()
    browser_profile_dir = f"{d_dir}/browser_profiles/job_assistant"

    success, code, job_data = fetcher(norm_url, browser_profile_dir=browser_profile_dir, headless=headless)

    # 4. Handle login wall
    if code == "LOGIN_REQUIRED" or not success:
        return {
            "status": "LOGIN_REQUIRED",
            "domain": hostname,
            "url": norm_url,
            "message": "This job page requires a login. I do not automate logins, so please log in yourself in the open browser window.",
            "spoken_summary": "This job page requires a login. I do not automate logins, so please log in yourself in the browser.",
        }

    # 5. Evaluate match
    prof = profile or load_profile()
    eval_result = evaluate_job_match(job_data, profile=prof)

    # 6. Save note to job_matches.md
    matches_file = f"{d_dir}/job_matches.md"
    save_job_match_note(job_data, eval_result, target_file=matches_file)

    return {
        "status": "OK",
        "domain": hostname,
        "url": norm_url,
        "job_data": job_data,
        "evaluation": eval_result,
        "spoken_summary": eval_result["spoken_summary"],
        "note_saved_to": matches_file,
    }
