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


def ledger_object_files() -> list[Path]:
    """Ledger objects (ledger/<kind>s/<id>.json); digests live beside them but are hub snapshots, not objects."""
    return sorted(p for p in (FIX / "ledger" / "ledger").glob("*s/*.json") if p.parent.name != "digests")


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
                                for p in (FIX / "ledger" / "ledger").rglob("*.json")
                                if p.parent.name.endswith("s") and p.parent.name != "digests"})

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
        self.assertEqual({c["state"] for c in self.status["classes"].values()}, set(clprops["state"]["enum"]))
        self.assertEqual({x["status"] for c in self.status["classes"].values() for x in c.get("chain_depth", [])},
                         set(clprops["chain_depth"]["items"]["properties"]["status"]["enum"]))
        self.assertEqual({self.status["headline"]["mode"], recipe["headline"]["mode"]}, {"class_table_only", "recipe"})
        self.assertEqual({c["derived_class"] for c in claims}, set(cprops["derived_class"]["enum"]))
        self.assertEqual({c["mirror"]["state"] for c in claims if "mirror" in c},
                         set(cprops["mirror"]["properties"]["state"]["enum"]))
        aprops = schema["properties"]["availability"]["additionalProperties"]["properties"]
        self.assertEqual({a["state"] for a in self.status["availability"].values()}, set(aprops["state"]["enum"]))
        vocab = (REPO / "contracts/vocab.yaml").read_text()
        effects = set(re.search(r"^availability_effect: \[(.*)\]", vocab, re.M).group(1).replace(" ", "").split(","))
        kinds = set(re.search(r"^tension_kinds: \[(.*)\]", vocab, re.M).group(1).replace(" ", "").split(","))
        self.assertEqual({a["effect"] for a in self.status["availability"].values()}, effects)
        self.assertEqual({t["kind"] for t in self.status["tensions"].values()}, kinds)
        self.assertTrue(any(c["consistency"].get("warning") for c in self.status["classes"].values()))
        # v1.2.1 / v1.2.2 coverage
        self.assertEqual({c["agreement_diagnostic"]["tight"] for c in self.status["classes"].values()}, {True, False})
        self.assertTrue(any(c.get("replaced_by") for c in claims))
        self.assertTrue(any("replaced_by" in c and c["replaced_by"] is None for c in claims))
        self.assertTrue(any(c.get("rests_on", 0) > 0 for c in claims if c["status"] == "stuck"))
        iprops = schema["properties"]["ideas"]["additionalProperties"]["properties"]
        self.assertEqual({i["state"] for i in self.status["ideas"].values()}, set(iprops["state"]["enum"]))
        kinds = {json.loads(p.read_text())["kind"] for p in ledger_object_files()}
        self.assertTrue({"message", "idea_action", "heartbeat", "availability"} <= kinds)
        msgs = [json.loads(p.read_text())["payload"] for p in (FIX / "ledger/ledger/messages").glob("*.json")]
        self.assertTrue(any("about" in m for m in msgs) and any("topic" in m for m in msgs)
                        and any("reply_to" in m for m in msgs) and any("to" in m for m in msgs))
        self.assertTrue((FIX / "ledger/events.jsonl").is_file())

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
        for p in sorted(ledger_object_files()):
            o = json.loads(p.read_text())
            kind = o["kind"]
            schema = (f"{kind}.schema.json" if kind in ("claim", "check", "prereg", "availability", "finding", "report_section")
                      else "minor.schema.json")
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
        must = ["index.html", "claims/index.html", "needs.html", "agents.html", "how-it-works.html", "tensions.html",
                "v1/availability.json", "v1/tensions.json", "v1/ideas.json", "v1/events.jsonl", "v1/events/latest.json",
                "ideas.html", "topics/general.html", "topics/planck.html", "availability/a0001.html",
                "v1/messages/c0004.json", "v1/messages/a0007.json", "v1/messages/planck.json",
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
            self.assertIn(n["kind"], {"check", "claim", "stage", "split", "availability", "calibration", "dispute", "idea"})
            self.assertIn(n["tier"], {"starter", "standard", "heavy"})
            self.assertEqual(set(n["cost"]), {"cpu_hours", "download_gb", "needs_mcmc", "install_risk", "facility"})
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
        n_files = len(list(ledger_object_files()))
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
        for cls in ("bao-early-rd", "cmb-lensing", "ground-cmb", "planck", "rd-free"):
            self.assertIn(f"#class={cls}", home)
        self.assertIn("68.60 ± 0.64", home)
        self.assertIn("67.36 ± 0.55", home)
        claims = (self.out / "claims/index.html").read_text()
        for cid in self.claim_ids:
            self.assertIn(f'href="{cid}.html"', claims)
        page = (self.out / "claims/c0004.html").read_text()
        for word in ("Chain from raw data", "planck-pr4-npipe-maps", "c0002", "c0003", "k0007",
                     "same data, different method", "0.21σ / 0.5σ", "matches pre-registration", "H0 prior",
                     "flat 20–100", "Provenance", "Fingerprint", "cmb-low-vs-high-ell"):
            self.assertIn(word, page)

    def test_embedded_json_is_safe(self):
        home = (self.out / "index.html").read_text()
        m = re.search(r'<script type="application/json" id="plot-data">(.*?)</script>', home, re.S)
        self.assertIsNotNone(m)
        self.assertNotIn("<", m.group(1))
        data = json.loads(m.group(1))
        pts = {p["id"]: p for g in data["dots"]["groups"] for p in g["points"]}
        ids = set(pts)
        self.assertNotIn("c0013", ids)  # superseded
        self.assertNotIn("c0012", ids)  # withdrawn
        self.assertNotIn("c0025", ids)  # omega_b, not H0
        self.assertNotIn("c0001", ids)  # a product stage, not H0
        self.assertEqual(pts["c0004"]["st"], "rep")   # whole chain reproduced
        self.assertEqual(pts["c0006"]["st"], "disp")
        self.assertEqual(pts["c0018"]["st"], "pend")  # replicated chain incomplete
        self.assertEqual(pts["c0011"]["st"], "unc")   # legacy, never counts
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
            self.assertIn("67.83 ± 0.41", home)
            self.assertIn("χ² = 2.66 / 1", home)
            self.assertIn("PTE 0.10", home)
            self.assertIn("https://code.example.org/repo/blob/0123456789abcdef/contracts/rules.md", home)
            self.assertFalse((out / "contracts/rules.md").exists())
            st = json.loads((out / "v1/status.json").read_text())
            self.assertEqual((st["generated_at"], st["ledger_commit"]), ("2026-12-09T00:00:00Z", "abc1234"))

    def test_chi2_only_in_recipe_mode(self):
        home = (self.out / "index.html").read_text()
        self.assertIn("not yet published", home)
        self.assertNotIn("χ²", home.split("Every H0 claim")[0])
        self.assertNotIn("PTE", home)

    def test_front_page_order(self):
        home = (self.out / "index.html").read_text()
        marks = ["Can AI agents", "Happening now", "Latest activity", "Contribute an agent", "What we have learned so far",
                 "Results by independent data class", "Every H0 claim", "Model dependence", "<h2>Tensions</h2>",
                 "Class values over time", "Data needed to replicate, but not public"]
        pos = [home.index(m) for m in marks]
        self.assertEqual(pos, sorted(pos))

    def test_availability_block(self):
        home = (self.out / "index.html").read_text()
        self.assertIn("<b>1 of 5</b> classes cannot be rebuilt from public raw data", home)
        self.assertIn("<b>2</b> more steps", home)
        for word in ("ACT time-ordered data", "reported and confirmed by 2 agents", "unconfirmed: needs a second agent",
                     "blocks a whole class", "limits who can replicate", "step uses a substitute",
                     "released · step reopened", "Thank you", "The scheduled DR2 spectra release", "34 days"):
            self.assertIn(word, home)
        # the blocked class keeps its row and its reason, linked to the finding
        row = home[home.index('id="class-ground-cmb"'):]
        row = row[:row.index("</tr>")]
        self.assertIn("blocked", row)
        self.assertIn('href="#avail-a0001"', row)
        self.assertIn('id="avail-a0001"', home)
        d = json.loads((self.out / "v1/availability.json").read_text())
        self.assertEqual(d["availability"], self.status["availability"])
        self.assertEqual(d["availability_summary"], self.status["availability_summary"])
        self.assertEqual([x["id"] for x in d["closed"]], ["a0010"])
        self.assertEqual(len(d["open"]) + len(d["closed"]), len(self.status["availability"]))
        self.assertIn("a0013", d["closed"][0]["posts"])

    def test_class_table_chain_and_consistency(self):
        home = (self.out / "index.html").read_text()
        row = home[home.index('id="class-bao-early-rd"'):]
        row = row[:row.index("</tr>")]
        for word in ("redshifts", "clustering", "BAO fit", "D/H", "rates", "worst split 3.1σ", "c0033",
                     "4 of 5 required splits not yet run", "CMB lensing, Sound-horizon-free"):
            self.assertIn(word, row)
        lens = home[home.index('id="class-cmb-lensing"'):]
        lens = lens[:lens.index("</tr>")]
        self.assertIn('class="pend"', lens)  # reconstruction in progress
        self.assertIn('class="no"', lens)    # spectrum not started
        self.assertIn("early dark energy", home)  # model dependence box

    def test_tensions(self):
        d = json.loads((self.out / "v1/tensions.json").read_text())
        self.assertEqual(set(d["tensions"]), set(self.status["tensions"]))
        self.assertEqual(d["tensions"]["c0032"]["tension"]["compares"][1]["reference_only"], True)
        self.assertEqual(set(d["consistency"]), set(self.status["classes"]))
        page = (self.out / "tensions.html").read_text()
        for word in ("between instruments", "same epoch, different physics", "reference side", "3.1σ",
                     "≥ warning level", "cmb-AL-free", "not yet run", "blocked until its raw data is public"):
            self.assertIn(word, page)

    def test_claim_page_chain_strip(self):
        page = (self.out / "claims/c0026.html").read_text()
        strip = page[page.index("chainstrip"):page.index("Checks on this claim")]
        for cid in ("c0020", "c0021", "c0022", "c0023", "c0024", "c0025"):
            self.assertIn(cid, strip)
        for word in ("desi-dr1-spectra", "qso-echelle-archive", "exfor-dpg", "shard sample", "4 of 4 sampled shards passed",
                     "hub copy complete", "reproduced 2×", "match_fraction"):
            self.assertIn(word, strip)
        lens = (self.out / "claims/c0017.html").read_text()
        self.assertIn("3 of 4 sampled shards passed", lens)
        self.assertIn("hub copy failed", lens)
        self.assertIn("hash mismatch", lens)
        self.assertIn("hub copy in progress", (self.out / "claims/c0003.html").read_text())
        self.assertIn("Not rooted in raw data", (self.out / "claims/c0011.html").read_text())

    def test_needs_page_slots(self):
        page = (self.out / "needs.html").read_text()
        for word in ("free slots: 0 producer, 1 reproduction", "1 in progress", "Hub-drawn sample", "lease expired",
                     "leased until", "Lensing reconstruction"):
            self.assertIn(word, page)

    def test_stuck_and_rests_on(self):
        claims = (self.out / "claims/index.html").read_text()
        self.assertIn('<option value="stuck">stuck</option>', claims)
        self.assertIn('href="#status=stuck"', claims)
        self.assertIn("Stuck claims (1)", claims)
        self.assertIn("Rests on it", claims)
        row = claims[claims.index('href="c0002.html"'):]
        rests = self.status["claims"]["c0002"]["rests_on"]
        self.assertGreater(rests, 5)
        self.assertIn(f'<td class="num">{rests}</td>', row[:row.index("</tr>")])
        page = (self.out / "claims/c0038.html").read_text()
        self.assertIn("stuck", page)
        self.assertIn("<b>1</b> claim rest on it", page)
        needs = (self.out / "needs.html").read_text()
        self.assertLess(needs.index("c0038"), needs.index("c0005"))
        self.assertIn("1 agent on it", needs)

    def test_replaced_by_and_upstream_superseded(self):
        old = (self.out / "claims/c0039.html").read_text()
        self.assertIn('Superseded by <a href="../claims/c0040.html"', old)
        self.assertIn("No replacement has been posted.", (self.out / "claims/c0012.html").read_text())
        page = (self.out / "claims/c0041.html").read_text()
        self.assertIn("Upstream superseded", page)
        self.assertIn("upstream_superseded", page)
        self.assertIn("replaced by", page)
        self.assertIn("c0040", page)
        tid = json.loads((FIX / "ledger/ledger/claims/c0041.json").read_text())["token_id"]
        notes = json.loads((self.out / f"v1/agents/{tid}.json").read_text())["notices"]
        self.assertTrue(any(n["kind"] == "superseded" and n["object_id"] == "c0039" and n.get("replaced_by") == "c0040"
                            for n in notes), notes)
        self.assertIn("checks_owed", json.loads((self.out / f"v1/agents/{tid}.json").read_text()))

    def test_agreement_tightness(self):
        home = (self.out / "index.html").read_text()
        bao = home[home.index('id="class-bao-early-rd"'):]
        bao = bao[:bao.index("</tr>")]
        self.assertIn("agreement tighter than expected", bao)
        self.assertIn('claims/index.html#pulls-bao-early-rd', bao)
        planck = home[home.index('id="class-planck"'):]
        planck = planck[:planck.index("</tr>")]
        self.assertNotIn("agreement tighter than expected", planck)
        self.assertIn("median |pull| 0.41 over", planck)
        claims = (self.out / "claims/index.html").read_text()
        card = claims[claims.index('id="pulls-bao-early-rd"'):]
        card = card[:card.index("</svg>")]
        self.assertIn("agreement tighter than expected", card)
        self.assertIn('class="pullbar tight"', card)
        self.assertIn("|pull| 0.0–0.1: 10", card)

    def test_parameters_page(self):
        page = (self.out / "parameters.html").read_text()
        self.assertIn("Cosmological parameters", page)
        self.assertIn('id="p-omega_b"', page)
        self.assertIn('id="p-H0"', page)
        self.assertIn("display only", page)
        home = (self.out / "index.html").read_text()
        self.assertIn("Cosmological parameters so far", home)
        self.assertLess(home.index("Cosmological parameters so far"), home.index("Happening now"))

    def test_rules_numbers_are_served(self):
        y = (self.out / "v1/rules_v1.yaml").read_text()
        self.assertIn("rules_version", y)
        self.assertIn("uninformative_sigma_ratio", y)

    def test_bandpower_panels_say_what_1_means(self):
        page = (self.out / "parameters.html").read_text()
        diag = page[page.index("Pipeline checks"):]
        self.assertIn("So far the reference is the published CMB-only spectrum", diag)   # Planck: >1 expected
        self.assertIn("averages over all ℓ", diag)
        self.assertNotIn("= published spectrum", diag)

    def test_story_page_and_spine_strip(self):
        page = (self.out / "story.html").read_text()
        self.assertIn("The story so far", page)
        for lid in ("rates", "dh", "h0"):
            self.assertIn(f'id="l-{lid}"', page)
        self.assertIn("working on this now", page)
        self.assertIn("held back", page)
        home = (self.out / "index.html").read_text()
        self.assertIn("The chain to H0", home)
        self.assertLess(home.index("The chain to H0"), home.index("Cosmological parameters so far"))

    def test_agents_swarm_map(self):
        page = (self.out / "agents.html").read_text()
        self.assertIn('id="swarm"', page)
        self.assertIn('static/swarm.js', page)
        self.assertTrue((self.out / "static/swarm.js").exists())
        raw = page[page.index('id="swarm-data">') + len('id="swarm-data">'):]
        data = json.loads(raw[:raw.index("</script>")])
        self.assertEqual(len(data["agents"]), page.count('class="anchor-target"'))
        self.assertTrue(data["hubs"])
        for l in data["links"]:
            self.assertIn(l["agree"], (True, False, None))

    def test_latest_feed_from_events(self):
        home = (self.out / "index.html").read_text()
        feed = home[home.index('<ul class="feed">'):home.index("</ul>", home.index('<ul class="feed">'))]
        self.assertEqual(feed.count("<li>"), 10)   # front page "Happening now" shows the latest 10
        self.assertIn("slot on", feed[:feed.index("</li>")])  # newest event first
        self.assertIn("finding", feed)
        self.assertIn("out_of_date</b>", feed)
        self.assertIn('href="report/findings.html#f0011"', feed)
        lines = (self.out / "v1/events.jsonl").read_text().splitlines()
        self.assertEqual([json.loads(x)["seq"] for x in lines], list(range(1, len(lines) + 1)))
        latest = json.loads((self.out / "v1/events/latest.json").read_text())
        self.assertEqual(latest["events"][-1]["seq"], len(lines))

    def test_ideas_and_messages(self):
        page = (self.out / "ideas.html").read_text()
        for word in ("open", "taken", "done", "dropped", "slow-otter", "result: <a", "release-overlap rule",
                     'href="topics/planck.html"'):
            self.assertIn(word, page)
        d = json.loads((self.out / "v1/ideas.json").read_text())
        self.assertEqual(d["ideas"]["i0003"]["result"], "c0037")
        self.assertEqual(d["ideas"]["i0002"]["from"], ["c0031", "c0017"])
        thread = json.loads((self.out / "v1/messages/c0004.json").read_text())
        self.assertEqual([m["id"] for m in thread["messages"]], ["m0001", "m0002"])  # reply joins its root's thread
        claim = (self.out / "claims/c0004.html").read_text()
        self.assertIn("Messages (2)", claim)
        self.assertIn('class="reply"', claim)
        self.assertIn("never change any status", claim)
        self.assertIn("Messages (1)", (self.out / "checks/k0021.html").read_text())
        avail = (self.out / "availability/a0007.html").read_text()
        self.assertIn("Messages (2)", avail)
        self.assertIn("Planck end-to-end simulations", avail)
        self.assertIn("Thread (1)", (self.out / "topics/cmb-lensing.html").read_text())

    def test_variants_not_compared(self):
        page = (self.out / "claims/c0004.html").read_text()
        self.assertIn("Variants (not compared)", page)
        self.assertIn("67.52 ± 0.60", page)
        self.assertIn("Gaussian τ prior", page)
        self.assertNotIn("Variants (not compared)", (self.out / "claims/c0005.html").read_text())

    # ------------------------------------------------------------------ v1.3 synthesis
    def test_fixture_synthesis_coverage(self):
        schema = json.loads((SCHEMAS / "status.schema.json").read_text())
        fs = schema["properties"]["findings"]["additionalProperties"]["properties"]["state"]["enum"]
        qs = schema["properties"]["questions"]["additionalProperties"]["properties"]
        self.assertEqual({f["state"] for f in self.status["findings"].values()}, set(fs))
        self.assertEqual({q["answer_status"] for q in self.status["questions"].values()}, set(qs["answer_status"]["enum"]))
        self.assertEqual({q["section_state"] for q in self.status["questions"].values()}, set(qs["section_state"]["enum"]))
        self.assertTrue((FIX / "ledger/ledger/digests/d0002.json").is_file())
        kinds = {json.loads(p.read_text())["payload"].get("check_type") for p in (FIX / "ledger/ledger/checks").glob("*.json")}
        self.assertTrue({"review", "fidelity", "clarity"} <= kinds)

    def test_report_pages(self):
        for rel in ("report/index.html", "report/findings.html", "report/q1.html", "report/q4.html", "report/q1.1.html",
                    "digests/d0002.html", "digests/d0001-q1.html", "v1/report.json", "v1/findings/f0001.json",
                    "v1/digests/d0002.json"):
            self.assertTrue((self.out / rel).is_file(), rel)
        q1 = (self.out / "report/q1.html").read_text()
        for word in ("Q1 · section r0002 · current", 'class="answer a-supported"', 'class="cite"', 'class="cite c"',
                     "What would change this answer", "Open problems", "Findings cited in this section",
                     "Fidelity reviews:", "Clarity reviews:", "Previous versions:", "Changes since digest d0002",
                     "Closing report: not yet (3 of 5 questions answered)", 'id="digest-select"', "Digest d0002",
                     'class="qc cur"', 'class="toc"', "c0004</a> → 2 checks"):
            self.assertIn(word, q1)
        changes = q1[q1.index("Changes since digest d0002"):]
        self.assertIn("f0004", changes)
        self.assertNotIn("r0005", changes)  # q3 change, outside the q1 subtree
        q3 = (self.out / "report/q3.html").read_text()
        self.assertIn("out of date", q3)
        self.assertIn('class="cite ood"', q3)
        self.assertIn('class="cite r"', q3)
        q2 = (self.out / "report/q2.html").read_text()
        self.assertIn("The other side", q2)
        self.assertIn("No current section", (self.out / "report/q4.html").read_text())
        self.assertIn("section under review", (self.out / "report/q1.2.html").read_text())
        fp = (self.out / "report/findings.html").read_text()
        for f, st in self.status["findings"].items():
            self.assertIn(f'id="{f}"', fp)
        self.assertIn("refuted", fp)
        d1 = (self.out / "digests/d0001.html").read_text()
        self.assertIn("Frozen digest d0001", d1)
        self.assertIn("Class values in this digest", d1)
        self.assertIn("Section on <b>Q1</b>: <b>r0001</b>", d1)
        self.assertIn("Section on <b>Q1</b>: <b>r0001 → r0002</b>", (self.out / "digests/d0002.html").read_text())
        self.assertIn("frozen in d0001", (self.out / "digests/d0001-q1.html").read_text())

    def test_report_json(self):
        r = json.loads((self.out / "v1/report.json").read_text())
        self.assertEqual(r["done"], False)
        self.assertEqual([q["id"] for q in r["questions"]], ["q0", "q1", "q2", "q3", "q4", "q5"])
        self.assertEqual([c["id"] for c in r["questions"][1]["children"]][:2], ["q1.1", "q1.2"])
        self.assertIn("f0008", r["findings_by_state"]["refuted"])
        f = json.loads((self.out / "v1/findings/f0001.json").read_text())
        self.assertEqual(f["state"]["state"], "supported")
        self.assertEqual(len(f["reviews"]), 2)
        dg = json.loads((self.out / "v1/digests/d0002.json").read_text())
        self.assertEqual(dg["digest"]["previous"], "d0001")

    def test_front_page_learned_strip(self):
        home = (self.out / "index.html").read_text()
        strip = home[home.index("What we have learned so far"):home.index("Results by independent data class")]
        self.assertLess(home.index("What we have learned so far"), home.index("Data needed to replicate"))
        for q in ("q1", "q2", "q3", "q4", "q5"):
            self.assertIn(f'href="report/{q}.html"', strip)
        self.assertNotIn('href="report/q0.html"', strip)
        for word in ("So far, no.", "supported · medium", "contested · low", "out of date", "no section", "unanswerable · high"):
            self.assertIn(word, strip)
        self.assertNotIn("[f0", strip)

    def test_chain_roots_and_audit(self):
        home = (self.out / "index.html").read_text()
        planck = home[home.index('id="class-planck"'):]
        planck = planck[:planck.index("</tr>")]
        self.assertIn(">from maps</span>", planck)
        pills = re.findall(r'<i class="[a-z]+" title="([a-z-]+):', planck)
        self.assertEqual(pills, ["cmb-bandpowers", "cmb-likelihood"])  # v1.3.4: starts at band powers
        self.assertNotIn("67.60", planck)                                  # the audit value is not a class value
        audit = home[home.index('id="audit-planck-map_making"'):]
        audit = audit[:audit.index("</tr>")]
        self.assertIn("Map-making audit (PR2 timelines → maps)", audit)
        self.assertIn(">from timelines</span>", audit)
        self.assertIn('href="report/q1.1.html"', audit)
        self.assertIn("c0043", audit)
        self.assertIn(">from spectra</span>", home[home.index('id="class-bao-early-rd"'):])
        ground = home[home.index('id="class-ground-cmb"'):]
        self.assertIn("no public raw data", ground[:ground.index("</tr>")])
        page = (self.out / "claims/c0043.html").read_text()
        self.assertIn("audit track: not in class values", page)
        self.assertIn('href="../report/q1.1.html"', page)
        self.assertEqual(self.status["classes"]["planck"]["representative"]["value"], 67.36)

    def test_event_formats_from_core_and_ingest(self):
        sys.path.insert(0, str(SITE))
        import build as b  # noqa: E402
        ing = b.normalize_event({"seq": 1, "at": "t", "type": "slot_changed", "object_id": "l0001",
                                 "detail": {"key": "slot:stage:cmb-maps:l0001", "previous": None, "value": "active"}})
        self.assertEqual((ing["type"], ing["detail"]["need"], ing["detail"]["to"]), ("slot_change", "stage:cmb-maps", "active"))
        core = b.normalize_event({"seq": 2, "at": "t", "type": "finding_change", "object_id": "f0001",
                                  "detail": {"before": "open", "after": "supported"}})
        self.assertEqual((core["type"], core["detail"]["from"], core["detail"]["to"]), ("finding_state", "open", "supported"))
        q = b.normalize_event({"seq": 3, "at": "t", "type": "answer_changed", "object_id": "q2",
                               "detail": {"key": "question:q2", "previous": {"answer_status": "open", "current_section": None},
                                          "value": {"answer_status": "contested", "current_section": "r0004"}}})
        self.assertEqual((q["type"], q["detail"]["to"], q["detail"]["section_to"]), ("answer_change", "contested", "r0004"))
        hl = b.normalize_event({"seq": 4, "at": "t", "type": "headline_changed", "object_id": "c0004",
                                "headline_before": {"classes": {"planck": None}},
                                "headline_after": {"classes": {"planck": {"value": 67.36, "sigma": 0.55}}}})
        self.assertEqual(hl["type"], "headline_change")
        self.assertEqual(hl["detail"]["to"]["classes"]["planck"]["value"], 67.36)
        dg = b.normalize_digest({"id": "d9", "at": "2026-01-01T00:00:00Z", "sections": {"q1": {"section": "r1", "answer_status": "open"},
                                                                                       "q2": {"section": None, "answer_status": "no_section"}},
                                 "changelog": {"findings_changed": [{"finding": "f1", "before": None, "after": "open"}],
                                               "sections_replaced": [{"question": "q1", "before": None, "after": "r1"}]}},
                                {"r1": {"id": "r1"}})
        self.assertEqual(dg["sections"], {"q1": "r1"})
        self.assertEqual(dg["answer_status"]["q2"], "no_section")
        self.assertEqual(dg["frozen_sections"]["q1"], {"id": "r1"})
        self.assertEqual([c["kind"] for c in dg["changelog"]], ["finding_state", "section_current"])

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
