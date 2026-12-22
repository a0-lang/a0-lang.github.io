# Qyr Language Specification (`SPEC.md`) — Frozen Core v2.4

This document is the **binding design contract** for **Qyr (`.qy`)**. Any human contributor or AI assistant modifying `qyr.py` / `qyr.py` MUST follow these rules and MUST NOT rewrite syntax, drop features, or change behavior without explicit user approval.

## 1. Mission & Priorities

Qyr is a statically typed, compiled programming language built for **AI authoring at maximum native speed** with **built-in human auditability**.

Priority order when trade-offs arise:
1. **Correctness & safety:** zero silent data corruption, checked array bounds, checked numeric overflow/domain errors, explicit `--run` and `--allow-unsafe`.
2. **Native performance:** emit portable C99 compiled with `-O3 -march=native -fopenmp` (with clean non-OpenMP fallback). Never remove OpenMP parallel reductions for pure pipelines.
3. **Auditability & AI self-correction:** plain-English `--audit`, deterministic typed JSON IR (`--emit ir`), machine-readable `--capabilities`, and structured JSON diagnostics on `stderr`.
4. **Minimal, stable surface:** small dependency-free single-file Python compiler (`qyr.py`) with dual frontend support (original **ASCII micro** + **verbose v2.4**).

## 2. Non-Negotiable Invariants (Do NOT Remove)

- Single-file Python 3 compiler with zero third-party dependencies.
- Pure English syntax and diagnostics.
- Dual frontend running on the same typed, safe OpenMP v2.4 engine:
  - **ASCII micro** (`^{ }`, `v{ }`, `$fn`) auto-detected and lowered via `expand_micro()` before semantic analysis.
  - **Verbose v2.4** (`let`, `fn`, `|>`, `low { }`).
- `-fopenmp -march=native` fast path with automatic fallback when unavailable.
- `--audit` outputs a **plain-English Human Audit** (never replace with raw JSON; JSON IR lives in `--emit ir`).
- `--check` validates types/scopes without writing files or invoking GCC.
- `--bench` emits reduction timing to `stderr`.
- `--capabilities` outputs the machine-readable manifest as JSON.
- `--run` is explicit opt-in; `raw()` requires `--allow-unsafe`.
- Windows UTF-8 console output (`SetConsoleOutputCP(65001)`).
- Strict CSV/TXT loader: `load("path")` rejects non-numeric tokens (`QYR-R112`); `load("path", true)` skips the first non-empty header line.
- Every runtime error emits **one JSON object on `stderr`** and exits with code `2`.

## 3. Official Dual Syntax (v2.4)

### 3.1 Verbose v2.4 Frontend
- **Comments:** `// ...` or `# ...`. Semicolons are optional.
- **Types:** `num` (IEEE-754 finite double), `int` (checked signed 64-bit), `bool`, `txt` (immutable UTF-8, no NUL), `array` (dense numeric array). `int` widens to `num`; `num` never implicitly narrows to `int`.
- **Declarations & assignments:** `let x = expr;`, `let x: type = expr;`, `set x = expr;`, `x = expr;`, `+=`, `-=`, `*=`, `/=`, `%=`, `array a = expr;`.
- **Functions (top-level only):** `fn name(a: num, b: num) -> num { return a * b; }`. Must return on every path.
- **Control flow:** `if cond { ... } else if cond2 { ... } else { ... }`, `repeat N { ... }`, `while cond { ... }`, `break;`, `continue;`, `assert cond, "msg";`.
- **Arrays & indexing:** `[1, 2, 3]`, `seq(N)` (`(i % 200) + 1`), `a[i]`, `len(a)`.
- **Pipelines:** `data |> filter(expr) |> map(expr) |> reduce(sum|avg|min|max|count)`. Element variable is `x`. Outer variables are captured by value. Returning an array (without `reduce`) is valid.
- **I/O:** `print expr;`, `emit expr -> out|err|hdr;`, `load("file.csv", true)`, `save num_expr -> file("out.txt");`.
- **Low mode:** `low { mem(arr); raw("/* C */"); }` (`raw()` requires `--allow-unsafe`).
- **Builtins:** `abs`, `sqrt`, `floor`, `ceil`, `round`, `sin`, `cos`, `tan`, `log`, `exp`, `min`, `max`, `pow`, `len`, `str`, `num`.

### 3.2 ASCII Micro Frontend (Auto-Detected)
Auto-activates when source begins with `^{`, `v{`, or `$name`. Lowers directly into the verbose v2.4 engine before analysis and C99/OpenMP codegen:
- **Blocks:** `^{ ... }` (high mode), `v{ ... }` (low mode, e.g., `v{mem(v)}`).
- **Functions:** `$name(a, b){ ~expr }`.
- **Arrays & CSV:** `v=seq(N)`, `v=file("sales.csv")` (auto-skips header).
- **Compact pipelines:** `v|>(>100)*(*1.1)+` (supports `>`, `<`, `>=`, `<=`, `==`, `!=`, map `+`, `-`, `*`, `/`, reductions `+`, `avg`, `max`, `min`, `cnt`).
- **Control & I/O:** `?/:` ternary, `@(N){ ... }` repeat loop, `->out`, `->hdr`, `->err`, `->file("out.txt")`.

## 4. Error Code Contract

- `QYR-L***`: lexer errors
- `QYR-P***`: parser errors
- `QYR-S***`: semantic / type / scope / control-flow errors
- `QYR-C***`: backend / safety errors (`QYR-C005` `raw()`, `QYR-C008` path policy)
- `QYR-B***`: build errors (GCC missing or failed)
- `QYR-R***`: runtime errors (`QYR-R101`–`QYR-R118`, exit code `2`)

## 5. Rules for AI Assistants Editing Qyr

1. Make **only the specific change requested** — never redesign syntax, rename flags, or reorganize the compiler unprompted.
2. Run `python tests_qyr.py` after every change and report the exact pass/fail output.
3. Preserve backwards compatibility with all examples listed in Section 3 (both ASCII micro and verbose v2.4) unless a breaking change is explicitly requested.
4. Track native pipeline speed against baseline (`v1.5` / `v2.3`) with `--bench` whenever modifying codegen or runtime helpers.
