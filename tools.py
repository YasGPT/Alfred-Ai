"""Alfred Tool Registry, Execution Dispatcher, and Safe Windows Jarvis Tools.

Follows strict security & safety rules:
1. Pure Python / explicit subprocess(shell=False) only — zero shell/PowerShell execution.
2. Every tool is registered with name, schema, risk tier (READ / REVERSIBLE / DESTRUCTIVE),
   timeout, and result-size cap.
3. DESTRUCTIVE tools (disk formatting, file deletion, account changes, credential access)
   are strictly prohibited at the policy layer.
4. Personal data, passwords, browser Login Data / Cookies, .env files, SSH/GPG keys,
   and account security settings are permanently off-limits.
5. Argument hashing: canonical JSON SHA-256 hex digest for audit logging.
6. Audit log: one line per tool call in command_log.jsonl; never logs secrets or file contents.
"""

from dataclasses import dataclass
from datetime import datetime
import enum
import hashlib
import ipaddress
import json
import os
import re
import shutil
import subprocess
import time
from typing import Any, Callable
from urllib.parse import quote, urlparse
import zoneinfo

import psutil
import requests

import config

LOG_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "command_log.jsonl")


class RiskTier(enum.Enum):
    READ = "READ"
    REVERSIBLE = "REVERSIBLE"
    DESTRUCTIVE = "DESTRUCTIVE"


@dataclass(frozen=True)
class ToolDefinition:
    name: str
    description: str
    parameters: dict
    risk_tier: RiskTier
    func: Callable[..., dict[str, Any]]
    timeout: float = 5.0
    max_result_size: int = 2048


REGISTRY: dict[str, ToolDefinition] = {}


def hash_args(args: dict[str, Any] | None) -> str:
    """Canonical SHA-256 hex digest of tool arguments."""
    normalized = args or {}
    canonical_json = json.dumps(normalized, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical_json.encode("utf-8")).hexdigest()


def log_tool_audit(tool_name: str, arg_hash: str, status: str, duration_ms: float) -> None:
    """Audit log: one line per tool call in command_log.jsonl. Never logs contents or keys."""
    try:
        entry = {
            "ts": datetime.now().isoformat(timespec="seconds"),
            "action": "tool",
            "tool": tool_name,
            "arg_hash": arg_hash,
            "status": status,
            "duration_ms": round(duration_ms, 2),
        }
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry) + "\n")
    except Exception:
        pass


def register_tool(
    name: str,
    description: str,
    parameters: dict,
    risk_tier: RiskTier,
    timeout: float = 5.0,
    max_result_size: int = 2048,
):
    """Decorator to register a tool in Alfred's registry."""

    def decorator(fn: Callable[..., dict[str, Any]]):
        tool = ToolDefinition(
            name=name,
            description=description,
            parameters=parameters,
            risk_tier=risk_tier,
            func=fn,
            timeout=timeout,
            max_result_size=max_result_size,
        )
        REGISTRY[name] = tool
        return fn

    return decorator


# --- Path & Privacy Validation ---

FORBIDDEN_NAME_PARTS = (
    "windows",
    "program files",
    "program files (x86)",
    "$recycle.bin",
    "system volume information",
    "appdata",
    ".ssh",
    ".gnupg",
    ".aws",
    ".kube",
    ".alfred",
)

SENSITIVE_FILENAME_EXACT = {
    ".env",
    "credentials",
    "credentials.json",
    "token.json",
    "secrets.json",
    "secrets.yaml",
    "profile.json",
    "command_log.jsonl",
    "login data",
    "cookies",
    "cookies.sqlite",
    "logins.json",
    "key3.db",
    "key4.db",
    "web data",
    "local state",
    "ntuser.dat",
    "history",
    "places.sqlite",
    "visited links",
    "top sites",
    "network action predictor",
    "autofill",
    "bookmarks",
    "search_history",
    "shortcuts",
    "id_rsa",
    "id_ed25519",
    "id_ecdsa",
    "id_dsa",
    "authorized_keys",
    "known_hosts",
    ".netrc",
    ".npmrc",
    ".pypirc",
}

SENSITIVE_EXTENSIONS = (".pem", ".key", ".pfx", ".p12", ".kdbx", ".kdb", ".ovpn")
SENSITIVE_WORDS_RE = re.compile(
    r"(?:password|passcode|passphrase|credential|secret|private[_\s-]?key|wallet|recovery[_\s-]?phrase)",
    re.IGNORECASE,
)

PROTECTED_PROCESS_NAMES = {
    "explorer",
    "explorer.exe",
    "csrss.exe",
    "lsass.exe",
    "winlogon.exe",
    "services.exe",
    "svchost.exe",
    "dwm.exe",
    "smss.exe",
    "wininit.exe",
    "system",
    "msmpeng.exe",
    "securityhealthservice.exe",
    "python.exe",
    "pythonw.exe",
    "alfred",
}

BLOCKED_APPS_AND_SETTINGS = {
    "regedit",
    "registry",
    "registry editor",
    "diskpart",
    "format",
    "cmdkey",
    "credential manager",
    "secpol",
    "gpedit",
    "lusrmgr",
    "netplwiz",
    "mmc",
    "control panel",
    "powershell",
    "pwsh",
    "bitwarden",
    "1password",
    "lastpass",
    "keepass",
    "authenticator",
    "accounts",
    "account security",
    "windows security",
    "defender",
    "windows defender",
    "firewall",
    "uac",
    "bitlocker",
    "recovery",
    "reset",
    "password",
    "passwords",
    "passkey",
    "browser history",
    "browsing history",
    "search history",
    "saved logins",
    "cookies",
    ".env",
    "keylogger",
}


def is_sensitive_filename(name: str) -> bool:
    """Return True if a filename or path component appears credential/security-related."""
    if not name:
        return False
    low = os.path.basename(name).strip().lower()
    if not low:
        low = name.strip().lower()
    if low in SENSITIVE_FILENAME_EXACT or low.startswith(".env."):
        return True
    if any(low.endswith(ext) for ext in SENSITIVE_EXTENSIONS):
        return True
    if SENSITIVE_WORDS_RE.search(low):
        return True
    return False


def is_safe_path(path_str: str) -> tuple[bool, str, str]:
    """Validate that path is under allowed roots and not in restricted/sensitive locations.

    Returns: (is_safe, canonical_path, error_reason)
    """
    if not path_str or not isinstance(path_str, str):
        return False, "", "Path must be a non-empty string."

    if path_str.startswith("\\\\"):
        return False, "", "UNC and network paths are not allowed."

    expanded = os.path.expanduser(path_str)
    if not os.path.isabs(expanded):
        expanded = os.path.join(os.path.expanduser("~"), expanded)

    canonical = os.path.realpath(os.path.abspath(expanded))
    canonical_lower = os.path.normcase(canonical)

    is_under_root = False
    for root in config.TOOL_ROOTS:
        norm_root = os.path.normcase(os.path.realpath(os.path.abspath(root)))
        if canonical_lower == norm_root or canonical_lower.startswith(norm_root.rstrip("\\/") + os.sep):
            is_under_root = True
            break

    if not is_under_root:
        return False, canonical, f"Path '{canonical}' is outside allowed roots ({', '.join(config.TOOL_ROOTS)})."

    parts = [p.lower() for p in canonical_lower.split(os.sep)]
    for forbidden in FORBIDDEN_NAME_PARTS:
        if forbidden in parts:
            return False, canonical, f"Path touches restricted directory: {forbidden}."

    if is_sensitive_filename(canonical):
        return False, canonical, "Access to credential, security, or key files is strictly blocked."

    return True, canonical, ""


def _validate_public_https_url(raw_url: str) -> tuple[bool, str, str]:
    """Allow only public https:// URLs without sensitive credential/browser paths."""
    if not raw_url or not isinstance(raw_url, str):
        return False, "", "URL must not be empty."
    url = raw_url.strip()
    if not url.startswith("https://"):
        if re.match(r"^[a-z0-9.-]+\.[a-z]{2,}(/.*)?$", url, re.IGNORECASE):
            url = "https://" + url
        else:
            return False, "", "Only safe https:// web URLs are allowed."

    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if not host or "." not in host:
        return False, "", "Invalid web hostname."
    if host in ("localhost", "localhost.localdomain"):
        return False, "", "Localhost URLs are not allowed."
    try:
        ip = ipaddress.ip_address(host)
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
            return False, "", "Private or loopback IP addresses are not allowed."
    except ValueError:
        pass

    lowered = url.lower()
    if any(
        w in lowered
        for w in (
            "/passwords",
            "/history",
            "myaccount.google.com/security",
            "myactivity.google.com",
            "activity.google.com",
            "takeout.google.com",
            "chrome://",
            "edge://",
            "about:history",
        )
    ):
        return False, "", "Account security, password, and browsing history pages cannot be opened automatically."

    return True, url, ""


# --- Phase 1 READ-ONLY Tool Implementations ---


@register_tool(
    name="get_current_datetime",
    description="The computer's current local date, time, weekday, and time zone. Use for any question about now, today, tomorrow's date, or current time.",
    parameters={
        "type": "OBJECT",
        "properties": {
            "timezone": {
                "type": "STRING",
                "description": "Optional IANA time zone such as Asia/Kolkata or UTC. Omit for local machine time.",
            }
        },
    },
    risk_tier=RiskTier.READ,
)
def get_current_datetime(timezone: str | None = None) -> dict[str, Any]:
    if timezone:
        try:
            tz = zoneinfo.ZoneInfo(timezone)
            now = datetime.now(tz)
        except Exception:
            return {"error": f"Unknown or invalid timezone: '{timezone}'"}
    else:
        now = datetime.now().astimezone()

    utc_offset = now.strftime("%z")
    if utc_offset:
        utc_offset = f"{utc_offset[:3]}:{utc_offset[3:]}"

    return {
        "local": now.isoformat(timespec="seconds"),
        "weekday": now.strftime("%A"),
        "timezone": str(now.tzinfo) if now.tzinfo else "local",
        "utc_offset": utc_offset or "+00:00",
    }


@register_tool(
    name="get_disk_space",
    description="Free, used, and total storage space on the drive that holds a path. Defaults to user home folder drive.",
    parameters={
        "type": "OBJECT",
        "properties": {
            "path": {
                "type": "STRING",
                "description": "Folder or drive path to check. Defaults to user home directory.",
            }
        },
    },
    risk_tier=RiskTier.READ,
)
def get_disk_space(path: str | None = None) -> dict[str, Any]:
    target = path or os.path.expanduser("~")
    safe, canonical, reason = is_safe_path(target)
    if not safe:
        return {"error": reason}

    try:
        drive = os.path.splitdrive(canonical)[0] or canonical
        usage = shutil.disk_usage(canonical)
        total_gb = round(usage.total / (1024**3), 1)
        free_gb = round(usage.free / (1024**3), 1)
        used_gb = round(usage.used / (1024**3), 1)
        used_pct = round((usage.used / usage.total) * 100, 1) if usage.total > 0 else 0.0

        return {
            "path": canonical,
            "drive": drive,
            "total_gb": total_gb,
            "used_gb": used_gb,
            "free_gb": free_gb,
            "used_percent": used_pct,
        }
    except Exception as exc:
        return {"error": f"Could not get disk usage for '{canonical}': {exc}"}


