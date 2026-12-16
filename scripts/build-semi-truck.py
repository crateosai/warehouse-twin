"""Build an original articulated road tractor and dry van in replay coordinates."""

import math
from pathlib import Path
import sys

import bpy


def surface(name, color, roughness=0.65, metallic=0):
    material = bpy.data.materials.new(name)
    material.diffuse_color = (*color, 1)
    material.use_nodes = True
    shader = material.node_tree.nodes.get('Principled BSDF')
    shader.inputs['Base Color'].default_value = material.diffuse_color
    shader.inputs['Roughness'].default_value = roughness
    shader.inputs['Metallic'].default_value = metallic
    return material


def anchor(name):
    group = bpy.data.objects.new(name, None)
    bpy.context.collection.objects.link(group)
    return group


def position(x, y, z):
    return (x, -z, y)


def finish(name, material, group, radius=0):
    part = bpy.context.object
    part.name = name
    part.parent = group
    part.data.materials.append(material)
    if radius:
        bevel = part.modifiers.new('Rounded steel edges', 'BEVEL')
        bevel.width = radius
        bevel.segments = 3
        part.modifiers.new('Weighted normals', 'WEIGHTED_NORMAL')


def box(group, name, material, center, size, radius=0):
    bpy.ops.mesh.primitive_cube_add(size=1, location=position(*center))
    bpy.context.object.dimensions = (size[0], size[2], size[1])
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    finish(name, material, group, radius)


def barrel(group, name, material, center, radius, depth):
    bpy.ops.mesh.primitive_cylinder_add(vertices=20, radius=radius, depth=depth,
                                      location=position(*center), rotation=(0, math.pi / 2, 0))
    finish(name, material, group, 0.013)


def axle(group, z, dual=False):
    for side in (-1, 1):
        barrel(group, 'Tire', rubber, (side * 1.04, 0.49, z), 0.49, 0.24)
        if dual:
            barrel(group, 'Inner tire', rubber, (side * 0.79, 0.49, z), 0.49, 0.22)
        barrel(group, 'Wheel rim', metal, (side * 1.17, 0.49, z), 0.255, 0.025)
        barrel(group, 'Hub cap', frame, (side * 1.193, 0.49, z), 0.105, 0.026)


bpy.ops.object.select_all(action='SELECT')
bpy.ops.object.delete(use_global=False)
paint = surface('Truck cab paint', (0.025, 0.11, 0.26), 0.3, 0.18)
glass = surface('Smoked cab glass', (0.053, 0.14, 0.19), 0.22, 0.1)
skin = surface('White dry van', (0.78, 0.81, 0.84))
metal = surface('Brushed aluminum', (0.48, 0.54, 0.59), 0.38, 0.45)
frame = surface('Chassis and grille', (0.07, 0.086, 0.104))
rubber = surface('Tire rubber', (0.025, 0.028, 0.031), 0.92)
white = surface('Headlamps', (0.94, 0.93, 0.8), 0.29)
red = surface('Tail lamps', (0.66, 0.032, 0.048))
amber = surface('Marker lamps', (0.91, 0.38, 0.047))

tractor = anchor('Tractor')
trailer = anchor('Trailer')
box(tractor, 'Frame', frame, (0, 0.84, 4.55), (1.64, 0.33, 6.45), 0.05)
box(tractor, 'Sleeper', paint, (0, 2.35, 4.49), (2.27, 2.23, 1.9), 0.18)
box(tractor, 'Roof fairing', paint, (0, 3.52, 4.68), (2.13, 0.57, 1.36), 0.25)
box(tractor, 'Day cab', paint, (0, 2.23, 5.78), (2.25, 1.94, 1.35), 0.15)
box(tractor, 'Engine hood', paint, (0, 1.63, 7.04), (1.83, 1.03, 1.72), 0.18)
box(tractor, 'Windshield', glass, (0, 2.66, 6.458), (1.88, 0.62, 0.04), 0.018)
box(tractor, 'Windshield divider', frame, (0, 2.66, 6.487), (0.038, 0.59, 0.02))
box(tractor, 'Radiator frame', metal, (0, 1.62, 7.9), (1.51, 0.78, 0.09), 0.04)
box(tractor, 'Grille recess', frame, (0, 1.62, 7.942), (1.37, 0.67, 0.012))
for index in range(6):
    box(tractor, 'Grille slat', metal, (0, 1.38 + index * 0.09, 7.951), (1.32, 0.021, 0.012))
