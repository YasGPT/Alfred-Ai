"""Unit tests for tools.py: registry, schema validation, safety rules, path bounds, and Phase 1 tools.

Strictly adheres to Hard Rule 9: Tests NEVER execute real actions or mutate anything.
Mock psutil, disk usage, and test paths inside temporary safe directories.
"""

import json
import os
import shutil
from unittest.mock import MagicMock, patch

import pytest

import config
import tools
from tools import RiskTier, execute_tool, hash_args, is_safe_path, validate_args_against_schema


@pytest.fixture(autouse=True)
def reset_config_and_log(tmp_path):
    orig_enabled = config.TOOLS_ENABLED
    orig_mode = config.CONTROL_MODE
    orig_roots = config.TOOL_ROOTS
    orig_log = tools.LOG_FILE

    # Avoid AppData path in tmp_path by using a dedicated test sandbox inside the repo/root
    sandbox = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".test_sandbox")
    os.makedirs(sandbox, exist_ok=True)
    test_log = os.path.join(sandbox, "test_cmd_log.jsonl")

    tools.LOG_FILE = test_log
    config.TOOLS_ENABLED = True
    config.CONTROL_MODE = "readonly"
    config.TOOL_ROOTS = [sandbox, "C:\\Users\\acer", "D:\\"]

    yield sandbox

    config.TOOLS_ENABLED = orig_enabled
    config.CONTROL_MODE = orig_mode
    config.TOOL_ROOTS = orig_roots
    tools.LOG_FILE = orig_log
    if os.path.exists(sandbox):
        shutil.rmtree(sandbox, ignore_errors=True)



# --- Schema and Validation Tests ---


def test_validate_args_against_schema_valid():
    schema = {
        "type": "OBJECT",
        "properties": {
            "path": {"type": "STRING"},
            "top_n": {"type": "INTEGER"},
        },
        "required": ["path"],
    }
    valid, err = validate_args_against_schema(schema, {"path": "C:\\Users\\acer", "top_n": 5})
    assert valid is True
    assert err == ""


def test_validate_args_against_schema_missing_required():
    schema = {
        "type": "OBJECT",
        "properties": {"path": {"type": "STRING"}},
        "required": ["path"],
    }
    valid, err = validate_args_against_schema(schema, {})
    assert valid is False
    assert "Missing required parameter" in err


def test_validate_args_against_schema_rejects_extra_arguments():
    schema = {
        "type": "OBJECT",
        "properties": {"path": {"type": "STRING"}},
    }
    valid, err = validate_args_against_schema(schema, {"path": "test", "malicious_flag": True})
    assert valid is False
    assert "Unexpected parameter: 'malicious_flag'" in err


def test_validate_args_against_schema_rejects_wrong_type():
    schema = {
        "type": "OBJECT",
        "properties": {"top_n": {"type": "INTEGER"}},
    }
    # Strings not allowed for INTEGER
    valid, err = validate_args_against_schema(schema, {"top_n": "five"})
    assert valid is False
    assert "expected INTEGER" in err

    # Boolean is not allowed for INTEGER (Python bool subclass check)
    valid, err = validate_args_against_schema(schema, {"top_n": True})
    assert valid is False
    assert "expected INTEGER, got BOOLEAN" in err


# --- Security & Path Bounds Tests ---


def test_path_rejects_unc_and_traversal():
    safe, _, err = is_safe_path("\\\\server\\share\\secret")
    assert not safe
    assert "UNC and network paths are not allowed" in err

    safe, _, err = is_safe_path("C:\\Users\\acer\\..\\..\\Windows\\System32")
    assert not safe
    assert "Path touches restricted directory: windows" in err or "outside allowed roots" in err


def test_path_rejects_forbidden_directories():
    for forbidden in ["C:\\Windows\\System32", "C:\\Program Files\\App", "C:\\Users\\acer\\AppData\\Local"]:
        safe, _, err = is_safe_path(forbidden)
        assert not safe
        assert "restricted directory" in err or "outside allowed roots" in err


def test_path_accepts_valid_roots(reset_config_and_log):
    sandbox = reset_config_and_log
    safe, canonical, err = is_safe_path(sandbox)
    assert safe is True
    assert canonical == os.path.realpath(sandbox)
    assert err == ""


# --- Audit Logging & Hashing Tests ---


def test_hash_args_deterministic():
    args1 = {"b": 2, "a": 1}
    args2 = {"a": 1, "b": 2}
    assert hash_args(args1) == hash_args(args2)
    assert len(hash_args(args1)) == 64


def test_execute_tool_writes_hash_only_audit_log(reset_config_and_log):
    result = execute_tool("get_current_datetime", {})
    assert "local" in result

    with open(tools.LOG_FILE, "r", encoding="utf-8") as f:
        lines = f.readlines()
    assert len(lines) == 1
    entry = json.loads(lines[0])
    assert entry["action"] == "tool"
    assert entry["tool"] == "get_current_datetime"
    assert entry["status"] == "ok"
    assert "arg_hash" in entry
    assert len(entry["arg_hash"]) == 64
    # Ensure no raw args or file contents are in the log line
    assert "args" not in entry
    assert "file_contents" not in entry


# --- Policy & Dispatcher Tests ---


def test_execute_unknown_tool():
    res = execute_tool("nonexistent_tool", {})
    assert "error" in res
    assert "Unknown tool" in res["error"]


def test_execute_rejects_when_tools_disabled():
    config.TOOLS_ENABLED = False
    res = execute_tool("get_current_datetime", {})
    assert "error" in res
    assert "disabled in configuration" in res["error"]


