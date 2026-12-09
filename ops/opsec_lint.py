#!/usr/bin/env python3
"""opsec-lint: reject content that could identify the operator.

Scans tracked files (or given paths, or the git index) and, optionally, the
metadata of a range of commits. Standard library only; Python 3.11.

Rules
  home_path        absolute home directories (macOS, Linux, Windows)
  conda_prefix     a YAML ``prefix:`` line, as written by ``conda env export``
  hostname         personal or private hostnames: mDNS/LAN suffixes, default
                   machine names, ``user@host:`` prompts, private IPv4,
                   academic domains not in the allowlist
  email            any email that is not a noreply or reserved address
  image_metadata   EXIF, XMP, IPTC, comments or text chunks inside images
  pdf_metadata     Author, Creator, dates, XMP or embedded file names in PDFs
  denylist         a word from the private denylist (never stored in the repo)
  commit_identity  commit author/committer email is not noreply
  commit_timezone  commit date is not in UTC (offset leaks location)

Denylist: newline- or comma-separated words in env ``OPSEC_DENYLIST`` or in the
file named by env ``OPSEC_DENYLIST_FILE``. Matching is case-insensitive on word
boundaries. Denylist hits are reported without the matched text so CI logs do
not repeat the secret.

Suppression: put ``opsec-lint: allow=<rule>[,<rule>]`` on the same line. The
``denylist`` rule cannot be suppressed inline.

Exit status: 0 clean, 1 findings, 2 usage or configuration error.
"""
from __future__ import annotations

import argparse
import dataclasses
import ipaddress
import os
import re
import struct
import subprocess
import sys
import zlib
from pathlib import Path
from typing import Iterable, Iterator

MAX_TEXT_BYTES = 8 * 1024 * 1024
PDF_MAX_STREAM = 16 * 1024 * 1024

IMAGE_EXT = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".tif", ".tiff", ".heic", ".heif", ".avif"}
PDF_EXT = {".pdf"}
# Binary formats that are skipped (no text, no metadata scan).
SKIP_EXT = {".npy", ".npz", ".fits", ".fit", ".gz", ".bz2", ".xz", ".zip", ".tar", ".h5", ".hdf5",
            ".pkl", ".so", ".dylib", ".whl", ".ico", ".woff", ".woff2", ".ttf", ".otf"}

ALLOW_PRAGMA = re.compile(r"opsec-lint:\s*allow=([a-z_,\s]+)")

# --- text rules -------------------------------------------------------------

HOME_PATH = re.compile(
    r"(?<![\w.])(?:"
    r"/(?:Users|home)/(?!\$|\{|<|\*|USER\b|user\b|runner\b|username\b|you\b|me\b)[A-Za-z0-9._-]+"
    r"|/var/home/[A-Za-z0-9._-]+"
    r"|[A-Za-z]:\\+(?:Users|Documents and Settings)\\+(?!%|\$|<|USER\b|user\b|username\b|Public\b)[A-Za-z0-9._ -]+"
    r")"
)
CONDA_PREFIX = re.compile(r"^\s*prefix:\s*\S")

PRIVATE_SUFFIX = re.compile(
    r"(?<![\w.])(?!(?:threading|self|cls|this)\.)[A-Za-z0-9][A-Za-z0-9-]*(?:\.[A-Za-z0-9-]+)*"
    r"\.(?:local|lan|localdomain|internal|intranet|corp|home\.arpa)\b(?![.\w-])(?!\s*[(\[=])",
    re.IGNORECASE,
)
MACHINE_NAME = re.compile(
    r"\b[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*-(?:MacBook(?:-(?:Pro|Air))?|MBP|MBA|iMac(?:-Pro)?|Mac-mini|Mac-Studio)(?:-\d+)?\b"
    r"|\b(?:DESKTOP|LAPTOP)-[A-Z0-9]{6,}\b"
)
USER_AT_HOST = re.compile(
    r"(?:"
    r"\b(?!git@)[a-z_][a-z0-9_.-]*@[A-Za-z0-9][A-Za-z0-9.-]*:(?:~|/)"  # shell prompt or scp target
    r"|\[[a-z_][a-z0-9_.-]*@[A-Za-z0-9][A-Za-z0-9.-]*\s[^\]]*\][$#%]"  # bracketed shell prompt
    r"|\bssh\s+(?:-\S+\s+(?:\d+\s+)?)*(?!git@)[a-z_][a-z0-9_.-]*@[A-Za-z0-9][A-Za-z0-9.-]+"  # ssh to a named host
    r")"
)
ACADEMIC_HOST = re.compile(
    r"\b(?:[A-Za-z0-9-]+\.)+(?:edu|ac\.[a-z]{2}|edu\.[a-z]{2})\b",
    re.IGNORECASE,
)
IPV4 = re.compile(r"(?<![\d.])(\d{1,3}(?:\.\d{1,3}){3})(?![\d.])")
EMAIL = re.compile(r"(?<![\w.+-])([A-Za-z0-9._%+-]+)@((?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,})\b")

