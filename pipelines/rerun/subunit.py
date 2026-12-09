"""Sub-unit spot checks for heavy product stages (rules.md section 8, item 4).

A `product:cmb-maps` or `product:bao-redshifts` claim is too heavy to rerun in
CI. Its bundle declares ONE sub-unit (a detector-day, a healpix tile, or a
spectrograph exposure). The runner reruns that sub-unit from raw inside the
time budget and compares the output with the hash-addressed tile the producer
posted, first by sha256 and otherwise by the stage metric.

Declaration: an attachment, `bundle.subunit` (proposed) or by default
`subunit.json`:

  {
    "product_type": "cmb-maps" | "bao-redshifts",
    "kind": "detector-day" | "healpix-tile" | "exposure",
    "id": "<free-form sub-unit id, e.g. 143-1a/OD0500 or nside64:1234>",
    "raw": [{"dataset_id": "<vocab raw_roots dataset>", "url": "https://...", "sha256": "...",
             "range": [start, end) or null}],
    "tile": {"url": "https://...", "sha256": "...", "of_product": "<sha256 of analysis.products[i]>"},
    "output": "<file name run.sh writes in /work>",
    "match": "hash_or_metric" (default) | "hash"
  }

`run.sh subunit` must write /work/<output>. The posted tile is fetched by the
trusted runner into a directory the container never sees.

Tile formats the trusted comparator reads (stdlib only):
  - .npy: little-endian float64/float32/int, C order (cmb-maps tiles)
  - .json: {"values": [...]} (cmb-maps) or {"targets": [{"id", "z"}...]}
    (bao-redshifts; z null = no redshift)

Python 3.11, stdlib only.
"""
from __future__ import annotations

import ast
import json
import math
import re
import struct
from pathlib import Path

HEAVY_STAGES = {"cmb-maps", "bao-redshifts"}
KINDS = {"cmb-maps": {"detector-day", "healpix-tile"},
         "bao-redshifts": {"exposure", "healpix-tile"}}
# Raw roots a sub-unit of each stage must start from: vocab.yaml raw_roots
# entries whose name is in the family (cmb, cmb_audit, ...) and whose level
# matches. Since v1.3.4 the cmb headline root is maps, so a cmb-maps sub-unit
# can only come from the PR2 timeline audit root (cmb_audit, level tod).
STAGE_ROOTS = {"cmb-maps": ("cmb", {"tod"}), "bao-redshifts": ("bao", {"spectra_raw"})}
SHA_RE = re.compile(r"^[0-9a-f]{64}$")
OUTPUT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}\.(npy|json)$")
HP_UNSEEN = -1.6375e30
MAX_TILE_BYTES = 512 * 1024 * 1024
VOCAB = Path(__file__).resolve().parent.parent.parent / "contracts" / "vocab.yaml"


class DeclarationError(ValueError):
    pass


def raw_root_datasets(vocab_path: Path = VOCAB) -> set[str]:
    """dataset ids listed under vocab.yaml raw_roots (no YAML dependency)."""
    try:
        text = vocab_path.read_text()
    except OSError:
        return set()
    m = re.search(r"^raw_roots:\s*\n(.*?)(?=^\S)", text, re.S | re.M)
    if not m:
        return set()
    out: set[str] = set()
    for lst in re.findall(r"datasets:\s*\[([^\]]*)\]", m.group(1)):
        out.update(x.strip() for x in lst.split(",") if x.strip())
    return out


def raw_root_entries(vocab_path: Path = VOCAB) -> dict[str, tuple[str, set[str]]]:
    """{root name: (level, dataset ids)} from vocab.yaml raw_roots (no YAML dependency)."""
    try:
        text = vocab_path.read_text()
    except OSError:
        return {}
    m = re.search(r"^raw_roots:\s*\n(.*?)(?=^\S)", text, re.S | re.M)
    out: dict[str, tuple[str, set[str]]] = {}
    for name, entry in re.findall(r"^\s+([\w-]+):\s*\{(.*?)\}\s*$", m.group(1) if m else "",
                                  re.S | re.M):
        lv = re.search(r"\blevel:\s*([\w-]+)", entry)
        ds = re.search(r"\bdatasets:\s*\[([^\]]*)\]", entry)
        if lv and ds:
            out[name] = (lv.group(1), {x.strip() for x in ds.group(1).split(",") if x.strip()})
    return out


