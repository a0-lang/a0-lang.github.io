#!/usr/bin/env python3
"""Qyr v2.4 — a typed, compiled language designed for reliable AI authoring.

Quick examples:
  fn square(x: num) -> num { return x * x; }
  let values = seq(1000) |> filter(x > 10) |> map(x * 2) |> reduce(sum);
  print values;
  let data = load("numbers.csv", true);   // true skips the first non-empty line
  let more = [1, 2, 3, 4];
  print more[2];
  assert values > 0, "values must be positive";

Qyr emits portable C99, deterministic typed IR, and structured JSON diagnostics.
The compiler is intentionally a single dependency-free Python file.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

VERSION = "2.4.0"
IR_VERSION = 2
MAX_REPEAT = 100_000_000
MAX_ARRAY = 100_000_000
MAX_STRING = 100_000_000


class QyrError(Exception):
    """A stable, machine-readable compiler/runtime-facing error."""

    def __init__(self, code: str, message: str, line: int = 1, col: int = 1,
                 hint: str = ""):
        self.code, self.message, self.line, self.col, self.hint = (
            code, message, line, col, hint)
        self.located = False
        super().__init__(f"{code} at {line}:{col}: {message}" +
                         (f" Hint: {hint}" if hint else ""))

    def as_dict(self):
        return {"error": self.code, "message": self.message, "line": self.line,
                "column": self.col, "hint": self.hint}


@dataclass(frozen=True)
class Token:
    kind: str
    value: Any
    line: int
    col: int


RESERVED = frozenset({
    "fn", "let", "set", "return", "print", "emit", "if", "else", "repeat",
    "while", "break", "continue", "assert", "array", "save", "low", "mem",
    "raw", "load", "seq", "filter", "map", "reduce", "true", "false",
})
NUMERIC = ("num", "int")
TYPES = ("num", "int", "bool", "txt", "array")
REDUCERS = ("sum", "avg", "min", "max", "count")
MATH_UNARY = ("abs", "sqrt", "floor", "ceil", "round", "sin", "cos", "tan", "log", "exp")
MATH_BINARY = ("min", "max", "pow")
SPECIAL_BUILTINS = ("len", "str", "num")
BUILTINS = MATH_UNARY + MATH_BINARY + SPECIAL_BUILTINS
PURE_MATH = frozenset(MATH_UNARY + MATH_BINARY)
COMPOUND = {"+=": "+", "-=": "-", "*=": "*", "/=": "/", "%=": "%"}


class Lexer:
    """Tokenize Qyr with precise source positions.

    Numeric literals are finite IEEE-754 doubles at lex time. Strings are Python
    Unicode strings that are encoded as NUL-free UTF-8 when emitted to C.
    """

    TWO = {"->", "==", "!=", "<=", ">=", "|>", "&&", "||", "**",
           "+=", "-=", "*=", "/=", "%="}
    SINGLE = set("(){}[],;:+-*/%<>=!|")
    ESCAPES = {"n": "\n", "r": "\r", "t": "\t", "b": "\b", "f": "\f",
               '"': '"', "'": "'", "\\": "\\", "/": "/"}
    DIGITS = "0123456789"

    def __init__(self, source: str):
        self.s = source
        self.i = 1 if source.startswith("\ufeff") else 0
        self.line, self.col = 1, 1

    def advance(self):
        ch = self.s[self.i]
        self.i += 1
        if ch == "\n":
            self.line, self.col = self.line + 1, 1
        else:
            self.col += 1
        return ch

    def _hex(self, count: int, line: int, col: int) -> int:
        digits = []
        for _ in range(count):
            if self.i >= len(self.s) or self.s[self.i] not in "0123456789abcdefABCDEF":
                raise QyrError("QYR-L004", "invalid Unicode escape in string", line, col,
                              "use \\uXXXX with four hexadecimal digits")
            digits.append(self.advance())
        return int("".join(digits), 16)

    def _escape(self, line: int, col: int) -> str:
        if self.i >= len(self.s):
            raise QyrError("QYR-L001", "unterminated string", line, col, 'close with "')
        esc = self.advance()
        if esc in self.ESCAPES:
            return self.ESCAPES[esc]
        if esc == "u":
            code = self._hex(4, line, col)
            if 0xD800 <= code <= 0xDBFF:
                if not self.s.startswith("\\u", self.i):
                    raise QyrError("QYR-L004", "unpaired high surrogate in \\u escape",
                                  line, col, "write the full Unicode scalar value")
                self.advance()
                self.advance()
                low = self._hex(4, line, col)
                if not 0xDC00 <= low <= 0xDFFF:
                    raise QyrError("QYR-L004", "unpaired high surrogate in \\u escape", line, col)
                code = 0x10000 + ((code - 0xD800) << 10) + (low - 0xDC00)
            elif 0xDC00 <= code <= 0xDFFF:
                raise QyrError("QYR-L004", "unpaired low surrogate in \\u escape", line, col)
            if code == 0:
                raise QyrError("QYR-L004", "NUL characters are not allowed in strings", line, col)
            return chr(code)
        if esc == "U":
            code = self._hex(8, line, col)
            if code == 0 or code > 0x10FFFF or 0xD800 <= code <= 0xDFFF:
                raise QyrError("QYR-L004", "invalid Unicode scalar in \\U escape", line, col)
            return chr(code)
        raise QyrError("QYR-L004", f"unknown string escape \\{esc}", line, col,
                      "use \\\\ for a literal backslash")

    def tokens(self):
        out = []
        s = self.s
        while self.i < len(s):
            ch = s[self.i]
            if ch.isspace():
                self.advance()
                continue
            if s.startswith("//", self.i) or ch == "#":
                while self.i < len(s) and s[self.i] != "\n":
                    self.advance()
                continue
            line, col = self.line, self.col
            if ch == '"':
                self.advance()
                buf = []
                while self.i < len(s) and s[self.i] != '"':
                    c = self.advance()
                    if c == "\n":
                        raise QyrError("QYR-L001", "newline in string literal", line, col)
                    if c == "\x00":
                        raise QyrError("QYR-L004", "NUL characters are not allowed in strings", line, col)
                    if 0xD800 <= ord(c) <= 0xDFFF:
                        raise QyrError("QYR-L004", "unpaired surrogate is not allowed in a string", line, col)
                    if c == "\\":
                        buf.append(self._escape(line, col))
                    else:
                        buf.append(c)
                if self.i >= len(s):
                    raise QyrError("QYR-L001", "unterminated string", line, col, 'close with "')
                self.advance()
                out.append(Token("STRING", "".join(buf), line, col))
                continue
            if ch in self.DIGITS or (ch == "." and self.i + 1 < len(s) and s[self.i + 1] in self.DIGITS):
                start = self.i
                if ch == ".":
                    self.advance()
                    while self.i < len(s) and s[self.i] in self.DIGITS:
                        self.advance()
                else:
                    while self.i < len(s) and s[self.i] in self.DIGITS:
                        self.advance()
                    if self.i < len(s) and s[self.i] == ".":
                        self.advance()
                        while self.i < len(s) and s[self.i] in self.DIGITS:
                            self.advance()
                if self.i < len(s) and s[self.i] in "eE":
                    self.advance()
                    if self.i < len(s) and s[self.i] in "+-":
                        self.advance()
                    exp_start = self.i
                    while self.i < len(s) and s[self.i] in self.DIGITS:
                        self.advance()
                    if exp_start == self.i:
                        raise QyrError("QYR-L002", "invalid exponent", line, col)
                if self.i < len(s) and ((s[self.i].isascii() and (s[self.i].isalnum() or s[self.i] == "_"))
                                        or s[self.i] == "."):
                    raise QyrError("QYR-L002", "malformed number", line, col)
                text = s[start:self.i]
                try:
                    val = float(text)
                except ValueError:
                    raise QyrError("QYR-L002", f"invalid number {text}", line, col)
                if not math.isfinite(val):
                    raise QyrError("QYR-L002", "number must be finite", line, col)
                out.append(Token("NUMBER", val, line, col))
                continue
            if (ch.isascii() and ch.isalpha()) or ch == "_":
                start = self.i
                while self.i < len(s) and ((s[self.i].isascii() and s[self.i].isalnum()) or s[self.i] == "_"):
                    self.advance()
                out.append(Token("IDENT", s[start:self.i], line, col))
                continue
            pair = s[self.i:self.i + 2]
            if pair in self.TWO:
                self.advance()
                self.advance()
                out.append(Token(pair, pair, line, col))
                continue
            if ch in self.SINGLE:
                self.advance()
                out.append(Token(ch, ch, line, col))
                continue
            shown = repr(ch) if not ch.isprintable() or ch == "\x00" else ch
            raise QyrError("QYR-L003", f"unexpected character {shown!r}", line, col)
        out.append(Token("EOF", None, self.line, self.col))
        return out


class Parser:
    """Recursive-descent/Pratt parser producing a JSON-friendly annotated AST."""

    PRECEDENCE = {"||": 1, "&&": 2, "==": 3, "!=": 3, "<": 4, "<=": 4, ">": 4, ">=": 4,
                  "+": 5, "-": 5, "*": 6, "/": 6, "%": 6, "**": 7}

    def __init__(self, tokens):
        self.t, self.i = tokens, 0

    def cur(self):
        return self.t[self.i]

    def at(self, kind):
        return self.cur().kind == kind

    def take(self):
        tok = self.cur()
        self.i += 1
        return tok

    def accept(self, kind):
        if self.at(kind):
            return self.take()
        return None

    def expect(self, kind, hint=""):
        if not self.at(kind):
            t = self.cur()
            raise QyrError("QYR-P001", f"expected {kind}, got {t.kind} {t.value!r}", t.line, t.col, hint)
        return self.take()

    def ident(self):
        tok = self.cur()
        if tok.kind != "IDENT":
            raise QyrError("QYR-P001", f"expected IDENT, got {tok.kind} {tok.value!r}",
                          tok.line, tok.col, "use a valid identifier")
        if tok.value in RESERVED:
            raise QyrError("QYR-P008", f"{tok.value!r} is a reserved keyword", tok.line, tok.col,
                          "choose a different identifier")
        return self.take().value

    def type_name(self):
        tok = self.cur()
        if tok.kind != "IDENT":
            raise QyrError("QYR-P001", f"expected a type name, got {tok.kind} {tok.value!r}",
                          tok.line, tok.col)
        return self.take().value

    def mark(self, node, tok):
        node.setdefault("_pos", (tok.line, tok.col))
        return node

    def parse(self):
        items = []
        while not self.at("EOF"):
            if self.at("IDENT") and self.cur().value == "fn":
                tok = self.cur()
                items.append(self.mark(self.function(), tok))
            else:
                items.append(self.statement())
        return {"kind": "program", "items": items}

    def function(self):
        self.take()
        name = self.ident()
        self.expect("(")
        params = []
        if not self.at(")"):
            while True:
                p = self.ident()
                typ = None
                if self.accept(":"):
                    typ = self.type_name()
                params.append({"name": p, "type": typ})
                if not self.accept(",") or self.at(")"):
                    break
        self.expect(")", 'close the parameter list with )')
        ret = None
        if self.accept("->"):
            ret = self.type_name()
        body = self.block()
        return {"kind": "function", "name": name, "params": params, "return_type": ret, "body": body}

    def block(self):
        self.expect("{", "open the block with {")
        body = []
        while not self.at("}") and not self.at("EOF"):
            body.append(self.statement())
        self.expect("}", "close the block with }")
        return body

    def _value(self):
        value = self.expr()
        self.accept(";")
        return value

    def _assignment_value(self, name, tok, op_tok=None):
        """Parse `= rhs` (no op_tok) or desugar a compound assignment to `name = name op rhs`."""
        if op_tok is None:
            return {"kind": "set", "name": name, "value": self._value()}
        rhs = self._value()
        var = self.mark({"kind": "var", "name": name}, tok)
        binary = self.mark({"kind": "binary", "op": COMPOUND[op_tok.kind], "left": var, "right": rhs}, op_tok)
        return {"kind": "set", "name": name, "value": binary}

    def _statement(self):
        t = self.cur()
        if t.kind == "IDENT":
            kw = t.value
            if kw == "let":
                self.take()
                name = self.ident()
                typ = None
                if self.accept(":"):
                    typ = self.type_name()
                self.expect("=", "let bindings need an initializer")
                value = self._value()
                return {"kind": "let", "name": name, "type": typ, "value": value}
            if kw == "set":
                self.take()
                name_tok = self.cur()
                name = self.ident()
                if self.at("="):
                    self.take()
                    return self._assignment_value(name, name_tok)
                if self.cur().kind in COMPOUND:
                    return self._assignment_value(name, name_tok, self.take())
                t = self.cur()
                raise QyrError("QYR-P001", f"expected =, got {t.kind} {t.value!r}", t.line, t.col,
                              "assign with =, +=, -=, *=, /=, or %=")
            if kw == "return":
                self.take()
                has_value = not (self.at(";") or self.at("}") or self.at("EOF"))
                value = self.expr() if has_value else None
                self.accept(";")
                return {"kind": "return", "value": value}
            if kw == "print":
                self.take()
                return {"kind": "print", "value": self._value()}
            if kw == "emit":
                self.take()
                value = self.expr()
                self.expect("->")
                dest = self.ident()
                if dest not in ("out", "err", "hdr"):
                    raise QyrError("QYR-P002", "emit destination must be out, err, or hdr", t.line, t.col)
                self.accept(";")
                return {"kind": "emit", "value": value, "dest": dest}
            if kw == "if":
                self.take()
                cond = self.expr()
                yes = self.block()
                no = []
                if self.at("IDENT") and self.cur().value == "else":
                    self.take()
                    if self.at("IDENT") and self.cur().value == "if":
                        no = [self.statement()]
                    else:
                        no = self.block()
                return {"kind": "if", "condition": cond, "then": yes, "else": no}
            if kw == "repeat":
                self.take()
                count = self.expr()
                return {"kind": "repeat", "count": count, "body": self.block()}
            if kw == "while":
                self.take()
                cond = self.expr()
                return {"kind": "while", "condition": cond, "body": self.block()}
            if kw in ("break", "continue"):
                self.take()
                self.accept(";")
                return {"kind": kw}
            if kw == "assert":
                self.take()
                cond = self.expr()
                message = None
                if self.accept(","):
                    message = self.expect("STRING", "assert messages must be string literals").value
                self.accept(";")
                return {"kind": "assert", "condition": cond, "message": message}
            if kw == "array":
                self.take()
                name = self.ident()
                self.expect("=", "array bindings need an initializer")
                value = self._value()
                return {"kind": "array", "name": name, "value": value}
            if kw == "save":
                self.take()
                value = self.expr()
                self.expect("->")
                self.expect("IDENT")
                if self.t[self.i - 1].value != "file":
                    raise QyrError("QYR-P003", "expected file(...) destination", t.line, t.col)
                self.expect("(")
                path = self.expect("STRING", "save paths must be string literals").value
                self.expect(")")
                self.accept(";")
                return {"kind": "save", "value": value, "path": path}
            if kw == "low":
                self.take()
                return {"kind": "low", "body": self.block()}
            if kw == "mem":
                self.take()
                self.expect("(")
                name = self.ident()
                self.expect(")")
                self.accept(";")
                return {"kind": "mem", "name": name}
            if kw == "raw":
                self.take()
                self.expect("(")
                code = self.expect("STRING", "raw() expects a C source string").value
                self.expect(")")
                self.accept(";")
                return {"kind": "raw", "code": code}
            if kw == "fn":
                raise QyrError("QYR-P004", "functions must be declared at top level", t.line, t.col)
        if t.kind == "IDENT" and self.i + 1 < len(self.t) and self.t[self.i + 1].kind in (("=",) + tuple(COMPOUND)):
            name = self.ident()
            op_tok = self.take()
            return self._assignment_value(name, t, None if op_tok.kind == "=" else op_tok)
        raise QyrError("QYR-P004", f"unexpected statement starting with {t.value!r}", t.line, t.col,
                      "use let, set, print, emit, if, while, repeat, fn, array, save, or low")

    def statement(self):
        tok = self.cur()
        return self.mark(self._statement(), tok)

    def _arguments(self):
        args = []
        if not self.at(")"):
            while True:
                args.append(self.expr())
                if not self.accept(",") or self.at(")"):
                    break
        self.expect(")", "close the argument list with )")
        return args

    def expr(self, min_prec=0):
        left = self.prefix()
        while True:
            tok = self.cur()
            if tok.kind == "[" and min_prec <= 8:
                self.take()
                idx = self.expr()
                self.expect("]", "close the index with ]")
                left = self.mark({"kind": "index", "target": left, "index": idx}, tok)
                continue
            # Pipeline has the lowest precedence and is parsed as a dedicated chain.
            if tok.kind == "|>" and min_prec <= 0:
                self.take()
                stage_tok = self.cur()
                if stage_tok.kind != "IDENT":
                    raise QyrError("QYR-P005", "expected a pipeline stage name", stage_tok.line, stage_tok.col)
                self.take()
                stage = stage_tok.value
                self.expect("(", "pipeline stages use filter(...), map(...), or reduce(...)")
                args = self._arguments()
                if stage not in ("filter", "map", "reduce"):
                    raise QyrError("QYR-P005", f"unknown pipeline stage {stage}", tok.line, tok.col)
                left = self.mark({"kind": "pipeline", "input": left, "stage": stage, "args": args}, tok)
                continue
            op = tok.kind
            prec = self.PRECEDENCE.get(op, -1)
            if prec < min_prec:
                break
            self.take()
            # ** is right-associative; the other operators are left-associative.
            right = self.expr(prec if op == "**" else prec + 1)
            left = self.mark({"kind": "binary", "op": op, "left": left, "right": right}, tok)
        return left

    def _prefix(self):
        tok = self.take()
        if tok.kind == "NUMBER":
            return {"kind": "number", "value": tok.value}
        if tok.kind == "STRING":
            return {"kind": "string", "value": tok.value}
        if tok.kind in ("-", "!"):
            return {"kind": "unary", "op": tok.kind, "value": self.expr(7)}
        if tok.kind == "(":
            e = self.expr()
            self.expect(")", "close the expression with )")
            return e
        if tok.kind == "[":
            items = []
            if not self.at("]"):
                while True:
                    items.append(self.expr())
                    if not self.accept(",") or self.at("]"):
                        break
            self.expect("]", "close the array literal with ]")
            return {"kind": "array_literal", "items": items}
        if tok.kind == "IDENT":
            name = tok.value
            if name in ("true", "false"):
                return {"kind": "bool", "value": name == "true"}
            if self.accept("("):
                args = self._arguments()
                if name == "load":
                    if len(args) not in (1, 2) or args[0]["kind"] != "string":
                        raise QyrError("QYR-P009", "load expects a literal path and an optional boolean",
                                      tok.line, tok.col, 'for example: load("data.csv", true)')
                    skip = False
                    if len(args) == 2:
                        if args[1]["kind"] != "bool":
                            raise QyrError("QYR-P009", "load's second argument must be true or false",
                                          tok.line, tok.col)
                        skip = args[1]["value"]
                    return {"kind": "load", "path": args[0]["value"], "skip_header": skip}
                if name == "seq":
                    return {"kind": "seq", "count": args[0] if len(args) == 1 else self.mark(
                        {"kind": "call", "name": "seq", "args": args}, tok)}
                return {"kind": "call", "name": name, "args": args}
            return {"kind": "var", "name": name}
        raise QyrError("QYR-P006", f"expected expression, got {tok.kind}", tok.line, tok.col)

    def prefix(self):
        tok = self.cur()
        return self.mark(self._prefix(), tok)


def err(code, message, hint=""):
    return QyrError(code, message, hint=hint)


def compatible(expected, actual):
    return expected == actual or (expected == "num" and actual == "int")


def locate(error, node):
    """Attach a node's position, keeping the innermost already-attached one."""
    if not getattr(error, "located", False) and "_pos" in node:
        located = QyrError(error.code, error.message, *node["_pos"], error.hint)
        located.located = True
        return located
    return error


