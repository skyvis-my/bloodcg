"""Synthetic corpus generator for the bloodcg correctness benchmark.

Ground truth is produced *by construction*: every declaration, local binding and
call site is emitted through a builder that records exact byte offsets as the text
is appended. Nothing here consults bloodcg, pkg/syntax or the Blood compiler.

Output:
    <outdir>/<files>          the corpus
    <outdir>/manifest.json    expected symbols / locals / sites / known gaps

All offsets are byte offsets into the exact file bytes, matching bloodcg's
`position_encoding: byte_offset`.

Site offsets: bloodcg records a site's offset at the start of the receiver *chain*
(`chain_start` in src/extract.blood), not at the member identifier. The manifest
records both `off` (chain start, the tool's convention) and `tok_off` (identifier),
and the matcher accepts either.
"""

import json
import os
import shutil

CONTAINER_KINDS = ("class", "iface", "struct", "trait", "impl", "enum",
                   "service", "layer")
FN_KINDS = ("fn", "method")


class Builder(object):
    def __init__(self, rel):
        self.rel = rel
        self.parts = []
        self.n = 0
        self.line = 1
        self.symbols = []
        self.locals = []
        self.sites = []
        self.gaps = []
        self.fn_stack = []
        self.cont_stack = []
        self.ns = None

    def emit(self, s):
        b = s.encode("utf-8")
        start = self.n
        self.parts.append(b)
        self.n += len(b)
        self.line += b.count(b"\n")
        return start

    def text(self):
        return b"".join(self.parts)

    def _record(self, key, name, kind, start, name_off, body, end, line,
                exported, fqn, expect, gap, note, enclosing):
        self.symbols.append({
            "key": key, "name": name, "kind": kind, "file": self.rel,
            "start": start, "name_off": name_off, "body": body, "end": end,
            "line": line, "exported": exported,
            "fqn": fqn if fqn is not None else name,
            "enclosing": enclosing, "expect": expect, "gap": gap, "note": note,
        })

    def decl(self, key, kind, pre, name, post, body=None, exported=False,
             fqn=None, expect=True, gap=None, note=None, container=None):
        """Emit a declaration with a braced body.

        pre   text before the name (modifiers, clauses)
        name  the declared name exactly as written
        post  text between the name and the body's opening brace (may be empty)
        body  callback(builder) emitting the body interior
        """
        eff_kind = kind
        if kind == "fn" and self.cont_stack:
            eff_kind = "method"
        enclosing = self.cont_stack[-1] if self.cont_stack else None
        start = self.n
        line = self.line
        self.emit(pre)
        name_off = self.n
        self.emit(name)
        self.emit(post)
        body_start = self.n
        self.emit("{")
        if container is None:
            container = kind in CONTAINER_KINDS
        if container:
            self.cont_stack.append(key)
        if eff_kind in FN_KINDS:
            self.fn_stack.append(key)
        if body is not None:
            body(self)
        if eff_kind in FN_KINDS:
            self.fn_stack.pop()
        if container:
            self.cont_stack.pop()
        self.emit("}")
        end = self.n
        self._record(key, name, eff_kind, start, name_off, body_start, end, line,
                     exported, fqn, expect, gap, note, enclosing)
        return key

    def value_decl(self, key, kind, pre, name, post, exported=False, fqn=None,
                   expect=True, gap=None, note=None):
        """Emit a body-less declaration (const / let with an initializer)."""
        enclosing = self.cont_stack[-1] if self.cont_stack else None
        start = self.n
        line = self.line
        self.emit(pre)
        name_off = self.n
        self.emit(name)
        self.emit(post)
        end = self.n
        self._record(key, name, kind, start, name_off, None, end, line, exported,
                     fqn, expect, gap, note, enclosing)
        return key

    def sig_decl(self, key, kind, pre, name, post, exported=False, fqn=None,
                 expect=True, gap=None, note=None):
        """Emit a `;`-terminated declaration: a signature with no body.

        A Blood service member and an FFI binding end at a semicolon, so there is no body
        brace and the recorded body offset collapses onto the end.
        """
        eff_kind = kind
        if kind == "fn" and self.cont_stack:
            eff_kind = "method"
        enclosing = self.cont_stack[-1] if self.cont_stack else None
        start = self.n
        line = self.line
        self.emit(pre)
        name_off = self.n
        self.emit(name)
        self.emit(post)
        end = self.n
        self.emit(";")
        self._record(key, name, eff_kind, start, name_off, end, end, line,
                     exported, fqn, expect, gap, note, enclosing)
        return key

    def namespace(self, dotted):
        self.ns = dotted
        self.emit("namespace %s\n" % dotted)

    def local(self, name, pre="let ", post=" = 1", enclosing=None):
        """A function-local binding that must NOT be a first-class symbol."""
        self.emit(pre)
        off = self.n
        self.emit(name)
        self.emit(post)
        self.locals.append({
            "name": name, "file": self.rel, "off": off,
            "enclosing": enclosing if enclosing is not None else (
                self.fn_stack[-1] if self.fn_stack else None),
        })
        return off

    def call(self, callee, pre, text, post, recv=None, verdict="edge", kind="calls",
             gap=None, note=None, tier="resolved"):
        """Record a reference/call site.

        verdict: "edge"     an edge to `callee` is required at this site
                 "no_edge"  no edge may be emitted here
                 "dontcare" excluded from precision/recall (external, dynamic, gap)
        recv    receiver chain text emitted immediately before `text` (member call)
        """
        self.emit(pre)
        if recv:
            off = self.n
            self.emit(recv)
            tok_off = self.n
        else:
            off = self.n
            tok_off = off
        self.emit(text)
        self.emit(post)
        self.sites.append({
            "file": self.rel, "off": off, "tok_off": tok_off, "callee": callee,
            "enclosing": self.fn_stack[-1] if self.fn_stack else None,
            "verdict": verdict, "kind": kind, "gap": gap, "note": note,
            "tier": tier, "member": bool(recv),
        })
        return off

    def gap(self, feature, detail):
        self.gaps.append({"feature": feature, "file": self.rel, "detail": detail})


