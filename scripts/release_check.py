"""Check English-language and privacy requirements for repository files."""

import argparse
import os
import re
import stat
import subprocess
import sys
from io import BytesIO
from pathlib import Path
from zipfile import BadZipFile, ZIP_STORED, ZipFile

ROOT = Path(__file__).resolve().parents[1]
CJK = re.compile(
    "[\u1100-\u11ff\u2e80-\u2fff\u3000-\u303f\u3040-\u30ff\u3100-\u31ff"
    "\u3200-\u33ff\u3400-\u4dbf\u4e00-\u9fff\ua960-\ua97f\uac00-\ud7ff"
    "\uf900-\ufaff\uff66-\uff9f\U0001b000-\U0001b16f\U00020000-\U0002fa1f"
    "\U00030000-\U0003347f]"
)
EMAIL = re.compile(
    r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9-]+"
    r"(?:\.[A-Za-z0-9-]+)*\.[A-Za-z][A-Za-z0-9-]+"
)
# GitHub's numeric-ID and legacy personal-account addresses.
GITHUB_NOREPLY = re.compile(
    r"(?:[1-9][0-9]*\+)?(?=[a-z0-9-]{1,39}@)[a-z0-9]+(?:-[a-z0-9]+)*"
    r"@users\.noreply\.github\.com",
    re.ASCII | re.IGNORECASE,
)
EXAMPLE_IDENTITY = "noreply" + "@" + "example.com"
TAGGER_EMAIL = re.compile(r"^tagger .* <([^<>\n]+)> -?[0-9]+ [+-][0-9]{4}$", re.MULTILINE)
LOCAL = re.compile(r"(?:/" + r"Users/|/" + r"home/|[A-Z]:\\Users\\)", flags=re.IGNORECASE)
# Provider-specific token shapes and private key headers. Count matches without
# displaying matching text or attempting to validate the credentials.
CREDENTIAL = re.compile(
    r"-----BEGIN (?:(?:RSA|EC|DSA|OPENSSH|ENCRYPTED) )?PRIVATE KEY-----"
    r"|-----BEGIN PGP PRIVATE KEY BLOCK[-]{5}"
    r"|(?<![A-Za-z0-9_])(?:"
    r"gh[pousr]_[A-Za-z0-9]{36}"
    r"|github_pat_[A-Za-z0-9]{22}_[A-Za-z0-9]{59}"
    r"|glpat-[A-Za-z0-9_-]{20}"
    r"|(?:AKIA|ASIA)[A-Z2-7]{16}"
    r"|AIza[A-Za-z0-9_-]{35}"
    r"|xox[baprs]-[0-9]{8,15}-[A-Za-z0-9-]{12,100}"
    r"|(?:sk|rk)_live_[A-Za-z0-9]{24,99}"
    r"|sk-(?:proj|svcacct)-[A-Za-z0-9_-]{50,200}"
    r")(?![A-Za-z0-9_-])"
)
SCREENSHOT = "docs/gatecurve-report.png"
RELEASE_ARCHIVE = "docs/gatecurve-offline-reports.zip"
ZIP_LIMIT = 2 * 1024 * 1024
ZIP_MEMBERS = {"LICENSE", "README.txt"} | {
    f"{folder}/{name}"
    for folder in ("black", "demo")
    for name in ("workflow.json", "certificate.json", "report.html")
}
ZIP_REPLAY_MEMBERS = ZIP_MEMBERS | {
    "black/plan.json", "black/capture.json", "black/replay.json", "black/provenance.json",
}
ZIP_CURRENT_MEMBERS = ZIP_REPLAY_MEMBERS | {"black/upstream/test.yml", "black/upstream/LICENSE"}
DEVELOPMENT_NOTE = (
    "## Development note\n\n"
    "This project was developed with AI coding assistants under the author's direction; "
    "the author reviewed the code, tests and documentation."
)
REQUIRED = {
    ".github/workflows/ci.yml", ".gitignore", "CHANGELOG.md", "CITATION.cff",
    "CONTRIBUTING.md", "LICENSE", "README.md", SCREENSHOT,
}


def git(*args, input=None):
    return subprocess.check_output(["git", *args], cwd=ROOT, input=input, stderr=subprocess.PIPE)


def check_png(data):
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "expected a PNG image"
    index = 8
    while index + 12 <= len(data):
        size = int.from_bytes(data[index:index + 4], "big")
        chunk = data[index + 4:index + 8]
        index += 12 + size
        if chunk in {b"tEXt", b"zTXt", b"iTXt", b"eXIf"}:
            return "unexpected PNG text or EXIF metadata"
        if chunk == b"IEND" and index == len(data):
            return ""
    return "incomplete PNG image"


