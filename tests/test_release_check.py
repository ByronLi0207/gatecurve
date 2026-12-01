"""Exercise the release checker against small, real Git histories."""

import base64
import subprocess
import sys
from pathlib import Path
from zipfile import ZipFile, ZipInfo

import pytest


ROOT = Path(__file__).resolve().parents[1]
PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8"
    "/x8AAwMCAO+Wfo0AAAAASUVORK5CYII="
)
ZIP_MEMBERS = {
    "LICENSE",
    "README.txt",
    "black/certificate.json",
    "black/plan.json",
    "black/capture.json",
    "black/replay.json",
    "black/provenance.json",
    "black/upstream/test.yml",
    "black/upstream/LICENSE",
    "black/report.html",
    "black/workflow.json",
    "demo/certificate.json",
    "demo/report.html",
    "demo/workflow.json",
}
PUBLIC_EMAIL_DOMAIN = "users.noreply.github.com"
EXAMPLE_IDENTITY = "noreply" + "@" + "example.com"


def git(repo, *args, email=EXAMPLE_IDENTITY):
    return subprocess.check_output(
        [
            "git", "-c", "user.name={{AUTHOR}}",
            "-c", "user.email=" + email, *args,
        ],
        cwd=repo,
    )


def commit(repo, message, *, email=EXAMPLE_IDENTITY):
    git(repo, "add", "--all")
    git(repo, "commit", "--quiet", "--allow-empty", "-m", message, email=email)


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


def test_history_checks_renamed_and_deleted_paths_on_another_branch(repository):
    original_branch = git(repository, "branch", "--show-current").decode().strip()
    git(repository, "switch", "-c", "retained-history")
    token = "ghp_" + "Abc012" * 6
    renamed = repository / (token + ".txt")
    deleted = repository / "deleted-\u4e00.txt"
    for path in (renamed, deleted):
        path.write_text("Safe file contents.\n", encoding="utf-8")
    commit(repository, "Add fixtures by name")
    renamed.rename(repository / "safe-name.txt")
    deleted.unlink()
    commit(repository, "Rename and remove fixtures")
    git(repository, "switch", original_branch)
    assert scan(repository).returncode == 0

    result = scan(repository, "--history")
    assert result.returncode == 1
    assert "credential patterns: 1" in result.stdout
    assert "CJK characters: 1" in result.stdout
    assert "git historical filename" in result.stdout
    assert token not in result.stdout + result.stderr
    assert deleted.name not in result.stdout + result.stderr


def test_history_checks_annotated_tag_metadata(repository):
    git(repository, "tag", "-a", "safe", "-m", "{{AUTHOR}}")
    clean = scan(repository, "--history")
    assert clean.returncode == 0, clean.stdout + clean.stderr
    assert "email addresses: 0" in clean.stdout

    token = "ghp_" + "Abc012" * 6
    email = "person" + "@" + "example.invalid"
    git(repository, "tag", "-a", "private", "-m", token + "\n" + email)
    result = scan(repository, "--history")
    assert result.returncode == 1
    assert "credential patterns: 1" in result.stdout
    assert "email addresses: 1" in result.stdout
    assert "git annotated tag" in result.stdout
    assert token not in result.stdout + result.stderr
    assert email not in result.stdout + result.stderr


@pytest.mark.parametrize("local", ["Sample-Maintainer", "12345+Sample-Maintainer"])
def test_history_accepts_public_github_commit_and_tag_identities(repository, local):
    address = local + "@" + PUBLIC_EMAIL_DOMAIN
    commit(repository, "Accept a public identity", email=address)
    git(repository, "tag", "-a", "public-identity", "-m", "Identity fixture", email=address)
    result = scan(repository, "--history")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "email addresses: 0" in result.stdout


@pytest.mark.parametrize(("local", "domain"), [
    ("not-a-number+account", PUBLIC_EMAIL_DOMAIN),
    ("0+account", PUBLIC_EMAIL_DOMAIN),
    ("123+account_with_underscore", PUBLIC_EMAIL_DOMAIN),
    ("account--with-double-hyphen", PUBLIC_EMAIL_DOMAIN),
    ("-account", PUBLIC_EMAIL_DOMAIN),
    ("account-", PUBLIC_EMAIL_DOMAIN),
    ("a" * 40, PUBLIC_EMAIL_DOMAIN),
    ("123+account", PUBLIC_EMAIL_DOMAIN + ".invalid"),
    ("123+account", "noreply.github.com"),
])
def test_history_rejects_public_identity_lookalikes(repository, local, domain):
    address = local + "@" + domain
    commit(repository, "Reject an identity lookalike", email=address)
    git(repository, "tag", "-a", "identity-lookalike", "-m", "Identity fixture", email=address)
    result = scan(repository, "--history")
    assert result.returncode == 1
    assert "email addresses: 3" in result.stdout
    assert address not in result.stdout + result.stderr


