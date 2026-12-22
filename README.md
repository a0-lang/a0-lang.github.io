# A0 (`.a0`) — v2.4.0

**A compiled programming language built for AIs to write reliably at hardware speed — and for humans to audit effortlessly.**

**A0** combines a **single-file, zero-dependency Python 3 compiler** (`a0_v2_4.py`), portable **C99 + OpenMP** native code generation (`-O3 -march=native -fopenmp`), **structured JSON diagnostics** for AI self-correction, a **self-describing `--capabilities` manifest**, and a **plain-English Human Audit** (`--audit`).

* **Minimal identity:** `A0` and `.a0` take **2 bytes** each in ASCII (`A` = AI / abstraction; `0` = zero overhead / layer zero).
* **Dual frontend on one engine:** Write in the compact **ASCII micro** syntax (`^{ }`, `v{ }`, `$fn`, 22 B pipeline) or the typed **verbose v2.4** syntax (`let`, `fn`, `|>`, `while`, `assert`). Both lower into the same typed, safe, OpenMP v2.4 compiler core.
* **100% English** syntax, diagnostics, and documentation.

---

## What's New in v2.4.0

* **Dual frontend (ASCII micro + verbose v2.4):** Auto-detects `^{`, `v{`, or `$name` and lowers compact ASCII micro code transparently via `expand_micro()` into the v2.4 engine.
* **Richer core language:** Adds `while`, `break`, `continue`, `assert`, array literals (`[1, 2, 3]`), bounds-checked indexing (`a[i]`), compound assignments (`+=`, `-=`, `*=`, `/=`, `%=`), exponentiation (`**`), and explicit CSV header flag `load("sales.csv", true)`.
* **OpenMP hot-loop optimization:** Skips pure `map` stages during `reduce(count)` and emits native C arithmetic (`+`, `-`, `*`) inside parallel pure reductions (keeping the post-loop `isfinite(acc)` overflow guard `A0-R102`).
* **AI-first `--capabilities` manifest:** Now embeds `micro_frontend` grammar rules, CSV policy, and 5 copy-paste `examples` so an AI agent learns the language in a single command.
* **Safety & verification CLI:** `--check` (no files written, no GCC call), `--audit` (plain-English Human Audit), `--emit ir` (deterministic typed JSON IR), `--bench` (reduction timings on `stderr`), explicit `--run`, and `--allow-unsafe` for `raw()`.
* **Regression suite (`tests_v2.4.py`):** **15 passed, 0 failed** covering CLI flags, core language, CSV/save, OpenMP timing, compile-time guards, runtime JSON guards (exit code `2`), and 3 ASCII micro suites.
* **Python `< 3.12` compatibility:** Fixed backslash-in-f-string `SyntaxError`.

---

## Benchmarks (10M `float64` Records)

Workload: `v = (i % 200) + 1` (`10,000,000` elements), filter `> 100`, map `* 1.1`, exact sum **`827750000`** and count **`5000000`**.

### Version Parity (Linux, 2 CPU cores, median of 7 runs after warmup)

| Version | Sum | Count | Total wall time |
| --- | --- | --- | --- |
| v1.5 (`a0.py`, micro) | `5.833 ms` | `3.908 ms` | `52.27 ms` |
| v2.3 (`a0_v2.3.py`, verbose) | `5.621 ms` | `3.789 ms` | `51.40 ms` |
| **v2.4 (`a0_v2_4.py`, micro)** | `5.867 ms` | **`3.710 ms`** | **`51.33 ms`** |
| **v2.4 (`a0_v2_4.py`, verbose)** | `5.819 ms` | `3.837 ms` | `52.34 ms` |

### Verified Windows Run (4 threads, single run via `--bench --run`)

```text
[A0 sum: 12.071 ms | threads: 4]
[A0 count: 6.174 ms | threads: 4]
827750000
5000000
```

### Cross-Language Reference (Linux, 2 CPU cores, median of 3 runs)

| Language | Time (median) | Speedup vs Python |
| --- | --- | --- |
| **A0 v1.3** (2 threads) | **`5.053 ms`** | **38.2× faster** |
| C OpenMP (2 threads) | `5.128 ms` | 37.7× faster |
| NumPy 2.1.3 (C-ext) | `31.286 ms` | 6.2× faster |
| Node.js (V8, 1 thread) | `33.653 ms` | 5.7× faster |
| Python 3 (generator) | `193.163 ms` | Baseline (1.0×) |

### Byte-Size Comparison (Filter `> 100`, Multiply `* 1.1`, Sum)

| Language / Mode | Size |
| --- | --- |
| C (OpenMP) | `167 B` |
| Rust (Rayon) | `103 B` |
| A0 v2.2 verbose | `48 B` |
| Python (1 line) | `47 B` |
| A0 plain ASCII | `34 B` |
| **A0 ASCII micro** | **`22 B`** |

---

## Quick Start

Requirements: **Python 3** and **GCC** (on Windows, e.g. WinLibs via `winget install -e --id BrechtSanders.WinLibs.POSIX.UCRT`).

```powershell
# Run automated regression suite (15/15 checks)
python tests_v2.4.py

# Print self-describing JSON manifest for AI agents
python a0_v2_4.py --capabilities

# Type-check only (no files written, no GCC call)
python a0_v2_4.py program.a0 --check

# Print plain-English Human Audit
python a0_v2_4.py program.a0 --audit

# Compile, benchmark, and execute natively
python a0_v2_4.py micro_bench.a0 --bench --run
```

---

## Dual Syntax Cheat Sheet

### 1. ASCII Micro (`auto-detected` when starting with `^{`, `v{`, or `$name`)

```text
^{
v=seq(10000000)
s=v|>(>100)*>(*1.1)+
c=v|>(>100)*>(*1.1)cnt
s->out
c->out
}
```

* **Blocks:** `^{ ... }` (high mode), `v{ mem(v) }` (low mode)
* **Functions:** `$avg2(x, y){ ~(x + y) / 2 }`
* **CSV:** `v=file("sales.csv")` (defaults to `skip_header=true`; override with `file("sales.csv", false)`)
* **Control:** `?(r1>20){"BIG"->out}:{"SMALL"->out}`, `@(2){"OK"->out}`
* **I/O:** `x->out`, `x->hdr`, `x->err`, `x->file("out.txt")`

### 2. Verbose v2.4

```text
let d = load("sales.csv", true);
let hi = d |> filter(x >= 100) |> map(x + 10);
print hi |> reduce(sum);
print hi |> reduce(avg);
print hi |> reduce(count);
save hi |> reduce(sum) -> file("out.txt");
```

* **Types:** `num`, `int`, `bool`, `txt`, `array` (`int` widens to `num`; `num` never implicitly narrows to `int`)
* **Control flow:** `if / else if / else`, `repeat`, `while`, `break`, `continue`, `assert`
* **CSV policy:** strict by default (`A0-R112` on non-numeric header tokens); pass `true` to skip the first non-empty line.

---

## Repository Files

| File | Purpose |
| --- | --- |
| `a0_v2_4.py` | Single-file v2.4.0 compiler (dual frontend + C99/OpenMP backend) |
| `tests_v2.4.py` | Zero-dependency regression suite (`15 passed, 0 failed`) |
| `SPEC.md` | Binding v2.4 language specification and invariants |
| `ai_eval_v2.4.md` | 5-task blind AI evaluation playbook (tests first-try accuracy using `--capabilities` only) |
| `RELEASE_NOTES_v2.4.md` | Release summary for GitHub tag `v2.4.0` |
