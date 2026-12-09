"""Toy spot check. Data: y_i = H0 + b + noise, sigma_y each; Gaussian prior
b ~ N(b0, sigma_b) on a calibration nuisance b.

chi2(H0, b) = sum_i ((y_i - H0 - b) / sigma_y)^2 + ((b - b0) / sigma_b)^2

Writes $H0E_WORK/spotcheck.json with chi2 at the posted bestfit and H0
re-minimised with b fixed, starting from bestfit H0 + a seeded offset.
Stdlib only.
"""
import json
import os
import random

bundle = os.environ.get("H0E_BUNDLE", "/bundle")
data_dir = os.environ.get("H0E_DATA", "/data")
work = os.environ.get("H0E_WORK", "/work")

obj = json.load(open(os.path.join(bundle, "object.json")))
params = obj["analysis"]["bestfit"]["params"]
d = json.load(open(os.path.join(data_dir, "toy", "data.json")))
y, sy, b0, sb = d["y"], d["sigma_y"], d["b0"], d["sigma_b"]


def chi2(h0, b):
    return sum(((yi - h0 - b) / sy) ** 2 for yi in y) + ((b - b0) / sb) ** 2


b = params["b_cal"]
start = params["H0"] + random.Random(int(os.environ["H0E_OFFSET_SEED"])).gauss(0, 3.0)

# Golden-section search on H0 with b fixed.
lo, hi = start - 30.0, start + 30.0
g = (5 ** 0.5 - 1) / 2
c, e = hi - g * (hi - lo), lo + g * (hi - lo)
while hi - lo > 1e-7:
    if chi2(c, b) < chi2(e, b):
        hi, e = e, c
        c = hi - g * (hi - lo)
    else:
        lo, c = c, e
        e = lo + g * (hi - lo)

out = {"chi2_at_bestfit": chi2(params["H0"], b), "h0_reminimised": (lo + hi) / 2}
json.dump(out, open(os.path.join(work, "spotcheck.json"), "w"))
print("spotcheck:", out)
