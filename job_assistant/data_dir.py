"""Data directory resolver and path security checks for Alfred."""

import os

DEFAULT_DATA_DIR = os.path.realpath(os.path.abspath(os.path.expanduser("~/.alfred")))


def validate_data_dir_path(path: str, repo_root: str | None = None) -> str:
    """Validate that path is not inside a git repo and not inside OneDrive.

    Raises ValueError with a clear reason if invalid.
    Returns normalized absolute path.
    """
    if not path or not isinstance(path, str):
        raise ValueError("ALFRED_DATA_DIR path cannot be empty.")

    norm_path = os.path.realpath(os.path.abspath(path))

    # 1. Check for OneDrive synchronization
    parts = [p.lower() for p in norm_path.replace("\\", "/").split("/")]
    if any("onedrive" in p for p in parts):
        raise ValueError(f"ALFRED_DATA_DIR ({norm_path}) cannot be inside a OneDrive-synced folder.")

    # 2. Check that it is not inside the git repository
    if repo_root is None:
        repo_root = os.path.realpath(os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
    else:
        repo_root = os.path.realpath(os.path.abspath(repo_root))

    try:
        common = os.path.commonpath([norm_path, repo_root])
        if common == repo_root:
            raise ValueError(f"ALFRED_DATA_DIR ({norm_path}) cannot be inside the git repository ({repo_root}).")
    except ValueError as e:
        # On Windows, different drive letters (e.g. C: and D:) raise ValueError: Paths don't have the same drive
        if "cannot be inside" in str(e):
            raise

    return norm_path


def get_data_dir(repo_root: str | None = None) -> str:
    """Resolve, validate, and ensure the Alfred data directory exists."""
    raw = os.getenv("ALFRED_DATA_DIR", "").strip()
    target_path = raw if raw else DEFAULT_DATA_DIR
    validated = validate_data_dir_path(target_path, repo_root=repo_root)
    os.makedirs(validated, exist_ok=True)
    os.makedirs(os.path.join(validated, "resumes"), exist_ok=True)
    os.makedirs(os.path.join(validated, "browser_profiles", "job_assistant"), exist_ok=True)
    return validated


def get_profile_path(data_dir: str | None = None) -> str:
    d = data_dir or get_data_dir()
    return os.path.join(d, "profile.json")


def get_job_matches_path(data_dir: str | None = None) -> str:
    d = data_dir or get_data_dir()
    return os.path.join(d, "job_matches.md")


def get_resumes_dir(data_dir: str | None = None) -> str:
    d = data_dir or get_data_dir()
    return os.path.join(d, "resumes")


def get_browser_profile_dir(data_dir: str | None = None) -> str:
    d = data_dir or get_data_dir()
    return os.path.join(d, "browser_profiles", "job_assistant")