def stage_raw_roots(product_type: str, vocab_path: Path = VOCAB) -> set[str]:
    """Datasets a sub-unit of this heavy stage may rebuild from."""
    family, levels = STAGE_ROOTS[product_type]
    return {d for name, (lv, ds) in raw_root_entries(vocab_path).items()
            if (name == family or name.startswith(family + "_")) and lv in levels for d in ds}


def parse_declaration(raw: bytes, analysis: dict, allow_file_urls: bool) -> dict:
    try:
        d = json.loads(raw)
    except ValueError as e:
        raise DeclarationError(f"subunit declaration is not JSON: {e}") from None
    if not isinstance(d, dict):
        raise DeclarationError("subunit declaration must be an object")
    extra = set(d) - {"product_type", "kind", "id", "raw", "tile", "output", "match", "note"}
    if extra:
        raise DeclarationError(f"unknown subunit fields: {sorted(extra)}")
    pt = d.get("product_type")
    if pt not in HEAVY_STAGES:
        raise DeclarationError(f"subunit product_type must be one of {sorted(HEAVY_STAGES)}")
    if d.get("kind") not in KINDS[pt]:
        raise DeclarationError(f"subunit kind for {pt} must be one of {sorted(KINDS[pt])}")
    if not isinstance(d.get("id"), str) or not 0 < len(d["id"]) <= 200:
        raise DeclarationError("subunit id must be a non-empty string")
    if d.get("match", "hash_or_metric") not in ("hash", "hash_or_metric"):
        raise DeclarationError("subunit match must be 'hash' or 'hash_or_metric'")
    if not isinstance(d.get("output"), str) or not OUTPUT_RE.match(d["output"]):
        raise DeclarationError("subunit output must be a plain .npy or .json file name")

    tile = d.get("tile")
    if not isinstance(tile, dict) or not all(isinstance(tile.get(k), str) for k in ("url", "sha256", "of_product")):
        raise DeclarationError("subunit tile must be {url, sha256, of_product}")
    if not SHA_RE.match(tile["sha256"]) or not SHA_RE.match(tile["of_product"]):
        raise DeclarationError("subunit tile sha256/of_product must be sha256 hex")
    _check_url(tile["url"], allow_file_urls, "tile.url")
    posted = {p.get("sha256") for p in analysis.get("products") or [] if p.get("product_type") == pt}
    if tile["of_product"] not in posted:
        raise DeclarationError(f"tile.of_product is not a posted {pt} product of this claim")

    raw_entries = d.get("raw")
    if not isinstance(raw_entries, list) or not raw_entries or len(raw_entries) > 200:
        raise DeclarationError("subunit raw must list 1-200 raw files")
    roots = raw_root_datasets()
    stage_roots = stage_raw_roots(pt)
    for i, r in enumerate(raw_entries):
        if not isinstance(r, dict) or not all(isinstance(r.get(k), str) for k in ("dataset_id", "url", "sha256")):
            raise DeclarationError(f"subunit raw[{i}] must be {{dataset_id, url, sha256}}")
        if not SHA_RE.match(r["sha256"]):
            raise DeclarationError(f"subunit raw[{i}].sha256 is not sha256 hex")
        if roots and r["dataset_id"] not in roots:
            raise DeclarationError(f"subunit raw[{i}].dataset_id {r['dataset_id']!r} is not a raw root")
        if stage_roots and r["dataset_id"] not in stage_roots:
            raise DeclarationError(
                f"subunit raw[{i}].dataset_id {r['dataset_id']!r} is not a "
                f"{'/'.join(sorted(STAGE_ROOTS[pt][1]))}-level {STAGE_ROOTS[pt][0]} raw root, "
                f"as a {pt} sub-unit needs")
        _check_url(r["url"], allow_file_urls, f"raw[{i}].url")
        rng = r.get("range")
        if rng is not None and not (isinstance(rng, list) and len(rng) == 2
                                    and all(type(v) is int for v in rng) and 0 <= rng[0] < rng[1]):
            raise DeclarationError(f"subunit raw[{i}].range must be [start, end) integers or null")
    return {"product_type": pt, "kind": d["kind"], "id": d["id"], "raw": raw_entries,
            "tile": tile, "output": d["output"], "match": d.get("match", "hash_or_metric")}


