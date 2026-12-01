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
EMAIL = re.compile(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
LOCAL = re.compile(r"(?:/" + r"Users/|/" + r"home/|[A-Z]:\\Users\\)", flags=re.IGNORECASE)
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


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT)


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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--history", action="store_true", help="also scan local commit identities and messages")
    options = parser.parse_args()
    filenames = set(git("ls-files", "--cached", "--others", "--exclude-standard", "-z").decode().split("\0"))
    filenames.discard("")
    private_terms = [
        value.strip().casefold()
        for value in os.environ.get("GATECURVE_PRIVATE_TERMS", "").splitlines()
        if value.strip()
    ]
    counts = {"CJK characters": 0, "local paths": 0, "email addresses": 0, "private terms": 0}
    errors = [f"missing release file {name}" for name in sorted(REQUIRED - filenames)]

    def scan(label, text, history=False):
        emails = EMAIL.findall(text)
        if history:
            allowed_email = "noreply" + "@" + "example.com"
            emails = [address for address in emails if address != allowed_email]
        matches = {
            "CJK characters": len(CJK.findall(text)),
            "local paths": len(LOCAL.findall(text)),
            "email addresses": len(emails),
            "private terms": sum(text.casefold().count(term) for term in private_terms),
        }
        for category, count in matches.items():
            counts[category] += count
            if count:
                errors.append(f"{label}: {count} {category}")

    for name in sorted(filenames):
        path = ROOT / name
        scan("file name", name)
        if path.is_symlink() or not path.is_file():
            errors.append(f"{name}: expected a regular file")
            continue

        data = path.read_bytes()
        if name == SCREENSHOT:
            issue = check_png(data)
            if issue:
                errors.append(f"{name}: {issue}")
            continue
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            errors.append(f"{name}: expected UTF-8 text")
            continue
        scan(name, text)
        if name == "README.md" and not text.rstrip().endswith(DEVELOPMENT_NOTE):
            errors.append(f"{name}: missing required final development note")

    if options.history:
        history = git("log", "--all", "--format=%an%n%ae%n%cn%n%ce%n%B").decode("utf-8")
        scan("git history", history, history=True)

    print(f"Scanned {len(filenames)} repository files" + (" and commit metadata" if options.history else ""))
    for category, count in counts.items():
        print(f"{category}: {count}")
    for error in errors:
        print(f"ERROR: {error}")
    return bool(errors)


if __name__ == "__main__":
    raise SystemExit(main())
