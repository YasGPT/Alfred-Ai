"""Unit tests for job URL validation and SSRF prevention."""

import pytest
from job_assistant.url_safety import validate_job_url, UnsafeURLError


def test_valid_public_https_urls():
    url, host = validate_job_url("https://boards.greenhouse.io/stripe/jobs/12345")
    assert url == "https://boards.greenhouse.io/stripe/jobs/12345"
    assert host == "boards.greenhouse.io"

    url2, host2 = validate_job_url("http://jobs.lever.co/company/role?source=web")
    assert url2 == "http://jobs.lever.co/company/role?source=web"
    assert host2 == "jobs.lever.co"


def test_rejects_non_http_schemes():
    bad_schemes = [
        "file:///C:/Windows/System32/calc.exe",
        "javascript:alert(1)",
        "data:text/html,<h1>bad</h1>",
        "ftp://example.com/file.txt",
        "chrome://settings",
        "about:blank",
    ]
    for url in bad_schemes:
        with pytest.raises(UnsafeURLError, match="Refused scheme"):
            validate_job_url(url)


def test_rejects_localhost_and_internal_domains():
    local_domains = [
        "http://localhost:8000/job",
        "https://app.localhost/job",
        "http://myserver.local/apply",
        "http://internal.company.internal/post",
        "http://router.lan/settings",
    ]
    for url in local_domains:
        with pytest.raises(UnsafeURLError, match="Refused local domain"):
            validate_job_url(url)


def test_rejects_loopback_and_private_ips():
    private_ips = [
        "http://127.0.0.1:8000/job",
        "http://127.0.0.2/job",
        "http://10.0.0.1/admin",
        "http://172.16.0.5/api",
        "http://192.168.1.1/dashboard",
        "http://169.254.169.254/latest/meta-data",  # Cloud metadata IP
        "http://0.0.0.0:8000/job",
        "http://[::1]/job",
        "http://[fe80::1]/job",
    ]
    for url in private_ips:
        with pytest.raises(UnsafeURLError, match="Refused private or loopback IP address"):
            validate_job_url(url)


def test_allows_localhost_when_testing_flag_enabled():
    url, host = validate_job_url("http://127.0.0.1:8000/fixtures/greenhouse.html", allow_localhost_for_testing=True)
    assert url == "http://127.0.0.1:8000/fixtures/greenhouse.html"
    assert host == "127.0.0.1"


def test_rejects_empty_or_malformed_url():
    with pytest.raises(UnsafeURLError, match="must be a non-empty string"):
        validate_job_url("")
    with pytest.raises(UnsafeURLError, match="missing a valid hostname"):
        validate_job_url("https://")
