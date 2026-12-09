# Seed availability findings (WS7, checked 2026-12-09)

Ready-to-post `availability` objects (contracts/schemas/availability.schema.json; rules.md §7).
Each block below validates against the schema (`science/tests/test_seed_availability.py`). They state facts
and the release that would unblock the step. Post them after launch, one per token; a second token confirms.

| # | key | classes | stage | status | effect |
|---|---|---|---|---|---|
| 1 | `planck-pr3-pr4-tod` | cmb-lensing, planck | cmb-maps | not_public | limits_replication |
| 2 | `planck-pr4-npipe-tod-open` | cmb-lensing, planck | cmb-maps | restricted_access | limits_replication |
| 3 | `act-tod` | ground-cmb | cmb-maps | not_public | blocks_class |
| 4 | `spt3g-tod` | ground-cmb | cmb-maps | not_public | blocks_class |
| 5 | `desi-dr2-spectra` | bao-early-rd, rd-free | bao-redshifts | not_public | limits_replication |
| 6 | `luna2020-dpg-data` | bao-early-rd, cmb-lensing | nuclear-rates | partial | limits_replication |
| 7 | `des-sn-difference-images` | bao-early-rd | sn-photometry | not_public | limits_replication |
| 8 | `foundation-images` | bao-early-rd | sn-photometry | not_public | limits_replication |

## Prominent: Planck PR3/PR4 timelines

Since contracts v1.3.4 the Planck headline chain starts from the published PR3/PR4 frequency maps, because
their timelines are not public: PR3 has no TOI release at all, and NPIPE (PR4) timelines need a
computing-centre account. The only public Planck timelines are PR2 (2015), used for the map-making audit (q1.1).
Findings 1 and 2 record this; they limit replication of the maps stage, they do not block the planck class.

### 1. `planck-pr3-pr4-tod`

```json
{
 "kind": "availability",
 "needed": {
  "key": "planck-pr3-pr4-tod",
  "dataset_id": "planck-pr4-npipe-tod",
  "description": "Time-ordered data of the Planck PR3 (2018) and PR4 (NPIPE) releases, needed to rebuild the headline-release maps."
 },
 "for": {
  "classes": [
   "cmb-lensing",
   "planck"
  ],
  "stage": "cmb-maps"
 },
 "status": "not_public",
 "searched": [
  {
   "where": "https://irsa.ipac.caltech.edu/data/Planck/release_3/docs/README.html",
   "found": "The PR3 README states the calibrated TOI remain at PR2 and were not updated for PR3. IRSA release_3 has no toi/ directory."
  },
  {
   "where": "https://wiki.cosmos.esa.int/planck-legacy-archive/index.php/Timelines",
   "found": "PLA timelines page lists the 2015 (PR2) TOI; no PR3 TOI product names."
  },
  {
   "where": "https://irsa.ipac.caltech.edu/data/Planck/release_2/toi/",
   "found": "Only PR2 (2015) LFI and HFI TOI are public (~24.5 TB, anonymous HTTPS, byte ranges supported)."
  },
  {
   "where": "https://portal.nersc.gov/cfs/cmb/planck2020/",
   "found": "Public NPIPE tree has frequency_maps, misc, likelihoods and chains; no time-ordered data. The page points to an account application for the full release."
  },
  {
   "where": "https://arxiv.org/abs/2007.04997",
   "found": "NPIPE paper, Appendix A: time streams are available on the NERSC filesystem to account holders."
  }
 ],
 "unblock": "Public download of the PR3 or PR4 (NPIPE) time-ordered data with pointing, flags and the instrument model, e.g. working PLA PR4 TOI downloads.",
 "effect": "limits_replication",
 "contact_role": "Planck Legacy Archive helpdesk"
}
```

### 2. `planck-pr4-npipe-tod-open`

```json
{
 "kind": "availability",
 "needed": {
  "key": "planck-pr4-npipe-tod-open",
  "dataset_id": "planck-pr4-npipe-tod",
  "description": "NPIPE (PR4) reprocessed timelines without a computing-centre account."
 },
 "for": {
  "classes": [
   "cmb-lensing",
   "planck"
  ],
  "stage": "cmb-maps"
 },
 "status": "restricted_access",
 "searched": [
  {
   "where": "https://portal.nersc.gov/cfs/cmb/planck2020/",
   "found": "Full release only on /global/cfs/cdirs/cmb/data/planck2020 at NERSC (account required); the linked account page redirected to a 404 on 2026-12-09."
  },
  {
   "where": "https://wiki.cosmos.esa.int/planck-legacy-archive/index.php/NPIPE_Introduction",
   "found": "States NPIPE TOD are made available on the PLA; PLA product downloads returned HTTP 500/503 throughout 2026-12-09."
  }
 ],
 "unblock": "Anonymous download of the NPIPE timelines (PLA or a public HTTPS mirror) with published checksums.",
 "effect": "limits_replication",
 "contact_role": "NPIPE data-release contact"
}
```

## Other findings

### 3. `act-tod`

```json
{
 "kind": "availability",
 "needed": {
  "key": "act-tod",
  "description": "ACT time-ordered data (any data release)."
 },
 "for": {
  "classes": [
   "ground-cmb"
  ],
  "stage": "cmb-maps"
 },
 "status": "not_public",
 "searched": [
  {
   "where": "https://lambda.gsfc.nasa.gov/product/act/index.html",
   "found": "DR3-DR6 maps, spectra, lensing products, likelihoods and catalogues; no time-ordered data."
  },
  {
   "where": "https://arxiv.org/abs/2503.14451",
   "found": "DR6 maps paper: maps built from 428 TB of TOD; maps (incl. depth-1 maps) released, TOD not released."
  }
 ],
 "unblock": "Public release of ACT time-ordered data with pointing, detector metadata and cuts.",
 "effect": "blocks_class",
 "contact_role": "collaboration data-release contact"
}
```

