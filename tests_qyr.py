"""Automated regression suite for Qyr (.qy) v2.4 (canonical single syntax).

Run from the repository root (with qyr.py or qyr.py):
    python tests_qyr.py
"""

import json
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
COMPILER = HERE / "qyr.py" if (HERE / "qyr.py").exists() else HERE / "qyr.py"
PASS = 0
FAIL = 0


def run_qyr(work: Path, filename: str, code: str, *extra_args: str):
    (work / filename).write_text(code, encoding="utf-8")
    return subprocess.run(
        [sys.executable, str(COMPILER), filename, *extra_args],
        cwd=work,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def check(name: str, condition: bool, detail: str = ""):
    global PASS, FAIL
    if condition:
        PASS += 1
        print(f"[PASS] {name}")
    else:
        FAIL += 1
        print(f"[FAIL] {name}")
        if detail:
            print(f"       {detail}")


def parse_json_line(text: str):
    for line in text.strip().splitlines():
        line = line.strip()
        if line.startswith("{"):
            try:
                return json.loads(line)
            except json.JSONDecodeError:
                pass
    return None


def check_error(work: Path, name: str, code: str, expected_code: str, expected_rc: int = 1, *args: str):
    res = run_qyr(work, f"{expected_code.lower().replace('-', '_')}.qy", code, *args)
    payload = parse_json_line(res.stderr)
    ok = res.returncode == expected_rc and isinstance(payload, dict) and payload.get("error") == expected_code
    check(name, ok, f"rc={res.returncode} stderr={res.stderr.strip()}")


def main():
    if not COMPILER.exists():
        print(f"Compiler not found: {COMPILER}")
        raise SystemExit(1)

    with tempfile.TemporaryDirectory(prefix="qyr_v24_tests_") as tmp:
        work = Path(tmp)
        (work / "sales.csv").write_text("value\n50\n100\n120\n200\n80\n", encoding="utf-8")

        # 1. --capabilities manifest
        rc = subprocess.run([sys.executable, str(COMPILER), "--capabilities"], capture_output=True, text=True)
        cap = parse_json_line(rc.stdout) if rc.returncode == 0 else None
        if rc.returncode == 0:
            try:
                cap = json.loads(rc.stdout)
            except json.JSONDecodeError:
                cap = None
        check("CLI --capabilities returns valid v2.7 JSON manifest", isinstance(cap, dict) and cap.get("version") == "2.7.0", rc.stdout[:200])

        # 2. --check (no files written)
        r = run_qyr(work, "check.qy", "let x = 2 ** 3; print x;", "--check")
        chk = parse_json_line(r.stdout)
        check("CLI --check succeeds without building files", r.returncode == 0 and isinstance(chk, dict) and chk.get("ok") is True and not (work / "build").exists(), r.stdout)

        # 3. --audit (plain-English Human Audit)
        r = run_qyr(work, "audit.qy", 'let v = seq(10); print v |> filter(x > 5) |> reduce(sum);', "--audit")
        check("CLI --audit prints plain-English Human Audit", r.returncode == 0 and "HUMAN AUDIT" in r.stdout and "filter(" in r.stdout, r.stdout)

        # 4. Core language: fn, while, break, continue, array literal, indexing, +=, **, assert
        r = run_qyr(
            work,
            "core.qy",
            """
            fn sq(n: int) -> int { return n * n; }
            let arr = [1, 2, 3, 4];
            let i = 0;
            let acc: num = 0;
            while i < len(arr) {
                if arr[i] == 2 { i += 1; continue; }
                acc += arr[i];
                i += 1;
                if i == 4 { break; }
            }
            assert acc == 8, "sum mismatch";
            print acc;
            print sq(5);
            print 2 ** 4;
            """,
            "--run", "-o", "b_core",
        )
        lines = r.stdout.strip().splitlines()
        check("Core v2.4 (fn, while, break, continue, [], idx, +=, **, assert)", r.returncode == 0 and lines == ["8", "25", "16"], f"stdout={r.stdout!r} stderr={r.stderr!r}")

        # 5. CSV with skip_header=true + outer var capture + all 5 reductions + save
        r = run_qyr(
            work,
            "pipe.qy",
            """
            let limit = 100;
            let d = load("sales.csv", true);
            let hi = d |> filter(x >= limit) |> map(x + 10);
            print hi |> reduce(sum);
            print hi |> reduce(avg);
            print hi |> reduce(min);
            print hi |> reduce(max);
            print hi |> reduce(count);
            save hi |> reduce(sum) -> file("out.txt");
            """,
            "--run", "-o", "b_pipe",
        )
        lines = r.stdout.strip().splitlines()
        saved = (work / "out.txt").read_text(encoding="utf-8").strip() if (work / "out.txt").exists() else ""
        check(
            "CSV skip_header + capture + all 5 reductions + save",
            r.returncode == 0 and lines == ["450", "150", "110", "210", "3"] and saved == "450",
            f"lines={lines} saved={saved!r} stderr={r.stderr!r}",
        )

        # 6. Parallel OpenMP pipeline timing (--bench)
        r = run_qyr(
            work,
            "omp.qy",
            "let v = seq(200000); print v |> filter(x > 100) |> map(x * 1.1) |> reduce(count);",
            "--bench", "--run", "-o", "b_omp",
        )
        check("OpenMP --bench emits timing on stderr", r.returncode == 0 and r.stdout.strip() == "100000" and "[Qyr count:" in r.stderr, f"stdout={r.stdout!r} stderr={r.stderr!r}")

        # 7. Compile-time & safety guards
        check_error(work, "Guard QYR-C005 (raw without --allow-unsafe)", 'low { raw("puts(1);"); }', "QYR-C005", 1, "-o", "b_raw")
        check_error(work, "Guard QYR-C008 (path traversal blocked)", 'let x = load("../secret.txt");', "QYR-C008", 1, "-o", "b_path")

        # 8. Runtime JSON guards (exit code 2)
        check_error(work, "Runtime QYR-R101 (division by zero)", "print 10 / 0;", "QYR-R101", 2, "--run", "-o", "b_r101")
        check_error(work, "Runtime QYR-R106 (index out of bounds)", "let a = [1, 2]; print a[5];", "QYR-R106", 2, "--run", "-o", "b_r106")
        check_error(work, "Runtime QYR-R112 (strict CSV header without flag)", 'let d = load("sales.csv");', "QYR-R112", 2, "--run", "-o", "b_r112")
        check_error(work, "Runtime QYR-R116 (assertion failed)", 'assert false, "boom";', "QYR-R116", 2, "--run", "-o", "b_r116")


        # 9. Direct qyr_ir JSON input (bypasses lexer/parser)
        r_ir = run_qyr(work, "src_for_ir.qy", "let x = 21; print x * 2;", "--emit", "ir", "-o", "b_ir_out")
        ir_file = work / "b_ir_out" / "program.qyir.json"
        if ir_file.exists():
            r_run_ir = subprocess.run(
                [sys.executable, str(COMPILER), str(ir_file), "--run", "-o", "b_ir_run"],
                cwd=work, capture_output=True, text=True, encoding="utf-8", errors="replace",
            )
            check("Direct qyr_ir JSON input compiles and runs", r_run_ir.returncode == 0 and r_run_ir.stdout.strip() == "42", f"rc={r_run_ir.returncode} out={r_run_ir.stdout!r} err={r_run_ir.stderr!r}")
        else:
            check("Direct qyr_ir JSON input compiles and runs", False, f"IR file missing: {r_ir.stderr}")

        # 10. Runtime JSON hint for AI self-correction (QYR-R112)
        r_h = run_qyr(work, "hint_r112.qy", 'let d = load("sales.csv");', "--run", "-o", "b_hint")
        payload_h = parse_json_line(r_h.stderr)
        check("Runtime QYR-R112 includes actionable hint", r_h.returncode == 2 and isinstance(payload_h, dict) and "hint" in payload_h and "true" in payload_h["hint"], r_h.stderr.strip())


        # 11. dict (txt -> num) & len/has/get/set
        r_d = run_qyr(
            work,
            "dict_test.qy",
            """
            let d = dict();
            set d = dict_set(d, "apple", 10);
            set d = dict_set(d, "banana", 25);
            set d = dict_set(d, "apple", 15);
            assert dict_has(d, "apple"), "missing apple";
            assert !dict_has(d, "pear"), "unexpected pear";
            assert len(d) == 2, "expected 2 keys";
            print dict_get(d, "apple");
            print dict_get(d, "banana");
            """,
            "--run", "-o", "b_dict",
        )
        check("dict (dict_set, dict_get, dict_has, len)", r_d.returncode == 0 and r_d.stdout.strip().splitlines() == ["15", "25"], f"out={r_d.stdout!r} err={r_d.stderr!r}")

        # 12. split_get & split_num
        r_s = run_qyr(
            work,
            "split_test.qy",
            """
            print split_get("a,b,c", ",", 1);
            let nums = split_num("10, 20, 30", ",");
            print nums |> reduce(sum);
            """,
            "--run", "-o", "b_split",
        )
        check("split_get & split_num", r_s.returncode == 0 and r_s.stdout.strip().splitlines() == ["b", "60"], f"out={r_s.stdout!r} err={r_s.stderr!r}")

        # 13. Runtime QYR-R122 (missing dict key with hint)
        r_m = run_qyr(work, "dict_miss.qy", 'let d = dict(); print dict_get(d, "nope");', "--run", "-o", "b_dmiss")
        pm = parse_json_line(r_m.stderr)
        check("Runtime QYR-R122 missing dict key includes hint", r_m.returncode == 2 and isinstance(pm, dict) and pm.get("error") == "QYR-R122" and "dict_has" in pm.get("hint", ""), r_m.stderr.strip())

    print(f"\nSummary: {PASS} passed, {FAIL} failed")
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    main()