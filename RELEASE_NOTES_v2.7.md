# Qyr v2.7.0 Release Notes

**Direct `qyr_ir` JSON input, actionable runtime JSON `hint`s, UTF-8 text I/O, growable arrays, `dict` (`txt -> num`), `split_get`/`split_num`, and 17/17 passing regression tests.**

## Highlights (v2.5.0 → v2.7.0)

- **v2.7.0 — Dictionaries & text splitting:**
  - Added `dict` (`txt -> num` map with tracked realloc).
  - Added builtins `dict()`, `dict_set(d, k, v)`, `dict_get(d, k)`, `dict_has(d, k)`, `len(d)`.
  - Added `split_get(s, sep, idx)` and `split_num(s, sep)`.
  - Added runtime error `QYR-R122` with actionable `hint`.
- **v2.6.0 — Direct IR input & self-correcting runtime diagnostics:**
  - Added `--input-ir` (and auto-detection for `.json` / `.qyir.json` files) via `load_ir_program()`, bypassing `Lexer`/`Parser` straight into `Semantic().check(program)` (`QYR-P010` on malformed IR).
  - Added automatic actionable JSON `hint`s inside `qyr_fail_at()` for `QYR-R101`, `QYR-R106`, `QYR-R107`, `QYR-R110`, `QYR-R112`, `QYR-R119`, `QYR-R120`, and `QYR-R121`.
- **v2.5.0 — UTF-8 text I/O & growable numeric arrays:**
  - Added `load_text`, `save_text`, `trim`, `contains`, `find`, `replace`, `slice` (`QYR-R119`/`QYR-R120`), and `push`/`pop` (`QYR-R121`).
- **Frontend simplification:**
  - Permanently removed the legacy ASCII micro frontend after blind AI evaluations showed both Claude and ChatGPT naturally chose the verbose typed syntax and succeeded on the first try.
- **Verification:**
  - `tests_qyr.py`: **17 passed, 0 failed** (verified on Linux and Windows).
  - Updated `SPEC.md`, `README-v2.4.md`, and `capabilities()`.

## Quick Verification

```powershell
python tests_qyr.py
python qyr.py --capabilities > capabilities.json
python qyr.py program.qy --emit ir
python qyr.py build\program.qyir.json --run
```
