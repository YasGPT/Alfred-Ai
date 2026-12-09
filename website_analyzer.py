"""Shared SSRF-safe public website analyzer for Alfred Desktop and Android backend.

Performs read-only HTTP GET inspection on public http/https pages (blocking
localhost/private LAN/credentials/redirects to private IPs and never bypassing
CAPTCHAs or anti-bot walls) and extracts structured layout, UI, color, font,
tech-clue, CTA, and copy signals.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
import ipaddress
import re
import socket
import time
from typing import Any, Callable
from urllib.parse import unquote, urljoin, urlparse

import requests

_MAX_HTML_BYTES = 1_200_000


def extract_domain(url: str) -> str:
    try:
        host = (urlparse(url).hostname or "").lower()
        return host[4:] if host.startswith("www.") else host
    except Exception:
        return ""


def validate_public_url(raw_url: str) -> tuple[bool, str, str]:
    """Validate that a target URL is a safe public http/https address."""
    clean = (raw_url or "").strip()
    if not clean:
        return False, "", "Website URL cannot be empty."
    if not re.match(r"^https?://", clean, re.IGNORECASE):
        clean = "https://" + clean
    try:
        parsed = urlparse(clean)
    except Exception:
        return False, "", "Malformed URL."
    if parsed.scheme not in ("http", "https"):
        return False, "", "Only public http or https websites can be inspected."
    if parsed.username or parsed.password:
        return False, "", "URLs containing embedded credentials are blocked."
    host = (parsed.hostname or "").strip().lower()
    if not host or host == "localhost" or host.endswith((".local", ".internal", ".lan", ".home")):
        return False, "", "Local or private hostnames cannot be inspected."

    try:
        ip_obj = ipaddress.ip_address(host)
        addrs = [ip_obj]
    except ValueError:
        if "." not in host:
            return False, "", "Please provide a complete public domain (e.g., https://example.com)."
        try:
            infos = socket.getaddrinfo(host, None)
            addrs = [ipaddress.ip_address(info[4][0]) for info in infos if info[4]]
        except socket.gaierror:
            return False, "", f"Could not resolve website host '{host}'."

    if not addrs:
        return False, "", f"Could not resolve host '{host}'."
    for addr in addrs:
        if (
            addr.is_private
            or addr.is_loopback
            or addr.is_link_local
            or addr.is_multicast
            or addr.is_reserved
            or addr.is_unspecified
        ):
            return False, "", "Private or local network IP addresses cannot be inspected."
    return True, clean, ""


def detect_anti_bot_gate(html_text: str, status_code: int) -> bool:
    sample = (html_text or "")[:6000].lower()
    if status_code in (401, 403, 429):
        if any(
            marker in sample
            for marker in (
                "cf-challenge",
                "challenge-platform",
                "attention required",
                "verify you are human",
                "hcaptcha",
                "recaptcha",
                "turnstile",
                "access denied",
            )
        ):
            return True
    return any(
        marker in sample
        for marker in (
            "cf-challenge-running",
            "verify you are human",
            "please complete the security check",
            "g-recaptcha",
            "h-captcha",
        )
    )


def fetch_website_analysis(url: str, timeout: float = 6.0) -> dict[str, Any]:
    """Safely fetch a public webpage and extract structured design, layout, and content details."""
    ok, current_url, err = validate_public_url(url)
    if not ok:
        return {"error": err}

    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"
        ),
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
    }

    resp = None
    try:
        for _hop in range(4):
            resp = requests.get(
                current_url,
                timeout=timeout,
                headers=headers,
                allow_redirects=False,
                stream=True,
            )
            if resp.status_code in (301, 302, 303, 307, 308):
                loc = (resp.headers.get("Location") or "").strip()
                resp.close()
                if not loc:
                    return {"error": "Website returned an empty redirect."}
                next_url = urljoin(current_url, loc)
                ok_hop, safe_next, hop_err = validate_public_url(next_url)
                if not ok_hop:
                    return {"error": hop_err}
                current_url = safe_next
                continue
            break

        if resp is None:
            return {"error": "Could not connect to website."}

        content_type = (resp.headers.get("Content-Type") or "").lower()
        chunks: list[bytes] = []
        total = 0
        for chunk in resp.iter_content(chunk_size=16384):
            if not chunk:
                continue
            chunks.append(chunk)
            total += len(chunk)
            if total >= _MAX_HTML_BYTES:
                break
        resp.close()

        encoding = resp.encoding or "utf-8"
        raw_text = b"".join(chunks).decode(encoding, errors="replace")

        if detect_anti_bot_gate(raw_text, resp.status_code):
            return {
                "error": (
                    f"Website returned an anti-bot/verification gate (HTTP {resp.status_code}). "
                    "I cannot bypass CAPTCHA or verification walls; share or take a screenshot instead so I can analyze it visually."
                )
            }
        if resp.status_code >= 400:
            return {"error": f"Website returned HTTP {resp.status_code}."}
        if content_type and not any(
            t in content_type for t in ("html", "text/plain", "xml", "json")
        ):
            return {"error": f"URL points to non-webpage content ({content_type})."}
    except requests.Timeout:
        return {"error": "Website took too long to respond."}
    except Exception as exc:
        return {"error": f"Could not reach website ({type(exc).__name__})."}

    try:
        from bs4 import BeautifulSoup

        soup = BeautifulSoup(raw_text, "html.parser")
    except Exception as exc:
        return {"error": f"Could not parse webpage HTML ({type(exc).__name__})."}

    def _meta(name: str, prop: str = "") -> str:
        tag = None
        if prop:
            tag = soup.find("meta", attrs={"property": prop})
        if not tag and name:
            tag = soup.find("meta", attrs={"name": name})
        return " ".join(str((tag or {}).get("content") or "").split())[:350]

    title = " ".join((soup.title.string or "").split())[:180] if soup.title and soup.title.string else ""
    description = _meta("description")
    og_title = _meta("", "og:title")
    og_desc = _meta("", "og:description")
    theme_color = _meta("theme-color")
    generator = _meta("generator")

    fonts: list[str] = []
    for link in soup.find_all("link", href=True):
        href = str(link["href"])
        if "fonts.googleapis.com" in href:
            for fam in re.findall(r"family=([^&:]+)", href):
                clean_fam = unquote(fam).replace("+", " ").split(":")[0].strip()
                if clean_fam and clean_fam not in fonts:
                    fonts.append(clean_fam)

    style_blob = "\n".join(s.get_text(" ", strip=True) for s in soup.find_all("style"))
    colors: list[str] = []
    if theme_color and theme_color.startswith("#"):
        colors.append(theme_color.lower())
    for hx in re.findall(r"#[0-9a-fA-F]{6}\b", style_blob + " " + raw_text[:15000]):
        low = hx.lower()
        if low not in colors:
            colors.append(low)
        if len(colors) >= 10:
            break

    html_sample = raw_text[:35000]
    tech_hints: list[str] = []
    tech_checks = (
        ("Next.js", r"__NEXT_DATA__|_next/static"),
        ("React", r"data-reactroot|react-dom|id=['\"]root['\"]"),
        ("Vue / Nuxt", r"__NUXT__|data-v-[a-f0-9]+|id=['\"]app['\"]"),
        ("Tailwind CSS", r"bg-(?:slate|zinc|neutral|gray|black|white)|flex\s+items-center"),
        ("Bootstrap", r"bootstrap(?:\.min)?\.css|class=['\"][^'\"]*\bcontainer\b[^'\"]*\brow\b"),
        ("Webflow", r"webflow\.js|w-nav|w-container"),
        ("Shopify", r"cdn\.shopify\.com|Shopify\.theme"),
        ("WordPress", r"wp-content|wp-includes"),
        ("Framer", r"framerusercontent\.com|data-framer"),
    )
    for label, pat in tech_checks:
        if re.search(pat, html_sample, re.IGNORECASE):
            tech_hints.append(label)
    if generator and generator not in tech_hints:
        tech_hints.append(generator)

    nav_items: list[str] = []
    subpage_links: list[str] = []
    seen_sub_urls: set[str] = {current_url.rstrip("/")}
    base_host = extract_domain(current_url)
    _PRIORITY_SUBPAGE_RE = re.compile(
        r"/(?:pricing|features|product|products|about|solutions|services|docs|templates|showcase|contact)(?:[/?#]|$)",
        re.IGNORECASE,
    )

    nav_container = soup.find("nav") or soup.find("header")
    if nav_container:
        for a in nav_container.find_all("a"):
            txt = " ".join(a.get_text(" ", strip=True).split())
            if txt and len(txt) <= 40 and txt not in nav_items:
                nav_items.append(txt)
            href = str(a.get("href") or "").strip()
            if href and not href.startswith(("#", "mailto:", "tel:", "javascript:")):
                abs_href = urljoin(current_url, href).split("#")[0].rstrip("/")
                if (
                    abs_href.startswith(("http://", "https://"))
                    and extract_domain(abs_href) == base_host
                    and abs_href not in seen_sub_urls
                    and _PRIORITY_SUBPAGE_RE.search(urlparse(abs_href).path or "")
                ):
                    seen_sub_urls.add(abs_href)
                    if len(subpage_links) < 4:
                        subpage_links.append(abs_href)
            if len(nav_items) >= 12 and len(subpage_links) >= 4:
                break

    ctas: list[str] = []
    for btn in soup.select("button, a[role='button'], a[class*='btn'], a[class*='cta'], a[class*='button']"):
        txt = " ".join(btn.get_text(" ", strip=True).split())
        if txt and 2 <= len(txt) <= 45 and txt not in ctas:
            ctas.append(txt)
        if len(ctas) >= 10:
            break

    forms_info: list[str] = []
    for inp in soup.find_all(["input", "textarea", "select"]):
        itype = str(inp.get("type") or inp.name or "input").lower()
        if itype == "hidden":
            continue
        ph = " ".join(str(inp.get("placeholder") or inp.get("aria-label") or inp.get("name") or "").split())[:50]
        label = f"{itype}: {ph}" if ph else itype
        if label not in forms_info:
            forms_info.append(label)
        if len(forms_info) >= 8:
            break

    headings: list[str] = []
    for h in soup.find_all(["h1", "h2", "h3"]):
        txt = " ".join(h.get_text(" ", strip=True).split())
        if txt and len(txt) <= 140:
            entry = f"{h.name.upper()}: {txt}"
            if entry not in headings:
                headings.append(entry)
        if len(headings) >= 22:
            break

    for noise in soup(["script", "style", "noscript", "svg", "iframe"]):
        noise.decompose()
    body_node = soup.find("main") or soup.body or soup
    paragraphs: list[str] = []
    seen_p: set[str] = set()
    for block in body_node.find_all(["h1", "h2", "h3", "p", "li", "blockquote"]):
        txt = " ".join(block.get_text(" ", strip=True).split())
        if len(txt) >= 18 and txt not in seen_p:
            seen_p.add(txt)
            paragraphs.append(txt)
        if sum(len(p) for p in paragraphs) >= 5200:
            break
    body_excerpt = "\n".join(paragraphs)[:5200]
    if not body_excerpt:
        body_excerpt = " ".join(body_node.get_text(" ", strip=True).split())[:4200]

    spa_js_rendered = len(body_excerpt) < 140 and bool(
        re.search(r"id=['\"](?:root|app|__next)['\"]|<script\b", html_sample, re.IGNORECASE)
    )

    return {
        "final_url": current_url,
        "domain": extract_domain(current_url),
        "title": title or og_title or extract_domain(current_url),
        "description": description or og_desc,
        "theme_color": theme_color,
        "fonts": fonts,
        "colors": colors,
        "tech_hints": tech_hints,
        "nav_items": nav_items,
        "subpage_links": subpage_links,
        "ctas": ctas,
        "forms": forms_info,
        "headings": headings,
        "body_excerpt": body_excerpt,
        "spa_js_rendered": spa_js_rendered,
    }


def fetch_deep_website_analysis(
    url: str,
    *,
    max_subpages: int = 3,
    timeout: float = 5.0,
    total_budget_sec: float = 8.5,
    fetcher: Callable[..., dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Inspect main page + up to `max_subpages` key internal pages within a strict time budget."""
    fn = fetcher or fetch_website_analysis
    started = time.monotonic()
    root = fn(url, timeout=timeout)
    if not isinstance(root, dict) or "error" in root:
        return root

    candidates = list(root.get("subpage_links") or [])[:max(0, int(max_subpages))]
    if not candidates or (time.monotonic() - started) >= total_budget_sec - 1.5:
        root.setdefault("subpages", [])
        return root

    subpages: list[dict[str, Any]] = []
    remaining = max(1.5, total_budget_sec - (time.monotonic() - started))
    per_page_timeout = min(3.5, remaining)

    with ThreadPoolExecutor(max_workers=min(3, len(candidates))) as pool:
        future_map = {
            pool.submit(fn, sub_url, timeout=per_page_timeout): sub_url
            for sub_url in candidates
        }
        try:
            for fut in as_completed(future_map, timeout=remaining):
                sub_url = future_map[fut]
                try:
                    sub_res = fut.result(timeout=0.5)
                except Exception:
                    continue
                if not isinstance(sub_res, dict) or "error" in sub_res:
                    continue
                path = urlparse(sub_res.get("final_url") or sub_url).path or "/"
                subpages.append({
                    "url": sub_res.get("final_url") or sub_url,
                    "path": path,
                    "title": sub_res.get("title") or path,
                    "headings": list(sub_res.get("headings") or [])[:6],
                    "ctas": list(sub_res.get("ctas") or [])[:5],
                    "summary": str(sub_res.get("body_excerpt") or "")[:900],
                })
        except Exception:
            pass

    root["subpages"] = subpages
    return root