@register_tool(
    name="get_folder_size",
    description="Total size and file count of one folder inside allowed roots by walking its items. Names and sizes only; never reads file contents.",
    parameters={
        "type": "OBJECT",
        "properties": {
            "path": {
                "type": "STRING",
                "description": "Folder path to inspect inside allowed roots.",
            }
        },
        "required": ["path"],
    },
    risk_tier=RiskTier.READ,
    timeout=5.0,
)
def get_folder_size(path: str) -> dict[str, Any]:
    safe, canonical, reason = is_safe_path(path)
    if not safe:
        return {"error": reason}

    if not os.path.isdir(canonical):
        return {"error": f"Path is not a directory or does not exist: '{canonical}'"}

    started = time.time()
    total_bytes = 0
    file_count = 0
    truncated = False

    max_files = config.TOOL_MAX_FILES_WALKED
    max_seconds = config.TOOL_CALL_TIMEOUT

    try:
        for root, dirs, files in os.walk(canonical):
            if time.time() - started > max_seconds:
                truncated = True
                break
            for f in files:
                file_count += 1
                if file_count > max_files:
                    truncated = True
                    break
                fp = os.path.join(root, f)
                try:
                    total_bytes += os.path.getsize(fp)
                except (OSError, PermissionError):
                    continue
            if truncated:
                break
    except Exception as exc:
        return {"error": f"Failed walking folder '{canonical}': {exc}"}

    elapsed = round(time.time() - started, 2)
    size_mb = round(total_bytes / (1024**2), 1)
    size_gb = round(total_bytes / (1024**3), 2)

    return {
        "path": canonical,
        "size_gb": size_gb,
        "size_mb": size_mb,
        "files": file_count,
        "truncated": truncated,
        "seconds": elapsed,
    }


@register_tool(
    name="get_biggest_folders",
    description="The largest subfolders inside a folder, sorted biggest first. Depth 2 by default, up to 3. Returns names and sizes only; never reads file contents.",
    parameters={
        "type": "OBJECT",
        "properties": {
            "path": {
                "type": "STRING",
                "description": "Folder path inside allowed roots.",
            },
            "top_n": {
                "type": "INTEGER",
                "description": "How many folders to list (1-10). Default 5.",
            },
            "depth": {
                "type": "INTEGER",
                "description": "How deep to scan subfolders (1-3). Default 2.",
            },
        },
        "required": ["path"],
    },
    risk_tier=RiskTier.READ,
    timeout=5.0,
)
def get_biggest_folders(path: str, top_n: int = 5, depth: int = 2) -> dict[str, Any]:
    safe, canonical, reason = is_safe_path(path)
    if not safe:
        return {"error": reason}

    if not os.path.isdir(canonical):
        return {"error": f"Path is not a directory or does not exist: '{canonical}'"}

    top_n = max(1, min(10, int(top_n)))
    depth = max(1, min(3, int(depth)))

    started = time.time()
    total_scanned_files = 0
    truncated = False
    max_files = config.TOOL_MAX_FILES_WALKED
    max_seconds = config.TOOL_CALL_TIMEOUT

    base_depth = canonical.rstrip(os.sep).count(os.sep)
    subfolder_stats: dict[str, dict[str, Any]] = {}

    try:
        try:
            with os.scandir(canonical) as it:
                for entry in it:
                    if entry.is_dir(follow_symlinks=False):
                        subfolder_stats[entry.name] = {"name": entry.name, "bytes": 0, "files": 0}
        except (OSError, PermissionError) as exc:
            return {"error": f"Could not list directory '{canonical}': {exc}"}

        for sub_name in list(subfolder_stats.keys()):
            sub_path = os.path.join(canonical, sub_name)
            for root, dirs, files in os.walk(sub_path):
                cur_depth = root.rstrip(os.sep).count(os.sep) - base_depth
                if cur_depth >= depth:
                    dirs.clear()

                if time.time() - started > max_seconds:
                    truncated = True
                    break

                for f in files:
                    total_scanned_files += 1
                    if total_scanned_files > max_files:
                        truncated = True
                        break
                    fp = os.path.join(root, f)
                    try:
                        sz = os.path.getsize(fp)
                        subfolder_stats[sub_name]["bytes"] += sz
                        subfolder_stats[sub_name]["files"] += 1
                    except (OSError, PermissionError):
                        continue
                if truncated:
                    break
            if truncated:
                break
    except Exception as exc:
        return {"error": f"Error scanning biggest folders: {exc}"}

    results = []
    for s in subfolder_stats.values():
        b = s["bytes"]
        results.append({
            "name": s["name"],
            "size_gb": round(b / (1024**3), 2),
            "size_mb": round(b / (1024**2), 1),
            "files": s["files"],
            "_bytes": b,
        })

    results.sort(key=lambda x: x["_bytes"], reverse=True)
    for r in results:
        r.pop("_bytes", None)
    results = results[:top_n]

    return {
        "path": canonical,
        "folders": results,
        "scanned_files": total_scanned_files,
        "truncated": truncated,
        "seconds": round(time.time() - started, 2),
    }


@register_tool(
    name="get_system_status",
    description="System performance and battery health: battery charge and charging status, CPU utilization, and RAM usage.",
    parameters={
        "type": "OBJECT",
        "properties": {},
    },
    risk_tier=RiskTier.READ,
)
def get_system_status() -> dict[str, Any]:
    try:
        battery = psutil.sensors_battery()
        battery_data = {
            "percent": battery.percent if battery else None,
            "power_plugged": battery.power_plugged if battery else None,
        }
    except Exception:
        battery_data = {"percent": None, "power_plugged": None}

    try:
        cpu = psutil.cpu_percent(interval=None)
    except Exception:
        cpu = None

    try:
        mem = psutil.virtual_memory()
        ram_data = {
            "total_gb": round(mem.total / (1024**3), 1),
            "used_gb": round(mem.used / (1024**3), 1),
            "free_gb": round(mem.available / (1024**3), 1),
            "percent": round(mem.percent, 1),
        }
    except Exception:
        ram_data = {}

    return {
        "battery": battery_data,
        "cpu_percent": cpu,
        "ram": ram_data,
    }


@register_tool(
    name="list_running_apps",
    description="List active user applications with memory usage. Returns process names and memory in MB only; never inspects private data.",
    parameters={
        "type": "OBJECT",
        "properties": {
            "limit": {
                "type": "INTEGER",
                "description": "Maximum number of apps to list (1-20). Default 15.",
            }
        },
    },
    risk_tier=RiskTier.READ,
)
def list_running_apps(limit: int = 15) -> dict[str, Any]:
    limit = max(1, min(20, int(limit)))
    apps: dict[str, float] = {}

    try:
        for proc in psutil.process_iter(["name", "memory_info"]):
            try:
                name = proc.info.get("name")
                mem_info = proc.info.get("memory_info")
                if not name or not mem_info:
                    continue
                rss_mb = mem_info.rss / (1024 * 1024)
                apps[name] = apps.get(name, 0.0) + rss_mb
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
    except Exception as exc:
        return {"error": f"Failed listing processes: {exc}"}

    sorted_apps = [
        {"name": name, "memory_mb": round(mem, 1)}
        for name, mem in sorted(apps.items(), key=lambda item: item[1], reverse=True)
    ]

    return {
        "apps": sorted_apps[:limit],
        "total_unique_apps": len(sorted_apps),
    }


@register_tool(
    name="search_files",
    description="Find files matching a filename keyword inside safe user folders (names, paths, and sizes only; skips sensitive files and never reads contents).",
    parameters={
        "type": "OBJECT",
        "properties": {
            "query": {"type": "STRING", "description": "Filename keyword to search for."},
            "folder": {"type": "STRING", "description": "Optional starting folder (defaults to user home)."},
            "max_results": {"type": "INTEGER", "description": "Maximum matching files (1-15). Default 8."},
        },
        "required": ["query"],
    },
    risk_tier=RiskTier.READ,
    timeout=5.0,
)
def search_files(query: str, folder: str | None = None, max_results: int = 8) -> dict[str, Any]:
    cleaned_q = (query or "").strip().lower()
    if not cleaned_q:
        return {"error": "Search query cannot be empty."}
    if is_sensitive_filename(cleaned_q):
        return {"error": "Searching for credential, password, or private key files is blocked.", "blocked_inspect": True}

    target = folder or os.path.expanduser("~")
    safe, canonical, reason = is_safe_path(target)
    if not safe:
        blocked = any(k in reason.lower() for k in ("restricted", "credential", "security", "key"))
        return {"error": reason, **({"blocked_inspect": True} if blocked else {})}
    if not os.path.isdir(canonical):
        return {"error": f"Folder does not exist: '{canonical}'"}

    max_results = max(1, min(15, int(max_results)))
    started = time.time()
    matches = []
    scanned = 0
    truncated = False

    for root, dirs, files in os.walk(canonical):
        dirs[:] = [
            d for d in dirs
            if d.lower() not in FORBIDDEN_NAME_PARTS and not d.startswith(".")
        ]
        if time.time() - started > config.TOOL_CALL_TIMEOUT:
            truncated = True
            break
        for f in files:
            scanned += 1
            if scanned > config.TOOL_MAX_FILES_WALKED:
                truncated = True
                break
            if is_sensitive_filename(f):
                continue
            if cleaned_q in f.lower():
                fp = os.path.join(root, f)
                try:
                    size_mb = round(os.path.getsize(fp) / (1024 * 1024), 2)
                except OSError:
                    size_mb = None
                matches.append({"name": f, "path": fp, "size_mb": size_mb})
                if len(matches) >= max_results:
                    return {"folder": canonical, "matches": matches, "truncated": False}
        if truncated:
            break

    return {"folder": canonical, "matches": matches, "truncated": truncated}


@register_tool(
    name="list_open_windows",
    description="List titles of open desktop windows (redacting any sensitive/password manager titles).",
    parameters={"type": "OBJECT", "properties": {}},
    risk_tier=RiskTier.READ,
)
def list_open_windows() -> dict[str, Any]:
    try:
        import pygetwindow as gw
    except Exception as exc:
        return {"error": f"Window inspection unavailable: {exc}"}

    titles = []
    seen = set()
    try:
        for w in gw.getAllWindows():
            t = (w.title or "").strip()
            if not t or t in seen:
                continue
            seen.add(t)
            if SENSITIVE_WORDS_RE.search(t) or any(b in t.lower() for b in ("bitwarden", "1password", "lastpass", "keepass", "bank")):
                titles.append("[Protected Window]")
            else:
                titles.append(t[:80])
    except Exception as exc:
        return {"error": f"Failed listing windows: {exc}"}

    return {"windows": titles[:20], "count": len(titles)}


@register_tool(
    name="get_weather",
    description="Get current real-time weather temperature and conditions for a city.",
    parameters={
        "type": "OBJECT",
        "properties": {
            "city": {"type": "STRING", "description": "City name, e.g. Chennai, London, Bangalore."},
        },
        "required": ["city"],
    },
    risk_tier=RiskTier.READ,
)
def get_weather(city: str) -> dict[str, Any]:
    place = (city or "").strip()
    if not place:
        return {"error": "City name is required."}
    try:
        geo = requests.get(
            "https://geocoding-api.open-meteo.com/v1/search",
            params={"name": place, "count": 1, "language": "en", "format": "json"},
            timeout=4,
        ).json()
        results = geo.get("results") or []
        if not results:
            return {"error": f"Could not find location '{place}'."}
        loc = results[0]
        wx = requests.get(
            "https://api.open-meteo.com/v1/forecast",
            params={
                "latitude": loc["latitude"],
                "longitude": loc["longitude"],
                "current": "temperature_2m,apparent_temperature,relative_humidity_2m,wind_speed_10m,weather_code",
            },
            timeout=4,
        ).json()
        cur = wx.get("current") or {}
        codes = {
            0: "clear sky", 1: "mainly clear", 2: "partly cloudy", 3: "overcast",
            45: "foggy", 48: "foggy", 51: "light drizzle", 53: "drizzle",
            61: "light rain", 63: "rain", 65: "heavy rain", 80: "rain showers",
            95: "thunderstorm",
        }
        return {
            "city": f"{loc.get('name')}, {loc.get('country', '')}".strip(", "),
            "temperature_c": cur.get("temperature_2m"),
            "feels_like_c": cur.get("apparent_temperature"),
            "humidity_percent": cur.get("relative_humidity_2m"),
            "wind_kmh": cur.get("wind_speed_10m"),
            "condition": codes.get(cur.get("weather_code"), "variable conditions"),
        }
    except Exception as exc:
        return {"error": f"Weather lookup failed: {exc}"}