class Semantic:
    """Type, scope, control-flow, and path-safety checker.

    Every inferred expression receives `_type`, which is omitted from executable
    IR annotations except as `inferred_type` in the public IR.
    """

    def __init__(self, allow_unsafe=False):
        self.functions, self.types, self.ret, self.low, self.loop_depth = {}, {}, None, 0, 0
        self.allow_unsafe = allow_unsafe

    def check(self, program):
        funcs = [x for x in program["items"] if x["kind"] == "function"]
        for fn in funcs:
            name = fn["name"]
            if name in self.functions or name in BUILTINS or name in ("seq", "load"):
                raise locate(err("QYR-S009", f"function {name!r} is already defined"), fn)
            params = [p["name"] for p in fn["params"]]
            if len(params) != len(set(params)):
                raise locate(err("QYR-S001", f"duplicate parameter in {name}"), fn)
            for declared in [p["type"] or "num" for p in fn["params"]] + [fn["return_type"] or "num"]:
                if declared not in TYPES:
                    raise locate(err("QYR-S007", f"unknown type {declared}"), fn)
            self.functions[name] = fn
        for fn in funcs:
            self.ret = fn["return_type"] or "num"
            self.loop_depth = 0
            self.block(fn["body"], {p["name"]: p["type"] or "num" for p in fn["params"]})
            if not self.returns(fn["body"]):
                raise locate(err("QYR-S010", f"function {fn['name']!r} does not return on every path"), fn)
        self.ret = None
        self.loop_depth = 0
        scope = {}  # One shared lexical scope for top-level statements.
        for item in program["items"]:
            if item["kind"] != "function":
                self.stmt(item, scope)
        return program

    def known(self, declared):
        if declared not in TYPES:
            raise err("QYR-S007", f"unknown type {declared}")

    def returns(self, stmts):
        for s in stmts:
            if s["kind"] == "return":
                return True
            if s["kind"] == "if" and self.returns(s["then"]) and self.returns(s["else"]):
                return True
            if s["kind"] == "low" and self.returns(s["body"]):
                return True
        return False

    def exits(self, s):
        """Whether a statement unconditionally leaves its current sequence."""
        kind = s["kind"]
        if kind in ("return", "break", "continue"):
            return True
        if kind == "if":
            return self.exits_block(s["then"]) and self.exits_block(s["else"])
        if kind == "low":
            return self.exits_block(s["body"])
        return False

    def exits_block(self, stmts):
        for s in stmts:
            if self.exits(s):
                return True
        return False

    def block(self, stmts, parent):
        self.sequence(stmts, dict(parent))

    def sequence(self, stmts, scope):
        for i, s in enumerate(stmts):
            self.stmt(s, scope)
            if i + 1 < len(stmts) and self.exits(s):
                raise locate(err("QYR-S013", "unreachable code after control-flow exit"), stmts[i + 1])

    def need(self, e, scope, expected, what):
        actual = self.infer(e, scope)
        if not compatible(expected, actual):
            raise err("QYR-S003", f"{what}: expected {expected}, got {actual}")

    def path(self, p):
        parts = p.replace("\\", "/").split("/")
        if not self.allow_unsafe and (p.startswith(("/", "\\")) or ".." in parts or ":" in p):
            raise err("QYR-C008", f"path {p!r} leaves the working folder",
                      "use a relative path or --allow-unsafe")

    def stmt(self, s, scope):
        try:
            self._stmt(s, scope)
        except QyrError as e:
            raise locate(e, s)

    def _stmt(self, s, scope):
        k = s["kind"]
        if k in ("let", "array"):
            if s["name"] in scope:
                raise err("QYR-S006", f"{s['name']!r} is already declared", f"use: set {s['name']} = ...")
            actual = self.infer(s["value"], scope)
            declared = "array" if k == "array" else (s.get("type") or actual)
            self.known(declared)
            if not compatible(declared, actual):
                raise err("QYR-S008", f"cannot initialize {declared} with {actual}")
            scope[s["name"]] = s["_type"] = declared
        elif k == "set":
            self.need(s["value"], scope, self.lookup(scope, s["name"]), f"assignment to {s['name']!r}")
        elif k in ("print", "emit"):
            if self.infer(s["value"], scope) == "array":
                raise err("QYR-S011", "cannot print an array", "index it or reduce it first")
        elif k == "save":
            self.path(s["path"])
            self.need(s["value"], scope, "num", "save")
        elif k == "if":
            self.need(s["condition"], scope, "bool", "if condition")
            self.block(s["then"], scope)
            self.block(s["else"], scope)
        elif k == "repeat":
            self.need(s["count"], scope, "num", "repeat count")
            n, sign = s["count"], 1
            if n["kind"] == "unary" and n["op"] == "-":
                n, sign = n["value"], -1
            if n["kind"] == "number":
                v = sign * n["value"]
                if not (0 <= v <= MAX_REPEAT and v.is_integer()):
                    raise err("QYR-S014", f"repeat count must be a whole number from 0 to {MAX_REPEAT}")
            self.loop_depth += 1
            try:
                self.block(s["body"], scope)
            finally:
                self.loop_depth -= 1
        elif k == "while":
            self.need(s["condition"], scope, "bool", "while condition")
            self.loop_depth += 1
            try:
                self.block(s["body"], scope)
            finally:
                self.loop_depth -= 1
        elif k in ("break", "continue"):
            if not self.loop_depth:
                raise err("QYR-S018" if k == "break" else "QYR-S019", f"{k} is only allowed inside a loop")
        elif k == "assert":
            self.need(s["condition"], scope, "bool", "assert condition")
        elif k == "return":
            if self.ret is None:
                raise err("QYR-S012", "return is only allowed inside a function")
            if s["value"] is None:
                raise err("QYR-S012", "return needs a value")
            self.need(s["value"], scope, self.ret, "return")
        elif k == "low":  # low { } deliberately shares the surrounding scope and C block
            self.low += 1
            try:
                self.sequence(s["body"], scope)
            finally:
                self.low -= 1
        elif k == "raw":
            if not self.low:
                raise err("QYR-S015", "raw() is only allowed inside low { }")
        elif k == "mem":
            if self.lookup(scope, s["name"]) != "array":
                raise err("QYR-S003", "mem() expects an array")
        else:
            raise err("QYR-S000", f"unsupported statement {k}")

    def lookup(self, scope, name):
        if name not in scope:
            raise err("QYR-S002", f"undefined variable {name!r}")
        return scope[name]

    def infer(self, e, scope):
        try:
            t = self._infer(e, scope)
        except QyrError as x:
            raise locate(x, e)
        self.types[id(e)] = t
        e["_type"] = t
        return t

    def _numeric_builtin(self, name, args, scope, preserve_int=False):
        if len(args) == 1:
            t = self.infer(args[0], scope)
            if t not in NUMERIC:
                raise err("QYR-S003", f"argument of {name}: expected num, got {t}")
            return t if preserve_int else "num"
        if len(args) == 2:
            a, b = self.infer(args[0], scope), self.infer(args[1], scope)
            for t in (a, b):
                if t not in NUMERIC:
                    raise err("QYR-S003", f"argument of {name}: expected num, got {t}")
            return "int" if preserve_int and a == b == "int" else "num"
        raise err("QYR-S004", f"{name} expects 1 argument, got {len(args)}")

    def _infer(self, e, scope):
        k = e["kind"]
        if k == "number":
            return "int" if e["value"].is_integer() and abs(e["value"]) < 2**53 else "num"
        if k == "string":
            return "txt"
        if k == "bool":
            return "bool"
        if k == "var":
            return self.lookup(scope, e["name"])
        if k == "array_literal":
            for i, item in enumerate(e["items"], 1):
                self.need(item, scope, "num", f"element {i} of array literal")
            return "array"
        if k == "index":
            if self.infer(e["target"], scope) != "array":
                raise err("QYR-S022", "indexing requires an array")
            self.need(e["index"], scope, "num", "array index")
            return "num"
        if k == "unary":
            if e["op"] == "!":
                self.need(e["value"], scope, "bool", "!")
                return "bool"
            t = self.infer(e["value"], scope)
            if t not in NUMERIC:
                raise err("QYR-S003", "unary - requires a number")
            return t
        if k == "binary":
            op = e["op"]
            a, b = self.infer(e["left"], scope), self.infer(e["right"], scope)
            numbers = a in NUMERIC and b in NUMERIC
            if op in ("&&", "||"):
                if (a, b) != ("bool", "bool"):
                    raise err("QYR-S003", f"{op} requires booleans")
                return "bool"
            if op in ("==", "!="):
                if not (numbers or (a == b and a in ("bool", "txt"))):
                    raise err("QYR-S003", f"cannot compare {a} with {b}")
                return "bool"
            if a == b == "txt":
                if op == "+":
                    return "txt"
                if op in ("<", "<=", ">", ">="):
                    return "bool"
                raise err("QYR-S003", f"operator {op} is not defined for txt")
            if not numbers:
                raise err("QYR-S003", f"{op} requires numbers, got {a} and {b}")
            if op in ("<", ">", "<=", ">="):
                return "bool"
            if op in ("/", "**"):
                return "num"
            return "int" if a == b == "int" else "num"
        if k == "seq":
            if e["count"]["kind"] == "call":  # wrong arity sentinel from the parser
                raise err("QYR-S004", f"seq expects 1 argument, got {len(e['count']['args'])}")
            self.need(e["count"], scope, "num", "seq size")
            return "array"
        if k == "load":
            self.path(e["path"])
            return "array"
        if k == "call":
            name = e["name"]
            args = e["args"]
            if name in MATH_UNARY:
                if len(args) != 1:
                    raise err("QYR-S004", f"{name} expects 1 argument, got {len(args)}")
                return self._numeric_builtin(name, args, scope, preserve_int=(name == "abs"))
            if name in ("min", "max", "pow"):
                if len(args) != 2:
                    raise err("QYR-S004", f"{name} expects 2 arguments, got {len(args)}")
                return self._numeric_builtin(name, args, scope, preserve_int=(name in ("min", "max")))
            if name == "len":
                if len(args) != 1:
                    raise err("QYR-S004", f"len expects 1 argument, got {len(args)}")
                t = self.infer(args[0], scope)
                if t not in ("txt", "array"):
                    raise err("QYR-S003", f"len expects txt or array, got {t}")
                return "int"
            if name == "str":
                if len(args) != 1:
                    raise err("QYR-S004", f"str expects 1 argument, got {len(args)}")
                t = self.infer(args[0], scope)
                if t not in ("txt", "num", "int", "bool"):
                    raise err("QYR-S003", f"str cannot convert {t}")
                return "txt"
            if name == "num":
                if len(args) != 1:
                    raise err("QYR-S004", f"num expects 1 argument, got {len(args)}")
                self.need(args[0], scope, "txt", "argument of num")
                return "num"
            if name in self.functions:
                fn = self.functions[name]
                params, result = [p["type"] or "num" for p in fn["params"]], fn["return_type"] or "num"
            else:
                raise err("QYR-S005", f"unknown function {name!r}")
            if len(params) != len(args):
                raise err("QYR-S004", f"{name} expects {len(params)} arguments, got {len(args)}")
            for arg, expected in zip(args, params):
                self.need(arg, scope, expected, f"argument of {name}")
            return result
        if k == "pipeline":
            if self.infer(e["input"], scope) != "array":
                raise err("QYR-S003", "pipeline input must be an array (reduce must be the last stage)")
            stage, args = e["stage"], e["args"]
            if len(args) != 1:
                raise err("QYR-S004", f"{stage} expects one argument")
            if stage == "reduce":
                if args[0]["kind"] != "var" or args[0]["name"] not in REDUCERS:
                    raise err("QYR-S004", "reduce expects sum, avg, min, max or count")
                return "num"
            inner = dict(scope, x="num")
            self.need(args[0], inner, "bool" if stage == "filter" else "num", stage)
            return "array"
        raise err("QYR-S000", f"unsupported expression {k}")


