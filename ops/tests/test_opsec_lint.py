"""Seeded-leak tests for opsec_lint. Offline, stdlib only.

Leak strings are assembled at runtime (e.g. "/Us" + "ers/") so this file
itself stays clean under the linter.
"""
from __future__ import annotations

import io
import os
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import opsec_lint as ol  # noqa: E402

U = "/Us" + "ers/"
H = "/ho" + "me/"
AT = "@"

# (label, text, expected rule)
SEEDED_TEXT = [
    ("mac home", f"data = '{U}someone/proj/chain.txt'", "home_path"),
    ("linux home", f"cd {H}someone/runs", "home_path"),
    ("windows home", "C:\\" + "Users\\someone\\proj", "home_path"),
    ("conda prefix", "prefix: /opt/conda/envs/h0", "conda_prefix"),
    ("conda prefix indented", "  prefix: something", "conda_prefix"),
    ("mdns host", "ran on box-7.loc" + "al overnight", "hostname"),
    ("lan host", "scp to nas.l" + "an", "hostname"),
    ("default mac name", "Alexs-Mac" + "Book-Pro", "hostname"),
    ("default windows name", "DESK" + "TOP-AB12CD3", "hostname"),
    ("shell prompt", "someone" + AT + "gpu01:~/runs$ python fit.py", "hostname"),
    ("bracket prompt", "[someone" + AT + "login2 runs]$ ls", "hostname"),
    ("ssh command", "ssh -p 22 someone" + AT + "cluster.example-hpc.org", "hostname"),
    ("academic host", "rsync from login.astro.some-uni.e" + "du", "hostname"),
    ("uk academic host", "see www.physics.ox.a" + "c.uk", "hostname"),
    ("private ip", "server 192.168." + "1.20", "hostname"),
    ("personal email", "contact someone" + AT + "gmail.com", "email"),
    ("institution email", "someone" + AT + "physics.some-uni.e" + "du", "email"),
]

CLEAN_TEXT = [
    "relative path ./data/chain.txt and ~/h0e-mirror",
    f"placeholder {H}runner/work and {U}<you>/x and {U}$USER",
    "prose mentions `/Us" + "ers/` and `prefix:` without a value",
    "python: lock = threading.loc" + "al()",
    "noreply: 123+bot" + AT + "users.noreply.github.com",
    "reserved: agent" + AT + "example.com and x" + AT + "h0.invalid",
    "git" + AT + "github.com:org/repo.git",
    "public ip 8.8.8.8 and loopback 127.0.0.1 and 0.0.0.0",
    "matrix product a @ b and x@y",
    "image ghcr.io/org/kit@sha256:" + "0" * 64,
    "data from https://lambda.gsfc.nasa.gov/product/",
    "a MacBook is a laptop",
]


def make_linter(**kw) -> ol.Linter:
    return ol.Linter(**kw)


def rules(findings) -> set[str]:
    return {f.rule for f in findings}


class TextRules(unittest.TestCase):
    def test_seeded_leaks_are_caught(self):
        lint = make_linter()
        for label, text, rule in SEEDED_TEXT:
            with self.subTest(label):
                self.assertIn(rule, rules(lint.lint_text("f.txt", text)), text)

    def test_clean_lines_pass(self):
        lint = make_linter()
        for text in CLEAN_TEXT:
            with self.subTest(text):
                self.assertEqual([], lint.lint_text("f.txt", text))

    def test_pragma_suppresses_named_rule_only(self):
        lint = make_linter()
        line = "server 10.0." + "0.5  # opsec-lint: allow=hostname"
        self.assertEqual([], lint.lint_text("f", line))
        line2 = "someone" + AT + "gmail.com # opsec-lint: allow=hostname"
        self.assertIn("email", rules(lint.lint_text("f", line2)))

    def test_allow_hosts_file(self):
        host = "data.pole.some-uni.e" + "du"
        self.assertIn("hostname", rules(make_linter().lint_text("f", host)))
        self.assertEqual([], make_linter(allow_hosts=["some-uni.e" + "du"]).lint_text("f", host))

    def test_message_masks_value(self):
        f = make_linter().lint_text("f", f"{U}someonelong/x")[0]
        self.assertNotIn("someonelong", f.message)

    def test_path_names_are_checked(self):
        lint = make_linter(denylist=["Zyxwvut"])
        self.assertIn("denylist", rules(lint.lint_bytes("notes/zyxwvut-draft.md", b"ok")))


