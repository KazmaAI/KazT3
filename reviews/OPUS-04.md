# KazT3 follow-up audit: revision 3537197

**Basis:** I read the snapshot only and ran nothing. Test claims below describe what the tests assert, not that they passed. Statements about T3, Claude Code or Codex internals are marked as hypotheses.

## Verdicts

| Scope | Verdict |
|---|---|
| 1. Repair implementation | **ACCEPT for the offline fixture**, subject to Codex's test run. Eight findings are resolved and three are partial. I found no unsafe promotion path. |
| 2. New live experiment | **HOLD.** Fix N1 and settle N2 first. The usage limit in `PHASE-0.md:34` is also unresolved, and no grant exists. |
| 3. Production | **NO-GO.** Finding 7, the remaining stages and the owner decisions in `PLAN.md:51-55` are open. |

## Previous findings

| # | Status | Evidence |
|---|---|---|
| 1. Reusable allowance | **Resolved** | An exclusive claim outside checkouts is bound to revision, mode and limit (`trial_policy.py:41-62`). It precedes fixture creation (`trial.py:22-31`). Race, crash and reuse are tested (`test_repairs.py:59-74`). |
| 2. Auxiliary usage | **Resolved as detection** | Generation events are counted, and missing or malformed traces hold (`trial_policy.py:68-78,100`; `test_repairs.py:85-92`). This is not a hard cap, as `PHASE-0.md:34` says. |
| 3. Budget check and refusals | **Resolved offline** | Evidence is checked before the commit and again before CHECK (`trial_gate.py:112,118,123`). Tests use the unmodified check and confirm HEAD stays at base (`test_repairs.py:143-156`). See N2. |
| 4. Freeze recovery | **Resolved** | Durable intent, nonce, parent and message checks allow only the gate's own commit to be recovered (`trial_gate.py:55-81`). Both crash points are tested, with one commit (`test_repairs.py:174-194`). |
| 5. User profile | **Partial** | The dedicated profile and repeated checks are sound (`trial.py:65-67,90,139`; `trial_gate.py:97`). The digest is probably unstable in normal use. See N1. |
| 6. Rename scope | **Resolved** | `--no-renames` and mode checks (`gate.py:61-66`), tested at `test_repairs.py:238-248`. |
| 7. Missing assertions | **Partial** | Early exit, missing and skipped checks now hold, and the environment is minimal (`checks.py:56-58,77`; `test_repairs.py:105-109,250-254`). Output can still be forged. See N3. |
| 8. Replay after merge | **Resolved** | Containment is checked before approval freshness (`gate.py:85-100`; `fixture.py:87-89`). Pause and changed criteria are tested across a restart (`phase0.py:190-204`). |
| 9. Who commits | **Resolved** | `EXECUTION.md:18-19` and `PHASE-0.md:39` now agree with the gate. Live B3/B4 evidence is later work. |
| 10. Escaping exceptions | **Resolved** | Typed holds for Git, conflict, timeout and race (`gate.py:13-24,79`; `checks.py:69-70`; `trial_gate.py:162,172-175`). Descendant cleanup, race and conflict are tested (`test_repairs.py:94-103,228-236,256-261`). |
| 11. Independent CHECK | **Partial** | Different providers, separate threads, and distinct verdicts with saved findings are enforced (`trial_gate.py:94,146-152`; `trial_policy.py:95-99`). Review ability still lacks planted-defect evidence, as `PHASE-0.md:34` acknowledges. |

## New findings

### N1. Normal provider activity can invalidate the profile (blocks live)
- **Where:** `trial_policy.py:33-37`, `trial_gate.py:97,112`
- **Trigger:** The digest covers every byte of `.claude.json`, `config.toml` and everything under `plugins` and `skills`. Claude Code normally stores changing session and project state in `.claude.json`. Codex may also write trust entries or bundled skills. These writes are hypotheses here, because the snapshot contains no provider internals.
- **Consequence:** A correct, paid BUILD is held as `profile-drift` before its commit. If `claude auth status` writes the file, the grant is lost earlier, at `trial.py:90`. Both outcomes are safe, but they waste the grant.
- **Smallest change:** For `.claude.json`, hash only settings that affect behavior: MCP servers, allowed tools and per-project equivalents, ignoring empty defaults. Keep full hashing for hooks, instructions and settings. Before accepting a digest, initialize the profile and confirm it stays stable.
- **Regression inputs:**
  - A changed startup counter, or a new project entry with empty defaults, keeps the same digest.
  - An added MCP server, allowed tool or hook gives `profile-drift`.

