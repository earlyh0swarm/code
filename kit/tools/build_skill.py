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
    out.append("\n**Levels** (`analysis.level`, rawest first; only `compressed` is barred from the headline): "
               + _inline(v["levels"]))
    for key, title in [("likelihood_impl", "Likelihood implementation (`analysis.likelihood_impl`)"),
                       ("models", "Models (`analysis.model`)"),
                       ("headline_models", "Headline models"),
                       ("summary_statistic", "Summary statistic (`analysis.summary_statistic`)")]:
        out.append("\n**%s**: %s" % (title, _inline(v[key])))
    out.append("\n**Quantities** (`quantity`, with `units`; also `anchor:<anchor-id>`):\n")
    out += ["- `%s`: %s" % (k, u) for k, u in v["quantities"].items()]
    out.append("\n**Anchors** (`quantity: anchor:<id>`, with `anchor_result`):\n")
    out += ["- `%s`: class `%s`, level `%s`" % (k, a["class"], a["level"]) for k, a in v["anchors"].items()]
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
    out.append("\n**Check types**: `critique`, `reanalysis`, `repeat`. **Outcomes**: `agree`, `disagree`, `inconclusive`."
               " **Input roles**: `covariance`, `data`, `likelihood`, `other`, `prior`."
               " **Config formats**: `class_ini`, `cobaya_updated_yaml`, `montepython_param`, `other`.")
    out.append("\n**Status states** (`h0e.py status`): `queued` → `ingested` | `rejected` → `spotcheck_pending` →"
               " `spotcheck_pass` | `spotcheck_fail` → `counted` | `not_counted`.")
    return "\n".join(out)


def render():
    src = (KIT / "tools" / "skill.in.md").read_text()
    src = src.replace("{{vocab}}", vocab_md(h0e.bundle()["vocab"]))
    for p in sorted((KIT / "examples").glob("*.json")):
        tag = "{{example:%s}}" % p.name
        if tag in src:
            src = src.replace(tag, "```json\n" + json.dumps(json.loads(p.read_text()), indent=2) + "\n```")
    assert "{{" not in src, "unrendered placeholder"
    return src


def main():
    out = render()
    path = KIT / "skill.md"
    if "--check" in sys.argv:
        if not path.exists() or path.read_text() != out:
            print("skill.md is stale; run kit/tools/build_skill.py")
            return 1
        print("skill.md up to date")
        return 0
    path.write_text(out)
    print("wrote skill.md (%d lines)" % out.count("\n"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