def format_website_inspection_note(res: dict[str, Any]) -> str:
    """Format an inspected website dict into structured verified prompt context."""
    if not res or "error" in res:
        err = (res or {}).get("error") or "Unknown error"
        return (
            f"WEBSITE INSPECTION UNAVAILABLE ({err}): "
            "Tell the user honestly why this website could not be inspected cleanly "
            "(e.g., network error, anti-bot gate, timeout, or restricted local host), "
            "NEVER invent page contents you did not inspect, and suggest sharing a screenshot if it needs login or JS rendering."
        )

    lines = [
        f"VERIFIED WEBSITE INSPECTION ({res['final_url']}):",
        f"- Page Title: {res.get('title') or '(none)'}",
    ]
    if res.get("description"):
        lines.append(f"- Meta Description: {res['description']}")
    if res.get("tech_hints"):
        lines.append(f"- Tech / Framework Clues: {', '.join(res['tech_hints'])}")
    if res.get("fonts"):
        lines.append(f"- Fonts Detected: {', '.join(res['fonts'])}")
    if res.get("colors"):
        lines.append(f"- Color Hex Signals: {', '.join(res['colors'])}")
    if res.get("nav_items"):
        lines.append(f"- Top Navigation Links: {' | '.join(res['nav_items'])}")
    if res.get("ctas"):
        lines.append(f"- Buttons / CTAs: {' | '.join(res['ctas'])}")
    if res.get("forms"):
        lines.append(f"- Inputs / Forms Detected: {' | '.join(res['forms'])}")
    if res.get("headings"):
        lines.append("- Section Heading Flow:\n  " + "\n  ".join(res["headings"]))
    if res.get("body_excerpt"):
        lines.append(f"- Extracted Readable Page Content:\n{res['body_excerpt']}")
    subpages = res.get("subpages") or []
    if subpages:
        lines.append("- Key Subpages Inspected:")
        for sp in subpages[:4]:
            sp_heads = " ; ".join(sp.get("headings") or [])
            sp_sum = str(sp.get("summary") or "")[:450]
            lines.append(
                f"  * [{sp.get('path') or '/'}] {sp.get('title') or ''} "
                f"| Headings: {sp_heads or 'none'} "
                f"| Summary: {sp_sum}"
            )
    if res.get("spa_js_rendered"):
        lines.append(
            "- CLIENT-JS WARNING: Very little static HTML text was rendered on initial HTTP fetch "
            "(likely a React/Next client-rendered SPA). Be transparent about what metadata was visible "
            "vs what requires opening in Chrome (`analyze_screen`) or user screenshot."
        )
    return "\n".join(lines)


