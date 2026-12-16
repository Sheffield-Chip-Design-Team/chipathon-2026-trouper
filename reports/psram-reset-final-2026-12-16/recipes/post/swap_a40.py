"""Swap the tile's A40_trouper_top instance for our job-10563 bridged macro.

Adds only the imported macro hierarchy (cell names prefixed A40_J10563__ to avoid
clashing with the tile's own std-cell cells) and re-points the single
A40_trouper_top instance at it, preserving placement (mag 0.2: 1 nm macro into a
5 nm tile).  Output GDS -> argv path.

    klayout -b -r swap_a40.py -rd chip_gds=<tile> -rd macro_gds=<bridged> -rd output_gds=<out>
"""
import pya

chip_gds = globals()["chip_gds"]
macro_gds = globals()["macro_gds"]
output_gds = globals()["output_gds"]
prefix = "A40_J10563__"

macro = pya.Layout()
macro.read(macro_gds)
assert abs(macro.dbu - 0.001) < 1e-12, macro.dbu
macro_top = macro.cell("trouper_top") or macro.top_cell()
assert macro_top is not None
macro_top_name = macro_top.name

chip = pya.Layout()
chip.read(chip_gds)
assert abs(chip.dbu - 0.005) < 1e-12, chip.dbu

# Copy the macro hierarchy into the tile layout without disturbing chip.dbu.
cell_map = {}
for source in macro.each_cell():
    cell_map[source.cell_index()] = chip.create_cell(prefix + source.name)
for source in macro.each_cell():
    destination = cell_map[source.cell_index()]
    for layer_index in range(macro.layers()):
        target_layer = chip.layer(macro.get_info(layer_index))
        for shape in source.shapes(layer_index).each():
            destination.shapes(target_layer).insert(shape)
    for instance in source.each_inst():
        destination.insert(pya.CellInstArray(
            cell_map[instance.cell_index].cell_index(), instance.cplx_trans))

top = chip.cell("SSCS_2026_01") or chip.top_cell()
replacement = chip.cell(prefix + macro_top_name)
old = [inst for inst in top.each_inst() if inst.cell.name == "A40_trouper_top"]
assert len(old) == 1 and replacement is not None, (len(old), replacement)

old_inst = old[0]
old_trans = old_inst.trans
new_trans = pya.ICplxTrans(0.2, old_trans.angle, old_trans.is_mirror(), old_trans.disp)
old_inst.delete()
top.insert(pya.CellInstArray(replacement.cell_index(), new_trans))

# Drop the now-unreferenced original A40 cell so it is not double-counted.
orig = chip.cell("A40_trouper_top")
if orig is not None and orig.parent_cells() == 0:
    orig.prune_subcells()
    orig.delete()

chip.write(output_gds)
print("wrote", output_gds, "chip_dbu", chip.dbu, "new_trans", new_trans.to_s())
