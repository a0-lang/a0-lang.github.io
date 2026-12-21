import json
import shutil
import subprocess
import sys
from pathlib import Path

# ============================================================
# A0 (.a0) — Compiler v1.4 (Flexible Parallel Pipelines)
# Layer 1: ASCII micro (canonical syntax for AI / disk)
# Layer 2: Human Audit (automatic plain-English summary)
# ============================================================

SIMBOLOS_1 = {
    "^": "HIGH_MODE",
    "{": "OPEN_BRACKETS",
    "}": "CLOSE_BRACKETS",
    "(": "OPEN_PAIR",
    ")": "CLOSE_PAIR",
    ",": "COMMA",
    "=": "ASSIGN",
    "+": "PLUS",
    "-": "MINUS",
    "*": "MULT",
    "/": "DIV",
    ">": "GREATER",
    "<": "LESS",
    "?": "IF",
    ":": "ELSE",
    "@": "REP",
    "$": "FUNC",
    "~": "RET",
}

SIMBOLOS_2 = {
    "->": "ARROW",
    "|>": "PAIR",
    "*>": "SIMD",
    "==": "EQUAL",
    "!=": "DIFFERENT",
    ">=": "GREATER_EQUAL",
    "<=": "LESS_EQUAL",
}

OPS_COMP = ("GREATER", "LESS", "EQUAL", "DIFFERENT", "GREATER_EQUAL", "LESS_EQUAL")
OPS_MAT = ("PLUS", "MINUS", "MULT", "DIV")

DESTINATIONS = {"out", "hdr", "err"}


class ErrorA0(Exception):
    def __init__(self, code, line, col, reason, fix):
        self.payload = {
            "error": code,
            "line": line,
            "col": col,
            "reason": reason,
            "fix": fix,
        }
        super().__init__(json.dumps(self.payload, ensure_ascii=False, indent=2))


def lexer(code):
    pieces = []
    i, line, column, n = 0, 1, 1, len(code)
    while i < n:
        ch = code[i]
        if ch == "\n":
            i += 1; line += 1; column = 1; continue
        if ch.isspace():
            i += 1; column += 1; continue
        if code[i : i + 2] == "//":
            while i < n and code[i] != "\n":
                i += 1; column += 1
            continue
        if ch == '"':
            li, ci = line, column
            j = i + 1; column += 1
            buf = []
            while j < n and code[j] != '"':
                if code[j] == "\n":
                    raise ErrorA0("A0_E001", li, ci, "Unclosed string literal.", 'Close with (").')
                if code[j] == "\\" and j + 1 < n:
                    buf.append({"n": "\n", '"': '"', "\\": "\\"}.get(code[j + 1], code[j + 1]))
                    j += 2; column += 2; continue
                buf.append(code[j]); j += 1; column += 1
            if j >= n:
                raise ErrorA0("A0_E001", li, ci, "Unclosed string literal.", 'Add (").')
            pieces.append(("TEXT", "".join(buf), li, ci))
            i = j + 1; column += 1; continue
        if ch.isdigit():
            li, ci = line, column; j = i
            while j < n and (code[j].isdigit() or code[j] == "."):
                j += 1; column += 1
            pieces.append(("NUMBER", code[i:j], li, ci))
            i = j; continue
        if code[i : i + 2] in SIMBOLOS_2:
            s2 = code[i : i + 2]
            pieces.append((SIMBOLOS_2[s2], s2, line, column))
            i += 2; column += 2; continue
        if ch == "v" and i + 1 < n and code[i + 1] == "{":
            pieces.append(("LOW_MODE", ch, line, column))
            i += 1; column += 1; continue
        if ch in SIMBOLOS_1:
            pieces.append((SIMBOLOS_1[ch], ch, line, column))
            i += 1; column += 1; continue
        if ch.isalpha() or ch == "_":
            li, ci = line, column; j = i
            while j < n and (code[j].isalnum() or code[j] == "_"):
                j += 1; column += 1
            pieces.append(("WORD", code[i:j], li, ci))
            i = j; continue
        raise ErrorA0("A0_E002", line, column, f"Unknown symbol '{ch}'.", "Use valid A0 ASCII micro syntax.")
    return pieces