RESERVED_DOMAINS = ("example.com", "example.org", "example.net")
RESERVED_TLDS = (".invalid", ".test", ".example", ".localhost")
NOREPLY_LOCAL = {"noreply", "no-reply", "git"}


def email_allowed(local: str, domain: str) -> bool:
    d = domain.lower()
    if local.lower() in NOREPLY_LOCAL:
        return True
    if "noreply" in d:
        return True
    if d in RESERVED_DOMAINS or any(d.endswith("." + r) for r in RESERVED_DOMAINS):
        return True
    return d.endswith(RESERVED_TLDS)


@dataclasses.dataclass(frozen=True)
class Finding:
    path: str
    line: int
    rule: str
    message: str

    def text(self) -> str:
        return f"{self.path}:{self.line}: {self.rule}: {self.message}"

    def github(self) -> str:
        msg = self.message.replace("%", "%25").replace("\n", "%0A")
        return f"::error file={self.path},line={max(self.line, 1)},title=opsec-lint {self.rule}::{msg}"


def _mask(s: str) -> str:
    if len(s) <= 4:
        return "*" * len(s)
    return s[:2] + "*" * (len(s) - 4) + s[-2:]


class Linter:
    def __init__(self, denylist: Iterable[str] = (), allow_hosts: Iterable[str] = ()):
        words = sorted({w.strip() for w in denylist if w.strip()}, key=str.lower)
        self.denylist = words
        self._deny_re = (
            re.compile(r"(?<![A-Za-z0-9])(?:" + "|".join(re.escape(w) for w in words) + r")(?![A-Za-z0-9])", re.IGNORECASE)
            if words else None
        )
        self.allow_hosts = tuple(h.strip().lower().lstrip(".") for h in allow_hosts if h.strip())

    # -- helpers --
    def _host_allowed(self, host: str) -> bool:
        h = host.lower().rstrip(".")
        return any(h == a or h.endswith("." + a) for a in self.allow_hosts)

    def denylist_hits(self, text: str) -> int:
        if not self._deny_re:
            return 0
        return len(self._deny_re.findall(text))

    # -- text --
    def lint_line(self, path: str, lineno: int, line: str, *, path_only: bool = False) -> list[Finding]:
        out: list[Finding] = []
        allowed: set[str] = set()
        m = ALLOW_PRAGMA.search(line)
        if m:
            allowed = {r.strip() for r in m.group(1).split(",") if r.strip()}

        def add(rule: str, msg: str) -> None:
            if rule in allowed and rule != "denylist":
                return
            out.append(Finding(path, lineno, rule, msg))

        for mm in HOME_PATH.finditer(line):
            add("home_path", f"absolute home path {_mask(mm.group(0))!r}; use a relative path or ~")
        if not path_only and CONDA_PREFIX.search(line):
            add("conda_prefix", "conda 'prefix:' line; export with 'conda env export --no-builds | grep -v ^prefix:'")
        for mm in PRIVATE_SUFFIX.finditer(line):
            add("hostname", f"private/LAN hostname {_mask(mm.group(0))!r}")
        for mm in MACHINE_NAME.finditer(line):
            add("hostname", f"default machine name {_mask(mm.group(0))!r}")
        for mm in USER_AT_HOST.finditer(line):
            add("hostname", f"user@host form {_mask(mm.group(0))!r}")
        for mm in ACADEMIC_HOST.finditer(line):
            host = mm.group(0)
            if "@" in line[max(0, mm.start() - 1):mm.start()]:
                continue  # reported by the email rule
            if not self._host_allowed(host):
                add("hostname", f"institutional host {_mask(host)!r}; add public data hosts to ops/opsec_allow_hosts.txt")
        for mm in IPV4.finditer(line):
            try:
                ip = ipaddress.IPv4Address(mm.group(1))
            except ValueError:
                continue
            if ip.is_private and not ip.is_loopback and str(ip) != "0.0.0.0":
                add("hostname", f"private IP address {_mask(str(ip))!r}")
        for mm in EMAIL.finditer(line):
            local, domain = mm.group(1), mm.group(2)
            if not email_allowed(local, domain):
                add("email", f"email {_mask(mm.group(0))!r}; only noreply or reserved (.invalid, example.com) addresses are allowed")
        n = self.denylist_hits(line)
        if n:
            add("denylist", f"{n} private denylist match(es) (text withheld)")
        return out

    def lint_text(self, path: str, text: str) -> list[Finding]:
        out: list[Finding] = []
        for i, line in enumerate(text.splitlines(), 1):
            out.extend(self.lint_line(path, i, line))
        return out

    def lint_path_name(self, path: str) -> list[Finding]:
        return [f for f in self.lint_line(path, 0, path, path_only=True) if f.rule in {"home_path", "hostname", "email", "denylist"}]

    # -- binaries --
    def lint_bytes(self, path: str, data: bytes) -> list[Finding]:
        ext = Path(path).suffix.lower()
        out = self.lint_path_name(path)
        if ext in IMAGE_EXT:
            for msg in image_metadata(data, ext):
                out.append(Finding(path, 0, "image_metadata", msg))
            return out
        if ext in PDF_EXT:
            meta_msgs, texts = pdf_metadata(data)
            for msg in meta_msgs:
                out.append(Finding(path, 0, "pdf_metadata", msg))
            for t in texts:  # also catch paths/hosts/denylist inside PDF dictionaries
                for f in self.lint_text(path, t):
                    out.append(dataclasses.replace(f, line=0))
            return out
        if ext in SKIP_EXT or len(data) > MAX_TEXT_BYTES:
            return out
        if b"\x00" in data[:8192]:
            return out  # opaque binary
        return out + self.lint_text(path, data.decode("utf-8", errors="replace"))


