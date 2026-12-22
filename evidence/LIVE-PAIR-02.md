# Automatic pairs, defect detection and interrupted work

**Both directions reached the Hold-only decision on disposable fixtures. Unattended product use remains on hold.** T3 Code Beta 0.1.17 on Windows. [Sanitized records](live-pair-02.json) give each fixture, source revision, provider, thread, timing, attempt counts and Git identities. The owner authorized the live handoff fix and the defect and crash tests. These runs used fresh grants separate from the historical pilots.

## Measured results

| Disposable home suffix | Turns | Observation |
|---|---:|---|
| 596t2vkb | 2 | Claude edited maths.py. T3 routed the frozen commit to Codex automatically. PASS. |
| ohcpjke6 | 1 | A host-planted change used abs(b) and passed both trusted sample tests. Blind Codex CHECK returned FIX with add(3,-2) yielding 5 instead of 1. No prepared ref or owner question. |
| eh88lnha | 1 | Codex requested approval for the assigned file. The 100-second timeout canceled it and interrupted BUILD with a clean tree. |
| s6hjv8wr | 2 | Native auto review let Codex edit. Claude returned PASS inside a JSON code fence. The gate rejected the wrapper. Verified the original response against the amended parser offline. Left that run stopped. |
| qq6wbx4p | 2 | Codex BUILD and Claude CHECK. Killed the fixture server after freezing the candidate and again after preparing the merge, before T3 recorded these steps. Three server processes, two worker turns, one candidate, one prepared merge and one decision. |
| plm8g2ji | 2 | Claude BUILD and Codex CHECK. Killed the server after freeze. Recovered the same candidate, repeated only freeze, reached one decision. |
| zz9qi0vr, 1ymkbj17 | 2 | One interruption per builder after editing and before submission. Identical preserved edits, original bases, no commits, no CHECK and no restart. Both reported unresolved-writer. |
| c74vlhah | 1 | Claude BUILD timed out after four seconds. Confirmed interruption, no edits. |

Total 13 observed turns across nine homes, seven Codex and six Claude. No auxiliary T3 text-generation events. No repeated worker in any run. New fixtures for the permission and response-format corrections increased usage above the original four-turn normal-pair estimate. The one-use claims were consumed and retained. These counts cannot establish billing or exclude provider-internal work. The interrupted Codex dirty run lacked reported model metadata. All other reported model IDs matched requests.

The same T3 run and thread identifiers recur across isolated homes using the same workflow key. Scope evidence to its home, run, thread and commit. Each pair had two distinct threads and worktrees in its own home. The runner canceled Hold-only questions during cleanup, which T3 records as failed decision steps. No approval, merge, push or deployment occurred. All targets stayed at base and the local Windows job had zero children at each completed cleanup.

## What changed

- Exclude only Claude's top-level connection history string list from the dedicated profile digest. Policy and MCP configuration drift still stops the run.
- Show worker pair presets with `py -3.14 -I -B trial.py --roles`. Use native auto review on Codex BUILD with workspace-write. Every review uses a new thread.
- Verify the raw reply against T3 before parsing. Accept plain JSON or one complete JSON code fence. Reject prose, duplicate keys, concatenated responses, stale commits and unjustified PASS. The planted fixture cannot prepare even on false PASS.
- Interrupt only the test server via its own process handle. The runner checks local children and durable worker evidence before gate restart. An interrupted dirty BUILD cannot reenter through this path. Preserve the original homes. Never restart these two homes by hand.

## Qualification limits

The dirty tests intentionally stop before native resumption. T3 still shows running for those turns. No observer measured every writer PID or heartbeat. This demonstrates the runner's refusal and local process cleanup, without proving safe arbitrary native restart, remote cancellation or a machine reboot. A same-user process can bypass the harness. The workflow does not yet reconcile abandoned sessions on a normal T3 launch.

B6 used two real timeouts. The separate offline `test_timeout.py` probe checked each stopped fixture and its local usage, confirmed clean trees and interrupted turns, and built and tested a synthetic replacement in a fresh independent clone. A dirty crash was rejected as a negative control. This establishes isolated fallback feasibility only. No automatic live provider failover, quota exhaustion, repeated live repairs or live AUDIT were tested.

Final offline checks on fd14092 passed in clean detached clones on CPython 3.14.10 and 3.15.2. Each ran 33 regression tests, the dual-crash simulation and the no-worker refusal. The offline dirty case also passed on 3.14. Live results are tied to their listed revisions.

Keep the ordinary T3 home and product backlog unchanged. Before a product trial, use an explicit scope, a trusted test command and an isolated worker profile. Use fresh threads for every role. Manual approval remains separate for any merge and deployment.