def _check_url(url: str, allow_file_urls: bool, field: str) -> None:
    scheme = url.split(":", 1)[0]
    if scheme != "https" and not (allow_file_urls and scheme == "file"):
        raise DeclarationError(f"subunit {field} must be https")


def check_manifest_against_declaration(decl: dict, manifest: list[dict], analysis: dict,
                                       attachment_shas: set[str]) -> None:
    """The container must not be handed the answer, and must start from raw.

    - the posted tile is neither a data_manifest entry nor an attachment;
    - every manifest entry is a declared raw file of the sub-unit or a declared
      non-reference input of the claim (instrument model, simulation, ...);
    - at least one manifest entry is a raw file.
    """
    tile_sha = decl["tile"]["sha256"]
    if tile_sha in attachment_shas or any(e["sha256"] == tile_sha for e in manifest):
        raise DeclarationError("the posted tile must not be an input of its own spot check")
    raw_shas = {r["sha256"] for r in decl["raw"]}
    support = {i.get("sha256") for i in analysis.get("inputs") or []
               if i.get("role") in ("raw", "instrument_model", "simulation", "auxiliary", "product")}
    for e in manifest:
        if e["sha256"] not in raw_shas | support:
            raise DeclarationError(f"data_manifest entry {e['dest']!r} is neither a declared raw file "
                                   "of the sub-unit nor a declared support input")
    if not any(e["sha256"] in raw_shas for e in manifest):
        raise DeclarationError("data_manifest contains none of the sub-unit's raw files")


# ------------------------------------------------------------ tile readers

_NPY_DTYPES = {"<f8": ("d", 8), "<f4": ("f", 4), "<i8": ("q", 8), "<i4": ("i", 4),
               "|u1": ("B", 1), "|i1": ("b", 1), "<u2": ("H", 2), "<i2": ("h", 2)}


def read_npy(path: Path) -> list[float]:
    """Minimal .npy reader (format v1-v3, C order, little-endian numeric)."""
    with open(path, "rb") as f:
        if f.read(6) != b"\x93NUMPY":
            raise ValueError("not an .npy file")
        major = f.read(2)[0]
        hlen = struct.unpack("<H" if major == 1 else "<I", f.read(2 if major == 1 else 4))[0]
        header = ast.literal_eval(f.read(hlen).decode("latin1"))
        if header.get("fortran_order"):
            raise ValueError(".npy Fortran order not supported")
        descr = header["descr"]
        if descr not in _NPY_DTYPES:
            raise ValueError(f".npy dtype {descr} not supported")
        code, size = _NPY_DTYPES[descr]
        n = math.prod(header["shape"]) if header["shape"] else 1
        body = f.read(n * size + 1)
        if len(body) != n * size:
            raise ValueError(".npy body length does not match its shape")
    return [float(x) for x in struct.unpack(f"<{n}{code}", body)]


def read_tile(path: Path, product_type: str):
    if path.stat().st_size > MAX_TILE_BYTES:
        raise ValueError("tile too large")
    if path.suffix == ".npy":
        if product_type != "cmb-maps":
            raise ValueError(".npy tiles are for cmb-maps")
        return read_npy(path)
    obj = json.loads(path.read_bytes(), parse_constant=lambda c: float("nan"))
    if product_type == "cmb-maps":
        vals = obj.get("values") if isinstance(obj, dict) else None
        if not isinstance(vals, list):
            raise ValueError("cmb-maps JSON tile needs a 'values' list")
        return [float("nan") if v is None else float(v) for v in vals]
    targets = obj.get("targets") if isinstance(obj, dict) else None
    if not isinstance(targets, list):
        raise ValueError("bao-redshifts JSON tile needs a 'targets' list")
    out = {}
    for t in targets:
        z = t.get("z")
        out[str(t["id"])] = None if z is None else float(z)
    return out