def to_ir(program):
    """Return deterministic, machine-oriented IR without internal annotations.

    Inferred expression/declaration types, when analysis has run, are exposed as
    `inferred_type`; source positions remain private (`_pos`).
    """
    def clean(n):
        if isinstance(n, dict):
            out = {k: clean(v) for k, v in n.items() if not k.startswith("_")}
            if "_type" in n:
                out["inferred_type"] = n["_type"]
            return out
        if isinstance(n, list):
            return [clean(v) for v in n]
        return n

    return {"qyr_ir": IR_VERSION, "language": "Qyr", "version": VERSION, "program": clean(program)}


def c_string(s):
    out = []
    for b in s.encode("utf-8"):
        if b == 0:
            raise err("QYR-C007", "NUL byte is not allowed in strings")
        ch = chr(b)
        if ch in '"\\?':
            out.append("\\" + ch)
        elif 32 <= b < 127:
            out.append(ch)
        else:
            out.append(f"\\{b:03o}")
    return '"' + "".join(out) + '"'


CTYPE = {"num": "double", "int": "long long", "bool": "int", "txt": "const char *", "array": "QyrArray *"}


RUNTIME = r'''/* Qyr v2.4 runtime. Generated programs use this embedded, dependency-free runtime. */
#ifndef _WIN32
#define _POSIX_C_SOURCE 200809L
#else
#ifndef NOMINMAX
#define NOMINMAX
#endif
#endif
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <math.h>
#include <ctype.h>
#include <errno.h>
#include <limits.h>
#ifdef _WIN32
#include <windows.h>
#else
#include <time.h>
#endif
#ifdef _OPENMP
#include <omp.h>
#endif

#if defined(__GNUC__) || defined(__clang__)
#define A0_NORETURN __attribute__((noreturn))
#else
#define A0_NORETURN
#endif

#define A0_MAX_COUNT 100000000.0
#define A0_MAX_STRING 100000000u

typedef struct QyrArray {
    double *data;
    size_t len;
} QyrArray;

typedef struct A0Allocation {
    void *ptr;
    struct A0Allocation *next;
} A0Allocation;

static A0Allocation *qyr_heap = NULL;

static double qyr_now_ms(void) {
#ifdef _WIN32
    LARGE_INTEGER freq, now;
    QueryPerformanceFrequency(&freq);
    QueryPerformanceCounter(&now);
    return (double)now.QuadPart * 1000.0 / (double)freq.QuadPart;
#else
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (double)ts.tv_sec * 1000.0 + (double)ts.tv_nsec / 1e6;
#endif
}

static void qyr_cleanup(void) {
    while (qyr_heap) {
        A0Allocation *next = qyr_heap->next;
        free(qyr_heap->ptr);
        free(qyr_heap);
        qyr_heap = next;
    }
}

typedef struct A0Buffer {
    char *data;
    size_t len;
    size_t cap;
    int failed;
} A0Buffer;

static void qyr_buf_reserve(A0Buffer *b, size_t extra) {
    size_t need = b->len + extra + 1;
    size_t cap;
    char *grown;
    if (need <= b->cap) return;
    cap = b->cap ? b->cap : 256;
    while (cap < need) {
        if (cap > (size_t)-1 / 2) return;
        cap *= 2;
    }
    grown = (char *)realloc(b->data, cap);
    if (!grown) return;
    b->data = grown;
    b->cap = cap;
}

static void qyr_buf_chars(A0Buffer *b, const char *s, size_t n) {
    qyr_buf_reserve(b, n);
    if (b->cap < b->len + n + 1) {
        b->failed = 1;
        return;
    }
    if (n) memcpy(b->data + b->len, s, n);
    b->len += n;
    b->data[b->len] = '\0';
}

static void qyr_buf_puts(A0Buffer *b, const char *s) {
    qyr_buf_chars(b, s, strlen(s));
}

static void qyr_buf_json(A0Buffer *b, const char *s) {
    const unsigned char *p = (const unsigned char *)(s ? s : "");
    char escaped[8];
    qyr_buf_chars(b, "\"", 1);
    for (; *p; ++p) {
        switch (*p) {
            case '"': qyr_buf_chars(b, "\\\"", 2); break;
            case '\\': qyr_buf_chars(b, "\\\\", 2); break;
            case '\b': qyr_buf_chars(b, "\\b", 2); break;
            case '\f': qyr_buf_chars(b, "\\f", 2); break;
            case '\n': qyr_buf_chars(b, "\\n", 2); break;
            case '\r': qyr_buf_chars(b, "\\r", 2); break;
            case '\t': qyr_buf_chars(b, "\\t", 2); break;
            default:
                if (*p < 0x20) {
                    snprintf(escaped, sizeof escaped, "\\u%04x", (unsigned int)*p);
                    qyr_buf_chars(b, escaped, 6);
                } else {
                    qyr_buf_chars(b, (const char *)p, 1);
                }
        }
    }
    qyr_buf_chars(b, "\"", 1);
}

/* Runtime failures are one complete JSON object on stderr; exit code is 2.
   The message is built in memory and emitted once, so even an error raised by
   an OpenMP worker cannot interleave bytes with another thread's report. */
static volatile int qyr_failing = 0;
static A0_NORETURN void qyr_fail_at(int line, int col, const char *code,
                                    const char *message, const char *detail) {
    A0Buffer b = {NULL, 0, 0, 0};
    char tail[96];
#if defined(__GNUC__) || defined(__clang__)
    if (__sync_lock_test_and_set(&qyr_failing, 1)) { for (;;) { } }
#elif defined(_WIN32)
    if (InterlockedExchange((volatile LONG *)&qyr_failing, 1)) { for (;;) { } }
#endif
    qyr_buf_puts(&b, "{\"error\":");
    qyr_buf_json(&b, code);
    qyr_buf_puts(&b, ",\"kind\":\"runtime\",\"message\":");
    qyr_buf_json(&b, message);
    if (detail) {
        qyr_buf_puts(&b, ",\"detail\":");
        qyr_buf_json(&b, detail);
    }
    if (line > 0) {
        snprintf(tail, sizeof tail, ",\"line\":%d,\"column\":%d", line, col);
        qyr_buf_puts(&b, tail);
    }
    qyr_buf_puts(&b, "}\n");
    if (b.data && b.len && !b.failed) fwrite(b.data, 1, b.len, stderr);
    else fputs("{\"error\":\"QYR-R114\",\"kind\":\"runtime\",\"message\":\"out of memory while reporting an error\"}\n", stderr);
    fflush(stdout);
    fflush(stderr);
    free(b.data);
    /* Skip atexit cleanup: another OpenMP worker may still be reading arrays. */
    _Exit(2);
}

static void *qyr_alloc(size_t bytes) {
    void *ptr;
    A0Allocation *node;
    if (bytes == 0) bytes = 1;
    ptr = calloc(1, bytes);
    if (!ptr) qyr_fail_at(0, 0, "QYR-R114", "out of memory", NULL);
    node = (A0Allocation *)malloc(sizeof *node);
    if (!node) {
        free(ptr);
        qyr_fail_at(0, 0, "QYR-R114", "out of memory", NULL);
    }
    node->ptr = ptr;
    node->next = qyr_heap;
    qyr_heap = node;
    return ptr;
}

static QyrArray *qyr_new(size_t n) {
    QyrArray *a;
    if (n > (size_t)100000000u)
        qyr_fail_at(0, 0, "QYR-R105", "array size out of range", NULL);
    a = (QyrArray *)qyr_alloc(sizeof *a);
    a->len = n;
    a->data = (double *)qyr_alloc((n ? n : 1) * sizeof(double));
    return a;
}

static double qyr_num_result(double value, int line, int col) {
    if (!isfinite(value))
        qyr_fail_at(line, col, "QYR-R102", "numeric overflow or non-finite result", NULL);
    return value;
}

static double qyr_add(double a, double b, int line, int col) {
    return qyr_num_result(a + b, line, col);
}

static double qyr_sub(double a, double b, int line, int col) {
    return qyr_num_result(a - b, line, col);
}

static double qyr_mul(double a, double b, int line, int col) {
    return qyr_num_result(a * b, line, col);
}

static double qyr_div(double a, double b, int line, int col) {
    if (b == 0.0)
        qyr_fail_at(line, col, "QYR-R101", "division by zero", NULL);
    return qyr_num_result(a / b, line, col);
}

static double qyr_mod(double a, double b, int line, int col) {
    if (b == 0.0)
        qyr_fail_at(line, col, "QYR-R101", "modulo by zero", NULL);
    return qyr_num_result(fmod(a, b), line, col);
}

static double qyr_pow(double a, double b, int line, int col) {
    double result;
    if (a == 0.0 && b < 0.0)
        qyr_fail_at(line, col, "QYR-R103", "zero cannot be raised to a negative power", NULL);
    errno = 0;
    result = pow(a, b);
    if (isnan(result))
        qyr_fail_at(line, col, "QYR-R103", "invalid arguments to pow", NULL);
    return qyr_num_result(result, line, col);
}

static double qyr_sqrt(double x, int line, int col) {
    if (!(x >= 0.0))
        qyr_fail_at(line, col, "QYR-R103", "sqrt domain error: argument must be non-negative", NULL);
    return qyr_num_result(sqrt(x), line, col);
}

static double qyr_log(double x, int line, int col) {
    if (!(x > 0.0))
        qyr_fail_at(line, col, "QYR-R103", "log domain error: argument must be positive", NULL);
    return qyr_num_result(log(x), line, col);
}

static double qyr_exp(double x, int line, int col) {
    return qyr_num_result(exp(x), line, col);
}

static double qyr_sin(double x, int line, int col) { return qyr_num_result(sin(x), line, col); }
static double qyr_cos(double x, int line, int col) { return qyr_num_result(cos(x), line, col); }
static double qyr_tan(double x, int line, int col) { return qyr_num_result(tan(x), line, col); }

static long long qyr_iadd(long long a, long long b, int line, int col) {
    long long result;
#if defined(__GNUC__) || defined(__clang__)
    if (__builtin_add_overflow(a, b, &result))
#else
    if ((b > 0 && a > LLONG_MAX - b) || (b < 0 && a < LLONG_MIN - b))
#endif
        qyr_fail_at(line, col, "QYR-R102", "signed 64-bit integer overflow", NULL);
#if !defined(__GNUC__) && !defined(__clang__)
    result = a + b;
#endif
    return result;
}

static long long qyr_isub(long long a, long long b, int line, int col) {
    long long result;
#if defined(__GNUC__) || defined(__clang__)
    if (__builtin_sub_overflow(a, b, &result))
#else
    if ((b < 0 && a > LLONG_MAX + b) || (b > 0 && a < LLONG_MIN + b))
#endif
        qyr_fail_at(line, col, "QYR-R102", "signed 64-bit integer overflow", NULL);
#if !defined(__GNUC__) && !defined(__clang__)
    result = a - b;
#endif
    return result;
}

static long long qyr_imul(long long a, long long b, int line, int col) {
    long long result;
#if defined(__GNUC__) || defined(__clang__)
    if (__builtin_mul_overflow(a, b, &result))
        qyr_fail_at(line, col, "QYR-R102", "signed 64-bit integer overflow", NULL);
#else
    {
        int overflow = 0;
        if ((a == -1 && b == LLONG_MIN) || (b == -1 && a == LLONG_MIN)) overflow = 1;
        else if (a > 0) overflow = b > 0 ? a > LLONG_MAX / b : b < LLONG_MIN / a;
        else if (a < 0) overflow = b > 0 ? a < LLONG_MIN / b : (a != 0 && b < LLONG_MAX / a);
        if (overflow)
            qyr_fail_at(line, col, "QYR-R102", "signed 64-bit integer overflow", NULL);
    }
    result = a * b;
#endif
    return result;
}

static long long qyr_ineg(long long a, int line, int col) {
    if (a == LLONG_MIN)
        qyr_fail_at(line, col, "QYR-R102", "signed 64-bit integer overflow", NULL);
    return -a;
}

static long long qyr_imod(long long a, long long b, int line, int col) {
    if (b == 0)
        qyr_fail_at(line, col, "QYR-R101", "modulo by zero", NULL);
    if (b == -1) return 0; /* avoids the LLONG_MIN / -1 hardware trap */
    return a % b;
}

static long long qyr_iabs(long long a, int line, int col) {
    if (a == LLONG_MIN)
        qyr_fail_at(line, col, "QYR-R102", "signed 64-bit integer overflow", NULL);
    return a < 0 ? -a : a;
}

static long long qyr_imin(long long a, long long b) { return a < b ? a : b; }
static long long qyr_imax(long long a, long long b) { return a > b ? a : b; }

static long long qyr_count(double n, int line, int col) {
    if (!(n >= 0.0 && n <= A0_MAX_COUNT) || n != floor(n))
        qyr_fail_at(line, col, "QYR-R104", "repeat count must be a whole number from 0 to 100000000", NULL);
    return (long long)n;
}

static QyrArray *qyr_seq(double n, int line, int col) {
    QyrArray *a;
    size_t i;
    if (!(n >= 0.0 && n <= A0_MAX_COUNT) || n != floor(n))
        qyr_fail_at(line, col, "QYR-R105", "seq size must be a whole number from 0 to 100000000", NULL);
    a = qyr_new((size_t)n);
    for (i = 0; i < a->len; ++i) a->data[i] = (double)((i % 200) + 1);
    return a;
}

static QyrArray *qyr_list(size_t n, const double *items) {
    QyrArray *a = qyr_new(n);
    if (n) memcpy(a->data, items, n * sizeof(double));
    return a;
}

static double qyr_index(QyrArray *a, double key, int line, int col) {
    char detail[96];
    if (!isfinite(key) || key != floor(key))
        qyr_fail_at(line, col, "QYR-R106", "array index must be a whole number", NULL);
    if (key < 0.0 || key >= (double)a->len) {
        snprintf(detail, sizeof detail, "index %.17g, length %lu", key, (unsigned long)a->len);
        qyr_fail_at(line, col, "QYR-R106", "array index out of bounds", detail);
    }
    return a->data[(size_t)key];
}

static const char *qyr_strdup_len(const char *s, size_t n) {
    char *out;
    if (n > A0_MAX_STRING)
        qyr_fail_at(0, 0, "QYR-R115", "string is too large", NULL);
    out = (char *)qyr_alloc(n + 1);
    if (n) memcpy(out, s, n);
    out[n] = '\0';
    return out;
}

static const char *qyr_concat(const char *a, const char *b, int line, int col) {
    size_t la = strlen(a), lb = strlen(b);
    char *out;
    if (la > (size_t)A0_MAX_STRING || lb > (size_t)A0_MAX_STRING - la)
        qyr_fail_at(line, col, "QYR-R115", "concatenated string is too large", NULL);
    out = (char *)qyr_alloc(la + lb + 1);
    if (la) memcpy(out, a, la);
    if (lb) memcpy(out + la, b, lb);
    out[la + lb] = '\0';
    return out;
}

static const char *qyr_str_num(double v) {
    char buf[64];
    snprintf(buf, sizeof buf, "%.17g", v);
    return qyr_strdup_len(buf, strlen(buf));
}

static const char *qyr_str_int(long long v) {
    char buf[32];
    snprintf(buf, sizeof buf, "%lld", v);
    return qyr_strdup_len(buf, strlen(buf));
}

static const char *qyr_str_bool(int v) {
    const char *s = v ? "1" : "0";
    return qyr_strdup_len(s, 1);
}

static double qyr_to_num(const char *s, int line, int col) {
    const char *p = s;
    const char *digits;
    char *end = NULL;
    double value;
    while (isspace((unsigned char)*p)) ++p;
    digits = (*p == '+' || *p == '-') ? p + 1 : p;
    if (!*p || (digits[0] == '0' && (digits[1] == 'x' || digits[1] == 'X')))
        qyr_fail_at(line, col, "QYR-R108", "text is not a finite decimal number", s);
    errno = 0;
    value = strtod(p, &end);
    while (*end && isspace((unsigned char)*end)) ++end;
    if (end == p || *end != '\0' || !isfinite(value))
        qyr_fail_at(line, col, "QYR-R108", "text is not a finite decimal number", s);
    return value;
}

/* Strict numeric data loader: whitespace, commas and semicolons separate values.
   With skip_header != 0, the first non-empty physical line is ignored. */
static QyrArray *qyr_load(const char *path, int skip_header, int call_line, int call_col) {
    FILE *f = fopen(path, "rb");
    size_t cap = 1024, n = 0;
    double *data;
    QyrArray *a;
    int ch, skipping = skip_header, line_has_content = 0;
    long long line = 1;
    int col = 0;
    if (!f) qyr_fail_at(call_line, call_col, "QYR-R110", "cannot open file", path);
    data = (double *)malloc(cap * sizeof *data);
    if (!data) { fclose(f); qyr_fail_at(call_line, call_col, "QYR-R114", "out of memory", path); }
    while ((ch = fgetc(f)) != EOF) {
        ++col;
        if (skipping) {
            if (ch == '\n') {
                if (line_has_content) skipping = 0;
                ++line; col = 0; line_has_content = 0;
            } else if (!isspace((unsigned char)ch)) {
                line_has_content = 1;
            }
            continue;
        }
        if (ch == '\n') { ++line; col = 0; continue; }
        if (isspace((unsigned char)ch) || ch == ',' || ch == ';') continue;
        {
            char tok[256];
            size_t len = 0;
            long long start_line = line;
            int start_col = col;
            char *end = NULL;
            double value;
            char detail[512];
            int invalid = 0;
            const char *digits;
            while (ch != EOF && !isspace((unsigned char)ch) && ch != ',' && ch != ';') {
                if (len + 1 >= sizeof tok) { invalid = 1; break; }
                tok[len++] = (char)ch;
                ch = fgetc(f);
                if (ch != EOF) {
                    ++col;
                    if (ch == '\n') { ++line; col = 0; }
                }
            }
            tok[len] = '\0';
            if (!invalid) {
                digits = (tok[0] == '+' || tok[0] == '-') ? tok + 1 : tok;
                if (digits[0] == '0' && (digits[1] == 'x' || digits[1] == 'X')) invalid = 1;
                else {
                    errno = 0;
                    value = strtod(tok, &end);
                    if (end == tok || *end != '\0' || !isfinite(value)) invalid = 1;
                }
            }
            if (invalid) {
                snprintf(detail, sizeof detail, "%s:%lld:%d: invalid numeric token '%.160s'",
                         path, start_line, start_col, tok);
                free(data);
                fclose(f);
                qyr_fail_at(call_line, call_col, "QYR-R112", "invalid numeric data", detail);
            }
            if (n >= (size_t)100000000u) {
                free(data);
                fclose(f);
                qyr_fail_at(call_line, call_col, "QYR-R118", "data file has too many values", path);
            }
            if (n == cap) {
                double *tmp;
                cap *= 2;
                tmp = (double *)realloc(data, cap * sizeof *data);
                if (!tmp) {
                    free(data);
                    fclose(f);
                    qyr_fail_at(call_line, call_col, "QYR-R114", "out of memory", path);
                }
                data = tmp;
            }
            data[n++] = value;
        }
    }
    if (ferror(f)) {
        free(data);
        fclose(f);
        qyr_fail_at(call_line, call_col, "QYR-R111", "cannot read file", path);
    }
    fclose(f);
    a = qyr_new(n);
    if (n) memcpy(a->data, data, n * sizeof *data);
    free(data);
    return a;
}

static void qyr_save(const char *path, double value, int line, int col) {
    FILE *f;
    int bad;
    if (!isfinite(value))
        qyr_fail_at(line, col, "QYR-R102", "cannot save a non-finite number", path);
    f = fopen(path, "wb");
    if (!f) qyr_fail_at(line, col, "QYR-R113", "cannot open file for writing", path);
    bad = fprintf(f, "%.17g\n", value) < 0;
    if (fclose(f) != 0 || bad)
        qyr_fail_at(line, col, "QYR-R113", "cannot write file", path);
}

static void qyr_save_int(const char *path, long long value, int line, int col) {
    FILE *f;
    int bad;
    f = fopen(path, "wb");
    if (!f) qyr_fail_at(line, col, "QYR-R113", "cannot open file for writing", path);
    bad = fprintf(f, "%lld\n", value) < 0;
    if (fclose(f) != 0 || bad)
        qyr_fail_at(line, col, "QYR-R113", "cannot write file", path);
}
'''


