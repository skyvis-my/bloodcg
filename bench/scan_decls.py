"""Independent declaration / local / call-site scanner.

This is the second ground-truth source. It deliberately does NOT use `pkg/syntax`,
bloodcg's own extractor, `blood map` or `blood show`: it masks strings and comments
with a small hand-written state machine, then applies regexes to the masked text and
brace-matches bodies itself.

Because it is an oracle for *name coverage*, it is tuned to be precise rather than
complete: anything it reports as a declaration is one a reasonable reader would
agree is a declaration. Anything it misses simply does not enter the denominator.

Offsets are byte offsets into the file, so they line up with bloodcg symbol rows.
"""

import os
import re
import subprocess

IDENT = r"[A-Za-z_$][A-Za-z0-9_$]*"
# A Blood path segment may be an escaped identifier (`r#test`), which is how a segment that
# collides with a keyword is written.
_BLOOD_SEG = r"(?:r#)?[A-Za-z_][A-Za-z0-9_]*"
BLOOD_IDENT = _BLOOD_SEG + r"(?:\." + _BLOOD_SEG + r")*"

BLOOD_DECL_KW = ("fn", "struct", "trait", "impl", "enum", "type", "const", "let",
                 "service", "layer", "bundle")
BLOOD_CONTAINERS = ("struct", "trait", "impl", "enum")
BLOOD_VALUE_KW = ("const", "let")
# Kinds whose body is a brace-delimited block, so a `;`-terminated one has no body at all.
BLOOD_BLOCK_KW = ("fn", "struct", "trait", "impl", "enum", "service", "layer",
                  "bundle")

CLAUSE_WORDS = ("needs", "fails", "where", "requires", "ensures", "from")

_BLOOD_MODS = ("pub", "priv", "static", "linear", "inline", "const", "open",
               "abstract", "extern", "unsafe", "async")
_BLOOD_ATTR = r"@[A-Za-z_][A-Za-z0-9_]*(?:\([^)\n]*\))?[ \t]*(?:\n[ \t]*)?"

_RE_BLOOD_DECL = re.compile(
    r"(?m)^[ \t]*(?:" + _BLOOD_ATTR + r")*((?:" + "|".join(_BLOOD_MODS) +
    r")[ \t]+)*(" + "|".join(BLOOD_DECL_KW) +
    r")[ \t]+(?:mut[ \t]+)?(" + BLOOD_IDENT + r")")
_RE_BLOOD_NS = re.compile(r"(?m)^[ \t]*namespace[ \t]+(" + BLOOD_IDENT + r")")
_RE_BLOOD_TEST = re.compile(r"(?m)^[ \t]*test[ \t]+")
_RE_BLOOD_PROP = re.compile(r"(?m)^[ \t]*prop[ \t]+")
_RE_BLOOD_FOR = re.compile(r"\bfor[ \t]+(" + IDENT + r")[ \t]+in\b")

_TS_ATTR = r"(?:@[A-Za-z_$][A-Za-z0-9_$.]*(?:\([^)\n]*\))?[ \t]*(?:\n[ \t]*)?)*"
_TS_BOUND = r"(?:^|[;{}\s])"

_RE_TS_FN = re.compile(
    _TS_BOUND + _TS_ATTR + r"((?:export[ \t]+)?(?:default[ \t]+)?(?:async[ \t]+)?)"
    r"function[ \t]*\*?[ \t]*(" + IDENT + r")")
_RE_TS_CLASS = re.compile(
    _TS_BOUND + _TS_ATTR + r"((?:export[ \t]+)?(?:default[ \t]+)?(?:abstract[ \t]+)?)"
    r"class[ \t]+(" + IDENT + r")")
_RE_TS_IFACE = re.compile(
    _TS_BOUND + _TS_ATTR + r"((?:export[ \t]+)?)interface[ \t]+(" + IDENT + r")")
_RE_TS_TYPE = re.compile(
    _TS_BOUND + _TS_ATTR + r"((?:export[ \t]+)?)type[ \t]+(" + IDENT +
    r")[ \t]*(?:<[^=]*>)?[ \t]*=")