def wait(pieces, i, tipo, msg, fix):
    if i >= len(pieces) or pieces[i][0] != tipo:
        if i < len(pieces):
            _, val, lin, col = pieces[i]
            raise ErrorA0("A0_E100", lin, col, f"{msg} (got '{val}').", fix)
        raise ErrorA0("A0_E100", 0, 0, f"{msg} (end of file).", fix)
    return pieces[i], i + 1


def parse_commands(pieces, i, modo="HIGH"):
    n = len(pieces)
    cmds = []
    while i < n and pieces[i][0] != "CLOSE_BRACKETS":
        t, v, l, c = pieces[i]

        if t == "FUNC":
            raise ErrorA0(
                "A0_E203",
                l,
                c,
                "Functions ($name) must be declared outside ^{ } or v{ } blocks.",
                "Move $name(...){ ~... } above ^{ ... }.",
            )

        if t == "WORD" and v == "mem" and i + 1 < n and pieces[i + 1][0] == "OPEN_PAIR":
            if modo != "LOW":
                raise ErrorA0("A0_E201", l, c, "mem() is only allowed inside low mode v{ }.", "Wrap mem(...) inside v{ ... }.")
            var_tok, j = wait(pieces, i + 2, "WORD", "Expected array variable inside mem()", "Ex: mem(v)")
            _, j = wait(pieces, j, "CLOSE_PAIR", "Expected ')' after variable", "Close with ')'.")
            cmds.append({"op": "mem", "var": var_tok[1]})
            i = j; continue

        if t == "WORD" and v == "raw" and i + 1 < n and pieces[i + 1][0] == "OPEN_PAIR":
            if modo != "LOW":
                raise ErrorA0("A0_E202", l, c, "raw() is only allowed inside low mode v{ }.", 'Wrap raw("...") inside v{ ... }.')
            code_tok, j = wait(pieces, i + 2, "TEXT", "Expected C code string inside raw()", 'Ex: raw("/* native */")')
            _, j = wait(pieces, j, "CLOSE_PAIR", "Expected ')'", "Close with ')'.")
            cmds.append({"op": "raw", "code": code_tok[1]})
            i = j; continue

        if t == "RET":
            esq = pieces[i + 1] if i + 1 < n else None
            if not esq or esq[0] not in ("WORD", "NUMBER"):
                raise ErrorA0("A0_E110", l, c, "Expected expression after '~'.", "Ex: ~x*p")
            if i + 3 < n and pieces[i + 2][0] in OPS_MAT and pieces[i + 3][0] in ("WORD", "NUMBER"):
                cmds.append({"op": "ret", "expr": f"{esq[1]} {pieces[i + 2][1]} {pieces[i + 3][1]}"})
                i += 4
            else:
                cmds.append({"op": "ret", "expr": esq[1]})
                i += 2
            continue

        if t == "REP":
            _, j = wait(pieces, i + 1, "OPEN_PAIR", "Expected '(' after '@'", 'Ex: @(3){"OK"->out}')
            num_tok, j = wait(pieces, j, "NUMBER", "Expected loop count", "Ex: @(3){...}")
            _, j = wait(pieces, j, "CLOSE_PAIR", "Expected ')'", "Close with ')'.")
            _, j = wait(pieces, j, "OPEN_BRACKETS", "Expected '{'", "Ex: @(3){...}")
            body, j = parse_commands(pieces, j, modo)
            _, j = wait(pieces, j, "CLOSE_BRACKETS", "Expected '}'", "Close with '}'.")
            cmds.append({"op": "rep", "n": int(float(num_tok[1])), "body": body})
            i = j; continue

        if t == "IF":
            _, j = wait(pieces, i + 1, "OPEN_PAIR", "Expected '(' after '?'", "Ex: ?(t>10){...}:{...}")
            var_tok, j = wait(pieces, j, "WORD", "Expected variable", "Ex: ?(t>10){...}")
            if j >= n or pieces[j][0] not in OPS_COMP:
                raise ErrorA0("A0_E106", l, c, "Invalid comparison operator.", "Use >, <, ==, !=, >= or <=.")
            cmp_op = pieces[j][1]; j += 1
            num_tok, j = wait(pieces, j, "NUMBER", "Expected number", "Ex: ?(t>10){...}")
            _, j = wait(pieces, j, "CLOSE_PAIR", "Expected ')'", "Close with ')'.")
            _, j = wait(pieces, j, "OPEN_BRACKETS", "Expected '{'", "Open block with '{'.")
            then_b, j = parse_commands(pieces, j, modo)
            _, j = wait(pieces, j, "CLOSE_BRACKETS", "Expected '}'", "Close with '}'.")
            else_b = []
            if j < n and pieces[j][0] == "ELSE":
                _, j = wait(pieces, j + 1, "OPEN_BRACKETS", "Expected '{' after ':'", "Ex: :{...}")
                else_b, j = parse_commands(pieces, j, modo)
                _, j = wait(pieces, j, "CLOSE_BRACKETS", "Expected '}'", "Close with '}'.")
            cmds.append({"op": "if", "var": var_tok[1], "cmp": cmp_op, "val": float(num_tok[1]), "then": then_b, "else": else_b})
            i = j; continue

        # Save text to file: "text"->file("name.txt")
        if t == "TEXT" and i + 5 < n and pieces[i + 1][0] == "ARROW" and pieces[i + 2][1] == "file" and pieces[i + 3][0] == "OPEN_PAIR":
            fn_tok, j = wait(pieces, i + 4, "TEXT", "Expected filename string in file()", 'Ex: file("out.txt")')
            _, j = wait(pieces, j, "CLOSE_PAIR", "Expected ')'", "Close with ')'.")
            cmds.append({"op": "file_text", "text": v, "path": fn_tok[1]})
            i = j; continue

        # Save variable to file: var->file("name.txt")
        if t == "WORD" and i + 5 < n and pieces[i + 1][0] == "ARROW" and pieces[i + 2][1] == "file" and pieces[i + 3][0] == "OPEN_PAIR":
            fn_tok, j = wait(pieces, i + 4, "TEXT", "Expected filename string in file()", 'Ex: file("out.txt")')
            _, j = wait(pieces, j, "CLOSE_PAIR", "Expected ')'", "Close with ')'.")
            cmds.append({"op": "file_var", "name": v, "path": fn_tok[1]})
            i = j; continue

        if t == "TEXT" and i + 2 < n and pieces[i + 1][0] == "ARROW" and pieces[i + 2][0] == "WORD":
            raw_dest = pieces[i + 2][1]
            if raw_dest not in DESTINATIONS:
                raise ErrorA0("A0_E103", pieces[i + 2][2], pieces[i + 2][3],
                             f"Unknown destination '{raw_dest}'.", "Use out, hdr, or err.")
            cmds.append({"op": "emit_text", "text": v, "dest": raw_dest})
            i += 3; continue

        if t == "WORD" and i + 2 < n and pieces[i + 1][0] == "ARROW" and pieces[i + 2][1] == "out":
            cmds.append({"op": "emit_var", "name": v})
            i += 3; continue

        if t == "WORD" and i + 1 < n and pieces[i + 1][0] == "ASSIGN":
            name = v
            if i + 2 < n and pieces[i + 2][0] == "WORD" and pieces[i + 2][1] == "seq":
                _, j = wait(pieces, i + 3, "OPEN_PAIR", "Expected '(' after seq", "Ex: v=seq(10000000)")
                num_tok, j = wait(pieces, j, "NUMBER", "Expected array length", "Ex: seq(10000000)")
                _, j = wait(pieces, j, "CLOSE_PAIR", "Expected ')'", "Close with ')'.")
                cmds.append({"op": "seq", "name": name, "n": int(float(num_tok[1]))})
                i = j; continue
            if i + 2 < n and pieces[i + 2][0] == "WORD" and pieces[i + 2][1] == "file":
                _, j = wait(pieces, i + 3, "OPEN_PAIR", "Expected '(' after file", 'Ex: v=file("sales.csv")')
                path_tok, j = wait(pieces, j, "TEXT", "Expected file path string", 'Ex: v=file("sales.csv")')
                _, j = wait(pieces, j, "CLOSE_PAIR", "Expected ')'", "Close with ')'.")
                cmds.append({"op": "load_file", "name": name, "path": path_tok[1]})
                i = j; continue
            if i + 3 < n and pieces[i + 2][0] == "WORD" and pieces[i + 3][0] == "PAIR":
                lst = pieces[i + 2][1]; j = i + 4
                _, j = wait(pieces, j, "OPEN_PAIR", "Expected '(' in filter", "Ex: (>100) or (>=100)")
                if j < n and pieces[j][0] == "WORD":
                    j += 1
                if j >= n or pieces[j][0] not in OPS_COMP:
                    raise ErrorA0("A0_E106", l, c, "Invalid filter operator.", "Use >, <, ==, !=, >=, or <=.")
                fop = pieces[j][1]
                lim_tok, j = wait(pieces, j + 1, "NUMBER", "Expected filter threshold", "Ex: (>=100)")
                _, j = wait(pieces, j, "CLOSE_PAIR", "Expected ')'", "Close with ')'.")
                _, j = wait(pieces, j, "SIMD", "Expected '*>'", "Ex: *>(*1.1)+")
                _, j = wait(pieces, j, "OPEN_PAIR", "Expected '('", "Ex: (*1.1), (+10), (-5), or (/2)")
                if j < n and pieces[j][0] == "WORD":
                    j += 1
                if j >= n or pieces[j][0] not in OPS_MAT:
                    raise ErrorA0("A0_E108", l, c, "Invalid map operator in pipeline.", "Use +, -, *, or / inside *>(...).")
                mop = pieces[j][1]
                fat_tok, j = wait(pieces, j + 1, "NUMBER", "Expected map operand", "Ex: (*1.1)")
                fat_val = float(fat_tok[1])
                if mop == "/" and fat_val == 0.0:
                    raise ErrorA0("A0_E204", fat_tok[2], fat_tok[3], "Division by zero inside pipeline map.", "Use a non-zero divisor inside *>(/...).")
                _, j = wait(pieces, j, "CLOSE_PAIR", "Expected ')'", "Close with ')'.")
                red = "sum"
                if j < n and pieces[j][0] == "PLUS":
                    red = "sum"; j += 1
                elif j < n and pieces[j][0] == "WORD" and pieces[j][1] in ("avg", "max", "min", "cnt"):
                    red = pieces[j][1]; j += 1
                else:
                    raise ErrorA0("A0_E107", l, c, "Expected reduction operator.", "End pipeline with +, avg, max, min, or cnt.")
                cmds.append({"op": "pipe", "dst": name, "lst": lst, "fop": fop, "lim": float(lim_tok[1]), "mop": mop, "fat": fat_val, "red": red})
                i = j; continue
            if i + 3 < n and pieces[i + 2][0] == "WORD" and pieces[i + 3][0] == "OPEN_PAIR":
                fn = pieces[i + 2][1]; j = i + 4; args = []
                while j < n and pieces[j][0] != "CLOSE_PAIR":
                    if pieces[j][0] in ("WORD", "NUMBER"):
                        args.append(pieces[j][1]); j += 1
                    else:
                        raise ErrorA0("A0_E111", pieces[j][2], pieces[j][3], f"Invalid argument '{pieces[j][1]}'.", "Use variables or numbers.")
                    if j < n and pieces[j][0] == "COMMA":
                        j += 1
                _, j = wait(pieces, j, "CLOSE_PAIR", "Expected ')'", "Close with ')'.")
                cmds.append({"op": "call", "dst": name, "fn": fn, "args": args})
                i = j; continue
            if i + 2 < n and pieces[i + 2][0] in ("WORD", "NUMBER"):
                esq = pieces[i + 2][1]
                if i + 4 < n and pieces[i + 3][0] in OPS_MAT and pieces[i + 4][0] in ("WORD", "NUMBER"):
                    cmds.append({"op": "calc", "dst": name, "a": esq, "mop": pieces[i + 3][1], "b": pieces[i + 4][1]})
                    i += 5; continue
                if pieces[i + 2][0] == "NUMBER":
                    cmds.append({"op": "num", "dst": name, "val": float(esq)})
                    i += 3; continue

        raise ErrorA0("A0_E104", l, c, f"Invalid statement at '{v}'.",
                     'Use $fn(a){~a}, ^{...}, v{mem(v)}, @(N){...}, ?(cond){...}:{...}, or "txt"->out.')
    return cmds, i