### 4. `spt3g-tod`

```json
{
 "kind": "availability",
 "needed": {
  "key": "spt3g-tod",
  "description": "SPT-3G time-ordered data (D1 or later)."
 },
 "for": {
  "classes": [
   "ground-cmb"
  ],
  "stage": "cmb-maps"
 },
 "status": "not_public",
 "searched": [
  {
   "where": "https://pole.uchicago.edu/public/Data%20Releases.html",
   "found": "SPT data releases are maps, band powers and likelihoods; no time-ordered data."
  },
  {
   "where": "https://lambda.gsfc.nasa.gov/product/spt/spt_3gd1/",
   "found": "SPT-3G D1: band powers, covariance, likelihood, chains and (since 2026-03-23) HEALPix maps with simulations; no time-ordered data."
  }
 ],
 "unblock": "Public release of SPT-3G time-ordered data with pointing and detector metadata.",
 "effect": "blocks_class",
 "contact_role": "collaboration data-release contact"
}
```

### 5. `desi-dr2-spectra`

```json
{
 "kind": "availability",
 "needed": {
  "key": "desi-dr2-spectra",
  "description": "DESI DR2 spectra (and LSS catalogues) for own redshifts and clustering at DR2 depth."
 },
 "for": {
  "classes": [
   "bao-early-rd",
   "rd-free"
  ],
  "stage": "bao-redshifts"
 },
 "status": "not_public",
 "searched": [
  {
   "where": "https://data.desi.lbl.gov/public/dr2/",
   "found": "HTTP 401 on 2026-12-09."
  },
  {
   "where": "https://data.desi.lbl.gov/doc/releases/",
   "found": "DR1 (2025-03-19) is the latest public release; no DR2 release page."
  },
  {
   "where": "https://data.desi.lbl.gov/public/papers/y3/bao-cosmo-params/README.md",
   "found": "DR2 BAO products will join a DR2 VAC when the full DR2 is released; only compressed BAO likelihoods and chains are public now."
  }
 ],
 "unblock": "DESI DR2 public data release (spectra and LSS catalogues).",
 "effect": "limits_replication",
 "contact_role": "survey data-release contact"
}
```

### 6. `luna2020-dpg-data`

```json
{
 "kind": "availability",
 "needed": {
  "key": "luna2020-dpg-data",
  "dataset_id": "exfor-dpg",
  "description": "LUNA 2020 d(p,g)3He S-factor points (Mossa et al. 2020, Nature 587, 210) in EXFOR or another machine-readable form."
 },
 "for": {
  "classes": [
   "bao-early-rd",
   "cmb-lensing"
  ],
  "stage": "nuclear-rates"
 },
 "status": "partial",
 "searched": [
  {
   "where": "https://github.com/IAEA-NDS/exfor_master",
   "found": "No entry found for Mossa 2020 (searched by reference and reaction); other d(p,g) entries present, e.g. A0430 Casella 2002, O2556 Turkat 2021."
  },
  {
   "where": "https://doi.org/10.1038/s41586-020-2878-4",
   "found": "Extended Data Table 1 lists 13 S-factor points (32-263 keV) with stat and sys columns; raw data available on request only."
  }
 ],
 "unblock": "An EXFOR entry (or machine-readable supplement) for the LUNA 2020 d(p,g)3He S-factor data with its uncertainty breakdown.",
 "effect": "limits_replication",
 "contact_role": "EXFOR compilation centre (IAEA Nuclear Data Section)"
}
```

### 7. `des-sn-difference-images`

```json
{
 "kind": "availability",
 "needed": {
  "key": "des-sn-difference-images",
  "description": "DES-SN deep-field difference images (or the reference templates used to make them)."
 },
 "for": {
  "classes": [
   "bao-early-rd"
  ],
  "stage": "sn-photometry"
 },
 "status": "not_public",
 "searched": [
  {
   "where": "https://zenodo.org/records/12720778",
   "found": "DES-SN5YR release: light curves, simulations, distances and covariances; no images or difference images."
  },
  {
   "where": "https://astroarchive.noirlab.edu",
   "found": "Single-epoch DECam InstCal images of the SN fields (proposal 2012B-0001) are public; no difference images found."
  }
 ],
 "unblock": "Public DES-SN difference images or the deep reference templates, with the photometric calibration used.",
 "effect": "limits_replication",
 "contact_role": "collaboration data-release contact"
}
```

### 8. `foundation-images`

```json
{
 "kind": "availability",
 "needed": {
  "key": "foundation-images",
  "description": "Foundation Supernova Survey (Pan-STARRS1) images."
 },
 "for": {
  "classes": [
   "bao-early-rd"
  ],
  "stage": "sn-photometry"
 },
 "status": "not_public",
 "searched": [
  {
   "where": "https://panstarrs.stsci.edu",
   "found": "PS1 DR2 covers the 3pi survey only; Foundation epochs (2015 onwards) are not in it."
  },
  {
   "where": "https://dc.g-vo.org/rr/q/lp/custom/CDS.VizieR/J/MNRAS/475/193",
   "found": "Foundation DR1 photometry (225 SNe Ia) only; no images."
  }
 ],
 "unblock": "Public release of the Foundation Pan-STARRS1 images and difference images.",
 "effect": "limits_replication",
 "contact_role": "survey data-release contact"
}
```
