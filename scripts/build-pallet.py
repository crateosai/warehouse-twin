"""Build a 1200 x 1000 mm four-way block pallet in metres."""
import sys
import bpy

bpy.ops.object.select_all(action='SELECT')
bpy.ops.object.delete(use_global=False)
wood = bpy.data.materials.new('Pine')
wood.diffuse_color = (0.56, 0.315, 0.13, 1)


def board(x, y, z, width, depth, thickness):
    bpy.ops.mesh.primitive_cube_add(size=1, location=(x, y, z))
    obj = bpy.context.object
    obj.dimensions = (width, depth, thickness)
    obj.data.materials.append(wood)


for y in (-0.43, 0, 0.43):
    board(0, y, 0.01, 1.2, 0.14, 0.02)
    for x in (-0.53, 0, 0.53):
        board(x, y, 0.065, 0.14, 0.14, 0.09)
for x in (-0.53, 0, 0.53):
    board(x, 0, 0.12, 0.14, 1, 0.02)
for i in range(7):
    board(0, (i - 3) * 0.146, 0.14, 1.2, 0.124, 0.02)

bpy.ops.object.select_all(action='SELECT')
bpy.ops.object.join()
obj = bpy.context.object
obj.name = 'deck'
bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
bpy.ops.export_scene.gltf(filepath=sys.argv[-1], export_format='GLB', use_selection=True)
