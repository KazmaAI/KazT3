## Finding 1 — real=True — low
**Claim:** Repo.snapshot runs `git add -A` on <build> with no check of the tree for junctions or hardlinks; only `.kaz` itself is checked (open_desk).

**Evidence:** Current code, G:\GitHubRepos\KazT3\native\kaz.py: Repo.snapshot (lines 286-297) is read-tree, `add -A`, reset of .kaz, write-tree and nothing else. open_desk (436-449) tests only <folder>/.kaz with is_junction()/is_symlink(). _is_link (425) exists but is not used on the build tree. True as a statement of fact; what it is worth is judged in the claims below.

**Fix:** No change needed for this statement alone. See the junction claim for the one small hardening that is worth doing.

**Test:** 

## Finding 1 — real=True — low
**Claim:** On Windows, `git add -A` follows an NTFS directory junction inside the working copy and stages the target's files as normal 100644 blobs.

**Evidence:** Experiment, git 2.56.1.windows.1, with the exact options kaz uses (--no-replace-objects, core.hooksPath=NUL, core.fsmonitor=false, --git-dir <project>/.git, --work-tree <build>, GIT_INDEX_FILE): `cmd /c mklink /J build\src\jn <outside folder>` then read-tree/add -A/reset/write-tree/commit-tree. `git diff --raw` gave `:000000 100644 ... A src/jn/cred.json` and `A src/jn/sub/deep.txt`; the diff showed the outside file's content. Git recursed through the junction, sub-folders included. Severity is low, not critical, because a junction gives the worker nothing a plain copy does not: the worker runs as the owner's user and can write the same bytes into the same allowed folder as an ordinary file. I ran that too (plain copy of the same text into shop/copy.md): the gate passed it to CHECK the same way. So this path does not get anything past the gate that the gate could otherwise have stopped; allowed areas, max_changed_lines, never_publish and the checks all still apply to the flattened files (a junction placed outside the allowed areas is refused as 'Outside the allowed areas').

**Fix:** Optional hardening, so the gate's own rule 'Links and nested repositories are not accepted' also holds for junctions (useful against an accidental junction, not against a hostile worker). In kaz.judge, right after `change = read_change(repo, settings, base, candidate)`: add to change["links"] every path in change["paths"] that lies below a link in the working copy. New helper next to _is_link, e.g. `def through_link(folder, path): parts = Path(path).parts; return any(_is_link(Path(folder, *parts[:n])) for n in range(1, len(parts)))`, and `change["links"] += [p for p in change["paths"] if p not in change["links"] and through_link(run.folder / "build", p)]`. scope_findings then reports them with the existing text. Check only the changed paths, never walk the whole folder: ignored trees such as a pnpm node_modules are full of junctions and must not fail the gate. Do not put it in Repo.snapshot: cleanup.save_or_keep uses the same function and must still save the work.

**Test:** New test in GateRefusals (test_kaz.py), Windows only (skip elsewhere): prepare(), fix(), make a folder with one file under self.root, `subprocess.run(["cmd", "/c", "mklink", "/J", str(self.build / "shop" / "jn"), str(outside)], check=True)`, then `self.assert_repair(self.gate(), "Links and nested repositories")` and assert the outside file still exists. Today this test fails: the gate answers stage 'check'.

## Finding 1 — real=True — none
**Claim:** A hardlinked file in the working copy is staged as a normal 100644 blob.

**Evidence:** Experiment: `mklink /H build\src\hl.md <outside file>`; `git diff --raw` gave `:000000 100644 ... A src/hl.md` with the outside content. Python sees st_nlink == 2 on it. This is how every file system works: a hardlink is a file, there is no link to see, and the result is byte for byte the same as a copy. It is not a way round anything.

**Fix:** None. Do not add the auditor's `st_nlink > 1` rejection. It stops nothing (the worker copies the file instead) and it gives false alarms: I measured that every object file in a `git clone --local` copy's .git has st_nlink 2 (4 of 4 in the scratch clone), and pnpm fills node_modules with hardlinks.

**Test:** 

## Finding 1 — real=True — low
**Claim:** The junction and the hardlink bypass read_change's link check.

**Evidence:** read_change (kaz.py 1843-1860) marks a path as a link only when its new mode is not 100644/100755/000000. Both cases arrive as 100644, so change["links"] stays empty. Real symbolic links are caught: in the same experiment a file symlink and a directory symlink (mklink, mklink /D) were staged as mode 120000 without being followed, and the real gate answered 'Links and nested repositories are not accepted: shop/ln.md'. What the check protects is that no link mode enters a commit; that still holds, the candidate tree had only 100644 blobs. Only the junction half is worth closing, see the fix above.

**Fix:** Same as the junction claim: extend change["links"] in judge with changed paths that lie below a junction or symlink in <build>. Nothing for hardlinks.

**Test:** Same junction test as above.

## Finding 1 — real=True — low
**Claim:** The outside content reaches CHECK's brief (up to 60 KB of diff) on another provider.

**Evidence:** End to end with the real kaz (scratch script that subclassed test_kaz.Case; prepare, fix, junction shop/jn to a folder outside, os.link shop/hl.md to a file outside, gate): stage 'check', no findings, state["changed"] = ['shop/hl.md', 'shop/jn/cred.json', 'shop/shipping.py', 'tests/test_boundary.py'], and both secret texts were in CHECK's .kaz/brief.md. They come from review_facts (kaz.py 635-648), which puts `git diff base candidate` in the brief up to settings diff_in_brief (60000). CHECK's private copy also had shop/jn/cred.json as a real file (not a junction). But the control run with a plain copied file gave the same result, so this is 'workers are not locked in' restated: an untrusted worker that can read a file of the owner's can put its text in its change by any means, and can also send it anywhere itself. The only gate defence for content is never_publish, and that one does apply to the flattened files (scope_findings diffs the same candidate). Not critical.

**Fix:** No code change closes this; the junction hardening above only removes one of several equal ways. If the owner wants the brief not to carry such text, the tool for it is the existing never_publish setting.

**Test:** 

## Finding 1 — real=True — low
**Claim:** The outside content is saved in candidate commits.

**Evidence:** Same end-to-end run: `git ls-tree -r <candidate>` in the project listed `100644 blob ... shop/hl.md` and `100644 blob ... shop/jn/cred.json`, and judge set refs/kazt3/T001-r1 to that commit (kaz.py 1835-1836). From there it would go to a pull request if CHECK passes it. Again identical to a copied file; CHECK and the owner's merge are what stand in the way, as for any unwanted file in an allowed area.

**Fix:** Covered by the junction hardening in judge; nothing more.

**Test:** Same junction test as above (no candidate is made when the gate refuses).