def parser(pieces):
    funcs, blocks, i, n = [], [], 0, len(pieces)
    while i < n:
        t, v, l, c = pieces[i]
        if t == "FUNC":
            name_tok, j = wait(pieces, i + 1, "WORD", "Expected function name", "Ex: $fee(x,p){~x*p}")
            _, j = wait(pieces, j, "OPEN_PAIR", "Expected '('", "Ex: $fee(x,p){...}")
            params = []
            while j < n and pieces[j][0] != "CLOSE_PAIR":
                pt, j = wait(pieces, j, "WORD", "Expected param name", "Ex: (x,p)")
                params.append(pt[1])
                if j < n and pieces[j][0] == "COMMA":
                    j += 1
            _, j = wait(pieces, j, "CLOSE_PAIR", "Expected ')'", "Close with ')'.")
            _, j = wait(pieces, j, "OPEN_BRACKETS", "Expected '{'", "Ex: $fee(x,p){~x*p}")
            body, j = parse_commands(pieces, j, "HIGH")
            _, j = wait(pieces, j, "CLOSE_BRACKETS", "Expected '}'", "Close with '}'.")
            funcs.append({"name": name_tok[1], "params": params, "body": body})
            i = j; continue
        if t in ("HIGH_MODE", "LOW_MODE"):
            mode = "HIGH" if t == "HIGH_MODE" else "LOW"
            _, i = wait(pieces, i + 1, "OPEN_BRACKETS", f"Missing '{{' after '{v}'", f"Write {v}{{ ... }}.")
            body, i = parse_commands(pieces, i, mode)
            if i >= n or pieces[i][0] != "CLOSE_BRACKETS":
                raise ErrorA0("A0_E105", l, c, f"Unclosed block '{v}{{'", "Add '}'.")
            i += 1
            blocks.append({"mode": mode, "body": body})
            continue
        raise ErrorA0("A0_E101", l, c, f"Expected $fn, ^{{ or v{{, got '{v}'.", "Wrap code in ^{...} or v{...}.")
    return funcs, blocks


