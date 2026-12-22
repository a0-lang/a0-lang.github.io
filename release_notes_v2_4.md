# A0 v2.4.0 Release Notes

**Dual frontend, restored OpenMP parity, AI-ready `--capabilities`, and 15/15 passing regression tests.**

## Highlights

- **Dual frontend in one file (`a0_v2_4.py`):**
  - **ASCII micro** (`^{ }`, `v{ }`, `$fn`, compact `|>`) auto-detected and lowered via `expand_micro()`.
  - **Verbose v2.4** (`let`, `fn`, `|>`, `while`, `break`, `continue`, `assert`, arrays/indexing, `low { }`).
- **OpenMP speed parity restored:**
  - Skips pure `map` stages during `reduce(count)`.
  - Emits native C arithmetic (`+`, `-`, `*`) inside parallel pure reductions while keeping the post-loop `isfinite(acc)` overflow guard (`A0-R102`).
  - Linux 2-core median (10M `float64`): `sum: 5.867 ms`, `count: 3.710 ms`, `wall: 51.33 ms` (matches/beats `v1.5` and `v2.3`).
  - Windows 4-thread verification: `sum: 12.071 ms`, `count: 6.174 ms`, exact `827750000` / `5000000`.
- **Self-describing `--capabilities` for AI agents:**
  - Added `micro_frontend` grammar rules, explicit CSV policy, and 5 copy-paste `examples`.
- **CSV clarity & Python `< 3.12` fix:**
  - Added optional 2nd argument in micro `file("path", true|false)` (defaults to `true`); verbose `load()` stays strict (`A0-R112` without `true`).
  - Fixed backslash-in-f-string `SyntaxError` on Python `< 3.12`.
- **Updated docs & verification:**
  - `tests_v2.4.py`: **15 passed, 0 failed** (including 3 ASCII micro suites).
  - Updated `SPEC.md` and `README-v2.4.md`.
  - Added `ai_eval_v2.4.md` (5-task blind AI evaluation playbook).

## Verification

```powershell
python tests_v2.4.py
python a0_v2_4.py --capabilities
python a0_v2_4.py micro_bench.a0 --bench --run
```
