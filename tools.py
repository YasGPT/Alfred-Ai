"""Alfred Tool Registry, Execution Dispatcher, and Safe System/File Tools.

Follows the Hard Rules:
1. Pure Python execution, zero shell access, zero PowerShell execution.
2. Every tool is a registered function with name, description, JSON schema,
   risk tier (READ / REVERSIBLE / DESTRUCTIVE), timeout, and result-size cap.
3. DESTRUCTIVE tools are strictly rejected by policy.
4. Argument hashing: canonical JSON SHA-256 hex digest for audit logging and confirmation.
5. Audit log: one line per tool call in command_log.jsonl (tool, arg_hash, status, duration).
   Never logs raw file contents or API keys.
6. Privacy: names and sizes only, never file contents. Allowed roots: C:\\Users\\acer, D:\\.
"""

from dataclasses import dataclass
from datetime import datetime
import enum
import hashlib
import json
import os
import shutil
import time
from typing import Any, Callable
import zoneinfo

import psutil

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


# --- Path Validation & Allowlist ---

FORBIDDEN_NAME_PARTS = (
    "windows",
    "program files",
    "program files (x86)",
    "$recycle.bin",
    "system volume information",
    "appdata",
)


def is_safe_path(path_str: str) -> tuple[bool, str, str]:
    """Validate that path is under allowed roots (C:\\Users\\acer, D:\\) and not in forbidden folders.

    Returns: (is_safe, canonical_path, error_reason)
    """
    if not path_str or not isinstance(path_str, str):
        return False, "", "Path must be a non-empty string."

    if path_str.startswith("\\\\"):
        return False, "", "UNC and network paths are not allowed."

    # Expand user home or resolve relative paths against user home
    expanded = os.path.expanduser(path_str)
    if not os.path.isabs(expanded):
        expanded = os.path.join(os.path.expanduser("~"), expanded)

    canonical = os.path.realpath(os.path.abspath(expanded))
    canonical_lower = os.path.normcase(canonical)

    # Check against allowed roots
    is_under_root = False
    for root in config.TOOL_ROOTS:
        norm_root = os.path.normcase(os.path.realpath(os.path.abspath(root)))
        # Root must be a prefix and followed by separator or end of string
        if canonical_lower == norm_root or canonical_lower.startswith(norm_root.rstrip("\\/") + os.sep):
            is_under_root = True
            break

    if not is_under_root:
        return False, canonical, f"Path '{canonical}' is outside allowed roots ({', '.join(config.TOOL_ROOTS)})."

    # Check forbidden path parts
    parts = [p.lower() for p in canonical_lower.split(os.sep)]
    for forbidden in FORBIDDEN_NAME_PARTS:
        if forbidden in parts:
            return False, canonical, f"Path touches restricted directory: {forbidden}."

    return True, canonical, ""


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
                "description": "Folder or drive path to check. Defaults to C:\\Users\\acer.",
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
            # Check elapsed time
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
                    # stat size only — never open or read file contents!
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
        # Discover immediate subfolders
        try:
            with os.scandir(canonical) as it:
                for entry in it:
                    if entry.is_dir(follow_symlinks=False):
                        subfolder_stats[entry.name] = {"name": entry.name, "bytes": 0, "files": 0}
        except (OSError, PermissionError) as exc:
            return {"error": f"Could not list directory '{canonical}': {exc}"}

        # Measure each subfolder up to requested depth
        for sub_name in list(subfolder_stats.keys()):
            sub_path = os.path.join(canonical, sub_name)
            for root, dirs, files in os.walk(sub_path):
                cur_depth = root.rstrip(os.sep).count(os.sep) - base_depth
                if cur_depth >= depth:
                    dirs.clear()  # don't recurse deeper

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
    description="List active user applications with memory usage. Returns process names and memory in MB only; never inspects window titles or private data.",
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
                # Aggregate identical process names (e.g. multi-process browsers)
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


# --- Validation, Dispatcher & Gemini Tool Declarations ---


def validate_args_against_schema(schema: dict, args: dict) -> tuple[bool, str]:
    """Validate argument dictionary against declared JSON schema. Rejects unknown properties."""
    if not isinstance(args, dict):
        return False, "Arguments must be a JSON object."

    properties = schema.get("properties", {})
    required = set(schema.get("required", []))

    # Check required fields
    for req in required:
        if req not in args:
            return False, f"Missing required parameter: '{req}'."

    # Reject unexpected properties
    for k in args:
        if k not in properties:
            return False, f"Unexpected parameter: '{k}'."

    # Validate types
    type_map = {
        "STRING": (str,),
        "INTEGER": (int,),
        "NUMBER": (int, float),
        "BOOLEAN": (bool,),
        "OBJECT": (dict,),
        "ARRAY": (list,),
    }

    for k, val in args.items():
        expected_type_str = properties[k].get("type", "STRING")
        allowed_types = type_map.get(expected_type_str)
        if allowed_types:
            # Special case: bool is a subclass of int in Python, avoid True matching int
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

    # Policy checks
    if tool.risk_tier == RiskTier.DESTRUCTIVE:
        duration_ms = (time.perf_counter() - started) * 1000
        log_tool_audit(name, arg_hash, "rejected:destructive", duration_ms)
        return {"error": "Tool execution rejected: destructive tools are strictly prohibited."}

    if config.CONTROL_MODE == "readonly" and tool.risk_tier != RiskTier.READ:
        duration_ms = (time.perf_counter() - started) * 1000
        log_tool_audit(name, arg_hash, "rejected:readonly_mode", duration_ms)
        return {"error": f"Tool '{name}' rejected: modifying tools are disabled in readonly mode."}

    # Schema validation
    valid, err_msg = validate_args_against_schema(tool.parameters, args)
    if not valid:
        duration_ms = (time.perf_counter() - started) * 1000
        log_tool_audit(name, arg_hash, "error:schema_validation", duration_ms)
        return {"error": err_msg}

    # Execute
    try:
        result = tool.func(**args)
        status = "error" if "error" in result else "ok"
    except Exception as exc:
        result = {"error": f"Tool execution failed: {type(exc).__name__}: {exc}"}
        status = "error"

    duration_ms = (time.perf_counter() - started) * 1000

    # Cap result size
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
