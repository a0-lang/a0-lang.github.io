# Qyr Language Specification (`SPEC.md`) — v2.7.0

This document is the **binding design contract** for **Qyr (`.qy`)**. Any human contributor or AI assistant modifying `qyr.py` MUST follow these rules and MUST NOT drop features, break invariants, or change error contracts without explicit approval.

## 1. Mission & Priorities

Qyr is a statically typed, compiled programming language built for **reliable AI authoring at native hardware speed** with **built-in human auditability**.

Priority order when trade-offs arise:

1. **Correctness & safety:** zero silent data corruption, checked array bounds, checked numeric overflow/domain errors, explicit `--run` and `--allow-unsafe`.
2. **Native performance:** emit portable C99 compiled with `-O3 -march=native -fopenmp` (with clean non-OpenMP fallback). Preserve OpenMP parallel reductions for pure pipelines.
3. **AI-first feedback loop & auditability:** deterministic typed JSON IR (`--emit ir`), **direct IR input** (`--input-ir` or `.json`/`.qyir.json`), self-describing `--capabilities`, plain-English `--audit`, and structured JSON runtime diagnostics on `stderr` with actionable `hint` fields.
4. **Minimal, stable surface:** single-file, zero-dependency Python 3 compiler (`qyr.py`) with one clean typed syntax (the legacy ASCII micro frontend was permanently removed after blind AI evaluations showed models consistently prefer explicit typed syntax).

## 2. Non-Negotiable Invariants

* Single-file Python 3 compiler (`qyr.py`) with zero third-party dependencies.
* 100% English syntax, diagnostics, and documentation.
* `-fopenmp -march=native` fast path with automatic fallback when unavailable.
* `--audit` outputs a **plain-English Human Audit** (never replace with raw JSON; JSON IR lives in `--emit ir`).
* `--input-ir` (or any `.json` / `.qyir.json` input file) loads `qyr_ir` JSON directly into `Semantic().check(program)`, bypassing `Lexer`/`Parser` and emitting `QYR-P010` on malformed IR.
* `--check` validates types/scopes without writing files or invoking GCC.
* `--bench` emits reduction timing to `stderr`.
* `--capabilities` outputs the machine-readable manifest as JSON.
* `--run` is explicit opt-in; `raw()` requires `--allow-unsafe`.
* Windows UTF-8 console output (`SetConsoleOutputCP(65001)`).
* Strict CSV/TXT loader: `load("path")` rejects non-numeric tokens (`QYR-R112`); `load("path", true)` skips the first non-empty header line.
* Every runtime error emits **one JSON object on `stderr`** (with actionable `hint` where applicable) and exits with code `2`.

## 3. Official Language Surface (v2.7.0)

* **Comments:** `// ...` or `# ...`. Semicolons are optional.
* **Types:** `num` (IEEE-754 finite double), `int` (checked signed 64-bit), `bool`, `txt` (immutable UTF-8, no NUL), `array` (dense growable numeric array), `dict` (`txt -> num` map with tracked realloc). `int` widens to `num`; `num` never implicitly narrows to `int`.
* **Declarations & assignments:** `let x = expr;`, `let x: type = expr;`, `set x = expr;`, `x = expr;`, `+=`, `-=`, `*=`, `/=`, `%=`, `array a = expr;`.
* **Functions (top-level only):** `fn name(a: num, b: num) -> num { return a * b; }`. Must return on every path.
* **Control flow:** `if cond { ... } else if cond2 { ... } else { ... }`, `repeat N { ... }`, `while cond { ... }`, `break;`, `continue;`, `assert cond, "msg";`.
* **Arrays & indexing:** `[1, 2, 3]`, `seq(N)` (`(i % 200) + 1`), `a[i]`, `len(a)`, `push(a, val)`, `pop(a)`.
* **Dictionaries (`txt -> num`):** `dict()`, `dict_set(d, key, val)`, `dict_get(d, key)`, `dict_has(d, key)`, `len(d)`.
* **Pipelines:** `data |> filter(expr) |> map(expr) |> reduce(sum|avg|min|max|count)`. Element variable is `x`. Outer variables are captured by value. Returning an array (without `reduce`) is valid.
* **I/O:** `print expr;`, `emit expr -> out|err|hdr;`, `load("file.csv", true)`, `save num_expr -> file("out.txt");`, `load_text("path")`, `save_text("path", text)`.
* **Low mode:** `low { mem(arr); raw("/* C */"); }` (`raw()` requires `--allow-unsafe`).
* **Math & conversion builtins:** `abs`, `sqrt`, `floor`, `ceil`, `round`, `sin`, `cos`, `tan`, `log`, `exp`, `min`, `max`, `pow`, `len`, `str`, `num`.
* **UTF-8 text & splitting builtins:** `trim`, `contains`, `find`, `replace`, `slice`, `split_get(s, sep, idx)`, `split_num(s, sep)`.

## 4. Error Code Contract

* `QYR-L***`: lexer errors
* `QYR-P***`: parser & IR-loading errors (`QYR-P010` malformed `qyr_ir` JSON)
* `QYR-S***`: semantic / type / scope / control-flow errors
* `QYR-C***`: backend / safety errors (`QYR-C005` `raw()`, `QYR-C008` path policy)
* `QYR-B***`: build errors (GCC missing or failed)
* `QYR-R***`: runtime errors (`QYR-R101`–`QYR-R122`, exit code `2`), emitting structured JSON with actionable `hint`s for common failures (`QYR-R101`, `QYR-R106`, `QYR-R107`, `QYR-R110`, `QYR-R112`, `QYR-R119`, `QYR-R120`, `QYR-R121`, `QYR-R122`).

## 5. Rules for AI Assistants Editing Qyr

1. Make **only the specific change requested** — never redesign syntax, rename flags, or reorganize the compiler unprompted.
2. Run `python tests_qyr.py` after every change and report the exact pass/fail output.
3. Preserve backwards compatibility with all features in Section 3 unless a breaking change is explicitly requested.
4. Keep `capabilities()` and `SPEC.md` synchronized with any new builtin, type, or error code.
