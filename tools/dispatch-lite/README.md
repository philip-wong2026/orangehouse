# dispatch-lite

AI agents forget dispatch rules, quota limits, and review isolation; this local program enforces them in an append-only task ledger.

## Quick start

From `tools/dispatch-lite/` (Python 3.9+ standard library only, no network calls):

```bash
cd tools/dispatch-lite
python3 -B demo.py
python3 -B -m unittest discover -s tests -v
```

Expected output from `python3 -B demo.py` (paths inside the temporary workspace vary per run):

```text
Demo workspace (fresh temp dir): /tmp/dispatch-lite-demo-xxxxxxxx

=== 1. Reject vague acceptance criteria ===
Exit code: 2
ERROR: Criteria #1 rejected as vague boilerplate: 'looks good'. State a verifiable check (exit code, file path, test result, or exact output).

=== 2. Create task T-001 with concrete criteria ===
Task: T-001 [queued]
  Title:    Generate quota summary report
  Attempts: 0/2 (fails: 0)
  Worker:   - (-)
  Reviewer: - (-)
  Criteria:
    - Output file contains all 4 pool statuses and exits with code 0.

=== 3. Pick worker by quota (skipping below-stop-line and unknown) ===
Selected worker: alpha-backup (family=family-a, remaining=95.00%, stop_line=20.00%)
  Task: T-001
  Candidates:
    - alpha-main (family-a): status=eligible, remaining=80.00%, stop_line=20.00% | eligible (80.00% >= stop line 20.00%)
    - alpha-backup (family-a): status=eligible, remaining=95.00%, stop_line=20.00% | eligible (95.00% >= stop line 20.00%)
    - beta-main (family-b): status=eligible, remaining=60.00%, stop_line=20.00% | eligible (60.00% >= stop line 20.00%)
    - gamma-main (family-c): status=below_stop_line, remaining=12.00%, stop_line=20.00% | remaining 12.00% is below stop line 20.00%
    - delta-unknown (family-d): status=unknown, remaining=unknown, stop_line=20.00% | quota file unreadable or missing (not treated as 0 or 100)
...
=== 8. Retry on fail, then stop for human at max_attempts=2 (T-002) ===
Attempt 1 fail verdict -> status=queued (fails=1/2)
Attempt 2 fail verdict -> status=stopped (fails=2/2)
Stop reason: Reached max attempts (2/2) after fail verdict; stopped for human decision.

=== 9. Reject illegal transition (start on done task) ===
Exit code: 2 | ERROR: Illegal state transition on 'start': done -> working.

...
=== 11. Precheck red flag blocks start (T-003 reads a forbidden path) ===
  RedFlag:  [OPEN/blocking] forbidden_read: read file 'secrets/key.txt' matches forbidden prefix 'secrets/'
Start exit code: 2 | ERROR: Start refused by red-flag gate for T-003: ...

=== 12. Strong-matter gate + approve resume (T-004) ===
Start exit code: 2 | ERROR: Strong-matter gate: matched [花钱]; stopped for approval. Run 'approve T-004 --action resume' to continue.
Task: T-004 [queued]
  Strong:   花钱 (approved)
T-004 started after approval; adapter artifact: /tmp/dispatch-lite-demo-xxxxxxxx/work-T-004-a1/T-004-attempt-1-artifact.md

=== 13. Negation is not strong matter (T-005) + patrol diagnosis ===
T-002  [stopped]  Attempts exhausted after fail verdicts.
  Suggestion: switch_line | Approve resume to grant one more attempt ...

=== 14. Routing decision, evidence pack, verification stamp (T-006) ===
Picked: alpha-backup (text-main rerouted by capability gate)
Routing steps: quota=[...] strong_hit=False required=['code', 'local'] reroute={...}
Evidence pack: /tmp/dispatch-lite-demo-xxxxxxxx/evidence/T-006-attempt-1.json (11 history events)
Verification stamp: by=text-main tier=independent_review not_verified=[...]

=== 15. Installer queue (T-007) ===
Unreviewed install refused: ERROR: Install refused for T-007: status 'queued' has not passed review.
Target now: new version
Backup kept: ['app.txt.bak-...-T-007']

=== 16. Gate report ===
Gate report: no observations recorded.

=== 17. Task list and append-only ledger summary ===
T-001  done      attempt=1/2  worker=alpha-backup  reviewer=text-main  redflags=0  Generate quota summary report
T-002  stopped   attempt=2/2  worker=alpha-backup  reviewer=text-main  redflags=0  Verify edge-case parser output
T-003  queued    attempt=0/2  worker=-  reviewer=-  redflags=2  Summarize a secret file
T-004  done      attempt=1/2  worker=alpha-main  reviewer=text-main  redflags=0  Buy a test domain
T-005  working   attempt=1/2  worker=alpha-main  reviewer=-  redflags=0  Local report only
T-006  done      attempt=1/2  worker=alpha-backup  reviewer=text-main  redflags=0  Record simulator run
T-007  done      attempt=1/2  worker=alpha-main  reviewer=text-main  redflags=0  Install app update
Append-only ledger file: /tmp/dispatch-lite-demo-xxxxxxxx/tasks.jsonl (79 events)

Demo completed successfully.
```

