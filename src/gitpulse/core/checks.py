"""AST quality checks, secret scanning & diff redaction, and test runner gate."""

from __future__ import annotations

import ast
import importlib.util
import json
import math
import re
import shutil
import subprocess
import sys
from collections import Counter
from pathlib import Path, PurePosixPath

SECRET_ENTROPY_THRESHOLD = 3.7
SECRET_MIN_LEN = 20

_PEM_BEGIN_RE = re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----")
_PEM_END_RE = re.compile(r"-----END [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----")

_NAMED_SECRET_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("google_api_key", re.compile(r"AIza[0-9A-Za-z\-_]{20,}")),
    ("aws_access_key", re.compile(r"(?:AKIA|ASIA)[0-9A-Z]{16}")),
    ("github_token", re.compile(r"(?:gh[pousr]_[A-Za-z0-9_]{20,}|github_pat_[A-Za-z0-9_]{20,})")),
    ("sk_api_key", re.compile(r"sk-(?:proj-|live-|test-)?[A-Za-z0-9\-_]{16,}")),
    ("slack_token", re.compile(r"xox[baprs]-[A-Za-z0-9-]{10,}")),
    ("private_key_block", _PEM_BEGIN_RE),
]

_URL_CREDENTIALS_RE = re.compile(r"https?://[^/\s:@]+:([^/\s@]{4,})@")
_SECRET_KEY_RE = r"(?:[A-Za-z0-9_.-]*_)?(?:api_?key|apikey|secret(?:_?key)?|auth_?token|access_?token|refresh_?token|token|password|passwd|private_?key|signing_?key)"
_ASSIGNMENT_RE = re.compile(
    rf"""(?i)\b{_SECRET_KEY_RE}["']?\s*[:=]\s*(?:"([^"\n]{{8,}})"|'([^'\n]{{8,}})')"""
)
_UNQUOTED_ASSIGNMENT_RE = re.compile(
    rf"""(?i)\b{_SECRET_KEY_RE}["']?\s*([:=])\s*([^\s"'`#,\n()\[\]{{}}]{{8,}})"""
)
_ENV_CANDIDATE_RE = re.compile(r"""(?:^|\s)[A-Z][A-Z0-9_]{2,}=([^\s'"]{20,})""")

_HEX_HASH_RE = re.compile(r"^[0-9a-fA-F]{32}(?:[0-9a-fA-F]{8})?(?:[0-9a-fA-F]{24})?$")
_UUID_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)
_PATH_RE = re.compile(
    r"^/?(?:(?:[A-Za-z0-9._-]+/){2,}[A-Za-z0-9._-]*|[A-Za-z0-9._-]+/[A-Za-z0-9._-]+\.[A-Za-z0-9]{1,10})$"
)
_CODE_FILENAME_RE = re.compile(
    r"^[A-Za-z0-9._-]+\.(?:h|hpp|hxx|c|cpp|cc|cxx|py|js|mjs|cjs|ts|tsx|jsx|go|rs|java|json|csv|xml|zip|pdf|md|txt|css|scss|html|svg|png|jpg|jpeg|webp|yml|yaml|toml|lock)$",
    re.IGNORECASE,
)
_LOWER_IDENT_RE = re.compile(r"^[a-z0-9]+(?:[_-][a-z0-9]+)+$")
_HTTP_HEADER_RE = re.compile(r"^[A-Z][A-Za-z]*(?:-[A-Z][A-Za-z]+)+$")
_MIME_TYPE_RE = re.compile(r"^(?:application|text|image|audio|video)/[A-Za-z0-9.+-]+$")
_PLAIN_URL_RE = re.compile(r"^https?://[^/\s@]+(?:/[^\s]*)?$")
_NPM_SCOPED_PKG_RE = re.compile(r"^@[a-z0-9][a-z0-9._-]*/[a-z0-9][a-z0-9._-]*$")
_UPPER_WORD_PATH_RE = re.compile(r"^[A-Z]+(?:/[A-Z]+)+$")
_DATA_URI_RE = re.compile(
    r"^data:[A-Za-z0-9.+-]+/[A-Za-z0-9.+-]+(?:;[A-Za-z0-9.=_-]+)*,", re.IGNORECASE
)
_DOTTED_IDENT_RE = re.compile(r"^[A-Za-z_$][A-Za-z0-9_$]*(?:\.[A-Za-z_$][A-Za-z0-9_$]*)+$")
_CODE_ASSIGN_EXTS = {
    ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx",
    ".py", ".java", ".go", ".rs", ".c", ".cc", ".cpp", ".cxx", ".h", ".hpp",
}
_TEMPLATE_BRACES_RE = re.compile(r"\{[A-Za-z0-9_.\[\]'\" ]+\}")
_REGEX_LIKE_RE = re.compile(
    r"(?:^(?:\^|\(\?[imsx:=!<]|\[|\\[dwsb])|\{\d+(?:,\d*)?\}|\[[^\]]*\\[^\]]*\]|\\[sSdDwWbB]|<[^>]+>[^>]*</[a-zA-Z]+>)"
)
_TYPE_WORDS = {"none", "null", "false", "true", "undefined", "nil", "list", "dict", "set", "tuple", "str", "int", "float", "bool", "any", "object", '""', "''"}
_PLACEHOLDER_HINTS = (
    "[redacted_secret]",
    "your_",
    "<your",
    "changeme",
    "placeholder",
    "example_",
    "dummy",
    "xxxx",
)
_PLACEHOLDER_VALUES = {"none", "null", "false", "true", "undefined", "nil", '""', "''"}

