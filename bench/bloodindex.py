"""Reader for the bloodcg on-disk index (`.bloodcg/index.bin`).

Layout derived from src/model.blood (constants), src/build.blood (writer, section
offsets and row serialisation) and src/store.blood (reader, field accessors).

Image = 240-byte header + flat sections + 32-byte BLAKE3 footer. The header holds
no wall-clock value, so an unchanged tree rebuilds to byte-identical output.

Header (little-endian):
    0  u32 magic          8  u32 n_files       16 u32 n_names      24 u32 n_sites
    4  u32 version       12  u32 n_syms        20 u32 n_snames     28 u32 n_edges
   32  u64 image_len
   40  u64 off_files     48  u64 off_paths     56  u64 off_names    64  u64 off_name_off
   72  u64 off_name_hash 80  u64 off_snames    88  u64 off_sname_off
   96  u64 off_sname_hash 104 u64 off_syms    112 u64 off_sym_sname
  120  u64 off_file_symoff 128 u64 off_sbn_off 136 u64 off_sbn_sym
  144  u64 off_fwd_off   152 u64 off_fwd_tgt  160 u64 off_fwd_site 168 u64 off_fwd_meta
  176  u64 off_rev_off   184 u64 off_rev_tgt  192 u64 off_rev_site 200 u64 off_rev_meta
  208  u64 off_sites     216 u64 off_site_off 224 u64 off_site_idx
  232  u64 seal                              (BLAKE3-128 over bytes [0,232))

Rows:
  file  40B: path_off u32, path_len u32, size u64, hash[16], dyn_mask u32,
             lang u8, flags u8, pad u16          (path_off is an absolute image offset)
  sym   32B: file u32, name u32, parent u32, start u32, body u32, end u32, line u32,
             kind u8, flags u8, pad u16          (parent is a *node id*, not a sym id)
  site  12B: file u32, off u32, meta u32

Node ids: 0..n_files-1 are file nodes, n_files..n_files+n_syms-1 are symbol nodes.
"""

import array
import mmap
import os
import struct
import sys

MAGIC = 1112491330
VERSION = 3
NONE = 0xFFFFFFFF
HEADER_BYTES = 240
FOOTER_BYTES = 32
FILE_ROW_BYTES = 40
SYM_ROW_BYTES = 32
SITE_ROW_BYTES = 12

KIND = {0: "fn", 1: "method", 2: "class", 3: "iface", 4: "type", 5: "enum",
        6: "const", 7: "let", 8: "struct", 9: "trait", 10: "impl", 11: "test",
        12: "prop", 13: "service", 14: "layer", 15: "bundle"}
EDGE_KIND = {0: "calls", 1: "value_ref", 2: "type_ref", 3: "import_binding", 4: "reexport"}
TIER = {0: "resolved", 1: "name-matched", 2: "possible", 3: "dynamic", 4: "ambiguous"}
VIA = {0: "none", 1: "same-file-unique", 2: "import-resolved", 3: "fqn-exact",
       4: "namespace-fqn", 5: "member-abstain", 6: "name-only", 7: "dynamic-feature",
       8: "external", 9: "declared-namespace"}
LANG = {0: "js", 1: "ts", 2: "blood", 255: "?"}

SF_EXPORTED = 1
SF_ASYNC = 2
SF_STATIC = 4
SF_GENERATED = 8

FF_GENERATED = 1
FF_BOM = 2
FF_LEAKED_STATE = 4

DYN_EVAL = 1
DYN_NEW_FUNCTION = 2
DYN_PROXY = 4
DYN_COMPUTED_MEMBER = 8
DYN_CALL_APPLY_BIND = 16
DYN_REFLECT_APPLY = 32
DYN_PROTOTYPE = 64


def fnv32(s):
    """FNV-1a 32-bit, matching bloodcg.index.fnv."""
    h = 2166136261
    for b in s.encode("utf-8", "surrogateescape"):
        h = ((h ^ b) * 16777619) & 0xFFFFFFFF
    return h


def _u32_array(buf, off, count):
    a = array.array("I")
    a.frombytes(buf[off:off + count * 4])
    if sys.byteorder != "little":
        a.byteswap()
    return a


def _u8_array(buf, off, count):
    return bytearray(buf[off:off + count])


def _width(maximum):
    if maximum <= 0xFFFF:
        return 2
    if maximum <= 0xFFFFFF:
        return 3
    return 4