def _fmt(x):
    return str(int(x)) if float(x).is_integer() else str(x)


def _audit_cmds(cmds, indent=2):
    out, pad = [], " " * indent
    for idx, cmd in enumerate(cmds, 1):
        op = cmd["op"]
        if op == "emit_text":
            out.append(f'{pad}{idx}. Send text to {cmd["dest"]}: "{cmd["text"]}"')
        elif op == "emit_var":
            out.append(f'{pad}{idx}. Print `{cmd["name"]}`')
        elif op == "file_text":
            out.append(f'{pad}{idx}. Write text to file `{cmd["path"]}`: "{cmd["text"]}"')
        elif op == "file_var":
            out.append(f'{pad}{idx}. Write `{cmd["name"]}` to file `{cmd["path"]}`')
        elif op == "seq":
            out.append(f'{pad}{idx}. Allocate contiguous array `{cmd["name"]}` ({cmd["n"]:,} doubles)')
        elif op == "load_file":
            out.append(f'{pad}{idx}. Load contiguous array `{cmd["name"]}` from file `{cmd["path"]}`')
        elif op == "pipe":
            mop = cmd.get("mop", "*")
            out.append(f'{pad}{idx}. Parallel pipeline -> `{cmd["dst"]}`: `{cmd["lst"]}` filter ({cmd["fop"]} {_fmt(cmd["lim"])}), {mop}{_fmt(cmd["fat"])}, {cmd.get("red", "sum")}')
        elif op == "num":
            out.append(f'{pad}{idx}. Set `{cmd["dst"]} = {_fmt(cmd["val"])}`')
        elif op == "calc":
            out.append(f'{pad}{idx}. Compute `{cmd["dst"]} = {cmd["a"]} {cmd["mop"]} {cmd["b"]}`')
        elif op == "call":
            out.append(f'{pad}{idx}. Call `{cmd["fn"]}({", ".join(cmd["args"])})` -> `{cmd["dst"]}`')
        elif op == "ret":
            out.append(f'{pad}{idx}. Return `{cmd["expr"]}`')
        elif op == "mem":
            out.append(f'{pad}{idx}. [LOW] Inspect RAM address and byte size of `{cmd["var"]}`')
        elif op == "raw":
            out.append(f'{pad}{idx}. [LOW] Inject raw native C: `{cmd["code"]}`')
        elif op == "rep":
            out.append(f'{pad}{idx}. Repeat {cmd["n"]} times:')
            out.extend(_audit_cmds(cmd["body"], indent + 4))
        elif op == "if":
            out.append(f'{pad}{idx}. If `{cmd["var"]} {cmd["cmp"]} {_fmt(cmd["val"])}`:')
            out.extend(_audit_cmds(cmd["then"], indent + 4))
            if cmd["else"]:
                out.append(f'{pad}   Else:')
                out.extend(_audit_cmds(cmd["else"], indent + 4))
    return out