_RE_TS_ENUM = re.compile(
    _TS_BOUND + _TS_ATTR + r"((?:export[ \t]+)?(?:const[ \t]+)?)enum[ \t]+(" +
    IDENT + r")")
_RE_TS_VAR = re.compile(
    _TS_BOUND + _TS_ATTR + r"((?:export[ \t]+)?)(?:const|let|var)[ \t]+(" +
    IDENT + r")")
_RE_TS_METHOD = re.compile(
    r"(?m)^[ \t]+" + _TS_ATTR + r"(?:(?:public|private|protected|static|readonly|"
    r"abstract|override|async)[ \t]+)*(" + IDENT +
    r")[ \t]*(?:<[^>()]*>)?[ \t]*\(")
# A namespace body holds declaration-level members, so it does not scope them. The head ends
# on the `=` of an alias or on the body's own `{`, which is how a `declare module "x" { .. }`
# whose specifier the mask blanked still resolves. The name is optional only for that blanked
# specifier: a bare `module =` is a CommonJS assignment, and treating it as a namespace head
# swallowed the enclosing method body and turned its locals into declarations.
_RE_TS_NS = re.compile(
    _TS_BOUND + r"(?:export[ \t]+)?(?:declare[ \t]+)?(?:namespace|module)"
    r"[ \t]+(?:(?:" + IDENT + r")[ \t]*(?:=|\{)|\{)")

_RE_CALL = re.compile(r"(" + IDENT + r")[ \t]*(?:<[^<>()]*>)?[ \t]*\(")
_RE_MEMBER_CALL = re.compile(r"\.(" + IDENT + r")[ \t]*(?:<[^<>()]*>)?[ \t]*\(")