class CBackend:
    """Generate self-contained C99 from a checked Qyr AST."""

    def __init__(self, types, unsafe=False, bench=False):
        self.types, self.unsafe, self.bench = types, unsafe, bench
        self.counter, self.helpers = 0, []

    def temp(self, prefix):
        self.counter += 1
        return f"qyrt_{prefix}_{self.counter}"

    @staticmethod
    def loc(node):
        pos = node.get("_pos", (0, 0))
        return pos[0], pos[1]

    def path(self, p):
        return c_string(p)

    def expr(self, e):
        k = e["kind"]
        line, col = self.loc(e)
        if k == "number":
            if self.types[id(e)] == "int":
                return str(int(e["value"])) + "LL"
            text = repr(e["value"])
            if "e" not in text and "E" not in text and "." not in text:
                text += ".0"
            return text
        if k == "string":
            return c_string(e["value"])
        if k == "bool":
            return "1" if e["value"] else "0"
        if k == "var":
            return "v_" + e["name"]
        if k == "array_literal":
            args = ", ".join(f"(double)({self.expr(item)})" for item in e["items"]) or "0.0"
            return f"qyr_list({len(e['items'])}, (double[]){{{args}}})"
        if k == "index":
            return f"qyr_index({self.expr(e['target'])}, (double)({self.expr(e['index'])}), {line}, {col})"
        if k == "unary":
            value = self.expr(e["value"])
            if e["op"] == "!":
                return f"(!(({value})))"
            if self.types[id(e)] == "int":
                return f"qyr_ineg({value}, {line}, {col})"
            return f"(-({value}))"
        if k == "binary":
            return self.binary(e, line, col)
        if k == "call":
            return self.call(e, line, col)
        if k == "seq":
            return f"qyr_seq((double)({self.expr(e['count'])}), {line}, {col})"
        if k == "load":
            return f"qyr_load({self.path(e['path'])}, {1 if e.get('skip_header') else 0}, {line}, {col})"
        if k == "pipeline":
            return self.pipeline(e)
        raise err("QYR-C001", f"cannot emit expression {k}")

    def binary(self, e, line, col):
        op, left, right = e["op"], e["left"], e["right"]
        a, b = self.expr(left), self.expr(right)
        ta, tb, result_type = self.types[id(left)], self.types[id(right)], self.types[id(e)]
        if ta == "txt":
            if op == "+":
                return f"qyr_concat({a}, {b}, {line}, {col})"
            cmp_op = op if op in ("==", "!=", "<", "<=", ">", ">=") else ""
            return f"(strcmp({a}, {b}) {cmp_op} 0)"
        if op in ("&&", "||"):
            return f"(({a}) {op} ({b}))"
        both_int = ta == tb == "int"
        if op in ("==", "!=", "<", "<=", ">", ">="):
            return f"(({a}) {op} ({b}))"
        if op == "**":
            return f"qyr_pow((double)({a}), (double)({b}), {line}, {col})"
        if both_int:
            if op == "/":
                return f"qyr_div((double)({a}), (double)({b}), {line}, {col})"
            if op == "%":
                return f"qyr_imod({a}, {b}, {line}, {col})"
            fn = {"+": "qyr_iadd", "-": "qyr_isub", "*": "qyr_imul"}[op]
            return f"{fn}({a}, {b}, {line}, {col})"
        if op == "/":
            return f"qyr_div((double)({a}), (double)({b}), {line}, {col})"
        if op == "%":
            return f"qyr_mod((double)({a}), (double)({b}), {line}, {col})"
        fn = {"+": "qyr_add", "-": "qyr_sub", "*": "qyr_mul"}[op]
        return f"{fn}((double)({a}), (double)({b}), {line}, {col})"

    def call(self, e, line, col):
        name, args = e["name"], e["args"]
        a_types = [self.types[id(x)] for x in args]
        values = [self.expr(x) for x in args]
        if name == "abs":
            return f"qyr_iabs({values[0]}, {line}, {col})" if a_types[0] == "int" else f"fabs((double)({values[0]}))"
        if name == "sqrt":
            return f"qyr_sqrt((double)({values[0]}), {line}, {col})"
        if name == "floor":
            return f"floor((double)({values[0]}))"
        if name == "ceil":
            return f"ceil((double)({values[0]}))"
        if name == "round":
            return f"round((double)({values[0]}))"
        if name == "sin":
            return f"qyr_sin((double)({values[0]}), {line}, {col})"
        if name == "cos":
            return f"qyr_cos((double)({values[0]}), {line}, {col})"
        if name == "tan":
            return f"qyr_tan((double)({values[0]}), {line}, {col})"
        if name == "log":
            return f"qyr_log((double)({values[0]}), {line}, {col})"
        if name == "exp":
            return f"qyr_exp((double)({values[0]}), {line}, {col})"
        if name in ("min", "max"):
            if a_types[0] == a_types[1] == "int":
                fn = "qyr_imin" if name == "min" else "qyr_imax"
                return f"{fn}({values[0]}, {values[1]})"
            fn = "fmin" if name == "min" else "fmax"
            return f"{fn}((double)({values[0]}), (double)({values[1]}))"
        if name == "pow":
            return f"qyr_pow((double)({values[0]}), (double)({values[1]}), {line}, {col})"
        if name == "len":
            if a_types[0] == "array":
                return f"((long long)({values[0]})->len)"
            return f"((long long)strlen({values[0]}))"
        if name == "str":
            by_type = {"txt": values[0], "int": f"qyr_str_int({values[0]})",
                       "num": f"qyr_str_num((double)({values[0]}))",
                       "bool": f"qyr_str_bool({values[0]})"}
            return by_type[a_types[0]]
        if name == "num":
            return f"qyr_to_num({values[0]}, {line}, {col})"
        return f"qyr_fn_{name}({', '.join(values)})"

    def free_vars(self, node, out):
        """Outer variables used inside filter/map become helper parameters."""
        if isinstance(node, dict):
            if node.get("kind") == "var" and node["name"] != "x":
                out[node["name"]] = self.types[id(node)]
            elif node.get("kind") == "pipeline" and node["stage"] == "reduce":
                self.free_vars(node["input"], out)
            else:
                for key, value in node.items():
                    if not key.startswith("_"):
                        self.free_vars(value, out)
        elif isinstance(node, list):
            for value in node:
                self.free_vars(value, out)
        return out

    def is_pure_expr(self, e):
        """True when an expression can safely execute inside an OpenMP region."""
        k = e["kind"]
        if k in ("number", "string", "bool", "var"):
            return True
        if k == "unary":
            return self.is_pure_expr(e["value"])
        if k == "binary":
            if e["op"] == "+" and self.types[id(e["left"])] == "txt":
                return False  # text concatenation allocates from the global tracked heap
            return self.is_pure_expr(e["left"]) and self.is_pure_expr(e["right"])
        if k == "index":
            return self.is_pure_expr(e["target"]) and self.is_pure_expr(e["index"])
        if k == "call":
            name = e["name"]
            if name not in PURE_MATH and name not in ("len", "num"):
                return False  # user functions and string allocations are not parallel-safe
            return all(self.is_pure_expr(a) for a in e["args"])
        # seq/load/array_literal allocate from the global tracked heap; nested
        # pipelines may allocate or parallelize. None is safe in a worker loop.
        return False

    def pipeline(self, e):
        stages, node = [], e
        while node["kind"] == "pipeline":
            stages.append(node)
            node = node["input"]
        source = self.expr(node)
        stages.reverse()
        red = stages.pop()["args"][0]["name"] if stages and stages[-1]["stage"] == "reduce" else None
        captured = {}
        for st in stages:
            self.free_vars(st["args"], captured)
        def _fast_pure_arith(node):
            if node["kind"] == "binary" and node["op"] in ("+", "-", "*") and node.get("_type") == "num":
                l = _fast_pure_arith(node["left"])
                r = _fast_pure_arith(node["right"])
                if l is not None and r is not None:
                    return f"(({l}) {node['op']} ({r}))"
                return None
            if node["kind"] in ("num", "int", "var"):
                return f"(double)({self.expr(node)})"
            return None

        parallel_all = bool(red) and all(self.is_pure_expr(st["args"][0]) for st in stages)
        body = []
        for st in stages:
            if red == "count" and st["stage"] == "map" and parallel_all:
                continue
            if parallel_all and st["stage"] == "map":
                fast_code = _fast_pure_arith(st["args"][0])
                if fast_code is not None:
                    body.append(f"        v_x = {fast_code};")
                    continue
            code = self.expr(st["args"][0])
            if st["stage"] == "filter":
                body.append(f"        if (!({code})) continue;")
            else:
                body.append(f"        v_x = {code};")
        name = self.temp("pipe")
        params = ", ".join(["QyrArray *src"] + [f"{CTYPE[t]} v_{n}" for n, t in captured.items()])
        line, col = self.loc(e)
        lines = [f"static {'double' if red else 'QyrArray *'} {name}({params}) {{", "    size_t i, n = 0;"]
        if red:
            parallel = all(self.is_pure_expr(st["args"][0]) for st in stages)
            start = {"min": "INFINITY", "max": "-INFINITY"}.get(red, "0.0")
            omp_red = {
                "sum": "reduction(+:acc, n)",
                "avg": "reduction(+:acc, n)",
                "count": "reduction(+:n)",
                "min": "reduction(min:acc) reduction(+:n)",
                "max": "reduction(max:acc) reduction(+:n)",
            }[red]
            lines.append(f"    double acc = {start};")
            if self.bench:
                lines.append("    double _qyr_t0 = qyr_now_ms();")
            if parallel:
                lines.append("#ifdef _OPENMP")
                lines.append(f"    #pragma omp parallel for {omp_red} if(src->len >= 50000) schedule(static)")
                lines.append("#endif")
            lines += ["    for (i = 0; i < src->len; i++) {", "        double v_x = src->data[i];"]
            lines += body
            op = {"sum": "acc += v_x;", "avg": "acc += v_x;", "count": "(void)v_x;",
                  "min": "if (v_x < acc) acc = v_x;", "max": "if (v_x > acc) acc = v_x;"}[red]
            lines += [f"        {op}", "        n++;", "    }"]
            if self.bench:
                lines.append("    double _qyr_t1 = qyr_now_ms();")
                if parallel:
                    lines.append("#ifdef _OPENMP")
                    lines.append(f'    fprintf(stderr, "[Qyr {red}: %.3f ms | threads: %d]\\n", _qyr_t1 - _qyr_t0, src->len >= 50000 ? omp_get_max_threads() : 1);')
                    lines.append("#else")
                    lines.append(f'    fprintf(stderr, "[Qyr {red}: %.3f ms | threads: 1]\\n", _qyr_t1 - _qyr_t0);')
                    lines.append("#endif")
                else:
                    lines.append(f'    fprintf(stderr, "[Qyr {red}: %.3f ms | threads: 1]\\n", _qyr_t1 - _qyr_t0);')
            if red in ("avg", "min", "max"):
                lines.append(f'    if (!n) qyr_fail_at({line}, {col}, "QYR-R107", "{red} of an empty array", NULL);')
            if red != "count":
                lines.append(f'    if (!isfinite(acc)) qyr_fail_at({line}, {col}, "QYR-R102", "reduction overflow or non-finite result", NULL);')
            result = {"avg": "acc / (double)n", "count": "(double)n"}.get(red, "acc")
            lines += ["    (void)acc;", "    (void)i;", f"    return {result};", "}", ""]
        else:
            lines += ["    QyrArray *out = qyr_new(src->len);", "    for (i = 0; i < src->len; i++) {",
                      "        double v_x = src->data[i];"] + body + [
                      "        out->data[n++] = v_x;", "    }", "    out->len = n;", "    (void)i;", "    return out;", "}", ""]
        self.helpers.extend(lines)
        return f"{name}({', '.join([source] + ['v_' + n for n in captured])})"

    def stmt(self, s, ind="    "):
        try:
            return self._stmt(s, ind)
        except QyrError as e:
            raise locate(e, s)

    def _stmt(self, s, ind):
        k, o = s["kind"], []
        line, col = self.loc(s)
        if k in ("let", "array"):
            o.append(f"{ind}{CTYPE[s['_type']]} v_{s['name']} = {self.expr(s['value'])};")
            o.append(f"{ind}(void)v_{s['name']};")
        elif k == "set":
            o.append(f"{ind}v_{s['name']} = {self.expr(s['value'])};")
        elif k in ("print", "emit"):
            v, t = s["value"], self.types[id(s["value"])]
            dest = "stderr" if s.get("dest") == "err" else "stdout"
            if t == "txt":
                fmt, val = "%s", self.expr(v)
            elif t == "int":
                fmt, val = "%lld", self.expr(v)
            elif t == "bool":
                fmt, val = "%d", self.expr(v)
            else:
                fmt, val = "%.17g", f"(double)({self.expr(v)})"
            prefix = "# " if s.get("dest") == "hdr" else ""
            o.append(f'{ind}fprintf({dest}, "{prefix}{fmt}\\n", {val});')
        elif k == "return":
            o.append(f"{ind}return {self.expr(s['value'])};")
        elif k == "if":
            o.append(f"{ind}if ({self.expr(s['condition'])}) {{")
            for x in s["then"]:
                o += self.stmt(x, ind + "    ")
            o.append(f"{ind}}} else {{")
            for x in s["else"]:
                o += self.stmt(x, ind + "    ")
            o.append(f"{ind}}}")
        elif k == "repeat":
            i, n = self.temp("r"), self.temp("n")
            o.append(f"{ind}{{ long long {i}, {n} = qyr_count((double)({self.expr(s['count'])}), {line}, {col});")
            o.append(f"{ind}for ({i} = 0; {i} < {n}; ++{i}) {{")
            for x in s["body"]:
                o += self.stmt(x, ind + "    ")
            o.append(f"{ind}}} }}")
        elif k == "while":
            o.append(f"{ind}while ({self.expr(s['condition'])}) {{")
            for x in s["body"]:
                o += self.stmt(x, ind + "    ")
            o.append(f"{ind}}}")
        elif k == "break":
            o.append(f"{ind}break;")
        elif k == "continue":
            o.append(f"{ind}continue;")
        elif k == "assert":
            msg = c_string(s["message"]) if s["message"] is not None else "NULL"
            o.append(f'{ind}if (!({self.expr(s["condition"])})) qyr_fail_at({line}, {col}, "QYR-R116", "assertion failed", {msg});')
        elif k == "save":
            value = self.expr(s["value"])
            fn = "qyr_save_int" if self.types[id(s["value"])] == "int" else "qyr_save"
            o.append(f"{ind}{fn}({self.path(s['path'])}, {value}, {line}, {col});")
        elif k == "mem":
            n = s["name"]
            o.append(f'{ind}printf("[Qyr mem] {n}: %lu bytes\\n", (unsigned long)(sizeof(QyrArray) + v_{n}->len * sizeof(double)));')
        elif k == "raw":
            if not self.unsafe:
                raise err("QYR-C005", "raw() requires compiler flag --allow-unsafe")
            for raw_line in s["code"].splitlines() or [""]:
                o.append(ind + raw_line)
        elif k == "low":
            for x in s["body"]:
                o += self.stmt(x, ind)
        else:
            raise err("QYR-C006", f"unsupported statement {k}")
        return o

    def generate(self, program):
        funcs = [x for x in program["items"] if x["kind"] == "function"]
        protos, code = [], []
        for f in funcs:
            params = ", ".join(f"{CTYPE[p['type'] or 'num']} v_{p['name']}" for p in f["params"]) or "void"
            ret = CTYPE[f["return_type"] or "num"]
            head = f"static {ret} qyr_fn_{f['name']}({params})"
            protos.append(head + ";")
            code.append(head + " {")
            for s in f["body"]:
                code += self.stmt(s)
            code += ['    qyr_fail_at(1, 1, "QYR-R117", "function reached its end without returning", NULL);',
                     "    return " + {'txt': '""', 'array': 'NULL'}.get(f['return_type'] or 'num', '0') + ";", "}", ""]
        main = ["int main(void) {", "#ifdef _WIN32", "    SetConsoleOutputCP(65001);", "#endif",
                "    atexit(qyr_cleanup);"]
        for s in program["items"]:
            if s["kind"] != "function":
                main += self.stmt(s)
        main += ["    return 0;", "}", ""]
        return "\n".join([f"/* Generated by Qyr v{VERSION}. Do not edit. */", RUNTIME] + protos +
                         [""] + self.helpers + code + main)



