"""Automated regression suite for Qyr (.qy) v2.4 (verbose + ASCII micro).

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
        check("CLI --capabilities returns valid v2.4 JSON manifest", isinstance(cap, dict) and cap.get("version") == "2.4.0", rc.stdout[:200])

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

        # 9. ASCII micro frontend: OpenMP benchmark pipeline
        r = run_qyr(
            work,
            "micro_bench.qy",
            "^{v=seq(200000)\ns=v|>(>100)*(*1.1)+\nc=v|>(>100)*(*1.1)cnt\ns->out\nc->out}",
            "--bench", "--run", "-o", "b_mbench",
        )
        lines = r.stdout.strip().splitlines()
        check(
            "ASCII micro OpenMP pipeline (--bench)",
            r.returncode == 0 and lines == ["16555000", "100000"] and "[Qyr sum:" in r.stderr and "[Qyr count:" in r.stderr,
            f"lines={lines} stderr={r.stderr!r}",
        )

        # 10. ASCII micro frontend: CSV + comparison/map operators + ->file
        r = run_qyr(
            work,
            "micro_csv.qy",
            """^{
v=file("sales.csv")
a=v|>(>=100)*(+10)+
b=v|>(<=100)*(-5)+
c=v|(==100)*(*0.5)+
d=v|(!=100)*(/2)cnt
a->out
b->out
c->out
d->out
a->file("m_out.txt")
}""".replace("|(", "|>("),
            "--run", "-o", "b_mcsv",
        )
        lines = r.stdout.strip().splitlines()
        saved = (work / "m_out.txt").read_text(encoding="utf-8").strip() if (work / "m_out.txt").exists() else ""
        check(
            "ASCII micro CSV + filter/map ops + ->file",
            r.returncode == 0 and lines == ["450", "215", "50", "4"] and saved == "450",
            f"lines={lines} saved={saved!r} stderr={r.stderr!r}",
        )

        # 11. ASCII micro frontend: $fn + math expr + ?/: + @(N) + v{mem(v)}
        r = run_qyr(
            work,
            "micro_fn.qy",
            """$avg2(x, y){ ~(x + y) / 2 }
^{
v=seq(12)
a=10
b=5
r1=(a+b)*2
r2=-b+avg2(a, 20)
r1->out
r2->out
?(r1>20){"BIG"->out}:{"SMALL"->out}
@(2){"OK"->out}
}
v{mem(v)}""",
            "--run", "-o", "b_mfn",
        )
        lines = r.stdout.strip().splitlines()
        # Verify key output lines (mem line is emitted by low mode)
        check(
            "ASCII micro $fn + math + ternary + @(N) + v{mem}",
            r.returncode == 0 and "30" in lines and "10" in lines and "BIG" in lines and lines.count("OK") == 2,
            f"lines={lines} stderr={r.stderr!r}",
        )

    print(f"\nSummary: {PASS} passed, {FAIL} failed")
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    main()