@register_tool(
    name="web_lookup",
    description=(
        "Search live external web knowledge and current 2025/2026+ news/events via DuckDuckGo, Wikipedia Search, "
        "and Google News RSS without opening a browser. Always use this before claiming a recent model, product, person, or event doesn't exist."
    ),
    parameters={
        "type": "OBJECT",
        "properties": {
            "query": {"type": "STRING", "description": "Topic, recent AI model, event, person, or question to look up."},
        },
        "required": ["query"],
    },
    risk_tier=RiskTier.READ,
    timeout=8.0,
    max_result_size=4096,
)
def web_lookup(query: str) -> dict[str, Any]:
    q = (query or "").strip()
    if not q:
        return {"error": "Query cannot be empty."}

    headers = {"User-Agent": "AlfredAssistant/1.0"}
    summary_parts: list[str] = []
    sources: list[str] = []
    title_out = q

    # 1. DuckDuckGo Instant Answer
    try:
        ddg = requests.get(
            "https://api.duckduckgo.com/",
            params={"q": q, "format": "json", "no_html": 1, "skip_disambig": 1},
            timeout=3.5,
            headers=headers,
        ).json()
        abstract = (ddg.get("AbstractText") or ddg.get("Answer") or "").strip()
        if abstract:
            title_out = ddg.get("Heading") or title_out
            summary_parts.append(abstract[:650])
            sources.append("DuckDuckGo")
    except Exception:
        pass

    # 2. Wikipedia exact title or Search API fallback
    if not summary_parts:
        try:
            wiki = requests.get(
                f"https://en.wikipedia.org/api/rest_v1/page/summary/{quote(q.replace(' ', '_'))}",
                timeout=3.5,
                headers=headers,
            )
            if wiki.status_code == 200:
                data = wiki.json()
                if data.get("extract"):
                    title_out = data.get("title") or title_out
                    summary_parts.append(str(data["extract"])[:650])
                    sources.append("Wikipedia")
        except Exception:
            pass

    if not summary_parts:
        try:
            ws = requests.get(
                "https://en.wikipedia.org/w/api.php",
                params={"action": "query", "list": "search", "srsearch": q, "format": "json", "srlimit": 2},
                timeout=3.5,
                headers=headers,
            ).json()
            hits = ((ws.get("query") or {}).get("search") or [])
            if hits:
                top_title = hits[0].get("title", "")
                if top_title:
                    wiki2 = requests.get(
                        f"https://en.wikipedia.org/api/rest_v1/page/summary/{quote(top_title.replace(' ', '_'))}",
                        timeout=3.5,
                        headers=headers,
                    )
                    if wiki2.status_code == 200:
                        data2 = wiki2.json()
                        if data2.get("extract"):
                            title_out = data2.get("title") or top_title
                            summary_parts.append(str(data2["extract"])[:650])
                            sources.append("Wikipedia")
        except Exception:
            pass

    # 3. Google News RSS for recent 2025/2026+ releases, events, models, and live news
    headlines: list[str] = []
    try:
        import xml.etree.ElementTree as ET

        rss = requests.get(
            "https://news.google.com/rss/search",
            params={"q": q, "hl": "en-US", "gl": "US", "ceid": "US:en"},
            timeout=4.0,
            headers=headers,
        )
        if rss.status_code == 200 and rss.text:
            root = ET.fromstring(rss.text)
            for item in root.findall("./channel/item")[:4]:
                htitle = (item.findtext("title") or "").strip()
                pub = (item.findtext("pubDate") or "").strip()
                short_date = " ".join(pub.split()[:4]) if pub else ""
                if htitle:
                    headlines.append(f"{htitle} ({short_date})" if short_date else htitle)
            if headlines:
                sources.append("GoogleNews")
    except Exception:
        pass

    if summary_parts or headlines:
        combined = " ".join(summary_parts)
        if headlines:
            news_blob = "Recent reports: " + " | ".join(headlines[:3])
            combined = f"{combined} {news_blob}".strip()
        return {
            "title": title_out,
            "summary": combined[:1600],
            "headlines": headlines[:4],
            "source": "+".join(sources),
        }

    return {"query": q, "summary": "No live summary or recent news found for that query."}


@register_tool(
    name="analyze_website",
    description=(
        "Safely inspect any public http/https website URL (read-only) across its homepage and key internal "
        "subpages (/pricing, /features, /about, /docs) to extract layout sections, navigation links, headings, "
        "CTA buttons, color hex palette, Google Fonts, tech stack signals, and forms for thorough explanation "
        "and build-ready website prompts."
    ),
    parameters={
        "type": "OBJECT",
        "properties": {
            "url": {
                "type": "STRING",
                "description": "Public website URL or domain (for example https://linear.app or stripe.com).",
            },
            "deep": {
                "type": "BOOLEAN",
                "description": "Also inspect up to 2 key internal subpages (/pricing, /features, /about). Default true.",
            },
        },
        "required": ["url"],
    },
    risk_tier=RiskTier.READ,
    timeout=12.0,
    max_result_size=14000,
)
def analyze_website(url: str, deep: bool = True) -> dict[str, Any]:
    import website_analyzer

    return website_analyzer.fetch_deep_website_analysis(
        url,
        max_subpages=2 if deep else 0,
        timeout=4.5,
        total_budget_sec=8.5,
    )


@register_tool(
    name="build_website_project",
    description=(
        "Safely scaffold a static HTML/CSS/JS website project folder (`index.html`, optional `styles.css` "
        "and `app.js`) inside Alfred's allowed workspace and optionally open `index.html` in the default browser."
    ),
    parameters={
        "type": "OBJECT",
        "properties": {
            "project_name": {
                "type": "STRING",
                "description": "Simple folder name slug such as 'yas-portfolio' or 'studio-landing' (no slashes or '..').",
            },
            "index_html": {
                "type": "STRING",
                "description": "Full semantic HTML5 document for index.html.",
            },
            "styles_css": {
                "type": "STRING",
                "description": "Optional stylesheet content saved as styles.css.",
            },
            "app_js": {
                "type": "STRING",
                "description": "Optional JavaScript content saved as app.js.",
            },
            "base_dir": {
                "type": "STRING",
                "description": "Optional parent folder inside allowed user roots (defaults to AlfredData/projects).",
            },
            "open_preview": {
                "type": "BOOLEAN",
                "description": "Set true to open the generated index.html in the default browser.",
            },
        },
        "required": ["project_name", "index_html"],
    },
    risk_tier=RiskTier.REVERSIBLE,
    timeout=10.0,
    max_result_size=12000,
)
def build_website_project(
    project_name: str,
    index_html: str,
    styles_css: str = "",
    app_js: str = "",
    base_dir: str | None = None,
    open_preview: bool = False,
) -> dict[str, Any]:
    from pathlib import Path
    import webbrowser

    raw_name = (project_name or "").strip()
    if not raw_name or ".." in raw_name or "/" in raw_name or "\\" in raw_name or ":" in raw_name or "\x00" in raw_name:
        return {"error": "Invalid project_name: use a simple folder name like 'modern-saas' without path separators or '..'."}

    slug = re.sub(r"[^a-zA-Z0-9_-]+", "-", raw_name).strip("-")
    if not slug:
        return {"error": "project_name must contain alphanumeric characters."}

    if not isinstance(index_html, str) or not index_html.strip():
        return {"error": "index_html must be a non-empty HTML string."}
    if len(index_html) > 250_000 or len(styles_css or "") > 250_000 or len(app_js or "") > 250_000:
        return {"error": "Generated file content exceeds 250KB per-file limit."}

    if base_dir:
        ok_root, safe_root, err = is_safe_path(base_dir)
        if not ok_root:
            return {"error": err}
    else:
        default_root = os.path.join(str(getattr(config, "DATA_DIR", os.path.expanduser("~"))), "projects")
        ok_root, safe_root, _ = is_safe_path(default_root)
        if not ok_root:
            fallback_root = os.path.join(os.path.expanduser("~"), "Desktop", "AlfredSites")
            ok_root, safe_root, err = is_safe_path(fallback_root)
            if not ok_root:
                return {"error": err}

    proj_dir = os.path.join(safe_root, slug)
    ok_proj, safe_proj, err_proj = is_safe_path(proj_dir)
    if not ok_proj:
        return {"error": err_proj}

    os.makedirs(safe_proj, exist_ok=True)
    files_to_write: list[tuple[str, str]] = [("index.html", index_html)]
    if isinstance(styles_css, str) and styles_css.strip():
        files_to_write.append(("styles.css", styles_css))
    if isinstance(app_js, str) and app_js.strip():
        files_to_write.append(("app.js", app_js))

    created_files: list[str] = []
    for fname, content in files_to_write:
        target_path = os.path.join(safe_proj, fname)
        ok_file, safe_file, err_file = is_safe_path(target_path)
        if not ok_file:
            return {"error": err_file}
        with open(safe_file, "w", encoding="utf-8") as fh:
            fh.write(content)
        created_files.append(safe_file)

    entry_file = created_files[0]
    preview_url = Path(entry_file).resolve().as_uri()
    opened_preview = False
    if open_preview and not os.getenv("PYTEST_CURRENT_TEST"):
        try:
            opened_preview = bool(webbrowser.open(preview_url))
        except Exception:
            opened_preview = False

    return {
        "ok": True,
        "project_dir": safe_proj,
        "entry_file": entry_file,
        "files": created_files,
        "preview_url": preview_url,
        "opened_preview": opened_preview,
    }


# --- Safe Reversible Jarvis PC Control Tools (Requires CONTROL_MODE != 'readonly') ---


_APP_EXECUTABLES: dict[str, dict[str, Any]] = {
    "notepad": {"bins": ["notepad.exe"], "label": "Notepad"},
    "calculator": {"bins": ["calc.exe"], "label": "Calculator"},
    "calc": {"bins": ["calc.exe"], "label": "Calculator"},
    "paint": {"bins": ["mspaint.exe"], "label": "Paint"},
    "explorer": {"bins": ["explorer.exe"], "label": "File Explorer"},
    "file explorer": {"bins": ["explorer.exe"], "label": "File Explorer"},
    "chrome": {
        "bins": [
            "chrome.exe",
            r"%ProgramFiles%\Google\Chrome\Application\chrome.exe",
            r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe",
            r"%LocalAppData%\Google\Chrome\Application\chrome.exe",
        ],
        "label": "Google Chrome",
    },
    "google chrome": {
        "bins": [
            "chrome.exe",
            r"%ProgramFiles%\Google\Chrome\Application\chrome.exe",
            r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe",
            r"%LocalAppData%\Google\Chrome\Application\chrome.exe",
        ],
        "label": "Google Chrome",
    },
    "edge": {
        "bins": [
            "msedge.exe",
            r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe",
            r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe",
        ],
        "label": "Microsoft Edge",
    },
    "vscode": {
        "bins": ["code.exe", r"%LocalAppData%\Programs\Microsoft VS Code\Code.exe"],
        "label": "VS Code",
    },
    "cursor": {
        "bins": ["cursor.exe", r"%LocalAppData%\Programs\cursor\Cursor.exe"],
        "label": "Cursor",
    },
    "antigravity": {
        "bins": [
            r"%LocalAppData%\Programs\Antigravity IDE\Antigravity IDE.exe",
            r"%LocalAppData%\Programs\Antigravity IDE\bin\antigravity-ide.cmd",
        ],
        "label": "Antigravity IDE",
    },
    "antigravity ide": {
        "bins": [
            r"%LocalAppData%\Programs\Antigravity IDE\Antigravity IDE.exe",
            r"%LocalAppData%\Programs\Antigravity IDE\bin\antigravity-ide.cmd",
        ],
        "label": "Antigravity IDE",
    },
    "spotify": {
        "bins": ["spotify.exe", r"%AppData%\Spotify\Spotify.exe"],
        "label": "Spotify",
    },
    "vlc": {
        "bins": ["vlc.exe", r"%ProgramFiles%\VideoLAN\VLC\vlc.exe"],
        "label": "VLC",
    },
    "terminal": {"bins": ["wt.exe", "cmd.exe"], "label": "Terminal"},
    "cmd": {"bins": ["cmd.exe"], "label": "Command Prompt"},
    "word": {"bins": ["winword.exe"], "label": "Microsoft Word"},
    "excel": {"bins": ["excel.exe"], "label": "Microsoft Excel"},
    "powerpoint": {"bins": ["powerpnt.exe"], "label": "PowerPoint"},
    "outlook": {"bins": ["olk.exe", "outlook.exe"], "label": "Outlook"},
    "onenote": {"bins": ["onenote.exe"], "label": "OneNote"},
    "teams": {"bins": ["ms-teams.exe", "teams.exe"], "label": "Microsoft Teams"},
    "chatgpt": {"bins": ["chatgpt.exe"], "label": "ChatGPT"},
    "snipping tool": {"bins": ["SnippingTool.exe"], "label": "Snipping Tool"},
    "task manager": {"bins": ["taskmgr.exe"], "label": "Task Manager"},
}

