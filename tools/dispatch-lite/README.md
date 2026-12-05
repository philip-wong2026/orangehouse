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

=== 14. Task list and append-only ledger summary ===
T-001  done      attempt=1/2  worker=alpha-backup  reviewer=text-main  redflags=0  Generate quota summary report
T-002  stopped   attempt=2/2  worker=alpha-backup  reviewer=text-main  redflags=0  Verify edge-case parser output
T-003  queued    attempt=0/2  worker=-  reviewer=-  redflags=2  Summarize a secret file
T-004  done      attempt=1/2  worker=alpha-main  reviewer=text-main  redflags=0  Buy a test domain
T-005  working   attempt=1/2  worker=alpha-main  reviewer=-  redflags=0  Local report only
Append-only ledger file: /tmp/dispatch-lite-demo-xxxxxxxx/tasks.jsonl (27 events)

Demo completed successfully.
```

Expected summary from `python3 -B -m unittest discover -s tests -v`:

```text
Ran 29 tests in 5.5s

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
  |                   |
  |                   +-> queued   (fail verdict while attempt < max_attempts)
  |                   +-> stopped  (fail verdict at max_attempts, or unclear verdict)
  +-> stopped  (strong-matter gate: keyword matched, not yet approved)
stopped -> queued  (approve --action resume)
```

Illegal transitions fail with exit code 2 and leave the ledger unchanged. Red flags, strong-matter hits, and approvals are ledger events too, visible in `show`.

## Doomed-task precheck (red flags)

`new` runs a precheck that flags problems without rejecting the task. New optional fields: `--description`, `--read-file` (repeatable), `--artifact-path`, `--worker`. Three flag kinds:

- Forbidden read: a `--read-file` entry or the description references a `sandbox.forbidden_read` prefix (blocking).
- Text-only line missing inputs: the intended pool is marked `text_only`, the task declares no `--read-file`, yet the description mentions file paths (blocking; rechecked against the actual pool at `start`, and cleared automatically if a non-text pool runs it).
- Artifact parent directory missing (auto-fixable: `start` creates the directory and records the fix).

At `start`, unresolved blocking flags refuse the start with an explanation; auto-fixable flags are fixed on the spot. Flags show up in `show` and as a `redflags=` count in `list`.

## Strong-matter gate and approval channel

`strong_matter.keywords` lists strong-matter terms (spending, registration, login, publishing, deletion, network changes, and Chinese equivalents); `negation_window` controls how far back negation tokens （不/没/禁止/别/不用， "not", "never", ...) suppress a hit, so "不花钱" (do not spend) is not strong matter. A strong-matter task is moved to `stopped` at `start` and can only continue through approval:

```bash
python3 -B dispatch.py approve T-004 --action resume   # requeue and proceed
python3 -B dispatch.py approve T-004 --action stop     # confirm termination
```

Approvals record channel (default `cli`) and time; `resume` grants one extra attempt when attempts are exhausted. Ordinary `start` cannot bypass the gate. The CLI channel is the fallback for button approvals; record a different `--channel` when wiring a chat button.

## Sandbox config

`sandbox.allowed_write_roots` lists roots where delivered artifacts may live; `deliver` rejects artifacts outside them (empty list means unrestricted). `sandbox.forbidden_read` lists read-forbidden prefixes used by the precheck. Relative paths resolve against the config directory. The example config allows writes under its own directory and forbids `secrets/`, `private/`, and `~/.ssh/`.

## Patrol diagnosis

`patrol` scans `stopped` and repeatedly failed tasks and reports a rule-based diagnosis with a suggested action (await approval / narrow and redispatch / switch line). It never changes state and never calls a model.

## Wiring real worker lines

The adapter contract is unchanged: print one JSON object on stdout. Official CLIs such as `claude -p` or `codex exec` have their own output formats, so put a thin wrapper script in between that calls the official program, writes outputs to `--out-dir`, and prints `{"artifact_path": ..., "raw_output_path": ..., "summary": ...}`. The `official-cli-example` pool in `config.example.json` shows this shape (its quota file is intentionally missing, so it stays `unknown` and is never dispatched by accident). Mark text-only model lines (text in, text out, cannot open files) with `"text_only": true` so the precheck can catch tasks that forgot to declare their input files.

## Commands

| Command | Rule enforced |
| --- | --- |
| `new --title ... --criteria ... [--description ...] [--read-file PATH] [--artifact-path PATH] [--worker POOL]` | Requires concrete, verifiable acceptance criteria; rejects blank or vague boilerplate. Runs the doomed-task precheck and strong-matter detection at creation: problems become red flags in the ledger, the task is still created. |
| `pick [--task ID]` | Reads each pool's quota JSON. Unreadable files become `unknown` (never treated as `0` or `100`). Pools below `stop_line` or `unknown` are skipped. Picks the eligible pool with the highest remaining percentage. |
| `start <ID> [--worker POOL] [--run-adapter]` | Passes three gates before `queued -> working`: pool quota eligible, red-flag gate (blocking flags refuse, auto-fixable flags are fixed), strong-matter gate (strong tasks move to `stopped` for approval). Optional `--run-adapter` runs the pool's `worker_command`. |
| `deliver <ID> --artifact PATH --raw-output FILE` | Moves `working -> review`. Rejects missing, non-existent, or empty artifact/raw-output inputs, rejects artifacts outside sandbox write roots when configured, and records a SHA-256 hash of the raw output. |
| `review-pick <ID> [--run-adapter]` | Picks an eligible reviewer whose `family` differs from the worker's `family`. A model family can never review its own work. |
| `verdict <ID> --result pass\|fail\|unclear --note ...` | Re-verifies reviewer family isolation. `pass` moves to `done`; `fail` returns to `queued` until `max_attempts`, then moves to `stopped`; `unclear` moves to `stopped` for human review. |
| `approve <ID> --action resume\|stop [--channel NAME] [--note ...]` | Approval channel for `stopped` tasks. `resume` requeues (granting one extra attempt when exhausted, and lifting the strong-matter gate); `stop` confirms termination. Channel and time are recorded. |
| `patrol [--json]` | Diagnoses `stopped` and repeatedly failed tasks with suggested actions. Report only, no state changes. |
| `show <ID> [--json]` | Prints current task state, red flags, strong-matter status, and its full append-only event log. |
| `list [--status STATUS] [--json]` | Lists all tasks in the ledger, with optional status filtering and open red-flag counts. |

## Files

- `dispatch.py`: CLI entry point and core library.
- `config.example.json`: Sample pool definitions pointing at `quotas/` and the mock adapters.
- `quotas/`: Sample quota JSON files (`alpha-main`, `alpha-backup`, `beta-main`, `gamma-main`, `text-main`; `delta-unknown.json` and `official-cli-example.json` are omitted on purpose to demonstrate `unknown` handling).
- `fake_worker.py`: Fixed-output local mock worker adapter.
- `fake_reviewer.py`: Fixed-output local mock reviewer adapter.
- `demo.py`: Self-contained offline walkthrough using a fresh temporary directory per run.
- `tests/test_dispatch.py`: Unit and CLI integration test suite.
- `tests/test_overhaul.py`: Strong-matter gate, precheck, sandbox, approval, and patrol tests.
- `tests/test_fresh_copy.py`: Copies `tools/dispatch-lite/` into a separate temporary directory and runs `demo.py` and `unittest` from there.
