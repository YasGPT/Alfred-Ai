"""Isolated Playwright browser runner and job page extractor for Phase J1."""

import os
import re
from typing import Any
from urllib.parse import urlparse

from job_assistant.data_dir import get_browser_profile_dir

COMMON_SKILLS_VOCABULARY = [
    "python", "fastapi", "django", "flask", "postgresql", "postgres",
    "mysql", "mongodb", "redis", "docker", "kubernetes", "k8s",
    "playwright", "selenium", "aws", "gcp", "azure", "react", "typescript",
    "javascript", "golang", "go", "java", "kafka", "graphql", "rest"
]


def is_login_page(page_text: str, html: str, url: str) -> bool:
    """Detect whether a page requires user authentication/login."""
    text_lower = page_text.lower()
    html_lower = html.lower()
    url_lower = url.lower()

    if "/login" in url_lower or "/signin" in url_lower or "/auth" in url_lower:
        return True

    if 'type="password"' in html_lower or "type='password'" in html_lower:
        return True

    login_phrases = [
        "sign in to your account",
        "sign in to apply",
        "log in to apply",
        "please log in",
        "enter your password",
        "forgot password",
    ]
    return any(phrase in text_lower for phrase in login_phrases)


def extract_job_data(page, url: str) -> dict[str, Any]:
    """Extract job role, company, location, and requirements from page.

    Treats all page content strictly as untrusted data.
    """
    page_title = page.title() or ""
    html = page.content() or ""
    body_text = page.inner_text("body") or ""

    # 1. Domain
    parsed = urlparse(url)
    domain = parsed.hostname or ""

    # 2. Role Title
    role_title = ""
    for selector in ["h1.app-title", "h1", "h2.posting-headline", ".freebirdFormviewerViewHeaderTitle"]:
        el = page.query_selector(selector)
        if el:
            t = el.inner_text().strip()
            if t and len(t) < 120 and "sign in" not in t.lower():
                role_title = t
                break
    if not role_title:
        role_title = page_title.split("-")[0].split("|")[0].strip() or "Software Engineer"

    # 3. Company
    company = ""
    for selector in [".company-name", ".posting-category.department", ".freebirdFormviewerViewHeaderTitle"]:
        el = page.query_selector(selector)
        if el:
            c = el.inner_text().strip()
            if c and len(c) < 80:
                company = c
                break
    if not company:
        # Infer from page title or domain
        parts = [p.strip() for p in page_title.split("-")]
        if len(parts) >= 2 and len(parts[1]) < 50:
            company = parts[1]
        else:
            company = domain.split(".")[0].capitalize()

    # 4. Location
    location = ""
    for selector in [".location", ".posting-category.location"]:
        el = page.query_selector(selector)
        if el:
            loc = el.inner_text().strip()
            if loc and len(loc) < 80:
                location = loc
                break

    # 5. Required Skills Extraction
    text_sample = body_text[:6000].lower()
    extracted_skills = []
    for skill in COMMON_SKILLS_VOCABULARY:
        pattern = rf"\b{re.escape(skill)}\b"
        if re.search(pattern, text_sample):
            # Format nicely
            label = "Python" if skill == "python" else (
                "FastAPI" if skill == "fastapi" else (
                    "PostgreSQL" if skill in ("postgresql", "postgres") else (
                        "Docker" if skill == "docker" else (
                            "Kubernetes" if skill in ("kubernetes", "k8s") else (
                                "Playwright" if skill == "playwright" else skill.capitalize()
                            )
                        )
                    )
                )
            )
            if label not in extracted_skills:
                extracted_skills.append(label)

    # 6. Minimum Experience
    min_exp = None
    exp_match = re.search(r"\b(\d+)\+?\s*(?:-\s*\d+)?\s*years?(?:\s+of\s+experience)?", text_sample)
    if exp_match:
        try:
            min_exp = float(exp_match.group(1))
        except ValueError:
            min_exp = None

    return {
        "url": url,
        "domain": domain,
        "role_title": role_title,
        "company": company,
        "location": location,
        "required_skills": extracted_skills,
        "min_experience_years": min_exp,
        "raw_text_snippet": body_text[:1000].strip(),
    }


def fetch_job_page_j1(url: str, browser_profile_dir: str | None = None,
                      headless: bool = True) -> tuple[bool, str, dict[str, Any] | None]:
    """Launch isolated Playwright context, block downloads, check login wall, and extract.

    Returns:
        (success: bool, status_code: str, data: dict | None)
    """
    from playwright.sync_api import sync_playwright

    profile_dir = browser_profile_dir or get_browser_profile_dir()
    os.makedirs(profile_dir, exist_ok=True)

    with sync_playwright() as p:
        # Launch persistent context inside dedicated profile folder using installed Chrome
        context = p.chromium.launch_persistent_context(
            user_data_dir=profile_dir,
            channel="chrome",
            headless=headless,
            accept_downloads=False,
            viewport={"width": 1280, "height": 800},
        )
        try:
            # Block and abort any download attempts immediately
            context.on("download", lambda d: d.cancel())

            page = context.new_page()
            page.goto(url, wait_until="domcontentloaded", timeout=20000)

            body_text = page.inner_text("body") or ""
            html = page.content() or ""

            # Check for login wall
            if is_login_page(body_text, html, url):
                return False, "LOGIN_REQUIRED", None

            data = extract_job_data(page, url)
            return True, "OK", data
        finally:
            context.close()