_HUNK_RE = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@")
_DIFF_HDR_RE = re.compile(r"^diff --git a/(.+?) b/(.+?)$")


def shannon_entropy(text: str) -> float:
    """Compute Shannon entropy in bits per character."""
    if not text:
        return 0.0
    length = len(text)
    counts = Counter(text)
    return -sum((c / length) * math.log2(c / length) for c in counts.values())


def _is_placeholder(val: str) -> bool:
    low = val.lower().strip()
    if not low or low in _TYPE_WORDS:
        return True
    if "[redacted_secret]" in low:
        return True
    if low.startswith(("os.getenv", "os.environ", "process.env", "${", "{{")):
        return True
    if (low.startswith("<") and low.endswith(">")) or (low.startswith("{") and low.endswith("}")):
        return True
    if set(low) <= {"*", "x", "-", "_"}:
        return True
    if any(hint in low for hint in _PLACEHOLDER_HINTS):
        # Do not whitelist high-entropy 20+ char secrets just for containing words like example_ or dummy.
        if len(val) >= SECRET_MIN_LEN and shannon_entropy(val) >= SECRET_ENTROPY_THRESHOLD:
            return False
        return True
    return False


def _is_false_positive_entropy_candidate(val: str) -> bool:
    if not val or " " in val or "\t" in val:
        return True
    if _is_placeholder(val):
        return True
    if _HEX_HASH_RE.match(val) or _UUID_RE.match(val) or _DATA_URI_RE.match(val):
        return True
    if _NPM_SCOPED_PKG_RE.match(val) or _UPPER_WORD_PATH_RE.match(val):
        return True
    if ("," in val and "=" not in val) or re.match(r"^[A-Za-z]+-{1,2}$", val):
        return True
    if (_PATH_RE.match(val) or _CODE_FILENAME_RE.match(val) or _MIME_TYPE_RE.match(val)) and "=" not in val and ":" not in val:
        return True
    if _LOWER_IDENT_RE.match(val) or _HTTP_HEADER_RE.match(val):
        return True
    if val.startswith("--pretty="):
        return True
    if _TEMPLATE_BRACES_RE.search(val) or _REGEX_LIKE_RE.search(val) or "\\x" in val or "\\n" in val:
        return True
    if _PLAIN_URL_RE.match(val) and not any(p in val.lower() for p in ("key=", "token=", "secret=", "password=")):
        return True
    return False


def _extract_quoted_values(line_text: str) -> list[str]:
    """Extract balanced single/double quoted substrings left-to-right without bridging gaps."""
    values: list[str] = []
    n = len(line_text)
    i = 0
    while i < n:
        ch = line_text[i]
        if ch not in ('"', "'"):
            i += 1
            continue
        if (
            ch == "'"
            and i > 0
            and i + 1 < n
            and line_text[i - 1].isalnum()
            and line_text[i + 1].isalpha()
        ):
            i += 1
            continue
        quote = ch
        j = i + 1
        chars: list[str] = []
        closed = False
        while j < n:
            c = line_text[j]
            if c == "\\" and j + 1 < n:
                chars.append(c)
                chars.append(line_text[j + 1])
                j += 2
                continue
            if c == quote:
                closed = True
                break
            chars.append(c)
            j += 1
        if closed:
            values.append("".join(chars))
            i = j + 1
        else:
            i += 1
    return values


def _mask_preview(secret: str) -> str:
    if "PRIVATE KEY" in secret:
        return "-----BEGIN ... [REDACTED]"
    if len(secret) >= 8:
        return f"{secret[:3]}****"
    return "***REDACTED***"