WEBSITE_BLUEPRINT_PROMPT_GUIDE = (
    "WEBSITE ANALYSIS & BUILD-PROMPT WORKFLOW:\n"
    "- Write a thorough, easy-to-follow breakdown in Simple Everyday English (NOT a stubby 2-line answer):\n"
    "  1) **What This Website Does**: plain-English purpose, target users, and main goal.\n"
    "  2) **Layout & Section Breakdown**: top-to-bottom walkthrough (Navbar, Hero & CTAs, Feature/Content sections, Pricing/Forms/Cards, Footer) grounded ONLY in verified inspection data.\n"
    "  3) **Design Style & Tech Clues**: colors, theme, fonts, framework signals, and UX strengths.\n"
    "  4) **Complete Copy-Ready Build Prompt**: output a rich, multi-section ChatGPT / Coding-Agent prompt inside a ```markdown fenced code block "
    "(Goal, Visual System & Colors/Typography, Exact Page Sections & Components, Interactive Features, Responsive Mobile+Desktop Rules, Suggested Stack, Edge Cases) so the user can copy it immediately and hand it to an AI developer to build a similar site.\n"
    "  5) **Honest Gaps**: if CLIENT-JS WARNING appeared or parts weren't rendered statically, state honestly what wasn't directly visible.\n"
)
