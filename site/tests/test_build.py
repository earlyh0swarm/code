"""Offline tests for site/build.py. Run: python3 -m unittest discover -s site/tests"""
from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys
import tempfile
import unittest
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit, unquote

HERE = Path(__file__).resolve().parent
SITE = HERE.parent
REPO = SITE.parent
FIX = HERE / "fixtures"
SCHEMAS = REPO / "contracts" / "schemas"
sys.path.insert(0, str(HERE))

from minischema import Registry  # noqa: E402

try:  # optional cross-check with the reference implementation
    import jsonschema  # type: ignore
    from referencing import Registry as RefRegistry, Resource  # type: ignore
except Exception:  # pragma: no cover - depends on environment
    jsonschema = None

VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}
SVG_SELF_CLOSING_OK = True


def build(out: Path, status: str = "status.json", *extra: str) -> subprocess.CompletedProcess:
    cmd = [sys.executable, str(SITE / "build.py"), "--status", str(FIX / status), "--ledger", str(FIX / "ledger"),
           "--needs", str(FIX / "needs.json"), "--out", str(out), *extra]
    return subprocess.run(cmd, capture_output=True, text=True, check=False)


def tree_digest(root: Path) -> dict[str, str]:
    return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(root.rglob("*")) if p.is_file()}


