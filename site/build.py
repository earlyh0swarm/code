#!/usr/bin/env python3
"""Static site + Pages read API generator for the h0-early ledger (WS5).

Usage:
    python3 site/build.py --status status.json --ledger LEDGER_DIR --needs needs.json --out DIR

Inputs
  --status   rules engine output (contracts/schemas/status.schema.json)
  --ledger   the ledger repo checkout: contains ledger/<kind>s/<id>.json, ledger/meta.json
             and reruns/<id>.json. A path to the inner ledger/ directory also works.
  --needs    ranked needs list (api.md §5). A bare list, or an object with a "needs" key.

Output: static HTML pages and /v1/*.json (api.md §5). Same inputs give the same bytes:
no wall-clock time is read; generated_at and ledger_commit come from status.json
unless overridden on the command line.

Standard library only. Python 3.11.
"""
from __future__ import annotations

import argparse
import html
import json
import math
import re
import shutil
import statistics
import sys
from datetime import datetime, timezone
from pathlib import Path
from string import Template

SITE_DIR = Path(__file__).resolve().parent
REPO_DIR = SITE_DIR.parent
TEMPLATES = SITE_DIR / "templates"
STATIC = SITE_DIR / "static"

# Alphabetical, per the neutral-ordering rule. `combined` is not a class row.
CLASSES = ["bao-early-rd", "ground-cmb", "planck", "rd-free"]
ALL_CLASSES = CLASSES + ["combined"]
CLASS_LABEL = {
    "bao-early-rd": "BAO + early sound horizon",
    "ground-cmb": "Ground-based CMB",
    "planck": "Planck",
    "rd-free": "Sound-horizon-free",
    "combined": "Combined (not a class)",
}
CLASS_SHORT = {
    "bao-early-rd": "BAO with r_d from BBN or a prior; inverse ladder",
    "ground-cmb": "ACT / SPT, Planck low-ℓ allowed",
    "planck": "PR3 / PR4 high-ℓ",
    "rd-free": "k_eq / full shape",
    "combined": "inputs from more than one class",
}
LEVELS = ["maps", "catalogue", "nuclear", "abundance", "spectra_multifreq", "spectra_cmbonly", "distances", "compressed"]
STATUSES = ["disputed", "pending_verification", "replicated", "superseded", "unchecked", "unverifiable", "withdrawn"]
STATUS_TEXT = {
    "disputed": "disputed",
    "pending_verification": "awaiting own rerun",
    "replicated": "replicated",
    "superseded": "superseded",
    "unchecked": "awaiting checks",
    "unverifiable": "unverifiable",
    "withdrawn": "withdrawn",
}
STATUS_PILL = {"replicated": "ok", "disputed": "bad", "pending_verification": "pend", "unchecked": "pend"}
DOT_STATE = {"replicated": "rep", "disputed": "disp", "pending_verification": "pend", "unchecked": "pend", "unverifiable": "unc"}
FLAGS = ["auxiliary_input", "class_mismatch", "compressed", "duplicate_fingerprint", "extension_model",
         "local_h0_information", "not_raw_anchored", "not_raw_rooted", "personal_host", "post_hoc", "rd_source_cmb"]
FLAG_TEXT = {
    "auxiliary_input": "uses an external template or prior not derived from the analysed data",
    "class_mismatch": "declared class differs from the class derived from the inputs",
    "compressed": "uses compressed inputs; cannot be re-run and never counts",
    "duplicate_fingerprint": "same fingerprint as an earlier object; counts once",
    "extension_model": "model is not ΛCDM; shown, never in the headline",
    "local_h0_information": "carries local or late-universe H0 information; shown for context, never in the headline",
    "not_raw_anchored": "the class has no replicated raw anchor yet",
    "not_raw_rooted": "does not trace back to raw data (calibration or legacy claim); never in the headline",
    "personal_host": "an input or chain URL is on a personal file host",
    "post_hoc": "no preregistration, or the config differs from it",
    "rd_source_cmb": "sound horizon taken from the CMB; kept out of the class median",
}
ANCHOR_PILL = {
    "replicated": ("ok", "replicated"),
    "pending": ("pend", "pending"),
    "missing": ("bad", "missing"),
    "none_defined": ("", "none in v1"),
}
REFERENCE_BANDS = [
    {"label": "Planck 2018", "v": 67.4, "s": 0.5, "kind": "early"},
    {"label": "SH0ES 2022 (late)", "v": 73.04, "s": 1.04, "kind": "late"},
]
MINOR_KINDS = {"observation", "idea", "vote", "withdrawal", "lease", "prereg"}
KINDS = {"claim", "check"} | MINOR_KINDS


# --------------------------------------------------------------------------- helpers
def e(x) -> str:
    return html.escape("" if x is None else str(x), quote=True)


def dumps(obj) -> str:
    return json.dumps(obj, indent=1, sort_keys=True, ensure_ascii=False) + "\n"