# --- image metadata -----------------------------------------------------------

def image_metadata(data: bytes, ext: str) -> list[str]:
    if data[:3] == b"\xff\xd8\xff":
        return _jpeg_meta(data)
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return _png_meta(data)
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return _gif_meta(data)
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return _webp_meta(data)
    return [f"image format {ext} cannot be checked for metadata; convert to PNG without metadata"]


def _jpeg_meta(data: bytes) -> list[str]:
    msgs: list[str] = []
    i = 2
    n = len(data)
    while i + 4 <= n:
        if data[i] != 0xFF:
            break
        marker = data[i + 1]
        if marker in (0xD9, 0xDA):  # EOI / start of scan
            break
        if 0xD0 <= marker <= 0xD7 or marker == 0x01:
            i += 2
            continue
        (seglen,) = struct.unpack(">H", data[i + 2:i + 4])
        body = data[i + 4:i + 2 + seglen]
        if marker == 0xE1 and body.startswith(b"Exif\x00"):
            msgs.append("JPEG has an EXIF block")
        elif marker == 0xE1 and b"ns.adobe.com/xap" in body[:64]:
            msgs.append("JPEG has an XMP block")
        elif marker == 0xED:
            msgs.append("JPEG has a Photoshop/IPTC block")
        elif marker == 0xFE:
            msgs.append("JPEG has a comment block")
        i += 2 + seglen
    return msgs


PNG_META_CHUNKS = {b"eXIf": "EXIF", b"tEXt": "text", b"zTXt": "compressed text", b"iTXt": "international text", b"tIME": "timestamp"}


def _png_meta(data: bytes) -> list[str]:
    msgs: list[str] = []
    i = 8
    while i + 8 <= len(data):
        length, ctype = struct.unpack(">I4s", data[i:i + 8])
        body = data[i + 8:i + 8 + length]
        if ctype in PNG_META_CHUNKS:
            key = body.split(b"\x00", 1)[0].decode("latin-1", "replace")[:40] if ctype in (b"tEXt", b"zTXt", b"iTXt") else ""
            label = f" ({key})" if key else ""
            msgs.append(f"PNG has a {PNG_META_CHUNKS[ctype]} chunk{label}")
        if ctype == b"IEND":
            break
        i += 12 + length
    return msgs