## Finding 1 — real=True — low
**Claim:** The outside content is saved in refs/kazt3/abandoned/* commits by clean.

**Evidence:** Not run separately; it follows from code I ran. cleanup.save_or_keep (cleanup.py 90-109) calls the same repo.snapshot(state["base"], folder / "build", index) and archive() commits that tree under kaz.abandoned_ref(state). The snapshot experiment shows that tree contains the junction's files and the hardlinked file. The ref is local to the owner's project (it is fetched only by private_copy for a later BUILD of the same task, kaz.py 825-827), so nothing leaves the machine by this path alone. Same as a copied file.

**Fix:** None needed. Leave Repo.snapshot and cleanup as they are: clean must save whatever is there before it deletes the folder.

**Test:** 

## Finding 1 — real=False — low
**Claim:** Severity is Critical: a Windows isolation gap that exfiltrates host files.

**Evidence:** Refuted as a rating. There is no isolation to break: workers run as the owner's user and the setup notes say they are not locked in. Every result of the junction or hardlink was reproduced with an ordinary copied file (control run: gate passed, text in CHECK's brief). The link gives no extra reach. The one direction where a junction could do real harm, kaz deleting through it, does not happen: after shutil.rmtree of the build folder (what kaz.remove_tree does) the junction's target files and the hardlink's source were intact (Python 3.15.2).

**Fix:** None beyond the optional junction check in judge.

**Test:** 

## Finding 1 — real=False — none
**Claim:** Auditor's fix: walk <build> before `git add -A` in Repo.snapshot (and before copytree in finish_file_work) and reject any symlink, junction or file with st_nlink > 1.

**Evidence:** Wrong as written. (1) A full walk meets .git, where every object of a `git clone --local` copy is a hardlink (measured: 4 of 4 with st_nlink 2), so every gate would refuse. (2) It meets ignored trees that `git add -A` skips anyway; pnpm's node_modules is junctions and hardlinks. (3) The hardlink test stops nothing. (4) In Repo.snapshot it would also make cleanup.save_or_keep fail with 'could not be compared', leaving the folder undeleted for ever. (5) Symlinks are already refused by read_change (seen in the run). (6) finish_file_work's copytree(symlinks=True) copies a junction's content as plain files into the next build folder; that is the same flattening and the gate check on changed paths would no longer see a link there, which is one more reason the check is hardening and not a wall.

**Fix:** Use the narrow version instead: in judge, mark changed paths that lie below a link (helper through_link, see the junction claim). No hardlink test, no full walk, no change to Repo.snapshot or finish_file_work.

**Test:** 

## Finding 2 — real=True — medium
**Claim:** kaz.matches / kaz.fits compare case-sensitively, so a worker can get past the `protected` list on Windows with a differently cased path (src/Auth/login.py against src/auth/, src/cert.PEM against *.pem).

**Evidence:** Confirmed, but narrower than reported. G:\GitHubRepos\KazT3\native\kaz.py:365-380: fits() uses fnmatch.fnmatchcase and matches() uses == / startswith with no folding; scope_findings (kaz.py:1876) relies on it for `guarded`. Experiment (scratch project, real kaz.Repo.snapshot + kaz.commit + kaz.read_change, protected = ["src/auth/", "*.pem", ".env", "secrets/"]):
- core.ignorecase=true (what git sets on NTFS): the auditor's own example does NOT work. Renaming src/auth to src/Auth and editing login.py, or adding src/Auth/new.py, or re-casing an existing cert.pem to cert.PEM, all come out of `git add -A` under the base spelling (src/auth/login.py, src/auth/new.py, src/cert.pem) and are caught as guarded.
- What does get through: any NEW name whose protected spelling is not already in the base tree. `src/other.PEM`, `.ENV`, `Secrets/k.txt` all gave guarded == [] and would pass the gate if an allowed area covers them. On Windows .ENV is .env and Secrets/ is secrets/.
- core.ignorecase=false (project folder copied from Linux/WSL): adding src/Auth/new.py gave paths [src/Auth/login.py, src/Auth/new.py], guarded == [] and the tree then holds both src/auth/ and src/Auth/, so a new file lands in the protected folder unflagged. Editing the existing file is still caught (src/auth/login.py is also listed).
- Separately, an owner who writes the protected entry in a different case from the repository (Src/Auth/ for src/auth/) gets no protection at all, silently.
Severity medium rather than high: existing protected files cannot be changed this way on a normal Windows repository, and for the shipped example `.github/` a newly created `.GitHub/` is not read by GitHub. delivery.is_sensitive already folds (delivery.py:259-261), scout.py:533 folds for proposals; only the gate does not.

**Fix:** In kaz.matches (kaz.py:370) fold both sides once, leave fits() alone (delivery.is_sensitive passes already-folded text to it):

def matches(path, patterns):
    path = path.casefold()
    for pattern in patterns:
        pattern = pattern.replace("\\", "/").casefold()
        ... rest unchanged

This also makes the allow side (areas, test_paths, check `paths`, regression `match`) case-insensitive, which is what Windows does anyway. If the owner wants the allow side to stay exact, add a keyword `fold=False` and pass fold=True only at kaz.py:1876 (guarded) and kaz.py:1853 (removed_tests). scout.py:533-534 can then drop its own casefold calls (optional).

**Test:** In test_kaz.py, next to test_protected_path_and_private_word: settings protected ["*.pem", "shop/secrets/", ".env"], task areas "shop/ .ENV"; BUILD writes shop/key.PEM, shop/Secrets/k.txt and .ENV; assert_repair(self.gate(), "Protected paths") and that all three names are in the finding. Add rows to the table at test_kaz.py:341: ("src/Auth/login.py", "src/auth/", True), ("src/cert.PEM", "*.pem", True), ("src/auth/x.py", "Src/Auth/", True).

## Finding 2 — real=False — none
**Claim:** Case-sensitive matching lets a worker bypass `allowed_areas` (state["outside"], kaz.py:1816-1817).

**Evidence:** The allow list fails closed: a path whose case differs from the area does not match and is reported as "Outside the allowed areas" (kaz.matches("Tests/test_a.py", ["tests/"]) is False, so it lands in `outside`). A worker gains nothing by re-casing; with core.ignorecase=true git even reports files in an existing folder under the base spelling, so there is not a false refusal either. The only effect is a possible refusal of a brand-new folder spelled differently from the task's area, which is the safe direction.

**Fix:** None needed. The matches() fold from the previous claim removes the possible false refusal as a side effect.

**Test:** 

## Finding 2 — real=False — low
**Claim:** Case-sensitive matching of `test_paths` lets a worker delete existing tests without the "Existing tests were deleted" finding (removed_tests, kaz.py:1853), or misclassify test files.

**Evidence:** Not reachable by a worker. A deleted path always arrives in `git diff --raw` in the base tree's spelling, which the worker cannot change. Experiment: renaming tests/ to Tests/ in the working copy and deleting test_a.py gave removed_tests == ['tests/test_a.py'] with core.ignorecase true and false; deleting it and adding Tests/test_A.py gave a modification of tests/test_a.py (ignorecase=true) or removed_tests == ['tests/test_a.py'] (false). changed_tests (kaz.py:1895) fails closed: a test in a differently cased folder is simply not counted, so a fix is refused for lacking a regression test. What remains is only an owner whose settings spell test_paths in a different case from the repository (tests/ for Tests/): then deletions are not flagged if the task's areas cover that folder. That is a settings mistake, not a worker path.

**Fix:** No separate change: the casefold in kaz.matches covers the settings-spelling case too.

**Test:** Row in the matches table: ("Tests/test_a.py", "tests/", True).

## Finding 3 — real=True — medium
**Claim:** prove_regression accepts any non-zero exit on the base as proof, so a test that fails there only with ImportError / a collection error / a missing fixture (only test_paths files are copied onto the base) is recorded as PROVEN_BY_TEST, also for undemanded kinds, which makes fix/finish work 'routine' for auto_merge.

**Evidence:** Confirmed by experiment against the current code (scratch repo, real kaz.prove_regression, unittest command). Candidate added an unrelated symbol shop.brand_new plus tests/test_vacuous.py that does `from shop import brand_new` and one test with `pass`. Result with demanded=True and with demanded=False: findings [] and evidence ['Regression test fails on the base and passes on the candidate: tests/test_vacuous.py']; the base run was exit 1 with 'ImportError: Failed to import test module'. Code: G:\GitHubRepos\KazT3\native\kaz.py lines 1958-1971: only `tests` are added to the base tree, and any code other than 0/None appends PROVEN_BY_TEST. G:\GitHubRepos\KazT3\native\delivery.py line 278 uses exactly that evidence line for the routine tier, and may_merge_alone (line 1161) then lets it merge when auto_merge is on. What is out of date in the auditor's text: undemanded proofs now run only when worth_proving() says the kind is routine (default routine kinds: fix, finish), so 'finish' is still affected, other kinds are not. Why medium and not high: (1) the proof never judged what a test asserts; a vacuous test that fails on the base can be written without any import error (e.g. assert a new name exists), so exit codes cannot close this fully; (2) an independent CHECK review still has to pass before delivery; (3) it matters only when the owner switched auto_merge on, and the line/sensitive/risk limits still apply. A test importing a genuinely new function is also a legitimate proof for 'finish' work, so a blanket refusal would be wrong.

**Fix:** Partial hardening only; no code change fully closes it. In kaz.py: (a) allow an optional list `regression.fail_codes` (validate next to the check at line 224: list of ints, none 0). (b) In prove_regression after the base run (line 1962): if spec has fail_codes and code is not None, not 0 and not in fail_codes, then for demanded return a finding such as 'The regression test could not run on the original code (exit N), so it proves nothing. It must run there and fail on an assertion; import what is new inside the test.', and for undemanded return [] without appending PROVEN_BY_TEST. (c) In detect() (line 2451) set "fail_codes": [1] for the pytest command only (pytest: 1 = tests failed, 2 = collection error, 4 = usage, 5 = nothing collected; not verified here, pytest is not installed on this machine). unittest exits 1 for both an assertion failure and an import error, so leave it without fail_codes; that case stays open and belongs to CHECK: add one sentence to the CHECK brief that the listed regression test must exercise the changed behaviour, not merely fail to load on the old code. Do not drop the undemanded proof: that is the designed path for routine kinds.

**Test:** New test in test_kaz.py beside test_regression_test_that_passes_on_the_original: settings regression = {argv: ["{python}", "-c", <script that exits 2 when shop lacks the new name, else 0>, "{tests}"], fail_codes: [1]}; a fix task whose test fails on the base with exit 2 -> assert_repair(gate(), 'could not run on the original code'). Same with kind 'finish': gate reaches 'check' and no evidence line starts with kaz.PROVEN_BY_TEST. A third case with exit 1 on the base still records the proof.

## Finding 3 — real=True — low
**Claim:** Test file names beginning with '-' inject flags into the regression command through {tests}, because detect() puts no '--' before {tests}.

**Evidence:** The mechanism is real, the stated route and the impact are not. expand() (kaz.py 413-420) passes names unchanged. With the default Python test_paths a root FILE cannot start with '-' (kaz.matches('-x_test.py', defaults) and '--co_test.py' are False), but a top-level FOLDER can: kaz.matches('-x/test_a.py', defaults) is True through '**/test_*.py', and for JS kaz.matches('-v.test.js', ['*.test.*']) is True. Experiment: candidate with -v/test_dash.py listed in regression_tests, unittest command -> the argument was parsed as options: 'python.exe -m unittest: error: unrecognized arguments: -/test_dash.py' (the -v was consumed). The auditor is wrong for the npm/pnpm/yarn/bun command, which already has '--' (line 2468), though that only protects the package manager, not the test runner behind it. Impact: none beyond what the worker already has. The injected flag must make the command exit 0 on the candidate and non-zero on the base to matter, and the worker can get that result with an ordinary vacuous test (previous claim); the test file's own code already runs in the gate as the owner's user. In the experiment the injection only produced a finding (demanded) or no proof (undemanded). So it is a robustness fault, not a gate bypass.