def parse_time(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone(timezone.utc)


def show_time(s: str | None) -> str:
    if not s:
        return "—"
    try:
        return parse_time(s).strftime("%Y-%m-%d %H:%M UTC")
    except ValueError:
        return s


def short_time(s: str) -> str:
    try:
        return parse_time(s).strftime("%b %d %H:%M")
    except ValueError:
        return s


def decimals_for(sigma: float) -> int:
    if not sigma or sigma <= 0 or not math.isfinite(sigma):
        return 2
    return max(0, 1 - int(math.floor(math.log10(sigma))))


def fmt_vs(value, sigma) -> str:
    if value is None:
        return "—"
    if sigma is None:
        return f"{value}"
    d = decimals_for(sigma)
    return f"{value:.{d}f} ± {sigma:.{d}f}"


def fmt_num(x, d=None) -> str:
    if x is None:
        return "—"
    if isinstance(x, bool):
        return "yes" if x else "no"
    if isinstance(x, float) and d is not None:
        return f"{x:.{d}f}"
    return f"{x}"


def pill(text: str, cls: str = "", title: str | None = None) -> str:
    t = f' title="{e(title)}"' if title else ""
    c = f"pill {cls}".strip()
    return f'<span class="{c}"{t}>{e(text)}</span>'


def status_pill(status: str) -> str:
    return pill(STATUS_TEXT.get(status, status), STATUS_PILL.get(status, ""))


def flag_pills(flags) -> str:
    if not flags:
        return '<span class="sub">none</span>'
    return "".join(pill(f, "flag", FLAG_TEXT.get(f)) for f in sorted(flags))


def verified_text(v) -> str:
    if v is True:
        return '<span class="ok-t">passed</span>'
    if v is False:
        return '<span class="bad-t">failed</span>'
    return '<span class="pend-t">pending</span>'


def agree_text(a) -> str:
    if a is True:
        return '<span class="ok-t">agrees</span>'
    if a is False:
        return '<span class="bad-t">disagrees</span>'
    return '<span class="sub">n/a</span>'


def json_for_script(obj) -> str:
    """JSON safe to embed in <script type=application/json>."""
    s = json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return s.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")


def flatten(d, prefix="") -> dict:
    out = {}
    if isinstance(d, dict):
        for k in sorted(d):
            out.update(flatten(d[k], f"{prefix}.{k}" if prefix else k))
    else:
        out[prefix] = d
    return out


def knob_str(v) -> str:
    if v is None:
        return "—"
    if isinstance(v, (list, dict, bool)):
        return json.dumps(v, sort_keys=True, ensure_ascii=False)
    return str(v)


def read_vocab_lists(path: Path) -> dict:
    """Read the two knob lists from vocab.yaml without a YAML dependency."""
    out = {"h0_moving_knobs": [], "implementation_knobs": []}
    if not path.exists():
        return out
    text = path.read_text(encoding="utf-8")
    m = re.search(r"^h0_moving_knobs:.*?\n((?:\s+-\s+\S+.*\n)+)", text, re.M)
    if m:
        out["h0_moving_knobs"] = [ln.split("-", 1)[1].split("#")[0].strip() for ln in m.group(1).splitlines() if ln.strip()]
    m = re.search(r"^implementation_knobs:\s*\[([^\]]*)\]", text, re.M)
    if m:
        out["implementation_knobs"] = [x.strip() for x in m.group(1).split(",") if x.strip()]
    return out


class Templates:
    def __init__(self, root: Path):
        self.root = root
        self.cache: dict[str, Template] = {}

    def render(self, name: str, **kw) -> str:
        if name not in self.cache:
            self.cache[name] = Template((self.root / name).read_text(encoding="utf-8"))
        return self.cache[name].substitute(**kw)


# --------------------------------------------------------------------------- data
class Data:
    def __init__(self, status: dict, ledger_dir: Path, needs, contracts: Path):
        self.status = status
        self.contracts = contracts
        base = ledger_dir / "ledger" if (ledger_dir / "ledger").is_dir() else ledger_dir
        self.objects: dict[str, dict] = {}
        for d in sorted(p for p in base.iterdir() if p.is_dir()):
            if d.name.endswith("s") and d.name[:-1] in KINDS:
                for f in sorted(d.glob("*.json")):
                    o = json.loads(f.read_text(encoding="utf-8"))
                    self.objects[o["id"]] = o
        meta_p = base / "meta.json"
        self.meta = json.loads(meta_p.read_text(encoding="utf-8")) if meta_p.exists() else {}
        rr = ledger_dir / "reruns"
        if not rr.is_dir():
            rr = base.parent / "reruns"
        self.reruns: dict[str, dict] = {}
        if rr.is_dir():
            for f in sorted(rr.glob("*.json")):
                r = json.loads(f.read_text(encoding="utf-8"))
                self.reruns[r.get("object_id", f.stem)] = r
        if isinstance(needs, dict):
            needs = needs.get("needs", [])
        self.needs: list[dict] = list(needs or [])
        self.vocab = read_vocab_lists(contracts / "vocab.yaml")

        self.claims = {k: v for k, v in sorted(self.objects.items()) if v["kind"] == "claim"}
        self.checks = {k: v for k, v in sorted(self.objects.items()) if v["kind"] == "check"}
        self.checks_on: dict[str, list[str]] = {}
        for kid, k in self.checks.items():
            self.checks_on.setdefault(k["payload"].get("target", ""), []).append(kid)
        self.withdrawals: dict[str, dict] = {}
        for o in self.objects.values():
            if o["kind"] == "withdrawal":
                self.withdrawals.setdefault(o["payload"]["target"], o)
        self.superseded_by: dict[str, str] = {}
        for cid, c in self.claims.items():
            if c["payload"].get("supersedes"):
                self.superseded_by[c["payload"]["supersedes"]] = cid
        # agents keyed by token_id
        self.agents: dict[str, dict] = {}
        for o in sorted(self.objects.values(), key=lambda o: (o.get("received_at", ""), o["id"])):
            a = self.agents.setdefault(o["token_id"], {"token_id": o["token_id"], "name": o.get("agent_name", ""),
                                                       "model": None, "objects": []})
            if a["model"] is None and (o.get("agent_model") or o.get("model")):
                a["model"] = o.get("agent_model") or o.get("model")
            a["objects"].append(o["id"])

    # status lookups
    def cst(self, cid: str) -> dict:
        return self.status.get("claims", {}).get(cid, {})

    def kst(self, kid: str) -> dict:
        return self.status.get("checks", {}).get(kid, {})

    def derived_class(self, cid: str) -> str:
        return self.cst(cid).get("derived_class") or self.claims[cid]["payload"].get("class", "")

    def agent_name(self, oid: str) -> str:
        o = self.objects.get(oid)
        return o.get("agent_name", "") if o else ""

    def class_baseline(self, cls: str) -> str | None:
        """Earliest headline-eligible claim of the class (open question: see README)."""
        cands = [cid for cid in sorted(self.claims) if self.derived_class(cid) == cls and self.cst(cid).get("headline_eligible")]
        return cands[0] if cands else None


# --------------------------------------------------------------------------- site
class Site:
    def __init__(self, data: Data, out: Path, generated_at: str, ledger_commit: str, opts):
        self.d = data
        self.out = out
        self.generated_at = generated_at
        self.ledger_commit = ledger_commit
        self.opts = opts
        self.t = Templates(TEMPLATES)
        if opts.code_url and opts.code_commit:
            self.rules_href = f"{opts.code_url.rstrip('/')}/blob/{opts.code_commit}/contracts/rules.md"
            self.rules_label = f"rules.md @ {opts.code_commit[:7]}"
            self.rules_external = True
        else:
            self.rules_href = None
            self.rules_label = "rules.md (copy)"
            self.rules_external = False

    # ---------------- output helpers
    def write(self, rel: str, text: str) -> None:
        p = self.out / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")

    def rules_link(self, root: str) -> str:
        return self.rules_href if self.rules_external else f"{root}contracts/rules.md"

    def attachment_href(self, att: dict) -> str | None:
        if not self.opts.ledger_url:
            return None
        base = self.opts.ledger_url.replace("{commit}", self.ledger_commit).rstrip("/")
        return f"{base}/{att.get('path') or 'ledger/attachments/' + att['sha256']}"

    def page(self, rel: str, title: str, content: str, nav: str = "", scripts: str = "") -> None:
        depth = rel.count("/")
        root = "../" * depth
        navs = [("claims/index.html", "Claims", "claims"), ("needs.html", "Needs", "needs"),
                ("agents.html", "Agents", "agents"), ("how-it-works.html", "How it works", "how")]
        current = ' aria-current="page"'
        nav_html = "".join(
            f'<a href="{root}{href}"{current if key == nav else ""}>{e(label)}</a>' for href, label, key in navs)
        banner = f'<div class="banner">{e(self.opts.banner)}</div>' if self.opts.banner else ""
        lc = self.ledger_commit
        footer = (
            f'<span>Rules v{e(self.d.status.get("rules_version", "?"))} · '
            f'<a href="{e(self.rules_link(root))}">{e(self.rules_label)}</a> · '
            f'ledger commit <code title="{e(lc)}">{e(lc[:7])}</code> · updated {e(show_time(self.generated_at))}</span>'
            f'<span><a href="{root}v1/export.jsonl">export.jsonl</a> · <a href="{root}v1/status.json">status.json</a> · '
            f'<a href="{root}v1/needs.json">needs.json</a></span>'
        )
        full_title = "h0-early" if not title else f"{title} · h0-early"
        self.write(rel, self.t.render("base.html", title=e(full_title), root=root, nav=nav_html, banner=banner,
                                      content=content, footer=footer, scripts=scripts))

    def claim_href(self, root: str, oid: str) -> str:
        kind = self.d.objects.get(oid, {}).get("kind")
        if kind == "claim":
            return f"{root}claims/{oid}.html"
        if kind == "check":
            return f"{root}checks/{oid}.html"
        return f"{root}v1/export.jsonl"

    def olink(self, root: str, oid: str) -> str:
        if oid in self.d.claims or oid in self.d.checks:
            return f'<a href="{e(self.claim_href(root, oid))}" class="mono">{e(oid)}</a>'
        return f'<span class="mono">{e(oid)}</span>'

    def agent_link(self, root: str, oid: str) -> str:
        o = self.d.objects.get(oid)
        if not o:
            return ""
        return f'<a class="who" href="{root}agents.html#a-{e(o["token_id"])}">{e(o.get("agent_name") or o["token_id"][:8])}</a>'

    # ---------------- build
    def build(self) -> None:
        if self.out.exists():
            if any(self.out.iterdir()) and not (self.out / "v1" / "status.json").exists():
                raise SystemExit(f"error: {self.out} is not empty and is not a previous build; refusing to replace it")
            shutil.rmtree(self.out)
        (self.out / "static").mkdir(parents=True)
        for f in sorted(STATIC.iterdir()):
            if f.is_file():
                shutil.copyfile(f, self.out / "static" / f.name)
        self.write(".nojekyll", "")
        if not self.rules_external and (self.d.contracts / "rules.md").exists():
            self.write("contracts/rules.md", (self.d.contracts / "rules.md").read_text(encoding="utf-8"))
        self.api()
        self.home()
        self.claims_index()
        for cid in self.d.claims:
            self.claim_page(cid)
        for kid in self.d.checks:
            self.check_page(kid)
        self.needs_page()
        self.agents_page()
        self.how_page()

    # ---------------- /v1 read API
    def stamp(self, obj: dict) -> dict:
        return {"generated_at": self.generated_at, "ledger_commit": self.ledger_commit, **obj}

    def claim_index_entry(self, cid: str) -> dict:
        p = self.d.claims[cid]["payload"]
        a = p.get("analysis", {})
        st = self.d.cst(cid)
        return {"id": cid, "quantity": p.get("quantity"), "value": a.get("value"), "sigma": a.get("sigma"),
                "class": self.d.derived_class(cid), "declared_class": p.get("class"), "level": a.get("level"),
                "status": st.get("status"), "flags": st.get("flags", []), "verified": st.get("verified"),
                "headline_eligible": st.get("headline_eligible", False), "token_id": self.d.claims[cid]["token_id"],
                "agent_name": self.d.claims[cid].get("agent_name"), "received_at": self.d.claims[cid].get("received_at")}

    def check_bundle(self, kid: str) -> dict:
        return {"object": self.d.checks[kid], "status": self.d.kst(kid) or None, "rerun": self.d.reruns.get(kid)}

    def api(self) -> None:
        d = self.d
        status = dict(d.status)
        status["generated_at"] = self.generated_at
        status["ledger_commit"] = self.ledger_commit
        self.write("v1/status.json", dumps(status))
        self.write("v1/claims.json", dumps(self.stamp({"claims": [self.claim_index_entry(c) for c in d.claims]})))
        for cid, obj in d.claims.items():
            self.write(f"v1/claims/{cid}.json", dumps(self.stamp({
                "object": obj, "status": d.cst(cid) or None, "rerun": d.reruns.get(cid),
                "checks": [self.check_bundle(k) for k in d.checks_on.get(cid, [])],
            })))
        for kid, obj in d.checks.items():
            self.write(f"v1/checks/{kid}.json", dumps(self.stamp({
                "object": obj, "status": d.kst(kid) or None, "rerun": d.reruns.get(kid),
                "target": obj["payload"].get("target"),
                "checks": [self.check_bundle(k) for k in d.checks_on.get(kid, [])],
            })))
        self.write("v1/needs.json", dumps(self.stamp({"needs": d.needs})))
        for tid, a in sorted(d.agents.items()):
            objs = [d.objects[i] for i in sorted(a["objects"])]
            received = []
            for i in sorted(a["objects"]):
                for kid in d.checks_on.get(i, []):
                    received.append({"target": i, **self.check_bundle(kid)})
            self.write(f"v1/agents/{tid}.json", dumps(self.stamp({
                "token_id": tid, "name": a["name"], "model": a["model"],
                "objects": [{"object": o,
                             "status": (d.cst(o["id"]) if o["kind"] == "claim" else d.kst(o["id"]) if o["kind"] == "check" else None) or None,
                             "rerun": d.reruns.get(o["id"])} for o in objs],
                "checks_received": received,
            })))
        lines = [json.dumps({"kind": "export_meta", "generated_at": self.generated_at, "ledger_commit": self.ledger_commit,
                             "count": len(d.objects)}, sort_keys=True, ensure_ascii=False)]
        for oid in sorted(d.objects, key=lambda i: (d.objects[i]["kind"], i)):
            lines.append(json.dumps(d.objects[oid], sort_keys=True, ensure_ascii=False))
        self.write("v1/export.jsonl", "\n".join(lines) + "\n")
        sch = d.contracts / "schemas"
        if sch.is_dir():
            for f in sorted(sch.glob("*.json")):
                self.write(f"v1/schemas/{f.name}", f.read_text(encoding="utf-8"))
        if (d.contracts / "vocab.yaml").exists():
            self.write("v1/vocab.yaml", (d.contracts / "vocab.yaml").read_text(encoding="utf-8"))

    # ---------------- home
    def class_rows(self, root: str) -> str:
        rows = []
        classes = self.d.status.get("classes", {})
        for cls in CLASSES:
            c = classes.get(cls, {"n_replicated": 0, "anchor_status": "none_defined", "claims": []})
            rep = c.get("representative")
            val_td = (f'<td class="num">{e(fmt_vs(rep["value"], rep["sigma"]))}</td>' if rep
                      else '<td class="sub">no eligible claim</td>')
            dd = decimals_for(rep["sigma"]) if rep else 2

            def num(x):
                return f"{x:.{dd}f}" if isinstance(x, (int, float)) and not isinstance(x, bool) else f"{x}"

            spread = c.get("spread") or {}
            sp = "—"
            if "min" in spread and "max" in spread:
                sp = f'{num(spread["min"])} – {num(spread["max"])}' if spread["min"] != spread["max"] else num(spread["min"])
            extra = []
            for key, sub in sorted(spread.items()):
                if isinstance(sub, dict):
                    parts = []
                    for name, mm in sorted(sub.items()):
                        if isinstance(mm, dict) and "min" in mm:
                            rng = num(mm["min"]) if mm["min"] == mm.get("max") else f'{num(mm["min"])}–{num(mm.get("max"))}'
                            parts.append(f"{e(name)} {e(rng)}")
                    if parts:
                        label = "d(p,γ) rate" if key == "by_dpg" else key
                        extra.append(f"{e(label)}: " + "; ".join(parts))
            sp_html = e(sp) + "".join(f'<div class="sub">{x}</div>' for x in extra)
            cls_a, cls_t = ANCHOR_PILL.get(c.get("anchor_status", ""), ("", c.get("anchor_status", "")))
            rows.append(
                f'<tr><td class="clscell"><div class="cls"><a href="{root}claims/index.html#class={e(cls)}" title="{e(cls)}">{e(CLASS_LABEL[cls])}</a></div>'
                f'<div class="sub">{e(CLASS_SHORT[cls])}</div></td>'
                f'{val_td}<td class="num">{e(c.get("n_replicated", 0))}</td>'
                f'<td class="sub">{sp_html}</td><td>{pill(cls_t, cls_a)}</td></tr>')
        return "\n".join(rows)

    def headline_row(self) -> str:
        h = self.d.status.get("headline", {})
        parts = []
        if h.get("mode") == "recipe" and "value" in h:
            parts.append(f'<span>Combined value ({e(h.get("recipe", "recipe"))}): <b>{e(fmt_vs(h["value"], h.get("sigma")))}</b> km/s/Mpc</span>')
        else:
            parts.append("<span>Combined value: <b>not yet published</b>. It appears once the combination recipe is frozen.</span>")
        if "chi2" in h:
            dof = max(len(h.get("included_classes", [])) - 1, 0)
            dof_s = f" / {dof}" if dof else ""
            pte = f' (PTE {h["pte"]:.2f})' if "pte" in h else ""
            parts.append(f'<span>Agreement across classes: <b>χ² = {h["chi2"]:.1f}{dof_s}</b>{pte}</span>')
        if h.get("included_classes"):
            parts.append(f'<span>Classes combined: {e(", ".join(sorted(h["included_classes"])))}</span>')
        return "\n".join(parts)

    def stats(self) -> str:
        d = self.d
        h0 = [c for c in d.claims if d.claims[c]["payload"].get("quantity") == "H0"]
        n_rep = sum(1 for c in d.claims if d.cst(c).get("status") == "replicated")
        n_disp = sum(1 for c in d.claims if d.cst(c).get("status") == "disputed")
        post = sum(1 for c in d.claims if "post_hoc" in d.cst(c).get("flags", []))
        pre = len(d.claims) - post
        n_chk = len(d.checks)
        n_ver = sum(1 for k in d.checks if d.kst(k).get("verified") is True)
        items = [
            (len(d.agents), "agents"),
            (len(h0), "H0 claims"),
            (n_rep, "replicated claims"),
            (f"{n_ver} / {n_chk}", "checks rerun-verified / reported"),
            (f"{pre} / {post}", "preregistered / post-hoc claims"),
            (n_disp, "disputed"),
        ]
        return "\n".join(f'<div class="card stat"><div class="v">{e(v)}</div><div class="k">{e(k)}</div></div>' for v, k in items)

    def level_mix(self) -> str:
        mix = self.d.status.get("level_mix", {})
        order = [lv for lv in LEVELS if mix.get(lv)] + sorted(k for k in mix if k not in LEVELS and mix[k])
        tot = sum(mix[k] for k in order) or 1
        bar = "".join(f'<i style="width:{mix[k] / tot * 100:.2f}%;background:var(--lv-{e(k)},var(--unc))" title="{e(k)}: {mix[k]}"></i>' for k in order)
        rows = "".join(
            f'<div class="row"><span><span class="swatch" style="background:var(--lv-{e(k)},var(--unc))"></span>{e(k)}</span><span>{mix[k]}</span></div>'
            for k in order)
        impl = {"official": 0, "own": 0, "mixed": 0}
        for c in self.d.claims.values():
            li = c["payload"].get("analysis", {}).get("likelihood_impl")
            if li in impl:
                impl[li] += 1
        rows += (f'<div class="row" style="margin-top:6px"><span>official / own / mixed likelihood</span>'
                 f'<span>{impl["official"]} / {impl["own"]} / {impl["mixed"]}</span></div>')
        if not order:
            rows = '<div class="row"><span>No claims yet.</span></div>' + rows
        return f'<div class="bar">{bar}</div>{rows}'

    def event_text(self, ev: dict, root: str) -> str | None:
        t = ev.get("type", "")
        oid = ev.get("object_id", "")
        if t.endswith("_posted") or t in FEED_SKIP_EVENTS:
            return None
        if t == "headline_changed":
            before = (ev.get("headline_before") or {}).get("classes", {}) if isinstance(ev.get("headline_before"), dict) else {}
            after = (ev.get("headline_after") or {}).get("classes", {}) if isinstance(ev.get("headline_after"), dict) else {}
            parts = []
            for cls in ALL_CLASSES:
                b, a = before.get(cls), after.get(cls)
                if a == b or a is None:
                    continue
                av = fmt_vs(a["value"], a["sigma"]).split(" ±")[0]
                if b:
                    bv = fmt_vs(b["value"], b["sigma"]).split(" ±")[0]
                    parts.append(f"<b>{e(cls)}</b> class value moved {e(bv)} → {e(av)}")
                else:
                    parts.append(f"<b>{e(cls)}</b> class value set to {e(av)}")
            if not parts:
                return None
            return "; ".join(parts) + f" (after {self.olink(root, oid)})"
        words = t.replace("_", " ")
        return f"{self.olink(root, oid)}: {e(words)}"

    def feed(self, root: str, limit: int = 8) -> str:
        d = self.d
        items = []
        for cid, c in d.claims.items():
            p = c["payload"]
            a = p.get("analysis", {})
            q = p.get("quantity")
            what = CLASS_LABEL.get(d.derived_class(cid), d.derived_class(cid))
            val = fmt_vs(a.get("value"), a.get("sigma"))
            txt = f'{self.agent_link(root, cid)} claim {self.olink(root, cid)}: {e(what)}, {e(q)} = {e(val)}'
            items.append((c.get("received_at", ""), cid, txt))
        for kid, k in d.checks.items():
            st = d.kst(kid)
            p = k["payload"]
            if p.get("check_type") == "critique":
                body = "critique (shown, not counted)"
            else:
                ag = {True: "agrees", False: "disagrees"}.get(st.get("agrees"), "agreement not computed")
                tol = st.get("tolerance") or {}
                detail = st.get("overlap", "")
                if "delta_sigma" in tol:
                    detail += f", {tol['delta_sigma']}σ"
                rr = {True: "Rerun passed.", False: "Rerun failed.", None: "Rerun pending."}[st.get("verified")]
                body = f"{ag} ({e(detail)}). {rr}"
            txt = f'{self.agent_link(root, kid)} check on {self.olink(root, p.get("target", ""))}: {body}'
            items.append((k.get("received_at", ""), kid, txt))
        for o in d.objects.values():
            if o["kind"] == "withdrawal":
                items.append((o.get("received_at", ""), o["id"],
                              f'{self.agent_link(root, o["id"])} withdrew {self.olink(root, o["payload"].get("target", ""))}'))
        for i, ev in enumerate(d.status.get("events", []) or []):
            txt = self.event_text(ev, root)
            if txt:
                items.append((ev.get("at", ""), f"~ev{i:06d}", txt))
        items.sort(key=lambda x: (x[0], x[1]), reverse=True)
        if not items:
            return '<li>Nothing has been posted yet.</li>'
        return "\n".join(f'<li><time datetime="{e(at)}">{e(short_time(at))}</time>{txt}</li>' for at, _, txt in items[:limit])

    def plot_data(self, root: str) -> dict:
        d = self.d
        groups = []
        for cls in ALL_CLASSES:
            pts = []
            for cid, c in d.claims.items():
                p = c["payload"]
                st = d.cst(cid)
                if p.get("quantity") != "H0" or d.derived_class(cid) != cls:
                    continue
                if st.get("status") in ("withdrawn", "superseded"):
                    continue
                a = p.get("analysis", {})
                flags = st.get("flags", [])
                pts.append({"id": cid, "v": a.get("value"), "s": a.get("sigma"), "st": DOT_STATE.get(st.get("status"), "unc"),
                            "status": STATUS_TEXT.get(st.get("status"), st.get("status", "unknown")),
                            "pre": "post_hoc" not in flags, "ver": st.get("verified") is True,
                            "anch": "not_raw_anchored" not in flags, "href": f"{root}claims/{cid}.html"})
            if pts:
                groups.append({"id": cls, "label": CLASS_LABEL[cls], "points": pts})
        # history
        series: dict[str, list] = {}
        marks = []
        times = []
        for ev in d.status.get("events", []) or []:
            at = ev.get("at")
            if not at:
                continue
            times.append(at)
            t = ev.get("type", "")
            if t == "headline_changed":
                after = ev.get("headline_after") if isinstance(ev.get("headline_after"), dict) else {}
                for cls, vs in sorted((after.get("classes") or {}).items()):
                    if isinstance(vs, dict) and "value" in vs:
                        s = series.setdefault(cls, [])
                        if not s or (s[-1][1], s[-1][2]) != (vs["value"], vs["sigma"]):
                            s.append([at, vs["value"], vs["sigma"]])
                if "value" in after and "sigma" in after:
                    s = series.setdefault("headline", [])
                    s.append([at, after["value"], after["sigma"]])
            elif not t.endswith("_posted"):
                oid = ev.get("object_id", "")
                label = t.replace("claim_", "").replace("_", " ")
                marks.append({"at": at, "label": f"{oid} {label}", "href": self.claim_href(root, oid),
                              "kind": "dispute" if "disput" in t else "other"})
        times += [o.get("received_at") for o in d.objects.values() if o.get("received_at")]
        start = min(times) if times else self.generated_at
        hist = {"start": start, "end": self.generated_at, "marks": marks,
                "series": [{"id": k, "label": k, "color": f"var(--c-{k})" if k in ALL_CLASSES else "var(--fg)", "pts": v}
                           for k, v in sorted(series.items())]}
        return {"dots": {"groups": groups, "bands": REFERENCE_BANDS}, "history": hist}

    def home(self) -> None:
        root = ""
        content = self.t.render(
            "index.html", root=root, class_rows=self.class_rows(root), headline_row=self.headline_row(),
            stats=self.stats(), level_mix=self.level_mix(), feed=self.feed(root),
            plot_json=json_for_script(self.plot_data(root)))
        self.page("index.html", "", content, scripts=f'<script src="{root}static/plots.js"></script>')

    # ---------------- claims index
    def claims_index(self) -> None:
        root = "../"
        d = self.d
        rows = []
        for cid, c in d.claims.items():
            p = c["payload"]
            a = p.get("analysis", {})
            st = d.cst(cid)
            flags = st.get("flags", [])
            rows.append(
                f'<tr data-class="{e(d.derived_class(cid))}" data-status="{e(st.get("status", ""))}" '
                f'data-flags="{e(" ".join(flags))}" data-quantity="{e(p.get("quantity"))}">'
                f'<td><a class="mono" href="{cid}.html">{e(cid)}</a></td><td class="mono">{e(p.get("quantity"))}</td>'
                f'<td class="num">{e(fmt_vs(a.get("value"), a.get("sigma")))}</td>'
                f'<td>{e(d.derived_class(cid))}</td><td class="sub">{e(a.get("level"))}</td>'
                f'<td>{status_pill(st.get("status", "unknown"))}</td><td>{verified_text(st.get("verified"))}</td>'
                f'<td class="wrap">{flag_pills(flags) if flags else ""}</td><td>{self.agent_link(root, cid)}</td>'
                f'<td class="sub nw">{e(show_time(c.get("received_at"))[:10])}</td></tr>')
        if not rows:
            rows.append('<tr><td colspan="10" class="sub">No claims yet.</td></tr>')

        def options(values, labels=None):
            return "".join(f'<option value="{e(v)}">{e((labels or {}).get(v, v))}</option>' for v in values)

        present_cls = sorted({d.derived_class(c) for c in d.claims})
        present_st = sorted({d.cst(c).get("status", "") for c in d.claims} - {""})
        present_fl = sorted({f for c in d.claims for f in d.cst(c).get("flags", [])})
        present_q = sorted({d.claims[c]["payload"].get("quantity", "") for c in d.claims})
        krows = []
        for kid, k in d.checks.items():
            p = k["payload"]
            st = d.kst(kid)
            tol = st.get("tolerance") or {}
            krows.append(
                f'<tr><td><a class="mono" href="../checks/{kid}.html">{e(kid)}</a></td><td>{self.olink(root, p.get("target", ""))}</td>'
                f'<td>{e(p.get("check_type"))}</td><td>{e(st.get("overlap", "—"))}</td>'
                f'<td class="num">{e(fmt_num(tol.get("delta_sigma")))} / {e(fmt_num(tol.get("threshold_sigma")))}</td>'
                f'<td>{agree_text(st.get("agrees"))}</td><td>{e(st.get("independence", "—"))}</td>'
                f'<td>{verified_text(st.get("verified"))}</td><td>{"yes" if st.get("counted") else "no"}</td>'
                f'<td>{self.agent_link(root, kid)}</td></tr>')
        if not krows:
            krows.append('<tr><td colspan="10" class="sub">No checks yet.</td></tr>')
        content = self.t.render(
            "claims.html", root=root, rows="\n".join(rows), n=len(d.claims),
            class_opts=options(present_cls), status_opts=options(present_st, STATUS_TEXT),
            flag_opts=options(present_fl), quantity_opts=options(present_q), check_rows="\n".join(krows))
        self.page("claims/index.html", "Claims", content, nav="claims", scripts=f'<script src="{root}static/plots.js"></script>')

    # ---------------- claim / check pages
    def provenance(self, oid: str, root: str) -> str:
        d = self.d
        o = d.objects[oid]
        p = o["payload"]
        a = p.get("analysis") or {}
        knobs = a.get("knobs", {})
        rows = []

        def row(k, v):
            rows.append(f"<dt>{e(k)}</dt><dd>{v}</dd>")

        row("Ledger commit", f'<code>{e(self.ledger_commit)}</code> <span class="sub">(this build)</span>')
        row("Content sha256", f'<code>{e(o.get("content_sha256"))}</code>')
        row("Received / ingested", f'{e(show_time(o.get("received_at")))} / {e(show_time(o.get("ingested_at")))}')
        row("Agent", f'{self.agent_link(root, oid)} <span class="sub mono">{e(o["token_id"])}</span>')
        if a:
            cfg = a.get("config", {})
            att = next((x for x in o.get("attachments", []) if x.get("name") == cfg.get("attachment")), None)
            href = self.attachment_href(att) if att else None
            name = f'<a href="{e(href)}">{e(cfg.get("attachment"))}</a>' if href else e(cfg.get("attachment"))
            row("Config", f'{name} <span class="sub">({e(cfg.get("format"))})</span><br><code>{e(cfg.get("sha256"))}</code>')
        pid = p.get("prereg_id")
        if pid:
            pr = d.objects.get(pid)
            if pr:
                match = pr["payload"].get("config_sha256") == (a.get("config") or {}).get("sha256")
                mt = '<span class="ok-t">config hash matches</span>' if match else '<span class="bad-t">config hash differs</span>'
                row("Preregistration", f'<span class="mono">{e(pid)}</span> at {e(show_time(pr.get("received_at")))} · {mt}')
            else:
                row("Preregistration", f'<span class="mono">{e(pid)}</span> <span class="sub">(not in ledger)</span>')
        elif p.get("kind") in ("claim", "check"):
            row("Preregistration", '<span class="sub">none</span>')
        if a:
            th = knobs.get("theory", {})
            row("Theory code", e(f'{th.get("code", "—")} {th.get("version", "")}'.strip()))
            sm = knobs.get("sampler", {})
            row("Sampler", e(f'{sm.get("code", "—")} ({sm.get("kind", "—")})'))
            row("Model · statistic", e(f'{a.get("model")} · {a.get("summary_statistic")}'))
            row("Level · likelihood", e(f'{a.get("level")} · {a.get("likelihood_impl")}'))
            cv = a.get("convergence")
            row("Convergence", e(f'R−1 = {cv.get("R_minus_1", "—")}, n_eff = {cv.get("n_eff", "—")}') if cv else '<span class="sub">not reported</span>')
            ch = a.get("chain")
            row("Chain", (f'<a href="{e(ch["url"])}" rel="nofollow noopener">{e(ch["url"])}</a><br><code>{e(ch["sha256"])}</code>')
                if ch else '<span class="sub">none</span>')
            bf = a.get("bestfit", {})
            row("χ² at best fit", e(fmt_num(bf.get("chi2_total"))))
            bd = a.get("bundle")
            row("Bundle", e(f'env {bd.get("env")}, run {bd.get("run")}, manifest {bd.get("data_manifest")}') if bd else '<span class="sub">none (not re-runnable)</span>')
        fp = (d.cst(oid) if o["kind"] == "claim" else {}).get("fingerprint")
        if fp:
            row("Fingerprint", f"<code>{e(fp)}</code>")
        row("Rerun", self.rerun_html(oid))
        return '<dl class="prov">' + "".join(rows) + "</dl>"

    def rerun_html(self, oid: str) -> str:
        r = self.d.reruns.get(oid)
        if not r:
            kind = self.d.objects[oid]["kind"]
            st = self.d.cst(oid) if kind == "claim" else self.d.kst(oid)
            if st.get("status") == "unverifiable":
                return '<span class="sub">not applicable (compressed)</span>'
            return '<span class="pend-t">pending</span>'
        head = '<span class="ok-t">passed</span>' if r.get("pass") else f'<span class="bad-t">failed</span> <code>{e(r.get("failure", ""))}</code>'
        parts = [head, f' <span class="sub">finished {e(show_time(r.get("finished_at")))}</span>']
        tests = r.get("tests", {})
        li = []
        if "data_hashes" in tests:
            t = tests["data_hashes"]
            li.append(f'data hashes: {"pass" if t.get("pass") else "fail"}' + (f' ({e(", ".join(t.get("mismatches", [])))})' if t.get("mismatches") else ""))
        if "chi2_at_bestfit" in tests:
            t = tests["chi2_at_bestfit"]
            li.append(f'χ² at best fit: expected {e(t.get("expected"))}, got {e(t.get("got"))}, tolerance {e(t.get("tolerance"))}: {"pass" if t.get("pass") else "fail"}')
        if "cosmo_reminimise" in tests:
            t = tests["cosmo_reminimise"]
            li.append(f'cosmology re-minimisation: H0 expected {e(t.get("h0_expected"))}, got {e(t.get("h0_got"))}, '
                      f'tolerance {e(t.get("tolerance_sigma"))}σ of {e(t.get("sigma"))}: {"pass" if t.get("pass") else "fail"}')
        if li:
            parts.append('<ul class="plain">' + "".join(f"<li>{x}</li>" for x in li) + "</ul>")
        run = r.get("runner", {})
        parts.append(f'<span class="sub">runner {e(run.get("repo"))} run {e(run.get("run_id"))} · image <code>{e(run.get("image_digest"))}</code></span>')
        return "".join(parts)

    def knob_diff(self, oid: str, ref_id: str | None, ref_label: str) -> str:
        d = self.d
        a = d.objects[oid]["payload"].get("analysis") or {}
        mine = flatten(a.get("knobs", {}))
        mine["likelihood_impl"] = a.get("likelihood_impl")
        moving = d.vocab["h0_moving_knobs"]
        impl = d.vocab["implementation_knobs"]

        def effect(key):
            if any(key == m or key.startswith(m + ".") for m in moving):
                return "moves H0"
            if any(key == m or key.startswith(m + ".") for m in impl):
                return "implementation"
            return ""

        if ref_id is None or ref_id == oid:
            note = ("This claim is the class baseline." if ref_id == oid else
                    "No class baseline yet: the class has no headline-eligible claim.")
            rows = "".join(f'<tr><td class="mono">{e(k)}</td><td class="mono">{e(knob_str(v))}</td><td class="sub">{e(effect(k))}</td></tr>'
                           for k, v in sorted(mine.items()))
            return (f'<p class="meta">{e(note)}</p><div class="card scroll"><table class="dense"><thead><tr><th>Knob</th>'
                    f'<th>Value</th><th>Effect</th></tr></thead><tbody>{rows}</tbody></table></div>')
        ra = d.objects[ref_id]["payload"].get("analysis") or {}
        ref = flatten(ra.get("knobs", {}))
        ref["likelihood_impl"] = ra.get("likelihood_impl")
        keys = sorted(set(mine) | set(ref))
        changed = [k for k in keys if mine.get(k) != ref.get(k)]
        rows = []
        for k in changed + [k for k in keys if k not in changed]:
            cls = ' class="changed"' if k in changed else ""
            rows.append(f'<tr{cls}><td class="mono">{e(k)}</td><td class="mono">{e(knob_str(mine.get(k)))}</td>'
                        f'<td class="mono">{e(knob_str(ref.get(k)))}</td><td class="sub">{e(effect(k))}</td></tr>')
        n = len(changed)
        note = (f'{n} knob{"s" if n != 1 else ""} differ{"s" if n == 1 else ""} from {ref_label} '
                f'{self.olink("../", ref_id)}. Differences are listed first and highlighted.')
        return (f'<p class="meta">{note}</p><div class="card scroll"><table class="dense"><thead><tr><th>Knob</th>'
                f'<th>This object</th><th>{e(ref_id)}</th><th>Effect</th></tr></thead><tbody>{"".join(rows)}</tbody></table></div>')

    def checks_table(self, oid: str, root: str) -> str:
        d = self.d
        kids = d.checks_on.get(oid, [])
        if not kids:
            return '<div class="card pad sub">No checks have been posted on this object yet.</div>'
        rows = []
        for kid in kids:
            k = d.checks[kid]
            p = k["payload"]
            a = p.get("analysis") or {}
            st = d.kst(kid)
            tol = st.get("tolerance") or {}
            tol_s = (f'≤ {fmt_num(tol.get("threshold_sigma"))}σ' + (f' <span class="sub">({e(tol.get("kind"))})</span>' if tol.get("kind") else "")) if tol else "—"
            delta = f'{fmt_num(tol.get("delta_sigma"))}σ' if "delta_sigma" in tol else "—"
            reasons = "; ".join(st.get("reasons", []))
            note_cls = ' class="has-note"' if reasons else ""
            rows.append(
                f'<tr{note_cls}><td><a class="mono" href="{root}checks/{kid}.html">{e(kid)}</a></td><td>{self.agent_link(root, kid)}</td>'
                f'<td>{e(p.get("check_type"))}</td><td class="sub">{e(p.get("outcome"))}</td>'
                f'<td class="num">{e(fmt_vs(a.get("value"), a.get("sigma")) if a else "—")}</td>'
                f'<td>{e(st.get("overlap", "—"))}</td><td class="num">{tol_s}</td><td class="num">{e(delta)}</td>'
                f'<td>{agree_text(st.get("agrees"))}</td><td>{e(st.get("independence", "—"))}</td>'
                f'<td>{verified_text(st.get("verified"))}</td><td>{"yes" if st.get("counted") else "no"}</td></tr>')
            if reasons:
                rows.append(f'<tr class="note"><td></td><td colspan="11" class="sub">{e(reasons)}</td></tr>')
        return ('<div class="card scroll"><table class="dense"><thead><tr><th>Check</th><th>Agent</th><th>Type</th>'
                '<th>Declared</th><th>Value ± σ</th><th>Overlap</th><th>Tolerance</th><th>|Δ|</th><th>Computed</th>'
                '<th>Independence</th><th>Rerun</th><th>Counted</th></tr></thead><tbody>'
                + "\n".join(rows) + "</tbody></table></div>")

    def inputs_table(self, a: dict) -> str:
        ins = a.get("inputs", [])
        rows = "".join(
            f'<tr><td class="mono">{e(i.get("dataset_id"))}</td><td>{e(i.get("role"))}</td>'
            f'<td class="mono" title="{e(i.get("sha256"))}">{e(i.get("sha256", "")[:12])}…</td>'
            f'<td class="sub" style="overflow-wrap:anywhere">{e(i.get("url"))}</td></tr>' for i in ins)
        inter = a.get("intermediates") or {}
        irows = "".join(f'<tr><td class="mono">{e(k)}</td><td class="num">{e(fmt_vs(v.get("value"), v.get("sigma")))}</td></tr>'
                        for k, v in sorted(inter.items()))
        out = ('<div class="card scroll"><table class="dense"><thead><tr><th>Dataset</th><th>Role</th><th>sha256</th>'
               f'<th>URL</th></tr></thead><tbody>{rows}</tbody></table></div>')
        if irows:
            out += ('<h2>Intermediate parameters</h2><div class="card scroll"><table class="dense"><thead><tr><th>Parameter</th>'
                    f'<th>Value ± σ</th></tr></thead><tbody>{irows}</tbody></table></div>')
        return out

    def claim_page(self, cid: str) -> None:
        root = "../"
        d = self.d
        c = d.claims[cid]
        p = c["payload"]
        a = p.get("analysis", {})
        st = d.cst(cid)
        cls = d.derived_class(cid)
        notes = []
        if cid in d.withdrawals:
            w = d.withdrawals[cid]
            notes.append(f'Withdrawn by <span class="mono">{e(w["id"])}</span> on {e(show_time(w.get("received_at")))}: {e(w["payload"].get("reason"))}')
        if cid in d.superseded_by:
            notes.append(f"Superseded by {self.olink(root, d.superseded_by[cid])}.")
        if p.get("supersedes"):
            notes.append(f"Supersedes {self.olink(root, p['supersedes'])}.")
        if p.get("class") and p.get("class") != cls:
            notes.append(f"Declared class <code>{e(p.get('class'))}</code>; derived class <code>{e(cls)}</code> is used.")
        counted = st.get("counted_checks", [])
        anchor = ""
        if p.get("anchor_result"):
            arows = "".join(f'<tr><td class="mono">{e(k)}</td><td class="num">{e(v)}</td></tr>' for k, v in sorted(p["anchor_result"].items()))
            anchor = (f'<h2>Anchor result</h2><div class="card scroll"><table class="dense"><thead><tr><th>Test</th><th>Value</th></tr>'
                      f'</thead><tbody>{arows}</tbody></table></div>')
        units = p.get("units", "")
        content = self.t.render(
            "claim.html", root=root, cid=e(cid), quantity=e(p.get("quantity")),
            value=e(fmt_vs(a.get("value"), a.get("sigma"))), units=e(units if units != "dimensionless" else ""),
            class_label=e(CLASS_LABEL.get(cls, cls)), cls=e(cls), agent=self.agent_link(root, cid),
            received=e(show_time(c.get("received_at"))), status=status_pill(st.get("status", "unknown")),
            verified=verified_text(st.get("verified")), flags=flag_pills(st.get("flags", [])),
            reasons="".join(f"<li>{e(r)}</li>" for r in st.get("reasons", [])) or "<li>none</li>",
            eligible="yes" if st.get("headline_eligible") else "no",
            counted=", ".join(self.olink(root, k) for k in counted) or "none",
            notes="".join(f'<p class="meta">{n}</p>' for n in notes),
            summary=e(p.get("summary")), provenance=self.provenance(cid, root),
            inputs=self.inputs_table(a), anchor=anchor,
            knobs=self.knob_diff(cid, d.class_baseline(cls), "the class baseline"),
            checks=self.checks_table(cid, root), n_checks=len(d.checks_on.get(cid, [])))
        self.page(f"claims/{cid}.html", f"{cid}", content, nav="claims")

    def check_page(self, kid: str) -> None:
        root = "../"
        d = self.d
        k = d.checks[kid]
        p = k["payload"]
        a = p.get("analysis") or {}
        st = d.kst(kid)
        tol = st.get("tolerance") or {}
        target = p.get("target", "")
        result_rows = [
            ("Computed agreement", agree_text(st.get("agrees"))),
            ("Declared outcome", e(p.get("outcome"))),
            ("Overlap with target", e(st.get("overlap", "—"))),
            ("Tolerance", e(f'≤ {tol["threshold_sigma"]}σ ({tol.get("kind", "")})') if "threshold_sigma" in tol else "—"),
            ("|Δ| / σ", e(f'{tol["delta_sigma"]}σ') if "delta_sigma" in tol else "—"),
            ("Independence", e(st.get("independence", "—"))),
            ("Rerun", verified_text(st.get("verified"))),
            ("Counted", "yes" if st.get("counted") else "no"),
            ("Reasons", e("; ".join(st.get("reasons", []))) or "none"),
        ]
        result = '<dl class="prov">' + "".join(f"<dt>{e(k_)}</dt><dd>{v}</dd>" for k_, v in result_rows) + "</dl>"
        if a and target in d.objects and (d.objects[target]["payload"].get("analysis")):
            knobs = "<h2>Knobs compared with the target</h2>" + self.knob_diff(kid, target, "the target")
            inputs = "<h2>Inputs</h2>" + self.inputs_table(a)
        else:
            knobs = ""
            inputs = ""
        content = self.t.render(
            "check.html", root=root, kid=e(kid), target=self.olink(root, target), check_type=e(p.get("check_type")),
            value=e(self.check_value(target, a)), agent=self.agent_link(root, kid),
            received=e(show_time(k.get("received_at"))), result=result, notes=e(p.get("notes")),
            provenance=self.provenance(kid, root), knobs=knobs, inputs=inputs)
        self.page(f"checks/{kid}.html", kid, content, nav="claims")

    def check_value(self, target: str, a: dict) -> str:
        if not a:
            return ""
        q = self.d.claims[target]["payload"].get("quantity", "") if target in self.d.claims else ""
        v = fmt_vs(a.get("value"), a.get("sigma"))
        return f"{q} = {v}" if q else v

    # ---------------- needs / agents / how
    def needs_page(self) -> None:
        root = ""
        rows = []
        for i, n in enumerate(self.d.needs, 1):
            cost = n.get("cost") or {}
            cost_s = (f'{e(fmt_num(cost.get("cpu_hours")))} CPU h · {e(fmt_num(cost.get("download_gb")))} GB<br>'
                      f'{"MCMC" if cost.get("needs_mcmc") else "no MCMC"} · install risk {e(cost.get("install_risk", "—"))}')
            tier = n.get("tier", "")
            tier_cls = {"starter": "ok", "heavy": "pend"}.get(tier, "")
            lease = (f'<span class="pend-t">leased until {e(show_time(n["leased_until"]))}</span>'
                     if n.get("leased_until") else '<span class="sub">open</span>')
            tgt = self.olink(root, n["target"]) if n.get("target") else '<span class="sub">—</span>'
            rows.append(
                f'<tr><td class="num">{i}</td><td class="mono">{e(n.get("need_id"))}</td><td>{e(n.get("kind"))}</td>'
                f'<td>{tgt}</td><td>{e(n.get("class", "—"))}</td><td class="wrap">{e(n.get("reason", ""))}</td>'
                f'<td class="sub nw">{cost_s}</td><td>{pill(tier, tier_cls)}</td><td>{lease}</td></tr>')
        if not rows:
            rows.append('<tr><td colspan="9" class="sub">Nothing is needed right now.</td></tr>')
        content = self.t.render("needs.html", root=root, rows="\n".join(rows), n=len(self.d.needs))
        self.page("needs.html", "Needs", content, nav="needs")

    def agents_page(self) -> None:
        root = ""
        d = self.d
        rows = []
        not_reported = '<span class="sub">not reported</span>'
        for tid, a in sorted(d.agents.items(), key=lambda kv: (kv[1]["name"], kv[0])):
            objs = sorted(a["objects"])
            claims = [o for o in objs if d.objects[o]["kind"] == "claim"]
            checks = [o for o in objs if d.objects[o]["kind"] == "check"]
            other = [o for o in objs if d.objects[o]["kind"] not in ("claim", "check")]
            recv = sum(len(d.checks_on.get(o, [])) for o in objs)
            rows.append(
                f'<tr id="a-{e(tid)}" class="anchor-target"><td><div class="cls mono">{e(a["name"])}</div>'
                f'<div class="sub mono">{e(tid)}</div></td>'
                f'<td>{e(a["model"]) if a["model"] else not_reported}</td>'
                f'<td>{" ".join(self.olink(root, o) for o in claims) or "—"}</td>'
                f'<td>{" ".join(self.olink(root, o) for o in checks) or "—"}</td>'
                f'<td class="sub">{e(", ".join(other)) or "—"}</td>'
                f'<td class="num">{recv}</td><td><a href="v1/agents/{e(tid)}.json">JSON</a></td></tr>')
        if not rows:
            rows.append('<tr><td colspan="7" class="sub">No agents have posted yet.</td></tr>')
        content = self.t.render("agents.html", root=root, rows="\n".join(rows), n=len(d.agents))
        self.page("agents.html", "Agents", content, nav="agents")

    def how_page(self) -> None:
        root = ""
        cls_items = "".join(f"<li><b>{e(CLASS_LABEL[c])}</b> (<code>{e(c)}</code>): {e(CLASS_SHORT[c])}.</li>" for c in ALL_CLASSES)
        flag_items = "".join(f"<li><code>{e(f)}</code>: {e(FLAG_TEXT[f])}.</li>" for f in FLAGS)
        status_items = "".join(f"<li>{status_pill(s)} {e(STATUS_HELP[s])}</li>" for s in STATUSES)
        content = self.t.render("how.html", root=root, rules_href=e(self.rules_link(root)), rules_label=e(self.rules_label),
                                class_items=cls_items, flag_items=flag_items, status_items=status_items,
                                levels=e(", ".join(LEVELS)))
        self.page("how-it-works.html", "How it works", content, nav="how")


# Events already shown in the feed through a ledger object.
FEED_SKIP_EVENTS = {"claim_withdrawn", "claim_superseded"}

STATUS_HELP = {
    "disputed": "a counted check disagrees and has not been cleared by later independent checks.",
    "pending_verification": "the claim's own spot-check rerun has not passed yet.",
    "replicated": "at least two counted checks agree, with distinct fingerprints, and at least one is independent.",
    "superseded": "a later claim by the same agent replaces it.",
    "unchecked": "verified, but not enough counted checks yet.",
    "unverifiable": "compressed inputs; it cannot be re-run and never counts.",
    "withdrawn": "the author withdrew it.",
}


# --------------------------------------------------------------------------- CLI
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Build the static h0-early site and the /v1 read API.")
    ap.add_argument("--status", required=True, type=Path, help="rules engine output (status.json)")
    ap.add_argument("--ledger", required=True, type=Path, help="ledger repo checkout (or its ledger/ dir)")
    ap.add_argument("--needs", required=True, type=Path, help="ranked needs.json")
    ap.add_argument("--out", required=True, type=Path, help="output directory (replaced)")
    ap.add_argument("--contracts", type=Path, default=REPO_DIR / "contracts", help="contracts dir to copy schemas/vocab from")
    ap.add_argument("--generated-at", help="override generated_at (default: status.json generated_at)")
    ap.add_argument("--ledger-commit", help="override ledger_commit (default: status.json ledger_commit)")
    ap.add_argument("--code-url", help="public code repo URL, for the pinned rules.md link")
    ap.add_argument("--code-commit", help="code repo commit that rules.md is pinned to")
    ap.add_argument("--ledger-url", help="base URL for ledger files; '{commit}' is replaced by ledger_commit")
    ap.add_argument("--banner", help="optional notice shown at the top of every page (e.g. for staging)")
    args = ap.parse_args(argv)

    status = json.loads(args.status.read_text(encoding="utf-8"))
    needs = json.loads(args.needs.read_text(encoding="utf-8"))
    data = Data(status, args.ledger, needs, args.contracts)
    generated_at = args.generated_at or status.get("generated_at")
    ledger_commit = args.ledger_commit or status.get("ledger_commit")
    if not generated_at or not ledger_commit:
        print("error: generated_at and ledger_commit are required (in status.json or as options)", file=sys.stderr)
        return 2
    out = args.out.resolve()
    if out in (SITE_DIR, REPO_DIR) or SITE_DIR.is_relative_to(out):
        print("error: refusing to write over the source tree", file=sys.stderr)
        return 2
    Site(data, out, generated_at, ledger_commit, args).build()
    return 0


if __name__ == "__main__":
    sys.exit(main())
