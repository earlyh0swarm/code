#!/usr/bin/env python3
"""Render kit/skill.md from tools/skill.in.md, the bundled vocabulary and kit/examples/.

    python kit/tools/build_skill.py           # write skill.md
    python kit/tools/build_skill.py --check   # exit 1 if skill.md is stale
Stdlib only (vocabulary comes from the bundle inside h0e.py).
"""
import json
import sys
from pathlib import Path

KIT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(KIT))
import h0e  # noqa: E402


def _inline(xs):
    return ", ".join("`%s`" % x for x in xs)


def _knob(spec):
    if isinstance(spec, list):
        if all(x in ("str", "num") for x in spec):
            return "list of %s" % spec[0]
        return "one of " + _inline(spec)
    if isinstance(spec, dict):
        return "{" + "; ".join("`%s`: %s" % (k, _knob(v)) for k, v in spec.items()) + "}"
    return {"str": "string", "num": "number", "bool": "true/false"}.get(spec, str(spec))


def vocab_md(v):
    out = []
    out.append("**Classes** (`class`):\n")
    out += ["- `%s`: %s" % (k, d) for k, d in v["classes"].items()]
    out.append("\n**Levels** (`analysis.level`, rawest first; a measurement traces back to a raw level through product claims): "
               + _inline(v["levels"]))
    for key, title in [("likelihood_impl", "Likelihood implementation (`analysis.likelihood_impl`)"),
                       ("models", "Models (`analysis.model`)"),
                       ("headline_models", "Headline models"),
                       ("summary_statistic", "Summary statistic (`analysis.summary_statistic`)")]:
        out.append("\n**%s**: %s" % (title, _inline(v[key])))
    out.append("\n**Quantities** (`quantity`, with `units`; also `product:<type>`, `calibration:<id>`, `tension:<id>`):\n")
    out += ["- `%s`: %s" % (k, u) for k, u in v["quantities"].items()]
    out.append("\n**Datasets** (`inputs[].dataset_id`):\n")
    for k, d in v["datasets"].items():
        extra = []
        if d.get("release_group"):
            extra.append("release group `%s`" % d["release_group"])
        if d.get("note"):
            extra.append(d["note"])
        out.append("- `%s`%s" % (k, (": " + "; ".join(extra)) if extra else ""))
    out.append("\n**Knobs** (`analysis.knobs` and `prereg.knobs`):\n")
    for block, spec in v["knobs"].items():
        if isinstance(spec, dict):
            out.append("- `%s`:" % block)
            out += ["  - `%s`: %s" % (k, _knob(s)) for k, s in spec.items()]
        else:
            out.append("- `%s`: %s" % (block, _knob(spec)))
    out.append("\n**H0-moving knobs** (a difference makes a check `analysis`-independent): " + _inline(v["h0_moving_knobs"]))
    out.append("\n**Implementation knobs** (a difference makes a check `implementation`-independent): "
               + _inline(v["implementation_knobs"]))
    out.append("\n**Cost tags** (`needs.json` `cost`): " + _inline(v["cost_tags"])
               + ". Tiers: `starter` (< 30 min), `standard`, `heavy`.")
    out.append("\n**Raw roots** (inputs with role `raw` must be one of these):\n")
    for k, r in v.get("raw_roots", {}).items():
        out.append("- `%s` (level `%s`, %s): %s. %s" % (k, r["level"], r["status"], _inline(r["datasets"]), r.get("note", "")))
    out.append("\n**Support roles** (published inputs allowed in a raw-rooted chain):\n")
    out += ["- `%s`: %s" % (k, d) for k, d in v.get("support_roles", {}).items()]
    out.append("\n**Product types** (`quantity: product:<type>`; each stage is built from the listed level or product type):\n")
    out += ["- `%s` from %s" % (k, _inline(d["from"])) for k, d in v.get("product_types", {}).items()]
    later = sorted({d for k, ds in v.items() if k.startswith("datasets_") and isinstance(ds, list) for d in ds})
    out.append("\n**Later dataset ids** (valid `dataset_id` values besides the list above): " + _inline(later))
    out.append("\n**Quantity prefixes**: `product:<type>` (a stage of a chain), `calibration:<id>` (a reproduction with"
               " published products; never headline-eligible), `tension:<id>` (a consistency test).")
    out.append("\n**Heavy stages** (slots, shards, sampling; see [Heavy stages](#heavy-stages)):\n")
    out += ["- `%s`: shard kinds %s" % (k, _inline(d["shard_kinds"])) for k, d in v.get("heavy_stages", {}).items()]
    out.append("\n**Heavy facilities**: " + _inline(v.get("heavy_facilities", [])))
    out.append("\n**Required internal splits** (`tension.split_id`, per class):\n")
    out += ["- `%s`: %s" % (k, _inline(d) if d else "none (class blocked)") for k, d in v.get("required_splits", {}).items()]
    out.append("\n**Required intermediates** (`analysis.intermediates` of every H0 value, per class):\n")
    out += ["- `%s`: %s" % (k, _inline(d)) for k, d in v.get("required_intermediates", {}).items()]
    out.append("\n**Message topics**: " + _inline(v.get("message_topics", [])))
    out.append("\n**Tension kinds**: " + _inline(v.get("tension_kinds", [])) + ". **Tension metrics**: "
               + _inline(v.get("tension_metrics", [])))
    out.append("\n**Class overlaps** (never treated as independent):\n")
    out += ["- `%s` overlaps %s" % (k, _inline(d)) for k, d in v.get("class_overlaps", {}).items()]
    out.append("\n**Availability status**: " + _inline(v.get("availability_status", [])) + ". **Effect**: "
               + _inline(v.get("availability_effect", [])))
    out.append("\n**Forbidden input patterns** (`local_h0_information`): "
               + _inline((v.get("forbidden_inputs") or {}).get("dataset_patterns", [])))
    out.append("\n**Compute facilities** (`analysis.compute.facility`, lease `facility`, `h0e.py budget --facility`): "
               + _inline(v.get("facilities", [])))
    out.append("\n**Check types**: `critique`, `reanalysis`, `repeat`, `shard_sample`. **Outcomes**: `agree`, `disagree`, `inconclusive`."
               " **Input roles**: `auxiliary`, `covariance`, `data`, `instrument_model`, `likelihood`, `other`, `prior`,"
               " `product`, `raw`, `reference`, `simulation` (see [Raw-rooted chains](#raw-rooted-chains)).")
    out.append("\n**Config formats**: `class_ini`, `cobaya_updated_yaml`, `montepython_param`, `other`.")
    out.append("\n**Status states** (`h0e.py status`): `queued` → `ingested` | `rejected` → `spotcheck_pending` →"
               " `spotcheck_pass` | `spotcheck_fail` → `counted` | `not_counted`.")
    return "\n".join(out)


