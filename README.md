# Qyr (`.qy`) — v2.7.0

**A compiled programming language built for LLMs to write reliably at hardware speed — and for humans to audit effortlessly.**

**Qyr** combines a **single-file, zero-dependency Python 3 compiler** (`qyr.py`), portable **C99 + OpenMP** native code generation (`-O3 -march=native -fopenmp`), **direct `qyr_ir` JSON input** (`--input-ir`), **structured JSON runtime diagnostics with actionable `hint`s**, a **self-describing `--capabilities` manifest**, and a **plain-English Human Audit** (`--audit`).

* **Minimal identity:** `Qyr` and `.qy` take **3 bytes** each in ASCII (clean `[a-z]{2}` extension with zero programming-language collision).
* **One clean typed syntax:** Explicit, unambiguous typed frontend (`let`, `fn`, `|>`, `while`, `assert`, `dict`). The legacy ASCII micro frontend was permanently removed after blind AI tests showed both Claude and ChatGPT naturally chose the typed syntax and succeeded on the first try.
* **100% English** syntax, diagnostics, and documentation.

---

## What's New in v2.5.0 → v2.7.0

* **v2.7.0 — Dictionaries & text splitting:** Added `dict` (`txt -> num` map with tracked realloc) and builtins `dict()`, `dict_set(d, k, v)`, `dict_get(d, k)`, `dict_has(d, k)`, `len(d)`, `split_get(s, sep, idx)`, `split_num(s, sep)`, plus runtime error `QYR-R122` with `hint`.
* **v2.6.0 — Direct IR input & actionable runtime `hint`s:** Added `--input-ir` (and auto-detection for `.json`/`.qyir.json` files) via `load_ir_program()`, bypassing `Lexer`/`Parser` straight into semantic validation (`QYR-P010` on malformed IR). Added automatic JSON `hint`s inside `qyr_fail_at()` for `QYR-R101`, `QYR-R106`, `QYR-R107`, `QYR-R110`, `QYR-R112`, `QYR-R119`, `QYR-R120`, and `QYR-R121`.
* **v2.5.0 — UTF-8 text I/O & growable numeric arrays:** Added `load_text`, `save_text`, `trim`, `contains`, `find`, `replace`, `slice` (`QYR-R119`/`QYR-R120`), and `push`/`pop` (`QYR-R121`).
* **Regression suite (`tests_qyr.py`):** **17 passed, 0 failed** (verified on both Linux and Windows).

---

## Benchmarks (10M `float64` Records)

Workload: `v = (i % 200) + 1` (`10,000,000` elements), filter `> 100`, map `* 1.1`, exact sum **`827750000`** and count **`5000000`**.

| Environment | Sum | Count | Total wall time |
| --- | --- | --- | --- |
| **Qyr v2.7.0** (Linux, 2 cores, median of 5 runs, fused pipeline) | **`7.275 ms`** | **`4.652 ms`** | — |
| Qyr v2.5.0 (historical, Linux, 2 cores, median of 5 runs) | `8.585 ms` | `4.908 ms` | `57.96 ms` |
| **Qyr v2.4.0** (Linux, 2 cores, median of 7 runs) | `5.867 ms` | `3.710 ms` | `51.33 ms` |
| **Qyr v2.7.0** (Windows, 4 threads OpenMP, mean of 6 runs / median) | **`10.647 ms`** (`11.310 ms`) | **`6.080 ms`** (`5.944 ms`) | `n/a` |
| Rust (`-O -C target-cpu=native`, Windows, 1 thread default iterator, mean) | `14.431 ms` | `8.923 ms` | `n/a` |
| Qyr v2.4.0 (historical, Windows, 4 threads, single run) | `12.071 ms` | `6.174 ms` | `n/a` |
| C OpenMP (reference, Linux 2 cores, median of 3 runs) | `5.128 ms` | — | — |
| NumPy 2.1.3 (Linux 2 cores, median of 3 runs) | `31.286 ms` | — | — |
| Node.js V8 (1 thread, median of 3 runs) | `33.653 ms` | — | — |
| Python 3 generator (baseline) | `193.163 ms` | — | — |

---

## Blind AI Evaluation Results

Historical blind evaluation run on **v2.4** using **only** `python qyr.py --capabilities` in context (zero prior training examples):

* **Claude (`test_claude.txt`):** Prime detector up to 100 → **passed first try** (`Primes found: 25`).
* **ChatGPT (`teste_chatgpt.txt`):** Monthly budget analyzer → **passed first try** (`Total: 2200`, `Remaining: 300`, `Average: 220`, `Highest: 850`, `Lowest: 35`, `>100: 5 / 1890`, `Projected +5%: 2310 / 190`, `STATUS: Budget is under control.`).

---

## Quick Start

Requirements: **Python 3** and **GCC** (on Windows, e.g. WinLibs via `winget install -e --id BrechtSanders.WinLibs.POSIX.UCRT`).

```powershell
# Run automated regression suite (17/17 checks)
python tests_qyr.py

# 1. Print self-describing JSON manifest for AI agents
python qyr.py --capabilities > capabilities.json

# 2. Type-check only (no files written, no GCC call)
python qyr.py program.qy --check

# 3. Emit typed IR JSON, or run IR JSON directly (bypassing lexer/parser)
python qyr.py program.qy --emit ir
python qyr.py build\program.qyir.json --run

# 4. Print plain-English Human Audit
python qyr.py program.qy --audit
```

---

## Language Overview (v2.7.0)

```text
let d = load("sales.csv", true);
let hi = d |> filter(x >= 100) |> map(x + 10);
print hi |> reduce(sum);
print hi |> reduce(avg);
print hi |> reduce(count);
save hi |> reduce(sum) -> file("out.txt");
```

```text
let m = dict();
dict_set(m, "apple", 3.5);
dict_set(m, "banana", 2.0);
print dict_has(m, "apple");
print dict_get(m, "apple");
print len(m);
```

* **Types:** `num`, `int`, `bool`, `txt`, `array` (growable via `push`/`pop`), `dict` (`txt -> num`).
* **Text & CSV builtins:** `load_text`, `save_text`, `trim`, `contains`, `find`, `replace`, `slice`, `split_get(s, sep, idx)`, `split_num(s, sep)`.
* **Control flow:** `if / else if / else`, `repeat`, `while`, `break`, `continue`, `assert`.
* **CSV policy:** strict by default (`QYR-R112` on non-numeric header tokens); pass `true` to skip the first non-empty line.

---

## Repository Files

| File | Purpose |
| --- | --- |
| `qyr.py` | Single-file v2.7.0 compiler (typed frontend + direct IR loader + C99/OpenMP backend) |
| `tests_qyr.py` | Zero-dependency regression suite (`17 passed, 0 failed`) |
| `SPEC.md` | Binding v2.7.0 language specification and invariants |
| `ai_eval_v2.4.md` | 5-task blind AI evaluation playbook |
| `RELEASE_NOTES_v2.4.md` | Release summary updated through `v2.7.0` |