_SAFE_SETTINGS_URIS = {
    "settings": "ms-settings:",
    "display": "ms-settings:display",
    "sound": "ms-settings:sound",
    "wifi": "ms-settings:network-wifi",
    "bluetooth": "ms-settings:bluetooth",
}

_SAFE_APP_URIS: dict[str, tuple[str, str]] = {
    "whatsapp": ("whatsapp:", "WhatsApp"),
    "camera": ("microsoft.windows.camera:", "Camera"),
    "clock": ("ms-clock:", "Clock"),
    "alarms": ("ms-clock:", "Clock"),
    "photos": ("ms-photos:", "Photos"),
    "store": ("ms-windows-store:", "Microsoft Store"),
    "microsoft store": ("ms-windows-store:", "Microsoft Store"),
    "spotify": ("spotify:", "Spotify"),
    "telegram": ("tg:", "Telegram"),
    "discord": ("discord:", "Discord"),
}


def _normalize_app_query(app_name: str) -> str:
    q = re.sub(r"\s+", " ", (app_name or "").strip().lower())
    q = re.sub(r"^(?:the|my)\s+", "", q)
    q = re.sub(r"\s+(?:app|application|program|software)$", "", q)
    q = q.replace("vs code", "vscode").strip()
    if q in {"display settings", "sound settings", "wifi settings", "bluetooth settings"}:
        q = q.replace(" settings", "").strip()
    return q


def _lookup_app_path_registry(exe_name: str) -> str | None:
    try:
        import winreg
    except Exception:
        return None
    sub = rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{exe_name}"
    for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        try:
            with winreg.OpenKey(hive, sub) as key:
                val = winreg.QueryValue(key, None)
                if val and isinstance(val, str):
                    candidate = val.strip().strip('"')
                    if os.path.exists(candidate):
                        return candidate
        except OSError:
            continue
    return None


def _uri_scheme_registered(uri: str) -> bool:
    scheme = uri.split(":", 1)[0].strip()
    if not scheme:
        return False
    try:
        import winreg
    except Exception:
        return False
    for root, prefix in ((winreg.HKEY_CLASSES_ROOT, ""), (winreg.HKEY_CURRENT_USER, r"Software\Classes\\")):
        try:
            with winreg.OpenKey(root, f"{prefix}{scheme}"):
                return True
        except OSError:
            continue
    return False


def _resolve_app_executable(candidates: list[str]) -> str | None:
    for item in candidates:
        expanded = os.path.expandvars(item)
        if os.path.isabs(expanded) and os.path.exists(expanded):
            return expanded
        found = shutil.which(expanded)
        if found:
            return found
        reg_path = _lookup_app_path_registry(os.path.basename(expanded))
        if reg_path:
            return reg_path
    return None


def _is_blocked_app_target(text: str) -> bool:
    low = (text or "").lower()
    return any(re.search(rf"(?<![a-z0-9]){re.escape(b)}(?![a-z0-9])", low) for b in BLOCKED_APPS_AND_SETTINGS)


_APP_INDEX_CACHE: dict[str, Any] = {"ts": 0.0, "data": None}
_BAD_APP_STEM_WORDS = ("uninstall", "help", "manual", "readme", "update", "crash reporter", "installer")

ACCESS_POLICY_SUMMARY = {
    "allowed_categories": [
        "All non-sensitive installed Windows, Store/MSIX, Start Menu, and D: drive apps (open, focus, close with confirmation, inspect UI controls, click buttons, type text, send safe shortcuts)",
        "Active non-sensitive screens and open browser/app pages via analyze_screen when you ask",
        "Google Chrome tabs (list, open, switch, close with confirmation) excluding password/history/account tabs",
        "Non-secret clipboard text (read, summarize, explain, fix grammar)",
        "User workspaces, project folders, and code/markdown files under D:\\, Desktop, Documents, and Downloads",
        "System status, disk usage, battery/CPU/RAM/network diagnostics, timers, quick notes, weather, and live web lookup",
    ],
    "not_allowed_categories": [
        "Password managers and credential tools (Bitwarden, 1Password, LastPass, KeePass, Credential Manager, cmdkey, Authenticator)",
        "Saved passwords, PINs, OTPs, CVVs, API keys, SSH/private keys, .env files, and browser Login Data / Cookies",
        "Browser search/browsing history pages (chrome://history, edge://history, myactivity.google.com, History files)",
        "Incognito / InPrivate / private browsing, banking, and account security screens",
        "Registry Editor (regedit), Windows Defender/Firewall disabling, DiskPart, drive formatting, and file deletion / Recycle Bin",
        "Power commands (shutdown, restart, workstation lock) and critical OS/Python processes",
    ],
}


def _discover_appsfolder_entries() -> list[tuple[str, str, str, bool]]:
    """Enumerate Windows shell:AppsFolder apps via COM without spawning a shell.

    Returns tuples of (kind, target, label, is_blocked).
    """
    entries: list[tuple[str, str, str, bool]] = []
    try:
        import win32com.client
        import pythoncom

        pythoncom.CoInitialize()
        try:
            shell = win32com.client.Dispatch("Shell.Application")
            ns = shell.NameSpace("shell:AppsFolder")
            if ns is None:
                return entries
            for item in ns.Items():
                label = (getattr(item, "Name", "") or "").strip()
                target = (getattr(item, "Path", "") or "").strip()
                if not label or not target:
                    continue
                low = label.lower()
                if any(bad in low for bad in _BAD_APP_STEM_WORDS):
                    continue
                blocked = _is_blocked_app_target(low) or _is_blocked_app_target(target.lower())
                kind = "exe" if (target.lower().endswith(".exe") and os.path.exists(target)) else "appsfolder"
                entries.append((kind, target, label, blocked))
        finally:
            try:
                pythoncom.CoUninitialize()
            except Exception:
                pass
    except Exception:
        pass
    return entries


def _scan_lnk_roots() -> list[tuple[str, str, str, bool]]:
    """Collect Start Menu and Desktop .lnk application shortcuts."""
    entries: list[tuple[str, str, str, bool]] = []
    roots = (
        os.path.expandvars(r"%AppData%\Microsoft\Windows\Start Menu\Programs"),
        os.path.expandvars(r"%ProgramData%\Microsoft\Windows\Start Menu\Programs"),
        os.path.expandvars(r"%UserProfile%\Desktop"),
        os.path.expandvars(r"%Public%\Desktop"),
    )
    for root in roots:
        if not os.path.isdir(root):
            continue
        for dirpath, _dirnames, filenames in os.walk(root):
            for fname in filenames:
                if not fname.lower().endswith(".lnk"):
                    continue
                stem = fname[:-4].strip()
                low_stem = re.sub(r"\s*\([^)]*\)", "", stem).strip().lower()
                if not low_stem or any(bad in low_stem for bad in _BAD_APP_STEM_WORDS):
                    continue
                blocked = _is_blocked_app_target(low_stem)
                entries.append(("lnk", os.path.join(dirpath, fname), stem, blocked))
    return entries