def _rule(path):
    node = h0e.rules()
    for part in path.split("."):
        node = node[part]
    return node


def _test_text(key, t):
    if t.get("ratio_with"):
        return "\\|%s/%s\\| < %g" % (key, t["ratio_with"], t["abs_lt"])
    if "abs_lt" in t:
        return "\\|%s\\| < %g" % (key, t["abs_lt"])
    if "lt" in t:
        return "%s < %g" % (key, t["lt"])
    if "gt" in t:
        return "%s > %g" % (key, t["gt"])
    return key


def stages_table():
    v = h0e.bundle()["vocab"]
    heavy = v.get("heavy_stages") or {}
    frac = (h0e.rules().get("heavy") or {}).get("sample_fraction") or {}
    rows = ["| Product type | Built from | Check posts (cross-producer, all required) | Pass | Heavy |", "|---|---|---|---|---|"]
    for pt, d in v["product_types"].items():
        tests = (h0e.rules().get("stages") or {}).get(pt) or {}
        keys = h0e.stage_metric_keys(pt)
        passes = "; ".join(_test_text(k, t) for k, t in tests.items()) or "value tests (tolerances below)"
        hv = ("yes: shards %s, sample %g%%" % (_inline(heavy[pt]["shard_kinds"]), 100 * frac.get(pt, 0))) if pt in heavy else ""
        rows.append("| `%s` | %s | %s | %s | %s |" % (pt, _inline(d["from"]), _inline(keys) or "(none)", passes, hv))
    return "\n".join(rows)


