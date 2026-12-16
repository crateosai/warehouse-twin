"""Export a static warehouse model from the active Blender scene."""

import sys
from pathlib import Path

import bpy


output = Path(sys.argv[sys.argv.index('--') + 1]).resolve()
if output.suffix != '.glb':
    raise SystemExit('Choose a .glb output path')
meshes = [obj for obj in bpy.context.scene.objects if obj.type == 'MESH' and obj.visible_get()]
if not meshes:
    raise SystemExit('The current scene has no visible mesh objects')
bpy.ops.object.select_all(action='DESELECT')
for mesh in meshes:
    mesh.select_set(True)
bpy.ops.export_scene.gltf(
    filepath=str(output), export_format='GLB', use_selection=True,
    export_yup=True, export_apply=True, export_animations=False,
    export_cameras=False, export_lights=False,
)