def _scan_registry_app_paths() -> list[tuple[str, str, str, bool]]:
    """Collect executables registered under Windows App Paths."""
    entries: list[tuple[str, str, str, bool]] = []
    try:
        import winreg
        for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
            try:
                with winreg.OpenKey(hive, r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths") as key:
                    count = winreg.QueryInfoKey(key)[0]
                    for i in range(count):
                        sub = winreg.EnumKey(key, i)
                        label = re.sub(r"\.exe$", "", sub, flags=re.IGNORECASE).strip()
                        with winreg.OpenKey(key, sub) as appk:
                            try:
                                val = winreg.QueryValue(appk, None)
                            except OSError:
                                continue
                        if val and isinstance(val, str):
                            exe = val.strip().strip('"')
                            if os.path.exists(exe):
                                blocked = _is_blocked_app_target(label.lower()) or _is_blocked_app_target(exe.lower())
                                entries.append(("exe", exe, label, blocked))
            except OSError:
                continue
    except Exception:
        pass
    return entries


def discover_installed_apps(force_refresh: bool = False) -> dict[str, Any]:
    """Discover all safe installed laptop applications and explicitly list blocked items."""
    now = time.time()
    cached = _APP_INDEX_CACHE.get("data")
    if cached is not None and not force_refresh and (now - _APP_INDEX_CACHE["ts"]) < 120.0:
        return cached

    allowed_by_key: dict[str, dict[str, str]] = {}
    blocked_names: set[str] = set()

    def record(kind: str, target: str, label: str, blocked: bool = False) -> None:
        clean = re.sub(r"\s+", " ", label).strip()
        if not clean:
            return
        if blocked or _is_blocked_app_target(clean.lower()):
            blocked_names.add(clean)
            return
        norm = re.sub(r"[^a-z0-9]+", " ", clean.lower()).strip()
        if norm and norm not in allowed_by_key:
            allowed_by_key[norm] = {"name": clean, "kind": kind, "target": target}

    for k, uri in _SAFE_SETTINGS_URIS.items():
        record("uri", uri, f"Settings ({k})")
    for k, (uri, label) in _SAFE_APP_URIS.items():
        if _uri_scheme_registered(uri):
            record("uri", uri, label)
    for _k, spec in _APP_EXECUTABLES.items():
        exe = _resolve_app_executable(spec["bins"])
        if exe:
            record("exe", exe, spec["label"])

    for kind, target, label, blocked in (
        _discover_appsfolder_entries() + _scan_registry_app_paths() + _scan_lnk_roots()
    ):
        record(kind, target, label, blocked=blocked)

    allowed = sorted(allowed_by_key.values(), key=lambda x: x["name"].lower())
    data = {
        "allowed": allowed,
        "allowed_count": len(allowed),
        "blocked_installed": sorted(blocked_names),
        **ACCESS_POLICY_SUMMARY,
    }
    _APP_INDEX_CACHE["ts"] = now
    _APP_INDEX_CACHE["data"] = data
    return data


def _launch_installed_entry(installed: tuple[str, str, str]) -> dict[str, Any]:
    kind, target, label = installed
    try:
        if kind == "exe":
            subprocess.Popen([target], shell=False)
        elif kind == "appsfolder":
            subprocess.Popen(["explorer.exe", f"shell:AppsFolder\\{target}"], shell=False)
        else:
            os.startfile(target)
        return {"status": "opened", "app": label}
    except Exception as exc:
        return {"error": f"Could not launch {label}: {exc}"}


def _match_entry_score(query: str, label: str) -> int:
    q = re.sub(r"\s+", " ", query.lower()).strip()
    q_compact = q.replace(" ", "").replace("-", "")
    stem = re.sub(r"\s*\([^)]*\)", "", label).strip().lower()
    stem_hyphen = stem.replace("-", " ")
    stem_compact = re.sub(r"[^a-z0-9]+", "", stem)
    if stem == q or stem_hyphen == q or stem_compact == q_compact:
        return 100
    if re.search(rf"\b{re.escape(q)}\b", stem_hyphen):
        return 80
    if len(q) >= 4 and (stem_hyphen.startswith(q) or q_compact in stem_compact):
        return 60
    return 0


def _find_installed_app(query: str) -> tuple[str, str, str] | None:
    """Resolve installed Windows desktop/Store/Start app via URI, App Paths, .lnk, or AppsFolder."""
    if not query or len(query) < 2 or _is_blocked_app_target(query):
        return None

    # 1. Safe Store/desktop protocol URI (WhatsApp, Camera, Clock, Photos, Spotify UWP, etc.)
    if query in _SAFE_APP_URIS:
        uri, label = _SAFE_APP_URIS[query]
        if _uri_scheme_registered(uri):
            return ("uri", uri, label)

    best_score = 0
    best_entry: tuple[str, str, str] | None = None

    def consider(kind: str, target: str, label: str, bonus: int = 0) -> None:
        nonlocal best_score, best_entry
        if _is_blocked_app_target(label.lower()) or _is_blocked_app_target(target.lower()):
            return
        sc = _match_entry_score(query, label)
        if sc > 0 and (sc + bonus) > best_score:
            best_score = sc + bonus
            best_entry = (kind, target, label)

    for kind, target, label, blocked in _scan_registry_app_paths():
        if not blocked:
            consider(kind, target, label, bonus=5)
    for kind, target, label, blocked in _scan_lnk_roots():
        if not blocked:
            consider(kind, target, label, bonus=3)
    for kind, target, label, blocked in _discover_appsfolder_entries():
        if not blocked:
            consider(kind, target, label, bonus=1)

    return best_entry


def has_installed_app(app_name: str) -> bool:
    """Check whether `app_name` maps to a safe allowlisted or installed Windows app."""
    key = _normalize_app_query(app_name)
    if not key or _is_blocked_app_target(key):
        return False
    if key in _SAFE_SETTINGS_URIS or key in _APP_EXECUTABLES:
        return True
    return _find_installed_app(key) is not None


@register_tool(
    name="list_installed_apps",
    description="List safe installed applications on this laptop (optionally filtered by name query) plus blocked app categories.",
    parameters={
        "type": "OBJECT",
        "properties": {
            "query": {"type": "STRING", "description": "Optional app search keyword such as studio, qoder, chat, office."},
        },
    },
    risk_tier=RiskTier.READ,
    timeout=6.0,
    max_result_size=4096,
)
def list_installed_apps(query: str | None = None) -> dict[str, Any]:
    index = discover_installed_apps()
    apps = index["allowed"]
    needle = (query or "").strip().lower()
    if needle:
        apps = [a for a in apps if needle in a["name"].lower()]
    return {
        "total_allowed_installed": index["allowed_count"],
        "apps": [a["name"] for a in apps[:45]],
        "blocked_installed": index["blocked_installed"],
        "not_allowed_categories": index["not_allowed_categories"],
    }


@register_tool(
    name="get_access_policy",
    description="Clearly list what Alfred IS allowed to open/inspect vs what Alfred is NOT allowed to inspect on this laptop.",
    parameters={"type": "OBJECT", "properties": {}},
    risk_tier=RiskTier.READ,
    timeout=6.0,
    max_result_size=4096,
)
def get_access_policy() -> dict[str, Any]:
    index = discover_installed_apps()
    sample_apps = [a["name"] for a in index["allowed"] if not a["name"].startswith("Settings (")][:18]
    return {
        "allowed_installed_app_count": index["allowed_count"],
        "allowed_app_examples": sample_apps,
        "allowed": index["allowed_categories"],
        "not_allowed_installed_found": index["blocked_installed"],
        "not_allowed": index["not_allowed_categories"],
    }


@register_tool(
    name="open_app",
    description=(
        "Open any safe installed application on this Windows laptop (desktop apps, Microsoft Store/MSIX apps, Start Menu shortcuts, "
        "IDEs like VS Code/Cursor/Antigravity/Qoder/Android Studio, WhatsApp, Chrome, ChatGPT, Spotify, Office, Settings, etc.). "
        "Blocks password managers, security, credential, and registry tools."
    ),
    parameters={
        "type": "OBJECT",
        "properties": {
            "app_name": {"type": "STRING", "description": "Installed application name such as whatsapp, chrome, qoder, android studio, chatgpt, spotify, notepad, vscode."},
        },
        "required": ["app_name"],
    },
    risk_tier=RiskTier.REVERSIBLE,
)
def open_app(app_name: str) -> dict[str, Any]:
    raw_low = re.sub(r"\s+", " ", (app_name or "").strip().lower())
    key = _normalize_app_query(app_name)
    if not key:
        return {"error": "Application name is required."}
    if _is_blocked_app_target(raw_low) or _is_blocked_app_target(key):
        return {
            "error": f"Opening '{app_name}' is blocked for account and system security.",
            "blocked_inspect": True,
        }

    if key in _SAFE_SETTINGS_URIS:
        try:
            os.startfile(_SAFE_SETTINGS_URIS[key])
            return {"status": "opened", "app": f"Settings ({key})"}
        except Exception as exc:
            return {"error": f"Could not open Settings ({key}): {exc}"}

    spec = _APP_EXECUTABLES.get(key)
    if spec:
        resolved = _resolve_app_executable(spec["bins"])
        # If hardcoded exe isn't installed locally (e.g. Store version of Spotify or ChatGPT), check URI/StartMenu/AppsFolder first.
        if resolved is None:
            installed = _find_installed_app(key)
            if installed:
                return _launch_installed_entry(installed)
        exe = resolved or spec["bins"][0]
        try:
            subprocess.Popen([exe], shell=False)
            return {"status": "opened", "app": spec["label"]}
        except Exception as exc:
            return {"error": f"Could not launch {spec['label']}: {exc}"}

    installed = _find_installed_app(key)
    if installed:
        return _launch_installed_entry(installed)

    return {"error": f"I couldn't find '{app_name}' installed on this PC."}


def _clean_win_title(title: str | None) -> str:
    """Strip zero-width characters (e.g. Microsoft\\u200b Edge) and collapse spaces."""
    if not title:
        return ""
    cleaned = re.sub(r"[\u200b\u200c\u200d\ufeff]", "", title)
    return re.sub(r"\s+", " ", cleaned).strip()


def _window_process_name(win: Any) -> str:
    """Best-effort lowercase exe name (e.g. 'msedge.exe') for a pygetwindow Window."""
    hwnd = getattr(win, "_hWnd", None)
    if not isinstance(hwnd, int) or hwnd <= 0:
        return ""
    try:
        import win32process
        _tid, pid = win32process.GetWindowThreadProcessId(hwnd)
        if pid:
            return (psutil.Process(pid).name() or "").lower()
    except Exception:
        pass
    return ""


_WINDOW_APP_ALIASES: dict[str, tuple[str, ...]] = {
    "chrome": ("google chrome", "chrome.exe"),
    "google chrome": ("google chrome", "chrome.exe"),
    "edge": ("microsoft edge", "msedge.exe"),
    "microsoft edge": ("microsoft edge", "msedge.exe"),
    "vscode": ("visual studio code", "code.exe"),
    "code": ("visual studio code", "code.exe"),
    "explorer": ("file explorer", "explorer.exe"),
    "file explorer": ("file explorer", "explorer.exe"),
    "whatsapp": ("whatsapp", "whatsapp.exe", "whatsapp.root.exe"),
    "antigravity": ("antigravity", "antigravity ide", "antigravity ide.exe", "antigravity.exe"),
    "antigravity ide": ("antigravity ide", "antigravity", "antigravity ide.exe", "antigravity.exe"),
    "chatgpt": ("chatgpt", "chatgpt.exe"),
    "spotify": ("spotify", "spotify.exe"),
    "android studio": ("android studio", "studio64.exe"),
}


def _window_matches_app(win: Any, query: str) -> bool:
    q = re.sub(r"\s+", " ", (query or "").strip().lower())
    if not q:
        return False
    title_low = _clean_win_title(getattr(win, "title", "")).lower()
    proc_low = _window_process_name(win)
    needles = (q,) + _WINDOW_APP_ALIASES.get(q, ())
    return any((n in title_low) or (proc_low and n in proc_low) for n in needles)


@register_tool(
    name="close_app",
    description="Gracefully close one or more running user application windows (supports app_name='all' with exclude_apps). NEVER closes protected OS processes. Ask user confirmation unless confirmed=true.",
    parameters={
        "type": "OBJECT",
        "properties": {
            "app_name": {"type": "STRING", "description": "App name to close (e.g. 'microsoft edge', 'notepad', 'chrome') or 'all' to close all non-protected desktop apps."},
            "confirmed": {"type": "BOOLEAN", "description": "Set true ONLY after user explicitly orders or confirms closing."},
            "exclude_apps": {
                "type": "ARRAY",
                "items": {"type": "STRING"},
                "description": "Optional list of app names to keep open when app_name='all' (e.g. ['chrome', 'antigravity', 'chatgpt']).",
            },
        },
        "required": ["app_name"],
    },
    risk_tier=RiskTier.REVERSIBLE,
)
def close_app(app_name: str, confirmed: bool = False, exclude_apps: list[str] | None = None) -> dict[str, Any]:
    target = re.sub(r"\s+", " ", (app_name or "").strip().lower())
    if not target:
        return {"error": "Application name is required."}
    if target in PROTECTED_PROCESS_NAMES or any(p.rstrip(".exe") == target for p in PROTECTED_PROCESS_NAMES):
        return {"error": f"Cannot close protected system process '{app_name}'."}

    if not confirmed:
        return {
            "needs_confirmation": True,
            "action": "close_app",
            "app": app_name,
            "question": f"Did you mean close {app_name}? Ask the user to confirm before setting confirmed=true.",
        }

    try:
        import pygetwindow as gw
    except Exception as exc:
        return {"error": f"Window control unavailable: {exc}"}

    import desktop_control
    is_batch = target in ("all", "all apps", "all applications", "everything", "all windows")
    exclusions = [str(e).strip().lower() for e in (exclude_apps or []) if str(e).strip()]
    skip_system_titles = {"program manager", "microsoft text input application", "windows input experience", "settings"}

    closed = []
    for win in gw.getAllWindows():
        raw_title = (win.title or "").strip()
        clean_title = _clean_win_title(raw_title)
        if not clean_title:
            continue
        low_title = clean_title.lower()
        proc_low = _window_process_name(win)

        if is_batch:
            if low_title in skip_system_titles:
                continue
            if proc_low in PROTECTED_PROCESS_NAMES or any(p.rstrip(".exe") == proc_low for p in PROTECTED_PROCESS_NAMES):
                continue
            if any(_window_matches_app(win, ex) for ex in exclusions):
                continue
        else:
            if not _window_matches_app(win, target):
                continue

        if desktop_control.is_sensitive_window_title(clean_title):
            return {"error": "Blocked: cannot inspect or control password, account, banking, or browsing history windows.", "blocked_inspect": True}
        try:
            win.close()
            closed.append(clean_title[:60])
        except Exception:
            continue

    if not closed:
        return {"status": "not_found", "message": f"No open window matching '{app_name}' was found."}
    return {"status": "closed", "app": app_name, "closed_windows": closed[:10]}


@register_tool(
    name="window_action",
    description="Focus, minimize, maximize, restore a window by title/app name, or show_desktop.",
    parameters={
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "description": "One of: focus, minimize, maximize, restore, show_desktop."},
            "target": {"type": "STRING", "description": "Window title or app name (optional for show_desktop)."},
        },
        "required": ["action"],
    },
    risk_tier=RiskTier.REVERSIBLE,
)
def window_action(action: str, target: str | None = None) -> dict[str, Any]:
    act = (action or "").strip().lower()
    if act not in ("focus", "minimize", "maximize", "restore", "show_desktop"):
        return {"error": f"Unsupported window action: '{action}'."}

    if act == "show_desktop":
        try:
            import pyautogui
            pyautogui.hotkey("win", "d")
            return {"status": "ok", "action": "show_desktop"}
        except Exception as exc:
            return {"error": f"Could not minimize windows: {exc}"}

    needle = (target or "").strip().lower()
    if not needle:
        return {"error": f"Target window/app name is required for '{act}'."}

    try:
        import pygetwindow as gw
    except Exception as exc:
        return {"error": f"Window control unavailable: {exc}"}

    import desktop_control
    for win in gw.getAllWindows():
        clean_title = _clean_win_title(getattr(win, "title", ""))
        if clean_title and _window_matches_app(win, needle):
            if desktop_control.is_sensitive_window_title(clean_title):
                return {"error": "Blocked: cannot inspect or control password, account, banking, or browsing history windows.", "blocked_inspect": True}
            try:
                if act == "focus":
                    if win.isMinimized:
                        win.restore()
                    win.activate()
                elif act == "minimize":
                    win.minimize()
                elif act == "maximize":
                    win.maximize()
                elif act == "restore":
                    win.restore()
                return {"status": "ok", "action": act, "window": clean_title[:60]}
            except Exception as exc:
                return {"error": f"Failed to {act} '{clean_title[:40]}': {exc}"}

    return {"status": "not_found", "message": f"No window matching '{target}' found."}


