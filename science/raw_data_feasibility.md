# Raw-data feasibility (WS7, checked 2026-12-09, UTC)

**v1.3.6 framing.** "Raw" is the earliest public product of each release.
- The Planck headline chain starts from the PR3/PR4 frequency maps and their splits
  (`starter_tasks/planck-maps-bandpowers`).
- The PR2 timelines below feed only the map-making audit, q1.1 (`starter_tasks/pr2-detday-map`, compared
  with `planck-pr2-maps`).
- Availability findings are in `seed_availability.md`.
- The cmb-maps chain proposed at the end of this note now applies to the audit track only.
- Ground-based CMB: the published ACT DR6 and SPT-3G D1 maps are the ground-cmb raw roots (datasets.yaml);
  their timelines are not public.

Facts verified on the web by WS7 agents; "est." marks derived estimates.

## CMB: time-ordered data
- **Planck PR3 has no TOI.** The PR3 README says the calibrated TOI "remain at PR2". https://irsa.ipac.caltech.edu/data/Planck/release_3/docs/README.html
- **Planck PR2 (2015) TOI, LFI + HFI: public, anonymous HTTPS on IRSA, byte ranges supported (HTTP 206).** https://irsa.ipac.caltech.edu/data/Planck/release_2/toi/
  - Layout: one FITS file per operational day (OD) and frequency; MD5 list and wget script per frequency (`raw/143.md5`).
  - HFI files: `raw/143/<OD>/HFI_TOI_143-SCI_R2.02_ODxxxx.fits` and `HFI_TOI_143-PTG_R2.01_ODxxxx.fits`.
  - Sizes: about 24.5 TB in total (PLA wiki: about 30 TB); 4.1 TB at 143 GHz; 3.7 TB at 70 GHz.
  - Measured on OD 500, 143 GHz:
    - SCI file: 951 MB. HDU1 holds OBT (>f8) + global FLAG; HDUs 2–12 hold one detector each, SIGNAL (>f4, K_CMB) + FLAG; 15,575,994 samples per detector.
    - Per detector: 77.9 MB of signal, plus 374 MB of pointing (PHI, THETA, PSI >f8, Galactic, rad) in the PTG file, plus 140 MB of OBT and global flags. About 0.6 GB per detector-day.
    - One detector over the full mission is about 400 GB.
  - Flags (header comments): local bit 1 = TotalFlag (not valid for maps); global bit 1 = UnstablePointing.
  - The TOI are calibrated and dipole-removed, but not destriped. Ring boundaries come from `HFI_ROI_GlobalParams_R2.02_full.fits` (642 KB); ring number = row + 240.
- **PR4/NPIPE TOD: restricted in practice.**
  - The NERSC portal's public tree has no TOD: https://portal.nersc.gov/cfs/cmb/planck2020/
  - The full set is on the NERSC filesystem, which needs an account, and the account page now returns 404.
  - The PLA is said to host the TOD, but PLA downloads returned HTTP 500/503 all day.
  - The instrument model is public: `misc/PLANCK_RIMO_TF_R4.00.tar.gz` (224 MB).
- **ACT and SPT TOD: not public.** Only maps, spectra and likelihoods are released.
  - ACT: https://lambda.gsfc.nasa.gov/product/act/index.html (DR6 rests on 428 TB of TOD, which is not released)
  - SPT: https://pole.uchicago.edu/public/Data%20Releases.html

## Compute for TOD → maps
- **Codes:**
  - NPIPE: https://github.com/planck-npipe/toast-npipe (BSD-2)
  - TOAST 3.0.6: https://github.com/hpc4cmb/toast
  - libmadam v1.0.2: https://github.com/hpc4cmb/libmadam (GPL-3)
  - SRoll and Springtide: no public source found.
- **Published costs:** FFP8 (arXiv:1509.06348): 143 GHz map-making of all map types took about 400 CPU-h. MADAM (astro-ph/0606348) keeps the TOD in memory.
- **Full 143 GHz map:** est. 100–400 CPU-h and 3–6 TB of memory. That is heavy (`cluster`/`hpc`), not CI.
- **Sub-unit: one detector-day.** About 0.6 GB fetched by byte range; 1.56e7 samples; under 2 GB RAM. Fits 45 min / 4 CPU / 16 GB, limited by download.
  - WS7 measured on 1.3e6 real 143-1a samples (OD 500, 4 rings): binning plus tile output takes 0.3 s and 0.67 GB peak RSS.
  - The tile output is byte-identical across runs (`starter_tasks/pr2-detday-map`).

## Minimal feasible CMB chain (proposal)