# ============================================================
# ASCII Micro Frontend (v1.x -> v2.4 typed/OpenMP engine)
# Automatically activates when source starts with $name, ^{, or v{.
# Keeps 22-byte AI-minimal syntax on top of the full v2.4 backend.
# ============================================================

def _is_micro_source(source: str) -> bool:
    for line in source.lstrip("\ufeff").splitlines():
        s = line.strip()
        if not s or s.startswith("//") or s.startswith("#"):
            continue
        return s.startswith("^{") or s.startswith("v{") or (s.startswith("$") and len(s) > 1)
    return False


def _micro_tok(code: str):
    out, i, n, line, col = [], 0, len(code), 1, 1
    two = {"->", "|>", "*>", "==", "!=", ">=", "<="}
    one = set("^{}(),=+-*/><?:@$~")
    while i < n:
        ch = code[i]
        if ch == "\n":
            i += 1; line += 1; col = 1; continue
        if ch.isspace():
            i += 1; col += 1; continue
        if code[i:i+2] == "//":
            while i < n and code[i] != "\n":
                i += 1; col += 1
            continue
        if ch == '"':
            li, ci, j, buf = line, col, i + 1, []
            while j < n and code[j] != '"':
                if code[j] == "\\" and j + 1 < n:
                    buf.append("\\" + code[j + 1]); j += 2; col += 2; continue
                buf.append(code[j]); j += 1; col += 1
            if j >= n:
                raise QyrError("QYR-L001", "unterminated string in micro source", li, ci)
            out.append(("STR", '"' + "".join(buf) + '"', li, ci))
            i = j + 1; col += 1; continue
        if ch.isdigit():
            li, ci, j = line, col, i
            while j < n and (code[j].isdigit() or code[j] == "."):
                j += 1; col += 1
            out.append(("NUM", code[i:j], li, ci))
            i = j; continue
        if code[i:i+2] in two:
            s2 = code[i:i+2]
            out.append((s2, s2, line, col))
            i += 2; col += 2; continue
        if ch == "v" and i + 1 < n and code[i + 1] == "{":
            out.append(("LOW", ch, line, col))
            i += 1; col += 1; continue
        if ch in one:
            out.append((ch, ch, line, col))
            i += 1; col += 1; continue
        if ch.isalpha() or ch == "_":
            li, ci, j = line, col, i
            while j < n and (code[j].isalnum() or code[j] == "_"):
                j += 1; col += 1
            out.append(("ID", code[i:j], li, ci))
            i = j; continue
        raise QyrError("QYR-L003", f"unexpected micro symbol {ch!r}", line, col)
    return out