class Denylist(unittest.TestCase):
    def test_word_caught_case_insensitive_and_withheld(self):
        lint = make_linter(denylist=["Quuxville", "acme lab"])
        found = lint.lint_text("f", "We thank the quuxville group.\nAt ACME Lab we")
        self.assertEqual(["denylist", "denylist"], [f.rule for f in found])
        for f in found:
            self.assertNotIn("uuxvill", f.message.lower())
            self.assertNotIn("acme", f.message.lower())

    def test_word_boundaries(self):
        lint = make_linter(denylist=["quux"])
        self.assertEqual([], lint.lint_text("f", "quuxville"))
        self.assertTrue(lint.lint_text("f", "path quux_runs/x"))

    def test_pragma_cannot_suppress(self):
        lint = make_linter(denylist=["quux"])
        self.assertTrue(lint.lint_text("f", "quux # opsec-lint: allow=denylist"))

    def test_loaded_from_env_and_file(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "deny.txt"
            p.write_text("# comment\nfoo\n\nbar\n")
            words = ol.load_denylist({"OPSEC_DENYLIST": "baz, qux\nquux", "OPSEC_DENYLIST_FILE": str(p)})
        self.assertEqual(sorted(words), ["bar", "baz", "foo", "quux", "qux"])


# --- binary fixtures -----------------------------------------------------------

def png(chunks: list[tuple[bytes, bytes]]) -> bytes:
    def chunk(t, b):
        return struct.pack(">I", len(b)) + t + b + struct.pack(">I", zlib.crc32(t + b) & 0xFFFFFFFF)
    ihdr = struct.pack(">IIBBBBB", 1, 1, 8, 0, 0, 0, 0)
    idat = zlib.compress(b"\x00\x00")
    body = chunk(b"IHDR", ihdr)
    for t, b in chunks:
        body += chunk(t, b)
    return b"\x89PNG\r\n\x1a\n" + body + chunk(b"IDAT", idat) + chunk(b"IEND", b"")


def jpeg(segments: list[tuple[int, bytes]]) -> bytes:
    out = b"\xff\xd8"
    out += b"\xff\xe0" + struct.pack(">H", 16) + b"JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
    for marker, body in segments:
        out += bytes([0xFF, marker]) + struct.pack(">H", len(body) + 2) + body
    return out + b"\xff\xda\x00\x02" + b"\x00" * 8 + b"\xff\xd9"


def pdf(info: bytes, compress_info: bool = False) -> bytes:
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [] /Count 0 >>"]
    if compress_info:
        z = zlib.compress(info)
        objs.append(b"<< /Length %d /Filter /FlateDecode >>\nstream\n" % len(z) + z + b"\nendstream")
    else:
        objs.append(info)
    body = b"%PDF-1.7\n"
    for i, o in enumerate(objs, 1):
        body += b"%d 0 obj\n" % i + o + b"\nendobj\n"
    return body + b"trailer\n<< /Root 1 0 R /Info 3 0 R >>\n%%EOF\n"


class BinaryRules(unittest.TestCase):
    def test_png_clean(self):
        self.assertEqual([], make_linter().lint_bytes("fig.png", png([])))

    def test_png_text_chunk(self):
        data = png([(b"tEXt", b"Author\x00someone")])
        self.assertIn("image_metadata", rules(make_linter().lint_bytes("fig.png", data)))

    def test_png_exif_and_time(self):
        data = png([(b"eXIf", b"MM\x00*"), (b"tIME", b"\x07\xea\x0c\x09\x00\x00\x00")])
        msgs = [f.message for f in make_linter().lint_bytes("fig.png", data)]
        self.assertTrue(any("EXIF" in m for m in msgs) and any("timestamp" in m for m in msgs))

    def test_jpeg_clean(self):
        self.assertEqual([], make_linter().lint_bytes("a.jpg", jpeg([])))

    def test_jpeg_exif_xmp_comment(self):
        data = jpeg([(0xE1, b"Exif\x00\x00MM\x00*"), (0xE1, b"http://ns.adobe.com/xap/1.0/\x00<x/>"), (0xFE, b"hello")])
        msgs = [f.message for f in make_linter().lint_bytes("a.jpeg", data)]
        self.assertEqual(3, len(msgs), msgs)

    def test_gif_comment(self):
        data = b"GIF89a" + b"\x01\x00\x01\x00\x00\x00\x00" + b"\x21\xfe\x03abc\x00" + b"\x3b"
        self.assertIn("image_metadata", rules(make_linter().lint_bytes("a.gif", data)))

    def test_webp_exif(self):
        exif = b"EXIF" + struct.pack("<I", 4) + b"MM\x00*"
        data = b"RIFF" + struct.pack("<I", 4 + len(exif)) + b"WEBP" + exif
        self.assertIn("image_metadata", rules(make_linter().lint_bytes("a.webp", data)))

    def test_unknown_image_format(self):
        self.assertIn("image_metadata", rules(make_linter().lint_bytes("a.heic", b"\x00\x00\x00\x18ftypheic")))

    def test_pdf_clean(self):
        data = pdf(b"<< /Producer (pdfTeX-1.40) >>")
        self.assertEqual([], make_linter().lint_bytes("p.pdf", data))

    def test_pdf_author_and_dates(self):
        data = pdf(b"<< /Author (A. Person) /CreationDate (D:20261209120000-05'00') >>")
        msgs = {f.message for f in make_linter().lint_bytes("p.pdf", data)}
        self.assertIn("PDF info has /Author", msgs)
        self.assertIn("PDF info has /CreationDate", msgs)

    def test_pdf_metadata_in_compressed_stream(self):
        data = pdf(b"<< /Creator (LaTeX with hyperref) >>", compress_info=True)
        self.assertIn("pdf_metadata", rules(make_linter().lint_bytes("p.pdf", data)))

    def test_pdf_ptex_filename_path(self):
        info = b"<< /PTEX.FileName (" + U.encode() + b"someone/paper/fig1.pdf) >>"
        r = rules(make_linter().lint_bytes("p.pdf", pdf(info)))
        self.assertIn("pdf_metadata", r)
        self.assertIn("home_path", r)

    def test_pdf_xmp(self):
        data = pdf(b"<< /Producer (x) >>") + b"<x:xmpmeta xmlns:x='adobe:ns:meta/'></x:xmpmeta>"
        self.assertIn("pdf_metadata", rules(make_linter().lint_bytes("p.pdf", data)))

    def test_text_file_content(self):
        self.assertIn("home_path", rules(make_linter().lint_bytes("env.yml", f"x: {U}someone/x\n".encode())))

    def test_opaque_binary_skipped(self):
        self.assertEqual([], make_linter().lint_bytes("a.bin", b"\x00\x01" + f"{U}someone".encode()))


# --- end-to-end through git ---------------------------------------------------

def git(repo: Path, *args: str, env: dict | None = None) -> str:
    e = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull, **(env or {})}
    return subprocess.run(["git", *args], cwd=repo, env=e, check=True, capture_output=True, text=True).stdout


