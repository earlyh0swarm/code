"""Read H0-relevant priors and likelihoods from a resolved config (rules.md §1.7, v1.1.1). Pure.

Stdlib only, so cobaya YAML is read with a small block-mapping parser that covers what
cobaya's `updated.yaml` writes: nested `key: value` blocks, flow maps/lists, scalars.
If a config cannot be read, scan() returns no findings (fail-open; the spot-check rerun
still runs the same config). See core/README.md, open questions.
"""
from __future__ import annotations

import math
import re
from typing import Any, Optional

H0_NAMES = {"H0": 1.0, "h": 100.0}
THETA_NAMES = {"theta_MC_100", "cosmomc_theta", "cosmomc_theta_100", "theta_s_100", "100*theta_s",
               "theta_s_1e2", "theta_star", "100theta_s"}
# d ln(theta*) / d ln(H0) at fixed physical densities is about 0.2 near LCDM, so a flat
# theta* prior of log-width w implies an H0 range of about H0_FID * w / THETA_H0_SLOPE.
THETA_H0_SLOPE = 0.2
H0_FID = 67.5
FLAT_DISTS = {"uniform", "flat"}


# --------------------------------------------------------------------------- tiny YAML subset
def _scalar(tok: str) -> Any:
    t = tok.strip()
    if not t:
        return None
    if (t[0] == t[-1]) and t[0] in "'\"" and len(t) >= 2:
        return t[1:-1]
    if t.startswith("{") and t.endswith("}"):
        return {k: v for k, v in (_kv(p) for p in _split_flow(t[1:-1])) if k is not None}
    if t.startswith("[") and t.endswith("]"):
        return [_scalar(p) for p in _split_flow(t[1:-1])]
    low = t.lower()
    if low in ("null", "~", "none"):
        return None
    if low in ("true", "false"):
        return low == "true"
    try:
        return int(t)
    except ValueError:
        pass
    try:
        return float(t)
    except ValueError:
        return t


def _split_flow(s: str) -> list[str]:
    out, depth, cur, quote = [], 0, "", ""
    for ch in s:
        if quote:
            cur += ch
            if ch == quote:
                quote = ""
            continue
        if ch in "'\"":
            quote = ch
        elif ch in "[{":
            depth += 1
        elif ch in "]}":
            depth -= 1
        elif ch == "," and depth == 0:
            out.append(cur)
            cur = ""
            continue
        cur += ch
    if cur.strip():
        out.append(cur)
    return out


def _kv(part: str) -> tuple[Optional[str], Any]:
    if ":" not in part:
        return None, None
    k, _, v = part.partition(":")
    return k.strip().strip("'\""), _scalar(v)


class _YamlError(Exception):
    pass


_KEY = re.compile(r"^(['\"]?)([^'\":]+)\1\s*:(?:\s+(.*))?$")


def _block(lines: list[tuple[int, str]], i: int, ind: int) -> tuple[Any, int]:
    if lines[i][1].startswith("- ") or lines[i][1] == "-":
        items: list = []
        while i < len(lines) and lines[i][0] == ind and (lines[i][1].startswith("- ") or lines[i][1] == "-"):
            items.append(_scalar(lines[i][1][2:]))
            i += 1
            if i < len(lines) and lines[i][0] > ind:  # nested content under a list item: skip it
                deeper = lines[i][0]
                while i < len(lines) and lines[i][0] >= deeper:
                    i += 1
        return items, i
    node: dict = {}
    while i < len(lines) and lines[i][0] == ind:
        m = _KEY.match(lines[i][1])
        if not m:
            raise _YamlError(lines[i][1])
        key, rest = m.group(2).strip(), (m.group(3) or "").strip()
        i += 1
        if rest and rest not in ("|", ">", "|-", ">-"):
            node[key] = _scalar(rest)
        elif i < len(lines) and lines[i][0] > ind:
            node[key], i = _block(lines, i, lines[i][0])
        else:
            node[key] = None
    if i < len(lines) and lines[i][0] > ind:
        raise _YamlError(lines[i][1])
    return node, i


def parse_yaml_subset(text: str) -> Optional[dict]:
    """Block mappings/lists of scalars and flow collections; None if the text is outside that subset."""
    lines = []
    for raw in text.splitlines():
        if raw.lstrip().startswith("#") or not raw.strip() or raw.strip() in ("---", "..."):
            continue
        body = re.sub(r"\s+#.*$", "", raw).rstrip()
        lines.append((len(body) - len(body.lstrip(" ")), body.strip()))
    if not lines:
        return {}
    try:
        node, i = _block(lines, 0, lines[0][0])
    except (_YamlError, IndexError):
        return None
    return node if isinstance(node, dict) and i == len(lines) else None


