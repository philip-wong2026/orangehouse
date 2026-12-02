# OrangeHouse local coordination tools

AI forgets workspace rules across long sessions, while programs do not: these five local Python modules enforce independent reviewer selection, execution planning, file scope checks, evidence fingerprints, and release privacy scanning in code.

## Quick start

Run from `tools/local-core/` inside the repository with **Python 3.9+** and standard library only (Git is needed only for history auditing and the history test; on Windows use `py -3` instead of `python3`):

```sh
cd tools/local-core
python3 -B demo.py
python3 -B -m unittest discover -s tests -v
python3 -B -m orangehouse --help
```

Expected output from `python3 -B demo.py`:

```json
{
  "evidence_ok": true,
  "reviewer": "beta",
  "effort": "high",
  "read_allowed": true,
  "protected_write_blocked": true,
  "route": "builder",
  "external_calls": 0
}
```

A final line prints `Saved local demonstration to _demo/<run-id>`. Each demo run writes to a fresh directory under `_demo/` without overwriting earlier results. The unit test command runs 36 tests and ends with `OK`; tests write deliberately invalid fixtures and temporary Git repositories to new directories under `_test-runtime/` (or `OH_TEST_ROOT`). Neither `_demo/` nor `_test-runtime/` belongs in a release.

[Chinese guide (README.zh-CN.md)](README.zh-CN.md) includes full CLI examples, configuration fields, expected results, error cases, and integration notes. Production timestamps must include timezone offsets; all example times and data in `examples/` are fictional fixtures.

## Five modules

| Module | Purpose | Boundary |
| --- | --- | --- |
| `orangehouse.review` | Choose a different provider family; check quota freshness, expiry, and busy fallback | Does not authenticate the worker, read live quota, call models, or judge review quality |
| `orangehouse.routing` | Plan a worker from explicit request kinds and configurable policy | Does not execute commands or grant business permission |
| `orangehouse.paths` | Check relative file scopes and protected paths; reject traversal and symlinks | Application check only, not an OS sandbox or defense against concurrent filesystem races |
| `orangehouse.evidence` | Snapshot SHA-256 and byte length for named files; assert a JSON field | Proves byte equality only; does not prove authorship or correctness; protect the manifest separately |
| `orangehouse.release_audit` | Scan a directory or every reachable Git file version and metadata | Candidate detector only; supply a private terms file and inspect all findings |

## Key rules and limits

Reviewer providers in `examples/` (`alpha`, `beta`, `gamma`) are fictional families; replace the model placeholders when integrating with your own workspace such as `~/your-space`. Supply the actual worker family from trusted execution records, and keep separate provider families rather than two aliases of the same vendor. Missing availability is treated as unavailable rather than idle; stale quota falls back to the review level floor (`low` for levels 1 to 2, `medium` for levels 3 to 4). When no eligible independent reviewer exists, the tool returns `wait` or `controller` and refuses self-review.

Directory auditing (`audit --root DIR`) skips Git history. For full local history, run:

```sh
python3 -B -m orangehouse audit --git-dir LOCAL_MIRROR --terms PRIVATE_TERMS_FILE --require-terms
```

Keep the private terms file outside any published folder. Audit output reports file paths, commits, line numbers, and categories, omitting matched text. Noreply addresses and commit identities remain reported findings. Shallow clones, replace refs, grafts, binary files, Git LFS pointers, submodules, symlinks, and non-commit tag targets cannot pass silently. Deleted remote history, caches, forks, and content outside the local repository remain out of scope.

## Exit codes

- `0`: check or selection passed.
- `1`: findings reported, file changed, scope denied, or review/routing needs `wait` or `controller`.
- `2`: invalid input, missing file, incomplete Git history, or unchecked items.

If Python reports that `orangehouse` cannot be found, run the command from `tools/local-core/`.

These tools make zero network calls, run no model adapters, start no background services, send no notifications, and execute no publishing commands. Verified locally on macOS with Python 3.9+ standard library (tested on Python 3.14); Windows and Linux were not tested on hardware.

MIT license; see [LICENSE](LICENSE).