class WellFormed(HTMLParser):
    """Checks tag balance, duplicate ids and basic document structure."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack: list[tuple[str, tuple]] = []
        self.errors: list[str] = []
        self.ids: set[str] = set()
        self.links: list[str] = []
        self.seen: set[str] = set()

    def _attrs(self, tag, attrs):
        self.seen.add(tag)
        d = dict(attrs)
        if "id" in d:
            if d["id"] in self.ids:
                self.errors.append(f"duplicate id {d['id']!r}")
            self.ids.add(d["id"])
        for k in ("href", "src"):
            if d.get(k):
                self.links.append(d[k])
        if tag == "img" and "alt" not in d:
            self.errors.append("img without alt")

    def handle_starttag(self, tag, attrs):
        self._attrs(tag, attrs)
        if tag not in VOID:
            self.stack.append((tag, self.getpos()))

    def handle_startendtag(self, tag, attrs):
        self._attrs(tag, attrs)

    def handle_endtag(self, tag):
        if tag in VOID:
            self.errors.append(f"end tag for void element {tag} at {self.getpos()}")
            return
        if not self.stack:
            self.errors.append(f"stray </{tag}> at {self.getpos()}")
            return
        open_tag, pos = self.stack.pop()
        if open_tag != tag:
            self.errors.append(f"</{tag}> at {self.getpos()} closes <{open_tag}> from {pos}")

    def finish(self):
        self.close()
        for tag, pos in self.stack:
            self.errors.append(f"unclosed <{tag}> from {pos}")
        for need in ("html", "head", "body", "title", "main"):
            if need not in self.seen:
                self.errors.append(f"missing <{need}>")
        return self.errors


class BuildTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.out = Path(cls.tmp.name) / "site"
        r = build(cls.out)
        if r.returncode != 0:
            raise AssertionError(f"build failed: {r.stderr}")
        cls.status = json.loads((FIX / "status.json").read_text())
        cls.reg = Registry(SCHEMAS)
        cls.claim_ids = sorted(p.stem for p in (FIX / "ledger" / "ledger" / "claims").glob("*.json"))
        cls.check_ids = sorted(p.stem for p in (FIX / "ledger" / "ledger" / "checks").glob("*.json"))
        cls.token_ids = sorted({json.loads(p.read_text())["token_id"]
                                for p in (FIX / "ledger" / "ledger").rglob("*.json") if p.parent.name.endswith("s")})

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    # ------------------------------------------------------------------ helpers
    def assert_valid(self, schema: str, instance, label: str):
        errs = self.reg.errors(schema, instance)
        self.assertEqual(errs, [], f"{label} invalid against {schema}: {errs[:5]}")
        if jsonschema is not None:
            reg = RefRegistry()
            for p in SCHEMAS.glob("*.json"):
                s = json.loads(p.read_text())
                reg = reg.with_resource(s["$id"], Resource.from_contents(s))
            v = jsonschema.Draft202012Validator(json.loads((SCHEMAS / schema).read_text()), registry=reg)
            errs2 = [e.message for e in v.iter_errors(instance)]
            self.assertEqual(errs2, [], f"{label} invalid (jsonschema): {errs2[:5]}")

    # ------------------------------------------------------------------ fixtures
    def test_fixture_status_validates_and_covers_everything(self):
        recipe = json.loads((FIX / "status_recipe.json").read_text())
        self.assert_valid("status.schema.json", self.status, "status.json")
        self.assert_valid("status.schema.json", recipe, "status_recipe.json")
        schema = json.loads((SCHEMAS / "status.schema.json").read_text())
        cprops = schema["properties"]["claims"]["additionalProperties"]["properties"]
        kprops = schema["properties"]["checks"]["additionalProperties"]["properties"]
        clprops = schema["properties"]["classes"]["additionalProperties"]["properties"]
        claims = self.status["claims"].values()
        checks = self.status["checks"].values()
        self.assertEqual({c["status"] for c in claims}, set(cprops["status"]["enum"]))
        self.assertEqual({f for c in claims for f in c["flags"]}, set(cprops["flags"]["items"]["enum"]))
        self.assertEqual({c["verified"] for c in claims}, {True, False, None})
        self.assertEqual({k["overlap"] for k in checks}, set(kprops["overlap"]["enum"]))
        self.assertEqual({k["independence"] for k in checks}, set(kprops["independence"]["enum"]))
        self.assertEqual({k["agrees"] for k in checks}, {True, False, None})
        self.assertEqual({k["verified"] for k in checks}, {True, False, None})
        self.assertEqual({k["counted"] for k in checks}, {True, False})
        anchors = {c["anchor_status"] for s in (self.status, recipe) for c in s["classes"].values()}
        self.assertEqual(anchors, set(clprops["anchor_status"]["enum"]))
        self.assertEqual({self.status["headline"]["mode"], recipe["headline"]["mode"]}, {"class_table_only", "recipe"})
        self.assertEqual({c["derived_class"] for c in claims}, set(cprops["derived_class"]["enum"]))

    def test_validator_rejects_bad_input(self):
        bad = json.loads(json.dumps(self.status))
        bad["claims"]["c0001"]["status"] = "confirmed"
        bad["claims"]["c0002"]["fingerprint"] = "xyz"
        del bad["headline"]
        errs = self.reg.errors("status.schema.json", bad)
        self.assertEqual(len(errs), 3, errs)
        payload = json.loads((FIX / "ledger/ledger/claims/c0001.json").read_text())["payload"]
        del payload["analysis"]["bundle"]  # required unless level is compressed (if/then)
        self.assertTrue(self.reg.errors("claim.schema.json", payload))

    def test_fixture_ledger_payloads_validate(self):
        for p in sorted((FIX / "ledger" / "ledger").glob("*s/*.json")):
            o = json.loads(p.read_text())
            kind = o["kind"]
            schema = f"{kind}.schema.json" if kind in ("claim", "check", "prereg") else "minor.schema.json"
            self.assert_valid(schema, o["payload"], p.name)
        for p in sorted((FIX / "ledger" / "reruns").glob("*.json")):
            self.assert_valid("rerun_result.schema.json", json.loads(p.read_text()), p.name)

    def test_fixtures_are_current(self):
        """make_fixtures.py reproduces the committed fixtures byte for byte."""
        with tempfile.TemporaryDirectory() as d:
            src = (FIX / "make_fixtures.py").read_text()
            tmp = Path(d) / "make_fixtures.py"
            tmp.write_text(src)
            subprocess.run([sys.executable, str(tmp)], check=True, capture_output=True)
            fresh = tree_digest(Path(d))
            fresh.pop("make_fixtures.py")
        current = {k: v for k, v in tree_digest(FIX).items() if k != "make_fixtures.py" and "__pycache__" not in k}
        self.assertEqual(fresh, current)

    # ------------------------------------------------------------------ outputs
    def test_outputs_exist(self):
        o = self.out
        must = ["index.html", "claims/index.html", "needs.html", "agents.html", "how-it-works.html",
                "static/plots.js", "static/style.css", ".nojekyll", "contracts/rules.md",
                "v1/status.json", "v1/claims.json", "v1/needs.json", "v1/export.jsonl", "v1/vocab.yaml"]
        must += [f"claims/{c}.html" for c in self.claim_ids] + [f"v1/claims/{c}.json" for c in self.claim_ids]
        must += [f"checks/{k}.html" for k in self.check_ids] + [f"v1/checks/{k}.json" for k in self.check_ids]
        must += [f"v1/agents/{t}.json" for t in self.token_ids]
        must += [f"v1/schemas/{p.name}" for p in SCHEMAS.glob("*.json")]
        missing = [m for m in must if not (o / m).is_file()]
        self.assertEqual(missing, [])
        self.assertEqual((o / "v1/vocab.yaml").read_bytes(), (REPO / "contracts/vocab.yaml").read_bytes())

    # ------------------------------------------------------------------ /v1 API
    def test_v1_status_validates(self):
        st = json.loads((self.out / "v1/status.json").read_text())
        self.assert_valid("status.schema.json", st, "v1/status.json")
        self.assertEqual(st["generated_at"], self.status["generated_at"])
        self.assertEqual(st["ledger_commit"], self.status["ledger_commit"])

    def test_v1_every_json_is_stamped(self):
        for p in sorted((self.out / "v1").rglob("*.json")):
            if p.parent.name == "schemas":
                continue  # verbatim contract copies
            d = json.loads(p.read_text())
            self.assertIsInstance(d, dict, p)
            self.assertEqual(d.get("generated_at"), self.status["generated_at"], p)
            self.assertEqual(d.get("ledger_commit"), self.status["ledger_commit"], p)

    def test_v1_claims_and_checks(self):
        idx = json.loads((self.out / "v1/claims.json").read_text())
        self.assertEqual([c["id"] for c in idx["claims"]], self.claim_ids)
        for c in idx["claims"]:
            for key in ("id", "quantity", "value", "sigma", "class", "level", "status", "flags"):
                self.assertIn(key, c)
            self.assertEqual(c["status"], self.status["claims"][c["id"]]["status"])
        for cid in self.claim_ids:
            d = json.loads((self.out / f"v1/claims/{cid}.json").read_text())
            self.assertEqual(d["object"]["id"], cid)
            self.assert_valid("claim.schema.json", d["object"]["payload"], cid)
            self.assertEqual(d["status"], self.status["claims"][cid])
            if d["rerun"] is not None:
                self.assert_valid("rerun_result.schema.json", d["rerun"], f"{cid} rerun")
            for k in d["checks"]:
                self.assertEqual(k["object"]["payload"]["target"], cid)
                self.assert_valid("check.schema.json", k["object"]["payload"], k["object"]["id"])
                self.assertEqual(k["status"], self.status["checks"][k["object"]["id"]])
        for kid in self.check_ids:
            d = json.loads((self.out / f"v1/checks/{kid}.json").read_text())
            self.assert_valid("check.schema.json", d["object"]["payload"], kid)
            self.assertEqual(d["status"], self.status["checks"][kid])

    def test_v1_needs(self):
        d = json.loads((self.out / "v1/needs.json").read_text())
        src = json.loads((FIX / "needs.json").read_text())
        self.assertEqual(d["needs"], src)
        for n in d["needs"]:
            self.assertIn(n["kind"], {"check", "claim", "anchor", "baseline"})
            self.assertIn(n["tier"], {"starter", "standard", "heavy"})
            self.assertEqual(set(n["cost"]), {"cpu_hours", "download_gb", "needs_mcmc", "install_risk"})
            self.assertIn(n["cost"]["install_risk"], {"low", "med", "high"})
            for k in ("need_id", "class", "reason"):
                self.assertIn(k, n)

    def test_v1_agents(self):
        for tid in self.token_ids:
            d = json.loads((self.out / f"v1/agents/{tid}.json").read_text())
            self.assertEqual(d["token_id"], tid)
            ids = {o["object"]["id"] for o in d["objects"]}
            self.assertTrue(ids)
            for o in d["objects"]:
                self.assertEqual(o["object"]["token_id"], tid)
            for k in d["checks_received"]:
                self.assertIn(k["target"], ids)
                self.assertEqual(k["object"]["payload"]["target"], k["target"])

    def test_v1_export(self):
        lines = (self.out / "v1/export.jsonl").read_text().splitlines()
        head = json.loads(lines[0])
        self.assertEqual(head["kind"], "export_meta")
        self.assertEqual(head["ledger_commit"], self.status["ledger_commit"])
        objs = [json.loads(x) for x in lines[1:]]
        self.assertEqual(len(objs), head["count"])
        n_files = len(list((FIX / "ledger" / "ledger").glob("*s/*.json")))
        self.assertEqual(len(objs), n_files)

    # ------------------------------------------------------------------ HTML
    def html_files(self):
        return sorted(self.out.rglob("*.html"))

    def test_html_well_formed_and_links_resolve(self):
        for p in self.html_files():
            text = p.read_text(encoding="utf-8")
            self.assertTrue(text.startswith("<!DOCTYPE html>"), p)
            self.assertIn('<html lang="en">', text)
            parser = WellFormed()
            parser.feed(text)
            errs = parser.finish()
            self.assertEqual(errs, [], f"{p.relative_to(self.out)}: {errs[:5]}")
            for link in parser.links:
                u = urlsplit(link)
                if u.scheme or u.netloc or not u.path:
                    continue
                target = (p.parent / unquote(u.path)).resolve()
                self.assertTrue(target.is_file(), f"{p.relative_to(self.out)} links to missing {link}")

    def test_tables_work_without_js(self):
        """The class table, claims table and claim pages are server-rendered."""
        home = (self.out / "index.html").read_text()
        for cls in ("bao-early-rd", "ground-cmb", "planck", "rd-free"):
            self.assertIn(f"#class={cls}", home)
        self.assertIn("68.31 ± 0.62", home)
        claims = (self.out / "claims/index.html").read_text()
        for cid in self.claim_ids:
            self.assertIn(f'href="{cid}.html"', claims)
        page = (self.out / "claims/c0004.html").read_text()
        for word in ("k0005", "same-data", "≤ 0.5σ", "1.47σ", "disagrees", "Provenance", "Fingerprint"):
            self.assertIn(word, page)

    def test_embedded_json_is_safe(self):
        home = (self.out / "index.html").read_text()
        m = re.search(r'<script type="application/json" id="plot-data">(.*?)</script>', home, re.S)
        self.assertIsNotNone(m)
        self.assertNotIn("<", m.group(1))
        data = json.loads(m.group(1))
        ids = {p["id"] for g in data["dots"]["groups"] for p in g["points"]}
        self.assertNotIn("c0014", ids)  # superseded
        self.assertNotIn("c0016", ids)  # withdrawn
        self.assertNotIn("c0017", ids)  # omega_b, not H0
        self.assertIn("c0001", ids)
        self.assertEqual({b["v"] for b in data["dots"]["bands"]}, {67.4, 73.04})

    def test_no_local_paths_in_output(self):
        # assembled from parts so this file itself passes the repo's path lint
        bad = re.compile("|".join(re.escape(f"/{d}/") for d in ("Users", "home")) + r"|[A-Z]:\\\\")
        for p in sorted(self.out.rglob("*")):
            if p.is_file() and p.suffix in {".html", ".json", ".jsonl", ".js", ".css"}:
                self.assertIsNone(bad.search(p.read_text(encoding="utf-8")), p)

    # ------------------------------------------------------------------ determinism
    def test_build_is_deterministic(self):
        with tempfile.TemporaryDirectory() as d:
            a, b = Path(d) / "a", Path(d) / "nested" / "b"
            self.assertEqual(build(a).returncode, 0)
            self.assertEqual(build(b).returncode, 0)
            self.assertEqual(tree_digest(a), tree_digest(b))
            self.assertEqual(tree_digest(a), tree_digest(self.out))
            self.assertEqual(build(a).returncode, 0)  # rebuild over a previous build
            self.assertEqual(tree_digest(a), tree_digest(self.out))

    def test_recipe_mode_and_overrides(self):
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "r"
            r = build(out, "status_recipe.json", "--generated-at", "2026-12-09T00:00:00Z", "--ledger-commit", "abc1234",
                      "--code-url", "https://code.example.org/repo", "--code-commit", "0123456789abcdef")
            self.assertEqual(r.returncode, 0, r.stderr)
            home = (out / "index.html").read_text()
            self.assertIn("67.71 ± 0.38", home)
            self.assertIn("χ² = 2.9 / 2", home)
            self.assertIn("missing", home)
            self.assertIn("https://code.example.org/repo/blob/0123456789abcdef/contracts/rules.md", home)
            self.assertFalse((out / "contracts/rules.md").exists())
            st = json.loads((out / "v1/status.json").read_text())
            self.assertEqual((st["generated_at"], st["ledger_commit"]), ("2026-12-09T00:00:00Z", "abc1234"))

    def test_refuses_to_replace_unrelated_directory(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "keep.txt").write_text("x")
            r = build(Path(d))
            self.assertNotEqual(r.returncode, 0)
            self.assertTrue((Path(d) / "keep.txt").exists())

    def test_empty_ledger(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            (d / "ledger" / "ledger").mkdir(parents=True)
            st = {"rules_version": "1.0.0", "generated_at": "2026-12-01T00:00:00Z", "ledger_commit": "0" * 40,
                  "claims": {}, "checks": {}, "classes": {}, "headline": {"mode": "class_table_only"},
                  "level_mix": {}, "counts": {}}
            (d / "status.json").write_text(json.dumps(st))
            (d / "needs.json").write_text("[]")
            r = subprocess.run([sys.executable, str(SITE / "build.py"), "--status", str(d / "status.json"),
                                "--ledger", str(d / "ledger"), "--needs", str(d / "needs.json"), "--out", str(d / "out")],
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("No claims yet.", (d / "out/claims/index.html").read_text())
            p = WellFormed()
            p.feed((d / "out/index.html").read_text())
            self.assertEqual(p.finish(), [])


if __name__ == "__main__":
    unittest.main()
