import pya
a = pya.Layout(); a.read(globals()["streamout"])
b = pya.Layout(); b.read(globals()["bridged"])
want = {"m2":36, "via2":38, "m3":42, "via3":40, "m4":46, "via4":41, "m5":81}
ta, tb = a.cell("trouper_top"), b.cell("trouper_top")
for name, num in want.items():
    la = a.find_layer(pya.LayerInfo(num, 0)); lb = b.find_layer(pya.LayerInfo(num, 0))
    ca = ta.shapes(la).size() if la is not None else 0
    cb = tb.shapes(lb).size() if lb is not None else 0
    print(f"{name:5s} (L{num}): {ca} -> {cb}  (+{cb-ca})")

expected = {"m2":24, "via2":1152, "m3":24, "via3":1152, "m4":18, "via4":576, "m5":6}
for name,num in want.items():
    la=a.find_layer(pya.LayerInfo(num,0)); lb=b.find_layer(pya.LayerInfo(num,0))
    ca=ta.shapes(la).size() if la is not None else 0
    cb=tb.shapes(lb).size() if lb is not None else 0
    assert cb-ca == expected[name], (name, cb-ca, expected[name])
assert a.cells() == b.cells(), "bridge insertion must not add/remove hierarchy"
print("BRIDGE GEOMETRY PASS")
