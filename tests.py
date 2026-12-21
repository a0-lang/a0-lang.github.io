"""Automated regression suite for A0 (.a0) v1.4.

Run from the repository root:
    python tests.py
"""

import json
import subprocess
import sys
import tempfile
from pathlib import Path

COMPILER = Path(__file__).resolve().parent / "a0.py"
PASS = 0
FAIL = 0


def run_a0(work: Path, filename: str, code: str, *extra_args: str):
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


def check_json_error(work: Path, name: str, code: str, expected_code: str):
    res = run_a0(work, f"{expected_code.lower()}.a0", code)
    payload = None
    for line_idx, line in enumerate(res.stdout.splitlines()):
        if line.strip().startswith("{"):
            try:
                payload = json.loads("\n".join(res.stdout.splitlines()[line_idx:]))
            except json.JSONDecodeError:
                pass
            break
    ok = res.returncode != 0 and isinstance(payload, dict) and payload.get("error") == expected_code
    check(name, ok, res.stdout.strip())


def main():
    if not COMPILER.exists():
        print(f"Compiler not found: {COMPILER}")
        raise SystemExit(1)

    with tempfile.TemporaryDirectory(prefix="a0_tests_") as tmp:
        work = Path(tmp)
        (work / "sales.csv").write_text("value\n50\n100\n120\n200\n80\n", encoding="utf-8")

        # 1. Safe audit mode (must not compile or emit output.c)
        r = run_a0(work, "audit.a0", '^{"Audit"->hdr v=seq(10) s=v|>(>5)*>(*2)+ s->out}', "--audit")
        check(
            "Safe --audit mode prints audit and emits no C file",
            r.returncode == 0 and "HUMAN AUDIT" in r.stdout and not (work / "output.c").exists(),
            r.stdout.strip(),
        )

        # 2. Functions, conditionals, repeat loops, and low mode
        r = run_a0(
            work,
            "core.a0",
            '$fee(x,p){~x*p} ^{"Core"->hdr v=seq(200) s=v|>(>100)*>(*1.1)+ f=fee(s,0.1) s->out f->out ?(f>100){"BIG"->out}:{"SMALL"->out} @(2){"OK"->out}} v{mem(v) raw("puts(\\"RAW_OK\\");")}',
        )
        check(
            "Functions ($fn), ?/:, @(), and low mode v{ mem / raw }",
            r.returncode == 0
            and "BIG" in r.stdout
            and r.stdout.count("OK") >= 2
            and "[LOW mem] v @" in r.stdout
            and "RAW_OK" in r.stdout,
            r.stdout.strip(),
        )

        # 3. File input + file output + all 5 reductions (sum, avg, max, min, cnt)
        r = run_a0(
            work,
            "reductions.a0",
            '^{v=file("sales.csv") s=v|>(>=100)*>(*1)+ a=v|>(>=100)*>(*1)avg mx=v|>(>=100)*>(*1)max mn=v|>(>=100)*>(*1)min c=v|>(>=100)*>(*1)cnt s->out a->out mx->out mn->out c->out s->file("result.txt")}',
        )
        saved = (work / "result.txt").read_text(encoding="utf-8").strip() if (work / "result.txt").exists() else ""
        check(
            "CSV load, file write, and reductions (sum/avg/max/min/cnt)",
            r.returncode == 0
            and "s = 420.00" in r.stdout
            and "a = 140.00" in r.stdout
            and "mx = 200.00" in r.stdout
            and "mn = 100.00" in r.stdout
            and "c = 3.00" in r.stdout
            and saved == "420.00",
            f"stdout:\n{r.stdout.strip()}\nresult.txt: {saved!r}",
        )

        # 4. Flexible filters (>=, <=, ==, !=) and maps (+, -, *, /)
        r = run_a0(
            work,
            "v14_pipe.a0",
            '^{v=file("sales.csv") a=v|>(>=100)*>(+10)+ b=v|>(<=100)*>(-5)+ c=v|>(==100)*>(/2)+ d=v|>(!=100)*>(*1)cnt a->out b->out c->out d->out}',
        )
        check(
            "v1.4 flexible pipelines (>=, <=, ==, != and +, -, *, /)",
            r.returncode == 0
            and "a = 450.00" in r.stdout
            and "b = 215.00" in r.stdout
            and "c = 50.00" in r.stdout
            and "d = 4.00" in r.stdout,
            r.stdout.strip(),
        )

        # 5. Structured JSON guard errors
        check_json_error(work, "Guard A0_E201 (mem outside v{})", "^{mem(v)}", "A0_E201")
        check_json_error(work, "Guard A0_E202 (raw outside v{})", '^{raw("puts(1);")}', "A0_E202")
        check_json_error(work, "Guard A0_E203 ($fn inside block)", "^{$f(x){~x}}", "A0_E203")
        check_json_error(work, "Guard A0_E204 (div by zero in pipe)", "^{v=seq(5) x=v|>(>1)*>(/0)+}", "A0_E204")

    print(f"\nSummary: {PASS} passed, {FAIL} failed")
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    main()