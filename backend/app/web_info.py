"""Read-only live information helpers for the Android companion backend.

Strictly isolated from desktop tools (`tools.py`, `desktop_control.py`, `jarvis.py`).
Performs only safe, read-only HTTPS GET lookups with short timeouts for real-time
weather or factual summaries, and returns honest fallback guidance when offline.
"""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
import re
import sys
from typing import Any
from urllib.parse import parse_qs, quote, unquote, urlparse

import requests

_REPO_ROOT = str(Path(__file__).resolve().parents[2])
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

import intelligence  # noqa: E402
import website_analyzer  # noqa: E402

_USER_AGENT = "AlfredAssistant/1.0"


def _validate_public_url(raw_url: str) -> tuple[bool, str, str]:
    return website_analyzer.validate_public_url(raw_url)


def _detect_anti_bot_gate(html_text: str, status_code: int) -> bool:
    return website_analyzer.detect_anti_bot_gate(html_text, status_code)


def fetch_website_analysis(url: str, timeout: float = 6.0) -> dict[str, Any]:
    return website_analyzer.fetch_website_analysis(url, timeout=timeout)


def _extract_domain(url: str) -> str:
    return website_analyzer.extract_domain(url)


def _decode_ddg_href(raw_href: str) -> str:
    href = (raw_href or "").strip()
    if href.startswith("//"):
        href = "https:" + href
    try:
        parsed = urlparse(href)
        if "duckduckgo.com" in (parsed.hostname or "") and parsed.path.startswith("/l/"):
            qs = parse_qs(parsed.query)
            if qs.get("uddg"):
                return unquote(qs["uddg"][0])
    except Exception:
        pass
    return href


def search_web_sources(
    query: str,
    *,
    max_results: int = 4,
    timeout: float = 4.0,
) -> list[dict[str, str]]:
    """Fetch read-only web search snippets and clickable source URLs."""
    q = " ".join((query or "").split()).strip()
    if not q:
        return []

    sources: list[dict[str, str]] = []
    seen_urls: set[str] = set()

    # 1) DuckDuckGo HTML lightweight results
    try:
        resp = requests.get(
            "https://html.duckduckgo.com/html/",
            params={"q": q},
            timeout=timeout,
            headers={
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
                ),
            },
        )
        if resp.status_code == 200 and "anomaly" not in resp.text[:1500].lower():
            from bs4 import BeautifulSoup

            soup = BeautifulSoup(resp.text, "html.parser")
            for node in soup.select(".result"):
                a = node.select_one("a.result__a")
                if not a:
                    continue
                url = _decode_ddg_href(a.get("href") or "")
                if not url.startswith(("http://", "https://")) or url in seen_urls:
                    continue
                title = " ".join(a.get_text(" ", strip=True).split())[:140]
                snip_node = node.select_one(".result__snippet")
                snippet = " ".join(snip_node.get_text(" ", strip=True).split())[:320] if snip_node else ""
                if not title:
                    continue
                seen_urls.add(url)
                sources.append({
                    "title": title,
                    "url": url,
                    "domain": _extract_domain(url),
                    "snippet": snippet,
                })
                if len(sources) >= max_results:
                    return sources
    except Exception:
        pass

    # 2) Fallback: DuckDuckGo Instant Answer + Wikipedia summary
    instant = fetch_web_summary(q, timeout=timeout)
    if "error" not in instant and instant.get("summary"):
        src_url = instant.get("url") or ""
        if src_url and src_url not in seen_urls:
            seen_urls.add(src_url)
            sources.append({
                "title": str(instant.get("title") or q)[:140],
                "url": src_url,
                "domain": _extract_domain(src_url) or str(instant.get("source") or "Web"),
                "snippet": str(instant["summary"])[:320],
            })
        elif not src_url:
            sources.append({
                "title": str(instant.get("title") or q)[:140],
                "url": f"https://duckduckgo.com/?q={quote(q)}",
                "domain": str(instant.get("source") or "DuckDuckGo").lower(),
                "snippet": str(instant["summary"])[:320],
            })

    return sources[:max_results]