# ------------------------------------------------------------ stage metrics

def _seen(x: float) -> bool:
    return math.isfinite(x) and x > HP_UNSEEN / 2


def cmb_map_metrics(got: list[float], ref: list[float]) -> dict:
    """Pixel-domain analogue of the cmb-maps stage metric for one tile.

    rms_frac_diff: rms(got - ref) / rms(ref) over pixels seen in both.
    mask_agreement: fraction of pixels whose seen/unseen state agrees.
    """
    if len(got) != len(ref) or not ref:
        return {"rms_frac_diff": float("inf"), "mask_agreement": 0.0, "n_pix": 0}
    both = [(g, r) for g, r in zip(got, ref) if _seen(g) and _seen(r)]
    agree = sum(_seen(g) == _seen(r) for g, r in zip(got, ref)) / len(ref)
    if not both:
        return {"rms_frac_diff": float("inf"), "mask_agreement": agree, "n_pix": 0}
    diff = math.sqrt(sum((g - r) ** 2 for g, r in both) / len(both))
    norm = math.sqrt(sum(r * r for _, r in both) / len(both))
    return {"rms_frac_diff": diff / norm if norm > 0 else (0.0 if diff == 0 else float("inf")),
            "mask_agreement": agree, "n_pix": len(both)}


def bao_redshift_metrics(got: dict, ref: dict, match_dz: float, catastrophic_dz: float) -> dict:
    """match: |dz| < match_dz (1+z); catastrophic: |dz| > catastrophic_dz (1+z),
    or a redshift on one side only. Targets missing from `got` count as
    catastrophic. Fractions are over the reference targets."""
    if not ref:
        return {"match_fraction": 0.0, "catastrophic_fraction": 1.0, "n_targets": 0}
    match = cat = 0
    for tid, zr in ref.items():
        zg = got.get(tid, "missing")
        if zr is None and zg is None:
            match += 1
            continue
        if zr is None or zg is None or zg == "missing":
            cat += 1
            continue
        dz = abs(zg - zr) / (1 + zr)
        match += dz < match_dz
        cat += dz > catastrophic_dz
    n = len(ref)
    return {"match_fraction": match / n, "catastrophic_fraction": cat / n, "n_targets": n}


def compare(product_type: str, got_path: Path, ref_path: Path, rules: dict) -> tuple[dict, dict, bool]:
    """Return (metrics, tolerances, pass) for the stage metric."""
    tol = rules["subunit"][product_type]
    got = read_tile(got_path, product_type)
    ref = read_tile(ref_path, product_type)
    if product_type == "cmb-maps":
        m = cmb_map_metrics(got, ref)
        ok = m["rms_frac_diff"] < tol["rms_frac_diff_max"] and m["mask_agreement"] >= tol["mask_agreement_min"]
        tols = {"rms_frac_diff_max": tol["rms_frac_diff_max"], "mask_agreement_min": tol["mask_agreement_min"]}
    else:
        m = bao_redshift_metrics(got, ref, tol["match_dz_over_1pz"], tol["catastrophic_dz_over_1pz"])
        ok = m["match_fraction"] > tol["match_fraction_min"] and \
            m["catastrophic_fraction"] < tol["catastrophic_fraction_max"]
        tols = {"match_fraction_min": tol["match_fraction_min"],
                "catastrophic_fraction_max": tol["catastrophic_fraction_max"]}
    # JSON has no inf/nan: clamp for the artifact.
    m = {k: (v if math.isfinite(v) else 1e300) for k, v in m.items()}
    return m, tols, ok
