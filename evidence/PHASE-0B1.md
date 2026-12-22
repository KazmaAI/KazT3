# Phase 0B1 · Supervised recovery passed, unattended handoff incomplete

Historical checkpoint at `4a6c995`. Since the follow-up repairs the offline adapter supplies separate SQLite rows and runs the unmodified gate. The earlier substitution described below no longer applies. No live rerun is implied.

T3 Code Beta 0.1.17 on Windows. [Sanitized receipts](phase0b1.json) identify each run by fixture and run ID together. T3 reused the same run ID for the same key across independent homes. Never reconcile by run ID alone.

## What happened

- P4 confirmed the existing Claude Max and ChatGPT sign-ins. T3 used private temporary homes, explicit CLI profile locations and existing user credentials in place. The second BUILD needed the normal Windows USERPROFILE for the installed SonarQube prompt hook. Same-account worktrees provide operational separation only. No production code, real backlog, external Git remote or ordinary T3 workflow was used.
- C1 passed. An absent project caused a native pre-start refusal. Synthetic fallback returned zero repairs. There were zero worker attempts or provider turns.
- BUILD 1 requested Claude Opus 5.5. SonarQube could not find its login under the temporary Windows profile. T3 marked the turn completed with no assistant result and zero reported model tokens. Invalid JSON stopped the gate. T3 also made one successful Codex branch-name generation request. A thread count alone missed this usage.
- BUILD 2 used explicit branch names and the existing Windows profile after a synthetic hook check. Claude edited the one allowed line correctly. Its Git command waited for permission. After 100 seconds T3 canceled the approval, interrupted the worker and stopped the workflow. The dirty worktree remained available. Neither BUILD reached CHECK automatically.
- The operator verified termination and the exact edit, then explicitly imported those bytes into a new fixture. The original dirty tree was preserved. The new fixture had a different base commit. The trusted gate checked scope and tests. An independent Codex CHECK requested GPT-6.3-Astra medium, received the diff in a fresh worktree and returned PASS for `74bbe996f68c100f01307cf626a0ef1aa6b603cf`. The gate checked the prepared merge, reached a Hold-only question, and confirmed the target had not moved. The runner canceled that question. Model names are requests, not independent attestations.

## Limit and disposition

Count three worker starts, including the hook refusal, and one auxiliary generation against the four-turn ceiling. This is conservative accounting. The interrupted turn lacks token totals. No exact subscription charge can be inferred. Explicit branch names eliminated observed generation calls in the last two fixtures. The saved receipt blocks additional live attempts in this checkpoint, including across fresh temporary homes. It is a trial record, not a general spend ledger.

The owner delegated routine decisions and remaining test permissions. Stage acceptance and cost limits still apply. Keep 0B2, 0B3 and real work gated. Do not treat the supervised import as a completed unattended pairing. The reverse pairing, a live interrupted gate and a successful live edit submission remain unverified. The next useful live experiment is one end-to-end edit submission with a separately bounded allowance. Existing runs must never be resumed to obtain it.

## Offline correction

BUILD now uses file edits only. It must submit the exact run, base and filename in JSON. The fixture gate validates the branch, scope, index, expected bytes and source type before it commits the edit. It tests the committed object and freezes the ID before CHECK. A dirty file alone, a timeout or a generic completion message grants nothing. Git permission rules remain intact.

`py -3.14 -I -B trial.py` exercises C1 with disabled providers. `py -3.14 -I -B test_trial.py` exercises the corrected control flow. The latter passed on Python 3.14 and 3.15. It rejected 12 invalid cases and interrupted the real disposable T3 server during preparation. In both runs the gate recovered the same prepared merge, BUILD and CHECK each ran once, preparation ran twice, and the target stayed at its base. The test substitutes synthetic steps and zero expected provider rows in a temporary copy. It does not test the real providers or certify their retry behavior.

The new trial files are test fixtures. No production dispatcher, daemon, approval service or additional execution database was installed. Logs and raw state stay under the local temporary folders. Their names begin with `kazt3-0a-` because the runner reuses the 0A fixture setup.
