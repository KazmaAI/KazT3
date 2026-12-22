# KazT3 repair recheck

**Offline fixture accepted. Live confirmation remains on hold.** No owner grant was created, no T3 workflow worker was dispatched and no change was sent to a remote. The independent audit used one separate Opus 5.6 turn.

## Scope and evidence

Opus reviewed `35371979d3e28fbf883bed9ec03542d3b5934bc3` against [the 11 original findings](../reviews/OPUS-03.md). [Its report](../reviews/OPUS-04.md) and [CLI metadata](opus-04.json) record the exact scope. Opus read the code. Codex ran the checks. The report rated eight original findings resolved for the fixture and three partial. It identified five follow-up items.

Codex made the follow-up changes at `2239cc6521ea328d05ae3efa47e1cc5874022f6e` and reran the checks. The Opus verdict applies to the first revision. The [check receipt](repair-checks.json) records both revisions, source hashes, measured T3 activity and replay results. Each run used a clean, detached local checkout without a remote. Temporary fixture IDs in the receipt are the suffixes of local kazt3-0a folders.

| Windows checks | Python 3.14.10 | Python 3.15.2 |
|---|---:|---:|
| First repair suite | 20/20 | 20/20 |
| Final repair suite | 25/25 | 25/25 |
| Final synthetic refusal | PASS | PASS |
| Final interrupted preparation | PASS | PASS |
| Final Phase 0A, 20 workflow runs | PASS | PASS |

## Follow-up results

- **N1 · Profile drift.** Dedicated homes remain mandatory. The Claude profile digest ignores changes to counters and empty project records. The offline tests reject changes to MCP servers, allowed tools, hooks and settings. Actual profile stability after a provider turn remains untested.
- **N2 · Real evidence shape.** Codex opened the three original T3 databases read-only, used SQLite backup to include WAL data, and checked copies with the matching generation traces. The real CHECK in 31p07uci passed, 1de4wiy8 returned unexpected-generation and the interrupted x0pwtcxt returned role-evidence. Their counts were 1, 2 and 1. [The regression data](t3-row-shapes.json) retains the selected columns and value relationships with synthetic IDs and replies. No raw database is committed.
- **N3 · False test success.** The parent checks the two returned values against its own expectations. Candidate stdout is excluded from the result channel. A module printing all three former success lines and exiting zero now fails, as do missing or skipped assertions. This is a fixture check, not containment against malicious code on the same account.
- **N4 · Partial telemetry.** Progress can show usage unknown. The gate still holds on incomplete telemetry. Final accounting checks observations before and after stopping T3.
- **N5 · Recovery coverage.** Tests now exercise a wrong and a valid supervised handoff through CHECK, plus a foreign replacement after durable commit intent. The latter is refused. The two original crash probes recover one commit without another BUILD.

## Decision

Keep the T3 and Git design. Do not start another live experiment from this evidence. The grant prevents a duplicate launch across fixtures. The usage checks can detect extra work after it starts. They cannot prevent every internal provider request. The existing allowance is spent. No new profile or grant was provisioned. A hard external limit, live profile stability, reverse pairing, a CHECK on a planted defect and live interruption behavior remain unverified.

Reproduce offline with `test_repairs.py`, `test_trial.py`, `trial.py` without arguments, then `phase0.py`. Use `py -3.14 -I -B` or `py -3.15 -I -B` before each script name.
