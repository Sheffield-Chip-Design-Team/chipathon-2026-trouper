"""XOR the A40-swapped tile against the original, per routing layer.

Confirms the swap changed geometry only where the bridged A40 differs from the
tile's original A40 -- i.e. inside/around the A40 placement box -- and nowhere
else on the die.

    klayout -b -r xor_check.py -rd a=<orig_tile> -rd b=<swapped_tile> -rd out_json=<path>
"""
import json
import pya

a_path = globals()["a"]
b_path = globals()["b"]
out_json = globals()["out_json"]

la = pya.Layout(); la.read(a_path)
lb = pya.Layout(); lb.read(b_path)
dbu = la.dbu
assert abs(la.dbu - lb.dbu) < 1e-12, (la.dbu, lb.dbu)
ta = la.cell("SSCS_2026_01") or la.top_cell()
tb = lb.cell("SSCS_2026_01") or lb.top_cell()

# A40 placement box + a 60 um halo (bridges/landings sit just outside the core)
A40 = pya.Box(int((349 - 60) / dbu), int((1475 - 60) / dbu),
              int((2025 + 60) / dbu), int((2586 + 200) / dbu))

LAYERS = {"cont": (33, 0), "m1": (34, 0), "v1": (35, 0), "m2": (36, 0),
          "v2": (38, 0), "m3": (42, 0), "v3": (40, 0), "m4": (46, 0),
          "v4": (41, 0), "m5": (81, 0)}

rows = []
outside_total = 0
for name, (n, d) in LAYERS.items():
    lia = la.find_layer(n, d)
    lib = lb.find_layer(n, d)
    ra = pya.Region(ta.begin_shapes_rec(lia)) if lia is not None else pya.Region()
    rb = pya.Region(tb.begin_shapes_rec(lib)) if lib is not None else pya.Region()
    ra.merge(); rb.merge()
    x = (ra ^ rb)
    x.merge()
    inside = pya.Region(A40) & x
    outside = x - pya.Region(A40)
    outside.merge()
    oc = outside.count()
    outside_total += oc
    rows.append({"layer": name, "xor_polys": x.count(),
                 "inside_A40halo": inside.count(), "outside_A40halo": oc,
                 "outside_area_um2": round(outside.area() * dbu * dbu, 3)})
    print("%-5s xor=%-7d inside=%-7d outside=%-4d outside_area_um2=%s"
          % (name, x.count(), inside.count(), oc, rows[-1]["outside_area_um2"]))

result = {"pass": outside_total == 0, "orig": a_path, "swapped": b_path,
          "rows": rows, "outside_total_polys": outside_total}
open(out_json, "w").write(json.dumps(result, indent=2) + "\n")
print("\nXOR verdict:", "PASS (delta confined to A40)" if result["pass"]
      else "FAIL (%d polys changed outside A40 halo)" % outside_total)