def _gif_meta(data: bytes) -> list[str]:
    msgs = []
    if b"\x21\xfe" in data:
        msgs.append("GIF has a comment extension")
    if b"XMP DataXMP" in data:
        msgs.append("GIF has an XMP block")
    return msgs


def _webp_meta(data: bytes) -> list[str]:
    msgs = []
    i = 12
    while i + 8 <= len(data):
        ctype, length = data[i:i + 4], struct.unpack("<I", data[i + 4:i + 8])[0]
        if ctype == b"EXIF":
            msgs.append("WebP has an EXIF chunk")
        elif ctype == b"XMP ":
            msgs.append("WebP has an XMP chunk")
        i += 8 + length + (length & 1)
    return msgs


# --- PDF metadata -------------------------------------------------------------

PDF_INFO_KEYS = ("Author", "Creator", "Title", "Subject", "Keywords", "CreationDate", "ModDate")
PDF_KEY_RE = re.compile(rb"/(" + b"|".join(k.encode() for k in PDF_INFO_KEYS) + rb")\s*(\((?:\\.|[^\\)])*\)|<[0-9A-Fa-f\s]*>)")
PDF_STREAM_RE = re.compile(rb"stream\r?\n")


def _pdf_chunks(data: bytes) -> Iterator[bytes]:
    yield data
    for m in PDF_STREAM_RE.finditer(data):
        start = m.end()
        end = data.find(b"endstream", start)
        if end < 0 or end - start > PDF_MAX_STREAM:
            continue
        try:
            yield zlib.decompressobj().decompress(data[start:end], PDF_MAX_STREAM)
        except zlib.error:
            continue


def pdf_metadata(data: bytes) -> tuple[list[str], list[str]]:
    msgs: list[str] = []
    texts: list[str] = []
    seen: set[str] = set()
    for chunk in _pdf_chunks(data):
        for m in PDF_KEY_RE.finditer(chunk):
            key = m.group(1).decode()
            val = m.group(2)
            if val in (b"()", b"<>") or key in seen:
                continue
            seen.add(key)
            msgs.append(f"PDF info has /{key}")
            texts.append(val.decode("latin-1", "replace"))
        if b"<x:xmpmeta" in chunk and "xmp" not in seen:
            seen.add("xmp")
            msgs.append("PDF has an XMP metadata stream")
        if b"/PTEX.FileName" in chunk and "ptex" not in seen:
            seen.add("ptex")
            msgs.append("PDF has /PTEX.FileName (embedded source file paths); set \\pdfsuppressptexinfo=-1")
            for mm in re.finditer(rb"/PTEX\.FileName\s*\(([^)]*)\)", chunk):
                texts.append(mm.group(1).decode("latin-1", "replace"))
    return msgs, texts


# --- git ----------------------------------------------------------------------

def _git(args: list[str], cwd: Path) -> bytes:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True).stdout


def tracked_files(root: Path) -> list[str]:
    out = _git(["ls-files", "-z"], root)
    return [p for p in out.decode("utf-8", "replace").split("\0") if p]


def staged_files(root: Path) -> list[str]:
    out = _git(["diff", "--cached", "--name-only", "--diff-filter=ACMR", "-z"], root)
    return [p for p in out.decode("utf-8", "replace").split("\0") if p]