**Fix:** In kaz.expand (line 417) make a name never look like an option: `result.extend("./" + t if t.startswith("-") else t for t in tests)`. This is runner-independent, unlike inserting '--' (which not every command in the owner's settings understands, and which the npm form already uses for another purpose). No change in detect() needed.

**Test:** Unit test: kaz.expand(['x', '{tests}'], ['-v/test_a.py', 'tests/test_b.py']) == ['x', './-v/test_a.py', 'tests/test_b.py']. Optional gate test: a fix whose listed regression file is -v/test_dash.py with a regression argv that prints its arguments and fails if any starts with '-'.

## Finding 3 — real=False — none
**Claim:** Bracketed paths such as tests/[id]/test_a.py make `git ls-tree` return nothing and crash `kaz gate` with an unhandled ValueError in prove_regression.

**Evidence:** Refuted by experiment with the git on this machine (2.56.1.windows.1) and the exact call shape of kaz.py line 1959. In a repo holding tests/[id]/test_a.py and also tests/i/test_a.py and tests/d/test_a.py, `git -c core.quotePath=false ls-tree HEAD -- 'tests/[id]/test_a.py'` returned exactly one row: '100644 blob 587be6b...\ttests/[id]/test_a.py'. ls-tree treats its path arguments literally (no wildcard matching), so neither the empty output nor a wrong match occurs. Also checked: a non-ASCII name (tést_ü.py) and a name starting with '-' (after the '--') each return their one row; run_git sets core.quotePath=false (line 256), so read_change gives the same spelling that ls-tree is asked for. test_kaz.py already has test_a_folder_with_brackets_is_a_folder (line 335) for the matching side. The unpacking at line 1959 would raise ValueError only on empty output, and I found no path that produces it.

**Fix:** None needed. Do not add --literal-pathspecs. If a cheap guard is wanted anyway, read mode and blob for all test files from one `ls-tree -r -z candidate` call into a dict instead of one call per path; that is tidiness, not a repair.

**Test:** 

## Finding 4 — real=True — medium
**Claim:** 4a. Tasks are verified on the owner's local target with unpushed commits (target_tip/newest_tip), but kaz batch (delivery.forward) transplants base..candidate onto the remote target, publishing a tree neither gate nor CHECK tested.

**Evidence:** Confirmed by experiment (Delivery fixture from test_delivery.py, scratch folder, now deleted). Local main got an unpushed commit adding shop/helper.py; T001 was verified on that base with shop/shipping.py doing `from shop.helper import LIMIT`. `kaz batch` answered stage=proposed, tier=routine, base == origin/main; the batch commit's tree has no shop/helper.py and `python -c "import shop.shipping"` on its export exits 1 with ModuleNotFoundError. The commit message still says "Built, tested and independently reviewed through KazT3" and the proposal repeats the PROVEN_BY_TEST evidence gathered on the other base; `kaz publish --owner-said` then published it. Code: kaz.target_tip (kaz.py:321-330) returns the owner's branch when it has own commits; delivery.forward (delivery.py:493-501) returns remote.fetch_target(); build_chain (156-182) uses merge-tree, which only detects textual clashes; check_together (292-296) returns at once when pre_publish is None (the default, delivery.py:35). Mitigations that hold: the owner gets the note from unpublished_commits ("a batch is built without them"), the PR body says "The combined result was not tested before publishing; CI does that", and merge() needs green CI or the owner's explicit words for an unchecked merge. So the gate is not bypassed where CI covers the code; the gap is that tier stays "routine" on evidence from another tree, so with auto_merge and a CI that does not exercise the change (lint only) a broken tree merges unattended.

**Fix:** In delivery.check_together (delivery.py:292): when chosen["pre_publish"] is None, do not return early if any(one["before"] != one["base"] for one in chain); in that case use the project's own settings["checks"] as the spec. Make run_on_clean_copy accept a list of specs (argv, timeout default 900) and return the first failure text. Return whether a check really ran and store that in state["checked"] in propose (lines 464 and 567 now set bool(chosen["pre_publish"])). If the owner does not want the extra run time, the one-line alternative is in classify (delivery.py:276): add the reason (one["before"] != one["base"] and not chosen["pre_publish"], "it was tested on another commit than the one it is published on") so the tier becomes "owner" and auto_merge cannot take it.

**Test:** New test in test_delivery.Combining: commit shop/helper.py on the project's main without pushing, set self.base to that commit, verified("T001", {"shop/shipping.py": "from shop.helper import LIMIT\n" + FIXED}) with settings checks = the unittest discover command; assert self.batch() leaves T001 out (or, with the alternative fix, answers tier == "owner") and that batch_state()["checked"] is true only when a check ran.

## Finding 4 — real=True — low
**Claim:** 4b. kaz batch stacks several tasks into one chain without re-running checks or review, because pre_publish defaults to None.

**Evidence:** Factually true and by design, and it is disclosed. delivery.py:35 DEFAULTS has "pre_publish": None; check_together returns the chain unchecked when it is unset; classify does not look at whether the combination was tested, so three tasks came out as tier "routine" in the experiment. But pr_text (delivery.py:747-749) writes "The combined result was not tested before publishing; CI does that", the proposal only claims "passed on the combination" when state["checked"], and merge() (1175-1188) refuses without green CI on exactly this commit, or the owner's words given for an unchecked merge. So no path lets a combined tree merge past the gate without CI or the owner; it is not a gate bypass, only a weaker default than the per-task gate. Same residual as 4a: routine tier + auto_merge + CI that does not exercise the change.

**Fix:** Covered by the 4a fix (fall back to settings["checks"] in check_together when the chain is not exactly what was tested, which includes every chain with more than one member since the second member's "before" is not its "base"). No separate change needed. Re-running CHECK review on the combination is not warranted: each commit's diff is the reviewed one, merge-tree refuses textual clashes.

**Test:** test_delivery.Combining: two verified tasks that each pass alone and fail together under settings["checks"] (for example a check script that exits 1 when both docs/guide.md and web/list.js exist), no pre_publish set; assert the batch contains one of them and the other is in left_out with "fails with it".

## Finding 4 — real=True — low
**Claim:** 4c. After a backward force-push of the target, an offline run makes target_tip pick the stale refs/kazt3/target/<target> and start tasks on rolled-back commits.

**Evidence:** Confirmed by experiment. Remote main advanced to C2 and was fetched (refs/kazt3/target/main = C2); origin's main was then set back to the base and the remote URL broken. kaz.newest_tip returned C2 although local main and remote main were both at the base, and `kaz prepare --task T001` recorded base == C2. The note it gives is also wrong for this case: "The remote could not be read, so this starts from the project folder's own main, which may be behind" - it actually starts from the kept remote state, which is ahead. Worse variant that needs no outage: after `git remote remove origin` (or delivery.remote pointing at a remote that is absent or has no target branch) refresh_target returns "" at delivery.py:480-481 without touching the kept ref, so target_tip keeps returning C2 forever, with no note at all. Online it is fine: fetch_target uses a forced refspec (host.py:59) and the tip went back to the base with no note. Impact is limited: only base..candidate is transplanted at batch time, so the rolled-back commits are never republished; the task may clash or depend on rolled-back code (then 4a applies). Offline, a local branch that is behind cannot be told apart from a rollback, so that part is inherent to the design.

**Fix:** In delivery.refresh_target (delivery.py:479-481): when `not remote.exists() or not remote.tip(target)`, delete the kept ref before returning: `if repo.resolve(kaz.target_ref(settings)): repo.git("update-ref", "-d", kaz.target_ref(settings))`, so a removed or renamed remote cannot leave a stale start point. In the `except Hold` branch (483-485) word the note by what target_tip will really return: if repo.resolve(kaz.target_ref(settings)) is set and differs from the owner's branch, say "this starts from what the remote had when it was last read" instead of "the project folder's own {target}". Do not change target_tip: preferring the kept remote state over a local branch that is merely behind is intended.

**Test:** test_delivery.Combining: push_to_origin("main", ...), call kaz.newest_tip once, `git remote remove origin` in the project, then assert kaz.newest_tip(settings, repo)[0] == self.base and that refs/kazt3/target/main no longer resolves. Second test: same start, set-url to a missing path, assert the prepare note contains "when it was last read" and not "project folder's own".

## Finding 4 — real=False — none
**Claim:** 4d. scout.py calls target_tip instead of newest_tip, so it scouts stale local code.

**Evidence:** Already fixed in the current code: scout.py:66 is `return kaz.newest_tip(settings, trusted_git(settings))[0]`, and test_delivery.py:398 test_scout_reads_what_the_remote_has covers it. The only remaining target_tip callers are forward's no-remote fallback (delivery.py:501), refresh_target's comparison (487), take_merge's note (1216) and kaz.py:2367 (check/doctor display).

**Fix:** None.

**Test:** 

## Finding 5 — real=True — high
**Claim:** project_state does not see changes to <project>/.git/config (nor .git/info/attributes, .git/info/exclude, refs/kazt3, refs/remotes).

**Evidence:** kaz.py project_state (line 735) hashes only HEAD + symbolic-ref, for-each-ref refs/heads refs/tags, and `git status --porcelain --untracked-files=all` plus size/mtime of listed files. Experiment (subclass of test_kaz.Case, run from a scratch folder, since deleted): after prepare I changed .git/config (remote.origin.pushurl, core.sparseCheckout), wrote .git/info/exclude and .git/info/attributes, and moved refs/kazt3/x and refs/remotes/origin/main; project_state was byte-identical and gate answered with no warning.

This is more than 'workers are not locked in': Repo.git runs every trusted Git call with --git-dir <project>/.git, so the project's config and info/attributes steer Repo.snapshot (git add -A) and Repo.export (checkout-index), which builds the clean copy the checks run on. Confirmed gate bypass: BUILD changed shop/shipping.py to `return 0` (breaks tests/test_shipping.py test_below). Control: gate sends a repair, 'Check "tests" failed (exit 1)'. With `git config filter.x.smudge "printf ''"` in the project plus .git/info/attributes `tests/test_shipping.py filter=x`: gate said 'The gate passed: 2 files, 15 lines. Ready for CHECK', no warning; the candidate commit still holds the full 237-byte failing test and the broken code; verdict then gave 'Verified: the gate and the independent review both passed', no warning. The checks ran on a copy whose failing test was emptied by the smudge filter. (core.sparseCheckout + info/sparse-checkout did NOT work as a bypass; I tried it.) The same trick is possible through the user's global Git config (core.attributesFile + filter.*), so hashing .git/config alone does not close it. refs/kazt3 cannot be hashed plainly: the helper moves them itself, and test_a_touched_project_folder_is_reported relies on that.

**Fix:** Two parts, both in kaz.py.

1. Close the bypass (the part that matters). Repo.snapshot and Repo.export must not obey attributes that are not part of the project's tree. In both, pass `-c core.attributesFile=<os.devnull>` (extend Repo.git/run_git with an extra `config` argument, or prepend it to args before the subcommand in run_git's cmd list), and before read-tree raise Hold when `<gitdir>/info/attributes` has any line that is not empty or a comment ("The project's .git/info/attributes sets rules that are not part of the project, so a clean copy cannot be trusted. Remove it."). What is left then are tracked .gitattributes, which are in the candidate's diff or in base. Filter drivers named by tracked .gitattributes (for example lfs) still come from config, which part 2 makes visible.

2. Make it visible. In project_state add a fourth part, with PROJECT_PARTS["git"] = "its Git settings, hooks or private rules changed": the text is the output of `repo.git("config", "--null", "--get-regexp", r"^(filter|diff|merge|core|remote|url|include|includeif)\.", codes=(0, 1))` (effective values, so global and system scope are covered too) plus, for each of gitdir/config, gitdir/info/attributes, gitdir/info/exclude, gitdir/info/sparse-checkout and every file in gitdir/hooks not ending in .sample: name + sha256 of its bytes (missing file = empty). The helper never writes these (checked: no `config`, `remote add` or info/ write against the project in kaz.py, delivery.py, scout.py), so no false warnings from its own work. Leave refs/kazt3 out. project_changes already skips a part that is missing in an old saved baseline (`name in before and name in now`), so open runs keep working.

**Test:** In test_kaz.py: (a) test_a_filter_outside_the_project_cannot_hide_a_failing_check: prepare; BUILD edits shop/shipping.py to `return 0` and adds tests/test_boundary.py; `git config filter.x.smudge "printf ''"` in self.project and write .git/info/attributes `tests/test_shipping.py filter=x`; gate must not reach stage check (hold naming info/attributes); remove the attributes file, gate again -> repair with 'Check "tests" failed'. (b) test_changed_git_settings_are_named: prepare, fix, `git config remote.origin.pushurl x` in self.project, gate -> warning contains 'its Git settings, hooks or private rules changed' and not 'files in it'. (c) the existing test_a_touched_project_folder_is_reported must still show no warning at the first gate.

## Finding 5 — real=True — low
**Claim:** project_state does not see changes to <project>/.git/hooks.

**Evidence:** Same experiment: writing .git/hooks/pre-commit after prepare left project_state unchanged and gate gave no warning. But it cannot reach a commit, brief or merge of the helper: run_git (kaz.py line 255) passes `-c core.hooksPath=<os.devnull>` on every Git call, so a planted hook never runs inside gate, verdict or delivery. It would run only when the owner uses Git in that folder by hand, which is the documented 'workers are not locked in' and nothing more. Real as a blind spot of the visit detector, not as a gate bypass.

**Fix:** No separate change: covered by the "git" part of the fix above (hash every file in <gitdir>/hooks whose name does not end in .sample).

**Test:** test_a_planted_hook_is_named: prepare, fix, write self.project/.git/hooks/pre-commit, gate -> warning contains 'its Git settings, hooks or private rules changed'.

## Finding 5 — real=True — low
**Claim:** project_state does not see changes to ignored files in the project folder (for example .env).

**Evidence:** `git status --porcelain --untracked-files=all` is called without --ignored. Experiment: with .gitignore listing .env committed and an existing .env, rewriting .env after prepare left project_state identical and gate gave no warning. It does not reach a candidate: private_copy clones commits, snapshot reads only the worker's build folder, and checks run on a fresh export, so the owner's ignored files never enter a commit, a brief or a merge. Reading or changing the owner's .env is the documented lack of a sandbox.

**Fix:** Do not add --ignored to the status call: the owner's own builds and test runs rewrite ignored files (__pycache__, build output, node_modules) all the time, so every run would warn and the warning would lose its meaning; it would also make the call slow on large trees. Smallest honest change: say so in the project_state docstring and in the setup notes ('ignored files are not watched'). If the owner wants more, add a setting `watch` (list of paths, default empty) whose files' size and mtime are added to the "files" part.

**Test:** If the `watch` setting is added: write_settings(watch=[".env"]), ignored .env in the project, prepare, fix, rewrite .env, gate -> warning 'files in it changed'. Otherwise none (documentation only).

## Finding 5 — real=True — medium
**Claim:** project_changes is looked at only in gate and verdict (@moves_run); `kaz failed` drops the worker's baseline without any warning.

**Evidence:** The only caller of project_changes is moves_run.guarded (kaz.py line 1741), which wraps gate (1750) and verdict (1976) only. worker_failed (1628) calls run.hand_off or run.park: hand_off builds a new worker dict with a fresh project_state (line 882), park sets worker=None (936). Experiment: prepare, write left-behind.txt into the owner's project, `kaz failed --reason crashed` -> stage build, no warning; then a normal fix and gate -> stage check, no warning, and no event in record.db mentions it. Same with --provider-limit (parked, no warning). So a BUILD that plants something in the project (for example the filter of claim 1) and then ends without a result file is never reported, and every later worker's baseline already contains the plant. Also confirmed for a retry through the gate: when gate sends a repair, the warning is in that one answer and the second gate call shows nothing (baseline replaced by hand_off).

**Fix:** In kaz.py worker_failed, after the two require() calls and before hand_off/park: `touched = project_changes(run.repo, worker)`; if set, `run.tell("warning", "helper", touched, role=role, ref=worker["ref"])` (it is saved by the run.commit() that follows) and return `run_card(...) | {"warning": touched + " If the owner did not do this, tell them now."}`. Put this in one small function, e.g. `note_project_changes(run)`, that returns the text and appends the event, and use it in moves_run too (see the record claim).

**Test:** test_a_touched_project_folder_is_reported_when_the_worker_failed: prepare; write self.project/left-behind.txt; answer = self.failed('crashed'); assertIn('The project folder itself changed while BUILD was at work', answer['warning']); assertEqual(len(self.events('warning')), 1). Second test with '--provider-limit': stage parked and the warning is present.

## Finding 5 — real=False — low
**Claim:** `kaz cancelled` drops the worker's baseline / gives no warning.

**Evidence:** Half true. worker_cancelled (kaz.py 1606) does not call project_changes, so its own answer has no warning (experiment: cancelled after touching the project -> no warning). But the baseline is NOT discarded: forget_worker only clears ref and sets cancelled=True; the worker dict with project_state stays. Experiment: prepare, sent, touch project, cancelled, then fix and gate -> gate's answer carries 'The project folder itself changed while BUILD was at work'. The warning is lost only if `kaz failed` follows the cancel, which is the previous claim. So the claim as written (tamper warning dropped on cancel) is refuted; it is late, not lost.

**Fix:** Optional, for the same answer everywhere: in worker_cancelled, when `current` is set, call the same note_project_changes(run) before run.commit() and add "warning" to the returned answer. Not needed once worker_failed is fixed.

**Test:** test_cancel_names_a_touched_project_folder: prepare, sent('w1'), write left-behind.txt, cancelled() -> 'warning' in answer.

## Finding 5 — real=True — medium
**Claim:** SCOUT is never checked: it has no project_state baseline and scout-review, failed and cancelled for SCOUT give no warning.

**Evidence:** scout.py has no reference to project_state or project_changes at all (grep: zero hits). scout.worker() (line 268) returns {role, provider fields, folder, worker_message, ref} with no baseline; scout.review (907), take_result (928), failed (880), send_again and kaz.module_worker_cancelled/module_worker_failed (kaz.py 1700-1721) are not wrapped by moves_run. The only warning in scout.py (line 967, changed_by_worker) is about files changed inside SCOUT's own copy, not the owner's folder. SCOUT is the read-only role and runs before any BUILD, so a plant it leaves in the project (claim 1) is inside every later baseline and is never reported. Verified by reading the code; no experiment was needed.

**Fix:** scout.py: (1) in start_run, after building state, set `state["worker"]["project_state"] = kaz.project_state(trusted_git(settings))`; (2) add `def project_warning(settings, state): return kaz.project_changes(trusted_git(settings), state["worker"])` (the worker dict already has role='scout', which project_changes needs); (3) in take_result, failed and send_again call it before the worker is restarted or the run closed; when it returns text, append `event(state, "warning", "helper", text)` to the events written and add `"warning": text` to the returned card (in take_result store it in state, e.g. state["project_warning"], and let review_card join it with the existing changed_by_worker warning so a repeated scout-review answers the same); (4) in start_again refresh the baseline with a new kaz.project_state(...) after the warning was taken. Check that the event at line 380, which copies state['worker'], may carry the extra key (it copies all keys but sent_at and cancelled, so it does).

**Test:** In test_scout.py: test_scout_touching_the_owners_folder_is_reported: scout-prepare; write a file into self.project; write a valid result; scout-review -> answer['warning'] contains 'The project folder itself changed while SCOUT was at work'; a second scout-review gives the same warning; one 'warning' event is in the record. And test_scout_failed_reports_a_touched_folder: scout-prepare, touch project, `kaz failed --role scout ...` -> warning present.

## Finding 5 — real=True — medium
**Claim:** Nothing is written to the record: the tamper warning exists only in one command's answer.

**Evidence:** moves_run.guarded builds the warning after the step and only merges it into the returned answer (kaz.py 1745-1746); no run.tell, no state field. Experiment: prepare, fix, gate, review, write left-behind.txt, verdict -> the answer has the warning; record.db has 0 events containing 'project folder itself changed'; a second `kaz verdict` has no warning; `kaz status --task T001` does not mention it. One correction to the auditor: the baseline itself IS in the record (hand_off puts project_state into the worker dict, which is saved in the run state and in the 'sent' event), only the finding of a change is not. Since the reader of that one answer is the Orchestrator, itself an AI agent, the owner has nothing to find later; `kaz doctor` (changed_since_start, line 2428) reports only tool_changes.

**Fix:** kaz.py: add `def note_project_changes(run)`: `worker = run.state.get("worker"); text = project_changes(run.repo, worker)`; if text and `worker.get("project_warned") != text`: set `worker["project_warned"] = text` and `run.tell("warning", "helper", text, role=worker["role"], ref=worker.get("ref", ""))`; return text. In moves_run.guarded replace the project_changes call with it and, because the step may return without saving (stage already decided, or the owner stopped), call `run._save()` right after it when run.events is not empty, before the step. The project_warned mark keeps a repeated gate with the same worker from writing the event twice. Then let doctor show them: in the function around line 2428 add the summaries of 'warning' events of runs not in FINISHED to its answer (new key, e.g. project_touched), so the owner sees it without the Orchestrator's help.

**Test:** Extend test_a_touched_project_folder_is_reported: after the verdict, `self.assertEqual(len(self.events('warning')), 1)` and the event summary contains 'while CHECK was at work'; `self.kaz('doctor')['project_touched']` names the run. Add test_a_repeated_gate_records_the_touch_once: prepare, touch project, gate twice with no result file -> exactly one 'warning' event.

## Finding 6 — real=True — low
**Claim:** SECRET_NAMES (default env_drop) misses common credential variable names: PRIVATE_KEY, AWS_ACCESS_KEY_ID, DATABASE_URL, AUTH, COOKIE.

**Evidence:** kaz.py:129: r"(TOKEN|SECRET|PASSWORD|PASSWD|API_?KEY|CREDENTIAL)". Experiment with kaz.run_command and the default: the child still saw AWS_ACCESS_KEY_ID, PRIVATE_KEY, DATABASE_URL, SESSION_COOKIE and NPM_AUTH; GH_TOKEN and AWS_SECRET_ACCESS_KEY were dropped. Low because env_drop only applies to the project's check commands run by the gate (kaz.py:385-389); the worker that wrote the code under test already runs as the owner with its own full environment, so this is tidiness, not a boundary. The auditor's suggested bare `AUTH` is wrong: it also matches GIT_AUTHOR_NAME/GIT_AUTHOR_EMAIL, SSH_AUTH_SOCK and XAUTHORITY.

**Fix:** kaz.py:129, widen without bare AUTH:
SECRET_NAMES = r"(TOKEN|SECRET|PASSWORD|PASSWD|API_?KEY|ACCESS_?KEY|PRIVATE_?KEY|CREDENTIAL|COOKIE|DATABASE_URL|_DSN$)"
The panel does not write env_drop into settings.json (no mention in panel_logic.py), so existing settings files pick up the new default; a file with its own env_drop keeps it.

**Test:** test_kaz.py: set AWS_ACCESS_KEY_ID, PRIVATE_KEY, DATABASE_URL, SESSION_COOKIE, SENTRY_DSN and GIT_AUTHOR_NAME in os.environ (patch.dict), call kaz.run_command([sys.executable, "-c", "import os, json; print(json.dumps(sorted(os.environ)))"], cwd, 60, {"env_drop": kaz.SECRET_NAMES}); assert the first five are absent and GIT_AUTHOR_NAME and PATH are present.

## Finding 6 — real=True — low
**Claim:** "env_drop": "" matches every variable name, so the child environment is emptied (SYSTEMROOT, PATH, COMSPEC gone) and Windows child processes fail to initialize.

**Evidence:** Half right. Experiment: run_command with {"env_drop": ""} gave the child exactly 2 variables (GIT_TERMINAL_PROMPT, CI); PATH, SYSTEMROOT, COMSPEC were gone. But processes do start: git --version, cmd /c echo and python all returned 0 (argv[0] is resolved by shutil.which in the parent). What breaks is inside them: `import asyncio` / sockets fail with WinError 10106 without SYSTEMROOT, and anything the check looks up on PATH is not found. Result: every check fails and BUILD is given findings it cannot fix, using up repairs. It fails closed (nothing wrongly passes) and needs the owner to have written an empty value, hence low. A null value ("env_drop": null) raises TypeError instead, see next claim.

**Fix:** In run_command (kaz.py:387-388) treat an empty value as no filter:
    drop = re.compile(settings["env_drop"], re.I) if settings["env_drop"] else None
    env = {k: v for k, v in os.environ.items() if not (drop and drop.search(k))}
and validate the type in load_settings (next claim).

**Test:** test_kaz.py: kaz.run_command([sys.executable, "-c", "import os; print('PATH' in os.environ, 'SYSTEMROOT' in os.environ or os.name != 'nt')"], cwd, 60, {"env_drop": ""}) returns (0, "True True").

## Finding 6 — real=True — low
**Claim:** load_settings never validates env_drop; a malformed regular expression crashes `gate` with an unhandled re.error.

**Evidence:** load_settings (kaz.py:183-226) has no check of env_drop. Experiment: run_command with {"env_drop": "("} raised re.PatternError ("missing ), unterminated subpattern"); None and 5 raised TypeError; a list raised TypeError. answer_to (kaz.py:2729-2749) catches only Busy, Hold, TaskError, OSError and sqlite3.Error, so the gate ends with a Python traceback instead of a JSON answer, and only at the first check command, not at `kaz check` or on load. Low: owner's own typo, nothing wrong is accepted, and the same command works once the setting is fixed.

**Fix:** In load_settings, after the checks loop (kaz.py:222):
    require(isinstance(s["env_drop"], str), '"env_drop" must be a text: a regular expression for the names of variables to hide, or "" for none')
    try:
        re.compile(s["env_drop"])
    except re.error as exc:
        raise Hold(f'"env_drop" is not a valid regular expression: {exc}') from None
Every command then answers with a hold that names the setting.

**Test:** test_kaz.py: write settings with "env_drop": "(" and with "env_drop": 5; for each, assertRaises(kaz.Hold) on kaz.load_settings(path) with "env_drop" in the message; and running any command (e.g. status) returns stage "hold" rather than a traceback.

## Finding 7 — real=True — low
**Claim:** tasks._lock removes tasks.csv.lock once its mtime is older than 60 seconds, so a saver that stalls inside the critical section has its lock taken and then overwrites the other saver's edit.

**Evidence:** Confirmed by experiment against the current G:\GitHubRepos\KazT3\native\tasks.py (_lock at line 655, STALE_LOCK_SECONDS = 60 at line 66, TaskFile._save at line 772). Saver A was paused inside _save after the 'changed after it was read' check (in _backup); the lock's mtime was set 61 s back; saver B then saved a note on T002 successfully (with a fresh lock B was correctly refused). When A continued, it raised no error and os.replace put its own data over B's: the final list had A's note on T001 and B's note on T002 was gone. B's version is in no .bak either, because both backups hold the original. A's `finally: lock.unlink(missing_ok=True)` also removes whichever lock exists then, which may belong to a third saver. Severity is low, not medium: the critical section is a few milliseconds (read, one backup, one temp write, replace), so it needs a stall of over 60 s exactly there (sleep or hibernate) and another save before A resumes. It is not a gate bypass; it loses one owner edit to the list silently. The existing test test_two_saves_cannot_collide_and_an_abandoned_lock_expires (test_tasks.py line 523) asserts the expiry on purpose, for locks left by a crashed process.

**Fix:** In tasks.py replace the create-exclusive scheme in _lock with an operating-system lock that the system frees when the process ends, the same way kaz.lock does (kaz.py line 1204; tasks.py cannot import kaz, so repeat the few lines). In _lock: open `lock` with open('a+b'); on Windows `stream.seek(0); msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)`, elsewhere `fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)`; on OSError raise the same TaskError ('Another change to the task list is being saved. Try again in a moment.'); yield; close the stream. Delete STALE_LOCK_SECONDS and the mtime branch: a crashed holder no longer leaves a held lock, so nothing needs to expire. Do not unlink the lock file while or after holding it on POSIX (unlink after close lets two processes lock different inodes); either leave the empty tasks.csv.lock in place, or remove it only on Windows after closing with contextlib.suppress(OSError), where deletion fails while another process has it open.

**Test:** Change test_two_saves_cannot_collide_and_an_abandoned_lock_expires in test_tasks.py: (1) hold the lock from the test (`with tasks._lock(path):`) and assert a second book.mark_done('A') raises 'being saved'; (2) write a tasks.csv.lock file with an mtime two minutes old that nobody holds and assert the save succeeds (a leftover file from a crash does not block); (3) new test: patch tasks._backup so saver A waits inside _save, set the lock file's mtime 2 minutes back with os.utime, assert a second TaskFile's edit raises TaskError 'being saved' and that after A finishes the file holds A's edit and the list was never overwritten by a second writer.

## Finding 7 — real=False — none
**Claim:** panel_logic.split_row and drop_row skip kaz.lock(settings, "_list"), so concurrent updates can be lost.

**Evidence:** The literal fact is true: split_row/drop_row (panel_logic.py lines 1412-1422) call intake.apply_corrections(path, ...) on the live list (panel.py line 1221: <home>/tasks.csv) with no kaz lock. But the claimed damage does not follow. apply_corrections (intake.py line 783) builds one tasks.TaskFile and saves through TaskFile._save, which takes tasks._lock and refuses when the file's bytes differ from what that TaskFile read. Experiment: two TaskFile objects read the same list, the first saved, the second got 'The task list changed after it was read ... Nothing was written.' So a concurrent helper edit is detected, not overwritten (the only hole is the 60-second theft, reported separately). The "_list" lock would not add anything here either: kaz.edit_list (kaz.py line 1381: postpone, resume, skip, done, move) and scout.write_list (scout.py line 1371) also change the list without it; only listing.add/edit/import take it, to keep the next id and the record event together. Side observation, not the auditor's claim and very low: _require_draft (line 1406) loads the list separately from the TaskFile that applies the change, so the draft check and the write are not on the same read; a task made ready between those two consecutive loads (microseconds) could still be split or dropped.

**Fix:** No lock needed. Optional tidy-up for the side observation: let intake.apply_corrections accept an optional `check(book.tasks)` callable that it runs on its own TaskFile before _read_corrections, and have split_row/drop_row pass the draft check through it instead of calling _require_draft on a separate load; the byte comparison in _save then covers the check too.

**Test:** Not needed for the claim. For the optional tidy-up: in test_panel.py, patch tasklist.load so the first read says draft while the file on disk already says ready, call logic.drop_row, and assert SetupError 'Only a draft can be split or dropped' and an unchanged file.

## Finding 7 — real=True — low
**Claim:** kaz.note has no lock, so two overlapping `kaz note` commands can lose a note or fail with PermissionError.

**Evidence:** Confirmed. kaz.note (kaz.py line 2345) reads notes.md, then writes the whole file back through write_file; the 'note' command is dispatched by answer_to (line 2727) with only open_record, which takes no lock (sqlite3.connect with isolation_level=None, record.py line 98). Experiment with the real kaz.note, 8 callers at once, 25 rounds (200 calls): 63 calls returned 'Noted' and wrote their record event, but notes.md held only 25 lines, so 38 notes were reported as saved and are missing from the file that every BUILD brief includes; 135 calls raised PermissionError and 2 FileNotFoundError from the shared notes.md.new (these surface as a hold 'A file could not be used', so the caller at least knows). Severity low: it needs two note commands at the same moment, normally only one Orchestrator issues them, and a missing note weakens guidance to BUILD but does not pass anything the gate should stop. An owner editing notes.md in an editor at the same moment is a separate case that no helper lock can cover.

**Fix:** In kaz.note, put everything from the `existing = ...` read to `record.write(...)` inside `with lock(settings, "_notes"):` (kaz.lock, line 1204). Busy is already turned into the usual 'Another command is still working on this. Wait, then run the same command again.' answer by answer_to, so nothing else changes. With the lock, the fixed notes.md.new name can no longer collide.

**Test:** New test in test_kaz.py: hold `kaz.lock(settings, "_notes")` in the test and assert `kaz.note(settings, record, 'x')` raises kaz.Busy and notes.md is unchanged; then, without holding it, start several threads that each call kaz.note with a different text, retrying on Busy, and assert every text is a line of notes.md and no notes.md.new is left.

## Finding 7 — real=True — low
**Claim:** kaz.write_file and scout.write_text write to a fixed <name>.new temp file, risking PermissionError or lost content when two commands overlap on Windows.

**Evidence:** True only through kaz.note; refuted for every other caller. kaz.write_file (kaz.py line 429) and scout.write_text (scout.py line 802) do use path.name + '.new'. Callers: (1) notes.md from kaz.note, no lock: the collision is real, see the note experiment (135 PermissionError, 2 FileNotFoundError, and lost lines). (2) <desk>/brief from open_desk and run.json from Run._save: both run inside the run's lock (open_run / lock(settings, task id)), so two commands cannot write the same file at once. (3) scout proposal.md / proposal.json from write_proposal, called only by review, which runs under scout.locked -> kaz.lock(settings, '_scout') (scout.py lines 934, 1562, 1597). So mkstemp is not needed in scout, and with the lock in kaz.note it is not needed in kaz either. One more observation, not a gate bypass: the desk folder is writable by the worker, so a worker can make a folder named brief.new there and the next open_desk fails with an OSError hold; the worker only stops its own run.

**Fix:** Fix the one real path by the lock in kaz.note (see that claim); leave scout.write_text as it is. If a belt-and-braces change is wanted, make kaz.write_file use a unique name: `handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=path.name + '.', suffix='.new')`, write through os.fdopen(handle, 'w', encoding='utf-8', newline='\n'), os.replace, and unlink the temporary file in a finally with contextlib.suppress(OSError). This alone does not stop the lost note (read-then-write still races), so it does not replace the lock.

**Test:** Covered by the kaz.note test above (no notes.md.new left, no OSError with concurrent callers). If write_file is changed too: a test that creates a folder named '<name>.new' beside the target and asserts kaz.write_file still replaces the target.

## Finding 8 — real=True — low
**Claim:** 8a. An interrupted kaz eject loses the "pushed" time: update_remote sets it only in memory, the retry returns early at there == new, so grace_left measures from the old "published" time and the owner is told at once that the project has no CI.

**Evidence:** Confirmed by experiment, two ways. (1) Batch published 2 hours ago, send_back made to raise KeyboardInterrupt during `kaz eject` (as test_an_interrupted_eject_is_completed_by_the_next_command does): afterwards the record has pending set, origin's branch already at the new commit, and "pushed" absent. The next `kaz ci` completed the eject and answered ci=none, who_next=owner, "No check was reported within 10 minutes. That is not green. The project seems to have no CI. ... Ask the owner whether to merge this without any check by CI", seconds after the force-push; state["pushed"] was still null and `kaz merge --owner-said` then merged (unchecked = True at delivery.py:1175 because grace_left is 0). (2) No kill needed: holding kaz.lock(settings, "T002") while ejecting gives the ordinary "busy" answer (open_run raises Busy at delivery.py:410 after the push at 438), with the same lost time and the same premature owner prompt afterwards. Control: an uninterrupted eject of the same 2-hour-old batch answers who_next=orchestrator, "No check has been reported yet", with pushed set. Code: delivery.py:426-439 (update_remote), 400-420 (finish_pending saves only at the end), 922-925 (grace_left). The owner's yes is still required, so it is a misleading prompt that can lead to merging a commit CI has not started on, not an unattended merge.

**Fix:** In Batch.update_remote (delivery.py:432-439) keep the time in the pending plan and save it at once, and set it on a retry that finds the push done:
    there = self.remote.tip(branch)
    if there != new:
        require(there == old, ...unchanged...)
        self.remote.replace(branch, old, new)
    elif plan.get("pushed"):
        return
    plan["pushed"] = self.state["pushed"] = rec.now()
    self.save()
`plan` is self.state["pending"], so the marker is written with the batch and a second retry does not move the time again; a retry after a kill between push and save errs toward waiting longer, which is the safe side. self.events is empty there (eject saved before finish_pending), so the extra save writes only the state.

**Test:** Extend test_delivery.Ejecting.test_an_interrupted_eject_is_completed_by_the_next_command: before the eject set the batch's "published" 2 hours back (as WithoutCi.quiet_for does); after the KeyboardInterrupt assert batch_state()["pushed"] is set; then with no checks reported assert self.ci() gives (ci, who_next) == ("none", "orchestrator") and that self.merge("--owner-said", "x") is held with "CI is not green". Add the same with `with kaz.lock(settings, "T002"):` around the eject and stage == "busy".

## Finding 8 — real=True — low
**Claim:** 8b. kaz eject rebuilds the narrowed chain and pushes it without running delivery.pre_publish, while state["checked"] stays true.

**Evidence:** Confirmed by experiment. pre_publish script that fails when the shop fix is present without docs/guide.md: `kaz batch` proposed T001+T002+T003 with "The check before publishing passed on the combination"; after publish, `kaz eject --task T002` force-pushed T001+T003. Running the same pre_publish on the pushed commit gives exit 1, yet batch_state()["checked"] is still True and the pull request body was rewritten by host.edit to say "The combined result passed the project's own check before publishing." Code: eject (delivery.py:1101-1102) calls build_chain and classify only; finish_pending (412) never touches "checked"; pr_text (748) reads it. Second path: ejecting from a batch that is still proposed leaves it proposed with the narrowed chain; the answer says "Then run: kaz batch", but `kaz publish --batch ID --owner-said Yes` run directly was accepted and published the unchecked T001+T003 (stage published). CI and the merge rules still apply afterwards, so this is a false statement to the owner and reviewers plus a skipped owner-configured check, not a merge bypass.

**Fix:** In delivery.eject, after build_chain (line 1101) and before classify: when batch.chosen["pre_publish"] is set, run `chain, failed = check_together(batch.settings, batch.chosen, batch.repo, state["base"], chain)` and add `failed` to `freed`; wrap it in try/except Hold (the check fails on the target itself) and in that case keep the chain and note checked = False so a task can still be taken out. Put the result in the plan (`"checked": bool(batch.chosen["pre_publish"]) and not held`) and in finish_pending add `checked=plan.get("checked", False)` to the state.update at line 412, so pr_text and the proposal say what is true. This covers the proposed-stage path too, since publish then sends a chain the check has run on. Minimal variant if the run time during eject is unwanted: only set checked=False in finish_pending when plan["tasks"] is not empty, and in publish refuse a proposed batch whose state["out"] is not empty with next "Run: kaz batch".

**Test:** test_delivery.Ejecting: settings with the pre_publish script above, self.three(), batch, publish, eject("T002"); assert that either T001 is in answer["left_out"] and the pushed chain passes delivery.run_on_clean_copy, or (minimal variant) batch_state()["checked"] is False and "was not tested before publishing" is in self.seen()["prs"][0]["body"]. Second test: batch, eject("T002") while proposed, then publish: assert the published commit passes the check (or publish is held with "kaz batch").

## Finding 9 — real=True — medium
**Claim:** After the timeout kill (taskkill /F /T), run_command calls child.communicate() with no timeout, so a grandchild that survives while holding the output pipe blocks kaz gate.

**Evidence:** Confirmed by experiment with the real kaz.run_command (kaz.py line 385), timeout 3 s. A child whose grandchild is still in its process tree returned after 3.9 s. A child that started a grandchild through a middle process that had already exited (taskkill /T follows parent links, so it does not find it) returned only after 25.2 s, exactly when the grandchild's sleep ended; with a server or daemon it never returns. A second fault on the same lines: a child that exits 0 at once but leaves a background process holding the pipe returned after 25.1 s with code None, so a passing check is reported as timed out, because communicate(timeout=...) waits for the pipe to close and not for the child. While it hangs, the run's lock stays held and every later command answers 'busy'. The commands are the owner's checks, but they run the worker's code (tests), so a test that leaves a background process behind triggers it. Availability only: nothing passes the gate because of it.

**Fix:** In kaz.run_command, stop reading the output through a pipe. Wrap the body in `with tempfile.TemporaryFile() as sink:` and pass stdout=sink (keep stderr=subprocess.STDOUT, stdin=DEVNULL). Replace `out, _ = child.communicate(timeout=timeout); code = child.returncode` with `code = child.wait(timeout=timeout)`. In the TimeoutExpired branch keep the taskkill / killpg call, then `try: child.wait(timeout=30)` / `except subprocess.TimeoutExpired: child.kill()` and set code = None. After that read the tail: `size = sink.seek(0, os.SEEK_END); sink.seek(max(0, size - 10000)); out = sink.read()` and return `code, out.decode('utf-8', 'replace')[-2500:].strip()` as now. A file does not wait for other holders, and it also ends keeping the whole output in memory. I ran this version against the same three cases: 4.1 s / None, 4.0 s / None, and 0.1 s / code 0, each with the output kept. (A Windows Job Object would also kill the stray process, but is a larger change; the file sink is enough to stop the hang.)

**Test:** New test in test_kaz.py: a helper script that starts `python -c "import time; time.sleep(20)"` through a middle process that exits, prints a line, then sleeps; call kaz.run_command with timeout=2 and assert it returns in under 10 s with code None and the printed line in the output. Second case: the script starts a background sleeper and exits 0; assert code == 0 and return in under 5 s.

## Finding 9 — real=True — low
**Claim:** run_git omits -c core.longpaths=true, so working-copy paths over 260 characters fail on a standard Windows installation.

**Evidence:** Confirmed. run_git (kaz.py line 255) passes only core.hooksPath, core.fsmonitor and core.quotePath; 'longpaths' appears nowhere in native/. This PC has Git 2.56.1.windows.1 with core.longpaths unset (and the Windows LongPathsEnabled registry value is 1, which Git does not read). Experiment: a project whose longest file path is 258 characters commits fine; in a working copy under <home>/work/T001-r1-<run>/review-1 the same file is 304 characters, and both kaz.Repo.export (checkout-index) and kaz.private_copy (checkout) stopped with Hold 'Git checkout failed: fatal: cannot create directory at ... Filename too long'. With core.longpaths=true supplied through the environment, both succeeded and the file was there. Severity low: it fails closed with a clear hold, nothing wrong is produced, and it needs a project with paths already near the limit plus a deeper home folder. The work folder adds about 30-45 characters to the home path (kaz.py line 686).

**Fix:** In kaz.run_git add `"-c", "core.longpaths=true"` to the fixed options in `cmd` (line 255); Git ignores the setting outside Windows. Because workers and the owner's check commands run their own git inside the copy, also set it in the copy: in kaz.private_copy, after the clone, `run_git(["config", "core.longpaths", "true"], cwd=str(folder))`. Limit to state in SETUP notes rather than code: Python's own file work and the project's tools still need Windows long paths enabled (LongPathsEnabled = 1), so a short home folder remains the advice.

**Test:** New test in test_kaz.py, Windows only (skipUnless os.name == 'nt'): build a repository under a short temp folder with one file whose relative path is about 200 characters, then call kaz.private_copy and kaz.Repo.export into a destination that makes the full path longer than 260 characters, and assert no Hold is raised and the file exists; skip when creating the long path fails with OSError (long paths not enabled in Windows).

## Finding 10 — real=True — low
**Claim:** When a worker ends without .kaz/result.json, kaz.py tells the Orchestrator to 'start it again with the same message', while INSTRUCTIONS.md section 4 says to run kaz failed.

**Evidence:** Confirmed by experiment (prepare, sent --ref child-1, gate with no result file). The answer was: note = "BUILD has not written .kaz/result.json. If it is still working, wait. If it has ended, start it again with the same message.", with worker.ref = child-1 and next = "Send worker_message to BUILD...". Source: Run.no_result, G:\GitHubRepos\KazT3\native\kaz.py lines 897-907. INSTRUCTIONS.md line 100 says for this note: "It ended: failed, reason ended without a result". INSTRUCTIONS.md is also inconsistent with itself: section 3 line 62 says "Ended or no such thread: delegate the worker in that answer", which agrees with the helper and not with line 100. Neither path lets ungated work through: both count a start and the gate still judges the result. The practical difference is that the helper's path (re-delegate, then sent with a new ref) goes through remember_worker, which has no starts limit, while kaz failed goes through hand_off, which does. test_kaz.py line 580 asserts the current wording ("start it again").

**Fix:** Make the helper say what INSTRUCTIONS.md section 4 says. In Run.no_result (kaz.py ~905) change the note to: f"{role.upper()} has not written {DESK}/{RESULT}. If it is still working, wait. If it has ended, run: kaz failed --run {state['run']} --role {role} --reason 'ended without a result'". In INSTRUCTIONS.md line 62 replace "Ended or no such thread: delegate the `worker` in that answer" with "Ended or no such thread: `kaz failed --run RUN --role ROLE --reason 'ended without a result'`, then delegate the `worker` of that answer". Update test_kaz.py line 580 to the new wording.

**Test:** In test_a_worker_that_never_answers_ends_with_the_owner: assert the note contains "kaz failed --run" and not "start it again"; check_advice already proves the named command and flags exist. Add: after gate with no result, run kaz failed with reason 'ended without a result' and assert the answer has a worker with empty ref and report worker_starts total is 2.

## Finding 10 — real=True — low
**Claim:** scout.py puts 'has not written' in outcome, not in note, and also says 'start it again with the same message'.

**Evidence:** G:\GitHubRepos\KazT3\native\scout.py lines 898-904, no_result: out_card(state, "SCOUT has not written .kaz/result.json.", note="If it is still working, wait. If it has ended, start it again with the same message."). test_scout.py line 397 asserts "has not written" in answer["outcome"]. INSTRUCTIONS.md line 100 keys its table row on a `note` "has not written ...", so for SCOUT the row does not match literally, and the note that is present gives the opposite advice (re-delegate instead of kaz failed). Wording mismatch only; scout.failed (lines 880-895) works without a result and enforces limits.starts.

**Fix:** In scout.no_result change the call to out_card(state, "SCOUT has not written .kaz/result.json.", note=f"SCOUT has not written .kaz/result.json. If it is still working, wait. If it has ended, run: kaz failed --run {state['run']} --role scout --reason 'ended without a result'"). Keep the outcome so test_scout.py line 397 still holds.

**Test:** In test_scout.py test_no_result_waits add: assertIn("has not written", answer["note"]) and assertIn("kaz failed --run", answer["note"]); then run that failed command and assert the answer has a worker with an empty ref.

## Finding 10 — real=True — low
**Claim:** INSTRUCTIONS.md section 10 says 'kaz resume ID; delegate the worker it returns', but resume returns no worker for unstarted, parked or result-ready runs.

**Evidence:** Confirmed by experiment against kaz.resume (kaz.py lines 1423-1445). Unstarted postponed task: answer is {outcome: Resumed, next: "Run: kaz next"}, no worker. Parked run: stage parked, "Resumed. It still waits for the owner: ...", no worker. Worker left a result before postpone: no worker, next "BUILD left a result before it was stopped. Run: kaz gate --run ...", plus cancel_worker. Only two cases return a worker: handoff never sent (worker with empty ref), and worker was out (new worker with empty ref, but next begins "Cancel this worker first ... kaz cancelled"). So line 201 is right in two of five cases and in one of those it skips the cancel step. Impact is small: rule "Start no worker unless an answer has one" (line 101) and the closing paragraph of section 10 ("then handle it as in section 4") lead a careful reader to the right action. It is a documentation fault, not a gate bypass.

**Fix:** INSTRUCTIONS.md line 201, change the right-hand cell to: "`kaz resume ID`; handle the answer as in section 4 (it may name a worker to cancel, a worker to delegate, or only a `next`)". No code change.

**Test:** Documentation only. Optional guard in test_kaz.py: a test that reads orchestrator/INSTRUCTIONS.md and asserts the Resume row does not contain "delegate the `worker` it returns". The helper's behaviour is already covered by test_a_resumed_task_gets_a_worker_that_can_be_started (line 1140) and the test at line 1990.

## Finding 10 — real=True — low
**Claim:** remember_worker counts restarts but does not enforce limits.starts.

**Evidence:** Confirmed by experiment with limits.starts = 2: prepare, then kaz sent six times with refs child-1..child-6. Every call answered "BUILD is working."; report worker_starts was {total: 6, T001: 6}; the run was not parked. Only the next kaz failed parked it ("The limit of 2 worker starts for one task was reached"). Source: kaz.py lines 1579-1599, `state["starts"] += restart` with no comparison to settings["limits"]["starts"]; the limit is checked only in Run.hand_off (line 868). In the flow the helper itself recommends (gate, no result, restart, sent), the separate `unanswered` counter parks after `limits.starts` empty gates, so starts can reach about twice the limit; without a gate between, it is unbounded. This is a cost guard only: each restarted worker gets the same brief and its result still passes the gate and review, so no unchecked work reaches a commit, brief or merge. Related gap, same kind: remember_module_worker (kaz.py 1685-1697) does not add a SCOUT restart to state["starts"] at all.

**Fix:** In remember_worker (kaz.py), inside `if worker["ref"] != ref:` after run.tell(...) and before run.commit(), add: `limit = run.settings["limits"]["starts"]`; `if restart and state["starts"] > limit: run.forget_worker(to_cancel=True); run.park(f"The limit of {limit} worker starts for one task was reached.", resume=role, why="starts"); run.commit(); return run_card(run.settings, run.record, state)`. The worker is already out when `sent` arrives, so the start must still be recorded; forget_worker(to_cancel=True) puts it in `cancel` so the card tells the Orchestrator to cancel it (`>` and not `>=`, because hand_off lets starts reach the limit). With the first fix of this finding (note says kaz failed) the normal path no longer reaches this branch. For SCOUT, in remember_module_worker add `state["starts"] = state.get("starts", 1) + restart` so scout.failed and scout.send_again see the true count.

**Test:** New test in test_kaz.py: write_settings(limits={"starts": 2}); prepare; sent --ref a; sent --ref b (answer stage build, "BUILD is working."); sent --ref c: assert_parked(answer, "limit of 2 worker starts") and answer["cancel_worker"] == {"role": "build", "worker_ref": "c"}. Existing test_worker_reference_is_kept_and_restarts_are_counted (line 669, default limit 10) must still pass.

## Finding 11 — real=False — none
**Claim:** TestsSection requires at least one check command although kaz.py treats checks as optional.

**Evidence:** The fact is true, but it is not a defect. panel_logic.test_problems (G:\GitHubRepos\KazT3\native\panel_logic.py lines 629-640) returns "Add at least one test command, so changes can be verified." for an empty list, and save_settings refuses to save with it. The helper accepts checks = [] (experiment: prepare answered "Ready for BUILD."). The window being stricter than the helper is the safe direction: with no check, the gate would pass work on size and area rules alone. Cargo, Go and Make projects are not blocked: kaz detect (kaz.py lines 2471-2478) fills in `cargo test`, `go test ./...` or `make test`, so the check list is not empty for them.

**Fix:** No change needed.

**Test:** 

## Finding 11 — real=True — low
**Claim:** The wizard text 'Without this command, fixes cannot pass' contradicts kaz.py when regression is None (Cargo, Go, Make).

**Evidence:** Text at G:\GitHubRepos\KazT3\native\panel.py lines 654-656. The helper does the opposite: needs_regression (kaz.py line 1890) is `task["kind"] in settings["require_regression_for"] and settings["regression"]`, so with no command no proof is demanded. Experiment: settings with regression = None, a task of kind fix, the change made with no new test and an empty regression_tests list: gate answered stage check, "The gate passed: 1 files, 2 lines. Ready for CHECK." detect() leaves regression None for Cargo, Go and Make (kaz.py 2471-2478), and test_problems accepts regression None while require_regression_for still shows ["fix"] ticked. So the owner reads that fixes are blocked without the command and sees the 'A new test must prove: fix' box ticked, while in fact fixes pass with no proving test. Nothing merges by itself in that state (delivery needs the PROVEN_BY_TEST evidence; the Guide text at panel_logic.py 2155-2157 says so correctly), and CHECK still reviews, so this is misleading wording, not a bypass.

**Fix:** panel.py TestsSection.build, subheading 'Command for single tests': replace the last sentence "Without this command, fixes cannot pass." with "Without this command no new test is demanded, whatever is ticked below, and nothing merges by itself." Optionally, in panel_logic.proposal or TestsSection.show_hints, add a note when checks exist and regression is None: "No command for single tests was recognised for this project. Fixes are then not asked to bring a failing test."

**Test:** test_panel.py: a test that reads the subheading text (or a constant moved to panel_logic, e.g. REGRESSION_HELP) and asserts "cannot pass" is absent and "no new test is demanded" is present. Behaviour proof on the helper side, test_kaz.py: write_settings(regression=None), fix task without a new test, assert gate answers stage check (documents what the text now says).

## Finding 11 — real=True — low
**Claim:** DeliverySection leaves 'origin' selected when the project has only remotes with other names.

**Evidence:** panel.py lines 988-990 set the combobox to block["remote"], whose default is "origin" (panel_logic.default_delivery, line 531). DeliverySection.look (lines 1085-1090) picks the first real remote only when the field is empty, which it never is. Experiment with a repository whose only remote is `upstream`: remote_list = [('upstream', ...)], chosen stays "origin", remote_state returns ("needs_you", "The project has no remote called “origin”. Choose one from the list."), and delivery_problems returns [] so the settings save with a remote that does not exist. The owner is warned by the amber line under the field, so this is not silent, but the section reports no problem and the first publish would fail at the push.

**Fix:** panel.py DeliverySection.look: replace `if self.remotes and self.remote.get() == "":` with `names = [name for name, _ in self.remotes]` and `if names and self.remote.get() not in names and (len(names) == 1 or self.remote.get() in ("", "origin") and "delivery" not in self.cfg): self.remote.set(names[0])`. Simpler and enough: `if names and self.remote.get() not in names: self.remote.set(names[0])` (the list is readonly, so a name not in it can never be right). Also make it a reported problem: in DeliverySection.problems return `logic.delivery_problems(self.cfg) + ([text] if self.remotes and tone == "needs_you" else [])` using logic.remote_state(self.remotes, block remote). Keep 'no remote at all' allowed, since publishing-off is a supported state.

**Test:** test_panel.py, next to test_remotes_are_listed_without_their_secrets (line 428): move the choice into a pure function, e.g. logic.chosen_remote(remotes, saved) and assert chosen_remote([("upstream", url)], "origin") == "upstream", chosen_remote([("origin", u), ("fork", u)], "fork") == "fork", chosen_remote([], "origin") == "origin".

## Finding 11 — real=True — low
**Claim:** add_provider_instance writes one global kazOrchestrator instance, which breaks the several-projects setup the Guide tab recommends.

**Evidence:** panel_logic.py line 37: CLEAN_INSTANCE = "kazOrchestrator", one fixed id. provider_entry (lines 1925-1934) binds it to one home through launchArgs `--append-system-prompt-file "<home>/orchestrator.md"`, and that file carries `--settings <home>/settings.json`. Experiment with two home folders and one T3 settings file: after adding for home 1, provider_state(home1) = ready and provider_state(home2) = other; add_provider_instance for home 2 raised "T3 already has an instance called kazOrchestrator. Nothing was changed." The step text for 'other' (lines 2255-2257) tells the owner to correct the instance in T3 with the copied values, which re-points it to home 2 and turns home 1 into 'other'. The Guide (lines 2071-2073) promises for a second setup: "it gets its own folder, list and record, and this one stays as it is". So two setups cannot both have a working clean Orchestrator, and after re-pointing, an Orchestrator session opened in the first project's T3 project gets the second project's instructions and helper command line. The window does show 'needs you' for the setup that lost the instance, so it is visible, not silent.

**Fix:** Give each home its own instance. In panel_logic.py add `def clean_instance(env, home)`: return CLEAN_INSTANCE when T3 has no such instance or provider_state says it points at this home; otherwise return f"{CLEAN_INSTANCE}-{hashlib.sha1(os.path.normcase(str(Path(home))).encode()).hexdigest()[:6]}". Use it in add_provider_instance (key and the 'already has' check), provider_state, provider_entry's displayName (append the project folder name), and the copy_provider action in panel.py; make uses_clean_profile and the CLEAN_INSTANCE checks in role_problems / default roles (lines 299-304, 352, 365, 402) accept any id that starts with CLEAN_INSTANCE; store the id in roles.orchestrator.instanceId when it is added. Smallest stop-gap if that is too much now: keep one id, and change the two texts to say the truth: Guide project step: "...make a second setup. T3 has one KazT3 Orchestrator instance, which serves one setup at a time: point it at the setup you work with (Orchestrator step, Copy the values)."

**Test:** test_panel.py, beside test_adding_the_provider_is_a_dry_run_until_applied (line 778): add the instance for home 1, then for home 2 with apply=True; assert no SetupError, both ids are in providerInstances, provider_state(env, h1, profile) == "ready" and provider_state(env, h2, profile) == "ready", and each entry's launchArgs names its own home's orchestrator.md.

## Finding 11 — real=True — low
**Claim:** add_provider_instance edits ~/.t3/userdata/settings.json directly, with no warning or check that T3 is running, so a running T3 may overwrite it.

**Evidence:** Confirmed only as far as the code goes: add_provider_instance (panel_logic.py lines 1937-1963) reads the file, keeps a dated .bak copy, and replaces the whole file through write_atomic. There is no check for a running T3, and neither the preview text ("Nothing else in T3 changes, and a copy of the file is kept beside it.") nor the success message in panel.py line 1478 ("Added. It appears in T3 under Settings, then Providers.") mentions closing or restarting T3; a search of panel.py, panel_logic.py and the orchestrator docs found no such advice. Not confirmed: whether T3 keeps its settings in memory and writes them back over the change, or needs a restart to see the new instance. That cannot be settled without the live T3 app. If T3 does overwrite, the loss is visible and repairable: the Orchestrator step falls back to 'absent' and offers 'Add it to T3' again, and the .bak copy exists. No worker output is involved.

**Fix:** panel_logic.add_provider_instance: add to the `change` text, before the JSON: "Close T3 before you confirm, and start it again afterwards: an open T3 may not see the change, or may write its own settings back over it." panel.py line 1478: change the message to "Added. Start T3 again; it then appears under Settings, then Providers." Optional guard in the apply branch: read the file once more just before writing and raise SetupError("T3's settings changed while you were deciding. Nothing was changed; try again.") if its bytes differ from what the preview call showed (pass the preview's bytes or their hash in).

**Test:** test_panel.py test_adding_the_provider_is_a_dry_run_until_applied: assert "Close T3" is in the text returned by add_provider_instance(env, home, profile). If the guard is added: call the preview, change the T3 settings file, then call apply with the preview's hash and assert SetupError and that the file is unchanged.