_RE_IDENT_CHARS = set(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_$")

_NOT_CALLEES = frozenset((
    "if", "for", "while", "switch", "catch", "return", "function", "new",
    "typeof", "do", "else", "fn", "struct", "trait", "impl", "enum", "type",
    "const", "let", "var", "class", "interface", "namespace", "test",
    "instanceof", "delete", "void", "await", "yield", "throw", "case",
    "super", "this", "import", "export", "default", "needs", "fails", "where",
))

# Blood-only item keywords. In JS/TS `service`, `layer`, `bundle` and `prop` are ordinary
# identifiers, so a call to `layer(..)` there is a real call site and has to stay in the
# denominator; only Blood turns them into declarations.
_NOT_CALLEES_BLOOD = _NOT_CALLEES | frozenset(
    ("service", "layer", "bundle", "prop"))


def lang_of(path):
    if path.endswith(".blood"):
        return "blood"
    if path.endswith((".ts", ".mts", ".cts", ".tsx")):
        return "ts"
    if path.endswith((".js", ".mjs", ".cjs", ".jsx")):
        return "js"
    return None


# The index's own walk policy: `src/index.blood is_excluded` / `is_skipped_name`.
_WALK_PRUNE_DIRS = frozenset((
    ".git", ".hg", ".svn", "node_modules", "dist", "build", "out", ".next",
    ".turbo", ".cache", "coverage", "vendor", "third_party",
))
_SKIPPED_SUFFIXES = (".d.ts", ".min.js", ".map", ".bundle.js", "-bundle.js")
_LANG_GLOBS = ("*.blood", "*.ts", "*.tsx", "*.mts", "*.cts", "*.js", "*.jsx",
               "*.mjs", "*.cjs")


# ---------------------------------------------------------------------------
# masking
# ---------------------------------------------------------------------------

_REGEX_PREV = set("(,=:[!&|?{};+-*%~^<>\n")

# Blood's literal grammar, mirrored from compiler/syntax/parse/string/scan.blood: `$$` is a
# literal `$`, `${..}` and `$name` interpolate, and a hole holds real code that may open nested
# literals of its own. Masking has to follow it exactly or a hole's braces leak out as code.
_BLOOD_WORD = frozenset(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_")
_BLOOD_NAME_START = frozenset(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ_")


def _blood_word_end(src, i):
    n = len(src)
    while i < n and src[i:i + 1].decode("latin-1") in _BLOOD_WORD:
        i += 1
    return i


def _blood_escaped_ident_end(src, i, floor):
    """Index just past the `r#<ident>` escaped identifier at `i`, or -1."""
    n = len(src)
    if src[i:i + 2] != b"r#" or i + 2 >= n:
        return -1
    if i != floor and src[i - 1:i].decode("latin-1") in _BLOOD_WORD:
        return -1
    c2 = src[i + 2]
    if not ((chr(c2) in _BLOOD_WORD and not 48 <= c2 <= 57) or c2 >= 128):
        return -1
    return _blood_word_end(src, i + 2)


def _blood_raw_string_end(src, i):
    """Index just past the `r".."` / `r#".."#` raw string at `i`, or -1."""
    n = len(src)
    j = i + 1
    hashes = 0
    while j < n and src[j:j + 1] == b"#":
        hashes += 1
        j += 1
    if j >= n or src[j:j + 1] != b'"':
        return -1
    term = b'"' + b"#" * hashes
    k = src.find(term, j + 1)
    return n if k < 0 else k + len(term)


def _blood_char_end(src, i):
    """Index just past the `'..'` character literal at `i`, or -1."""
    n = len(src)
    j = i + 1
    while j < n:
        ch = src[j:j + 1]
        if ch == b"\\":
            j += 2
            continue
        if ch == b"'":
            return j + 1
        if ch == b"\n":
            return -1
        j += 1
    return -1


def _blood_block_string_end(src, i):
    """Index just past the `\"\"\"` block string at `i`, or -1.

    The text starts on the next line and the closer must start a line, so the
    closer is the first line whose first non-blank bytes are three quotes.
    """
    n = len(src)
    if src[i:i + 3] != b'"""':
        return -1
    k = src.find(b"\n", i + 3)
    while k >= 0:
        m = k + 1
        while m < n and src[m:m + 1] in (b" ", b"\t"):
            m += 1
        if src[m:m + 3] == b'"""':
            return m + 3
        k = src.find(b"\n", m)
    return n


def _blood_plain_string_end(src, i):
    """Index just past a `"` literal that carries no interpolation.

    `b"..."` and `c"..."` are scanned by their own lexer functions
    (`bytes_scan_end` / `cstr_scan_end`) and take no `$name` or `${..}` hole, so the
    closer is the first unescaped quote. A byte string's `\\xNN` escape spans four
    bytes, but its two hex digits can never be a quote or a backslash, so skipping
    two bytes is enough to pass it.
    """
    n = len(src)
    j = i + 1
    while j < n:
        ch = src[j:j + 1]
        if ch == b'"':
            return j + 1
        if ch == b"\\":
            j += 2
            continue
        j += 1
    return n


def _blood_literal_end(src, i, floor):
    """Index just past the literal starting at `i`, or -1 when none starts there.

    `floor` is the index at which a preceding word byte cannot exist, which is
    the start of the enclosing hole's code; pass -1 at top level so a prefix is
    only honoured at a real word boundary.
    """
    if i >= len(src):
        return -1
    b = src[i:i + 1]
    at_word = i == floor or src[i - 1:i].decode("latin-1") not in _BLOOD_WORD
    if at_word and b == b"b" and src[i + 1:i + 2] == b'"':
        return _blood_plain_string_end(src, i + 1)
    if at_word and b == b"c" and src[i + 1:i + 2] == b'"':
        return _blood_plain_string_end(src, i + 1)
    if at_word and b == b"r":
        e = _blood_raw_string_end(src, i)
        if e > 0:
            return e
    if b == b'"':
        if src[i:i + 3] == b'"""':
            return _blood_block_string_end(src, i)
        return _blood_string_end(src, i)
    if b == b"'":
        return _blood_char_end(src, i)
    return -1


def _blood_hole_end(src, i):
    """Index of the `}` closing the `${` hole opening at `i`, or -1 when unterminated."""
    n = len(src)
    floor = i + 2
    j = floor
    depth = 0
    while j < n:
        e = _blood_escaped_ident_end(src, j, floor)
        if e > 0:
            j = e
            continue
        lit = _blood_literal_end(src, j, floor)
        if lit > 0:
            j = lit
            continue
        ch = src[j:j + 1]
        if ch == b"{":
            depth += 1
        elif ch == b"}":
            if depth == 0:
                return j
            depth -= 1
        j += 1
    return -1


def _blood_string_end(src, i):
    """Index just past the ordinary Blood `"` string opening at `i`.

    `$$` is a literal `$`, `$name` interpolates a name and `${..}` interpolates
    an expression, so neither a plain scan to the next quote nor a brace count
    finds the closer. An ordinary string may also span physical lines, so a line
    break is not an end; only running out of source is.
    """
    n = len(src)
    j = i + 1
    while j < n:
        ch = src[j:j + 1]
        if ch == b'"':
            return j + 1
        if ch == b"\\":
            j += 2
            continue
        if ch == b"$" and j + 1 < n:
            b1 = src[j + 1:j + 2]
            if b1 == b"$":
                j += 2
                continue
            if b1 == b"{":
                k = _blood_hole_end(src, j)
                if k < 0:
                    return n
                j = k + 1
                continue
            if b1.decode("latin-1") in _BLOOD_NAME_START:
                j = _blood_word_end(src, j + 2)
                continue
        j += 1
    return n


def mask(src, lang=None):
    """Return (masked_bytes, is_code) where non-code bytes become spaces.

    Handles // and /* */ comments, '..' / ".." strings, `..` templates with
    ${...} interpolation (interpolation contents stay code), and JS regex
    literals using the standard "previous significant char" heuristic. For
    Blood it also handles `r"..."` / `r#"..."#` raw strings, triple-quoted
    block strings, and `"${..}"` interpolation whose hole may hold nested
    strings; those contents may hold unbalanced braces.
    """
    n = len(src)
    out = bytearray(src)
    code = bytearray(b"\x01" * n)
    i = 0
    prev_sig = "\n"
    tstack = []          # template nesting: list of "tpl" / "code"
    while i < n:
        c = src[i:i + 1].decode("latin-1")
        if tstack and tstack[-1] == "tpl":
            if c == "\\" and i + 1 < n:
                out[i] = 32
                out[i + 1] = 32
                code[i] = 0
                code[i + 1] = 0
                i += 2
                continue
            if c == "`":
                out[i] = 32
                code[i] = 0
                tstack.pop()
                i += 1
                prev_sig = "`"
                continue
            if c == "$" and i + 1 < n and src[i + 1:i + 2] == b"{":
                out[i] = 32
                out[i + 1] = 32
                code[i] = 0
                code[i + 1] = 0
                # A hole frame counts the braces opened inside it, so the `}` that
                # closes the hole is not mistaken for the `}` of an object literal
                # the hole holds.
                tstack.append(0)
                i += 2
                prev_sig = "{"
                continue
            out[i] = 32
            code[i] = 0
            i += 1
            continue
        # normal code context
        if c == "/" and i + 1 < n and src[i + 1:i + 2] == b"/":
            j = src.find(b"\n", i)
            if j < 0:
                j = n
            for k in range(i, j):
                out[k] = 32
                code[k] = 0
            i = j
            continue
        if c == "/" and i + 1 < n and src[i + 1:i + 2] == b"*":
            j = src.find(b"*/", i + 2)
            j = n if j < 0 else j + 2
            for k in range(i, j):
                if out[k] != 10:
                    out[k] = 32
                code[k] = 0
            i = j
            continue
        if lang == "blood":
            # Blood's own literal grammar: raw, block, ordinary and character literals, with
            # `$$` / `$name` / `${..}` interpolation that a plain quote scan would mis-end.
            lit = _blood_literal_end(src, i, -1)
            if lit > 0:
                for q in range(i, lit):
                    if out[q] != 10:
                        out[q] = 32
                    code[q] = 0
                prev_sig = src[lit - 1:lit].decode("latin-1")
                i = lit
                continue
        if c in ("'", '"'):
            q = c.encode("latin-1")
            j = i + 1
            while j < n:
                if src[j:j + 1] == b"\\":
                    j += 2
                    continue
                if src[j:j + 1] == q:
                    j += 1
                    break
                if src[j:j + 1] == b"\n":
                    break
                j += 1
            for k in range(i, min(j, n)):
                if out[k] != 10:
                    out[k] = 32
                code[k] = 0
            i = min(j, n)
            prev_sig = c
            continue
        if c == "`":
            out[i] = 32
            code[i] = 0
            tstack.append("tpl")
            i += 1
            continue
        if c == "/" and prev_sig in _REGEX_PREV:
            j = i + 1
            ok = False
            while j < n:
                ch = src[j:j + 1]
                if ch == b"\\":
                    j += 2
                    continue
                if ch == b"\n":
                    break
                if ch == b"/":
                    ok = True
                    j += 1
                    break
                if ch == b"[":
                    k = src.find(b"]", j)
                    if k < 0:
                        break
                    j = k + 1
                    continue
                j += 1
            if ok:
                for k in range(i, min(j, n)):
                    if out[k] != 10:
                        out[k] = 32
                    code[k] = 0
                i = min(j, n)
                prev_sig = "/"
                continue
        if tstack and isinstance(tstack[-1], int):
            if c == "{":
                tstack[-1] += 1
                prev_sig = "{"
                i += 1
                continue
            if c == "}":
                if tstack[-1] == 0:
                    out[i] = 32
                    code[i] = 0
                    tstack.pop()
                else:
                    tstack[-1] -= 1
                prev_sig = "}"
                i += 1
                continue
        if not c.isspace():
            prev_sig = c
        i += 1
    return bytes(out), bytes(code)


# ---------------------------------------------------------------------------
# brace matching
# ---------------------------------------------------------------------------

def _skip_group(s, i):
    """s[i] == '{'; return index just past the matching '}' (or len(s))."""
    depth = 0
    n = len(s)
    while i < n:
        ch = s[i]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    return n


def _prev_word(s, i):
    j = i
    while j > 0 and s[j - 1] in " \t":
        j -= 1
    e = j
    while j > 0 and s[j - 1] in _RE_IDENT_CHARS:
        j -= 1
    return s[j:e], j, e


def find_body(s, from_pos, lang):
    """Locate the body brace of a declaration whose name ends at `from_pos`.

    Skips brace groups that belong to a clause (`needs`/`fails`/`where`) or to a
    return-type position (preceded by ':'), and any brace inside parens/brackets.
    Returns (body_start, end) or (None, None).
    """
    n = len(s)
    i = from_pos
    paren = 0
    bracket = 0
    while i < n:
        ch = s[i]
        if ch == "(":
            paren += 1
        elif ch == ")":
            if paren > 0:
                paren -= 1
        elif ch == "[":
            bracket += 1
        elif ch == "]":
            if bracket > 0:
                bracket -= 1
        elif ch == "{" and paren == 0 and bracket == 0:
            word, _ws, _we = _prev_word(s, i)
            j = i
            while j > 0 and s[j - 1] in " \t":
                j -= 1
            prev_ch = s[j - 1] if j > 0 else ""
            if lang == "blood" and word in CLAUSE_WORDS:
                i = _skip_group(s, i)
                continue
            if lang != "blood" and prev_ch == ":":
                i = _skip_group(s, i)
                continue
            return i, _skip_group(s, i)
        elif ch == ";" and paren == 0 and bracket == 0:
            return None, None
        i += 1
    return None, None


def blood_bodyless(s, from_pos, kw):
    """Extent of a Blood declaration that ends at a `;` instead of a body brace.

    A service member signature (`fn query(cap: Cap) -> CapState;`) and an FFI binding
    (`fn getenv(name: str) -> Option<str> = "getenv";`) carry no body block, so for a kind
    that would otherwise carry a brace body the body offset collapses onto the end. A type
    alias keeps its `=` as the start of its initialiser. Returns (body, end) or None when the
    declaration reaches neither a `;` nor a body brace.
    """
    n = len(s)
    i = from_pos
    paren = 0
    bracket = 0
    eq_at = None
    while i < n:
        ch = s[i]
        if ch == "(":
            paren += 1
        elif ch == ")":
            if paren > 0:
                paren -= 1
        elif ch == "[":
            bracket += 1
        elif ch == "]":
            if bracket > 0:
                bracket -= 1
        elif ch == "{" and paren == 0 and bracket == 0:
            return None
        elif ch == "=" and paren == 0 and bracket == 0 and eq_at is None:
            if s[i:i + 2] not in ("==", "=>") and s[i - 1:i] not in (
                    "=", "!", "<", ">", "+", "-", "*", "/", "%", "&", "|", "^"):
                eq_at = i
        elif ch == ";" and paren == 0 and bracket == 0:
            if kw in BLOOD_BLOCK_KW or eq_at is None:
                return i, i
            return eq_at, i
        i += 1
    return None


def line_of(s, off):
    return s.count("\n", 0, off) + 1


def ns_at(ns_marks, off):
    """The namespace a Blood declaration belongs to.

    A file may reopen its namespace any number of times, so a declaration belongs to the
    last `namespace ..` statement at or before it, not to the file's first one.
    """
    cur = None
    for start, name in ns_marks:
        if start > off:
            break
        cur = name
    return cur


# ---------------------------------------------------------------------------
# scanning
# ---------------------------------------------------------------------------

def scan_file(path, rel=None, want_sites=True):
    with open(path, "rb") as fh:
        raw = fh.read()
    lang = lang_of(path)
    if lang is None:
        return None
    masked, _code = mask(raw, lang)
    s = masked.decode("latin-1")
    decls = []
    locals_ = []
    sites = []
    ns = None

    ns_marks = []
    if lang == "blood":
        for m in _RE_BLOOD_NS.finditer(s):
            ns_marks.append((m.start(), m.group(1)))
        if ns_marks:
            ns = ns_marks[0][1]
        for m in _RE_BLOOD_DECL.finditer(s):
            kw, name = m.group(2), m.group(3)
            name_off = m.start(3)
            start = m.start()
            while start < len(s) and s[start] in " \t":
                start += 1
            prefix = s[m.start():m.start(2)]
            if kw in BLOOD_VALUE_KW:
                body, end = None, None
                j = m.end(3)
                # value decl: extends to the end of the statement
                k = s.find("\n", j)
                end = k if k >= 0 else len(s)
            else:
                body, end = find_body(s, m.end(3), lang)
                if body is None:
                    tail = blood_bodyless(s, m.end(3), kw)
                    if tail is None:
                        continue
                    body, end = tail
            decls.append({
                "name": name, "kw": kw, "lang": lang, "file": rel or path,
                "start": start, "name_off": name_off, "body": body, "end": end,
                "line": line_of(s, start),
                "exported": "pub" in prefix.split(),
                "kind": kw,
            })
        for m in _RE_BLOOD_FOR.finditer(s):
            locals_.append({"name": m.group(1), "file": rel or path,
                            "off": m.start(1), "via": "for"})
    else:
        seen = set()

        def add(m, kw, kind, name_group=2):
            name = m.group(name_group)
            name_off = m.start(name_group)
            if (name_off, kw) in seen:
                return
            seen.add((name_off, kw))
            start = m.start()
            while start < len(s) and s[start] in " \t\n":
                start += 1
            if kw in ("const", "let", "var"):
                k = s.find("\n", m.end(name_group))
                end = k if k >= 0 else len(s)
                body = None
            else:
                body, end = find_body(s, m.end(name_group), lang)
                if body is None:
                    return
            decls.append({
                "name": name, "kw": kw, "lang": lang, "file": rel or path,
                "start": start, "name_off": name_off, "body": body, "end": end,
                "line": line_of(s, start),
                "exported": "export" in (m.group(1) or ""),
                "kind": kind,
            })

        for m in _RE_TS_FN.finditer(s):
            add(m, "function", "fn")
        for m in _RE_TS_CLASS.finditer(s):
            add(m, "class", "class")
        for m in _RE_TS_IFACE.finditer(s):
            add(m, "interface", "iface")
        for m in _RE_TS_TYPE.finditer(s):
            add(m, "type", "type")
        for m in _RE_TS_ENUM.finditer(s):
            add(m, "enum", "enum")
        for m in _RE_TS_VAR.finditer(s):
            add(m, "var", "const")

        # class members: only inside a class/interface body
        containers = [d for d in decls if d["kw"] in ("class", "interface")]
        for d in containers:
            inner = s[d["body"] + 1:d["end"] - 1]
            base = d["body"] + 1
            for m in _RE_TS_METHOD.finditer(inner):
                name = m.group(1)
                if name in ("if", "for", "while", "switch", "catch", "return",
                            "function", "new", "typeof", "do", "else"):
                    continue
                abs_off = base + m.start(1)
                if any(abs_off >= x["name_off"] and abs_off < (x["end"] or 0)
                       for x in decls if x is not d):
                    continue
                body, end = find_body(s, base + m.end(1), lang)
                if body is None:
                    continue
                decls.append({
                    "name": name, "kw": "method", "lang": lang,
                    "file": rel or path, "start": abs_off, "name_off": abs_off,
                    "body": body, "end": end, "line": line_of(s, abs_off),
                    "exported": False, "kind": "method", "parent": d["name"],
                })

    # ---- impl/trait/service/layer members are methods -------------------
    if lang == "blood":
        containers = [(d["body"], d["end"]) for d in decls
                      if d["kw"] in ("impl", "trait", "service", "layer")
                      and d["body"] is not None]
        for d in decls:
            if d["kw"] != "fn":
                continue
            if any(bs < d["name_off"] < be for (bs, be) in containers):
                d["kind"] = "method"

    # ---- scope ranges: every brace group that does not hold members -----
    # A brace group scopes its value bindings unless it is the body of a declaration whose own
    # members are declaration-level symbols: a container, a bundle or a namespace. Function
    # bodies, arrow bodies, object literals and plain blocks all scope, which is exactly what the
    # index does, so a block-local `const` is a local on both sides.
    if lang == "blood":
        member_kw = ("struct", "enum", "trait", "impl", "service", "layer",
                     "bundle")
    else:
        member_kw = ("class", "interface", "enum")
    member_bodies = set(d["body"] for d in decls
                        if d["kw"] in member_kw and d["body"] is not None)
    if lang == "blood":
        for kw, rx in (("test", _RE_BLOOD_TEST), ("prop", _RE_BLOOD_PROP)):
            for m in rx.finditer(s):
                b, e = find_body(s, m.end(), lang)
                if b is None:
                    continue
                # `s` has every string blanked to spaces, so the masked `[ \t]+` runs on
                # through the blanked literal and the name has to be read from `raw`.
                kw_off = s.find(kw, m.start(), m.end())
                q = kw_off + len(kw)
                while q < len(raw) and raw[q:q + 1] in (b" ", b"\t"):
                    q += 1
                if kw_off >= 0 and q < len(raw) and raw[q:q + 1] in (b'"', b"'"):
                    # The closing quote is the first one that is not escaped, so a name may
                    # itself contain `\"`. The index stores the name verbatim, escapes and all,
                    # because that is the only form that appears inside the declaration's span.
                    j = q + 1
                    while j < len(raw) and raw[j:j + 1] != raw[q:q + 1]:
                        j += 2 if raw[j:j + 1] == b"\\" else 1
                    if j < len(raw):
                        decls.append({
                            "name": raw[q + 1:j].decode("utf-8", "replace"),
                            "kw": kw, "lang": lang, "file": rel or path,
                            "start": kw_off, "name_off": q, "body": b, "end": e,
                            "line": line_of(s, kw_off), "exported": False,
                            "kind": kw,
                        })
    else:
        for m in _RE_TS_NS.finditer(s):
            if s[m.end() - 1:m.end()] == "{":
                b = m.end() - 1
            else:
                b = find_body(s, m.end(), lang)[0]
            if b is not None:
                member_bodies.add(b)

    scopes = []
    stack = []
    for i, ch in enumerate(s):
        if ch == "{":
            stack.append(i)
        elif ch == "}" and stack:
            b = stack.pop()
            if b not in member_bodies:
                scopes.append((b, i + 1, "<block>"))
    scopes.sort(key=lambda r: r[1] - r[0])

    def scope_of(off):
        for (bs, be, owner) in scopes:
            if bs < off < be:
                return owner
        return None

    # a value binding inside a function scope is a local, not a declaration
    value_kw = BLOOD_VALUE_KW if lang == "blood" else ("const", "let", "var")
    decls = [d for d in decls
             if not (d["kw"] in value_kw and scope_of(d["name_off"]) is not None)]

    # ---- locals: value bindings inside a function scope -----------------
    if lang == "blood":
        pat = r"\b(let|const)[ \t]+(?:mut[ \t]+)?(" + IDENT + r")"
    else:
        pat = r"\b(const|let|var)[ \t]+(" + IDENT + r")"
    for m in re.finditer(pat, s):
        off = m.start(2)
        owner = scope_of(off)
        if owner is None:
            continue
        locals_.append({"name": m.group(2), "file": rel or path, "off": off,
                        "via": m.group(1), "enclosing": owner})

    # ---- call sites ----------------------------------------------------
    if want_sites:
        not_callees = _NOT_CALLEES_BLOOD if lang == "blood" else _NOT_CALLEES
        header_offs = set()
        for d in decls:
            header_offs.update(range(d["name_off"], d["name_off"] + len(d["name"])))
        seen_sites = {}
        for m in _RE_MEMBER_CALL.finditer(s):
            tok = m.start(1)
            if m.group(1) in not_callees or tok in header_offs:
                continue
            seen_sites[tok] = {"file": rel or path, "off": _chain_start(s, tok),
                               "tok_off": tok, "name": m.group(1), "member": True}
        for m in _RE_CALL.finditer(s):
            tok = m.start(1)
            if tok in seen_sites:
                continue
            if m.group(1) in not_callees or tok in header_offs:
                continue
            off = _chain_start(s, tok)
            seen_sites[tok] = {"file": rel or path, "off": off, "tok_off": tok,
                               "name": m.group(1), "member": off != tok}
        sites = [seen_sites[k] for k in sorted(seen_sites)]

    for d in decls:
        d["ns"] = ns_at(ns_marks, d["start"])

    return {"path": rel or path, "lang": lang, "ns": ns, "decls": decls,
            "locals": locals_, "sites": sites, "size": len(raw)}


def _chain_start(s, tok_off):
    """Walk back over a `a.b.c` receiver chain to its first identifier."""
    i = tok_off
    while i > 0:
        j = i
        while j > 0 and s[j - 1] in " \t":
            j -= 1
        if j == 0:
            break
        if s[j - 1] == ".":
            k = j - 1
            while k > 0 and s[k - 1] in " \t":
                k -= 1
            if k > 0 and s[k - 1] == "?":
                k -= 1
            e = k
            while k > 0 and s[k - 1] in _RE_IDENT_CHARS:
                k -= 1
            if k == e:
                break
            i = k
            continue
        break
    return i


def walk_corpus(root, want_sites=True, max_files=None):
    """Enumerate a corpus the way the index's own walk does.

    `pkg/walk` mirrors ripgrep's ignore stack (`GitIgnorePolicy.Always` is `rg --no-require-git`),
    so the file list comes from ripgrep itself: an independent implementation of the same policy
    rather than a second guess at it. The index's own directory and file-name exclusions are
    applied on top, so `file coverage` compares two walkers instead of two different policies.
    """
    cmd = ["rg", "--files"]
    for g in _LANG_GLOBS:
        cmd += ["-g", g]
    for suf in _SKIPPED_SUFFIXES:
        cmd += ["-g", "!" + suf]
    proc = subprocess.run(cmd, cwd=root, capture_output=True, text=True)
    if proc.returncode not in (0, 1):
        raise RuntimeError("rg --files failed under %s: %s"
                           % (root, proc.stderr.strip()))
    rels = []
    for line in proc.stdout.splitlines():
        if not line:
            continue
        if any(p in _WALK_PRUNE_DIRS for p in line.split("/")[:-1]):
            continue
        rels.append(line)
    out = []
    n = 0
    for rel in sorted(rels):
        p = os.path.join(root, rel)
        try:
            r = scan_file(p, rel=rel, want_sites=want_sites)
        except (IOError, OSError, UnicodeDecodeError):
            continue
        if r is None:
            continue
        out.append(r)
        n += 1
        if max_files and n >= max_files:
            return out
    return out
