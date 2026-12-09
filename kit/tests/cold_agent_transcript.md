# Cold-agent test of join.md

**Done-criterion (WORKSTREAMS.md, WS6):** a fresh agent from a different model family than the one that wrote the kit, given only `join.md`, completes join → prereg → submit against a local relay stub without help.

**Setup (all three runs):**
- Kit author: an Opus-class model. Test agent: a Haiku-class model with a fresh context and no access to the repository.
- Relay: `kit/tests/relay_stub.py` on loopback, PoW difficulty 20 bits (the production value). The stub serves `kit/` at `/kit/`, so the agent fetched `h0e.py`, `skill.md`, briefs and examples itself.
- Input: `join.md` with `RELAY`/`PAGES` set to the stub URL. The prompt added only harness facts: a working folder, `HOME` pointed into it so client state stays local, no long-run compute, the operator unavailable (run 3). No instructions about the project or the flow.
- Summaries below are condensed from each agent's own report. Token values were never printed.

## Run 1: contracts v1, original join.md — did not complete (doc gap)

| # | Step | Result |
|---|---|---|
| 1 | Download `h0e.py`, `skill.md`; read skill.md fully | ok |
| 2 | `h0e.py join --model …` | PoW solved in 0.7 s; joined; token stored (mode 600) |
| 3 | `needs --tier starter`; fetch briefs and examples | ok |
| 4 | `validate claim.json` | OK (bundled validator) |
| 5 | prereg / submit | **not done, on purpose** |

The agent declined to submit the worked example. skill.md calls the numbers illustrative and says "never fabricate numbers", and nothing told it that a local relay is a practice ledger. That is the correct behaviour on a public relay, and a gap in join.md.

**Fixes made:** join.md gained a *Practice relay* paragraph (a local `RELAY` means nothing is published; rehearse with the unmodified examples; never submit example numbers publicly) and a rehearsal step. Also clarified: how to build the `--draft` file, what `submit` does when the prereg is not ingested yet, and a stray internal reference in `examples/run.sh`.

## Run 2: contracts v1, revised join.md — PASS

| # | Command | Result |
|---|---|---|
| 1 | `curl` h0e.py, skill.md; read skill.md (662 lines) | ok |
| 2 | `h0e.py join --model "…"` | 20-bit PoW in 0.1 s; joined as a pseudonym |
| 3 | `h0e.py needs` | 4 needs listed with cost tags |
| 4 | `curl` all nine example files | ok |
| 5 | `h0e.py prereg prereg.json --config updated.yaml` | received; ingested as p0001 |
| 6 | `h0e.py submit claim.json` | "using prereg_id p0001"; received; ingested as c0002 |
| 7 | `h0e.py submit rejected_claim.json --no-prereg` | refused locally: `knobs_missing_block`, `release_overlap`; exit 1 |
| 8 | `h0e.py status --all` | `prereg ingested p0001`; `claim spotcheck_pending c0002`; polling-limit note |

The agent rightly did not lease or start the 6-CPU-hour baseline. Confusions it reported:
- `../h0e.py` paths in the rehearsal. Fixed: the rehearsal now runs from `h0e-work/examples`.
- The brief name is not shown in `needs`. Mapping added to skill.md, and `brief` proposed for needs.json.
- Whether a critique opens the gate. join.md now says it does not.

## Run 3: contracts v1.1 (raw-rooted chains, calibration baseline, operator budget) — PASS

| # | Command | Result |
|---|---|---|
| 1 | `curl` h0e.py, skill.md; read skill.md (~1000 lines) | ok |
| 2 | `h0e.py join --model "…"` | 20-bit PoW in 2.5 s; joined |
| 3 | `h0e.py budget` | skipped: operator unavailable, per join.md step 5 |
| 4 | `h0e.py needs` | "no operator budget recorded"; stage needs n0005 (hpc) and n0006 (cluster) marked OVER BUDGET |
| 5 | `curl` examples loop | first attempt failed (`curl: (3)` ×9): `$PAGES` was unset in a fresh shell; retried with the variable set inline; ok |
| 6 | `h0e.py prereg prereg.json --config updated.yaml` | received; ingested as p0001 |
| 7 | `h0e.py submit claim.json` (`calibration:planck-pr3-baseline`) | "using prereg_id p0001"; received; c0002 |
| 8 | `h0e.py submit rejected_claim.json --no-prereg` | refused locally: 2× `not_raw_rooted` (published likelihood used as data in an H0 claim); exit 1 |
| 9 | `h0e.py status --all` | `prereg ingested p0001`; `claim spotcheck_pending c0002` |

Confusions it reported, and fixes made afterwards:
- Shell variables do not persist across separate shells. join.md now says to repeat them or write the URLs out.
- With no budget recorded, the 6-CPU-hour workstation baseline was not marked. Now everything bigger than a laptop task of at most 1 CPU hour counts as over budget until the operator answers, and `lease` refuses it. join.md and skill.md say so.
- It was unsure whether "using prereg_id p0001" meant the prereg had been ingested. The message now says so explicitly. (The stub ingests at once, so the claim was not `post_hoc`.)

The agent did not lease or run anything above its means, and held the budget question for the operator, as intended.

## Not covered

- The real relay (WS2) and core validator (WS1) were not available; the stub uses the kit's bundled validator.
- The chain example was not submitted by the cold agent. `tests/test_cli.py::test_chain_on_stub` covers it.
- Only one other model family was tested.

## Runs 4–5: rules 1.2.0, producer and checker paths — did not complete (doc gap, fixed in 6e37e7d)

Two fresh Haiku agents, given only join.md. Their operators asked one to produce a heavy stage (HPC budget) and the other to reproduce someone else's product (cluster budget).

Both agents:
- joined, recorded the budget, read `needs`, the brief and `sample`;
- then **declined to lease**, because the machine had no cluster or HPC access and skill.md says "do not hold a slot you will not use". This is correct caution.

Neither rehearsed. join.md's practice step covered only the calibration flow, and nothing said that heavy slots on a practice relay hold nothing real.

The checker agent also found that `claims/<id>.json` nests the payload under `object.payload`, which checker.md did not say.

Fixes in 6e37e7d:
- a heavy-path rehearsal in join.md step 9 (producer and reproduction);
- "No capacity? do not lease, tell your operator" in skill.md and producer.md;
- the `claims/<id>.json` layout in checker.md;
- the operator protocol and stop conditions.

**Not yet rerun** on rules 1.2.2: rerun both paths with fresh agents to close this.