# ---------------------------------------------------------------------------
# corpus files
# ---------------------------------------------------------------------------

def f_blood_basic(rel):
    b = Builder(rel)
    b.namespace("synth.basic")
    b.emit("\n")
    b.decl("Point", "struct", "pub struct ", "Point", " ",
           lambda s: s.emit("\n    pub x: u32,\n    pub y: u32\n"), exported=True)
    b.emit("\n\n")
    b.decl("Point.get", "fn", "pub fn ", "Point.get", "(self) -> u32 ",
           lambda s: s.emit("\n    return self.x\n"), exported=True,
           fqn="synth.basic.Point.get", note="final name segment is `get`")
    b.emit("\n\n")
    b.decl("Point.set", "fn", "pub fn ", "Point.set", "(self, v: u32) -> u32 ",
           lambda s: s.emit("\n    return v\n"), exported=True,
           fqn="synth.basic.Point.set")
    b.emit("\n\n")
    b.decl("Point.norm", "fn", "pub fn ", "Point.norm", "(self) -> u32 ", lambda s: (
        s.emit("\n    "),
        s.call("helper", "return ", "helper", "(self.x)\n")), exported=True,
        fqn="synth.basic.Point.norm")
    b.emit("\n\n")

    def helper_body(s):
        s.emit("\n    ")
        s.local("tmp", "let ", " = a\n    ")
        s.call("norm2", "return ", "norm2", "(a)\n")
    b.decl("helper", "fn", "pub fn ", "helper", "(a: u32) -> u32 ", helper_body,
           exported=True, fqn="synth.basic.helper")
    b.emit("\n\n")
    b.decl("norm2", "fn", "pub fn ", "norm2", "(a: u32) -> u32 ",
           lambda s: s.emit("\n    return a\n"), exported=True,
           fqn="synth.basic.norm2")
    b.emit("\n\n")

    def clause_body(s):
        s.emit("\n    ")
        s.call("helper", "return ", "helper", "(a)\n")
    b.decl("with_clauses", "fn", "pub fn ", "with_clauses",
           "(a: u32) -> u32 needs { std.sys.Fs } fails { std.sys.IoError } ",
           clause_body, exported=True, fqn="synth.basic.with_clauses",
           note="needs/fails clause braces precede the body brace")
    b.emit("\n\n")
    b.decl("adds numbers", "test", 'test "', "adds numbers", '" ', lambda s: (
        s.emit("\n    "),
        s.local("inner", enclosing="<test>"),
        s.emit("\n    assert inner == 1\n")),
        fqn="synth.basic.adds numbers",
        note="a test block is a named unit of code, so it is indexed like a function")
    b.emit("\n\n")
    b.decl("holds value", "prop", 'prop "', "holds value", '" ', lambda s: (
        s.emit("\n    "),
        s.call("helper", "let v = ", "helper", "(1u32)\n"),
        s.emit("    assert v == 1\n")),
        fqn="synth.basic.holds value",
        note="a property block is a named unit of code, so it is indexed like a function")
    b.emit("\n\n")
    b.decl("is symmetric", "prop", 'prop "', "is symmetric",
           '"(x: i64, y: i64) ', lambda s: s.emit("\n    assert x == y\n"),
           fqn="synth.basic.is symmetric",
           note="a property block may carry a parameter list before its body brace")
    b.emit("\n\n")
    b.decl("contracted", "fn", "pub fn ", "contracted",
           "(a: u32, b: u32) -> u32 requires a <= b ensures { r => r >= a } ",
           lambda s: s.emit("\n    return a\n"), exported=True,
           fqn="synth.basic.contracted",
           note="a requires clause is a bare expression whose `<=` is not a generic list")
    b.emit("\n\n")
    b.decl("borrowed", "fn", "pub fn ", "borrowed",
           "(s: [u32]) -> Option<view u32> from { s } ",
           lambda s: s.emit("\n    return .Some(s[0])\n"), exported=True,
           fqn="synth.basic.borrowed",
           note="a `from` clause opens a brace group that is not the declaration body")
    b.emit("\n\n")
    b.decl("Svc", "service", "pub service ", "Svc", " default Svc.Live ", lambda s: (
        s.emit("\n    "),
        s.sig_decl("Svc.query", "fn", "fn ", "query", "(cap: u64) -> bool"),
        s.emit("\n    "),
        s.sig_decl("Svc.stats", "fn", "fn ", "stats", "() -> (u64, bool)"),
        s.emit("\n"),
    ), exported=True, fqn="synth.basic.Svc",
        note="a service declares signatures; its members end at `;` and have no body")
    b.emit("\n\n")
    b.decl("Svc.Live", "layer", "pub layer ", "Svc.Live",
           ": Svc needs { std.sys.Fs } ", lambda s: (
        s.emit("\n    "),
        s.decl("Live.query", "fn", "fn ", "query", "(cap: u64) -> bool ", lambda t: (
            t.emit("\n        "),
            t.call("helper", "return ", "helper", "(cap)"),
            t.emit("\n    "),
        ), fqn="synth.basic.Svc.Live.query"),
        s.emit("\n"),
    ), exported=True, fqn="synth.basic.Svc.Live",
        note="a layer supplies the bodies for a service's signatures")
    b.emit("\n\n")
    b.decl("Host", "service", "pub extern service ", "Host", " ", lambda s: (
        s.emit("\n    "),
        s.sig_decl("Host.getenv", "fn", "fn ", "getenv",
                   '(name: str) -> u64 = "getenv"'),
        s.emit("\n"),
    ), exported=True, fqn="synth.basic.Host",
        note="an extern service binds its members to foreign symbols")
    b.emit("\n\n")
    b.decl("All", "bundle", "pub bundle ", "All", " = ",
           lambda s: s.emit("\n    Svc.Live\n"), exported=True,
           fqn="synth.basic.All",
           note="a bundle names a set of layers and is not a container")
    b.emit("\n")
    return b