Expected summary from `python3 -B -m unittest discover -s tests -v`:

```text
Ran 59 tests in 9.6s

OK
```

You can also inspect pool selection directly with the bundled example config and quota files:

```bash
python3 -B dispatch.py pick --config config.example.json
```

## Hard security rule

This tool only invokes configured official local CLI programs (or the bundled mock adapters in offline mode). It never reads, stores, or forwards login keys, session cookies, or API tokens:

- Config files containing credential keys (`api_key`, `token`, `secret`, `password`, `cookie`, `credential`, `authorization`) are rejected on load.
- Adapter subprocesses receive a sanitized environment with credential-like variables removed.
- The bundled adapters are offline mocks by default. To use real models, point your own config at official vendor CLIs (see "Wiring real worker lines" below); those programs manage their own login state and this tool never touches credentials.

## Fixed state machine and ledger rules

Tasks live in a single local JSONL ledger file (`tasks.jsonl` by default). Every write appends one immutable JSON event line; past lines are never modified or deleted.

```text
queued -> working -> review -> done
  |          |         |
  |          |         +-> queued   (fail verdict while attempts remain)
  |          |         +-> stopped  (fail at max_attempts, same-cause stop, or unclear verdict)
  |          +-> stopped  (cheap check: adapter exit 0 with no output)
  +-> stopped  (strong-matter gate: keyword matched, not yet approved)
stopped -> queued  (approve --action resume; same-cause stops need --change-note)
```

Illegal transitions fail with exit code 2 and leave the ledger unchanged. Red flags, strong-matter hits, approvals, routing decisions, cheap checks, evidence packs, stop notifications, and install results are ledger events too, visible in `show`.

## Four-step routing

`pick` and reviewer selection run four recorded steps — quota, strong matter, capability, allocate — and the whole decision lands in the ledger (`routing_decision` event, also printed with `--json`):

1. **Quota**: every pool's quota JSON is read. `remaining_pct` (or `remaining`/`limit`) drives the stop line; optional `weekly_remaining_pct` and `five_hour_remaining_pct` feed the tiers and guard lines below; unreadable files stay `unknown` (never 0, never 100). With `routing.quota_stale_minutes` set (the example config uses 15), readings older than the budget are judged conservatively as not eligible.
2. **Strong matter**: judged before allocation, so a strong task is flagged in the decision even though the stop itself happens at `start`.
3. **Capability**: pools declare `capabilities` (`text`, `code`, `local`, `install`). A task's required set comes from `--kind` (`text`/`code`/`install`), explicit `--needs`, and local-machine wording (simulator, screen recording, GUI — negation-aware, so "不需要模拟器" does not force a local pool). Pools missing a required capability are dropped; text work prefers text-only pools; a reroute away from the intended pool is recorded with the missing capabilities and the keyword that triggered it.
4. **Allocate**: among the survivors, `routing.allocation` picks by highest remaining quota (`quota`, default) or by pool priority (`priority`). Weekly tiers cap daily creations: weekly usage under 60% is uncapped, 60%+ caps at 30 tasks/day, 85%+ at 15/day (configurable via `routing.weekly_daily_tiers`). The five-hour window only carries guard lines: at 65% used, new background starts pause (`guard_limited`; reviewer picks still allowed); at 80% used, the pool stops entirely.