def _scan_line(
    line_text: str,
    file_name: str,
    line_no: int | None,
    findings: list[dict],
    raw_secrets: set[str],
    seen_keys: set[tuple[str, int | None, str, str]],
) -> None:
    def record(rule: str, secret_val: str) -> None:
        if not secret_val or "[REDACTED_SECRET]" in secret_val:
            return
        raw_secrets.add(secret_val)
        key = (file_name, line_no, rule, _mask_preview(secret_val))
        if key not in seen_keys:
            seen_keys.add(key)
            findings.append(
                {
                    "file": file_name,
                    "line": line_no,
                    "rule": rule,
                    "preview": key[3],
                }
            )

    for rule, pattern in _NAMED_SECRET_PATTERNS:
        for match in pattern.finditer(line_text):
            record(rule, match.group(0))

    for match in _URL_CREDENTIALS_RE.finditer(line_text):
        val = match.group(1) or ""
        if val and not _is_placeholder(val):
            record("url_credentials", val)

    for match in _ASSIGNMENT_RE.finditer(line_text):
        val = match.group(1) or match.group(2) or ""
        if val and not _is_placeholder(val):
            record("secret_assignment", val)

    is_code_file = PurePosixPath(file_name).suffix.lower() in _CODE_ASSIGN_EXTS
    for match in _UNQUOTED_ASSIGNMENT_RE.finditer(line_text):
        sep = match.group(1) or ""
        val = match.group(2) or ""
        tail = line_text[match.end() :]
        # Skip Python/TS type annotations (`key: Type = ...`) and calls/subscripts (`key = fn(...)`).
        if sep == ":" and re.match(r"^(?:\[[^\]]*\])?\s*=", tail):
            continue
        if tail.startswith(("(", "[")):
            continue
        # In source code object literals (`{ password: user.password, token: cleanPass }`),
        # unquoted identifiers/property chains are variables rather than literal secrets.
        if sep == ":" and is_code_file and re.fullmatch(r"[A-Za-z_$][A-Za-z0-9_$.]*", val):
            continue
        if _DOTTED_IDENT_RE.match(val) and len(val) < 28:
            continue
        if val and not _is_placeholder(val):
            record("secret_assignment", val)

    for val in _extract_quoted_values(line_text):
        if (
            len(val) >= SECRET_MIN_LEN
            and not _is_false_positive_entropy_candidate(val)
            and shannon_entropy(val) >= SECRET_ENTROPY_THRESHOLD
        ):
            record("high_entropy_string", val)

    for match in _ENV_CANDIDATE_RE.finditer(line_text):
        val = match.group(1) or ""
        if (
            len(val) >= SECRET_MIN_LEN
            and not _is_false_positive_entropy_candidate(val)
            and shannon_entropy(val) >= SECRET_ENTROPY_THRESHOLD
        ):
            record("high_entropy_env_value", val)


def _redact_diff(raw_diff: str, raw_secrets: set[str]) -> str:
    if not raw_diff:
        return ""

    # Redact PEM private key blocks BEFORE raw_secrets replacement so BEGIN
    # headers are not masked before their body and END lines are stripped.
    out_lines: list[str] = []
    in_pem = False
    for line in raw_diff.splitlines(keepends=True):
        if line.startswith(("diff --git ", "--- ", "+++ ", "@@ ")):
            in_pem = False
            out_lines.append(line)
            continue

        nl = "\r\n" if line.endswith("\r\n") else ("\n" if line.endswith("\n") else "")
        prefix = line[0] if line[:1] in ("+", "-", " ") else ""
        if _PEM_BEGIN_RE.search(line):
            in_pem = not _PEM_END_RE.search(line)
            out_lines.append(f"{prefix}[REDACTED_SECRET]{nl}")
            continue
        if in_pem:
            if _PEM_END_RE.search(line):
                in_pem = False
            out_lines.append(f"{prefix}[REDACTED_SECRET]{nl}")
            continue
        out_lines.append(line)

    masked = "".join(out_lines)
    for secret in sorted(raw_secrets, key=len, reverse=True):
        masked = masked.replace(secret, "[REDACTED_SECRET]")
    return masked


def scan_secrets_and_mask(
    raw_diff: str, changed_files_content: dict[str, str] | None = None
) -> dict:
    """Detect hardcoded secrets via regex + Shannon entropy and redact them."""
    findings: list[dict] = []
    raw_secrets: set[str] = set()
    redact_only_secrets: set[str] = set()
    seen_keys: set[tuple[str, int | None, str, str]] = set()

    has_diff_headers = "diff --git " in raw_diff or "\n@@ " in raw_diff or raw_diff.startswith("@@ ")
    cur_file = "<diff>"
    new_line_no: int | None = None
    in_hunk = False

    for idx, line in enumerate(raw_diff.splitlines(), start=1):
        if has_diff_headers:
            m_hdr = _DIFF_HDR_RE.match(line)
            if m_hdr:
                cur_file = m_hdr.group(2)
                in_hunk = False
                continue
            if line.startswith("+++ b/"):
                cur_file = line[6:]
                continue
            m_hunk = _HUNK_RE.match(line)
            if m_hunk:
                new_line_no = int(m_hunk.group(1))
                in_hunk = True
                continue
            if not in_hunk:
                continue
            if line.startswith("+") and not line.startswith("+++ "):
                _scan_line(
                    line[1:], cur_file, new_line_no, findings, raw_secrets, seen_keys
                )
                if new_line_no is not None:
                    new_line_no += 1
            elif line.startswith("-") and not line.startswith("--- "):
                # Redact removed secrets in masked_diff without blocking secret-removal commits.
                _scan_line(line[1:], cur_file, None, [], redact_only_secrets, set())
            elif line.startswith(" ") and new_line_no is not None:
                new_line_no += 1
        else:
            _scan_line(line, cur_file, idx, findings, raw_secrets, seen_keys)

    if changed_files_content:
        for rel_path, content in changed_files_content.items():
            in_pem = False
            for line_no, text_line in enumerate(content.splitlines(), start=1):
                _scan_line(
                    text_line, rel_path, line_no, findings, raw_secrets, seen_keys
                )
                if _PEM_BEGIN_RE.search(text_line):
                    in_pem = not _PEM_END_RE.search(text_line)
                elif in_pem:
                    m_end = _PEM_END_RE.search(text_line)
                    if m_end:
                        raw_secrets.add(m_end.group(0))
                        in_pem = False
                    else:
                        body_seg = text_line.strip().strip("\"'`,")
                        if len(body_seg) >= 6 and not _is_placeholder(body_seg):
                            raw_secrets.add(body_seg)

    masked_diff = _redact_diff(raw_diff, raw_secrets | redact_only_secrets)
    return {
        "passed": len(findings) == 0,
        "findings": findings,
        "masked_diff": masked_diff,
    }


