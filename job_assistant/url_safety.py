"""URL validation and SSRF prevention for Alfred Job Assistant."""

import ipaddress
import urllib.parse


class UnsafeURLError(ValueError):
    """Raised when a URL fails safety or scheme checks."""
    pass


ALLOWED_SCHEMES = {"http", "https"}


def validate_job_url(url: str, allow_localhost_for_testing: bool = False) -> tuple[str, str]:
    """Validate a job URL.

    Enforces:
    1. Scheme must be http or https.
    2. Hostname must be present.
    3. Hostname cannot be localhost, loopback, or private network address (SSRF prevention).

    Returns:
        (normalized_url, hostname)
    Raises:
        UnsafeURLError: if the URL violates any safety check.
    """
    if not url or not isinstance(url, str):
        raise UnsafeURLError("URL must be a non-empty string.")

    cleaned = url.strip()
    try:
        parsed = urllib.parse.urlparse(cleaned)
    except Exception as e:
        raise UnsafeURLError(f"Malformed URL: {e}")

    scheme = (parsed.scheme or "").lower()
    if scheme not in ALLOWED_SCHEMES:
        raise UnsafeURLError(f"Refused scheme '{scheme}': only http and https are allowed.")

    hostname = (parsed.hostname or "").lower()
    if not hostname:
        raise UnsafeURLError("URL is missing a valid hostname.")

    if not allow_localhost_for_testing:
        # Check loopback and private domain names
        if (hostname == "localhost" or
            hostname.endswith(".localhost") or
            hostname.endswith(".local") or
            hostname.endswith(".internal") or
            hostname.endswith(".lan")):
            raise UnsafeURLError(f"Refused local domain '{hostname}'.")

        # Check IP addresses (IPv4 and IPv6)
        try:
            ip = ipaddress.ip_address(hostname)
        except ValueError:
            # Valid domain name, not an IP literal
            ip = None

        if ip is not None:
            if (ip.is_private or
                ip.is_loopback or
                ip.is_link_local or
                ip.is_reserved or
                ip.is_multicast or
                ip == ipaddress.IPv4Address("0.0.0.0") or
                ip == ipaddress.IPv6Address("::")):
                raise UnsafeURLError(f"Refused private or loopback IP address '{hostname}'.")

    return cleaned, hostname