## Evidence packs and verification stamps

`review-pick` writes an evidence pack (`evidence/<task>-attempt-<n>.json` next to the ledger) containing the artifact references plus the task's full recorded history: red flags and their fixes, routing decisions, gate observations, cheap checks, stops and dispositions, and prior verdicts. Reviewer commands receive it via the `{evidence_pack_path}` placeholder, so review judges the delivery against its history, not the artifact alone.

When a task reaches a terminal state it carries a verification stamp: who verified, what was verified, and what was **not** verified (anything unchecked is written as not verified). Passing review stamps tier `independent_review`; human-closed or failed tasks stamp `not_verified` with every criterion listed. Terminal tasks from older ledgers get a backfilled stamp on `show`, marked `backfilled`.

## Cheap checks and the same-cause stop

Programmatic checks that need no model judgment run at `start`, after adapter runs, and at `deliver`, and are recorded as `cheap_checks` events:

- artifact exists and is non-empty; raw output exists and is non-empty;
- an adapter that exits 0 must have produced non-empty output — a clean exit with no files stops the task as a zero-output fake completion;
- the worker pool's quota reading is not below its guard line;
- a strong-matter task carries a stop record before it may proceed.

Repeated failure has a second brake besides `max_attempts`: three consecutive fail verdicts with the same cause (`routing.same_cause_stop_rounds`, default 3) stop the task and disable auto-reopen. Reopening requires `approve --action resume --change-note "..."` stating what will change.

## Stop disposition channel

Every stop writes a `stop_notified` trace next to the `task_stopped` event, and every `approve` records a disposition (action, channel, note, change note). `patrol` flags any stop whose latest stop has no disposition after it as a `stop_without_disposition` anomaly — a stop nobody dispositioned is treated as a defect, not a resting state. Wire the notification trace to your own chat or issue tracker; the ledger keeps the audit chain either way.

## Installer queue

Work that changes live files goes through a separate install step instead of writing formal locations directly. Create the task with `--kind install --install-from <staging> --install-to <target>`, let it pass review like any task, then run `install <ID>`: the installer refuses tasks that have not passed review, backs up every target file (`<name>.bak-<timestamp>-<task>`), copies the staged files into place, runs the formal-position test (`--test-command` or config `install.test_command`, with `{task_id}`/`{target_root}` placeholders), and rolls back to the backups when the test fails. Installed, rolled-back, and refused outcomes are all recorded. Unattended worker lines must register both their output directory and the staging directory in their workspace, or their confirmation layer aborts the run before files land.

## Gate observation mode

New gates can be measured before they go live: set `gates.strong_matter` or `gates.routing` to `observe` and the gate judges and records what it *would* have blocked (`gate_observation` events, once per task and gate) while work proceeds. `gate-report` scores the observations against eventual outcomes: would-block tasks that later passed review are candidate false alarms; failed tasks no gate would have blocked are candidate misses. Promote a gate to `enforce` only when both counts look acceptable. Same-family review isolation is never relaxed by observation mode.

## Doomed-task precheck (red flags)

`new` runs a precheck that flags problems without rejecting the task. New optional fields: `--description`, `--read-file` (repeatable), `--artifact-path`, `--worker`. Three flag kinds:

- Forbidden read: a `--read-file` entry or the description references a `sandbox.forbidden_read` prefix (blocking).
- Text-only line missing inputs: the intended pool is marked `text_only`, the task declares no `--read-file`, yet the description mentions file paths (blocking; rechecked against the actual pool at `start`, and cleared automatically if a non-text pool runs it).
- Artifact parent directory missing (auto-fixable: `start` creates the directory and records the fix).