def fetch_live_weather(city: str, timeout: float = 3.5) -> dict[str, Any]:
    """Fetch current weather via Open-Meteo (free, no API key required)."""
    place = (city or "").strip()
    if not place:
        return {"error": "No city specified for live weather lookup."}
    try:
        geo_resp = requests.get(
            "https://geocoding-api.open-meteo.com/v1/search",
            params={"name": place, "count": 1, "language": "en", "format": "json"},
            timeout=timeout,
            headers={"User-Agent": _USER_AGENT},
        )
        geo_resp.raise_for_status()
        results = (geo_resp.json() or {}).get("results") or []
        if not results:
            return {"error": f"Location '{place}' could not be resolved."}
        loc = results[0]
        wx_resp = requests.get(
            "https://api.open-meteo.com/v1/forecast",
            params={
                "latitude": loc["latitude"],
                "longitude": loc["longitude"],
                "current": "temperature_2m,apparent_temperature,relative_humidity_2m,wind_speed_10m,weather_code",
            },
            timeout=timeout,
            headers={"User-Agent": _USER_AGENT},
        )
        wx_resp.raise_for_status()
        cur = (wx_resp.json() or {}).get("current") or {}
        codes = {
            0: "clear sky",
            1: "mainly clear",
            2: "partly cloudy",
            3: "overcast",
            45: "foggy",
            48: "foggy",
            51: "light drizzle",
            53: "drizzle",
            61: "light rain",
            63: "rain",
            65: "heavy rain",
            80: "rain showers",
            95: "thunderstorm",
        }
        return {
            "source": "Open-Meteo",
            "city": f"{loc.get('name')}, {loc.get('country', '')}".strip(", "),
            "temperature_c": cur.get("temperature_2m"),
            "feels_like_c": cur.get("apparent_temperature"),
            "humidity_percent": cur.get("relative_humidity_2m"),
            "wind_kmh": cur.get("wind_speed_10m"),
            "condition": codes.get(cur.get("weather_code"), "variable conditions"),
            "observed_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        }
    except Exception as exc:
        return {"error": f"Live weather lookup unavailable ({type(exc).__name__})."}


def fetch_web_summary(query: str, timeout: float = 3.5) -> dict[str, Any]:
    """Fetch a read-only factual summary via DuckDuckGo Instant Answer or Wikipedia."""
    q = (query or "").strip()
    if not q:
        return {"error": "Lookup query cannot be empty."}
    try:
        ddg_resp = requests.get(
            "https://api.duckduckgo.com/",
            params={"q": q, "format": "json", "no_html": 1, "skip_disambig": 1},
            timeout=timeout,
            headers={"User-Agent": _USER_AGENT},
        )
        if ddg_resp.status_code == 200:
            ddg = ddg_resp.json() or {}
            abstract = (ddg.get("AbstractText") or ddg.get("Answer") or "").strip()
            if abstract:
                src_url = (ddg.get("AbstractURL") or "").strip()
                return {
                    "source": "DuckDuckGo",
                    "title": ddg.get("Heading") or q,
                    "summary": abstract[:700],
                    "url": src_url,
                }

        wiki = requests.get(
            f"https://en.wikipedia.org/api/rest_v1/page/summary/{quote(q.replace(' ', '_'))}",
            timeout=timeout,
            headers={"User-Agent": _USER_AGENT},
        )
        if wiki.status_code == 200:
            data = wiki.json() or {}
            if data.get("extract"):
                page_url = (
                    ((data.get("content_urls") or {}).get("desktop") or {}).get("page")
                    or ""
                )
                return {
                    "source": "Wikipedia",
                    "title": data.get("title") or q,
                    "summary": str(data["extract"])[:700],
                    "url": page_url,
                }
        return {"error": f"No live instant result returned for '{q}'."}
    except Exception as exc:
        return {"error": f"Live web lookup unavailable ({type(exc).__name__})."}


def gather_live_context_note(
    user_message: str,
    *,
    timeout: float = 3.5,
    force_web_search: bool = False,
) -> tuple[str | None, dict[str, Any] | None]:
    """Inspect whether `user_message` needs live info and return safe prompt note + metadata.

    Returns (note_text, metadata) or (None, None) when no live lookup is needed.
    """
    kind, target = intelligence.classify_live_query(user_message)
    if not kind and not force_web_search:
        return None, None
    if not kind and force_web_search:
        kind, target = "lookup", user_message.strip()

    if kind == "website":
        site_url = (target or "").strip()
        res = website_analyzer.fetch_deep_website_analysis(
            site_url,
            max_subpages=3,
            timeout=max(timeout, 5.5),
            total_budget_sec=8.5,
            fetcher=fetch_website_analysis,
        )
        note = website_analyzer.format_website_inspection_note(res)
        if "error" in res:
            return note, {"kind": "website", "status": "unavailable", "detail": res["error"], "sources": []}
        srcs = [
            {
                "title": str(res.get("title") or res.get("domain") or site_url)[:140],
                "url": str(res.get("final_url") or site_url),
                "domain": str(res.get("domain") or ""),
            }
        ]
        for sp in (res.get("subpages") or [])[:3]:
            if sp.get("url"):
                srcs.append({
                    "title": str(sp.get("title") or sp.get("path") or "Subpage")[:100],
                    "url": str(sp["url"]),
                    "domain": str(res.get("domain") or ""),
                })
        return note, {
            "kind": "website",
            "status": "ok",
            "sources": srcs,
        }

    if kind == "weather":
        if not target:
            note = (
                "LIVE WEATHER NOTE: The user asked for weather without specifying a city. "
                "Ask which city they want live weather for instead of guessing a location or temperature."
            )
            return note, {"kind": "weather", "status": "missing_city", "sources": []}
        res = fetch_live_weather(target, timeout=timeout)
        if "error" in res:
            note = (
                f"LIVE WEATHER UNAVAILABLE: {res['error']} "
                "Tell the user clearly that live weather lookup is currently unreachable or failed, "
                "and NEVER guess temperature or weather conditions."
            )
            return note, {"kind": "weather", "status": "unavailable", "detail": res["error"], "sources": []}
        note = (
            f"VERIFIED LIVE WEATHER ({res['source']} @ {res['observed_at']}): "
            f"{res['city']} — {res['temperature_c']}°C (feels like {res['feels_like_c']}°C), "
            f"{res['condition']}, humidity {res['humidity_percent']}%, wind {res['wind_kmh']} km/h. "
            "Report only these verified measurements and mention the city clearly."
        )
        return note, {
            "kind": "weather",
            "status": "ok",
            "source": res["source"],
            "sources": [
                {
                    "title": f"Open-Meteo Weather — {res['city']}",
                    "url": "https://open-meteo.com/",
                    "domain": "open-meteo.com",
                }
            ],
        }

    if kind in ("lookup", "volatile"):
        query = (target or user_message).strip()
        web_hits = search_web_sources(query, max_results=4, timeout=max(timeout, 4.0))
        if web_hits:
            bullet_lines = [
                f"- [{h['title']} ({h['domain']})]: {h['snippet']}"
                for h in web_hits
                if h.get("snippet") or h.get("title")
            ]
            note = (
                "VERIFIED WEB SEARCH RESULTS:\n"
                + "\n".join(bullet_lines)
                + "\nGround your answer on these results carefully; if an exact live price/score is still missing, admit clearly instead of guessing."
            )
            public_sources = [
                {"title": h["title"], "url": h["url"], "domain": h["domain"]}
                for h in web_hits
                if h.get("url")
            ]
            return note, {"kind": kind, "status": "ok", "sources": public_sources}

        res = fetch_web_summary(query, timeout=timeout)
        if "error" not in res:
            src_url = res.get("url") or f"https://duckduckgo.com/?q={quote(query)}"
            note = (
                f"VERIFIED EXTERNAL SUMMARY ({res['source']} — {res['title']}): {res['summary']} "
                "Use this verified summary accurately; if a live real-time ticker/schedule/score detail is still missing, "
                "admit clearly that full live browsing is unavailable rather than inventing figures."
            )
            return note, {
                "kind": kind,
                "status": "ok",
                "source": res["source"],
                "sources": [
                    {
                        "title": str(res.get("title") or query),
                        "url": src_url,
                        "domain": _extract_domain(src_url) or str(res["source"]).lower(),
                    }
                ],
            }

        note = (
            f"LIVE REAL-TIME SEARCH UNAVAILABLE ({res['error']}): "
            "You do not have live real-time news/price/score feeds right now. "
            "Say clearly that live web search or current data is unavailable and do NOT fabricate prices, breaking news, scores, or schedules."
        )
        return note, {"kind": kind, "status": "unavailable", "detail": res["error"], "sources": []}

    return None, None