def plain_zip_layout(data, entries):
    """Check local headers too, including fields absent from the central directory."""
    offset = 0
    for entry in sorted(entries, key=lambda item: item.header_offset):
        header = data[offset:offset + 30]
        mode = stat.S_IFMT(entry.external_attr >> 16)
        if (
            entry.header_offset != offset or len(header) != 30
            or header[:4] != b"PK\x03\x04" or header[6:8] != b"\0\0"
            or header[28:30] != b"\0\0" or entry.flag_bits
            or entry.compress_type != ZIP_STORED or entry.file_size != entry.compress_size
            or mode not in {0, stat.S_IFREG}
        ):
            return False
        offset += 30 + int.from_bytes(header[26:28], "little") + entry.file_size
    footer = data[-22:]
    directory_size = int.from_bytes(footer[12:16], "little")
    return (
        footer[:4] == b"PK\x05\x06" and footer[4:8] == b"\0" * 4
        and footer[-2:] == b"\0\0"
        and offset == int.from_bytes(footer[16:20], "little")
        and offset + directory_size + 22 == len(data)
    )


def findings(text, private_terms):
    folded = text.casefold()
    return {
        "CJK characters": len(CJK.findall(text)),
        "local paths": len(LOCAL.findall(text)),
        "email addresses": len(EMAIL.findall(text)),
        "private terms": sum(folded.count(term) for term in private_terms),
        "credential patterns": len(CREDENTIAL.findall(text)),
    }