def audit(funcs, blocks):
    lines = []
    for fn in funcs:
        lines.append(f"[FUNCTION `{fn['name']}({', '.join(fn['params'])})`]")
        lines.extend(_audit_cmds(fn["body"]))
    for idx, b in enumerate(blocks, 1):
        lines.append(f"[BLOCK {idx} — {b['mode']} MODE]")
        lines.extend(_audit_cmds(b["body"]))
    return "\n".join(lines)


def _esc(s):
    return s.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def _emit_c(cmds, arrays, indent="    "):
    out = []
    for cmd in cmds:
        op = cmd["op"]
        if op == "emit_text":
            t = _esc(cmd["text"])
            if cmd["dest"] == "out": out.append(f'{indent}puts("{t}");')
            elif cmd["dest"] == "hdr": out.append(f'{indent}puts("=== {t} ===");')
            elif cmd["dest"] == "err": out.append(f'{indent}fprintf(stderr, "ERROR: {t}\\n");')
        elif op == "seq":
            name, n = cmd["name"], cmd["n"]
            arrays[name] = n
            out.append(f"{indent}size_t {name}_len = {n}ULL;")
            out.append(f"{indent}double *{name} = (double *)malloc({name}_len * sizeof(double));")
            out.append(f'{indent}if (!{name}) {{ fprintf(stderr, "Out of memory\\n"); return 1; }}')
            out.append(f"{indent}for (size_t i = 0; i < {name}_len; i++) {name}[i] = (double)((i % 200) + 1);")
        elif op == "load_file":
            name = cmd["name"]
            path = _esc(cmd["path"])
            arrays[name] = -1
            out.append(f"{indent}size_t {name}_len = 0;")
            out.append(f'{indent}double *{name} = a0_load_file("{path}", &{name}_len);')
            out.append(f"{indent}if (!{name}) return 1;")
            out.append(f'{indent}printf("[A0 load] {name}: %llu values from {path}\\n", (unsigned long long){name}_len);')
        elif op == "pipe":
            dst, lst, fop, lim, fat = cmd["dst"], cmd["lst"], cmd["fop"], cmd["lim"], cmd["fat"]
            mop = cmd.get("mop", "*")
            red = cmd.get("red", "sum")
            out.append(f"{indent}double {dst} = 0.0;")
            out.append(f"{indent}double _{dst}_t0 = now_ms();")
            if red == "sum":
                out.append("#ifdef _OPENMP")
                out.append(f"{indent}#pragma omp parallel for if({lst}_len >= 50000) reduction(+:{dst}) schedule(static)")
                out.append("#endif")
                out.append(f"{indent}for (size_t i = 0; i < {lst}_len; i++) {{ double _v = {lst}[i]; {dst} += (_v {fop} {lim}) ? (_v {mop} {fat}) : 0.0; }}")
            elif red == "avg":
                out.append(f"{indent}size_t _{dst}_c = 0;")
                out.append("#ifdef _OPENMP")
                out.append(f"{indent}#pragma omp parallel for if({lst}_len >= 50000) reduction(+:{dst}, _{dst}_c) schedule(static)")
                out.append("#endif")
                out.append(f"{indent}for (size_t i = 0; i < {lst}_len; i++) {{ double _v = {lst}[i]; if (_v {fop} {lim}) {{ {dst} += _v {mop} {fat}; _{dst}_c++; }} }}")
                out.append(f"{indent}{dst} = (_{dst}_c > 0) ? ({dst} / (double)_{dst}_c) : 0.0;")
            elif red == "cnt":
                out.append(f"{indent}size_t _{dst}_c = 0;")
                out.append("#ifdef _OPENMP")
                out.append(f"{indent}#pragma omp parallel for if({lst}_len >= 50000) reduction(+:_{dst}_c) schedule(static)")
                out.append("#endif")
                out.append(f"{indent}for (size_t i = 0; i < {lst}_len; i++) {{ if ({lst}[i] {fop} {lim}) _{dst}_c++; }}")
                out.append(f"{indent}{dst} = (double)_{dst}_c;")
            elif red == "max":
                out.append(f"{indent}{dst} = -1e308;")
                out.append("#ifdef _OPENMP")
                out.append(f"{indent}#pragma omp parallel for if({lst}_len >= 50000) reduction(max:{dst}) schedule(static)")
                out.append("#endif")
                out.append(f"{indent}for (size_t i = 0; i < {lst}_len; i++) {{ double _v = {lst}[i]; if (_v {fop} {lim}) {{ double _x = _v {mop} {fat}; if (_x > {dst}) {dst} = _x; }} }}")
            elif red == "min":
                out.append(f"{indent}{dst} = 1e308;")
                out.append("#ifdef _OPENMP")
                out.append(f"{indent}#pragma omp parallel for if({lst}_len >= 50000) reduction(min:{dst}) schedule(static)")
                out.append("#endif")
                out.append(f"{indent}for (size_t i = 0; i < {lst}_len; i++) {{ double _v = {lst}[i]; if (_v {fop} {lim}) {{ double _x = _v {mop} {fat}; if (_x < {dst}) {dst} = _x; }} }}")
            out.append(f"{indent}double _{dst}_t1 = now_ms();")
            out.append("#ifdef _OPENMP")
            out.append(f'{indent}printf("[A0 {red}: %.3f ms | threads: %d]\\n", _{dst}_t1 - _{dst}_t0, omp_get_max_threads());')
            out.append("#else")
            out.append(f'{indent}printf("[A0 {red}: %.3f ms | threads: 1]\\n", _{dst}_t1 - _{dst}_t0);')
            out.append("#endif")
        elif op == "num":
            out.append(f"{indent}double {cmd['dst']} = {cmd['val']};")
        elif op == "calc":
            out.append(f"{indent}double {cmd['dst']} = (double)({cmd['a']}) {cmd['mop']} (double)({cmd['b']});")
        elif op == "call":
            out.append(f"{indent}double {cmd['dst']} = a0_{cmd['fn']}({', '.join(cmd['args'])});")
        elif op == "ret":
            out.append(f"{indent}return (double)({cmd['expr']});")
        elif op == "emit_var":
            out.append(f'{indent}printf("%s = %.2f\\n", "{cmd["name"]}", {cmd["name"]});')
        elif op == "file_text":
            p, t = _esc(cmd["path"]), _esc(cmd["text"])
            out.append(f'{indent}{{ FILE *_f = fopen("{p}", "w"); if (_f) {{ fputs("{t}\\n", _f); fclose(_f); }} }}')
        elif op == "file_var":
            p, vn = _esc(cmd["path"]), cmd["name"]
            out.append(f'{indent}{{ FILE *_f = fopen("{p}", "w"); if (_f) {{ fprintf(_f, "%.2f\\n", {vn}); fclose(_f); }} }}')
        elif op == "mem":
            vn = cmd["var"]
            out.append(f'{indent}printf("[LOW mem] {vn} @ %p | %llu bytes\\n", (void*){vn}, (unsigned long long)({vn}_len * sizeof(double)));')
        elif op == "raw":
            out.append(f"{indent}{cmd['code']}")
        elif op == "rep":
            out.append(f"{indent}for (int _r = 0; _r < {cmd['n']}; _r++) {{")
            out.extend(_emit_c(cmd["body"], arrays, indent + "    "))
            out.append(f"{indent}}}")
        elif op == "if":
            out.append(f"{indent}if ({cmd['var']} {cmd['cmp']} {cmd['val']}) {{")
            out.extend(_emit_c(cmd["then"], arrays, indent + "    "))
            if cmd["else"]:
                out.append(f"{indent}}} else {{")
                out.extend(_emit_c(cmd["else"], arrays, indent + "    "))
            out.append(f"{indent}}}")
    return out


