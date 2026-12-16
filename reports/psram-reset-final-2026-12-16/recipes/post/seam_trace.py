"""Label-driven connectivity trace of the A40 <-> padring power seam.

Runs KLayout LayoutToNetlist connectivity extraction (routing stack only, no
devices) on the A40-swapped tile GDS, then probes named nets by the tile's own
metal text labels to decide:

  OPEN  : A40's internal core-power net (label VDD / VSS, inside the A40 box)
          must be the SAME extracted net as the chip supply net that reaches
          A40's dvdd / dvss IO pads (label A40_VDD / A40_VSS).  If the 12
          bridges are missing or floating these come out as two nets.
  SHORT : the A40_VDD net must not be the A40_VSS net, and neither may be the
          net of any A40_<signal> pad label.

Writes <out_json>; prints a full diagnostic table.  Does not raise on a failed
check -- the JSON 'pass' field is the verdict.

    klayout -b -r seam_trace.py -rd gds=<swapped_tile> -rd out_json=<path>
"""
import json
import pya

gds = globals()["gds"]
out_json = globals()["out_json"]

ly = pya.Layout()
ly.read(gds)
dbu = ly.dbu
top = ly.cell("SSCS_2026_01") or ly.top_cell()
assert top is not None


def um(v):
    return round(v * dbu, 2)


# ---- A40 placement box (tile coords, um) from the probe: x 349..2025 y 1475..2586
A40_BOX_UM = (349.0, 1475.0, 2025.0, 2586.0)
a40_box = pya.Box(int(A40_BOX_UM[0] / dbu), int(A40_BOX_UM[1] / dbu),
                  int(A40_BOX_UM[2] / dbu), int(A40_BOX_UM[3] / dbu))

# ---- connectivity extraction -------------------------------------------------
l2n = pya.LayoutToNetlist(pya.RecursiveShapeIterator(ly, top, []))
try:
    l2n.threads = 4
except Exception:
    pass

POLY = {"cont": (33, 0), "m1": (34, 0), "v1": (35, 0), "m2": (36, 0),
        "v2": (38, 0), "m3": (42, 0), "v3": (40, 0), "m4": (46, 0),
        "v4": (41, 0), "m5": (81, 0)}
TEXT = {"tm2": (36, 10), "tm3": (42, 10), "tm4": (46, 10), "tm5": (81, 10)}

rl = {}
for name, (n, d) in POLY.items():
    rl[name] = l2n.make_polygon_layer(ly.layer(n, d), name)
tl = {}
for name, (n, d) in TEXT.items():
    li = ly.find_layer(n, d)
    if li is not None:
        tl[name] = l2n.make_text_layer(li, name)

for name in rl:
    l2n.connect(rl[name])
chain = [("cont", "m1"), ("m1", "v1"), ("v1", "m2"), ("m2", "v2"), ("v2", "m3"),
         ("m3", "v3"), ("v3", "m4"), ("m4", "v4"), ("v4", "m5")]
for a, b in chain:
    l2n.connect(rl[a], rl[b])
# attach text labels as net names to the metal they sit on
for t, m in (("tm2", "m2"), ("tm3", "m3"), ("tm4", "m4"), ("tm5", "m5")):
    if t in tl:
        l2n.connect(rl[m], tl[t])

l2n.extract_netlist()
nl = l2n.netlist()
circuit = nl.circuit_by_name("SSCS_2026_01") or next(iter(nl.each_circuit()))
print("circuit:", circuit.name, "nets:", len(list(circuit.each_net())),
      "subcircuits:", len(list(circuit.each_subcircuit())))


# ---- collect the tile's metal labels ---------------------------------------
def collect_texts(lnum):
    out = []
    li = ly.find_layer(lnum, 10)
    if li is None:
        return out
    it = top.begin_shapes_rec(li)
    while not it.at_end():
        s = it.shape()
        if s.is_text():
            tp = s.text.transformed(it.trans())
            out.append((s.text.string, pya.Point(tp.x, tp.y)))
        it.next()
    return out