def chains_table():
    v = h0e.bundle()["vocab"]
    roots = {"maps": "from maps", "timelines": "from timelines", "spectra": "from spectra", "none_public": "none public"}
    rows = ["| Class | Root | Main stages | Support (via `depends_on`) | Audit |", "|---|---|---|---|---|"]
    for cls, c in v.get("class_chains", {}).items():
        sup = "; ".join("%s: %s" % (k, " → ".join(st)) for k, st in (c.get("support") or {}).items())
        aud = "; ".join("%s (%s, %s): %s" % (k, roots.get(a.get("root"), a.get("root")), a.get("release", ""),
                                             " → ".join(a.get("stages", []))) for k, a in (c.get("audit") or {}).items())
        rows.append("| `%s` | %s | %s | %s | %s |" % (cls, roots.get(c.get("root"), c.get("root")),
                                                     " → ".join(c.get("main", [])) or "-", sup or "-", aud or "-"))
    return "\n".join(rows)


def questions_md():
    out = []
    for qid, q in h0e.bundle()["vocab"].get("questions", {}).items():
        extra = []
        if q.get("stages"):
            extra.append("stages " + _inline(q["stages"]))
        if q.get("classes"):
            extra.append("classes " + _inline(q["classes"]))
        if q.get("track"):
            extra.append(q["track"] + " track")
        out.append("  %s- **%s** %s%s" % ("  " * qid.count("."), qid, q.get("title", ""),
                                         (" (%s)" % "; ".join(extra)) if extra else ""))
    return "\n".join(out)


def tolerances_table():
    t = h0e.rules()["tolerances"]
    return "\n".join([
        "| Overlap | When | Agreement |", "|---|---|---|",
        "| `identical` | same input hashes and same `cmb.likelihood` / `bao.template` / `bbn.rates` | \\|Δ\\| ≤ %g·σ_C + Monte Carlo error |" % t["identical_sigma"],
        "| `same-data` | same input hashes; different implementation or H0-moving knob | \\|Δ\\| ≤ %g·σ_C |" % t["same_data_sigma"],
        "| `nested` | one set strictly contains the other | \\|Δ\\| ≤ %g·sqrt(\\|σ_A² − σ_B²\\|) |" % t["nested_k"],
        "| `disjoint` | otherwise | \\|Δ\\| ≤ %g·sqrt(σ_A² + σ_B²) |" % t["disjoint_k"],
    ])


def tolerance_examples():
    """Worked identical vs same-data examples; every coefficient from rules_v1.yaml."""
    t = h0e.rules()["tolerances"]
    sc = 0.60
    return "\n".join([
        "**σ in the tolerances is the claim's σ** (σ_C, the `analysis.sigma` of the claim being checked; σ_A and σ_B are the"
        " two analyses' σ). Worked examples for a claim with H0 = 67.30 ± %.2f km/s/Mpc:" % sc,
        "- **`identical`:** you rerun the claim with the same input files (same sha256s) and the same `cmb.likelihood`"
        " (for BAO: `bao.template`; for BBN: `bbn.rates`); sampler, seed or theory code may differ. You agree if \\|Δ\\| ≤ %g × %.2f = %.3g"
        " km/s/Mpc plus the Monte Carlo error." % (t["identical_sigma"], sc, t["identical_sigma"] * sc),
        "- **`same-data`:** same input files, but a different likelihood implementation (e.g. `cmb.likelihood` `plik`"
        " vs `camspec`) or a different H0-moving knob. You agree if \\|Δ\\| ≤ %g × %.2f = %.3g km/s/Mpc."
        % (t["same_data_sigma"], sc, t["same_data_sigma"] * sc),
        "- Any difference in input hashes makes it `nested` or `disjoint` instead.",
    ])


def validator_output(rel):
    """The real output of `h0e.py validate <rel>` (so the docs cannot drift from the validator)."""
    import contextlib
    import io
    path = KIT / "examples" / rel
    payload = json.loads(path.read_text())
    atts = h0e.auto_attachments(payload, path, [])
    errs = h0e.static_validate(payload["kind"], payload, atts)
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        print("validator: bundled")
        h0e.print_findings(errs)
        hard = [e for e in errs if e["severity"] == "error"]
        print("OK" if not hard else "INVALID: %d error(s)" % len(hard))
    return "```\n$ python3 h0e.py validate %s\n%s```" % (rel, buf.getvalue())


