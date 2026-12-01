"""Fail when private data is tracked by git, by name or by content.

A line that legitimately needs to look like private data (for example a security
contact address) can opt out of the content scan by carrying the marker
``hygiene: allow``. Tracked blobs are read from the object database, by object id,
which is what a commit would contain; working copies that differ from the index are
scanned as well. ``--untracked`` runs the same checks over the files git would add, so a
stray database or export is caught before it is committed, while ignored paths --
``.data/``, ``reference/`` and the rest of ``.gitignore`` -- stay outside that scan. The
check needs a git working tree: outside one it stops with a message instead of guessing
which files to read. Symbolic links are reported and never opened, and content is
streamed, so an incomplete read fails the check instead of passing it.

The scan knows a data file by name, and the content rules cover what a name cannot: a
private key block, a cloud or chat token, an assigned ``HEALTH_INFO_*``-style secret, an
absolute host path and an e-mail address that is not an example domain.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from collections.abc import Iterable
from pathlib import Path, PurePosixPath
from typing import BinaryIO

SYMLINK_MODE = "120000"
ALLOWED_PATHS = frozenset({".env.example"})
BAD_SUFFIXES = (
    ".7z",
    ".bak",
    ".backup",
    ".csv",
    ".db",
    ".dump",
    ".env",
    ".gz",
    ".json",
    ".key",
    ".ndjson",
    ".p12",
    ".parquet",
    ".pdf",
    ".pem",
    ".rar",
    ".sql",
    ".sqlite",
    ".sqlite3",
    ".tar",
    ".tgz",
    ".tsv",
    ".xlsx",
    ".zip",
)
PRIVATE_DIRECTORIES = frozenset({"reference"})
MAX_SCAN_BYTES = 2 * 1024 * 1024
BLOCK_BYTES = 64 * 1024
ALLOW_MARKER = "hygiene: allow"
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
PNG_METADATA_CHUNKS = frozenset({b"tEXt", b"iTXt", b"zTXt", b"eXIf"})
JPEG_EXIF_MARKER = b"Exif\x00\x00"
EXEMPT_EMAIL_DOMAINS = frozenset({"example.com", "example.org", "example.net"})
EMAIL_CANDIDATE = re.compile(r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+")
TRAILING_PUNCTUATION = ".,;:!?)]}\"'>"
MAX_LOCAL_PART = 64
MAX_DOMAIN = 255
ASSIGNED_SECRET_LABEL = "assigned secret"
# A value that names itself a placeholder is not a secret: the development and test
# settings carry such keys on purpose, and the ``hygiene: allow`` marker cannot be added to
# a line this guard does not own. ``health_info.settings.production`` keeps the same list,
# so a key the settings refuse is a key this guard excuses; a test holds the two together.
PLACEHOLDER_MARKERS = (
    "changeme",
    "development-only",
    "django-insecure",
    "example",
    "not-for-real",
    "placeholder",
    "synthetic",
)
# The name can be prefixed (HEALTH_INFO_SECRET_KEY) or bare (secret_key), and the value can
# be quoted or not, base64-padded or a token_urlsafe string. A dot is deliberately not part
# of the value: it would turn a dotted expression into a "secret", and a real value only
# needs its first 32 characters recognised.
ASSIGNED_SECRET = re.compile(
    r"""(?ix)
    [A-Za-z0-9_-]* (?: secret[_-]?key | api[_-]?key | token | password ) [A-Za-z0-9_-]*
    \s* [:=] \s*
    (?P<value> ["']? [A-Za-z0-9_\-/+=]{32,} ["']? )
    """
)

CONTENT_PATTERNS = (
    ("private key block", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("AWS access key", re.compile(r"AKIA[0-9A-Z]{16}")),
    (
        "GitHub token",
        re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{20,})"),
    ),
    ("Slack token", re.compile(r"xox[baprs]-[A-Za-z0-9-]{10,}")),
    (
        "absolute host path",
        re.compile(
            r"(?:[A-Za-z]:\\Users\\|/Users/[A-Za-z]|/home/(?!developer\b)[A-Za-z]|/(?:root|srv|mnt)/)"
        ),
    ),
)


class GitUnavailable(Exception):
    """The scan cannot finish, so it must not pretend the tree is clean."""


def is_violation(path: str) -> bool:
    if path in ALLOWED_PATHS:
        return False
    candidate = PurePosixPath(path)
    if any(part in PRIVATE_DIRECTORIES for part in candidate.parts):
        return True
    name = candidate.name.lower()
    if name.startswith(".env"):
        return True
    if ".db-" in name or ".sqlite-" in name or ".sqlite3-" in name:
        return True
    return name.endswith(BAD_SUFFIXES)


def find_violations(paths: Iterable[str]) -> list[str]:
    return sorted(path for path in paths if is_violation(path))


def skip_bytes(stream: BinaryIO, count: int) -> None:
    remaining = count
    while remaining > 0:
        block = stream.read(min(BLOCK_BYTES, remaining))
        if not block:
            return
        remaining -= len(block)


def png_metadata_findings(path: str, stream: BinaryIO) -> list[str]:
    findings = []
    if stream.read(len(PNG_SIGNATURE)) != PNG_SIGNATURE:
        return findings
    while True:
        header = stream.read(8)
        if len(header) < 8:
            return findings
        length = int.from_bytes(header[:4], "big")
        chunk_type = header[4:8]
        if chunk_type in PNG_METADATA_CHUNKS:
            findings.append(f"{path}: PNG {chunk_type.decode('latin-1')} metadata chunk")
        if chunk_type == b"IEND":
            return findings
        skip_bytes(stream, length + 4)


def jpeg_metadata_findings(path: str, stream: BinaryIO) -> list[str]:
    overlap = b""
    while True:
        block = stream.read(BLOCK_BYTES)
        if not block:
            return []
        window = overlap + block
        if JPEG_EXIF_MARKER in window:
            return [f"{path}: JPEG Exif metadata"]
        overlap = window[-(len(JPEG_EXIF_MARKER) - 1) :]


def is_reportable_email(candidate: str) -> bool:
    local, _, domain = candidate.partition("@")
    domain = domain.strip(".")
    if not local or not domain:
        return False
    if len(local) > MAX_LOCAL_PART or len(domain) > MAX_DOMAIN:
        return False
    if "." not in domain:
        return False
    tld = domain.rsplit(".", 1)[-1]
    if len(tld) < 2 or not tld.isalpha():
        return False
    return domain.lower() not in EXEMPT_EMAIL_DOMAINS


def has_reportable_email(text: str) -> bool:
    for match in EMAIL_CANDIDATE.finditer(text):
        candidate = match.group(0).rstrip(TRAILING_PUNCTUATION)
        if is_reportable_email(candidate):
            return True
    return False


def is_placeholder(value: str) -> bool:
    """A value that announces itself as a placeholder, not a secret."""
    lowered = value.lower()
    return any(marker in lowered for marker in PLACEHOLDER_MARKERS)


def has_assigned_secret(variants: Iterable[str]) -> bool:
    """A long value assigned to a secret-shaped name, unless the value is a placeholder."""
    for variant in variants:
        for match in ASSIGNED_SECRET.finditer(variant):
            if not is_placeholder(match.group("value")):
                return True
    return False


def line_findings(path: str, line_number: int, line: bytes) -> list[str]:
    text = line.decode("utf-8-sig", errors="ignore")
    if ALLOW_MARKER in text:
        return []
    findings = []
    variants = [text, text.replace('"', "")] if '"' in text else [text]
    for label, pattern in CONTENT_PATTERNS:
        if any(pattern.search(variant) for variant in variants):
            findings.append(f"{path}:{line_number}: {label}")
    if has_assigned_secret(variants):
        findings.append(f"{path}:{line_number}: {ASSIGNED_SECRET_LABEL}")
    if has_reportable_email(text):
        findings.append(f"{path}:{line_number}: email address")
    return findings


def text_findings(path: str, stream: BinaryIO) -> list[str]:
    findings = []
    line_number = 1
    pending = b""
    over_long = False
    while True:
        block = stream.read(BLOCK_BYTES)
        if not block:
            break
        pending += block
        while True:
            newline = pending.find(b"\n")
            if newline < 0:
                break
            line = pending[:newline]
            pending = pending[newline + 1 :]
            if over_long or len(line) > MAX_SCAN_BYTES:
                findings.append(f"{path}:{line_number}: content too long to scan")
            else:
                findings.extend(line_findings(path, line_number, line))
            over_long = False
            line_number += 1
        if len(pending) > MAX_SCAN_BYTES:
            over_long = True
            pending = b""
    if over_long or len(pending) > MAX_SCAN_BYTES:
        findings.append(f"{path}:{line_number}: content too long to scan")
    elif pending:
        findings.extend(line_findings(path, line_number, pending))
    return findings


def scan_stream(path: str, stream: BinaryIO) -> list[str]:
    name = PurePosixPath(path).name.lower()
    if name.endswith(".png"):
        return png_metadata_findings(path, stream)
    if name.endswith((".jpg", ".jpeg")):
        return jpeg_metadata_findings(path, stream)
    return text_findings(path, stream)


def working_copy_findings(path: str) -> list[str]:
    candidate = Path(path)
    if candidate.is_symlink():
        return [f"{path}: symbolic link not inspected"]
    try:
        with candidate.open("rb") as stream:
            return scan_stream(path, stream)
    except OSError as error:
        return [f"{path}: cannot be inspected ({error.strerror or error})"]


def content_violations(paths: Iterable[str]) -> list[str]:
    findings = []
    for path in paths:
        findings.extend(working_copy_findings(path))
    return findings


class BlobStream:
    """Expose exactly ``size`` bytes of one object, then whatever is left is skipped."""

    def __init__(self, stream: BinaryIO, size: int) -> None:
        self._stream = stream
        self.remaining = size

    def read(self, count: int = -1) -> bytes:
        if self.remaining <= 0:
            return b""
        if count < 0 or count > self.remaining:
            count = self.remaining
        data = self._stream.read(count)
        self.remaining -= len(data)
        return data

    def drain(self) -> None:
        skip_bytes(self, self.remaining)


class BlobReader:
    """Request one object at a time and require every response to be complete."""

    def __init__(self, stdin: BinaryIO, stdout: BinaryIO) -> None:
        self._stdin = stdin
        self._stdout = stdout

    def request(self, oid: str) -> BlobStream | None:
        try:
            self._stdin.write(f"{oid}\n".encode())
            self._stdin.flush()
        except OSError as error:
            raise GitUnavailable(f"git cat-file stopped accepting requests: {error}") from error
        header = self._stdout.readline()
        if not header:
            raise GitUnavailable("git cat-file stopped before answering every request")
        parts = header.split()
        if len(parts) < 3:
            return None
        return BlobStream(self._stdout, int(parts[2]))

    def finish(self, stream: BlobStream) -> None:
        stream.drain()
        if stream.remaining or self._stdout.readline() != b"\n":
            raise GitUnavailable("git cat-file returned a truncated object")


class GitBlobs:
    def __init__(self) -> None:
        try:
            self._process = subprocess.Popen(
                ["git", "cat-file", "--batch"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
        except FileNotFoundError as error:
            raise GitUnavailable(
                "git is not installed, so the scan cannot read the committed content."
            ) from error
        if self._process.stdin is None or self._process.stdout is None:
            raise GitUnavailable("git cat-file could not be started.")
        self._reader = BlobReader(self._process.stdin, self._process.stdout)

    def request(self, oid: str) -> BlobStream | None:
        return self._reader.request(oid)

    def finish(self, stream: BlobStream) -> None:
        self._reader.finish(stream)

    def close(self) -> None:
        if self._process.stdin is not None:
            self._process.stdin.close()
        if self._process.stdout is not None:
            while self._process.stdout.read(BLOCK_BYTES):
                pass
        returncode = self._process.wait()
        if returncode != 0:
            detail = b""
            if self._process.stderr is not None:
                detail = self._process.stderr.read()
            raise GitUnavailable(
                f"git cat-file exited with {returncode}: {detail.decode(errors='replace').strip()}"
            )


def git_bytes(*arguments: str) -> bytes:
    try:
        result = subprocess.run(["git", *arguments], capture_output=True, check=True)
    except FileNotFoundError as error:
        raise GitUnavailable(
            "git is not installed, so the scan cannot list the files to check."
        ) from error
    except subprocess.CalledProcessError as error:
        detail = error.stderr.decode(errors="replace").strip()
        raise GitUnavailable(f"git {arguments[0]} failed: {detail}") from error
    return result.stdout


def git_files(*arguments: str) -> list[str]:
    return [entry.decode() for entry in git_bytes(*arguments).split(b"\0") if entry]


def index_entries() -> list[tuple[str, str, str]]:
    entries = []
    for record in git_bytes("ls-files", "--stage", "-z").split(b"\0"):
        if not record:
            continue
        meta, _, path = record.partition(b"\t")
        mode, oid, _stage = meta.split()
        entries.append((mode.decode(), oid.decode(), path.decode()))
    return entries


def tracked_files() -> list[str]:
    return [path for _mode, _oid, path in index_entries()]


def dirty_tracked_files() -> list[str]:
    records = [record for record in git_bytes("status", "--porcelain", "-z").split(b"\0") if record]
    paths = []
    index = 0
    while index < len(records):
        record = records[index].decode(errors="replace")
        status, path = record[:2], record[3:]
        index += 1
        if "R" in status or "C" in status:
            index += 1
        if "??" in status or "D" in status:
            continue
        paths.append(path)
    return paths


def require_work_tree() -> None:
    try:
        inside = subprocess.run(
            ["git", "rev-parse", "--is-inside-work-tree"],
            capture_output=True,
            check=False,
        )
    except FileNotFoundError as error:
        raise GitUnavailable(
            "git is not installed, so the scan cannot list the files to check."
        ) from error
    if inside.returncode != 0 or inside.stdout.strip() != b"true":
        raise GitUnavailable(
            "this is not a git working tree, so there are no files the scan can list. "
            "Run the check from a checkout of the repository."
        )


def candidate_files() -> list[str]:
    require_work_tree()
    return tracked_files()


def untracked_files() -> list[str]:
    return git_files("ls-files", "--others", "--exclude-standard", "-z")


def index_scan() -> tuple[list[str], list[str]]:
    require_work_tree()
    entries = index_entries()
    violations = find_violations(path for _mode, _oid, path in entries)
    findings = [
        f"{path}: symbolic link not inspected"
        for mode, _oid, path in entries
        if mode == SYMLINK_MODE
    ]
    links = {path for mode, _oid, path in entries if mode == SYMLINK_MODE}
    blobs = GitBlobs()
    try:
        for _mode, oid, path in entries:
            if path in links:
                continue
            stream = blobs.request(oid)
            if stream is None:
                raise GitUnavailable(f"{path} is not in the object database")
            findings.extend(scan_stream(path, stream))
            blobs.finish(stream)
    finally:
        blobs.close()
    for path in dirty_tracked_files():
        findings.extend(working_copy_findings(path))
    return violations, findings


def untracked_scan() -> tuple[list[str], list[str]]:
    paths = untracked_files()
    return find_violations(paths), content_violations(paths)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Fail when private data is present by file name or by content."
    )
    parser.add_argument(
        "--untracked",
        action="store_true",
        help="scan files git would add (untracked, ignored paths excluded) instead of the "
        "tracked tree",
    )
    arguments = parser.parse_args(argv)

    if arguments.untracked:
        scope = "untracked"
        scan = untracked_scan
    else:
        scope = "tracked"
        scan = index_scan

    try:
        violations, findings = scan()
    except (GitUnavailable, OSError) as error:
        print(f"Hygiene check cannot run: {error}", file=sys.stderr)
        return 2

    if violations:
        print(f"{scope.capitalize()} private-data files found:")
        for path in violations:
            print(f"  {path}")
    if findings:
        print(f"Private data found in {scope} file contents:")
        for finding in findings:
            print(f"  {finding}")
    if violations or findings:
        return 1
    print(f"Hygiene check passed: no private-data files or content are {scope}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