@register_tool(
    name="chrome_tab_control",
    description="Control tabs in Google Chrome (list_tabs, new_tab, next_tab, prev_tab, reopen_tab, open_url, close_current_tab, close_tab). Closing tabs asks confirmation unless confirmed=true.",
    parameters={
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "description": "One of: list_tabs, new_tab, next_tab, prev_tab, reopen_tab, open_url, close_current_tab, close_tab.",
            },
            "tab_query": {"type": "STRING", "description": "Keyword of tab title to match & close when action='close_tab'."},
            "url": {"type": "STRING", "description": "Safe https URL to open when action='open_url'."},
            "confirmed": {"type": "BOOLEAN", "description": "Set true ONLY after user confirms closing a tab."},
        },
        "required": ["action"],
    },
    risk_tier=RiskTier.REVERSIBLE,
    timeout=6.0,
)
def chrome_tab_control(
    action: str,
    tab_query: str | None = None,
    url: str | None = None,
    confirmed: bool = False,
) -> dict[str, Any]:
    act = (action or "").strip().lower()
    allowed = (
        "list_tabs", "new_tab", "next_tab", "prev_tab",
        "reopen_tab", "open_url", "close_current_tab", "close_tab",
    )
    if act not in allowed:
        return {"error": f"Unsupported Chrome tab action: '{action}'."}

    if act == "list_tabs":
        import jarvis_features
        return jarvis_features.list_chrome_tabs()

    if act == "open_url":
        safe, norm_url, err = _validate_public_https_url(url or "")
        if not safe:
            blocked = any(w in err.lower() for w in ("security", "password", "history", "account"))
            return {"error": err, **({"blocked_inspect": True} if blocked else {})}
        chrome_exe = _resolve_app_executable(_APP_EXECUTABLES["chrome"]["bins"])
        if chrome_exe:
            try:
                subprocess.Popen([chrome_exe, norm_url], shell=False)
                return {"status": "opened_url", "browser": "Google Chrome", "url": norm_url}
            except Exception:
                pass
        import webbrowser
        webbrowser.open(norm_url)
        return {"status": "opened_url", "url": norm_url}

    if act in ("close_current_tab", "close_tab") and not confirmed:
        desc = f"close the '{tab_query}' Chrome tab" if (act == "close_tab" and tab_query) else "close the active Chrome tab"
        return {
            "needs_confirmation": True,
            "action": act,
            "tab_query": tab_query or "",
            "question": f"Did you mean {desc}? Ask the user to confirm before setting confirmed=true.",
        }

    # Try fast non-flicker Windows UIAutomation tab selection first when closing by name
    if act == "close_tab" and (tab_query or "").strip():
        try:
            import jarvis_features
            uia_res = jarvis_features.close_chrome_tab_uia(tab_query or "")
            if uia_res.get("status") in ("closed_tab", "not_running", "not_found"):
                return uia_res
        except Exception:
            pass

    try:
        import pyautogui
        import pygetwindow as gw
        import win32gui
    except Exception as exc:
        return {"error": f"Chrome automation dependencies unavailable: {exc}"}

    chrome_wins = [w for w in gw.getAllWindows() if "google chrome" in (w.title or "").lower()]
    if not chrome_wins:
        return {"status": "not_running", "message": "Google Chrome is not currently open."}

    win = chrome_wins[0]
    try:
        if win.isMinimized:
            win.restore()
        win.activate()
        time.sleep(0.12)
    except Exception as exc:
        return {"error": f"Could not focus Google Chrome: {exc}"}

    if act == "new_tab":
        pyautogui.hotkey("ctrl", "t")
        return {"status": "ok", "action": "new_tab"}
    if act == "next_tab":
        pyautogui.hotkey("ctrl", "tab")
        return {"status": "ok", "action": "next_tab"}
    if act == "prev_tab":
        pyautogui.hotkey("ctrl", "shift", "tab")
        return {"status": "ok", "action": "prev_tab"}
    if act == "reopen_tab":
        pyautogui.hotkey("ctrl", "shift", "t")
        return {"status": "ok", "action": "reopen_tab"}
    if act == "close_current_tab":
        closed_title = win32gui.GetWindowText(win._hWnd) or "current tab"
        pyautogui.hotkey("ctrl", "w")
        return {"status": "closed_tab", "tab_title": closed_title.replace(" - Google Chrome", "")[:70]}

    # Fallback: cycle up to 15 tabs checking only active Chrome window title (zero cookie/DB reads)
    needle = (tab_query or "").strip().lower()
    if not needle:
        closed_title = win32gui.GetWindowText(win._hWnd) or "current tab"
        pyautogui.hotkey("ctrl", "w")
        return {"status": "closed_tab", "tab_title": closed_title.replace(" - Google Chrome", "")[:70]}

    first_title = win32gui.GetWindowText(win._hWnd) or ""
    for step in range(15):
        cur_title = win32gui.GetWindowText(win._hWnd) or ""
        if step > 0 and cur_title == first_title:
            break
        if needle in cur_title.lower():
            pyautogui.hotkey("ctrl", "w")
            return {
                "status": "closed_tab",
                "matched_query": tab_query,
                "tab_title": cur_title.replace(" - Google Chrome", "")[:70],
            }
        pyautogui.hotkey("ctrl", "tab")
        time.sleep(0.06)

    return {"status": "not_found", "message": f"No open Google Chrome tab matched '{tab_query}'."}


@register_tool(
    name="media_volume_control",
    description="Control system speaker volume or media playback: volume_up, volume_down, set_volume (percent 0-100), mute, play_pause, next_track, prev_track.",
    parameters={
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "description": "One of: volume_up, volume_down, set_volume, mute, play_pause, next_track, prev_track.",
            },
            "steps": {"type": "INTEGER", "description": "Number of volume steps (1-10, default 3)."},
            "level_percent": {"type": "INTEGER", "description": "Target speaker volume percentage (0-100) when action='set_volume'."},
        },
        "required": ["action"],
    },
    risk_tier=RiskTier.REVERSIBLE,
)
def media_volume_control(action: str, steps: int = 3, level_percent: int | None = None) -> dict[str, Any]:
    vk_map = {
        "volume_up": 0xAF,
        "volume_down": 0xAE,
        "mute": 0xAD,
        "play_pause": 0xB3,
        "next_track": 0xB0,
        "prev_track": 0xB1,
    }
    act = (action or "").strip().lower()
    if act == "set_volume":
        if level_percent is None:
            return {"error": "level_percent (0-100) is required for set_volume."}
        pct = max(0, min(100, int(level_percent)))
        try:
            import ctypes
            user32 = ctypes.windll.user32
            KEYEVENTF_KEYUP = 0x0002
            for _ in range(50):
                user32.keybd_event(0xAE, 0, 0, 0)
                user32.keybd_event(0xAE, 0, KEYEVENTF_KEYUP, 0)
            for _ in range(pct // 2):
                user32.keybd_event(0xAF, 0, 0, 0)
                user32.keybd_event(0xAF, 0, KEYEVENTF_KEYUP, 0)
            return {"status": "ok", "action": "set_volume", "level_percent": pct}
        except Exception as exc:
            return {"error": f"Volume setting failed: {exc}"}

    vk = vk_map.get(act)
    if vk is None:
        return {"error": f"Unsupported media/volume action: '{action}'."}

    repeat = max(1, min(10, int(steps))) if act in ("volume_up", "volume_down") else 1
    try:
        import ctypes
        user32 = ctypes.windll.user32
        KEYEVENTF_KEYUP = 0x0002
        for _ in range(repeat):
            user32.keybd_event(vk, 0, 0, 0)
            user32.keybd_event(vk, 0, KEYEVENTF_KEYUP, 0)
        return {"status": "ok", "action": act, "steps": repeat}
    except Exception as exc:
        return {"error": f"Media/volume control failed: {exc}"}


@register_tool(
    name="take_screenshot",
    description="Take a screenshot of the screen and save it inside Pictures/Screenshots.",
    parameters={
        "type": "OBJECT",
        "properties": {
            "label": {"type": "STRING", "description": "Optional short label for filename (alphanumeric only)."},
        },
    },
    risk_tier=RiskTier.REVERSIBLE,
)
def take_screenshot(label: str | None = None) -> dict[str, Any]:
    try:
        import pyautogui
    except Exception as exc:
        return {"error": f"Screenshot module unavailable: {exc}"}

    if getattr(config, "DATA_DIR", None):
        out_dir = os.path.join(config.DATA_DIR, "Screenshots")
    elif os.path.isdir("D:\\"):
        out_dir = os.path.join("D:\\", "AlfredData", "Screenshots")
    else:
        out_dir = os.path.join(os.path.expanduser("~"), "Pictures", "Screenshots")
    os.makedirs(out_dir, exist_ok=True)
    safe_label = re.sub(r"[^a-zA-Z0-9_-]", "", (label or "alfred").strip())[:24] or "alfred"
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    filepath = os.path.join(out_dir, f"{safe_label}_{ts}.png")
    try:
        img = pyautogui.screenshot()
        img.save(filepath)
        return {"status": "saved", "path": filepath}
    except Exception as exc:
        return {"error": f"Could not save screenshot: {exc}"}


@register_tool(
    name="set_timer",
    description="Set a local countdown timer or reminder, e.g. duration_text='10 minutes' and label='Check tea'.",
    parameters={
        "type": "OBJECT",
        "properties": {
            "duration_text": {"type": "STRING", "description": "Duration like '5 minutes', '30 seconds', '1 hour 15 minutes'."},
            "label": {"type": "STRING", "description": "Optional reminder label."},
        },
        "required": ["duration_text"],
    },
    risk_tier=RiskTier.REVERSIBLE,
)
def set_timer(duration_text: str, label: str | None = None) -> dict[str, Any]:
    import jarvis_features
    secs = jarvis_features.parse_duration_seconds(duration_text)
    if secs is None:
        return {"error": f"Could not understand duration '{duration_text}'. Try e.g. '10 minutes'."}
    entry = jarvis_features.TIMERS.schedule(secs, label=label or "Timer")
    return {"status": "scheduled", **entry}


@register_tool(
    name="list_timers",
    description="List active countdown timers and their remaining seconds.",
    parameters={"type": "OBJECT", "properties": {}},
    risk_tier=RiskTier.READ,
)
def list_timers() -> dict[str, Any]:
    import jarvis_features
    items = jarvis_features.TIMERS.list_active()
    return {"timers": items, "count": len(items)}


@register_tool(
    name="cancel_timer",
    description="Cancel active timers (all or matching label/id).",
    parameters={
        "type": "OBJECT",
        "properties": {
            "query": {"type": "STRING", "description": "Optional timer label or ID to cancel; omit to cancel all timers."},
        },
    },
    risk_tier=RiskTier.REVERSIBLE,
)
def cancel_timer(query: str | None = None) -> dict[str, Any]:
    import jarvis_features
    count = jarvis_features.TIMERS.cancel(query)
    return {"status": "cancelled", "cancelled_count": count}


@register_tool(
    name="analyze_screen",
    description="Capture the current non-sensitive screen or open web/app page in memory (with user permission) to answer doubts, read questions, explain pages, or diagnose errors. Automatically blocked on password managers, banks, browsing history, or .env windows.",
    parameters={
        "type": "OBJECT",
        "properties": {
            "question": {"type": "STRING", "description": "What the user wants explained, solved, or inspected on their screen."},
        },
        "required": ["question"],
    },
    risk_tier=RiskTier.READ,
    timeout=18.0,
    max_result_size=8192,
)
def analyze_screen(question: str) -> dict[str, Any]:
    import jarvis_features
    import brain

    ok, png_bytes, info = jarvis_features.capture_screen_for_vision()
    if not ok:
        blocked = any(w in info.lower() for w in ("security", "password", "private", "bank", "credential"))
        return {"error": info, **({"blocked_inspect": True} if blocked else {})}
    answer = brain.ask_vision(question or "What is shown on this screen?", png_bytes)
    return {"window": info, "analysis": answer}


@register_tool(
    name="clipboard_assistant",
    description="Safely read non-secret text from the Windows clipboard to summarize, fix grammar, or explain it. Rejects secrets/tokens/passwords automatically.",
    parameters={
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "description": "One of: read, summarize, fix_grammar, explain."},
        },
        "required": ["action"],
    },
    risk_tier=RiskTier.READ,
    timeout=8.0,
)
def clipboard_assistant(action: str) -> dict[str, Any]:
    import jarvis_features
    import brain

    act = (action or "").strip().lower()
    if act not in ("read", "summarize", "fix_grammar", "explain"):
        return {"error": f"Unsupported clipboard action: '{action}'."}

    ok, clip_text, err = jarvis_features.get_safe_clipboard_text()
    if not ok:
        blocked = any(w in err.lower() for w in ("password", "token", "secret"))
        return {"error": err, **({"blocked_inspect": True} if blocked else {})}
    if act == "read":
        return {"text": clip_text[:600]}

    prompts = {
        "summarize": f"Summarize this text clearly in two short plain sentences:\n\n{clip_text}",
        "fix_grammar": f"Rewrite this text fixing spelling and grammar cleanly:\n\n{clip_text}",
        "explain": f"Explain this clearly in plain everyday words in up to three short sentences:\n\n{clip_text}",
    }
    reply = brain.ask(prompts[act], enable_tools=False, max_tokens=400, temperature=0.3)
    return {"result": reply}