def _index_array(buffer, offset, count, width):
    if width == 4:
        return _u32_array(buffer, offset, count)
    octets = buffer[offset:offset + count * width]
    if width == 2:
        values = array.array('H', octets)
        if sys.byteorder != 'little':
            values.byteswap()
        return values
    return array.array('I', (a | b << 8 | c << 16 for a,b,c in zip(octets[::3], octets[1::3], octets[2::3])))


class Index(object):
    """Parsed bloodcg index. Parallel arrays, no per-row Python objects."""

    def __init__(self, path):
        self.path = path
        self._fh = open(path, "rb")
        self._mm = mmap.mmap(self._fh.fileno(), 0, access=mmap.ACCESS_READ)
        m = self._mm
        self.len = len(m)
        if self.len < HEADER_BYTES + FOOTER_BYTES:
            raise ValueError("index too small: %d bytes" % self.len)
        (magic, version, self.n_files, self.n_syms, self.n_names, self.n_snames,
         self.n_sites, self.n_edges) = struct.unpack_from("<8I", m, 0)
        if magic != MAGIC:
            raise ValueError("bad magic %d" % magic)
        if version not in (2, VERSION):
            raise ValueError("unsupported version %d" % version)
        (self.image_len,) = struct.unpack_from("<Q", m, 32)
        if self.image_len != self.len:
            raise ValueError("image_len %d != file length %d" % (self.image_len, self.len))
        offs = struct.unpack_from("<24Q", m, 40)
        (self.off_files, self.off_paths, self.off_names, self.off_name_off,
         self.off_name_hash, self.off_snames, self.off_sname_off, self.off_sname_hash,
         self.off_syms, self.off_sym_sname, self.off_file_symoff, self.off_sbn_off,
         self.off_sbn_sym, self.off_fwd_off, self.off_fwd_tgt, self.off_fwd_site,
         self.off_fwd_meta, self.off_rev_off, self.off_rev_tgt, self.off_rev_site,
         self.off_rev_meta, self.off_sites, self.off_site_off, self.off_site_idx) = offs
        self.n_nodes = self.n_files + self.n_syms
        self.version = version
        self.edge_width = _width(self.n_edges) if version == 3 else 4
        self.node_width = _width(self.n_nodes) if version == 3 else 4
        self.site_width = _width(self.n_sites) if version == 3 else 4
        self.file_width = _width(self.n_files) if version == 3 else 4
        self.meta_width = 3 if version == 3 else 4
        self.site_row_bytes = self.file_width + 4 + self.meta_width
        self.edge_meta_bytes = 0 if version == 3 else self.n_edges
        self._check_sections()

        self.file_path_off = array.array("I")
        self.file_path_len = array.array("I")
        self.file_size = array.array("Q")
        self.file_dyn = array.array("I")
        self.file_lang = bytearray()
        self.file_flags = bytearray()
        for i in range(self.n_files):
            b = self.off_files + i * FILE_ROW_BYTES
            (po, pl, size) = struct.unpack_from("<IIQ", m, b)
            self.file_path_off.append(po)
            self.file_path_len.append(pl)
            self.file_size.append(size)
            self.file_dyn.append(struct.unpack_from("<I", m, b + 32)[0])
            self.file_lang.append(m[b + 36])
            self.file_flags.append(m[b + 37])

        self.name_off = _u32_array(m, self.off_name_off, self.n_names + 1)
        self.name_hash = _u32_array(m, self.off_name_hash, self.n_names)
        self.sname_off = _u32_array(m, self.off_sname_off, self.n_snames + 1)
        self.sname_hash = _u32_array(m, self.off_sname_hash, self.n_snames)

        self.sym_file = array.array("I")
        self.sym_name = array.array("I")
        self.sym_parent = array.array("I")
        self.sym_start = array.array("I")
        self.sym_body = array.array("I")
        self.sym_end = array.array("I")
        self.sym_line = array.array("I")
        self.sym_kind = bytearray()
        self.sym_flags = bytearray()
        for (f, n, p, s, b, e, ln, k, fl) in struct.iter_unpack(
                "<7I2B2x", m[self.off_syms:self.off_syms + self.n_syms * SYM_ROW_BYTES]):
            self.sym_file.append(f)
            self.sym_name.append(n)
            self.sym_parent.append(p)
            self.sym_start.append(s)
            self.sym_body.append(b)
            self.sym_end.append(e)
            self.sym_line.append(ln)
            self.sym_kind.append(k)
            self.sym_flags.append(fl)

        self.sym_sname = _u32_array(m, self.off_sym_sname, self.n_syms)
        self.file_symoff = _u32_array(m, self.off_file_symoff, self.n_files + 1)
        self.sbn_off = _u32_array(m, self.off_sbn_off, self.n_snames + 1)
        self.sbn_sym = _u32_array(m, self.off_sbn_sym, self.n_syms)

        self.fwd_off = _index_array(m, self.off_fwd_off, self.n_nodes + 1, self.edge_width)
        self.fwd_tgt = _index_array(m, self.off_fwd_tgt, self.n_edges, self.node_width)
        self.fwd_site = _index_array(m, self.off_fwd_site, self.n_edges, self.site_width)
        self.rev_off = _index_array(m, self.off_rev_off, self.n_nodes + 1, self.edge_width)
        self.rev_tgt = _index_array(m, self.off_rev_tgt, self.n_edges, self.node_width)
        self.rev_site = _index_array(m, self.off_rev_site, self.n_edges, self.site_width)

        self.site_file = array.array("I")
        self.site_off = array.array("I")
        self.site_meta = array.array("I")
        if version == 2:
            for (f, o, mt) in struct.iter_unpack(
                    "<3I", m[self.off_sites:self.off_sites + self.n_sites * self.site_row_bytes]):
                self.site_file.append(f)
                self.site_off.append(o)
                self.site_meta.append(mt)
            self.fwd_meta = _u8_array(m, self.off_fwd_meta, self.n_edges)
            self.rev_meta = _u8_array(m, self.off_rev_meta, self.n_edges)
        else:
            start = self.off_sites
            rows = m[start:start + self.n_sites * self.site_row_bytes]
            for i in range(0, len(rows), self.site_row_bytes):
                off = i + self.file_width
                self.site_file.append(int.from_bytes(rows[i:off], 'little'))
                self.site_off.append(struct.unpack_from('<I', rows, off)[0])
                self.site_meta.append(int.from_bytes(rows[off + 4:off + 7], 'little'))

            def edge_meta(sites):
                return bytearray((self.site_meta[i] & 7) | ((self.site_meta[i] >> 3) & 0x78)
                                 for i in sites)

            self.fwd_meta = edge_meta(self.fwd_site)
            self.rev_meta = edge_meta(self.rev_site)
        self.site_csr = _index_array(m, self.off_site_off, self.n_snames + 1, self.site_width)
        self.site_idx = _index_array(m, self.off_site_idx, self.n_sites, self.site_width)

        self._names = None
        self._snames = None
        self._name_ids = None
        self._sname_ids = None
        self._syms_by_name = None
        self._file_paths = None

    def _check_sections(self):
        """Early structural check: offsets monotonic and fixed sections in range."""
        order = [self.off_files, self.off_paths, self.off_names, self.off_name_off,
                 self.off_name_hash, self.off_snames, self.off_sname_off,
                 self.off_sname_hash, self.off_syms, self.off_sym_sname,
                 self.off_file_symoff, self.off_sbn_off, self.off_sbn_sym,
                 self.off_fwd_off, self.off_fwd_tgt, self.off_fwd_site,
                 self.off_fwd_meta, self.off_rev_off, self.off_rev_tgt,
                 self.off_rev_site, self.off_rev_meta, self.off_sites,
                 self.off_site_off, self.off_site_idx]
        for a, b in zip(order, order[1:]):
            if b < a:
                raise ValueError("section offsets not monotonic: %d > %d" % (a, b))
        graph = self.off_site_idx + self.n_sites * self.site_width
        self.module_bytes = 0
        if graph + 8 + FOOTER_BYTES <= self.len and self._mm[graph:graph+4] == b"MOD1":
            self.module_bytes = 8 + 16 * struct.unpack_from("<I", self._mm, graph+4)[0]
        if graph + 12 + FOOTER_BYTES <= self.len and self._mm[graph:graph+4] == b"MOD2":
            pairs, diagnostics = struct.unpack_from("<II", self._mm, graph+4)
            self.module_bytes = 12 + 8*pairs + 12*diagnostics
        if graph + self.module_bytes + FOOTER_BYTES != self.len:
            raise ValueError("image_len does not match final section + footer")
        # Fixed-width sections must be exactly the row count implied by the header.
        fixed = [
            ("files", self.off_files, self.n_files * FILE_ROW_BYTES),
            ("name_off", self.off_name_off, (self.n_names + 1) * 4),
            ("name_hash", self.off_name_hash, self.n_names * 4),
            ("sname_off", self.off_sname_off, (self.n_snames + 1) * 4),
            ("sname_hash", self.off_sname_hash, self.n_snames * 4),
            ("syms", self.off_syms, self.n_syms * SYM_ROW_BYTES),
            ("sym_sname", self.off_sym_sname, self.n_syms * 4),
            ("file_symoff", self.off_file_symoff, (self.n_files + 1) * 4),
            ("sbn_off", self.off_sbn_off, (self.n_snames + 1) * 4),
            ("sbn_sym", self.off_sbn_sym, self.n_syms * 4),
            ("fwd_off", self.off_fwd_off, (self.n_nodes + 1) * self.edge_width),
            ("fwd_tgt", self.off_fwd_tgt, self.n_edges * self.node_width),
            ("fwd_site", self.off_fwd_site, self.n_edges * self.site_width),
            ("fwd_meta", self.off_fwd_meta, self.edge_meta_bytes),
            ("rev_off", self.off_rev_off, (self.n_nodes + 1) * self.edge_width),
            ("rev_tgt", self.off_rev_tgt, self.n_edges * self.node_width),
            ("rev_site", self.off_rev_site, self.n_edges * self.site_width),
            ("rev_meta", self.off_rev_meta, self.edge_meta_bytes),
            ("sites", self.off_sites, self.n_sites * self.site_row_bytes),
            ("site_off", self.off_site_off, (self.n_snames + 1) * self.site_width),
            ("site_idx", self.off_site_idx, self.n_sites * self.site_width),
        ]
        starts = {
            "files": self.off_files, "name_off": self.off_name_off,
            "name_hash": self.off_name_hash, "sname_off": self.off_sname_off,
            "sname_hash": self.off_sname_hash, "syms": self.off_syms,
            "sym_sname": self.off_sym_sname, "file_symoff": self.off_file_symoff,
            "sbn_off": self.off_sbn_off, "sbn_sym": self.off_sbn_sym,
            "fwd_off": self.off_fwd_off, "fwd_tgt": self.off_fwd_tgt,
            "fwd_site": self.off_fwd_site, "fwd_meta": self.off_fwd_meta,
            "rev_off": self.off_rev_off, "rev_tgt": self.off_rev_tgt,
            "rev_site": self.off_rev_site, "rev_meta": self.off_rev_meta,
            "sites": self.off_sites, "site_off": self.off_site_off,
            "site_idx": self.off_site_idx,
        }
        for nm, start, size in fixed:
            if starts[nm] != start:
                raise ValueError("section %s start mismatch" % nm)
            if start + size > self.len:
                raise ValueError("section %s overruns image" % nm)
        if self.off_snames - self.off_names < 0 or self.off_sname_off - self.off_snames < 0:
            raise ValueError("name blob ordering invalid")

    # ---- strings -------------------------------------------------------
    def _blob(self, base, off_arr, i):
        a = off_arr[i]
        b = off_arr[i + 1]
        return bytes(self._mm[base + a:base + b]).decode("utf-8", "replace")

    def name(self, i):
        if self._names is None:
            self._names = [self._blob(self.off_names, self.name_off, i)
                           for i in range(self.n_names)]
        return self._names[i]

    def sname(self, i):
        if self._snames is None:
            self._snames = [self._blob(self.off_snames, self.sname_off, i)
                            for i in range(self.n_snames)]
        return self._snames[i]

    def file_path(self, i):
        if self._file_paths is None:
            self._file_paths = []
            for k in range(self.n_files):
                o = self.file_path_off[k]
                n = self.file_path_len[k]
                self._file_paths.append(
                    bytes(self._mm[o:o + n]).decode("utf-8", "replace"))
        return self._file_paths[i]

    def name_ids(self, q):
        if self._name_ids is None:
            self._name_ids = {}
            for i in range(self.n_names):
                self._name_ids.setdefault(self.name(i), []).append(i)
        return self._name_ids.get(q, [])

    def sname_ids(self, q):
        if self._sname_ids is None:
            self._sname_ids = {}
            for i in range(self.n_snames):
                self._sname_ids.setdefault(self.sname(i), []).append(i)
        return self._sname_ids.get(q, [])

    # ---- symbols -------------------------------------------------------
    def sym(self, i):
        return {
            "id": i,
            "file": self.sym_file[i],
            "path": self.file_path(self.sym_file[i]),
            "name": self.name(self.sym_name[i]),
            "sname": self.sname(self.sym_sname[i]),
            "parent_node": self.sym_parent[i],
            "parent": (self.sym_parent[i] - self.n_files
                       if self.sym_parent[i] != NONE else None),
            "start": self.sym_start[i],
            "body": self.sym_body[i],
            "end": self.sym_end[i],
            "line": self.sym_line[i],
            "kind": self.sym_kind[i],
            "kind_tag": KIND.get(self.sym_kind[i], "?"),
            "flags": self.sym_flags[i],
            "exported": bool(self.sym_flags[i] & SF_EXPORTED),
        }

    def syms_of_file(self, f):
        return range(self.file_symoff[f], self.file_symoff[f + 1])

    def syms_of_sname(self, sid):
        return self.sbn_sym[self.sbn_off[sid]:self.sbn_off[sid + 1]]

    def syms_of_name(self, nid):
        if self._syms_by_name is None:
            self._syms_by_name = {}
            for i in range(self.n_syms):
                self._syms_by_name.setdefault(self.sym_name[i], []).append(i)
        return self._syms_by_name.get(nid, [])

    def resolve_targets(self, q):
        """Mirror bloodcg.query.resolve_targets: exact sname, plus exact name if dotted."""
        out = set()
        for sid in self.sname_ids(q):
            for s in self.syms_of_sname(sid):
                out.add(int(s))
        if "." in q:
            for nid in self.name_ids(q):
                for s in self.syms_of_name(nid):
                    out.add(int(s))
        return sorted(out)

    # ---- edges / sites -------------------------------------------------
    def fwd_edges(self, node):
        a, b = self.fwd_off[node], self.fwd_off[node + 1]
        return range(a, b)

    def rev_edges(self, node):
        a, b = self.rev_off[node], self.rev_off[node + 1]
        return range(a, b)

    def edge(self, k, direction="fwd"):
        if direction == "fwd":
            tgt, site, meta = self.fwd_tgt[k], self.fwd_site[k], self.fwd_meta[k]
        else:
            tgt, site, meta = self.rev_tgt[k], self.rev_site[k], self.rev_meta[k]
        return tgt, site, meta

    @staticmethod
    def edge_meta_kind(m):
        return m & 7

    @staticmethod
    def edge_meta_via(m):
        return (m >> 3) & 15

    @staticmethod
    def site_kind(m):
        return m & 7

    @staticmethod
    def site_tier(m):
        return (m >> 3) & 7

    @staticmethod
    def site_via(m):
        return (m >> 6) & 15

    @staticmethod
    def site_cand(m):
        return (m >> 10) & 0xFF

    def sites_of_sname(self, sid):
        return self.site_idx[self.site_csr[sid]:self.site_csr[sid + 1]]

    def node_is_sym(self, node):
        return node >= self.n_files

    def node_sym(self, node):
        return node - self.n_files

    def verify_layout(self):
        """Recompute every section offset from the writer's formulas (src/build.blood
        lines 691-715) and report any that disagree with the stored header."""
        paths_bytes = sum(self.file_path_len)
        names_bytes = self.name_off[self.n_names]
        snames_bytes = self.sname_off[self.n_snames]
        n = self
        want = []
        off = HEADER_BYTES
        want.append(("files", off, n.off_files))
        off += n.n_files * FILE_ROW_BYTES
        want.append(("paths", off, n.off_paths))
        off += paths_bytes
        want.append(("names", off, n.off_names))
        off += names_bytes
        want.append(("name_off", off, n.off_name_off))
        off += (n.n_names + 1) * 4
        want.append(("name_hash", off, n.off_name_hash))
        off += n.n_names * 4
        want.append(("snames", off, n.off_snames))
        off += snames_bytes
        want.append(("sname_off", off, n.off_sname_off))
        off += (n.n_snames + 1) * 4
        want.append(("sname_hash", off, n.off_sname_hash))
        off += n.n_snames * 4
        want.append(("syms", off, n.off_syms))
        off += n.n_syms * SYM_ROW_BYTES
        want.append(("sym_sname", off, n.off_sym_sname))
        off += n.n_syms * 4
        want.append(("file_symoff", off, n.off_file_symoff))
        off += (n.n_files + 1) * 4
        want.append(("sbn_off", off, n.off_sbn_off))
        off += (n.n_snames + 1) * 4
        want.append(("sbn_sym", off, n.off_sbn_sym))
        off += n.n_syms * 4
        want.append(("fwd_off", off, n.off_fwd_off))
        off += (n.n_nodes + 1) * n.edge_width
        want.append(("fwd_tgt", off, n.off_fwd_tgt))
        off += n.n_edges * n.node_width
        want.append(("fwd_site", off, n.off_fwd_site))
        off += n.n_edges * n.site_width
        want.append(("fwd_meta", off, n.off_fwd_meta))
        off += n.edge_meta_bytes
        want.append(("rev_off", off, n.off_rev_off))
        off += (n.n_nodes + 1) * n.edge_width
        want.append(("rev_tgt", off, n.off_rev_tgt))
        off += n.n_edges * n.node_width
        want.append(("rev_site", off, n.off_rev_site))
        off += n.n_edges * n.site_width
        want.append(("rev_meta", off, n.off_rev_meta))
        off += n.edge_meta_bytes
        want.append(("sites", off, n.off_sites))
        off += n.n_sites * n.site_row_bytes
        want.append(("site_off", off, n.off_site_off))
        off += (n.n_snames + 1) * n.site_width
        want.append(("site_idx", off, n.off_site_idx))
        off += n.n_sites * n.site_width
        want.append(("image_len", off + self.module_bytes + FOOTER_BYTES, n.image_len))
        return [(nm, w, g) for (nm, w, g) in want if w != g]

    def csr_checks(self):
        """Sanity-check the CSR offset arrays against their element counts."""
        bad = []
        if self.file_symoff[0] != 0 or self.file_symoff[self.n_files] != self.n_syms:
            bad.append("file_symoff does not span 0..n_syms")
        if self.sbn_off[0] != 0 or self.sbn_off[self.n_snames] != self.n_syms:
            bad.append("sbn_off does not span 0..n_syms")
        if self.fwd_off[0] != 0 or self.fwd_off[self.n_nodes] != self.n_edges:
            bad.append("fwd_off does not span 0..n_edges")
        if self.rev_off[0] != 0 or self.rev_off[self.n_nodes] != self.n_edges:
            bad.append("rev_off does not span 0..n_edges")
        if self.site_csr[0] != 0 or self.site_csr[self.n_snames] != self.n_sites:
            bad.append("site_off does not span 0..n_sites")
        if self.name_off[0] != 0 or self.sname_off[0] != 0:
            bad.append("name/sname blob offsets do not start at 0")
        return bad

    def section_bytes(self):
        order = [("header", 0), ("files", self.off_files), ("paths", self.off_paths),
                 ("names", self.off_names), ("name_off", self.off_name_off),
                 ("name_hash", self.off_name_hash), ("snames", self.off_snames),
                 ("sname_off", self.off_sname_off), ("sname_hash", self.off_sname_hash),
                 ("syms", self.off_syms), ("sym_sname", self.off_sym_sname),
                 ("file_symoff", self.off_file_symoff), ("sbn_off", self.off_sbn_off),
                 ("sbn_sym", self.off_sbn_sym), ("fwd_off", self.off_fwd_off),
                 ("fwd_tgt", self.off_fwd_tgt), ("fwd_site", self.off_fwd_site),
                 ("fwd_meta", self.off_fwd_meta), ("rev_off", self.off_rev_off),
                 ("rev_tgt", self.off_rev_tgt), ("rev_site", self.off_rev_site),
                 ("rev_meta", self.off_rev_meta), ("sites", self.off_sites),
                 ("site_off", self.off_site_off), ("site_idx", self.off_site_idx),
                 ("footer", self.len - FOOTER_BYTES)]
        out = []
        for i, (nm, start) in enumerate(order):
            end = order[i + 1][1] if i + 1 < len(order) else self.len
            out.append((nm, end - start))
        return out

    def close(self):
        try:
            self._mm.close()
        finally:
            self._fh.close()


def open_index(path):
    if not os.path.exists(path):
        raise IOError("no index at %s" % path)
    return Index(path)
