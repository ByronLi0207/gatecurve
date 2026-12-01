"""Exercise the release checker against small, real Git histories."""

import base64
import subprocess
import sys
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8"
    "/x8AAwMCAO+Wfo0AAAAASUVORK5CYII="
)


def git(repo, *args):
    return subprocess.check_output(
        [
            "git", "-c", "user.name={{AUTHOR}}",
            "-c", "user.email=noreply" + "@" + "example.com", *args,
        ],
        cwd=repo,
    )


def commit(repo, message):
    git(repo, "add", "--all")
    git(repo, "commit", "--quiet", "-m", message)


def scan(repo, *args):
    return subprocess.run(
        [sys.executable, str(repo / "scripts/release_check.py"), *args],
        cwd=repo,
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.fixture
def repository(tmp_path):
    repo = tmp_path / "test-repository"
    repo.mkdir()
    git(repo, "init", "--quiet")
    for name in (".github/workflows/ci.yml", ".gitignore", "CHANGELOG.md",
                 "CITATION.cff", "CONTRIBUTING.md", "LICENSE"):
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("{{AUTHOR}} {{GITHUB_USER}}\n", encoding="utf-8")
    readme = repo / "README.md"
    readme.write_text(
        "## Development note\n\n"
        "This project was developed with AI coding assistants under the author's direction; "
        "the author reviewed the code, tests and documentation.\n",
        encoding="utf-8",
    )
    (repo / "docs").mkdir()
    (repo / "docs/gatecurve-report.png").write_bytes(PNG)
    checker = repo / "scripts/release_check.py"
    checker.parent.mkdir()
    checker.write_bytes((ROOT / "scripts/release_check.py").read_bytes())
    commit(repo, "Initial clean snapshot")
    return repo


def test_clean_history_accepts_placeholders_and_reserved_identity(repository):
    result = scan(repository, "--history")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "credential patterns: 0" in result.stdout
    assert "email addresses: 0" in result.stdout


def test_versioned_npm_dependency_is_not_an_email_address(repository):
    (repository / "command.txt").write_text("npm install tool@1.2.3\n", encoding="utf-8")
    result = scan(repository)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "email addresses: 0" in result.stdout


def test_address_in_file_is_counted_without_disclosing_it(repository):
    address = "person" + "@" + "example.invalid"
    (repository / "contact.txt").write_text(address, encoding="utf-8")
    result = scan(repository)
    assert result.returncode == 1
    assert "email addresses: 1" in result.stdout
    assert address not in result.stdout + result.stderr


def test_credentials_in_current_file_and_filename_are_redacted(repository):
    token = "ghp_" + "Abc012" * 6
    (repository / (token + ".txt")).write_text(token, encoding="utf-8")
    result = scan(repository)
    assert result.returncode == 1
    assert "credential patterns: 2" in result.stdout
    assert token not in result.stdout + result.stderr


def test_history_scans_removed_file_blobs_and_commit_messages(repository):
    token = "github_pat_" + "A" * 22 + "_" + "b" * 59
    note = repository / "previous.txt"
    note.write_text("Earlier text: \u4e00\n" + token, encoding="utf-8")
    commit(repository, "Synthetic fixture " + token)
    note.unlink()
    commit(repository, "Remove synthetic fixture")
    assert scan(repository).returncode == 0

    result = scan(repository, "--history")
    assert result.returncode == 1
    assert "credential patterns: 2" in result.stdout
    assert "CJK characters: 1" in result.stdout
    assert "unique reachable file blobs" in result.stdout
    assert token not in result.stdout + result.stderr


def test_history_requires_a_full_checkout(repository, tmp_path):
    shallow = tmp_path / "shallow"
    git(repository, "clone", "--quiet", "--depth=1", repository.as_uri(), str(shallow))
    result = scan(shallow, "--history")
    assert result.returncode == 1
    assert "full Git checkout" in result.stdout
