"""Build the scan stand in metres from stock Blender meshes."""

import sys
from pathlib import Path

import bpy


def material(name, rgb):
    result = bpy.data.materials.new(name)
    result.diffuse_color = (*rgb, 1.0)
    return result


def box(name, size, position, surface):
    bpy.ops.mesh.primitive_cube_add(size=1, location=position)
    part = bpy.context.object
    part.name = name
    part.dimensions = size
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    part.data.materials.append(surface)
    bevel = part.modifiers.new('Edge radius', 'BEVEL')
    bevel.width = 0.009
    bevel.segments = 2


output = Path(sys.argv[sys.argv.index('--') + 1]).resolve()
bpy.ops.object.select_all(action='SELECT')
bpy.ops.object.delete(use_global=False)
bpy.context.scene.unit_settings.system = 'METRIC'
bpy.context.scene.unit_settings.scale_length = 1.0

steel = material('Dark steel', (0.10, 0.14, 0.17))
safety = material('Safety orange', (0.94, 0.37, 0.07))
window = material('Scanner window', (0.07, 0.42, 0.41))
box('Base', (0.37, 0.33, 0.04), (0, 0, 0.02), steel)
box('Upright', (0.075, 0.075, 1.24), (0, 0, 0.66), steel)
box('Scanner', (0.22, 0.16, 0.12), (0, -0.06, 1.32), safety)
box('Window', (0.14, 0.02, 0.065), (0, -0.149, 1.32), window)
bpy.ops.wm.save_as_mainfile(filepath=str(output))