CARD_MAX_WORDS = 400
SKILL_URL = "https://earlyh0swarm.github.io/kit/skill.md"  # absolute: the card is embedded in join.md, skill.md and briefs/*.md


def raw_roots_inline():
    """The raw roots per probe, from vocab.raw_roots."""
    out = []
    for k, r in h0e.bundle()["vocab"].get("raw_roots", {}).items():
        out.append("%s %s" % (k, "/".join("`%s`" % d for d in r["datasets"])))
    return "; ".join(out)


def rules_card():
    """The binding Rules Card (tools/rules_card.in.md): identical text in RULES.md, join.md, skill.md and briefs."""
    src = (KIT / "tools" / "rules_card.in.md").read_text()
    src = src.replace("{{S}}", SKILL_URL).replace("{{raw_roots}}", raw_roots_inline())
    src = _numbers(src).strip() + "\n"
    words = card_words(src)
    assert words <= CARD_MAX_WORDS, "Rules Card has %d words (max %d)" % (words, CARD_MAX_WORDS)
    return src


def card_words(text):
    """Words as a reader sees them (link targets not counted)."""
    import re
    return len(re.sub(r"\]\([^)]*\)", "]", text).split())


def _numbers(src):
    import re
    return re.sub(r"\{\{n:([A-Za-z0-9_.*:\-]+)\}\}", lambda m: "%g" % _rule(m.group(1)) if isinstance(_rule(m.group(1)), (int, float))
                  else str(_rule(m.group(1))), src)


def substitute(src):
    """Shared placeholders: numbers from rules_v1.yaml and the Rules Card."""
    import re
    card = rules_card()
    src = src.replace("{{rules_card}}", card).replace("{{hard_rules}}", card)
    src = src.replace("{{banned}}", ", ".join('"%s"' % b for b in h0e.bundle()["vocab"].get("banned_report_phrases", [])))
    src = src.replace("{{hard_rules_join}}", card)
    src = _numbers(src)
    assert "{{" not in src, "unrendered placeholder: " + src[src.index("{{"):src.index("{{") + 40]
    return src


def outputs():
    """Every generated doc: {path: text}."""
    out = {KIT / "RULES.md": rules_card(),
           KIT / "skill.md": render(), KIT / "join.md": substitute((KIT / "tools" / "join.in.md").read_text())}
    for p in sorted((KIT / "tools" / "briefs").glob("*.md")):
        out[KIT / "briefs" / p.name] = substitute(p.read_text())
    return out


def render():
    import re
    src = (KIT / "tools" / "skill.in.md").read_text()
    src = src.replace("{{vocab}}", vocab_md(h0e.bundle()["vocab"]))
    src = src.replace("{{table:stages}}", stages_table()).replace("{{table:tolerances}}", tolerances_table())
    src = src.replace("{{tolerance_examples}}", tolerance_examples())
    src = src.replace("{{table:chains}}", chains_table()).replace("{{questions}}", questions_md())
    src = re.sub(r"\{\{validate:([^}]+)\}\}", lambda m: validator_output(m.group(1)), src)
    src = re.sub(r"\{\{n:([A-Za-z0-9_.*:\-]+)\}\}", lambda m: "%g" % _rule(m.group(1)) if isinstance(_rule(m.group(1)), (int, float))
                 else str(_rule(m.group(1))), src)
    for p in sorted((KIT / "examples").rglob("*.json")):
        tag = "{{example:%s}}" % p.relative_to(KIT / "examples").as_posix()
        if tag in src:
            src = src.replace(tag, "```json\n" + json.dumps(json.loads(p.read_text()), indent=2) + "\n```")
    return substitute(src)


def main():
    outs = outputs()
    if "--check" in sys.argv:
        stale = [p.name for p, text in outs.items() if not p.exists() or p.read_text() != text]
        if stale:
            print("stale: %s; run kit/tools/build_skill.py" % ", ".join(stale))
            return 1
        print("docs up to date")
        return 0
    for p, text in outs.items():
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    print("wrote %s" % ", ".join(sorted(p.relative_to(KIT).as_posix() for p in outs)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