box(tractor, 'Front bumper', metal, (0, 0.78, 7.82), (2.38, 0.33, 0.24), 0.045)
for side in (-1, 1):
    box(tractor, 'Side window', glass, (side * 1.125, 2.65, 5.83), (0.026, 0.56, 0.91), 0.012)
    box(tractor, 'Mirror bracket', metal, (side * 1.25, 2.57, 6.15), (0.29, 0.045, 0.05))
    box(tractor, 'Door mirror', frame, (side * 1.42, 2.59, 6.15), (0.1, 0.35, 0.16), 0.035)
    box(tractor, 'Step plate', metal, (side * 1.08, 0.76, 5.81), (0.34, 0.12, 0.92), 0.025)
    box(tractor, 'Fuel tank', metal, (side * 0.95, 0.93, 4.65), (0.42, 0.58, 0.97), 0.14)
    box(tractor, 'Wheel arch', paint, (side * 1.0, 1.04, 7.1), (0.42, 0.26, 1.37), 0.07)
    box(tractor, 'Headlamp housing', paint, (side * 0.99, 1.19, 7.74), (0.39, 0.47, 0.29), 0.055)
    box(tractor, 'Headlamp lens', white, (side * 0.99, 1.26, 7.89), (0.32, 0.17, 0.024), 0.012)
for z in (2.42, 3.59, 7.1):
    axle(tractor, z, dual=z < 4)

box(trailer, 'Dry van body', skin, (0, 2.62, -2.83), (2.51, 2.94, 10.18), 0.049)
box(trailer, 'Underframe', frame, (0, 0.98, -2.82), (1.9, 0.34, 10.12), 0.035)
box(trailer, 'Roof cap', skin, (0, 4.095, -2.83), (2.54, 0.09, 10.22), 0.03)
box(trailer, 'Rear bumper', metal, (0, 0.62, -7.81), (2.47, 0.16, 0.19), 0.021)
for side in (-1, 1):
    for y in (1.2, 4.05):
        box(trailer, 'Side extrusion', metal, (side * 1.27, y, -2.82), (0.069, 0.074, 10.15), 0.012)
    for index in range(10):
        box(trailer, 'Panel seam', metal, (side * 1.260, 2.63, -7.15 + 0.95 * index), (0.014, 2.76, 0.018))
    for z in (-7.64, 2.00):
        box(trailer, 'Side marker', amber, (side * 1.31, 1.31, z), (0.024, 0.08, 0.13), 0.012)
    box(trailer, 'Landing leg', frame, (side * 0.72, 0.73, -0.28), (0.14, 0.55, 0.16), 0.012)
    box(trailer, 'Swing door', skin, (side * 0.62, 2.62, -7.939), (1.18, 2.83, 0.057), 0.019)
    box(trailer, 'Door locking rod', metal, (side * 0.32, 2.61, -7.977), (0.043, 2.58, 0.044), 0.007)
    box(trailer, 'Door handle', metal, (side * 0.42, 1.75, -8.008), (0.24, 0.044, 0.042), 0.008)
    box(trailer, 'Rear lamp', red, (side * 0.96, 0.9, -7.998), (0.23, 0.11, 0.036), 0.02)
for z in (-6.06, -4.89):
    axle(trailer, z, dual=True)

output = Path(sys.argv[sys.argv.index('--') + 1]).resolve()
if output.suffix != '.glb':
    raise SystemExit('Choose a .glb output path')
bpy.ops.export_scene.gltf(filepath=str(output), export_format='GLB', export_yup=True,
                          export_apply=True, export_animations=False)