@register_tool(
    name="run_routine",
    description="Run a safe user routine macro such as 'coding mode', 'study mode', or 'chill mode'.",
    parameters={
        "type": "OBJECT",
        "properties": {
            "name": {"type": "STRING", "description": "Routine name such as coding mode, study mode, or chill mode."},
        },
        "required": ["name"],
    },
    risk_tier=RiskTier.REVERSIBLE,
    timeout=8.0,
)
def run_routine(name: str) -> dict[str, Any]:
    import jarvis_features
    key = (name or "").strip().lower()
    routines = jarvis_features.load_routines()
    steps = routines.get(key)
    if not steps:
        return {"error": f"Unknown routine '{name}'. Available: {', '.join(sorted(routines.keys()))}."}

    allowed_step_tools = {"open_app", "window_action", "media_volume_control", "set_timer"}
    outcomes = []
    for step in steps[:6]:
        t_name = step.get("tool", "")
        t_args = step.get("args") or {}
        if t_name not in allowed_step_tools:
            outcomes.append({"tool": t_name, "error": "Step tool not allowed in routine"})
            continue
        outcomes.append({"tool": t_name, "result": execute_tool(t_name, t_args)})
    return {"status": "completed", "routine": key, "steps": outcomes}


@register_tool(
    name="inspect_window_ui",
    description="Inspect interactive links, buttons, search boxes, tabs, and list items inside an open non-sensitive window (e.g. WhatsApp, Chrome, Antigravity IDE, Cursor).",
    parameters={
        "type": "OBJECT",
        "properties": {
            "window_query": {"type": "STRING", "description": "Window title match such as WhatsApp, Chrome, Antigravity, Cursor. Omit for active foreground window."},
            "filter_query": {"type": "STRING", "description": "Optional keyword to filter matching controls/links (e.g. 'http', 'login', 'close')."},
        },
    },
    risk_tier=RiskTier.READ,
    timeout=4.0,
    max_result_size=8192,
)
def inspect_window_ui(window_query: str | None = None, filter_query: str | None = None) -> dict[str, Any]:
    import desktop_control
    return desktop_control.inspect_window_ui(window_query=window_query, filter_query=filter_query)


@register_tool(
    name="click_ui_element",
    description="Click a named button, search bar, profile, chat item, menu, or panel inside a non-sensitive window (e.g. 'Search', 'Mohammed Yasar', 'Agents').",
    parameters={
        "type": "OBJECT",
        "properties": {
            "element_name": {"type": "STRING", "description": "Visible label or button/input name to click."},
            "window_query": {"type": "STRING", "description": "Optional target window title such as WhatsApp, Chrome, Antigravity."},
        },
        "required": ["element_name"],
    },
    risk_tier=RiskTier.REVERSIBLE,
    timeout=5.0,
)
def click_ui_element(element_name: str, window_query: str | None = None) -> dict[str, Any]:
    import desktop_control
    return desktop_control.click_ui_element(element_name=element_name, window_query=window_query)


@register_tool(
    name="type_into_app",
    description="Focus a non-sensitive window (optionally clicking a named input/search bar or sending a shortcut like ctrl+f first), type text cleanly, and optionally press Enter.",
    parameters={
        "type": "OBJECT",
        "properties": {
            "text": {"type": "STRING", "description": "Non-secret text or prompt to enter."},
            "window_query": {"type": "STRING", "description": "Target window title match such as WhatsApp, Antigravity, Cursor, Chrome."},
            "field_hint": {"type": "STRING", "description": "Optional UI element label to focus first (e.g. 'Search', 'Ask', 'Chat')."},
            "shortcut": {"type": "STRING", "description": "Optional shortcut to focus input first (e.g. 'ctrl+f', 'ctrl+l')."},
            "press_enter": {"type": "BOOLEAN", "description": "Set true to submit after typing (e.g. search or send prompt)."},
        },
        "required": ["text"],
    },
    risk_tier=RiskTier.REVERSIBLE,
    timeout=6.0,
)
def type_into_app(
    text: str,
    window_query: str | None = None,
    field_hint: str | None = None,
    shortcut: str | None = None,
    press_enter: bool = False,
) -> dict[str, Any]:
    import desktop_control
    return desktop_control.type_into_app(
        text=text,
        window_query=window_query,
        field_hint=field_hint,
        shortcut=shortcut,
        press_enter=press_enter,
    )


@register_tool(
    name="whatsapp_action",
    description=(
        "Open WhatsApp Desktop, search a contact or phone number reliably, and send a message or start a voice/video call."
    ),
    parameters={
        "type": "OBJECT",
        "properties": {
            "contact": {"type": "STRING", "description": "Contact display name or phone number (e.g. 'Mom', 'Yasar', '+15551234567')."},
            "message": {"type": "STRING", "description": "Message text to send when action='send_message'."},
            "action": {"type": "STRING", "description": "One of: 'send_message', 'voice_call', 'video_call', 'open_chat'."},
        },
        "required": ["contact", "action"],
    },
    risk_tier=RiskTier.REVERSIBLE,
    timeout=14.0,
)
def whatsapp_action(contact: str, message: str = "", action: str = "send_message") -> dict[str, Any]:
    import desktop_control
    return desktop_control.whatsapp_action(contact=contact, message=message, action=action)


@register_tool(
    name="send_to_ide_agent",
    description=(
        "Open or focus Antigravity IDE, Cursor, or VS Code, focus its AI Agent / Chat input box, type a message or prompt, and optionally press Enter to submit it."
    ),
    parameters={
        "type": "OBJECT",
        "properties": {
            "message": {"type": "STRING", "description": "Message or coding prompt to enter in the IDE's Agent chat box."},
            "ide": {"type": "STRING", "description": "Target IDE name: 'antigravity' (default), 'cursor', or 'vscode'."},
            "submit": {"type": "BOOLEAN", "description": "Set true (default) to press Enter and send the message."},
        },
        "required": ["message"],
    },
    risk_tier=RiskTier.REVERSIBLE,
    timeout=12.0,
)
def send_to_ide_agent(message: str, ide: str = "antigravity", submit: bool = True) -> dict[str, Any]:
    import desktop_control
    return desktop_control.send_to_ide_agent(message=message, ide=ide, submit=submit)


@register_tool(
    name="app_hotkey",
    description="Send a safe keyboard shortcut inside a target application window (e.g. 'ctrl+f', 'ctrl+l', 'ctrl+i', 'ctrl+shift+p').",
    parameters={
        "type": "OBJECT",
        "properties": {
            "keys": {"type": "STRING", "description": "Shortcut like 'ctrl+f', 'ctrl+l', 'ctrl+s', 'escape'."},
            "window_query": {"type": "STRING", "description": "Optional target window title."},
        },
        "required": ["keys"],
    },
    risk_tier=RiskTier.REVERSIBLE,
    timeout=4.0,
)
def app_hotkey(keys: str, window_query: str | None = None) -> dict[str, Any]:
    import desktop_control
    return desktop_control.app_hotkey(keys=keys, window_query=window_query)


@register_tool(
    name="create_folder",
    description="Safely create a new folder on Desktop, Documents, Downloads, or D drive (e.g. 'desktop/YasPortfolio'). Never deletes files.",
    parameters={
        "type": "OBJECT",
        "properties": {
            "folder_path": {"type": "STRING", "description": "Folder name or path such as 'desktop/YasPortfolio' or 'D:\\Projects\\App'."},
        },
        "required": ["folder_path"],
    },
    risk_tier=RiskTier.REVERSIBLE,
)
def create_folder(folder_path: str) -> dict[str, Any]:
    import desktop_control
    return desktop_control.create_folder(folder_path=folder_path)


@register_tool(
    name="create_project_file",
    description="Create a non-secret text, markdown, code, or JSON file inside a user folder/project workspace.",
    parameters={
        "type": "OBJECT",
        "properties": {
            "file_path": {"type": "STRING", "description": "Path like 'desktop/YasPortfolio/README.md'."},
            "content": {"type": "STRING", "description": "File text content (no secrets or credentials)."},
            "overwrite": {"type": "BOOLEAN", "description": "Set true to overwrite an existing non-secret file."},
        },
        "required": ["file_path", "content"],
    },
    risk_tier=RiskTier.REVERSIBLE,
)
def create_project_file(file_path: str, content: str, overwrite: bool = False) -> dict[str, Any]:
    import desktop_control
    return desktop_control.create_project_file(file_path=file_path, content=content, overwrite=overwrite)