def lint_commits(linter: Linter, root: Path, rev_range: str) -> list[Finding]:
    sep = "\x1f"
    fmt = sep.join(["%H", "%an", "%ae", "%ai", "%cn", "%ce", "%ci", "%B"]) + "\x1e"
    raw = _git(["log", f"--format={fmt}", rev_range], root).decode("utf-8", "replace")
    out: list[Finding] = []
    for rec in raw.split("\x1e"):
        rec = rec.strip("\n")
        if not rec:
            continue
        h, an, ae, ad, cn, ce, cd, body = rec.split(sep, 7)
        where = f"commit:{h[:12]}"
        for who, email in (("author", ae), ("committer", ce)):
            local, _, domain = email.partition("@")
            if not email_allowed(local, domain):
                out.append(Finding(where, 0, "commit_identity", f"{who} email {_mask(email)!r} is not a noreply address"))
        for who, date in (("author", ad), ("committer", cd)):
            if not date.endswith("+0000"):
                out.append(Finding(where, 0, "commit_timezone", f"{who} date has offset {date[-5:]}; commit with TZ=UTC"))
        for i, line in enumerate([an, cn] + body.splitlines(), 1):
            for f in linter.lint_line(where, i, line):
                if f.rule != "conda_prefix":
                    out.append(f)
    return out


# --- driver -------------------------------------------------------------------

def load_denylist(env: dict[str, str]) -> list[str]:
    words: list[str] = []
    raw = env.get("OPSEC_DENYLIST", "")
    words += re.split(r"[\n,]", raw)
    fpath = env.get("OPSEC_DENYLIST_FILE", "")
    if fpath:
        words += Path(fpath).read_text(encoding="utf-8").splitlines()
    return [w.strip() for w in words if w.strip() and not w.strip().startswith("#")]


def load_allow_hosts(path: Path | None) -> list[str]:
    if not path or not path.exists():
        return []
    return [ln.split("#", 1)[0].strip() for ln in path.read_text(encoding="utf-8").splitlines() if ln.split("#", 1)[0].strip()]


def run(argv: list[str] | None = None, env: dict[str, str] | None = None) -> tuple[int, list[Finding]]:
    env = dict(os.environ if env is None else env)
    ap = argparse.ArgumentParser(prog="opsec_lint", description=__doc__.split("\n\n")[0])
    ap.add_argument("paths", nargs="*", help="files to scan (default: all tracked files)")
    ap.add_argument("--root", default=".", help="repository root (default: .)")
    ap.add_argument("--staged", action="store_true", help="scan the staged versions of staged files (pre-commit)")
    ap.add_argument("--commits", metavar="RANGE", help="also check commit metadata in a git rev range, e.g. base..head")
    ap.add_argument("--no-files", action="store_true", help="skip file contents (use with --commits)")
    ap.add_argument("--allow-hosts", default=None, help="allowlist of public data hosts (default: ops/opsec_allow_hosts.txt)")
    ap.add_argument("--require-denylist", action="store_true", help="exit 2 if no denylist is configured")
    ap.add_argument("--format", choices=["text", "github"], default="text")
    args = ap.parse_args(argv)

    root = Path(args.root).resolve()
    try:
        deny = load_denylist(env)
    except OSError as e:
        print(f"opsec-lint: cannot read denylist file: {e.strerror}", file=sys.stderr)
        return 2, []
    if args.require_denylist and not deny:
        print("opsec-lint: no denylist configured (OPSEC_DENYLIST / OPSEC_DENYLIST_FILE)", file=sys.stderr)
        return 2, []
    allow_path = Path(args.allow_hosts) if args.allow_hosts else root / "ops" / "opsec_allow_hosts.txt"
    linter = Linter(deny, load_allow_hosts(allow_path))

    findings: list[Finding] = []
    if not args.no_files:
        if args.paths:
            files = args.paths
        elif args.staged:
            files = staged_files(root)
        else:
            files = tracked_files(root)
        for rel in files:
            try:
                if args.staged:
                    data = _git(["show", f":{rel}"], root)
                else:
                    p = Path(rel)
                    p = p if p.is_absolute() else root / p
                    if p.is_symlink() or not p.is_file():
                        findings.extend(linter.lint_path_name(rel))
                        continue
                    data = p.read_bytes()
            except (OSError, subprocess.CalledProcessError):
                continue
            findings.extend(linter.lint_bytes(rel, data))
    if args.commits:
        findings.extend(lint_commits(linter, root, args.commits))

    for f in findings:
        print(f.github() if args.format == "github" else f.text())
    n_files = len({f.path for f in findings})
    print(f"opsec-lint: {len(findings)} finding(s) in {n_files} location(s); denylist {'on' if deny else 'off'}", file=sys.stderr)
    return (1 if findings else 0), findings


def main() -> int:
    return run()[0]


if __name__ == "__main__":
    sys.exit(main())
