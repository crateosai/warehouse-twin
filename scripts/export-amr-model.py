"""Export the procedural AMR model as instanced glTF parts."""
import sys
from collections import defaultdict

import bpy

[output] = sys.argv[sys.argv.index("--") + 1:]
scene = bpy.context.scene
sources = list(scene.objects)

def amr_part(obj):
    # build-amr-model.py hangs every mesh under an empty named 'AMR | <part>'.
    return obj.parent.name.split('| ', 1)[1]

def finish(material):
    if not material:
        return 'paint', (0.5, 0.5, 0.5, 1)
    shader = next((node for node in material.node_tree.nodes if node.type == 'BSDF_PRINCIPLED'), None) if material.node_tree else None
    color = tuple(shader.inputs['Base Color'].default_value if shader else material.diffuse_color)
    if shader and shader.inputs['Base Color'].is_linked:
        color = tuple(material.diffuse_color)
    if shader and shader.inputs['Metallic'].default_value > 0.35:
        return 'metal', (*color[:3], 1)
    return 'paint', (*color[:3], 1)

# Keep major shapes, graphics and articulated pieces. Drop repeated fine hardware
# and stitching that are smaller than a pixel at normal replay distances.
sources = [
    obj for obj in sources
    if obj.type in {'MESH', 'CURVE', 'FONT'} and obj.parent
    and not obj.hide_render and max(obj.dimensions) >= 0.02
    and not (obj.type == 'CURVE' and obj.data.bevel_depth < 0.003 and max(obj.dimensions) < 0.35)
]
for obj in sources:
    size = max(obj.dimensions)
    estimated_triangles = 2 * len(obj.data.polygons) if obj.type == 'MESH' else 0
    for modifier in obj.modifiers:
        if modifier.type == 'SUBSURF':
            modifier.levels = min(modifier.levels, int(size >= 0.15))
            estimated_triangles *= 4 ** modifier.levels
        if modifier.type == 'BEVEL':
            modifier.segments = 1
            modifier.show_viewport = size >= 0.10
    if obj.type == 'CURVE':
        obj.data.resolution_u = min(obj.data.resolution_u, 4)
        obj.data.bevel_resolution = 0
    if obj.type == 'FONT':
        obj.data.resolution_u = 4
    budget = max(12, min(600, 720 * size))
    if estimated_triangles > budget:
        modifier = obj.modifiers.new('Replay mesh reduction', 'DECIMATE')
        modifier.ratio = budget / estimated_triangles

bpy.context.view_layer.update()
deps = bpy.context.evaluated_depsgraph_get()
meshes = defaultdict(list)
for obj in sources:
    group = amr_part(obj)
    evaluated = obj.evaluated_get(deps)
    mesh = bpy.data.meshes.new_from_object(evaluated, depsgraph=deps)
    if not mesh.polygons:
        bpy.data.meshes.remove(mesh)
        continue
    mesh.transform(evaluated.matrix_world)
    colors = [finish(material) for material in mesh.materials] or [finish(None)]
    meshes[group].append((mesh, colors))

bpy.ops.object.select_all(action='DESELECT')
materials = {}
for name, roughness, metalness in [('paint', 0.72, 0.0), ('metal', 0.38, 0.35)]:
    material = bpy.data.materials.new(name)
    if material.node_tree is None:  # Blender 4.x starts new materials without nodes; 5.x never does
        material.use_nodes = True
    shader = material.node_tree.nodes.get('Principled BSDF')
    shader.inputs['Roughness'].default_value = roughness
    shader.inputs['Metallic'].default_value = metalness
    vertex_color = material.node_tree.nodes.new('ShaderNodeVertexColor')
    vertex_color.layer_name = 'Color'
    material.node_tree.links.new(vertex_color.outputs['Color'], shader.inputs['Base Color'])
    materials[name] = material

# One mesh per material and moving part. Build triangles with the evaluated
# corner normals so hard edges and bevels retain their shading after joining.
for group, pieces in meshes.items():
    root = bpy.data.objects.new(group, None)
    scene.collection.objects.link(root)
    root.select_set(True)
    by_finish = defaultdict(list)
    for mesh, colors in pieces:
        mesh.calc_loop_triangles()
        for triangle in mesh.loop_triangles:
            material, color = colors[triangle.material_index]
            by_finish[material].append((mesh, triangle.loops, color))
    for material, triangles in by_finish.items():
        positions, normals, rgba, faces = [], [], [], []
        lookup = {}
        for mesh, loops, color in triangles:
            face = []
            for loop in loops:
                vertex = mesh.loops[loop].vertex_index
                normal = tuple(mesh.corner_normals[loop].vector)
                key = (mesh, vertex, normal, color)
                if key not in lookup:
                    lookup[key] = len(positions)
                    positions.append(tuple(mesh.vertices[vertex].co))
                    normals.append(normal)
                    rgba.append(color)
                face.append(lookup[key])
            if len(set(face)) == 3:
                faces.append(face)
        data = bpy.data.meshes.new(group + '-' + material)
        data.from_pydata(positions, [], faces)
        data.update()
        for face in data.polygons:
            face.use_smooth = True
        data.normals_split_custom_set_from_vertices(normals)
        colors = data.color_attributes.new(name='Color', type='BYTE_COLOR', domain='POINT')
        colors.data.foreach_set('color', [channel for color in rgba for channel in color])
        data.materials.append(materials[material])
        obj = bpy.data.objects.new(data.name, data)
        scene.collection.objects.link(obj)
        obj.parent = root
        obj.select_set(True)
        print(group, material, len(faces), 'triangles')

bpy.ops.export_scene.gltf(
    filepath=output, export_format='GLB', use_selection=True,
    export_animations=False, export_texcoords=False, export_vertex_color='MATERIAL',
)
