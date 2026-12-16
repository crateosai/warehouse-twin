"""Build the original procedural robot used by the synthetic warehouse demo."""
import argparse
import math
import sys

import bpy


PARTS = ('chassis', 'screen', 'light', 'leftWheel', 'rightWheel', 'tray', 'array')
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--blend', required=True, help='where to write the Blender source')
args = parser.parse_args(sys.argv[sys.argv.index('--') + 1:])

bpy.ops.object.select_all(action='SELECT')
bpy.ops.object.delete(use_global=False)
parts = {}
for part in PARTS:
    root = bpy.data.objects.new(f'AMR | {part}', None)
    bpy.context.scene.collection.objects.link(root)
    parts[part] = root


def material(name, rgb, metallic=0.0):
    finish = bpy.data.materials.new(name)
    if finish.node_tree is None:
        finish.use_nodes = True
    shader = finish.node_tree.nodes.get('Principled BSDF')
    shader.inputs['Base Color'].default_value = (*rgb, 1)
    shader.inputs['Metallic'].default_value = metallic
    return finish


def finish_object(name, part, finish):
    obj = bpy.context.object
    obj.name = name
    obj.parent = parts[part]
    obj.data.materials.append(finish)
    return obj


def box(name, part, finish, size, center, bevel=0.0):
    bpy.ops.mesh.primitive_cube_add(size=1, location=center)
    obj = finish_object(name, part, finish)
    obj.dimensions = size
    if bevel:
        bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
        modifier = obj.modifiers.new('Edge bevel', 'BEVEL')
        modifier.width = bevel
        modifier.segments = 1


def wheel(name, x):
    bpy.ops.mesh.primitive_cylinder_add(
        vertices=20, radius=0.106, depth=0.052, location=(x, 0, 0.106),
        rotation=(0, math.pi / 2, 0),
    )
    finish_object(f'{name} tire', name, graphite)
    bpy.ops.mesh.primitive_cylinder_add(
        vertices=12, radius=0.064, depth=0.012, location=(x + math.copysign(0.026, x), 0, 0.106),
        rotation=(0, math.pi / 2, 0),
    )
    finish_object(f'{name} hub', name, steel)


graphite = material('Graphite', (0.032, 0.042, 0.047))
teal = material('Deep teal', (0.036, 0.265, 0.274))
steel = material('Brushed alloy', (0.32, 0.41, 0.44), metallic=0.6)
amber = material('Safety orange', (0.94, 0.32, 0.069))
white = material('Status surface', (1, 1, 1))

# Blender uses Z up and -Y forward. The viewer rotates these axes during glTF export.
box('Drive deck', 'chassis', graphite, (0.532, 0.600, 0.164), (0, 0, 0.127), 0.042)
box('Electronics cover', 'chassis', teal, (0.484, 0.545, 0.139), (0, 0.008, 0.226), 0.026)
box('Rear service panel', 'chassis', graphite, (0.296, 0.032, 0.084), (0, 0.268, 0.227), 0.006)
for side in (-1, 1):
    box('Side guard', 'chassis', graphite, (0.030, 0.412, 0.074), (side * 0.249, 0.032, 0.221), 0.008)
    box('Corner marker', 'chassis', amber, (0.058, 0.030, 0.058), (side * 0.192, -0.279, 0.172), 0.005)

box('Post bracket', 'chassis', steel, (0.264, 0.156, 0.112), (0, -0.141, 0.328), 0.012)
for side in (-1, 1):
    box('Exposed upright', 'chassis', steel, (0.041, 0.067, 1.101), (side * 0.082, -0.164, 0.842), 0.006)
box('Console housing', 'chassis', graphite, (0.238, 0.128, 0.193), (0, -0.175, 1.240), 0.020)
box('Lift grip', 'chassis', teal, (0.226, 0.053, 0.048), (0, -0.165, 1.408), 0.009)
box('Emergency stop', 'chassis', amber, (0.042, 0.045, 0.035), (0.077, -0.165, 1.466), 0.004)
box('Console screen', 'screen', white, (0.157, 0.010, 0.104), (0, -0.242, 1.252), 0.005)
box('Front status bar', 'light', white, (0.192, 0.018, 0.032), (0, -0.288, 0.213), 0.005)
wheel('leftWheel', 0.238)
wheel('rightWheel', -0.238)

porcelain = material('Porcelain enamel', (0.81, 0.87, 0.91))
box('Sensor surround', 'chassis', porcelain, (0.422, 0.075, 0.114), (0, -0.221, 0.278), 0.023)
box('Scanner recess', 'chassis', graphite, (0.248, 0.023, 0.05), (0, -0.257, 0.29), 0.009)
box('Mast fascia', 'chassis', porcelain, (0.201, 0.058, 0.798), (0, -0.191, 0.752), 0.022)
box('Mast inset', 'chassis', teal, (0.093, 0.023, 0.564), (0, -0.218, 0.741), 0.011)
for side in (-1, 1):
    box('Guard stripe', 'chassis', amber, (0.015, 0.264, 0.022), (side * 0.262, 0.024, 0.23))
    box('Side shell', 'chassis', porcelain, (0.052, 0.39, 0.078), (side * 0.219, 0.032, 0.288), 0.018)
    box('Status strip', 'light', white, (0.014, 0.033, 0.127), (side * 0.117, -0.184, 1.24))
    for i in range(4):
        box('Vent', 'chassis', graphite, (0.012, 0.019, 0.038), (side * 0.243, 0.082 + 0.031 * i, 0.288))
    bpy.ops.mesh.primitive_cylinder_add(vertices=12, radius=0.018, depth=0.018,
        location=(side * 0.073, -0.271, 0.29), rotation=(math.pi / 2, 0, 0))
    finish_object('Range sensor', 'chassis', steel)

# Carrier floors match the mounting points used by the replay's tote renderer.
box('Tray floor', 'tray', teal, (0.536, 0.400, 0.023), (0, 0.130, 0.4495), 0.005)
for side in (-1, 1):
    box('Tray sidewall', 'tray', graphite, (0.029, 0.400, 0.066), (side * 0.254, 0.130, 0.482), 0.006)
box('Tray backwall', 'tray', graphite, (0.505, 0.026, 0.066), (0, 0.321, 0.482), 0.005)

for level in (0.462, 0.792):
    box('Rack shelf', 'array', teal, (0.502, 0.230, 0.024), (0, 0.155, level - 0.012), 0.004)
    for side in (-1, 1):
        box('Rack side lip', 'array', graphite, (0.025, 0.230, 0.030), (side * 0.247, 0.155, level + 0.007), 0.004)
for side in (-1, 1):
    for y in (0.044, 0.266):
        box('Rack upright', 'array', steel, (0.026, 0.025, 0.743), (side * 0.252, y, 0.7035), 0.004)
box('Rack crossmember', 'array', steel, (0.528, 0.026, 0.033), (0, 0.265, 1.061), 0.004)

bpy.ops.wm.save_as_mainfile(filepath=args.blend)