# --------------------------------------------------------------------------- findings
def _width_problem(name: str, lo: Any, hi: Any, min_width: float) -> Optional[str]:
    if not (_num(lo) and _num(hi)):
        return None  # unbounded on a side: wide enough
    if name in H0_NAMES:
        width = (hi - lo) * H0_NAMES[name]
    elif lo > 0 and hi > lo:
        width = H0_FID * math.log(hi / lo) / THETA_H0_SLOPE
    else:
        return None
    if width < min_width:
        return f"prior on {name} implies an H0 range of {width:.1f} km/s/Mpc (< {min_width:g})"
    return None


def _num(x: Any) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def _named_after_h0(name: str, patterns: list[str]) -> bool:
    low = name.lower()
    return (low.startswith("h0.") or low.startswith("h0_") or "riess" in low or "sh0es" in low
            or "hst" == low or any(p.lower() in low for p in patterns))


def _cobaya(doc: dict, min_width: float, patterns: list[str]) -> list[str]:
    out: list[str] = []
    for lik in sorted((doc.get("likelihood") or {}) if isinstance(doc.get("likelihood"), dict) else {}):
        if _named_after_h0(lik, patterns):
            out.append(f"likelihood {lik!r} carries local H0 information")
    priors = doc.get("prior")
    if isinstance(priors, dict):
        for name in sorted(priors):
            low = name.lower()
            if "h0" in low or "theta" in low or "planck" in low or _named_after_h0(name, patterns):
                out.append(f"external prior {name!r} acts on H0 or names a reference band")
    params = doc.get("params") if isinstance(doc.get("params"), dict) else {}
    for name in sorted(params):
        if name not in H0_NAMES and name not in THETA_NAMES:
            continue
        spec = params[name]
        if _num(spec):
            out.append(f"{name} is fixed to {spec}")
            continue
        if not isinstance(spec, dict):
            continue  # derived expression
        if _num(spec.get("value")):
            out.append(f"{name} is fixed to {spec['value']}")
            continue
        prior = spec.get("prior")
        if prior is None:
            continue  # derived parameter, no prior
        if isinstance(prior, list) and len(prior) == 2:
            p = _width_problem(name, prior[0], prior[1], min_width)
        elif isinstance(prior, dict):
            dist = str(prior.get("dist", "uniform")).lower()
            if dist not in FLAT_DISTS:
                out.append(f"prior on {name} is {dist}, not flat")
                continue
            if "min" in prior or "max" in prior:
                p = _width_problem(name, prior.get("min"), prior.get("max"), min_width)
            elif _num(prior.get("loc")) and _num(prior.get("scale")):
                p = _width_problem(name, prior["loc"], prior["loc"] + prior["scale"], min_width)
            else:
                p = None
        else:
            p = None
        if p:
            out.append(p)
    return out


_MP_PARAM = re.compile(r"data\.parameters\[\s*['\"]([^'\"]+)['\"]\s*\]\s*=\s*\[([^\]]*)\]")
_MP_FIXED = re.compile(r"data\.cosmo_arguments\[\s*['\"](H0|h)['\"]\s*\]\s*=\s*([-0-9.eE+]+)")
_MP_EXPS = re.compile(r"data\.experiments\s*=\s*\[([^\]]*)\]")


def _montepython(text: str, min_width: float, patterns: list[str]) -> list[str]:
    out: list[str] = []
    for m in _MP_EXPS.finditer(text):
        for exp in (_scalar(x) for x in _split_flow(m.group(1))):
            if isinstance(exp, str) and _named_after_h0(exp, patterns):
                out.append(f"likelihood {exp!r} carries local H0 information")
    for m in _MP_FIXED.finditer(text):
        out.append(f"{m.group(1)} is fixed to {m.group(2)}")
    for m in _MP_PARAM.finditer(text):
        name = m.group(1)
        if name not in H0_NAMES and name not in THETA_NAMES:
            continue
        vals = [_scalar(x) for x in _split_flow(m.group(2))]
        if len(vals) >= 4 and _num(vals[3]) and vals[3] == 0:
            out.append(f"{name} is fixed (sigma 0)")
            continue
        lo = vals[1] if len(vals) > 1 and _num(vals[1]) and vals[1] != -1 else None
        hi = vals[2] if len(vals) > 2 and _num(vals[2]) and vals[2] != -1 else None
        p = _width_problem(name, lo, hi, min_width)
        if p:
            out.append(p)
    return out


def scan(fmt: str, text: str, min_width: float, patterns: list[str]) -> list[str]:
    """Problems found in a resolved config; [] if none or if the format is not readable."""
    if fmt == "cobaya_updated_yaml":
        doc = parse_yaml_subset(text)
        return _cobaya(doc, min_width, patterns) if isinstance(doc, dict) else []
    if fmt == "montepython_param":
        return _montepython(text, min_width, patterns)
    if fmt == "other":  # try both readable forms; anything else fails open
        doc = parse_yaml_subset(text)
        return _cobaya(doc, min_width, patterns) if isinstance(doc, dict) else _montepython(text, min_width, patterns)
    return []  # class_ini sets no priors