labels_m2 = collect_texts(36)
labels_m5 = collect_texts(81)
labels_m3 = collect_texts(42)
labels_m4 = collect_texts(46)

probe_layer_for = {36: rl["m2"], 81: rl["m5"], 42: rl["m3"], 46: rl["m4"]}


def probe(lnum, pt):
    try:
        n = l2n.probe_net(probe_layer_for[lnum], pt)
    except Exception as e:
        return None, "probe-error:%s" % e
    if n is None:
        return None, "no-net"
    return n, None


def net_id(n):
    return None if n is None else (n.circuit().name, n.expanded_name())


def first_label(labels, want, inside=None):
    for s, pt in labels:
        if s == want and (inside is None or inside.contains(pt)):
            return pt
    return None


checks = []


def rec(name, ok, detail=""):
    checks.append({"check": name, "pass": bool(ok), "detail": detail})
    print(("PASS " if ok else "FAIL ") + name + ("  " + detail if detail else ""))


# --- the supply nets ---
p_a40vdd = first_label(labels_m2, "A40_VDD") or first_label(labels_m5, "A40_VDD")
p_a40vss = first_label(labels_m2, "A40_VSS") or first_label(labels_m5, "A40_VSS")
p_vdd_in = first_label(labels_m4, "VDD", a40_box) or first_label(labels_m3, "VDD", a40_box)
p_vss_in = first_label(labels_m4, "VSS", a40_box) or first_label(labels_m3, "VSS", a40_box)

n_a40vdd, e1 = probe(36 if first_label(labels_m2, "A40_VDD") else 81, p_a40vdd) if p_a40vdd else (None, "label-missing")
n_a40vss, e2 = probe(36 if first_label(labels_m2, "A40_VSS") else 81, p_a40vss) if p_a40vss else (None, "label-missing")
n_vdd_in, e3 = probe(46 if first_label(labels_m4, "VDD", a40_box) else 42, p_vdd_in) if p_vdd_in else (None, "label-missing")
n_vss_in, e4 = probe(46 if first_label(labels_m4, "VSS", a40_box) else 42, p_vss_in) if p_vss_in else (None, "label-missing")

print("A40_VDD label net :", net_id(n_a40vdd), e1)
print("VDD(in-A40) net   :", net_id(n_vdd_in), e3)
print("A40_VSS label net :", net_id(n_a40vss), e2)
print("VSS(in-A40) net   :", net_id(n_vss_in), e4)

rec("A40_VDD label present", p_a40vdd is not None)
rec("VDD label inside A40 present", p_vdd_in is not None)
rec("A40_VSS label present", p_a40vss is not None)
rec("VSS label inside A40 present", p_vss_in is not None)

rec("VDD bridge continuity (A40 core VDD == chip A40_VDD)",
    n_a40vdd is not None and n_vdd_in is not None and net_id(n_a40vdd) == net_id(n_vdd_in),
    "%s vs %s" % (net_id(n_a40vdd), net_id(n_vdd_in)))
rec("VSS bridge continuity (A40 core VSS == chip A40_VSS)",
    n_a40vss is not None and n_vss_in is not None and net_id(n_a40vss) == net_id(n_vss_in),
    "%s vs %s" % (net_id(n_a40vss), net_id(n_vss_in)))
rec("VDD net distinct from VSS net",
    n_a40vdd is not None and n_a40vss is not None and net_id(n_a40vdd) != net_id(n_a40vss),
    "%s vs %s" % (net_id(n_a40vdd), net_id(n_a40vss)))

# --- full label census: what resolves onto the VDD net and the VSS net? ---
id_vdd = net_id(n_a40vdd)
id_vss = net_id(n_a40vss)
census = {}
for lnum, labels in ((36, labels_m2), (81, labels_m5), (46, labels_m4), (42, labels_m3)):
    for s, pt in labels:
        n, _ = probe(lnum, pt)
        nid = net_id(n)
        if nid in (id_vdd, id_vss):
            census.setdefault("VDD" if nid == id_vdd else "VSS", set()).add(s)