### N2. The evidence query has only been tested against its own assumed schema (evidence gap, blocks live)
- **Where:** `trial_policy.py:86-99`, `test_support.py:18-35`
- **Trigger:** The simulated tables encode the same assumptions as the query: `turn_id` equals the attempt's `run_id`, provider equals instance ID, and `result_json` is the bare reply string.
- **Consequence:** If real T3 differs in any of these, the first valid BUILD is falsely held after spending.
- **Smallest change:** No live call is needed. If the 0B1 fixtures are still on disk, run the unmodified `counts` read-only against copies of their database (including WAL files) and trace.
- **Regression inputs:**
  - Fixture `31p07uci` with its actual CHECK reply should pass.
  - Fixture `1de4wiy8` with its recorded BUILD result should give `unexpected-generation`.
  - Fixture `x0pwtcxt` should refuse its interrupted BUILD.
  - Save a sanitized schema and row shape as the test source.

### N3. Candidate code can forge a complete test result (blocks real tasks, not the pilot)
- **Where:** `phase0.py:89-95`, `checks.py:77`
- **Trigger:** The candidate runs in the same process and shares stdout with the trusted assertions. A `maths.py` that prints the three expected lines and raises `SystemExit(0)` satisfies the check.
- **Consequence:** The general gate can accept untested code. The trial's exact-source rule blocks this (`trial_gate.py:120`).
- **Smallest change:** Keep comparisons in a trusted process. Run the candidate in a child that only returns values, and never treat candidate output as the completion record.
- **Regression input:** Exactly that forged module must hold.

### N4. A progress display can abort a live run (minor)
- **Where:** `trial.py:111`
- **Trigger:** The runner reads the trace while T3 may be writing it. A partial line or brief database lock raises `usage-unavailable`. The timing is a hypothesis, but the abort path is clear.
- **Smallest change:** Show "usage unknown" in this display only. Keep the gate and final checks strict.
- **Regression input:** A truncated last line during polling does not abort the run, but does hold at a gate.

### N5. Two recovery paths lack regressions (minor)
- **Supervised review:** The `supervised` path (`trial_gate.py:109-122`) is a grantable mode, but no supplied test runs it. Test one accepted handoff, one wrong handoff and one completed review, or remove the mode until needed.
- **Foreign commit after intent:** `test_foreign_commit` stops at `wrong-base` because no intent exists (`test_repairs.py:196-199`). Amend the commit after `submission.json` is written and expect `foreign-commit` (`trial_gate.py:79`).

## Safety and liveness on Windows

- **Test processes:** Tests wait for job assignment before loading candidate code, and the job is drained on every exit (`checks.py:59-74`). If the gate dies, closing the job handle should kill the tests.
- **Runner cleanup:** `f.kill()` stops only the server. The runner then allows about two seconds for descendants, records any that remain and fails if there are some (`trial.py:170-185`). The outer job should kill survivors when the runner exits.
- **Stop during a gate:** `execFileSync` blocks its Node thread for up to 90 seconds (`trial.ts:7-11`). If this is the server thread, cancellation and other runs wait, and a 30-second test can outlast the 20-second CLI timeout (`phase0.py:51`). This is acceptable for a serial pilot. Use an asynchronous child process before the dispatcher milestone.
- **Final accounting:** The server is killed before the last count (`trial.py:170,178`). A buffered or unfinished generation event could be lost (hypothesis). Taking a count just before the kill and keeping the higher value is a cheap improvement.

## Test independence

The tests use real Git, processes, crashes and the unmodified gate. The adapter redirects evidence to a separate directory without replacing the check (`test_support.py:43-47`), a clear improvement. N2 is the main remaining dependence. The CLI's live ordering is confirmed by reading only, which is appropriate while it is gated.

## Limitations, not defects

- A hostile worker under the same Windows account is outside the stated threat model.
- The reverse pairing, live interruption, planted-defect review and dispatcher are unproven planned work.
- The gate, checks, policy and workflow total about 512 lines, at the reconsideration point in `PLAN.md:35`. Much is fixture-specific, so no redesign is needed, but avoid adding more layers.
- `evidence/PHASE-0B1.md:23` still describes the old test with zero expected provider rows. Update it and save a receipt tied to this revision.

## Smallest next steps

1. Fix N1 and N4, and add the N5 regressions.
2. Check the query against the preserved 0B1 state (N2).
3. Rerun the offline suite and save a revision-bound receipt.
4. The owner then decides whether detection after the fact, rather than a hard external cap, is acceptable. Without that decision, `PHASE-0.md:34` keeps the experiment on hold.
5. Fix N3 before any real Kazma task.

**Bottom line:** the repairs are substantive and fail safely. The remaining live risk is mainly wasting a paid turn on a false hold, not accepting a bad candidate. Keep the architecture and keep the live gate closed.