def gen_c(funcs, blocks):
    lines = [
        "#include <ctype.h>",
        "#include <stdio.h>",
        "#include <stdlib.h>",
        "#include <time.h>",
        "#ifdef _WIN32",
        "#include <windows.h>",
        "#endif",
        "#ifdef _OPENMP",
        "#include <omp.h>",
        "#endif",
        "",
        "static double now_ms(void) {",
        "    struct timespec ts;",
        "    clock_gettime(CLOCK_MONOTONIC, &ts);",
        "    return (double)ts.tv_sec * 1000.0 + (double)ts.tv_nsec / 1e6;",
        "}",
        "",
        "static double *a0_load_file(const char *path, size_t *out_len) {",
        '    FILE *fp = fopen(path, "r");',
        "    if (!fp) {",
        '        fprintf(stderr, "ERROR: Cannot open file \'%s\'\\n", path);',
        "        return NULL;",
        "    }",
        "    size_t cap = 1024, n = 0;",
        "    double *arr = (double *)malloc(cap * sizeof(double));",
        "    if (!arr) { fclose(fp); return NULL; }",
        "    char buf[4096];",
        "    while (fgets(buf, sizeof(buf), fp)) {",
        "        char *p = buf;",
        "        while (*p) {",
        "            while (*p && (isspace((unsigned char)*p) || *p == ',' || *p == ';')) p++;",
        "            if (!*p) break;",
        "            char *end = NULL;",
        "            double val = strtod(p, &end);",
        "            if (end != p) {",
        "                if (n >= cap) {",
        "                    cap *= 2;",
        "                    double *tmp = (double *)realloc(arr, cap * sizeof(double));",
        "                    if (!tmp) { free(arr); fclose(fp); return NULL; }",
        "                    arr = tmp;",
        "                }",
        "                arr[n++] = val;",
        "                p = end;",
        "            } else {",
        "                while (*p && !isspace((unsigned char)*p) && *p != ',' && *p != ';') p++;",
        "            }",
        "        }",
        "    }",
        "    fclose(fp);",
        "    *out_len = n;",
        "    return arr;",
        "}",
        "",
    ]
    for fn in funcs:
        params = ", ".join(f"double {p}" for p in fn["params"]) or "void"
        lines.append(f"static double a0_{fn['name']}({params}) {{")
        lines.extend(_emit_c(fn["body"], {}, "    "))
        lines.append("}")
        lines.append("")
    lines.extend(["int main(void) {", "#ifdef _WIN32", "    SetConsoleOutputCP(65001);", "#endif"])
    arrays = {}
    for b in blocks:
        lines.append(f"    /* {b['mode']} MODE */")
        lines.extend(_emit_c(b["body"], arrays))
    for name in arrays:
        lines.append(f"    free({name});")
    lines.extend(["    return 0;", "}"])
    return "\n".join(lines) + "\n"