def expand_micro(source: str) -> str:
    """Lower Qyr ASCII micro syntax directly to canonical Qyr v2.4 source."""
    toks = _micro_tok(source)
    n = len(toks)
    declared = set()

    def parse_expr_str(i):
        parts = []
        depth = 0
        while i < n:
            t, v, l, c = toks[i]
            if t == "(":
                depth += 1; parts.append("("); i += 1; continue
            if t == ")":
                if depth == 0:
                    break
                depth -= 1; parts.append(")"); i += 1; continue
            if t in ("+", "-", "*", "/", ","):
                parts.append(v); i += 1; continue
            if t in ("NUM", "ID"):
                # Stop before next statement if we're at depth 0 and previous wasn't an operator
                if depth == 0 and parts and parts[-1] not in ("+", "-", "*", "/", "(", ","):
                    break
                parts.append(v); i += 1; continue
            break
        return " ".join(parts), i

    def parse_cmds(i, mode="HIGH", local_scope=None):
        scope = declared if local_scope is None else local_scope
        out = []
        while i < n and toks[i][0] != "}":
            t, v, l, c = toks[i]
            if t == "$":
                raise QyrError("QYR-P004", "Functions ($name) must be declared outside ^{ } or v{ } blocks.", l, c, "Move $name(...){ ~... } above ^{ ... }.")
            if t == "ID" and v == "mem" and i + 1 < n and toks[i + 1][0] == "(":
                if mode != "LOW":
                    raise QyrError("QYR-S015", "mem() is only allowed inside low { }.", l, c)
                vn = toks[i + 2][1]
                out.append(f"mem({vn});")
                i += 4; continue
            if t == "ID" and v == "raw" and i + 1 < n and toks[i + 1][0] == "(":
                if mode != "LOW":
                    raise QyrError("QYR-S015", "raw() is only allowed inside low { }.", l, c)
                out.append(f"raw({toks[i + 2][1]});")
                i += 4; continue
            if t == "~":
                expr, i = parse_expr_str(i + 1)
                out.append(f"return {expr};")
                continue
            if t == "@":
                cnt = toks[i + 2][1]
                body, j = parse_cmds(i + 5, mode, scope)
                out.append(f"repeat {cnt} {{ {' '.join(body)} }}")
                i = j + 1; continue
            if t == "?":
                lhs, op, rhs = toks[i + 2][1], toks[i + 3][1], toks[i + 4][1]
                then_b, j = parse_cmds(i + 7, mode, scope)
                j += 1
                else_b = []
                if j < n and toks[j][0] == ":":
                    else_b, j = parse_cmds(j + 2, mode, scope)
                    j += 1
                stmt = f"if {lhs} {op} {rhs} {{ {' '.join(then_b)} }}"
                if else_b:
                    stmt += f" else {{ {' '.join(else_b)} }}"
                out.append(stmt)
                i = j; continue
            if t in ("STR", "ID") and i + 2 < n and toks[i + 1][0] == "->":
                dest = toks[i + 2][1]
                if dest == "file" and i + 5 < n and toks[i + 3][0] == "(":
                    path = toks[i + 4][1]
                    out.append(f"save {v} -> file({path});")
                    i += 6; continue
                if dest in ("out", "err", "hdr"):
                    out.append(f"emit {v} -> {dest};")
                    i += 3; continue
            if t == "ID" and i + 1 < n and toks[i + 1][0] == "=":
                name = v
                kw = "set" if name in scope else "let"
                scope.add(name)
                if i + 2 < n and toks[i + 2][0] == "ID" and toks[i + 2][1] == "seq":
                    out.append(f"{kw} {name} = seq({toks[i + 4][1]});")
                    i += 6; continue
                if i + 2 < n and toks[i + 2][0] == "ID" and toks[i + 2][1] == "file":
                    if i + 7 < n and toks[i + 5][0] == "," and toks[i + 6][1] in ("true", "false"):
                        out.append(f'{kw} {name} = load({toks[i + 4][1]}, {toks[i + 6][1]});')
                        i += 8; continue
                    out.append(f'{kw} {name} = load({toks[i + 4][1]}, true);')
                    i += 6; continue
                if i + 3 < n and toks[i + 2][0] == "ID" and toks[i + 3][0] == "|>":
                    lst = toks[i + 2][1]
                    j = i + 5  # after '('
                    if j < n and toks[j][0] == "ID":
                        j += 1
                    fop, lim = toks[j][1], toks[j + 1][1]
                    j += 5  # after ')*>('
                    if j < n and toks[j][0] == "ID":
                        j += 1
                    mop, fat = toks[j][1], toks[j + 1][1]
                    j += 3  # after ')'
                    rmap = {"+": "sum", "avg": "avg", "max": "max", "min": "min", "cnt": "count"}
                    red = rmap.get(toks[j][1], "sum")
                    j += 1
                    out.append(f"{kw} {name} = {lst} |> filter(x {fop} {lim}) |> map(x {mop} {fat}) |> reduce({red});")
                    i = j; continue
                expr, i = parse_expr_str(i + 2)
                out.append(f"{kw} {name} = {expr};")
                continue
            raise QyrError("QYR-P004", f"invalid micro statement at {v!r}", l, c)
        return out, i

    result, i = [], 0
    while i < n:
        t, v, l, c = toks[i]
        if t == "$":
            fname = toks[i + 1][1]
            j = i + 3
            params = []
            while toks[j][0] != ")":
                if toks[j][0] == "ID":
                    params.append(f"{toks[j][1]}: num")
                j += 1
            body, j = parse_cmds(j + 2, "HIGH", {p.split(":")[0] for p in params})
            result.append(f"fn {fname}({', '.join(params)}) -> num {{ {' '.join(body)} }}")
            i = j + 1; continue
        if t in ("^", "LOW"):
            mode = "HIGH" if t == "^" else "LOW"
            body, j = parse_cmds(i + 2, mode)
            if mode == "LOW":
                result.append(f"low {{ {' '.join(body)} }}")
            else:
                result.extend(body)
            i = j + 1; continue
        raise QyrError("QYR-P004", f"expected $fn, ^{{ or v{{, got {v!r}", l, c)
    return "\n".join(result) + "\n"