At `start`, unresolved blocking flags refuse the start with an explanation; auto-fixable flags are fixed on the spot. Flags show up in `show` and as a `redflags=` count in `list`.

## Strong-matter gate and approval channel

`strong_matter.keywords` lists strong-matter terms (spending, registration, login, publishing, deletion, network changes, and Chinese equivalents). Negation is interval-based, not a fixed look-back window: a negation token governs the text after it until a clause break or a turn/sequence word, parallel lists stay negated item by item ("不涉及账号、付费与对外发布" negates all three), double negations affirm ("不得不花钱" counts), and a keyword followed by a guard predicate ("密钥库保持禁读", "涉及密钥的单按类排除") describes a guard rather than an action. Deletion routed through a recycle bin or trash does not count as destructive ("清空回收站" and "不走回收站" still do). Judgement is per-field: a negation in the title never covers a keyword in the description. One judgement feeds creation, routing, claiming, and cheap checks alike, so negation coverage reaches every layer. `negation_window` sets the per-item span floor. A strong-matter task is moved to `stopped` at `start` and can only continue through approval:

```bash
python3 -B dispatch.py approve T-004 --action resume   # requeue and proceed
python3 -B dispatch.py approve T-004 --action stop     # confirm termination
```

Approvals record channel (default `cli`) and time; `resume` grants one extra attempt when attempts are exhausted. Ordinary `start` cannot bypass the gate. The CLI channel is the fallback for button approvals; record a different `--channel` when wiring a chat button.

## Sandbox config

`sandbox.allowed_write_roots` lists roots where delivered artifacts may live; `deliver` rejects artifacts outside them (empty list means unrestricted). `sandbox.forbidden_read` lists read-forbidden prefixes used by the precheck. Relative paths resolve against the config directory. The example config allows writes under its own directory and forbids `secrets/`, `private/`, and `~/.ssh/`.

## Patrol diagnosis

`patrol` scans `stopped` and repeatedly failed tasks and reports a rule-based diagnosis with a suggested action (await approval / narrow and redispatch / switch line / reopen with change), plus anomalies such as stops without a disposition. It never changes state and never calls a model.

## Known limitations

- Negation handling covers Chinese interval logic and common English negations; exotic phrasings can still slip either way. The production system this code was synced from extended negation coverage to its routing and claim layers on 2026-12-07, with the negation sample released and the true strong-matter sample still blocked in live runs; the corpus and boundary cases live in `tests/test_negation_layers.py`. Prefer explicit boundary wording ("范围之外的事一律不做") in task text over keyword negations.
- The daily cap counts tasks created per UTC day against the highest reported weekly usage; it is a creation brake, not a spend meter.
- The installer places files and runs one test command; it does not manage services, migrations, or multi-step releases.

## Wiring real worker lines

The adapter contract is unchanged: print one JSON object on stdout. Official CLIs such as `claude -p` or `codex exec` have their own output formats, so put a thin wrapper script in between that calls the official program, writes outputs to `--out-dir`, and prints `{"artifact_path": ..., "raw_output_path": ..., "summary": ...}`. The `official-cli-example` pool in `config.example.json` shows this shape (its quota file is intentionally missing, so it stays `unknown` and is never dispatched by accident). Mark text-only model lines (text in, text out, cannot open files) with `"text_only": true` so the precheck can catch tasks that forgot to declare their input files.

## Commands