def identity_findings(text, private_terms, identity_fields):
    counts = findings(text, private_terms)
    # Change only the email count. Identity fields still receive every other
    # check, and apparent addresses in names and messages still count.
    counts["email addresses"] -= sum(
        field == EXAMPLE_IDENTITY or GITHUB_NOREPLY.fullmatch(field) is not None
        for field in identity_fields
    )
    return counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--history", action="store_true",
        help="also scan reachable file blobs, historical filenames, commits, and annotated tags",
    )
    options = parser.parse_args()
    filenames = set(git("ls-files", "--cached", "--others", "--exclude-standard", "-z").decode().split("\0"))
    filenames.discard("")
    private_terms = [
        value.strip().casefold()
        for value in os.environ.get("GATECURVE_PRIVATE_TERMS", "").splitlines()
        if value.strip()
    ]
    counts = findings("", private_terms)
    errors = [f"missing release file {name}" for name in sorted(REQUIRED - filenames)]

    def record(label, matches):
        for category, count in matches.items():
            counts[category] += count
            if count:
                errors.append(f"{label}: {count} {category}")

    def scan_binary(label, data):
        record(label, {"credential patterns": len(CREDENTIAL.findall(data.decode("latin-1")))})

    def scan_zip(label, data, *, historical=False):
        if len(data) > ZIP_LIMIT:
            errors.append(f"{label}: ZIP exceeds the 2 MiB scan limit")
            return
        try:
            with ZipFile(BytesIO(data)) as archive:
                entries = archive.infolist()
                names = [entry.orig_filename for entry in entries]
                for name in names:
                    record(f"{label}: ZIP member name", findings(name, private_terms))
                members = set(names)
                allowed_members = (ZIP_MEMBERS, ZIP_REPLAY_MEMBERS, ZIP_CURRENT_MEMBERS) if historical else (ZIP_CURRENT_MEMBERS,)
                if len(names) != len(members) or members not in allowed_members:
                    errors.append(f"{label}: unexpected or duplicate ZIP members")
                    return
                if archive.comment or any(entry.comment or entry.extra for entry in entries):
                    errors.append(f"{label}: unexpected ZIP metadata")
                    return
                if not plain_zip_layout(data, entries):
                    errors.append(f"{label}: unexpected ZIP metadata or layout")
                    return
                for entry in entries:
                    member = archive.read(entry)
                    member_label = f"{label}: ZIP member {entry.filename}"
                    try:
                        text = member.decode("utf-8")
                    except UnicodeDecodeError:
                        errors.append(f"{member_label}: expected UTF-8 text")
                        scan_binary(member_label, member)
                    else:
                        record(member_label, findings(text, private_terms))
        except (BadZipFile, OSError, RuntimeError, UnicodeError, ValueError):
            errors.append(f"{label}: invalid ZIP archive")

    for name in sorted(filenames):
        path = ROOT / name
        name_findings = findings(name, private_terms)
        label = "[redacted file name]" if any(name_findings.values()) else repr(name)
        record(label, name_findings)
        if path.is_symlink() or not path.is_file():
            errors.append(f"{label}: expected a regular file")
            continue

        try:
            with path.open("rb") as stream:
                data = stream.read(ZIP_LIMIT + 1 if name == RELEASE_ARCHIVE else -1)
        except OSError:
            errors.append(f"{label}: could not read file")
            continue
        if name == RELEASE_ARCHIVE:
            scan_zip(label, data)
            continue
        if name == SCREENSHOT:
            issue = check_png(data)
            if issue:
                errors.append(f"{label}: {issue}")
            scan_binary(label, data)
            continue
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            errors.append(f"{label}: expected UTF-8 text")
            scan_binary(label, data)
            continue
        record(label, findings(text, private_terms))
        if name == "README.md" and not text.rstrip().endswith(DEVELOPMENT_NOTE):
            errors.append(f"{label}: missing required final development note")

    summary = f"Scanned {len(filenames)} repository files"
    if options.history:
        if git("rev-parse", "--is-shallow-repository").strip() == b"true":
            errors.append("history scan requires a full Git checkout")
        else:
            objects = git("rev-list", "--all", "--objects", "--no-object-names")
            kinds = git("cat-file", "--batch-check=%(objectname) %(objecttype)", input=objects)
            objects_by_kind = {}
            for oid, kind in (line.split() for line in kinds.decode("ascii").splitlines()):
                objects_by_kind.setdefault(kind, []).append(oid)
            blobs = objects_by_kind.get("blob", [])
            tags = objects_by_kind.get("tag", [])

            trees = set(git("log", "--all", "--format=%T").decode("ascii").splitlines())
            refs = git("for-each-ref", "--format=%(objectname) %(objecttype)").decode("ascii")
            trees.update(oid for oid, kind in map(str.split, refs.splitlines()) if kind == "tree")
            for oid in tags:
                label = f"git annotated tag {oid}"
                tag = git("cat-file", "tag", oid).decode("utf-8", errors="replace")
                header = tag.partition("\n\n")[0]
                taggers = TAGGER_EMAIL.findall(header)
                record(label, identity_findings(tag, private_terms, taggers if len(taggers) == 1 else ()))
                target, target_type = tag.splitlines()[:2]
                if target_type == "type tree":
                    trees.add(target.removeprefix("object "))

            historical_names = set()
            archive_blobs = set()
            for tree in sorted(trees):
                entries = git("ls-tree", "-r", "-z", tree).split(b"\0")
                for entry in filter(None, entries):
                    header, path = entry.split(b"\t", 1)
                    historical_names.add(path)
                    if path == RELEASE_ARCHIVE.encode("ascii"):
                        archive_blobs.add(header.split()[-1].decode("ascii"))
            for path in sorted(historical_names):
                try:
                    name = path.decode("utf-8")
                except UnicodeDecodeError:
                    errors.append("git historical filename: expected UTF-8")
                    name = path.decode("utf-8", errors="replace")
                record("git historical filename [redacted]", findings(name, private_terms))

            for oid in blobs:
                label = f"git blob {oid}"
                if oid in archive_blobs and int(git("cat-file", "-s", oid)) > ZIP_LIMIT:
                    errors.append(f"{label}: ZIP exceeds the 2 MiB scan limit")
                    continue
                data = git("cat-file", "blob", oid)
                if oid in archive_blobs or data.startswith(b"PK\x03\x04"):
                    scan_zip(label, data, historical=True)
                elif data.startswith(b"\x89PNG\r\n\x1a\n"):
                    issue = check_png(data)
                    if issue:
                        errors.append(f"{label}: {issue}")
                    scan_binary(label, data)
                else:
                    try:
                        text = data.decode("utf-8")
                    except UnicodeDecodeError:
                        scan_binary(label, data)
                    else:
                        record(label, findings(text, private_terms))
            history = git("log", "--all", "--format=%an%n%ae%n%cn%n%ce%n%B").decode(
                "utf-8", errors="replace",
            )
            emails = git("log", "--all", "--format=%ae%n%ce").decode("utf-8", errors="replace")
            record("git commit metadata", identity_findings(history, private_terms, emails.splitlines()))
            summary += (
                f", {len(blobs)} unique reachable file blobs, {len(historical_names)} historical "
                f"filenames, {len(tags)} annotated tags, and commit metadata"
            )

    print(summary)
    for category, count in counts.items():
        print(f"{category}: {count}")
    for error in errors:
        print(f"ERROR: {error}")
    return bool(errors)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except subprocess.CalledProcessError as exc:
        print(f"ERROR: git {exc.cmd[1]} failed during release scan", file=sys.stderr)
        raise SystemExit(1) from None