| Stage | Task | Tier / cost |
|---|---|---|
| cmb-maps | Producer: PR2 143 GHz (or 100/143/217) maps from TOI with an own destriper (TOAST/Madam), posting per-ring baselines and maps sharded by `time_chunk`. Reproducer: rebin sampled detector-days with the posted baselines (`pr2-detday-map`) and compare tiles. | heavy: est. 150–600 CPU-h per frequency, 4.1 TB download per frequency; sub-unit is starter-sized (cpu_hours 0.05, download_gb 0.6) |
| cmb-bandpowers | NaMaster half-mission cross spectra from swarm maps (`anchors/planck-bandpowers` scripts), with published plik masks and beams as `instrument_model`. | standard: 8–14 h, 9–11 GB |
| cmb-likelihood | Own Gaussian likelihood on the swarm band powers with the published covariance (auxiliary), or a plik-like rebuild; normal spot check. | standard |

Caveats:
- PR2 timelines lack the PR3 SRoll cleaning, so compare against PR2 maps, not PR3.
- Half-ring and half-mission splits come from the global flag bits 3–4 and the OD ranges.

## BAO: DESI DR1 spectra
- **Public, CC BY 4.0:** https://data.desi.lbl.gov/public/dr1/spectro/redux/iron/
- **Volumes:** 280 TB in DR1. Raw: 23 TB. Healpix coadds: 34 TB. main/dark: 13,494 pixels, est. about 6 TB; per-pixel coadd median 301 MB (p10 57 MB, max 1.28 GB).
- **Access:** HTTPS, Globus, NERSC, AWS, and SPARCL.
- **Redrock** (BSD-3): https://github.com/desihub/redrock tag 0.22.3, with templates 0.11.0. Cost is about 4.9 core-s per spectrum, so a median pixel takes about 14 min on 4 cores (est.).
- **Sub-unit:** one small or median healpix coadd. Full exposures (about 100 min) and the largest pixels exceed 45 min.

## BBN abundance: quasar echelle archives
- **Cooke 2018 systems** (HS 0105+1619, Q0913+072, Q1243+307, J1358+0349, J1358+6522, J1419+0829, J1558-0031): all HIRES/UVES data used are past their proprietary periods.
  - One newer HIRES program on J1419+0829 (2025) should be public by Nov 2026; check before use.
- **KOA:** https://koa.ipac.caltech.edu
  - 18-month proprietary period (12 months for NASA time from 2023A); no login needed for public data.
  - KODIAQ DR2 has reduced spectra (acknowledgement only).
  - Raw frames are about 13 MB each.
- **ESO:** https://archive.eso.org/cms/eso-data-access-policy.html
  - 1-year proprietary period; CC BY 4.0.
  - UVES Phase 3 1D products; UVES_SQUAD DR1 (DOI 10.18727/archive/51) has 467 spectra.
  - Raw frames are about 3 MB each.
- **Codes:**
  - ALIS (BSD-3): https://github.com/rcooke-ast/ALIS
  - VPFIT (GPL)
  - PypeIt 3.0.1 for HIRES (about 1 h for 2 frames on 16 GB)
- **Feasibility:** a reduced-spectrum fit of one absorber is plausible in 45 min, but no benchmark exists. Raw reduction is marginal.

## BBN nuclear: EXFOR
- **Source:** the IAEA-NDS GitHub mirror, CC-BY-4.0: https://github.com/IAEA-NDS/exfor_master (main @02d27ae6). The IAEA website is behind a Cloudflare challenge.
- **d(p,γ)³He entries:**
  - A0430 Casella 2002 (LUNA, 2.5–21 keV)
  - C0539 Ma 1997
  - C0405 Schmid 1997
  - D0969 Tisma 2019
  - O2556 Turkat 2021 (265–1094 keV)
  - C1637 Bailey 1970
  - A1266/A1273 Griffiths 1962/63
  - C2569 Zylstra 2020
  - D6371 Mazumdar 2019
  - plus Bystritsky entries
- **Mossa 2020 (LUNA, Nature) is not in EXFOR.** Since v1.3.5 its published table is the raw root
  `luna2020-dpg-table`, transcribed as `product:nuclear-rates-input` (`starter_tasks/luna2020-dpg-transcription`).
- **d+d entries:**
  - C0109 Brown 1990
  - O1171 Greife 1995
  - C1499 Leonard 2006
  - A0409 Krauss 1987
  - D0651 Tumino (THM)
  - plus Raiola and others
- **sha256:** recorded for 37 entry files; see the hand-over note.

## SN images
- **ZTF:** public through DR24, with science and difference images. https://irsa.ipac.caltech.edu/Missions/ztf.html
  - Difference-image quadrant: 6.8 MB. A 64-pixel cutout: about 43 KB.
  - Sub-unit: one SN light curve from cutouts, about 15–30 MB; fits 45 min.
- **DES-SN:** single-epoch InstCal images are public in the NOIRLab Astro Data Archive (proposal 2012B-0001, about 320 MB per exposure, 5 MB per CCD). No public difference images were found.
- **Foundation:** photometry only (VizieR J/MNRAS/475/193). No public images found.
- **PS1 Medium Deep:** not released.
- **ATLAS:** forced photometry service only.