def f_blood_qualified(rel):
    b = Builder(rel)
    b.namespace("synth.qual")
    b.emit("\n")
    b.decl("Widget.build", "fn", "pub fn ", "Widget.build", "(a: u32) -> u32 ",
           lambda s: s.emit("\n    return a\n"), exported=True,
           fqn="synth.qual.Widget.build",
           note="declared as Type.member; FQN adds the enclosing namespace")
    b.emit("\n\n")
    b.decl("Widget.get", "fn", "pub fn ", "Widget.get", "(self) -> u32 ",
           lambda s: s.emit("\n    return 1\n"), exported=True,
           fqn="synth.qual.Widget.get", note="final name segment is `get`")
    b.emit("\n\n")
    b.decl("Widget.set", "fn", "pub fn ", "Widget.set", "(self) -> u32 ",
           lambda s: s.emit("\n    return 2\n"), exported=True,
           fqn="synth.qual.Widget.set")
    b.emit("\n\n")
    b.decl("synth.qual.Widget.build2", "fn", "pub fn ", "synth.qual.Widget.build2",
           "(a: u32) -> u32 ", lambda s: s.emit("\n    return a\n"), exported=True,
           fqn="synth.qual.Widget.build2",
           note="package prefix written into the declaration itself")
    b.emit("\n\n")
    b.decl("Widget.teardown", "fn", "pub fn ", "Widget.teardown", "(self) -> u32 ",
           lambda s: s.emit("\n    return 3\n"), exported=True,
           fqn="synth.qual.Widget.teardown")
    return b