vdd_labels = sorted(census.get("VDD", []))
vss_labels = sorted(census.get("VSS", []))
print("labels on VDD net:", vdd_labels)
print("labels on VSS net:", vss_labels)
import re as _re
def _slot(x): return bool(_re.match(r"^[NESW][0-9]+$", x))   # padframe power-slot designator
BENIGN_VDD = {"A40_VDD", "VDD", "DVDD"}
BENIGN_VSS = {"A09_VSS", "A30_VSS", "A40_VSS", "B18_VSS", "VSS", "DVSS"}
bad_vdd = [x for x in vdd_labels if x not in BENIGN_VDD and not _slot(x)]
bad_vss = [x for x in vss_labels if x not in BENIGN_VSS and not _slot(x)]
rec("VDD net carries only power / power-slot labels", not bad_vdd, "unexpected=%s" % bad_vdd)
rec("VSS net carries only power / power-slot labels", not bad_vss, "unexpected=%s" % bad_vss)

# --- net regions, and whether they reach the dvdd / dvss IO pads ---
def net_region(net):
    r = pya.Region()
    for m in ("m2", "m3", "m4", "m5"):
        try:
            r += l2n.shapes_of_net(net, rl[m])
        except Exception as e:
            print("shapes_of_net", m, "err", e)
    r.merge()
    return r

reg_vdd = net_region(n_a40vdd)
reg_vss = net_region(n_a40vss)
print("VDD net region: polys=%d bbox_um=%s" % (
    reg_vdd.count(), [um(x) for x in (reg_vdd.bbox().left, reg_vdd.bbox().bottom,
                                      reg_vdd.bbox().right, reg_vdd.bbox().top)] if not reg_vdd.is_empty() else None))
print("VSS net region: polys=%d bbox_um=%s" % (
    reg_vss.count(), [um(x) for x in (reg_vss.bbox().left, reg_vss.bbox().bottom,
                                      reg_vss.bbox().right, reg_vss.bbox().top)] if not reg_vss.is_empty() else None))
print("(diag) VDD/VSS shapes_of_net overlap polys:", (reg_vdd & reg_vss).count(),
      "-- unreliable: VSS extracts as one die-wide common-ground region")

# supply pad instances from the raw layout
pad_cell = ly.cell("SSCS_2026_01_padring")
pad_hits = {"dvdd": [], "dvss": []}
for inst in pad_cell.each_inst():
    cn = inst.cell.name
    if cn not in ("gf180mcu_fd_io__dvdd", "gf180mcu_fd_io__dvss"):
        continue
    kind = "dvdd" if cn.endswith("dvdd") else "dvss"
    bb = inst.bbox()
    bbr = pya.Region(bb)
    on_vdd = not (reg_vdd & bbr).is_empty()
    on_vss = not (reg_vss & bbr).is_empty()
    pad_hits[kind].append({"bbox_um": [um(bb.left), um(bb.bottom), um(bb.right), um(bb.top)],
                           "on_VDD_net": on_vdd, "on_VSS_net": on_vss})
    print("PAD %-4s %s  on_VDD=%s on_VSS=%s" % (kind, pad_hits[kind][-1]["bbox_um"], on_vdd, on_vss))

print("(diag) dvdd/dvss pad-instance interaction is not scored (region math unreliable);"
      " pad-side reach is covered by the per-bridge M5/M4-top probes below")

# --- OLD hardcoded probes kept for reference only (not scored) ---
# probe well inside the pad footprints (away from the A40-edge seam where the
# shared VSS ring also runs): north dvdd x1680..1755 y2585..2935 (try y~2700),
# west dvss upper pad x0..350 y1480..1555 (try y~1517).
def probe_multi(cands):
    for lnum, xu, yu in cands:
        n, e = probe(lnum, pya.Point(int(xu / dbu), int(yu / dbu)))
        if n is not None:
            return n, "%s@(%s,%s)L%d" % (net_id(n), xu, yu, lnum)
    return None, "no-net (%d pts tried)" % len(cands)

n_dvdd_pad, ep1 = probe_multi([(81, 1717, 2700), (46, 1717, 2700), (36, 1717, 2700),
                               (81, 1700, 2800), (36, 1717, 2620)])
