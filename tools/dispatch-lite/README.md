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

=== 10. Task list and append-only ledger summary ===
T-001  done      attempt=1/2  worker=alpha-backup  reviewer=beta-main  Generate quota summary report
T-002  stopped   attempt=2/2  worker=alpha-backup  reviewer=beta-main  Verify edge-case parser output
Append-only ledger file: /tmp/dispatch-lite-demo-xxxxxxxx/tasks.jsonl (17 events)

Demo completed successfully.
```

Expected summary from `python3 -B -m unittest discover -s tests -v`:

```text
Ran 17 tests in 2.5s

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
- Real model invocation is outside the scope of this minimal edition. Replace `fake_worker.py` and `fake_reviewer.py` in your own config under `~/your-space` with official vendor CLIs that manage their own login state.

## Fixed state machine and ledger rules

Tasks live in a single local JSONL ledger file (`tasks.jsonl` by default). Every write appends one immutable JSON event line; past lines are never modified or deleted.

```text
queued -> working -> review -> done
                      |
                      +-> queued   (fail verdict while attempt < max_attempts)
                      +-> stopped  (fail verdict at max_attempts, or unclear verdict)
```

Illegal transitions fail with exit code 2 and leave the ledger unchanged.

## Commands

| Command | Rule enforced |
| --- | --- |
| `new --title ... --criteria ...` | Requires concrete, verifiable acceptance criteria; rejects blank or vague boilerplate. |
| `pick [--task ID]` | Reads each pool's quota JSON. Unreadable files become `unknown` (never treated as `0` or `100`). Pools below `stop_line` or `unknown` are skipped. Picks the eligible pool with the highest remaining percentage. |
| `start <ID> [--worker POOL] [--run-adapter]` | Moves `queued -> working` after verifying pool quota is eligible. Optional `--run-adapter` runs the pool's `worker_command`. |
| `deliver <ID> --artifact PATH --raw-output FILE` | Moves `working -> review`. Rejects missing, non-existent, or empty artifact/raw-output inputs and records a SHA-256 hash of the raw output. |
| `review-pick <ID> [--run-adapter]` | Picks an eligible reviewer whose `family` differs from the worker's `family`. A model family can never review its own work. |
| `verdict <ID> --result pass\|fail\|unclear --note ...` | Re-verifies reviewer family isolation. `pass` moves to `done`; `fail` returns to `queued` until `max_attempts`, then moves to `stopped`; `unclear` moves to `stopped` for human review. |
| `show <ID> [--json]` | Prints current task state and its full append-only event log. |
| `list [--status STATUS] [--json]` | Lists all tasks in the ledger, with optional status filtering. |

## Files

- `dispatch.py`: CLI entry point and core library.
- `config.example.json`: Sample pool definitions pointing at `quotas/` and the mock adapters.
- `quotas/`: Sample quota JSON files (`alpha-main`, `alpha-backup`, `beta-main`, `gamma-main`; `delta-unknown.json` is omitted on purpose to demonstrate `unknown` handling).
- `fake_worker.py`: Fixed-output local mock worker adapter.
- `fake_reviewer.py`: Fixed-output local mock reviewer adapter.
- `demo.py`: Self-contained offline walkthrough using a fresh temporary directory per run.
- `tests/test_dispatch.py`: Unit and CLI integration test suite.
- `tests/test_fresh_copy.py`: Copies `tools/dispatch-lite/` into a separate temporary directory and runs `demo.py` and `unittest` from there.