def f_blood_ns_a(rel):
    b = Builder(rel)
    b.namespace("synth.shared")
    b.emit("\n")
    b.decl("shared_helper", "fn", "pub fn ", "shared_helper", "(a: u32) -> u32 ",
           lambda s: s.emit("\n    return a\n"), exported=True,
           fqn="synth.shared.shared_helper")
    b.emit("\n\n")
    b.decl("shared_other", "fn", "pub fn ", "shared_other", "(a: u32) -> u32 ",
           lambda s: s.emit("\n    return a + 1\n"), exported=True,
           fqn="synth.shared.shared_other")
    return b


def f_blood_ns_b(rel):
    b = Builder(rel)
    b.namespace("synth.shared")
    b.emit("\n")
    b.decl("shared_caller", "fn", "pub fn ", "shared_caller", "() -> u32 ", lambda s: (
        s.emit("\n    "),
        s.call("shared_helper", "return ", "shared_helper", "(1)\n")), exported=True,
        fqn="synth.shared.shared_caller",
        note="bare cross-file call resolved via the declared namespace")
    b.emit("\n\n")
    b.decl("shared_caller2", "fn", "pub fn ", "shared_caller2", "() -> u32 ",
           lambda s: (
               s.emit("\n    "),
               s.call("shared_other", "return ", "shared_other", "(2)\n")),
           exported=True, fqn="synth.shared.shared_caller2")
    return b


def f_blood_collide_a(rel):
    b = Builder(rel)
    b.namespace("pkg.alpha")
    b.emit("\n")
    b.decl("alpha.Foo.bar", "fn", "pub fn ", "Foo.bar", "(x: u32) -> u32 ",
           lambda s: s.emit("\n    return x\n"), exported=True,
           fqn="pkg.alpha.Foo.bar", note="collides with pkg.beta.Foo.bar")
    b.emit("\n\n")
    b.decl("alpha.Foo.get", "fn", "pub fn ", "Foo.get", "(x: u32) -> u32 ",
           lambda s: s.emit("\n    return x\n"), exported=True,
           fqn="pkg.alpha.Foo.get")
    b.emit("\n\n")
    b.decl("alpha.Foo.keep", "fn", "pub fn ", "Foo.keep", "(x: u32) -> u32 ",
           lambda s: s.emit("\n    return x\n"), exported=True,
           fqn="pkg.alpha.Foo.keep")
    return b


def f_blood_collide_b(rel):
    b = Builder(rel)
    b.namespace("pkg.beta")
    b.emit("\n")
    b.decl("beta.Foo.bar", "fn", "pub fn ", "Foo.bar", "(x: u32) -> u32 ",
           lambda s: s.emit("\n    return x + 1\n"), exported=True,
           fqn="pkg.beta.Foo.bar", note="collides with pkg.alpha.Foo.bar")
    b.emit("\n\n")
    b.decl("beta.Foo.get", "fn", "pub fn ", "Foo.get", "(x: u32) -> u32 ",
           lambda s: s.emit("\n    return x + 1\n"), exported=True,
           fqn="pkg.beta.Foo.get")
    b.emit("\n\n")
    b.decl("beta.Foo.keep", "fn", "pub fn ", "Foo.keep", "(x: u32) -> u32 ",
           lambda s: s.emit("\n    return x + 1\n"), exported=True,
           fqn="pkg.beta.Foo.keep")
    return b