def quiet_run(argv, env=None):
    with redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()):
        code, findings = ol.run(argv, env=env or {})
    return code, findings, out.getvalue()


class Repo(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self.tmp.name)
        git(self.repo, "init", "-q", "-b", "main")
        git(self.repo, "config", "user.name", "bot")
        git(self.repo, "config", "user.email", "1+bot" + AT + "users.noreply.github.com")
        self.utc = {"GIT_AUTHOR_DATE": "2026-12-09T00:00:00+0000", "GIT_COMMITTER_DATE": "2026-12-09T00:00:00+0000"}

    def tearDown(self):
        self.tmp.cleanup()

    def commit(self, name: str, data: bytes, env=None, msg="add"):
        p = self.repo / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        git(self.repo, "add", name)
        git(self.repo, "commit", "-q", "-m", msg, env={**self.utc, **(env or {})})

    def test_clean_repo_passes(self):
        self.commit("README.md", b"hello\n")
        code, findings, _ = quiet_run(["--root", str(self.repo), "--commits", "HEAD"])
        self.assertEqual((0, []), (code, findings))

    def test_all_seeded_leaks_in_one_repo(self):
        self.commit("README.md", b"hello\n")
        base = git(self.repo, "rev-parse", "HEAD").strip()
        self.commit("env.yml", b"name: h0\nprefix: /opt/conda/envs/h0\n")
        self.commit("run.log", f"{U}someone/x\nsomeone{AT}gpu1:~/x$\nsomeone{AT}gmail.com\n".encode())
        self.commit("fig.png", png([(b"tEXt", b"Software\x00x")]))
        self.commit("paper.pdf", pdf(b"<< /Author (x) >>"))
        self.commit("notes.md", b"thanks to Quuxville\n")
        self.commit("tz.txt", b"ok\n", env={"GIT_AUTHOR_DATE": "2026-12-09T09:00:00-0500"})
        self.commit("who.txt", b"ok\n", env={"GIT_AUTHOR_EMAIL": "someone" + AT + "gmail.com"})
        code, findings, out = quiet_run(
            ["--root", str(self.repo), "--commits", f"{base}..HEAD", "--format", "github"],
            env={"OPSEC_DENYLIST": "quuxville"},
        )
        self.assertEqual(1, code)
        self.assertEqual(
            {"conda_prefix", "home_path", "hostname", "email", "image_metadata", "pdf_metadata",
             "denylist", "commit_timezone", "commit_identity"},
            rules(findings),
        )
        self.assertIn("::error file=", out)
        self.assertNotIn("uuxvill", out.lower())

    def test_staged_mode_reads_index(self):
        self.commit("a.txt", b"ok\n")
        (self.repo / "a.txt").write_text(f"{U}someone/x\n")
        git(self.repo, "add", "a.txt")
        (self.repo / "a.txt").write_text("fixed in worktree only\n")
        code, findings, _ = quiet_run(["--root", str(self.repo), "--staged"])
        self.assertEqual(1, code)
        self.assertEqual({"home_path"}, rules(findings))

    def test_no_denylist_is_clean(self):
        # No denylist configured anywhere: clean files pass, other rules still fire.
        self.commit("a.txt", b"ok\n")
        for argv in ([], ["--staged"], ["--commits", "HEAD"]):
            code, findings, _ = quiet_run(["--root", str(self.repo), *argv], env={})
            self.assertEqual((0, []), (code, findings), argv)
        (self.repo / "b.txt").write_text(f"{U}someone/x\n")
        git(self.repo, "add", "b.txt")
        code, findings, _ = quiet_run(["--root", str(self.repo), "--staged"], env={})
        self.assertEqual((1, {"home_path"}), (code, rules(findings)))

    def test_require_denylist_flag_removed(self):
        with self.assertRaises(SystemExit):
            quiet_run(["--root", str(self.repo), "--require-denylist"], env={})


class SelfCheck(unittest.TestCase):
    def test_ops_directory_is_clean(self):
        ops = HERE.parent
        files = [str(p.relative_to(ops.parent)) for p in ops.rglob("*") if p.is_file() and "__pycache__" not in p.parts]
        code, findings, _ = quiet_run(["--root", str(ops.parent), *files])
        self.assertEqual([], [f.text() for f in findings])


if __name__ == "__main__":
    unittest.main()