| Command | Rule enforced |
| --- | --- |
| `new --title ... --criteria ... [--description ...] [--read-file PATH] [--artifact-path PATH] [--worker POOL] [--kind text\|code\|install] [--needs CAP] [--install-from DIR --install-to DIR]` | Requires concrete, verifiable acceptance criteria; rejects blank or vague boilerplate. Runs the doomed-task precheck and strong-matter detection at creation: problems become red flags in the ledger, the task is still created. |
| `pick [--task ID]` | Four-step routing (quota, strong matter, capability, allocate) with the decision recorded in the ledger. Unreadable quota files become `unknown` (never `0` or `100`); pools below the stop line, past the five-hour full-stop line, stale, or missing a required capability are skipped; the weekly-tier daily cap can refuse allocation. |
| `start <ID> [--worker POOL] [--run-adapter]` | Passes the gates before `queued -> working`: pool quota eligible, red-flag gate (blocking flags refuse, auto-fixable flags are fixed), capability gate, strong-matter gate (strong tasks move to `stopped` for approval; observe mode records and proceeds), and start cheap checks. Optional `--run-adapter` runs the pool's `worker_command`; exit 0 with no output stops the task as a fake completion. |
| `deliver <ID> --artifact PATH --raw-output FILE` | Moves `working -> review`. Rejects missing, non-existent, or empty artifact/raw-output inputs, rejects artifacts outside sandbox write roots when configured, records deliver cheap checks and a SHA-256 hash of the raw output. |
| `review-pick <ID> [--run-adapter]` | Picks an eligible reviewer whose `family` differs from the worker's `family` and writes the evidence pack (artifact + full task history) for the reviewer. A model family can never review its own work. |
| `verdict <ID> --result pass\|fail\|unclear --note ...` | Re-verifies reviewer family isolation. `pass` moves to `done` with a verification stamp; `fail` returns to `queued` until `max_attempts` or the same-cause stop threshold, then moves to `stopped`; `unclear` moves to `stopped` for human review. |
| `approve <ID> --action resume\|stop [--channel NAME] [--note ...] [--change-note ...]` | Approval and stop-disposition channel for `stopped` tasks. `resume` requeues (granting one extra attempt when exhausted, and lifting the strong-matter gate; same-cause stops require `--change-note`); `stop` confirms termination and stamps the task not verified. Channel, time, and disposition are recorded. |
| `install <ID> [--test-command CMD]` | Installer queue step for `--kind install` tasks in `done`: backs up targets, places staged files, runs the formal-position test, rolls back on failure. Unreviewed tasks are refused. |
| `gate-report [--json]` | Observation-mode scoreboard: would-block counts per gate, candidate false alarms, candidate misses. Report only. |
| `patrol [--json]` | Diagnoses `stopped` and repeatedly failed tasks with suggested actions and anomalies (including stops without a disposition). Report only, no state changes. |
| `show <ID> [--json]` | Prints current task state, red flags, strong-matter status, verification stamp, and its full append-only event log. |
| `list [--status STATUS] [--json]` | Lists all tasks in the ledger, with optional status filtering and open red-flag counts. |

## Files

- `dispatch.py`: CLI entry point and core library.
- `config.example.json`: Sample pool definitions pointing at `quotas/` and the mock adapters.
- `quotas/`: Sample quota JSON files (`alpha-main`, `alpha-backup`, `beta-main`, `gamma-main`, `text-main`; `delta-unknown.json` and `official-cli-example.json` are omitted on purpose to demonstrate `unknown` handling). Samples carry weekly and five-hour fields but no `updated_at`, so the example never goes stale; real quota writers should stamp `updated_at` and let `routing.quota_stale_minutes` judge old readings conservatively.
- `fake_worker.py`: Fixed-output local mock worker adapter.
- `fake_reviewer.py`: Fixed-output local mock reviewer adapter.
- `demo.py`: Self-contained offline walkthrough using a fresh temporary directory per run.
- `tests/test_dispatch.py`: Unit and CLI integration test suite.
- `tests/test_overhaul.py`: Strong-matter gate, precheck, sandbox, approval, and patrol tests.
- `tests/test_sync_1207.py`: Four-step routing, evidence packs, cheap checks, same-cause stop, stop dispositions, installer queue, verification stamps, observation mode, and negation-interval tests.
- `tests/test_incidents.py`: Fixed incident exam set — strong-matter miss, quota-blind routing, zero-output fake completion, evidence handoff, undispositioned stop, negation false positive — each with its expected outcome.
- `tests/test_negation_layers.py`: Negation coverage across layers — exclusion guard predicates, cross-comma guards, the recycle-bin guard, and per-field isolation, with a corpus aligned to the production cheap check.
- `tests/test_fresh_copy.py`: Copies `tools/dispatch-lite/` into a separate temporary directory and runs `demo.py` and `unittest` from there.