def f_blood_locals(rel):
    b = Builder(rel)
    b.namespace("synth.locals")
    b.emit("\n")

    def many_locals(s):
        s.emit("\n")
        for nm in ("la", "lb", "lc", "ld"):
            s.emit("    ")
            s.local(nm, "let ", " = 1\n")
        s.emit("    ")
        s.local("le", "let mut ", " = 2\n")
        s.emit("    ")
        s.call("leaf", "return ", "leaf", "(la)\n")
    b.decl("many_locals", "fn", "pub fn ", "many_locals", "() -> u32 ", many_locals,
           exported=True, fqn="synth.locals.many_locals")
    b.emit("\n\n")
    b.decl("leaf", "fn", "pub fn ", "leaf", "(a: u32) -> u32 ",
           lambda s: s.emit("\n    return a\n"), exported=True,
           fqn="synth.locals.leaf")
    b.emit("\n\n")

    def nested(s):
        s.emit("\n    ")
        s.local("outer_local", "let ", " = 1\n    ")
        s.decl("inner", "fn", "fn ", "inner", "(a: u32) -> u32 ", lambda t: (
            t.emit("\n        "),
            t.local("inner_local", "let ", " = a\n        "),
            t.call("leaf", "return ", "leaf", "(inner_local)\n")),
            fqn="synth.locals.inner")
        s.emit("\n    ")
        s.call("inner", "return ", "inner", "(outer_local)\n")
    b.decl("nested", "fn", "pub fn ", "nested", "() -> u32 ", nested, exported=True,
           fqn="synth.locals.nested")
    return b


def f_blood_impl(rel):
    b = Builder(rel)
    b.namespace("synth.impl")
    b.emit("\n")
    b.decl("Counter", "struct", "pub struct ", "Counter", " ",
           lambda s: s.emit("\n    pub n: u32\n"), exported=True)
    b.emit("\n\n")

    def impl_body(s):
        s.emit("\n    ")
        s.decl("Counter.get", "fn", "fn ", "get", "(self) -> u32 ", lambda t: t.emit(
            "\n        return self.n\n"), fqn="synth.impl.Counter.get")
        s.emit("\n    ")
        s.decl("Counter.bump", "fn", "fn ", "bump", "(self) -> u32 ", lambda t: (
            t.emit("\n        "),
            t.call("Counter.get", "return ", "get", "(self)\n")),
            fqn="synth.impl.Counter.bump")
        s.emit("\n")
    b.decl("CounterImpl", "impl", "impl ", "Counter", " ", impl_body,
           fqn="synth.impl.Counter")
    b.emit("\n\n")
    b.decl("UseCounter", "fn", "pub fn ", "UseCounter", "(c: Counter) -> u32 ",
           lambda s: (
               s.emit("\n    "),
               s.call("Counter.bump", "return ", "bump", "(c)\n")), exported=True,
           fqn="synth.impl.UseCounter",
           note="bare call to an impl method; callee simple name is `bump`")
    return b


def f_ts_params(rel):
    b = Builder(rel)
    b.decl("destructure", "fn", "export function ", "destructure",
           "({ a, b }: { a: number, b: number }): number ",
           lambda s: s.emit("\n  return a + b\n"), exported=True,
           note="destructured params contain braces inside the parens")
    b.emit("\n\n")
    b.decl("objret", "fn", "export function ", "objret", "(): { x: number } ",
           lambda s: s.emit("\n  return { x: 1 }\n"), exported=True,
           note="object return type brace precedes the body brace")
    b.emit("\n\n")
    b.decl("tail", "fn", "export function ", "tail", "(n: number): number ",
           lambda s: s.emit("\n  return n\n"), exported=True)
    b.emit("\n\n")
    b.decl("defbrace", "fn", "export function ", "defbrace", "(cb = () => {}) ",
           lambda s: (
               s.emit("\n  "),
               s.call("tail", "return ", "tail", "(1)\n")), exported=True,
           note="default param contains a brace pair")
    b.emit("\n\n")
    b.decl("generic", "fn", "export function ", "generic", "<T>(x: T): T ",
           lambda s: s.emit("\n  return x\n"), exported=True)
    b.emit("\n\n")
    b.decl("gencaller", "fn", "export function ", "gencaller", "(): number ",
           lambda s: (
               s.emit("\n  "),
               s.call("generic", "return ", "generic", "<number>(1)\n",
                      note="generic call site f<T>(x)")), exported=True)
    return b