def test_execute_rejects_destructive_tier():
    # Register a fake destructive tool to test enforcement
    @tools.register_tool(
        name="test_destructive",
        description="Destructive test",
        parameters={"type": "OBJECT", "properties": {}},
        risk_tier=RiskTier.DESTRUCTIVE,
    )
    def fake_destructive():
        return {"status": "ruined"}

    res = execute_tool("test_destructive", {})
    assert "error" in res
    assert "destructive tools are strictly prohibited" in res["error"]
    del tools.REGISTRY["test_destructive"]


def test_execute_rejects_modifying_in_readonly_mode():
    @tools.register_tool(
        name="test_reversible",
        description="Reversible test",
        parameters={"type": "OBJECT", "properties": {}},
        risk_tier=RiskTier.REVERSIBLE,
    )
    def fake_reversible():
        return {"status": "changed"}

    config.CONTROL_MODE = "readonly"
    res = execute_tool("test_reversible", {})
    assert "error" in res
    assert "modifying tools are disabled in readonly mode" in res["error"]
    del tools.REGISTRY["test_reversible"]


# --- Phase 1 Tool Unit Tests ---


def test_get_current_datetime():
    res = tools.get_current_datetime()
    assert "local" in res
    assert "weekday" in res
    assert "timezone" in res

    res_tz = tools.get_current_datetime(timezone="Asia/Kolkata")
    assert "local" in res_tz
    assert res_tz["timezone"] == "Asia/Kolkata"

    res_bad = tools.get_current_datetime(timezone="Invalid/Nonexistent")
    assert "error" in res_bad


def test_get_disk_space(reset_config_and_log):
    sandbox = reset_config_and_log
    mock_usage = shutil._ntuple_diskusage(100 * (1024**3), 40 * (1024**3), 60 * (1024**3))
    with patch("shutil.disk_usage", return_value=mock_usage):
        res = tools.get_disk_space(sandbox)
        assert res["total_gb"] == 100.0
        assert res["used_gb"] == 40.0
        assert res["free_gb"] == 60.0
        assert res["used_percent"] == 40.0


def test_get_folder_size(reset_config_and_log):
    sandbox = reset_config_and_log
    # Create test files in sandbox
    f1 = os.path.join(sandbox, "a.txt")
    with open(f1, "wb") as f:
        f.write(b"x" * 1024)
    sub = os.path.join(sandbox, "sub")
    os.makedirs(sub, exist_ok=True)
    f2 = os.path.join(sub, "b.txt")
    with open(f2, "wb") as f:
        f.write(b"y" * 2048)

    res = tools.get_folder_size(sandbox)
    assert res["files"] == 2
    assert res["size_mb"] == round(3072 / (1024**2), 1)
    assert res["truncated"] is False


def test_get_biggest_folders(reset_config_and_log):
    sandbox = reset_config_and_log
    sub1 = os.path.join(sandbox, "downloads")
    os.makedirs(sub1, exist_ok=True)
    with open(os.path.join(sub1, "big.bin"), "wb") as f:
        f.write(b"0" * 10000)

    sub2 = os.path.join(sandbox, "documents")
    os.makedirs(sub2, exist_ok=True)
    with open(os.path.join(sub2, "small.bin"), "wb") as f:
        f.write(b"0" * 1000)

    res = tools.get_biggest_folders(sandbox, top_n=5, depth=2)
    assert len(res["folders"]) == 2
    assert res["folders"][0]["name"] == "downloads"
    assert res["folders"][1]["name"] == "documents"
    assert res["folders"][0]["size_mb"] >= res["folders"][1]["size_mb"]



def test_get_system_status():
    mock_battery = MagicMock(percent=85, power_plugged=True)
    mock_mem = MagicMock(total=16 * (1024**3), used=8 * (1024**3), available=8 * (1024**3), percent=50.0)

    with patch("psutil.sensors_battery", return_value=mock_battery), \
         patch("psutil.cpu_percent", return_value=12.5), \
         patch("psutil.virtual_memory", return_value=mock_mem):
        res = tools.get_system_status()
        assert res["battery"]["percent"] == 85
        assert res["battery"]["power_plugged"] is True
        assert res["cpu_percent"] == 12.5
        assert res["ram"]["total_gb"] == 16.0
        assert res["ram"]["percent"] == 50.0


def test_list_running_apps():
    mock_proc1 = MagicMock()
    mock_proc1.info = {"name": "chrome.exe", "memory_info": MagicMock(rss=500 * 1024 * 1024)}

    mock_proc2 = MagicMock()
    mock_proc2.info = {"name": "notepad.exe", "memory_info": MagicMock(rss=50 * 1024 * 1024)}

    with patch("psutil.process_iter", return_value=[mock_proc1, mock_proc2]):
        res = tools.list_running_apps(limit=10)
        assert len(res["apps"]) == 2
        assert res["apps"][0]["name"] == "chrome.exe"
        assert res["apps"][0]["memory_mb"] == 500.0
        assert res["apps"][1]["name"] == "notepad.exe"
        assert res["apps"][1]["memory_mb"] == 50.0


def test_get_gemini_declarations():
    decls = tools.get_gemini_declarations()
    assert len(decls) == 1
    func_decls = decls[0]["function_declarations"]
    names = [f["name"] for f in func_decls]
    assert "get_current_datetime" in names
    assert "get_disk_space" in names
    assert "get_folder_size" in names
    assert "get_biggest_folders" in names
    assert "get_system_status" in names
    assert "list_running_apps" in names