def analyze(source, allow_unsafe=False):
    """Parse and type-check only; no C is generated and nothing is executed."""
    try:
        if _is_micro_source(source):
            source = expand_micro(source)
        program = Parser(Lexer(source).tokens()).parse()
        semantic = Semantic(allow_unsafe=allow_unsafe)
        semantic.check(program)
        return program, semantic
    except RecursionError:
        raise QyrError("QYR-P007", "program or expression is nested too deeply")


def fmt_expr(e):
    """Format an expression for the human audit."""
    k = e["kind"]
    if k == "number":
        v = e["value"]
        return str(int(v)) if float(v).is_integer() else repr(v)
    if k == "string":
        return json.dumps(e["value"], ensure_ascii=False)
    if k == "bool":
        return "true" if e["value"] else "false"
    if k == "var":
        return e["name"]
    if k == "array_literal":
        return "[" + ", ".join(fmt_expr(x) for x in e["items"]) + "]"
    if k == "index":
        return f"{fmt_expr(e['target'])}[{fmt_expr(e['index'])}]"
    if k == "unary":
        return f"{e['op']}({fmt_expr(e['value'])})"
    if k == "binary":
        return f"({fmt_expr(e['left'])} {e['op']} {fmt_expr(e['right'])})"
    if k == "call":
        return f"{e['name']}({', '.join(fmt_expr(a) for a in e['args'])})"
    if k == "seq":
        return f"seq({fmt_expr(e['count'])})"
    if k == "load":
        args = ", ".join([json.dumps(e["path"]), "true"] if e.get("skip_header") else [json.dumps(e["path"])])
        return f"load({args})"
    if k == "pipeline":
        return f"{fmt_expr(e['input'])} |> {e['stage']}({', '.join(fmt_expr(a) for a in e['args'])})"
    return k


def human_audit(program):
    """Plain-English step-by-step audit for human reviewers."""
    def fmt_stmts(stmts, indent=2):
        lines, pad = [], " " * indent
        for idx, s in enumerate(stmts, 1):
            k = s["kind"]
            if k in ("let", "array"):
                lines.append(f"{pad}{idx}. Bind `{s['name']}` ({s.get('_type', 'value')}) = {fmt_expr(s['value'])}")
            elif k == "set":
                lines.append(f"{pad}{idx}. Update `{s['name']}` = {fmt_expr(s['value'])}")
            elif k == "print":
                lines.append(f"{pad}{idx}. Print {fmt_expr(s['value'])}")
            elif k == "emit":
                lines.append(f"{pad}{idx}. Emit {fmt_expr(s['value'])} -> {s['dest']}")
            elif k == "save":
                lines.append(f"{pad}{idx}. Save {fmt_expr(s['value'])} -> file {json.dumps(s['path'])}")
            elif k == "return":
                lines.append(f"{pad}{idx}. Return {fmt_expr(s['value'])}" if s["value"] else f"{pad}{idx}. Return")
            elif k == "mem":
                lines.append(f"{pad}{idx}. [LOW] Inspect memory size of `{s['name']}`")
            elif k == "raw":
                lines.append(f"{pad}{idx}. [LOW] Inject raw C: `{s['code']}`")
            elif k == "low":
                lines.append(f"{pad}{idx}. Low-level block:")
                lines.extend(fmt_stmts(s["body"], indent + 4))
            elif k == "repeat":
                lines.append(f"{pad}{idx}. Repeat {fmt_expr(s['count'])} times:")
                lines.extend(fmt_stmts(s["body"], indent + 4))
            elif k == "while":
                lines.append(f"{pad}{idx}. While {fmt_expr(s['condition'])}:")
                lines.extend(fmt_stmts(s["body"], indent + 4))
            elif k == "break":
                lines.append(f"{pad}{idx}. Break out of the nearest loop")
            elif k == "continue":
                lines.append(f"{pad}{idx}. Continue the nearest loop")
            elif k == "assert":
                suffix = f", {json.dumps(s['message'])}" if s["message"] is not None else ""
                lines.append(f"{pad}{idx}. Assert {fmt_expr(s['condition'])}{suffix}")
            elif k == "if":
                lines.append(f"{pad}{idx}. If {fmt_expr(s['condition'])}:")
                lines.extend(fmt_stmts(s["then"], indent + 4))
                if s["else"]:
                    lines.append(f"{pad}   Else:")
                    lines.extend(fmt_stmts(s["else"], indent + 4))
        return lines

    out = []
    for item in program["items"]:
        if item["kind"] == "function":
            ps = ", ".join(f"{p['name']}: {p['type'] or 'num'}" for p in item["params"])
            out.append(f"[FUNCTION `{item['name']}({ps}) -> {item['return_type'] or 'num'}`]")
            out.extend(fmt_stmts(item["body"]))
    body = [x for x in program["items"] if x["kind"] != "function"]
    if body:
        out.append("[PROGRAM]")
        out.extend(fmt_stmts(body))
    return "\n".join(out)


