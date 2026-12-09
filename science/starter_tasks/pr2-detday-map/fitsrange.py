#!/usr/bin/env python3
"""Locate and fetch single columns-worth of rows from Planck PR2 TOI FITS files by HTTP byte range.

stdlib only. Used by the PRODUCER (outside the rerun container) to build the sub-unit inputs:

  python fitsrange.py layout  URL                       # print every HDU: name, offsets, columns
  python fitsrange.py extract URL EXTNAME --rows A B --out FILE   # fetch rows [A, B) of one HDU
  python fitsrange.py manifest URL EXTNAME --rows A B --dest PATH  # print a data_manifest entry

FITS layout: 2880-byte blocks; each HDU = header (80-char cards to END, padded) + data
(NAXIS1 * NAXIS2 bytes for a BINTABLE, padded). Rows are big-endian, columns packed in TFORM order.
A local path can be given instead of a URL (used by the offline tests).
"""
from __future__ import annotations

import argparse
import hashlib
import http.client
import json
import os
import sys
import urllib.request

BLOCK = 2880
TFORM_BYTES = {"L": 1, "X": 1, "B": 1, "I": 2, "J": 4, "K": 8, "E": 4, "D": 8, "C": 8, "M": 16, "A": 1}
NUMPY_CODE = {"B": "u1", "I": ">i2", "J": ">i4", "K": ">i8", "E": ">f4", "D": ">f8", "L": "u1", "X": "u1"}


def read_range(src: str, start: int, length: int, tries: int = 5) -> bytes:
    """Bytes [start, start+length) of a local file or URL; retries transient HTTP failures."""
    import time
    for attempt in range(tries):
        try:
            return _read_range_once(src, start, length)
        except (OSError, http.client.HTTPException):
            if attempt == tries - 1 or os.path.exists(src):
                raise
            time.sleep(2 ** attempt)


def _read_range_once(src: str, start: int, length: int) -> bytes:
    if os.path.exists(src):
        with open(src, "rb") as fh:
            fh.seek(start)
            return fh.read(length)
    req = urllib.request.Request(src, headers={"Range": f"bytes={start}-{start + length - 1}",
                                               "User-Agent": "h0e-science/1"})
    with urllib.request.urlopen(req, timeout=120) as r:
        if r.status not in (200, 206):
            raise IOError(f"HTTP {r.status} for {src}")
        data = r.read()
        if r.status == 200 and len(data) > length:   # server ignored Range
            data = data[start:start + length]
    if len(data) != length:
        raise IOError(f"short read from {src}: {len(data)} of {length}")
    return data


def total_size(src: str) -> int:
    if os.path.exists(src):
        return os.path.getsize(src)
    req = urllib.request.Request(src, headers={"Range": "bytes=0-0", "User-Agent": "h0e-science/1"})
    with urllib.request.urlopen(req, timeout=120) as r:
        cr = r.headers.get("Content-Range")
        if r.status == 206 and cr and "/" in cr:
            return int(cr.rsplit("/", 1)[1])
        return int(r.headers["Content-Length"])


def parse_header(src: str, offset: int):
    cards, pos = {}, offset
    order = []
    while True:
        block = read_range(src, pos, BLOCK).decode("ascii", "replace")
        pos += BLOCK
        for i in range(0, BLOCK, 80):
            card = block[i:i + 80]
            key = card[:8].strip()
            if key == "END":
                return cards, order, pos
            if card[8:10] == "= ":
                val = card[10:].split("/")[0].strip() if not card[10:].strip().startswith("'") else card[10:].strip()
                if val.startswith("'"):
                    val = val[1:val.index("'", 1)].strip()
                cards[key] = val
                order.append(key)


def columns(cards):
    cols, off = [], 0
    for i in range(1, int(cards.get("TFIELDS", 0)) + 1):
        tf = cards[f"TFORM{i}"].strip()
        rep = int(tf[:-1]) if tf[:-1] else 1
        code = tf[-1]
        nbytes = rep * TFORM_BYTES[code] if code != "X" else (rep + 7) // 8
        cols.append({"name": cards.get(f"TTYPE{i}", f"COL{i}").strip(), "tform": tf, "offset": off,
                     "bytes": nbytes, "unit": cards.get(f"TUNIT{i}", "").strip(),
                     "dtype": NUMPY_CODE.get(code)})
        off += nbytes
    return cols


def layout(src: str):
    hdus, offset, idx = [], 0, 0
    total = total_size(src)
    while offset < total:
        cards, _, data_start = parse_header(src, offset)
        bitpix = abs(int(cards.get("BITPIX", 8)))
        naxis = int(cards.get("NAXIS", 0))
        size = bitpix // 8
        for a in range(1, naxis + 1):
            size *= int(cards.get(f"NAXIS{a}", 0))
        if naxis == 0:
            size = 0
        size += int(cards.get("PCOUNT", 0))
        padded = (size + BLOCK - 1) // BLOCK * BLOCK
        h = {"index": idx, "extname": cards.get("EXTNAME", "PRIMARY" if idx == 0 else ""),
             "header_offset": offset, "data_offset": data_start, "data_bytes": size}
        if cards.get("XTENSION", "").startswith("BINTABLE"):
            h.update({"row_bytes": int(cards["NAXIS1"]), "rows": int(cards["NAXIS2"]), "columns": columns(cards)})
        hdus.append(h)
        offset = data_start + padded
        idx += 1
    return hdus


def find_hdu(hdus, extname):
    for h in hdus:
        if h["extname"].strip().lower() == extname.strip().lower():
            return h
    raise SystemExit(f"no HDU named {extname}; have {[h['extname'] for h in hdus]}")


def row_range(h, a, b):
    if not (0 <= a < b <= h["rows"]):
        raise SystemExit(f"rows [{a}, {b}) outside 0..{h['rows']}")
    return h["data_offset"] + a * h["row_bytes"], (b - a) * h["row_bytes"]


def main(argv=None):
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    l = sub.add_parser("layout"); l.add_argument("src")
    for name in ("extract", "manifest"):
        p = sub.add_parser(name); p.add_argument("src"); p.add_argument("extname")
        p.add_argument("--rows", nargs=2, type=int); p.add_argument("--out"); p.add_argument("--dest")
    a = ap.parse_args(argv)
    hdus = layout(a.src)
    if a.cmd == "layout":
        print(json.dumps(hdus, indent=1))
        return 0
    h = find_hdu(hdus, a.extname)
    r0, r1 = a.rows if a.rows else (0, h["rows"])
    start, length = row_range(h, r0, r1)
    if a.cmd == "extract":
        data = read_range(a.src, start, length)
        with open(a.out, "wb") as fh:
            fh.write(data)
        print(json.dumps({"bytes": length, "sha256": hashlib.sha256(data).hexdigest()}))
    else:
        data = read_range(a.src, start, length)
        print(json.dumps({"url": a.src, "range": [start, start + length], "sha256": hashlib.sha256(data).hexdigest(),
                          "dest": a.dest, "hdu": h["extname"], "rows": [r0, r1], "row_bytes": h["row_bytes"],
                          "columns": h["columns"]}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