def f_ts_template(rel):
    b = Builder(rel)
    b.decl("tpl_helper", "fn", "export function ", "tpl_helper",
           "(n: number): number ", lambda s: s.emit("\n  return n\n"), exported=True)
    b.emit("\n\n")
    b.decl("tpl_other", "fn", "export function ", "tpl_other", "(n: number): number ",
           lambda s: s.emit("\n  return n + 1\n"), exported=True)
    b.emit("\n\n")

    def tpl(s):
        s.emit("\n  return `v=${")
        s.call("tpl_helper", "", "tpl_helper", "(n)")
        s.emit("} w=${")
        s.call("tpl_other", "", "tpl_other", "(n)")
        s.emit("}`\n")
    b.decl("tpl", "fn", "export function ", "tpl", "(n: number): string ", tpl,
           exported=True, note="calls inside template interpolations")
    b.emit("\n\n")
    b.decl("TplClass", "class", "export class ", "TplClass", " ", lambda s: (
        s.emit("\n  "),
        s.decl("TplClass.m", "fn", "", "m", "(n: number): number ", lambda t: (
            t.emit("\n    "),
            t.call("tpl_helper", "return ", "tpl_helper", "(n)\n"))),
        s.emit("\n")), exported=True)
    return b


def f_ts_lib(rel):
    b = Builder(rel)
    b.decl("libfn", "fn", "export function ", "libfn", "(): number ",
           lambda s: s.emit("\n  return 1\n"), exported=True)
    b.emit("\n\n")
    b.value_decl("LIBCONST", "const", "export const ", "LIBCONST", " = 2",
                 exported=True)
    b.emit("\n\n")
    b.decl("LibClass", "class", "export class ", "LibClass", " ", lambda s: (
        s.emit("\n  "),
        s.decl("LibClass.method", "fn", "", "method", "(): number ", lambda t: t.emit(
            "\n    return 3\n")),
        s.emit("\n")), exported=True)
    return b


def f_ts_imports(rel):
    b = Builder(rel)
    b.emit('import { libfn, LIBCONST } from "./f_ts_lib";\n')
    b.emit('export { libfn } from "./f_ts_lib";\n\n')
    b.decl("useImport", "fn", "export function ", "useImport", "(): number ",
           lambda s: (
               s.emit("\n  "),
               s.call("libfn", "return ", "libfn", "() + LIBCONST\n",
                      note="call through an import binding")), exported=True)
    b.emit("\n\n")
    b.decl("localfn", "fn", "export function ", "localfn", "(): number ",
           lambda s: s.emit("\n  return 4\n"), exported=True)
    return b