def compile_source(source, unsafe=False, bench=False):
    """Analyze and lower Qyr source, returning `(annotated_ast, c_source)`."""
    program, semantic = analyze(source, allow_unsafe=unsafe)
    try:
        return program, CBackend(semantic.types, unsafe, bench).generate(program)
    except RecursionError:
        raise QyrError("QYR-P007", "program or expression is nested too deeply")


def capabilities():
    """Machine-readable language description for agents and tool integrators."""
    return {
        "name": "Qyr",
        "version": VERSION,
        "purpose": "A compact, statically typed, compiled language designed for reliable AI authoring.",
        "ir": {
            "format": "qyr_ir",
            "version": IR_VERSION,
            "fields": ["qyr_ir", "language", "version", "program"],
            "annotations": {"inferred_type": "Static type inferred by the checker"},
        },
        "syntax": {
            "extension": ".qy",
            "comments": ["// line comment", "# line comment"],
            "semicolons": "optional",
            "keywords": sorted(RESERVED),
        },
        "types": {
            "names": list(TYPES),
            "numeric_compatibility": "int widens to num; num does not narrow to int implicitly",
            "int": "signed 64-bit; +, -, *, %, unary - and abs/min/max are checked",
            "num": "finite IEEE-754 double; arithmetic is checked for non-finite results",
            "txt": "immutable UTF-8 text without NUL; + concatenates, comparisons are lexicographic byte order",
            "array": "dense numeric array with runtime-checked indexing",
        },
        "statements": ["fn", "let", "set", "array", "print", "emit", "save", "if/else if/else",
                       "repeat", "while", "break", "continue", "return", "assert", "low", "mem", "raw"],
        "expressions": ["number", "string", "bool", "variable", "call", "parentheses", "array literal",
                        "index", "unary -/!", "arithmetic + - * / % **", "comparison", "&& ||", "pipeline"],
        "operators": {
            "precedence_low_to_high": ["||", "&&", "== !=", "< <= > >=", "+ -", "* / %", "** (right-associative)", "unary - !", "index []"],
            "assignment": ["=", "+=", "-=", "*=", "/=", "%="],
        },
        "pipeline": {
            "syntax": "array |> filter(x > n) |> map(x * 2) |> reduce(sum)",
            "stages": ["filter", "map", "reduce"],
            "reducers": list(REDUCERS),
            "element_variable": "x",
            "capture": "outer variables are captured by value",
            "parallel": "OpenMP is used only for pure reduction expressions and large inputs",
        },
        "sequence": {"constructor": "seq(n)", "pattern": "((index % 200) + 1)", "n": "whole number 0..100000000"},
        "builtins": {
            "numeric_unary": list(MATH_UNARY),
            "numeric_binary": list(MATH_BINARY),
            "len": "len(txt) -> int byte length; len(array) -> int",
            "str": "str(txt|num|int|bool) -> txt; bool formats as 1 or 0",
            "num": "num(txt) -> num; strict finite decimal parse",
            "reducers": "only valid as reduce(sum|avg|min|max|count)",
        },
        "file_io": {
            "load": 'load("relative/path.csv") or load("relative/path.csv", true)',
            "load_format": "finite decimal values separated by ASCII whitespace, comma or semicolon; strict, no silent skipping",
            "skip_header": "verbose load() is strict (QYR-R112 on header); pass true to skip header. Micro file(path) defaults to skip_header=true (override with file(path, false))",
            "save": "save value -> file(\"relative/path.txt\") writes one number with %.17g and newline",
            "path_policy": "relative paths not containing '..' or ':' unless --allow-unsafe; lexical sandbox, not an OS sandbox",
        },
        "micro_frontend": {
            "auto_detect": "activates when source starts with '^{', 'v{', or '$name'",
            "blocks": {"high": "^{ ... }", "low": "v{ mem(v) }"},
            "function": "$avg2(x, y){ ~(x + y) / 2 }",
            "pipeline": "s=v|>(>100)*>(*1.1)+   // ops: > < >= <= == != ; map: + - * / ; reduce: + avg max min cnt",
            "control": {"if_else": '?(r1>20){"BIG"->out}:{"SMALL"->out}', "repeat": '@(2){"OK"->out}'},
            "io": {"emit": "x->out | x->hdr | x->err", "save": 'x->file("out.txt")', "load": 'v=file("data.csv")'},
        },
        "examples": {
            "verbose_pipeline": "let v = seq(100000); print v |> filter(x > 100) |> map(x * 1.1) |> reduce(sum);",
            "micro_pipeline": "^{v=seq(100000)\ns=v|>(>100)*>(*1.1)+\ns->out}",
            "function": "fn sq(n: int) -> int { return n * n; } print sq(5);",
            "csv_with_header": 'let d = load("sales.csv", true); print d |> filter(x >= 100) |> reduce(sum);',
            "control_and_assert": 'let i = 0; while i < 3 { i += 1; } assert i == 3, "bad count"; print i;',
        },
        "limits": {"repeat_count": MAX_REPEAT, "seq_and_array_length": MAX_ARRAY,
                   "string_bytes": MAX_STRING, "max_values_per_load": MAX_ARRAY},
        "diagnostics": {
            "compiler": "one JSON object on stderr: error, message, line, column, hint",
            "runtime": "one JSON object on stderr: error, kind, message, optional detail, line, column; exit code 2",
            "prefixes": ["QYR-L lexer", "QYR-P parser", "QYR-S semantic", "QYR-C backend", "QYR-B build", "QYR-R runtime/build execution", "QYR-IO host I/O"],
            "runtime_codes": {
                "QYR-R101": "division or modulo by zero",
                "QYR-R102": "numeric overflow or non-finite result",
                "QYR-R103": "mathematical domain error",
                "QYR-R104": "invalid repeat count",
                "QYR-R105": "invalid seq size or array size",
                "QYR-R106": "invalid or out-of-bounds array index",
                "QYR-R107": "empty avg/min/max reduction",
                "QYR-R108": "invalid numeric text conversion",
                "QYR-R110": "cannot open file for reading",
                "QYR-R111": "cannot read file",
                "QYR-R112": "invalid numeric data",
                "QYR-R113": "cannot open or write output file",
                "QYR-R114": "out of memory",
                "QYR-R115": "string too large",
                "QYR-R116": "assertion failed",
                "QYR-R117": "function reached its end without returning",
                "QYR-R118": "data file has too many values",
            },
        },
        "cli": {
            "--emit": ["c", "ir", "both"], "--run": "compile and explicitly execute (stdout is then only program output)",
            "--audit": "human-readable plan, writes/executes nothing", "--check": "typecheck only, JSON success envelope",
            "--quiet": "suppress compiler notices", "--allow-unsafe": "allow raw C and unrestricted lexical paths",
            "--bench": "emit reduction timing to stderr", "--timeout": "positive seconds for --run",
            "--capabilities": "print this manifest as JSON", "--version": "print compiler version",
        },
        "safety": {
            "raw_c": "only inside low { ... } and only with --allow-unsafe",
            "file_paths": "lexically restricted to relative paths unless --allow-unsafe",
            "arrays": "bounds and whole-number indices checked at runtime",
            "argv": "no command-line arguments are passed to Qyr programs",
            "runtime_error_output": "stderr JSON; exit 2",
        },
    }


def _positive_timeout(text):
    try:
        value = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError("timeout must be a number")
    if not math.isfinite(value) or value <= 0:
        raise argparse.ArgumentTypeError("timeout must be a positive finite number")
    return value


def main(argv=None):
    ap = argparse.ArgumentParser(prog="qyr", description=f"Qyr v{VERSION} compiler")
    ap.add_argument("source", nargs="?", type=Path)
    ap.add_argument("--version", action="version", version=f"Qyr {VERSION}")
    ap.add_argument("--capabilities", action="store_true", help="print machine-readable language capabilities as JSON")
    ap.add_argument("--emit", choices=("c", "ir", "both"), default="both")
    ap.add_argument("-o", "--output", type=Path, default=Path("build"))
    ap.add_argument("--cc", default=os.environ.get("CC", "gcc"))
    ap.add_argument("-O", choices=("0", "1", "2", "3"), default="3")
    ap.add_argument("--run", action="store_true", help="execute the compiled program (explicit opt-in)")
    ap.add_argument("--allow-unsafe", action="store_true", help="allow raw C and unrestricted lexical paths")
    ap.add_argument("--audit", action="store_true", help="print a plain-English audit only; compile or execute nothing")
    ap.add_argument("--check", action="store_true", help="typecheck only; do not write files or invoke a C compiler")
    ap.add_argument("--quiet", action="store_true", help="suppress compiler status notices")
    ap.add_argument("--bench", action="store_true", help="print OpenMP reduction timing to stderr")
    ap.add_argument("--timeout", type=_positive_timeout, default=10.0, help="seconds allowed for --run")
    args = ap.parse_args(argv)
    if args.capabilities:
        print(json.dumps(capabilities(), indent=2, ensure_ascii=False))
        return 0
    if args.source is None:
        ap.error("source is required unless --capabilities or --version is used")
    if args.audit and args.check:
        ap.error("--audit and --check are mutually exclusive")
    if args.run and (args.emit == "ir" or args.audit or args.check):
        ap.error("--run needs C output and cannot be combined with --audit or --check")
    try:
        source = args.source.read_text(encoding="utf-8-sig")
        if args.audit or args.check:
            program, _ = analyze(source, allow_unsafe=args.allow_unsafe)
            if args.audit:
                print("=== Qyr HUMAN AUDIT ===")
                print(human_audit(program))
            elif not args.quiet:
                print(json.dumps({"ok": True, "language": "Qyr", "version": VERSION}, ensure_ascii=False))
            return 0
        if args.emit == "ir":
            program, _ = analyze(source, allow_unsafe=args.allow_unsafe)
            c_code = None
        else:
            program, c_code = compile_source(source, args.allow_unsafe, args.bench)
        args.output.mkdir(parents=True, exist_ok=True)
        if args.emit in ("ir", "both"):
            ir_path = args.output / "program.qyir.json"
            ir_path.write_text(json.dumps(to_ir(program), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            if not args.run and not args.quiet:
                print(f"Generated {ir_path}")
        if c_code is not None:
            c_path = args.output / "program.c"
            c_path.write_text(c_code, encoding="utf-8")
            cc = shutil.which(args.cc)
            if not cc:
                raise QyrError("QYR-B001", f"C compiler {args.cc!r} not found")
            exe = args.output / ("program.exe" if os.name == "nt" else "program")
            base = [cc, "-std=c99", f"-O{args.O}", str(c_path), "-lm", "-o", str(exe)]
            fast = [cc, "-std=c99", f"-O{args.O}", "-march=native", "-fopenmp", str(c_path), "-lm", "-o", str(exe)]
            res = subprocess.run(fast, capture_output=True, text=True, encoding="utf-8", errors="replace")
            if res.returncode:
                res = subprocess.run(base, capture_output=True, text=True, encoding="utf-8", errors="replace")
            if res.returncode:
                raise QyrError("QYR-B002", res.stderr.strip() or "native compilation failed",
                              hint="inspect the generated program.c")
            if not args.run and not args.quiet:
                print(f"Generated {c_path}")
                print(f"Compiled {exe}; use --run to execute.")
            if args.run:
                sys.stdout.flush()
                try:
                    run = subprocess.run([str(exe.resolve())], check=False, timeout=args.timeout)
                except subprocess.TimeoutExpired:
                    raise QyrError("QYR-R001", f"program exceeded {args.timeout}s")
                return 128 + (-run.returncode) if run.returncode < 0 else run.returncode
        return 0
    except QyrError as e:
        print(json.dumps(e.as_dict(), ensure_ascii=False), file=sys.stderr)
        return 1
    except (OSError, UnicodeError) as e:
        print(json.dumps({"error": "QYR-IO", "message": str(e)}, ensure_ascii=False), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())