@register_tool(
    name="list_directory",
    description="List non-hidden, non-sensitive files and subfolders inside a folder such as 'desktop/YasPortfolio' or 'D:\\Projects'.",
    parameters={
        "type": "OBJECT",
        "properties": {
            "folder_path": {"type": "STRING", "description": "Folder name or path such as 'desktop/YasPortfolio' or 'desktop'."},
        },
        "required": ["folder_path"],
    },
    risk_tier=RiskTier.READ,
)
def list_directory(folder_path: str) -> dict[str, Any]:
    import desktop_control
    return desktop_control.list_directory(folder_path=folder_path)


@register_tool(
    name="read_project_file",
    description="Read a safe text, code, markdown, or progress report file inside a workspace folder (strictly blocks .env, passwords, keys, and browser history).",
    parameters={
        "type": "OBJECT",
        "properties": {
            "file_path": {"type": "STRING", "description": "File path such as 'desktop/YasPortfolio/README.md'."},
        },
        "required": ["file_path"],
    },
    risk_tier=RiskTier.READ,
    max_result_size=8192,
)
def read_project_file(file_path: str) -> dict[str, Any]:
    import desktop_control
    return desktop_control.read_project_file(file_path=file_path)


@register_tool(
    name="analyze_project_folder",
    description="Inspect a project folder's files, recently modified work, and README/progress report notes to explain project status clearly.",
    parameters={
        "type": "OBJECT",
        "properties": {
            "folder_path": {"type": "STRING", "description": "Project folder path such as 'desktop/YasPortfolio'."},
        },
        "required": ["folder_path"],
    },
    risk_tier=RiskTier.READ,
    timeout=6.0,
    max_result_size=8192,
)
def analyze_project_folder(folder_path: str) -> dict[str, Any]:
    import desktop_control
    return desktop_control.analyze_project_folder(folder_path=folder_path)


@register_tool(
    name="open_folder_in_ide",
    description="Create (if missing) a project folder, open it in Antigravity IDE, Cursor, or VS Code, and optionally send spoken instructions to the IDE agent panel.",
    parameters={
        "type": "OBJECT",
        "properties": {
            "folder_path": {"type": "STRING", "description": "Folder path such as 'desktop/YasPortfolio'."},
            "ide": {"type": "STRING", "description": "IDE name: 'antigravity', 'cursor', or 'vscode'."},
            "agent_prompt": {"type": "STRING", "description": "Optional instructions/content to write into ALFRED_BRIEF.md and enter into the IDE agent panel."},
            "submit_prompt": {"type": "BOOLEAN", "description": "Whether to press Enter after pasting agent_prompt (default true)."},
        },
        "required": ["folder_path"],
    },
    risk_tier=RiskTier.REVERSIBLE,
    timeout=10.0,
)
def open_folder_in_ide(
    folder_path: str,
    ide: str = "antigravity",
    agent_prompt: str | None = None,
    submit_prompt: bool = True,
) -> dict[str, Any]:
    import desktop_control
    return desktop_control.open_folder_in_ide(
        folder_path=folder_path,
        ide=ide,
        create_if_missing=True,
        agent_prompt=agent_prompt,
        submit_prompt=submit_prompt,
    )


@register_tool(
    name="jarvis_briefing",
    description="Generate an Iron Man Jarvis style executive briefing: current time/date, battery/CPU/RAM, C: and D: storage, Wi-Fi/internet status, active timers, quick notes, open windows, and optional city weather.",
    parameters={
        "type": "OBJECT",
        "properties": {
            "city": {"type": "STRING", "description": "Optional city for live weather inclusion."},
        },
    },
    risk_tier=RiskTier.READ,
    timeout=8.0,
    max_result_size=4096,
)
def jarvis_briefing(city: str | None = None) -> dict[str, Any]:
    import jarvis_features

    dt = get_current_datetime()
    sys_stat = get_system_status()
    net = jarvis_features.get_network_status()
    timers = jarvis_features.TIMERS.list_active()
    notes = jarvis_features.list_quick_notes(limit=3)
    win_res = list_open_windows()

    disks: dict[str, Any] = {}
    for drive in ("C:\\", "D:\\"):
        if os.path.isdir(drive):
            try:
                u = shutil.disk_usage(drive)
                disks[drive[0]] = {
                    "free_gb": round(u.free / (1024**3), 1),
                    "total_gb": round(u.total / (1024**3), 1),
                }
            except Exception:
                pass

    out: dict[str, Any] = {
        "time": dt.get("local"),
        "weekday": dt.get("weekday"),
        "battery": sys_stat.get("battery"),
        "cpu_percent": sys_stat.get("cpu_percent"),
        "ram": sys_stat.get("ram"),
        "disks": disks,
        "network": net,
        "active_timers": timers,
        "recent_notes": notes.get("notes", []),
        "note_count": notes.get("count", 0),
        "open_windows_sample": (win_res.get("windows") or [])[:6],
    }
    if city:
        out["weather"] = get_weather(city)
    return out


@register_tool(
    name="system_diagnostics",
    description="Diagnose laptop performance, CPU/RAM heavy processes, C:/D: low storage warnings, Wi-Fi LAN IP, and internet reachability.",
    parameters={"type": "OBJECT", "properties": {}},
    risk_tier=RiskTier.READ,
    timeout=6.0,
    max_result_size=4096,
)
def system_diagnostics() -> dict[str, Any]:
    import jarvis_features

    stat = get_system_status()
    apps_res = list_running_apps(limit=6)
    net = jarvis_features.get_network_status()
    warnings: list[str] = []

    disks: list[dict[str, Any]] = []
    for drive in ("C:\\", "D:\\"):
        if os.path.isdir(drive):
            try:
                u = shutil.disk_usage(drive)
                free_gb = round(u.free / (1024**3), 1)
                total_gb = round(u.total / (1024**3), 1)
                disks.append({"drive": drive[0], "free_gb": free_gb, "total_gb": total_gb})
                if free_gb < 8.0:
                    warnings.append(f"Low free space on {drive[0]}: drive ({free_gb} GB free)")
            except Exception:
                pass

    ram_pct = (stat.get("ram") or {}).get("percent") or 0
    if ram_pct >= 85:
        warnings.append(f"High RAM pressure ({ram_pct}% used)")
    cpu_pct = stat.get("cpu_percent") or 0
    if cpu_pct >= 85:
        warnings.append(f"High CPU load ({cpu_pct}%)")
    if not net.get("online"):
        warnings.append("Internet connection appears offline")

    return {
        "cpu_percent": cpu_pct,
        "ram": stat.get("ram"),
        "battery": stat.get("battery"),
        "disks": disks,
        "network": net,
        "top_memory_apps": apps_res.get("apps", []),
        "warnings": warnings,
    }


@register_tool(
    name="save_note",
    description="Save a quick non-secret voice/text note or reminder scratchpad item onto D drive.",
    parameters={
        "type": "OBJECT",
        "properties": {
            "note": {"type": "STRING", "description": "Note text to save cleanly (no passwords/secrets)."},
        },
        "required": ["note"],
    },
    risk_tier=RiskTier.REVERSIBLE,
)
def save_note(note: str) -> dict[str, Any]:
    import jarvis_features
    return jarvis_features.save_quick_note(note)


@register_tool(
    name="list_notes",
    description="Read recent saved quick voice/text notes.",
    parameters={
        "type": "OBJECT",
        "properties": {
            "limit": {"type": "INTEGER", "description": "Max recent notes to return (default 10)."},
        },
    },
    risk_tier=RiskTier.READ,
)
def list_notes(limit: int = 10) -> dict[str, Any]:
    import jarvis_features
    return jarvis_features.list_quick_notes(limit=limit)


# --- Validation, Dispatcher & Gemini Tool Declarations ---


def validate_args_against_schema(schema: dict, args: dict) -> tuple[bool, str]:
    """Validate argument dictionary against declared JSON schema. Rejects unknown properties."""
    if not isinstance(args, dict):
        return False, "Arguments must be a JSON object."

    properties = schema.get("properties", {})
    required = set(schema.get("required", []))

    for req in required:
        if req not in args:
            return False, f"Missing required parameter: '{req}'."

    for k in args:
        if k not in properties:
            return False, f"Unexpected parameter: '{k}'."

    type_map = {
        "STRING": (str,),
        "INTEGER": (int,),
        "NUMBER": (int, float),
        "BOOLEAN": (bool,),
        "OBJECT": (dict,),
        "ARRAY": (list,),
    }

    for k, val in args.items():
        if val is None and k not in required:
            continue
        expected_type_str = properties[k].get("type", "STRING")
        allowed_types = type_map.get(expected_type_str)
        if allowed_types:
            if expected_type_str in ("INTEGER", "NUMBER") and isinstance(val, bool):
                return False, f"Parameter '{k}' expected {expected_type_str}, got BOOLEAN."
            if not isinstance(val, allowed_types):
                return False, f"Parameter '{k}' expected {expected_type_str}, got {type(val).__name__}."

    return True, ""


def execute_tool(name: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
    """Validate, authorize, execute a tool, and write audit log."""
    started = time.perf_counter()
    args = args or {}
    arg_hash = hash_args(args)

    if not config.TOOLS_ENABLED:
        duration_ms = (time.perf_counter() - started) * 1000
        log_tool_audit(name, arg_hash, "rejected:tools_disabled", duration_ms)
        return {"error": "Tool execution is disabled in configuration."}

    tool = REGISTRY.get(name)
    if not tool:
        duration_ms = (time.perf_counter() - started) * 1000
        log_tool_audit(name, arg_hash, "rejected:unknown_tool", duration_ms)
        return {"error": f"Unknown tool: '{name}'"}

    if tool.risk_tier == RiskTier.DESTRUCTIVE:
        duration_ms = (time.perf_counter() - started) * 1000
        log_tool_audit(name, arg_hash, "rejected:destructive", duration_ms)
        return {"error": "Tool execution rejected: destructive tools are strictly prohibited."}

    if config.CONTROL_MODE == "readonly" and tool.risk_tier != RiskTier.READ:
        duration_ms = (time.perf_counter() - started) * 1000
        log_tool_audit(name, arg_hash, "rejected:readonly_mode", duration_ms)
        return {"error": f"Tool '{name}' rejected: modifying tools are disabled in readonly mode."}

    valid, err_msg = validate_args_against_schema(tool.parameters, args)
    if not valid:
        duration_ms = (time.perf_counter() - started) * 1000
        log_tool_audit(name, arg_hash, "error:schema_validation", duration_ms)
        return {"error": err_msg}

    try:
        result = tool.func(**args)
        status = "error" if "error" in result else "ok"
    except Exception as exc:
        result = {"error": f"Tool execution failed: {type(exc).__name__}: {exc}"}
        status = "error"

    duration_ms = (time.perf_counter() - started) * 1000

    serialized = json.dumps(result)
    if len(serialized) > tool.max_result_size:
        result = {
            "error": "Result size exceeded limit.",
            "partial": serialized[:tool.max_result_size],
        }
        status = "truncated"

    log_tool_audit(name, arg_hash, status, duration_ms)
    return result


def get_gemini_declarations() -> list[dict]:
    """Generate Gemini function declarations for currently permitted tools."""
    if not config.TOOLS_ENABLED:
        return []

    declarations = []
    for tool in REGISTRY.values():
        if tool.risk_tier == RiskTier.DESTRUCTIVE:
            continue
        if config.CONTROL_MODE == "readonly" and tool.risk_tier != RiskTier.READ:
            continue

        declarations.append({
            "name": tool.name,
            "description": tool.description,
            "parameters": tool.parameters,
        })

    return [{"function_declarations": declarations}] if declarations else []
