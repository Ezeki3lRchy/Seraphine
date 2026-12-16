# Seraphine session coordination

Seraphine uses the project state format from the `rcc-repo` skill.
Only the state and review rules from Template R apply here.
Keep the existing application, tests, tools, release workflows and documentation in their current directories.

State upkeep requirement: R1

## Find the shared record

Run `git worktree list --porcelain` and use the first `worktree` path as the primary checkout.
Include the primary path and item ID in every assignment because older linked branches may lack the pointer in `AGENTS.md`.
Read its `4_Docs/PROJECT_STATE.md` and this file, including when working from a different checkout.
The manager named there is the only writer of the active record and its monthly archives.
Both stay local because the record contains private session identifiers, user quotes and machine paths.
A manager can start a new record in a fresh clone from `assets/template-r/4_Docs/PROJECT_STATE.md` in the `rcc-repo` skill.
If an existing team’s record is inaccessible, ask the manager for the current assignment before changing shared paths.

## Coordinate changes

1. The manager assigns each item an ID and records its worker, worktree, base commit, intended files, dependencies and next check.
2. Each worker uses its assigned worktree and reads the other claims before editing.
   Report a new overlap to the manager before expanding scope.
   Workers reply in their own threads with the ID, branch, HEAD, changed paths including untracked files, checks, blockers and next action.
3. The manager reads those replies, verifies them against Git and the relevant PR or run, then updates the existing point in English.
   Keep user quotes in their original language.
   Refresh on handoff, a change of scope, a check result or a release transition.
   The record is a coordination aid and provides no file locks or publishing permissions.
4. For overlapping edits, the manager names one integrator and orders the handoffs.
   Compare both diffs with the common base and recheck against current `origin/main` before integration.
   Merge translation sources first, regenerate each affected `.qm` once from the combined `.ts` and verify the result.
   Coordinate `VERSION`, the release notice and the previous package baseline before any authorized release.
5. A reviewer who did not make the change checks the implementation and evidence against the agreed outcome.
   Keep completed changes in section 3 pending review and external dependencies in section 6 with the result and its provider.
   On verification, move the full block to `4_Docs/archive/PROJECT_STATE_YYYY-MM.md` and keep the dated index entry in section 4.
   A worker report or CI result alone does not close an item.

## Check the record

Use the checker path in the active record.
If it is absent, copy `scripts/check_project_state.py` from the pinned `rcc-repo` skill to the manager workspace and record its location.
Verify its Git blob with `git hash-object --no-filters <checker>` before execution.
The expected value is `42642354930b7626d5db1e4908d51d9afd45386e`.

Use the absolute script path wherever `<checker>` appears, quoting it if it contains spaces.
Run these commands from the primary checkout with Python 3.12.

```text
python -I -B -X utf8 <checker> --questions 4_Docs/PROJECT_STATE.md
python -I -B -X utf8 <checker> 4_Docs/PROJECT_STATE.md
python -I -B -X utf8 <checker> --report R1 4_Docs/PROJECT_STATE.md
```

At session start, the manager reviews open questions and presents only genuine unresolved decisions to the user.
Run the full check after every state change, fix findings at their source and rerun the question list.
Use the relevant requirement ID for the report.
Check location, ownership and the status wording against live evidence separately.
When transferring responsibility, the outgoing manager records the successor and stops writing before the successor takes over.
