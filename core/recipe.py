"""Headline recipe (rules.md §6; format proposed by WS1, file owned by WS7). Pure.

Format of recipes/headline-v1.yaml:

    name: headline-v1
    status: DRAFT            # DRAFT until frozen at M4; the headline then carries "draft": true
    method: gls              # the only method in v1
    classes: [bao-early-rd, cmb-lensing, planck, rd-free]
    correlation:             # symmetric matrix, in the order of `classes`, unit diagonal
      - [1.0, 0.0, 0.3, 0.2]
      - ...

normalize() checks it and returns {"name", "status", "method", "classes", "correlation":
{a: {b: rho}}}, the form gls() uses. The older mapping form {"correlation": {a: {b: rho}}}
is still accepted.
"""
from __future__ import annotations

from typing import Any

from . import vocab as V


class RecipeError(ValueError):
    pass


def normalize(recipe: Any) -> dict:
    if not isinstance(recipe, dict):
        raise RecipeError("recipe must be a mapping")
    method = recipe.get("method", "gls")
    if method != "gls":
        raise RecipeError(f"unknown method {method!r}; v1 supports gls")
    corr = recipe.get("correlation") or {}
    classes = list(recipe.get("classes") or [])
    unknown = [c for c in classes if c not in V.RESULT_CLASSES]
    if unknown:
        raise RecipeError(f"unknown or non-result classes {unknown}")
    if isinstance(corr, list):
        n = len(classes)
        if len(corr) != n or any(not isinstance(r, list) or len(r) != n for r in corr):
            raise RecipeError("correlation must be an n x n matrix in the order of `classes`")
        for i in range(n):
            if abs(float(corr[i][i]) - 1.0) > 1e-12:
                raise RecipeError("correlation diagonal must be 1")
            for j in range(n):
                if abs(float(corr[i][j]) - float(corr[j][i])) > 1e-12:
                    raise RecipeError("correlation must be symmetric")
                if i != j and not -1.0 < float(corr[i][j]) < 1.0:
                    raise RecipeError("off-diagonal correlations must be in (-1, 1)")
        mapping = {a: {b: float(corr[i][j]) for j, b in enumerate(classes) if j != i} for i, a in enumerate(classes)}
    elif isinstance(corr, dict):
        mapping = {a: {b: float(r) for b, r in (row or {}).items()} for a, row in corr.items()}
    else:
        raise RecipeError("correlation must be a matrix or a mapping")
    return {"name": recipe.get("name", "headline-v1"), "status": recipe.get("status", "FROZEN"),
            "method": method, "classes": classes, "correlation": mapping}
