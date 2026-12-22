# Pocket Cart desktop workflow

The native T3 desktop workflow ran on 22 December 2026. In T3 use **Ctrl+K → Open workflows → All runs** and search for **Pocket Cart**. Select BUILD, CHECK or AUDIT, then **Transcript**. The completed run records the draft PR handoff. The owner approved the merge later.

| Evidence | Result |
| --- | --- |
| Desktop run | `1f677521906d872b01eea44455e8b4ac` |
| Branch | `codex/free-shipping-at-threshold` |
| BUILD | Haiku 4.5 proposed an inclusive comparison and a test at 5,000 cents |
| Host | Reproduced the failure, ran all four tests and committed the two-file change |
| CHECK and AUDIT | Separate Luna 6 and Luna 5.6 threads passed the same commit |
| Reviewed commit | [1cd7a9f](https://github.com/Mubder/pocket-cart-t3/commit/1cd7a9f01f8ef2159299d173117bbbee5198f028) |
| GitHub | [PR #1](https://github.com/Mubder/pocket-cart-t3/pull/1) merged as [2af1422](https://github.com/Mubder/pocket-cart-t3/commit/2af1422973ec81e13795b7758ac2f81111eef9cc) |

The [workflow](pocket-cart.ts.txt) and [Python helper](review.py.txt) are historical examples with machine paths replaced by placeholders. The helper generated the exact allowed patch from the worker's answer. This exercise tested visible handoff and publishing for one fixed task. It did not exercise arbitrary edits or general queue execution. The normal lab dispatcher keeps candidates local. Do not install these snapshots as an active workflow.