@pytest.mark.parametrize("address", [EXAMPLE_IDENTITY, "12345+account" + "@" + PUBLIC_EMAIL_DOMAIN])
def test_identity_exceptions_do_not_apply_to_commit_or_tag_messages(repository, address):
    commit(repository, f"Message includes {address}")
    # A line resembling a header inside a tag message is still ordinary content.
    git(repository, "tag", "-a", "content", "-m", f"tagger Fixture <{address}> 1 +0000")
    result = scan(repository, "--history")
    assert result.returncode == 1
    assert "email addresses: 2" in result.stdout
    assert address not in result.stdout + result.stderr


def test_public_identity_is_still_subject_to_private_term_check(repository, monkeypatch):
    term = "example-sensitive-handle"
    address = "12345+" + term + "@" + PUBLIC_EMAIL_DOMAIN
    commit(repository, "Commit fixture", email=address)
    git(repository, "tag", "-a", "named", "-m", "Tag fixture", email=address)
    monkeypatch.setenv("GATECURVE_PRIVATE_TERMS", term)
    result = scan(repository, "--history")
    assert result.returncode == 1
    assert "email addresses: 0" in result.stdout
    assert "private terms: 3" in result.stdout
    assert term not in result.stdout + result.stderr


def write_archive(repository, *, readme="Open a report locally.\n", extra_name=None,
                  archive_comment=b"", entry_comment=b"", entry_extra=b""):
    path = repository / "docs/gatecurve-offline-reports.zip"
    with ZipFile(path, "w") as archive:
        archive.comment = archive_comment
        for name in sorted(ZIP_MEMBERS):
            entry = ZipInfo(name)
            if name == "README.txt":
                entry.comment = entry_comment
                entry.extra = entry_extra
            archive.writestr(entry, readme if name == "README.txt" else "Safe.\n")
        if extra_name:
            archive.writestr(extra_name, "Unexpected member.")
    return path


@pytest.mark.parametrize("address", [EXAMPLE_IDENTITY, "account" + "@" + PUBLIC_EMAIL_DOMAIN])
def test_identity_exceptions_do_not_apply_to_release_contents(repository, address):
    (repository / address).write_text(address, encoding="utf-8")
    write_archive(repository, readme=address)
    result = scan(repository)
    assert result.returncode == 1
    assert "email addresses: 3" in result.stdout
    assert address not in result.stdout + result.stderr


def test_release_archive_accepts_expected_utf8_members(repository):
    write_archive(repository)
    commit(repository, "Keep a clean release archive")
    result = scan(repository, "--history")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "credential patterns: 0" in result.stdout


def test_history_checks_text_inside_a_removed_release_archive(repository):
    token = "ghp_" + "Abc012" * 6
    archive = write_archive(repository, readme="Earlier archive: \u4e00\n" + token)
    commit(repository, "Add an archive fixture")
    archive.unlink()
    commit(repository, "Remove the archive fixture")
    assert scan(repository).returncode == 0

    result = scan(repository, "--history")
    assert result.returncode == 1
    assert "credential patterns: 1" in result.stdout
    assert "CJK characters: 1" in result.stdout
    assert token not in result.stdout + result.stderr


@pytest.mark.parametrize("field", ["archive_comment", "entry_comment", "entry_extra"])
def test_release_archive_rejects_unexpected_metadata(repository, field):
    token = "ghp_" + "Abc012" * 6
    payload = token.encode("ascii")
    if field == "entry_extra":
        payload = b"\xfe\xca" + len(payload).to_bytes(2, "little") + payload
    write_archive(repository, **{field: payload})
    result = scan(repository)
    assert result.returncode == 1
    assert "unexpected ZIP metadata" in result.stdout
    assert token not in result.stdout + result.stderr


def test_release_archive_checks_unexpected_member_names_without_showing_them(repository):
    token = "ghp_" + "Abc012" * 6
    write_archive(repository, extra_name=token + ".txt")
    result = scan(repository)
    assert result.returncode == 1
    assert "unexpected or duplicate ZIP members" in result.stdout
    assert "credential patterns: 1" in result.stdout
    assert token not in result.stdout + result.stderr


def test_release_archive_rejects_trailing_bytes(repository):
    path = write_archive(repository)
    path.write_bytes(path.read_bytes() + b"unexpected trailing bytes")
    result = scan(repository)
    assert result.returncode == 1
    assert "unexpected ZIP metadata or layout" in result.stdout