class _AstInspector(ast.NodeVisitor):
    """DFS AST inspector for changed functions and nested loops (depth >= 2)."""

    def __init__(self, rel_path: str, added_lines: set[int]) -> None:
        self.rel_path = rel_path
        self.added_lines = added_lines
        self.scope_stack: list[str] = []
        self.loop_depth = 0
        self.changed_functions: list[str] = []
        self.warnings: list[dict] = []

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        saved_depth = self.loop_depth
        self.loop_depth = 0
        self.scope_stack.append(node.name)
        self.generic_visit(node)
        self.scope_stack.pop()
        self.loop_depth = saved_depth

    def _visit_func(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        qualname = ".".join([*self.scope_stack, node.name])
        dec_lines = [d.lineno for d in node.decorator_list] if node.decorator_list else []
        start_line = min([node.lineno, *dec_lines])
        end_line = getattr(node, "end_lineno", None) or node.lineno
        if any(start_line <= ln <= end_line for ln in self.added_lines):
            self.changed_functions.append(f"{self.rel_path}:{qualname}")

        saved_depth = self.loop_depth
        self.loop_depth = 0
        self.scope_stack.append(node.name)
        self.generic_visit(node)
        self.scope_stack.pop()
        self.loop_depth = saved_depth

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._visit_func(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._visit_func(node)

    def _visit_loop(self, node: ast.For | ast.AsyncFor | ast.While) -> None:
        self.loop_depth += 1
        if self.loop_depth >= 2:
            func_name = ".".join(self.scope_stack) if self.scope_stack else "<module>"
            self.warnings.append(
                {
                    "file": self.rel_path,
                    "line": node.lineno,
                    "function": func_name,
                    "depth": self.loop_depth,
                    "message": (
                        f"Nested loop (depth {self.loop_depth}, potential O(n^{self.loop_depth})) "
                        f"in {func_name} at {self.rel_path}:{node.lineno}"
                    ),
                }
            )
        self.generic_visit(node)
        self.loop_depth -= 1

    def visit_For(self, node: ast.For) -> None:
        self._visit_loop(node)

    def visit_AsyncFor(self, node: ast.AsyncFor) -> None:
        self._visit_loop(node)

    def visit_While(self, node: ast.While) -> None:
        self._visit_loop(node)


_BRACE_LANG_EXTS = {
    ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx",
    ".c", ".cc", ".cpp", ".cxx", ".h", ".hpp",
    ".go", ".rs", ".java",
}
_JS_EXTS = {".js", ".mjs", ".cjs"}
_CPP_EXTS = {".cc", ".cpp", ".cxx"}
_C_EXTS = {".c"}
_CONTROL_KEYWORDS = frozenset(
    {"if", "else", "for", "while", "switch", "catch", "try", "do", "return", "sizeof", "typeof"}
)
_LOOP_KEYWORDS = frozenset({"for", "while", "do"})
_BRACE_PAIRS = {"(": ")", "[": "]", "{": "}"}
_CLOSING_TO_OPEN = {")": "(", "]": "[", "}": "{"}
_REGEX_PREV_CHARS = set("=(,:![!&|?{;\n")


def _tokenize_brace_source(rel_path: str, source: str) -> tuple[list[tuple[str, str, int]], list[dict]]:
    """Tokenize C-style source ignoring comments and literals, detecting unclosed comments."""
    tokens: list[tuple[str, str, int]] = []
    errors: list[dict] = []
    is_rust = rel_path.endswith(".rs")
    is_js_like = PurePosixPath(rel_path).suffix.lower() in {".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx"}
    n = len(source)
    i = 0
    line = 1
    prev_sig = "\n"

    while i < n:
        ch = source[i]
        if ch == "\n":
            line += 1
            i += 1
            continue
        if ch in " \t\r":
            i += 1
            continue

        # Line comment //
        if ch == "/" and i + 1 < n and source[i + 1] == "/":
            nl = source.find("\n", i + 2)
            i = n if nl == -1 else nl
            continue

        # Block comment /* ... */
        if ch == "/" and i + 1 < n and source[i + 1] == "*":
            start_line = line
            end = source.find("*/", i + 2)
            if end == -1:
                errors.append({"file": rel_path, "lineno": start_line, "offset": None, "msg": "Unclosed block comment"})
                break
            line += source.count("\n", i + 2, end + 2)
            i = end + 2
            continue

        # JS/TS regex literal /pattern/flags
        if is_js_like and ch == "/" and prev_sig in _REGEX_PREV_CHARS:
            j = i + 1
            in_class = False
            closed = False
            while j < n and source[j] != "\n":
                c = source[j]
                if c == "\\":
                    j += 2
                    continue
                if c == "[":
                    in_class = True
                elif c == "]":
                    in_class = False
                elif c == "/" and not in_class:
                    closed = True
                    j += 1
                    while j < n and source[j].isalpha():
                        j += 1
                    break
                j += 1
            if closed:
                tokens.append(("REGEX", "", line))
                prev_sig = "R"
                i = j
                continue

        # String or template literals
        if ch in ('"', "`") or (ch == "'" and not is_rust):
            quote = ch
            i += 1
            while i < n:
                c = source[i]
                if c == "\\":
                    if i + 1 < n and source[i + 1] == "\n":
                        line += 1
                    i += 2
                    continue
                if c == "\n":
                    line += 1
                    if quote != "`":
                        i += 1
                        break
                elif c == quote:
                    i += 1
                    break
                i += 1
            tokens.append(("STR", "", line))
            prev_sig = '"'
            continue

        # Rust char literal vs lifetime ('a)
        if ch == "'" and is_rust:
            m_char = re.match(r"'(?:\\.|[^'\n])'", source[i : i + 6])
            if m_char:
                i += len(m_char.group(0))
                tokens.append(("STR", "", line))
                prev_sig = "'"
                continue

        if ch.isalpha() or ch == "_":
            j = i + 1
            while j < n and (source[j].isalnum() or source[j] == "_"):
                j += 1
            word = source[i:j]
            tokens.append(("ID", word, line))
            prev_sig = "A"
            i = j
            continue

        if ch in "()[]{}":
            tokens.append(("SYM", ch, line))
            prev_sig = ch
            i += 1
            continue

        tokens.append(("SYM", ch, line))
        prev_sig = ch
        i += 1

    return tokens, errors


def _extract_func_name(tokens: list[tuple[str, str, int]], brace_idx: int, rel_path: str) -> str | None:
    """Detect function name immediately preceding a '{' token in C-like languages."""
    # Look back for closing ')' before '{' (skip optional return type / throw / const / noexcept)
    paren_close = -1
    k = brace_idx - 1
    steps = 0
    while k >= 0 and steps < 18:
        kind, val, _ = tokens[k]
        if val in (";", "{", "}"):
            return None
        if val == ")":
            paren_close = k
            break
        k -= 1
        steps += 1
    if paren_close == -1:
        return None

    # Walk backward to matching '('
    depth = 0
    paren_open = -1
    for m in range(paren_close, -1, -1):
        val = tokens[m][1]
        if val == ")":
            depth += 1
        elif val == "(":
            depth -= 1
            if depth == 0:
                paren_open = m
                break
    if paren_open <= 0:
        return None

    # Check token right before '(' (or before arrow '=>' / '=' for JS const foo = (...) => {)
    prev_idx = paren_open - 1
    while prev_idx >= 0 and tokens[prev_idx][1] in ("async", "*", "&"):
        prev_idx -= 1
    if prev_idx < 0:
        return None

    pk, pv, _ = tokens[prev_idx]
    if pk == "ID" and pv not in _CONTROL_KEYWORDS:
        # Handle Go method receiver `func (s *Srv) Name(...)` -> paren_open matched `(s *Srv)` only if no second `(`
        return pv
    if pv == "=" and prev_idx >= 1 and tokens[prev_idx - 1][0] == "ID":
        cand = tokens[prev_idx - 1][1]
        if cand not in _CONTROL_KEYWORDS:
            return cand
    if rel_path.endswith(".go") and pk == "ID" and pv == "func":
        return "<anon>"
    return None


def _inspect_brace_code(
    rel_path: str, source: str, added_lines: set[int]
) -> tuple[list[dict], list[str], list[dict]]:
    """Run delimiter balance, changed-function detection, and loop-depth check for C-style files."""
    tokens, syntax_errors = _tokenize_brace_source(rel_path, source)
    warnings: list[dict] = []
    changed_functions: list[str] = []

    delim_stack: list[tuple[str, int]] = []
    brace_meta: list[tuple[bool, int, str | None]] = []  # (is_loop, loop_reset_depth, func_name)
    func_stack: list[tuple[str, int]] = []
    loop_depth = 0
    pending_loop_line: int | None = None
    pending_paren_depth = 0

    for idx, (kind, val, ln) in enumerate(tokens):
        if kind == "ID":
            if val in _LOOP_KEYWORDS:
                # In C-like languages, ignore `while (...)` closing a `do { ... } while (...);`
                if not (val == "while" and idx > 0 and tokens[idx - 1][1] == "}"):
                    pending_loop_line = ln
                    pending_paren_depth = 0
            elif pending_loop_line is not None and pending_paren_depth == 0 and val in _CONTROL_KEYWORDS:
                pending_loop_line = None

        if kind != "SYM":
            continue

        if val in ("(", "["):
            delim_stack.append((val, ln))
            if pending_loop_line is not None and val == "(":
                pending_paren_depth += 1
        elif val in (")", "]"):
            if not delim_stack or delim_stack[-1][0] != _CLOSING_TO_OPEN[val]:
                syntax_errors.append(
                    {"file": rel_path, "lineno": ln, "offset": None, "msg": f"Unmatched '{val}'"}
                )
            else:
                delim_stack.pop()
                if pending_loop_line is not None and val == ")" and pending_paren_depth > 0:
                    pending_paren_depth -= 1
        elif val == ";":
            if pending_loop_line is not None and pending_paren_depth == 0:
                pending_loop_line = None
        elif val == "{":
            delim_stack.append(("{", ln))
            is_loop = pending_loop_line is not None and pending_paren_depth == 0
            func_name = None if is_loop else _extract_func_name(tokens, idx, rel_path)
            saved_loop = loop_depth

            if func_name:
                func_stack.append((func_name, ln))
                loop_depth = 0
            elif is_loop:
                loop_depth += 1
                if loop_depth >= 2:
                    cur_fn = func_stack[-1][0] if func_stack else "<module>"
                    warnings.append(
                        {
                            "file": rel_path,
                            "line": pending_loop_line,
                            "function": cur_fn,
                            "depth": loop_depth,
                            "message": (
                                f"Nested loop (depth {loop_depth}, potential O(n^{loop_depth})) "
                                f"in {cur_fn} at {rel_path}:{pending_loop_line}"
                            ),
                        }
                    )
            pending_loop_line = None
            brace_meta.append((is_loop, saved_loop, func_name))
        elif val == "}":
            if not delim_stack or delim_stack[-1][0] != "{":
                syntax_errors.append(
                    {"file": rel_path, "lineno": ln, "offset": None, "msg": "Unmatched '}'"}
                )
            else:
                delim_stack.pop()
                if brace_meta:
                    is_loop, saved_loop, func_name = brace_meta.pop()
                    if func_name and func_stack:
                        fn, start_ln = func_stack.pop()
                        if any(start_ln <= a <= ln for a in added_lines):
                            changed_functions.append(f"{rel_path}:{fn}")
                        loop_depth = saved_loop
                    elif is_loop:
                        loop_depth = max(0, loop_depth - 1)

    for opener, open_ln in delim_stack:
        syntax_errors.append(
            {"file": rel_path, "lineno": open_ln, "offset": None, "msg": f"Unclosed '{opener}'"}
        )

    return syntax_errors, changed_functions, warnings


def _run_external_syntax_check(root: Path, fp: Path, rel: str, ext: str) -> list[dict]:
    """Run installed language syntax checker (node / g++ / gcc / gofmt) when available."""
    cmd: list[str] | None = None
    if ext in _JS_EXTS and shutil.which("node"):
        cmd = ["node", "--check", str(fp)]
    elif ext in _CPP_EXTS and shutil.which("g++"):
        cmd = ["g++", "-fsyntax-only", "-I", str(root), str(fp)]
    elif ext in _C_EXTS and shutil.which("gcc"):
        cmd = ["gcc", "-fsyntax-only", "-I", str(root), str(fp)]
    elif ext == ".go" and shutil.which("gofmt"):
        cmd = ["gofmt", "-e", str(fp)]

    if not cmd:
        return []

    try:
        res = subprocess.run(cmd, cwd=str(root), capture_output=True, text=True, errors="replace", timeout=10)
    except (subprocess.TimeoutExpired, OSError):
        return []

    if res.returncode == 0:
        return []

    err_text = (res.stderr or res.stdout or "").strip()
    if ext in (_CPP_EXTS | _C_EXTS) and "fatal error:" in err_text and "No such file or directory" in err_text:
        # Avoid blocking on missing external third-party headers not present in local include paths.
        return []

    lineno: int | None = None
    msg = "Syntax check failed"
    m_line = re.search(r":(\d+)(?::(\d+))?(?::\s*(?:error|fatal error):\s*(.+))?", err_text)
    if m_line:
        lineno = int(m_line.group(1))
        if m_line.group(3):
            msg = m_line.group(3).strip()
        else:
            lines = [ln.strip() for ln in err_text.splitlines() if ln.strip()]
            for ln in lines:
                if "SyntaxError:" in ln or "error:" in ln:
                    msg = ln
                    break
    elif err_text:
        msg = err_text.splitlines()[0][:200]

    return [{"file": rel, "lineno": lineno or 1, "offset": None, "msg": msg}]


def run_ast_checks(
    repo_path: Path,
    changed_files: list[str],
    deleted_files: list[str],
    binary_files: list[str],
    added_lines_by_file: dict[str, list[int]],
) -> dict:
    """Run AST/syntax validation, changed-symbol mapping, and nested-loop warnings."""
    root = Path(repo_path).resolve()
    deleted_set = set(deleted_files)
    binary_set = set(binary_files)

    syntax_errors: list[dict] = []
    warnings: list[dict] = []
    changed_functions: list[str] = []
    checked_files: list[str] = []
    skipped_files: list[str] = []

    for rel in changed_files:
        ext = PurePosixPath(rel).suffix.lower() if rel else ""
        is_supported = ext == ".py" or ext == ".json" or ext in _BRACE_LANG_EXTS
        if (
            not rel
            or "\x00" in rel
            or ".." in PurePosixPath(rel).parts
            or rel in deleted_set
            or rel in binary_set
            or not is_supported
        ):
            skipped_files.append(rel)
            continue

        fp = (root / rel).resolve()
        try:
            fp.relative_to(root)
        except ValueError:
            skipped_files.append(rel)
            continue

        if not fp.is_file():
            skipped_files.append(rel)
            continue

        try:
            source = fp.read_text(encoding="utf-8", errors="strict")
        except (OSError, UnicodeDecodeError):
            skipped_files.append(rel)
            continue

        checked_files.append(rel)
        if ext == ".py":
            try:
                tree = ast.parse(source, filename=rel)
            except SyntaxError as exc:
                syntax_errors.append(
                    {
                        "file": rel,
                        "lineno": exc.lineno,
                        "offset": exc.offset,
                        "msg": exc.msg,
                    }
                )
                continue

            inspector = _AstInspector(rel, set(added_lines_by_file.get(rel, [])))
            inspector.visit(tree)
            changed_functions.extend(inspector.changed_functions)
            warnings.extend(inspector.warnings)
        elif ext == ".json":
            try:
                json.loads(source)
            except json.JSONDecodeError as exc:
                syntax_errors.append(
                    {
                        "file": rel,
                        "lineno": exc.lineno,
                        "offset": exc.colno,
                        "msg": exc.msg,
                    }
                )
        else:
            ext_errs = _run_external_syntax_check(root, fp, rel, ext)
            brace_errs, brace_funcs, brace_warns = _inspect_brace_code(
                rel, source, set(added_lines_by_file.get(rel, []))
            )
            syntax_errors.extend(ext_errs if ext_errs else brace_errs)
            changed_functions.extend(brace_funcs)
            warnings.extend(brace_warns)

    return {
        "passed": len(syntax_errors) == 0,
        "syntax_errors": syntax_errors,
        "warnings": warnings,
        "changed_functions": changed_functions,
        "checked_files": checked_files,
        "skipped_files": skipped_files,
    }


def _detect_test_command(
    repo_path: Path, runner_cmd: list[str] | None
) -> tuple[list[str] | None, str]:
    if runner_cmd is not None:
        return list(runner_cmd), " ".join(runner_cmd)

    venv_pytest = repo_path / ".venv" / "bin" / "pytest"
    if venv_pytest.is_file():
        return [str(venv_pytest), "-q"], ".venv/bin/pytest"

    has_tests_dir = (repo_path / "tests").is_dir() and any(
        (repo_path / "tests").rglob("test*.py")
    )
    has_root_tests = any(repo_path.glob("test_*.py"))
    if has_tests_dir or has_root_tests:
        if importlib.util.find_spec("pytest") is not None:
            return [sys.executable, "-m", "pytest", "-q"], "pytest"
        if has_tests_dir:
            return [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-v"], "unittest"
        return [
            sys.executable,
            "-m",
            "unittest",
            "discover",
            "-s",
            ".",
            "-p",
            "test_*.py",
            "-v",
        ], "unittest"

    pkg_json = repo_path / "package.json"
    if pkg_json.is_file() and shutil.which("npm"):
        try:
            pkg = json.loads(pkg_json.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            pkg = {}
        test_script = str((pkg.get("scripts") or {}).get("test") or "").strip()
        if (
            test_script
            and "no test specified" not in test_script.lower()
            and ((repo_path / "node_modules").is_dir() or "node --test" in test_script or test_script.startswith("node "))
        ):
            return ["npm", "test", "--silent"], "npm test"

    if (repo_path / "Cargo.toml").is_file() and shutil.which("cargo"):
        return ["cargo", "test", "--quiet"], "cargo test"

    if ((repo_path / "go.mod").is_file() or any(repo_path.rglob("*_test.go"))) and shutil.which("go"):
        return ["go", "test", "./..."], "go test"

    return None, "none"


def run_test_gate(
    repo_path: Path, timeout_sec: int = 30, runner_cmd: list[str] | None = None
) -> dict:
    """Execute repository tests safely without touching bare pytest shims."""
    root = Path(repo_path).resolve()
    cmd, runner_name = _detect_test_command(root, runner_cmd)
    if cmd is None:
        return {
            "status": "SKIP",
            "passed": True,
            "runner": "none",
            "exit_code": None,
            "output": "No test files or runner detected; skipping test gate.",
            "timed_out": False,
        }

    try:
        res = subprocess.run(
            cmd,
            cwd=str(root),
            capture_output=True,
            text=True,
            errors="replace",
            timeout=timeout_sec,
        )
    except subprocess.TimeoutExpired:
        return {
            "status": "FAIL",
            "passed": False,
            "runner": runner_name,
            "exit_code": None,
            "output": f"Test runner timed out after {timeout_sec}s.",
            "timed_out": True,
        }
    except OSError as exc:
        return {
            "status": "FAIL",
            "passed": False,
            "runner": runner_name,
            "exit_code": None,
            "output": f"Failed to execute test runner: {exc}",
            "timed_out": False,
        }

    combined = "\n".join(
        part for part in (res.stdout.strip(), res.stderr.strip()) if part
    )[:8000]

    if "pytest" in runner_name and res.returncode == 5:
        return {
            "status": "SKIP",
            "passed": True,
            "runner": runner_name,
            "exit_code": res.returncode,
            "output": combined or "No tests collected.",
            "timed_out": False,
        }

    if res.returncode == 0:
        return {
            "status": "PASS",
            "passed": True,
            "runner": runner_name,
            "exit_code": res.returncode,
            "output": combined or "All tests passed.",
            "timed_out": False,
        }

    return {
        "status": "FAIL",
        "passed": False,
        "runner": runner_name,
        "exit_code": res.returncode,
        "output": combined or f"Test runner exited with code {res.returncode}.",
        "timed_out": False,
    }


def run_all_checks(
    repo_path: str | Path,
    snapshot: dict | None = None,
    test_timeout_sec: int = 30,
    runner_cmd: list[str] | None = None,
) -> dict:
    """Run AST checks, secret scanning/masking, and test gate on a repository."""
    from gitpulse.core.git_ops import get_repo_snapshot, validate_repo

    root = validate_repo(repo_path)
    snap = snapshot if snapshot is not None else get_repo_snapshot(root)

    deleted_set = set(snap.get("deleted_files", []))
    binary_set = set(snap.get("binary_files", []))
    changed_files_content: dict[str, str] = {}
    for rel in snap.get("changed_files", []):
        if rel in deleted_set or rel in binary_set:
            continue
        fp = (root / rel).resolve()
        try:
            fp.relative_to(root)
        except ValueError:
            continue
        if fp.is_file() and fp.stat().st_size <= 5_000_000:
            try:
                changed_files_content[rel] = fp.read_text(
                    encoding="utf-8", errors="replace"
                )
            except OSError:
                pass

    ast_res = run_ast_checks(
        root,
        snap.get("changed_files", []),
        snap.get("deleted_files", []),
        snap.get("binary_files", []),
        snap.get("added_lines_by_file", {}),
    )
    secrets_res = scan_secrets_and_mask(
        snap.get("raw_diff", ""), changed_files_content=changed_files_content
    )
    tests_res = run_test_gate(
        root, timeout_sec=test_timeout_sec, runner_cmd=runner_cmd
    )

    block_reasons: list[str] = []
    if not ast_res["passed"]:
        errs = ", ".join(
            f"{e['file']}:{e['lineno']} ({e['msg']})" for e in ast_res["syntax_errors"]
        )
        block_reasons.append(f"Syntax error(s): {errs}")
    if not secrets_res["passed"]:
        files = ", ".join(sorted({f["file"] for f in secrets_res["findings"]}))
        block_reasons.append(
            f"Secret leak detected ({len(secrets_res['findings'])} finding(s) in {files})."
        )
    if not tests_res["passed"]:
        reason = (
            "Test suite timed out."
            if tests_res["timed_out"]
            else f"Test gate failed ({tests_res['runner']}, exit {tests_res['exit_code']})."
        )
        block_reasons.append(reason)

    return {
        "blocked": len(block_reasons) > 0,
        "block_reasons": block_reasons,
        "ast": ast_res,
        "secrets": secrets_res,
        "tests": tests_res,
        "masked_diff": secrets_res["masked_diff"],
    }