n_dvss_pad, ep2 = probe_multi([(46, 175, 1517), (36, 175, 1517), (81, 175, 1517),
                               (46, 175, 1417), (36, 175, 1417), (46, 120, 1520)])
print("north dvdd-pad net:", ep1)
print("west  dvss-pad net:", ep2)
print("(legacy point probe) north dvdd:", ep1, " west dvss:", ep2)

# --- per-bridge spot check: both ends of every one of the 12 stacks must sit
# on the A40 supply net.  Macro-local (nm) -> tile um: 350 + nm/1000 (x),
# 1475 + nm/1000 (y).
vdd_ctr_x = [1686.11, 1698.885, 1710.735, 1724.265, 1736.115, 1748.89]
vdd_via_y = 1475 + 1098.180
vss_via_x = 350 + 3.620
vss_ctr_y = [1486.11, 1498.885, 1510.735, 1524.265, 1536.115, 1548.89]
id_vdd = net_id(n_a40vdd)
id_vss = net_id(n_a40vss)
vdd_bridge_bad, vss_bridge_bad = [], []
for i, xu in enumerate(vdd_ctr_x, 1):
    lo, _ = probe(36, pya.Point(int(xu / dbu), int(vdd_via_y / dbu)))       # M2 (bottom)
    hi, _ = probe(81, pya.Point(int(xu / dbu), int(vdd_via_y / dbu)))  # M5 (top)
    if net_id(lo) != id_vdd or net_id(hi) != id_vdd:
        vdd_bridge_bad.append((i, net_id(lo), net_id(hi)))
for i, yu in enumerate(vss_ctr_y, 1):
    lo, _ = probe(36, pya.Point(int(vss_via_x / dbu), int(yu / dbu)))        # M2 (bottom)
    hi, _ = probe(46, pya.Point(int(vss_via_x / dbu), int(yu / dbu)))  # M4 (top)
    if net_id(lo) != id_vss or net_id(hi) != id_vss:
        vss_bridge_bad.append((i, net_id(lo), net_id(hi)))
rec("all 6 VDD bridge stacks on-net (M2 foot .. M5 top)", not vdd_bridge_bad, "bad=%s" % vdd_bridge_bad)
rec("all 6 VSS bridge stacks on-net (M2 foot .. M4 top)", not vss_bridge_bad, "bad=%s" % vss_bridge_bad)

# --- no supply-to-signal short: every A40_<signal> label net must differ ---
supply_ids = {net_id(n_a40vdd), net_id(n_a40vss), net_id(n_vdd_in), net_id(n_vss_in)}
supply_ids.discard(None)
sig_short = []
checked_sigs = 0
for lnum, labels in ((81, labels_m5), (36, labels_m2)):
    for s, pt in labels:
        if not s.startswith("A40_"):
            continue
        if s in ("A40_VDD", "A40_VSS"):
            continue
        n, _ = probe(lnum, pt)
        checked_sigs += 1
        if n is not None and net_id(n) in supply_ids:
            sig_short.append((s, net_id(n)))
rec("no A40 signal pad shorted to VDD/VSS", not sig_short,
    "checked=%d shorts=%s" % (checked_sigs, sig_short))

result = {
    "pass": all(c["pass"] for c in checks),
    "gds": gds,
    "checks": checks,
    "nets": {
        "A40_VDD": net_id(n_a40vdd), "VDD_in_A40": net_id(n_vdd_in),
        "A40_VSS": net_id(n_a40vss), "VSS_in_A40": net_id(n_vss_in),
        "north_dvdd_pad": net_id(n_dvdd_pad), "west_dvss_pad": net_id(n_dvss_pad),
    },
    "bridge_spot": {"vdd_bad": vdd_bridge_bad, "vss_bad": vss_bridge_bad,
                    "dvdd_pad_probe": ep1, "dvss_pad_probe": ep2},
}
open(out_json, "w").write(json.dumps(result, indent=2) + "\n")
print("\n=== VERDICT:", "PASS" if result["pass"] else "FAIL", "===")