def main():
    entry = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("demo9.a0")
    if not entry.exists():
        print(f"File '{entry}' not found.")
        raise SystemExit(1)

    source = entry.read_text(encoding="utf-8")
    try:
        funcs, blocks = parser(lexer(source))
    except ErrorA0 as err:
        print("=== A0 STRUCTURED ERROR (for AI) ===")
        print(err)
        raise SystemExit(1)

    print(f"=== LAYER 1: ASCII MICRO ({len(source.strip().encode('utf-8'))} bytes) ===")
    print(source.strip())
    print("\n=== LAYER 2: HUMAN AUDIT ===")
    print(audit(funcs, blocks))
    if "--audit" in sys.argv:
        print("\n[OK] Audit-only mode (--audit). Nothing compiled or executed.")
        return

    c_file = Path("output.c")
    c_file.write_text(gen_c(funcs, blocks), encoding="utf-8")
    print(f"\n[OK] '{c_file}' generated.")

    if shutil.which("gcc"):
        exe = "output.exe" if sys.platform == "win32" else "./output"
        res = subprocess.run(["gcc", "-O3", "-march=native", "-fopenmp", str(c_file), "-o", exe])
        if res.returncode != 0:
            res = subprocess.run(["gcc", "-O3", "-march=native", str(c_file), "-o", exe])
        if res.returncode == 0:
            print(f"[OK] Compiled: {exe}\n")
            print("=== A0 NATIVE OUTPUT ===")
            run = subprocess.run(
                [f"./{exe}" if sys.platform == "win32" else exe],
                capture_output=True, text=True, encoding="utf-8", errors="replace",
            )
            print(run.stdout.strip())
    else:
        print("[Notice] gcc not found — emitted output.c only.")


if __name__ == "__main__":
    main()