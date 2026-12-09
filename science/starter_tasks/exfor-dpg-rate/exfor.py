#!/usr/bin/env python3
"""Minimal EXFOR (.x4) reader and conversion of d(p,g)3He subentries to S-factor rows.

stdlib only (numpy not needed). EXFOR tables use 11-character fields, 6 per line: name in
columns 1-10 and an optional pointer character in column 11; a units line follows the names.

read_subentries(path) -> {subent_id: {"reaction": str, "common": {name: (unit, value)},
                                       "data": {name: (unit, [values])}}}
to_sfactor_rows(entry_cfg, subentry) -> rows for sfactor_rate.read_sfactor_csv-style fitting:
  {"dataset", "E" [MeV, cm], "S" [MeV b], "stat" [MeV b], "sys_frac"}
"""
from __future__ import annotations

import math

M_P = 1.007276467      # amu, nuclear masses
M_D = 2.013553213
MU = M_P * M_D / (M_P + M_D)

E_UNITS = {"EV": 1e-6, "KEV": 1e-3, "MEV": 1.0}                         # -> MeV
SIG_UNITS = {"B": 1.0, "MB": 1e-3, "MICRO-B": 1e-6, "NB": 1e-9}         # -> barn
S_UNITS = {"B*EV": 1e-6, "EV*B": 1e-6, "B*KEV": 1e-3, "KEV*B": 1e-3, "B*MEV": 1.0, "MEV*B": 1.0}   # -> MeV b


def _fields(line, n):
    out = []
    for i in range(n):
        f = line[11 * i: 11 * i + 11]
        out.append(f)
    return out


def _num(s):
    s = s.strip()
    if not s:
        return None
    # EXFOR allows Fortran-style exponents without 'E' (e.g. 1.2-3); handle the common forms
    try:
        return float(s)
    except ValueError:
        for i in range(len(s) - 1, 0, -1):
            if s[i] in "+-" and s[i - 1] not in "eE":
                return float(s[:i] + "e" + s[i:])
        raise


def _table(lines, i, nfields, nrows):
    """Parse names/units/rows starting at lines[i] (the line after COMMON/DATA)."""
    per = 6
    nl = (nfields + per - 1) // per
    names, units = [], []
    for k in range(nl):
        cnt = min(per, nfields - per * k)
        names += [f[:10].strip() + f[10:11].strip() for f in _fields(lines[i + k], cnt)]
    i += nl
    for k in range(nl):
        cnt = min(per, nfields - per * k)
        units += [f.strip() for f in _fields(lines[i + k], cnt)]
    i += nl
    rows = []
    for _ in range(nrows):
        vals = []
        for k in range(nl):
            cnt = min(per, nfields - per * k)
            vals += [_num(f) for f in _fields(lines[i + k].ljust(66), cnt)]
        rows.append(vals)
        i += nl
    return names, units, rows, i


def read_subentries(path):
    with open(path, encoding="latin-1") as fh:
        lines = [ln.rstrip("\n") for ln in fh]
    subs, cur, i = {}, None, 0
    while i < len(lines):
        ln = lines[i]
        key = ln[:10].strip()
        if key == "SUBENT":
            cur = ln.split()[1]
            subs[cur] = {"reaction": "", "common": {}, "data": {}}
        elif key == "REACTION" and cur:
            subs[cur]["reaction"] = ln[11:].strip()
        elif key in ("COMMON", "DATA") and cur:
            nf, nr = int(ln[11:22]), int(ln[22:33])
            if key == "COMMON":
                nr = 1          # COMMON: the second number counts lines; there is one value row
            names, units, rows, i = _table(lines, i + 1, nf, nr)
            if key == "COMMON":
                for n, u, v in zip(names, units, rows[0] if rows else []):
                    subs[cur]["common"][n] = (u, v)
            else:
                for j, (n, u) in enumerate(zip(names, units)):
                    subs[cur]["data"][n] = (u, [r[j] for r in rows])
            continue
        i += 1
    return subs


def two_pi_eta(e_cm_mev):
    return 0.989534 * math.sqrt(MU / e_cm_mev)


def to_sfactor_rows(cfg, sub):
    """cfg: {dataset, energy: col, energy_frame: cm|lab_p_on_d|lab_d_on_p|minmax_cm,
             value: col, kind: sfactor|sigma, stat: col, stat_kind: abs|percent,
             sys_frac: float or None, sys_from_common: [cols in PER-CENT]}"""
    data, common = sub["data"], sub["common"]
    if cfg.get("energy_frame") == "minmax_cm":
        u = data["EN-MIN"][0]
        e = [(a + b) / 2 * E_UNITS[u] for a, b in zip(data["EN-MIN"][1], data["EN-MAX"][1])]
    else:
        u, ev = data[cfg["energy"]]
        f = {"cm": 1.0, "lab_p_on_d": M_D / (M_P + M_D), "lab_d_on_p": M_P / (M_P + M_D)}[cfg.get("energy_frame", "cm")]
        e = [x * E_UNITS[u] * f for x in ev]
    vu, vals = data[cfg["value"]]
    su, stats = data[cfg["stat"]] if cfg.get("stat") else (None, [None] * len(vals))
    sys = cfg.get("sys_frac")
    if sys is None:
        parts = [common[c][1] / 100.0 for c in cfg.get("sys_from_common", []) if c in common]
        sys = math.sqrt(sum(p * p for p in parts)) if parts else 0.0
    rows = []
    for E, v, s in zip(e, vals, stats):
        if v is None or E is None or E <= 0:
            continue
        if cfg["kind"] == "sfactor":
            S = v * S_UNITS[vu]
            sd = (s * S_UNITS[su] if cfg.get("stat_kind", "abs") == "abs" else v * S_UNITS[vu] * s / 100.0) if s is not None else None
        else:   # cross section -> S = sigma * E * exp(2 pi eta)
            conv = E * math.exp(two_pi_eta(E))
            S = v * SIG_UNITS[vu] * conv
            sd = (s * SIG_UNITS[su] * conv if cfg.get("stat_kind", "abs") == "abs" else S * s / 100.0) if s is not None else None
        if sd is None:
            sd = S * float(cfg.get("stat_frac_if_missing", 0.1))
        rows.append({"dataset": cfg["dataset"], "E": E, "S": S, "stat": sd, "sys_frac": sys})
    return rows
