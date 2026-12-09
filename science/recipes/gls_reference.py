#!/usr/bin/env python3
"""Reference implementation of the headline-v1 GLS combination (for WS1 golden tests).

    x_hat = (1^T C^-1 x) / (1^T C^-1 1),  sigma^2 = 1 / (1^T C^-1 1),
    C_ij = rho_ij sigma_i sigma_j, chi2 = (x - x_hat)^T C^-1 (x - x_hat), dof = n - 1,
    PTE = P(chi2_dof >= chi2). Weights w = C^-1 1 / (1^T C^-1 1) (can be negative when rho is large).

    python gls_reference.py headline-v1.yaml '{"planck": [67.3, 0.55], "bao-early-rd": [68.3, 0.45]}'
"""
from __future__ import annotations

import json
import math
import sys


def _solve(A, b):
    n = len(A)
    M = [row[:] + [b[i]] for i, row in enumerate(A)]
    for c in range(n):
        p = max(range(c, n), key=lambda r: abs(M[r][c]))
        M[c], M[p] = M[p], M[c]
        if abs(M[c][c]) < 1e-300:
            raise ValueError("singular covariance")
        for r in range(n):
            if r != c:
                f = M[r][c] / M[c][c]
                M[r] = [x - f * y for x, y in zip(M[r], M[c])]
    return [M[i][n] / M[i][i] for i in range(n)]


def chi2_sf(x: float, k: int) -> float:
    """Survival function of chi^2 with k dof (stdlib; regularised upper gamma)."""
    if k <= 0:
        return float("nan")
    a, x2 = k / 2.0, x / 2.0
    if x2 <= 0:
        return 1.0
    if x2 < a + 1:  # series for the lower incomplete gamma
        s, term, n = 1.0 / a, 1.0 / a, 0
        while abs(term) > 1e-15 * abs(s) and n < 10000:
            n += 1
            term *= x2 / (a + n)
            s += term
        return 1.0 - s * math.exp(-x2 + a * math.log(x2) - math.lgamma(a))
    b, c, d = x2 + 1 - a, 1e300, 1.0 / (x2 + 1 - a)   # continued fraction for the upper gamma
    h = d
    for i in range(1, 10000):
        an = -i * (i - a)
        b += 2
        d = an * d + b
        d = 1e-300 if abs(d) < 1e-300 else d
        c = b + an / c
        c = 1e-300 if abs(c) < 1e-300 else c
        d = 1.0 / d
        delta = d * c
        h *= delta
        if abs(delta - 1) < 1e-15:
            break
    return h * math.exp(-x2 + a * math.log(x2) - math.lgamma(a))


def rho(recipe: dict, a: str, b: str) -> float:
    """Pair correlation. Core's format (what core.rules.load_config validates): `classes` is an
    ordered list and `correlation` a symmetric matrix in that order. Classes not listed (e.g. a
    blocked class) have zero correlation with everything. The older nested form
    {a: {b: rho}} is still accepted."""
    if a == b:
        return 1.0
    corr = recipe.get("correlation") or []
    if isinstance(corr, dict):
        return float((corr.get(a) or {}).get(b, (corr.get(b) or {}).get(a, 0.0)))
    cls = list(recipe.get("classes") or [])
    if a in cls and b in cls:
        return float(corr[cls.index(a)][cls.index(b)])
    return 0.0


def classes_of(recipe: dict) -> list[str]:
    corr = recipe.get("correlation") or []
    if isinstance(corr, dict):
        return sorted(set(corr) | {b for v in corr.values() for b in v})
    return list(recipe.get("classes") or [])


def combine(recipe: dict, reps: dict, min_classes: int = 2) -> dict | None:
    names = sorted(c for c, r in reps.items() if r is not None and c != "combined")
    if len(names) < min_classes:
        return None
    x = [float(reps[c][0]) for c in names]
    s = [float(reps[c][1]) for c in names]
    C = [[rho(recipe, a, b) * s[i] * s[j] for j, b in enumerate(names)] for i, a in enumerate(names)]
    ones = [1.0] * len(names)
    cinv1 = _solve(C, ones)
    norm = sum(cinv1)
    w = [v / norm for v in cinv1]
    xhat = sum(wi * xi for wi, xi in zip(w, x))
    r = [xi - xhat for xi in x]
    chi2 = sum(ri * vi for ri, vi in zip(r, _solve(C, r)))
    dof = len(names) - 1
    return {"value": xhat, "sigma": math.sqrt(1.0 / norm), "chi2": chi2, "dof": dof,
            "pte": chi2_sf(chi2, dof), "weights": dict(zip(names, w)), "classes_used": names}


def load_recipe(path: str) -> dict:
    import yaml
    with open(path) as fh:
        return yaml.safe_load(fh)


if __name__ == "__main__":
    rec = load_recipe(sys.argv[1])
    print(json.dumps(combine(rec, json.loads(sys.argv[2])), indent=2))
