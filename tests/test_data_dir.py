"""Tests for ALFRED_DATA_DIR resolution and security checks."""

import os
import pytest
from job_assistant import data_dir


def test_valid_external_data_dir(tmp_path):
    external_dir = str(tmp_path / "custom_alfred")
    fake_repo = str(tmp_path / "repo")
    os.makedirs(fake_repo, exist_ok=True)

    validated = data_dir.validate_data_dir_path(external_dir, repo_root=fake_repo)
    assert validated == os.path.realpath(os.path.abspath(external_dir))


def test_rejects_data_dir_inside_git_repo(tmp_path):
    fake_repo = str(tmp_path / "my_project")
    inside_dir = str(tmp_path / "my_project" / "data" / "alfred")
    os.makedirs(inside_dir, exist_ok=True)

    with pytest.raises(ValueError, match="cannot be inside the git repository"):
        data_dir.validate_data_dir_path(inside_dir, repo_root=fake_repo)


def test_rejects_data_dir_equal_to_git_repo(tmp_path):
    fake_repo = str(tmp_path / "my_project")
    os.makedirs(fake_repo, exist_ok=True)

    with pytest.raises(ValueError, match="cannot be inside the git repository"):
        data_dir.validate_data_dir_path(fake_repo, repo_root=fake_repo)


def test_rejects_onedrive_synced_directory(tmp_path):
    onedrive_dir = str(tmp_path / "OneDrive" / "alfred_data")
    fake_repo = str(tmp_path / "repo")
    os.makedirs(fake_repo, exist_ok=True)

    with pytest.raises(ValueError, match="cannot be inside a OneDrive-synced folder"):
        data_dir.validate_data_dir_path(onedrive_dir, repo_root=fake_repo)


def test_rejects_empty_data_dir_path():
    with pytest.raises(ValueError, match="path cannot be empty"):
        data_dir.validate_data_dir_path("")


def test_get_data_dir_creates_subdirectories(tmp_path, monkeypatch):
    target = str(tmp_path / "valid_alfred_dir")
    fake_repo = str(tmp_path / "unrelated_repo")
    os.makedirs(fake_repo, exist_ok=True)

    monkeypatch.setenv("ALFRED_DATA_DIR", target)
    resolved = data_dir.get_data_dir(repo_root=fake_repo)

    assert os.path.isdir(resolved)
    assert os.path.isdir(os.path.join(resolved, "resumes"))
    assert os.path.isdir(os.path.join(resolved, "browser_profiles", "job_assistant"))

    assert data_dir.get_profile_path(resolved) == os.path.join(resolved, "profile.json")
    assert data_dir.get_job_matches_path(resolved) == os.path.join(resolved, "job_matches.md")
    assert data_dir.get_resumes_dir(resolved) == os.path.join(resolved, "resumes")
    assert data_dir.get_browser_profile_dir(resolved) == os.path.join(resolved, "browser_profiles", "job_assistant")
    assert data_dir.get_screenshots_dir(resolved) == os.path.join(resolved, "Screenshots")
    if os.name == "nt" and os.path.isdir("D:\\"):
        assert data_dir.DEFAULT_DATA_DIR.upper().startswith("D:\\")