def f_ts_dynamic(rel):
    b = Builder(rel)
    b.decl("dyn_target", "fn", "export function ", "dyn_target",
           "(n: number): number ", lambda s: s.emit("\n  return n\n"), exported=True)
    b.emit("\n\n")
    b.decl("dyn_eval", "fn", "export function ", "dyn_eval",
           "(src: string): unknown ", lambda s: (
               s.emit("\n  return "),
               s.call(None, "", "eval", "(src)", verdict="dontcare", tier="dynamic",
                      note="eval: no static target")), exported=True)
    b.emit("\n\n")
    b.decl("dyn_proxy", "fn", "export function ", "dyn_proxy", "(): object ",
           lambda s: (
               s.emit("\n  return "),
               s.call(None, "new ", "Proxy", "({}, {})", verdict="dontcare",
                      tier="dynamic", note="Proxy: dynamic")), exported=True)
    b.emit("\n\n")
    b.decl("dyn_computed", "fn", "export function ", "dyn_computed",
           "(o: any, k: string): any ", lambda s: (
               s.emit("\n  return "),
               s.call(None, "o[", "k", "]()", verdict="dontcare", tier="dynamic",
                      note="computed member call obj[k]()")), exported=True)
    b.emit("\n\n")

    def dyn_cab(s):
        s.emit("\n  ")
        s.call(None, "", "call", "(null)", recv="f.", verdict="dontcare",
               tier="dynamic", note=".call/.apply/.bind")
        s.emit("\n  ")
        s.call(None, "", "apply", "(null)", recv="f.", verdict="dontcare",
               tier="dynamic")
        s.emit("\n  ")
        s.call(None, "", "bind", "(null)()", recv="f.", verdict="dontcare",
               tier="dynamic")
        s.emit("\n  return ")
        s.call("dyn_target", "", "dyn_target", "(1)\n")
    b.decl("dyn_cab", "fn", "export function ", "dyn_cab", "(f: any): any ", dyn_cab,
           exported=True)
    b.emit("\n\n")
    b.decl("dyn_plain", "fn", "export function ", "dyn_plain",
           "(n: number): number ", lambda s: s.emit("\n  return n\n"), exported=True)
    return b


def f_tsx_jsx(rel):
    b = Builder(rel)
    b.decl("jsx_helper", "fn", "export function ", "jsx_helper",
           "(n: number): number ", lambda s: s.emit("\n  return n\n"), exported=True)
    b.emit("\n\n")
    b.decl("JsxComp", "fn", "export function ", "JsxComp", "(): JSX.Element ",
           lambda s: (
               s.emit("\n  return <div onClick={() => "),
               s.call("jsx_helper", "", "jsx_helper", "(1)} />\n", verdict="dontcare",
                      gap="jsx", note="call inside a JSX attribute")), exported=True)
    b.emit("\n\n")
    b.decl("jsx_plain", "fn", "export function ", "jsx_plain",
           "(n: number): number ", lambda s: s.emit("\n  return n\n"), exported=True)
    b.gap("jsx", "JSX elements and calls inside JSX attributes are a known gap")
    return b


def f_ts_decorators(rel):
    b = Builder(rel)
    b.decl("dec", "fn", "export function ", "dec", "(t: any): any ",
           lambda s: s.emit("\n  return t\n"), exported=True)
    b.emit("\n\n")
    b.call("dec", "@", "dec", "()\n")
    b.decl("Decorated", "class", "export class ", "Decorated", " ", lambda s: (
        s.emit("\n  "),
        s.call("dec", "@", "dec", "()\n  "),
        s.decl("Decorated.method", "fn", "", "method", "(): number ",
               lambda t: t.emit("\n    return 1\n")),
        s.emit("\n")), exported=True)
    b.emit("\n\n")
    b.decl("dec_plain", "fn", "export function ", "dec_plain",
           "(n: number): number ", lambda s: s.emit("\n  return n\n"), exported=True)
    return b


def f_js_basic(rel):
    b = Builder(rel)
    b.decl("jsfn", "fn", "export function ", "jsfn", "(a) ", lambda s: (
        s.emit("\n  "),
        s.local("loc", "let ", " = a\n  "),
        s.call("jsfn2", "return ", "jsfn2", "(loc)\n")), exported=True)
    b.emit("\n\n")
    b.decl("jsfn2", "fn", "export function ", "jsfn2", "(a) ",
           lambda s: s.emit("\n  return a\n"), exported=True)
    b.emit("\n\n")
    b.decl("JsClass", "class", "export class ", "JsClass", " ", lambda s: (
        s.emit("\n  "),
        s.decl("JsClass.m", "fn", "", "m", "(a) ", lambda t: (
            t.emit("\n    "),
            t.call("jsfn2", "return ", "jsfn2", "(a)\n"))),
        s.emit("\n  "),
        s.decl("JsClass.n", "fn", "", "n", "() ", lambda t: t.emit("\n    return 1\n")),
        s.emit("\n")), exported=True)
    b.emit("\n\n")
    b.value_decl("JS_ARROW", "const", "export const ", "JS_ARROW", " = (a) => a + 1",
                 exported=True, note="arrow function bound to a const")
    b.emit("\n\n")
    b.value_decl("JS_TOP", "const", "export const ", "JS_TOP", " = 7", exported=True)
    return b


