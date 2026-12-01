"""Check English-language and privacy requirements for repository files."""

import argparse
import os
import re
import subprocess
from pathlib import Path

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
    return subprocess.check_output(["git", *args], cwd=ROOT, input=input)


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


def findings(text, private_terms, *, commit_metadata=False):
    emails = EMAIL.findall(text)
    if commit_metadata:
        allowed_email = "noreply" + "@" + "example.com"
        emails = [address for address in emails if address != allowed_email]
    folded = text.casefold()
    return {
        "CJK characters": len(CJK.findall(text)),
        "local paths": len(LOCAL.findall(text)),
        "email addresses": len(emails),
        "private terms": sum(folded.count(term) for term in private_terms),
        "credential patterns": len(CREDENTIAL.findall(text)),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--history", action="store_true",
        help="also scan unique reachable file blobs and commit metadata",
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

    for name in sorted(filenames):
        path = ROOT / name
        name_findings = findings(name, private_terms)
        label = "[redacted file name]" if any(name_findings.values()) else repr(name)
        record(label, name_findings)
        if path.is_symlink() or not path.is_file():
            errors.append(f"{label}: expected a regular file")
            continue

        data = path.read_bytes()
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
            blobs = [line.split()[0] for line in kinds.decode("ascii").splitlines()
                     if line.endswith(" blob")]
            for oid in blobs:
                label = f"git blob {oid}"
                data = git("cat-file", "blob", oid)
                if data.startswith(b"\x89PNG\r\n\x1a\n"):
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
            record("git commit metadata", findings(history, private_terms, commit_metadata=True))
            summary += f", {len(blobs)} unique reachable file blobs, and commit metadata"

    print(summary)
    for category, count in counts.items():
        print(f"{category}: {count}")
    for error in errors:
        print(f"ERROR: {error}")
    return bool(errors)


if __name__ == "__main__":
    raise SystemExit(main())