def f_js_member(rel):
    b = Builder(rel)
    b.decl("mem_target", "fn", "export function ", "mem_target", "(a) ",
           lambda s: s.emit("\n  return a\n"), exported=True)
    b.emit("\n\n")
    b.decl("mem_other", "fn", "export function ", "mem_other", "(a) ",
           lambda s: s.emit("\n  return a + 1\n"), exported=True)
    b.emit("\n\n")

    def caller(s):
        s.emit("\n  ")
        s.call("mem_target", "", "mem_target", "(1)\n", recv="obj.",
               verdict="no_edge",
               note="untyped member call: the receiver type is unknown, so the design "
                    "abstains instead of name-matching a primary CALLS edge")
        s.emit("  ")
        s.call("mem_other", "", "mem_other", "(2)\n", recv="obj.sub.",
               verdict="no_edge",
               note="chained member call: same abstain, two receiver hops away")
        s.emit("  ")
        s.call("mem_target", "return ", "mem_target", "(3)\n",
               note="bare call for contrast")
    b.decl("mem_caller", "fn", "export function ", "mem_caller", "(obj) ", caller,
           exported=True)
    b.gap("js-member-abstain",
          "an untyped `obj.m()` in JS/TS is not promoted to a CALLS edge; the "
          "receiver type is unknown and a name match would be a false edge")
    return b


CORPUS = [
    ("f_blood_basic.blood", f_blood_basic),
    ("f_blood_qualified.blood", f_blood_qualified),
    ("f_blood_ns_a.blood", f_blood_ns_a),
    ("f_blood_ns_b.blood", f_blood_ns_b),
    ("f_blood_collide_a.blood", f_blood_collide_a),
    ("f_blood_collide_b.blood", f_blood_collide_b),
    ("f_blood_locals.blood", f_blood_locals),
    ("f_blood_impl.blood", f_blood_impl),
    ("f_ts_params.ts", f_ts_params),
    ("f_ts_template.ts", f_ts_template),
    ("f_ts_lib.ts", f_ts_lib),
    ("f_ts_imports.ts", f_ts_imports),
    ("f_ts_dynamic.ts", f_ts_dynamic),
    ("f_tsx_jsx.tsx", f_tsx_jsx),
    ("f_ts_decorators.ts", f_ts_decorators),
    ("f_js_basic.js", f_js_basic),
    ("f_js_member.js", f_js_member),
]


def generate(outdir):
    if os.path.isdir(outdir):
        shutil.rmtree(outdir)
    os.makedirs(outdir)
    files = []
    symbols = []
    locals_ = []
    sites = []
    gaps = []
    for rel, fn in CORPUS:
        b = fn(rel)
        data = b.text() + b"\n"
        with open(os.path.join(outdir, rel), "wb") as fh:
            fh.write(data)
        files.append({"path": rel, "size": len(data), "ns": b.ns,
                      "lines": data.count(b"\n") + 1})
        symbols.extend(b.symbols)
        locals_.extend(b.locals)
        sites.extend(b.sites)
        gaps.extend(b.gaps)
    manifest = {
        "note": "ground truth by construction; offsets are byte offsets into the "
                "exact file bytes",
        "files": files,
        "symbols": symbols,
        "locals": locals_,
        "sites": sites,
        "gaps": gaps,
    }
    with open(os.path.join(outdir, "manifest.json"), "w") as fh:
        json.dump(manifest, fh, indent=1, sort_keys=True)
    return manifest


if __name__ == "__main__":
    import sys
    out = sys.argv[1] if len(sys.argv) > 1 else "corpus"
    m = generate(out)
    print("files=%d symbols=%d locals=%d sites=%d gaps=%d" % (
        len(m["files"]), len(m["symbols"]), len(m["locals"]), len(m["sites"]),
        len(m["gaps"])))
