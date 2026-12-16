"""Generate Warehouse Twin's blue sleeper tractor and dry van in metres.

Coordinates are (lateral, height, forward). The trailer doors are at -7.95,
the fifth wheel at +1.40 and the front axle at +7.10.
"""
import math
import sys
from pathlib import Path

import bpy
from mathutils import Vector

bpy.ops.object.select_all(action='SELECT')
bpy.ops.object.delete(use_global=False)


def group(name):
    root = bpy.data.objects.new(name, None)
    bpy.context.collection.objects.link(root)
    return root


def finish(name, rgb, roughness=.5, metallic=0):
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    mat.diffuse_color = (*rgb, 1)
    shader = mat.node_tree.nodes.get('Principled BSDF')
    shader.inputs['Base Color'].default_value = mat.diffuse_color
    shader.inputs['Roughness'].default_value = roughness
    shader.inputs['Metallic'].default_value = metallic
    return mat


cab = group('Tractor')
van = group('Trailer')
blue = finish('Truck cab paint', (.016, .16, .72), .23, .24)
chrome = finish('Polished aluminum', (.72, .78, .84), .24, .48)
steel = finish('Satin steel', (.29, .34, .4), .42, .38)
black = finish('Powder coat', (.022, .032, .047))
tire = finish('Tread', (.012, .015, .02), .9)
glass = finish('Solar glass', (.018, .074, .13), .16, .26)
white = finish('Porcelain white', (.85, .89, .94))
amber = finish('Amber', (1, .28, .012), .22)
red = finish('Reflector', (.82, .012, .009), .21)
lamp = finish('LED', (.88, .97, 1), .18)


def point(v):
    return Vector((v[0], -v[2], v[1]))


def attach(root, label, mat, bevel=0):
    obj = bpy.context.object
    obj.name = label
    obj.parent = root
    obj.data.materials.append(mat)
    if bevel:
        mod = obj.modifiers.new('Edge roll', 'BEVEL')
        mod.width = bevel
        mod.segments = 3
        obj.modifiers.new('Normals', 'WEIGHTED_NORMAL')
    return obj


def box(root, label, mat, center, dims, bevel=0):
    bpy.ops.mesh.primitive_cube_add(size=1, location=point(center))
    bpy.context.object.dimensions = (dims[0], dims[2], dims[1])
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    return attach(root, label, mat, bevel)


def rod(root, label, mat, start, end, radius, detail=12):
    a, b = point(start), point(end)
    bpy.ops.mesh.primitive_cylinder_add(vertices=detail, radius=radius, depth=(b-a).length,
                                       location=(a+b)/2, rotation=(b-a).to_track_quat('Z', 'Y').to_euler())
    obj = attach(root, label, mat)
    for face in obj.data.polygons:
        face.use_smooth = len(face.vertices) == 4


def shell(label, mat, sections, bevel=.025):
    # Each section defines longitudinal position, half-width, sill, roof and shoulder radius.
    vertices, faces = [], []
    for z, w, low, high, r in sections:
        start = len(vertices)
        for x, y, angle in [(w-r, low+r, -90), (w-r, high-r, 0),
                            (-w+r, high-r, 90), (-w+r, low+r, 180)]:
            for i in range(5):
                a = math.radians(angle + 22.5 * i)
                vertices.append(point((x + r*math.cos(a), y + r*math.sin(a), z)))
        if start:
            for i in range(20):
                j = (i+1) % 20
                faces.append((start+i-20, start+j-20, start+j, start+i))
    faces.extend([tuple(reversed(range(20))), tuple(range(start, start+20))])
    mesh = bpy.data.meshes.new(label)
    mesh.from_pydata(vertices, [], faces)
    mesh.update()
    obj = bpy.data.objects.new(label, mesh)
    bpy.context.collection.objects.link(obj)
    bpy.context.view_layer.objects.active = obj
    attach(cab, label, mat, bevel)


def axle(root, z, dual=True):
    rod(root, 'Axle', black, (-1,.51,z), (1,.51,z), .11)
    for side in (-1,1):
        def disc(name, mat, x, width, radius, y=.51, depth=z, segments=32):
            rod(root, name, mat, (side*(x-width/2),y,depth),
                (side*(x+width/2),y,depth), radius, segments)
        for x in ([.78,1.06] if dual else [1.04]):
            disc('Sidewall', tire, x, .247, .49)
            for offset in (-.086, 0, .086):
                disc('Tread band', tire, x+offset, .078, .51)
        disc('Rim lip', chrome, 1.16, .08, .311)
        disc('Wheel dish', steel, 1.202, .014, .265)
        disc('Hub', chrome, 1.221, .054, .12)
        for i in range(10):
            a = math.tau*i/10
            for name, mat, x, r, size in [('Vent', black, 1.212, .216, .038),
                                          ('Lug', chrome, 1.219, .146, .019)]:
                disc(name, mat, x, .021, size, .51+r*math.cos(a), z+r*math.sin(a), 8)


box(cab,'Frame',black,(0,.81,3.95),(1.18,.24,7.25),.04)
rod(cab,'Fifth wheel',black,(0,1.01,1.4),(0,1.19,1.4),.47,32)
for z in (.82,1.98,7.1):
    axle(cab,z,z<3)
shell('Sleeper',blue,[(3.32,1.14,1.16,3.92,.18),(3.55,1.2,1.12,4.02,.23),
                      (4.47,1.2,1.12,4.02,.23),(4.91,1.165,1.13,3.82,.23),
                      (5.43,1.11,1.18,3.36,.15),(5.7,1.09,1.18,3.26,.11)])
shell('Cab',blue,[(5.05,1.11,1.07,3.25,.12),(5.94,1.11,1.07,3.25,.12),
                 (6.23,1.08,1.07,2.37,.13)])
shell('Tapered hood',blue,[(6.09,1.02,1.17,2.34,.19),(6.45,.96,1.14,2.24,.21),
                           (7.53,.83,1.08,1.96,.18),(7.84,.775,1.06,1.91,.14)])
for name, mat, w, z in [('Seal',black,2.065,6.098),('Windshield',glass,1.995,6.118),
                         ('Center pillar',chrome,.035,6.138)]:
    box(cab,name,mat,(0,2.754,z),(w,.755 if name=='Seal' else .7,.045),.019).rotation_euler.x=-.318
box(cab,'Sun visor',blue,(0,3.16,6.076),(2.25,.1,.39),.046)
box(cab,'Grille bezel',chrome,(0,1.386,7.843),(1.45,1.04,.105),.05)
box(cab,'Intake',black,(0,1.385,7.899),(1.32,.92,.028),.012)
for i in range(-10,11):
    box(cab,'Vertical fin',chrome,(i*.062,1.39,7.92),(.019,.87,.022))
for y in (1.1,1.39,1.68):
    box(cab,'Grille bar',steel,(0,y,7.927),(1.34,.024,.024))
box(cab,'Bumper',chrome,(0,.622,7.806),(2.45,.39,.288),.064)
box(cab,'Lower intake',black,(0,.602,7.947),(1.19,.17,.006))
for i in range(-2,3):
    box(cab,'Roof marker',amber,(i*.41,3.23,6.048),(.109,.058,.16),.022)

for side in (-1,1):
    def detail(label, mat, x,y,z, w,h,d, b=0):
        return box(cab,label,mat,(side*x,y,z),(w,h,d),b)

    detail('Door seam',black,1.107,2.14,5.593,.017,1.97,1.068,.008)
    detail('Door panel',blue,1.121,2.14,5.593,.026,1.925,1.021,.012)
    detail('Quarter glass',glass,1.142,2.718,5.55,.019,.644,.847,.009)
    detail('Vent divider',chrome,1.155,2.716,5.82,.02,.65,.025)
    detail('Latch',chrome,1.156,2.18,5.255,.038,.06,.19,.015)
    detail('Sleeper window surround',black,1.201,2.907,4,.031,.57,.76,.014)
    detail('Sleeper glass',glass,1.218,2.907,4,.021,.485,.67,.01)
    detail('Accent stripe',white,1.203,1.79,4.004,.015,.068,.95)
    detail('Rear wheel guard',blue,1,1.092,1.4,.49,.095,2.28,.035)
    detail('Splash flap',black,.99,.554,.234,.505,.923,.05)
    for y in (2.45,2.96):
        rod(cab,'Mirror support',steel,(1.1*side,y,5.97),(1.436*side,y,5.83),.021)
    detail('Mirror housing',blue,1.432,2.699,5.858,.147,.622,.174,.058)
    detail('Mirror',chrome,1.432,2.699,5.773,.122,.536,.023,.01)
    rod(cab,'Tank',chrome,(side*.917,.823,3.444),(side*.917,.823,4.89),.318,32)
    for z in (3.68,4.68):
        rod(cab,'Tank strap',steel,(side*.917,.823,z),(side*.917,.823,z+.06),.329,32)
    for i in range(3):
        detail('Step',chrome,1.105-i*.044,.49+i*.238,5.55,.272,.073,.928,.021)
    rod(cab,'Exhaust',chrome,(side*1.191,.98,4.92),(side*1.191,3.988,4.92),.077,20)
    rod(cab,'Stack bore',black,(side*1.191,3.987,4.92),(side*1.191,3.992,4.92),.058,20)
    rod(cab,'Heat shield',steel,(side*1.191,1.28,4.92),(side*1.191,2.49,4.92),.113,20)
    for y in (1.43,1.78,2.13,2.4):
        rod(cab,'Shield band',chrome,(side*1.191,y,4.92),(side*1.191,y+.042,4.92),.12)
    vertices, faces = [], []
    for i in range(29):
        a = math.radians(-70 + 5*i)
        for x, r in ((.766,.568),(1.242,.568),(1.242,.705),(.766,.705)):
            vertices.append(point((side*x, .51+r*math.cos(a), 7.1+r*math.sin(a))))
        if i:
            for j in range(4):
                u, v = 4*i+j, 4*i+(j+1)%4
                faces.append((u-4,v-4,v,u))
    faces.extend([(3,2,1,0),(112,113,114,115)])
    mesh = bpy.data.meshes.new('Fender')
    mesh.from_pydata(vertices, [], faces if side>0 else [f[::-1] for f in faces])
    mesh.update()
    obj = bpy.data.objects.new('Wheel arch', mesh)
    bpy.context.collection.objects.link(obj)
    bpy.context.view_layer.objects.active = obj
    attach(cab,'Wheel arch',blue,.025)
    for i in range(5):
        detail('Hood vent',black,.953-.011*i,1.63,6.53+.086*i,.032,.282,.039,.012)
    for i in range(4):
        detail('Sill lamp',amber,1.141,1.289,5.21+.207*i,.018,.042,.088,.007)
    rod(cab,'Grab handle',chrome,(side*1.15,1.61,5.137),(side*1.15,2.41,5.137),.024)
    detail('Headlight pod',blue,.982,1.075,7.665,.505,.476,.455,.115)
    detail('Headlight bezel',black,.982,1.084,7.881,.457,.229,.059,.027)
    detail('Daylight strip',lamp,.981,1.153,7.919,.414,.038,.019)
    for x in (.881,1.047):
        rod(cab,'Projector',lamp,(side*x,1.041,7.903),(side*x,1.041,7.944),.065,16)
    detail('Turn signal',amber,1.164,1.05,7.916,.061,.116,.021)
    detail('Fog lamp',lamp,.94,.624,7.948,.234,.09,.012)
    rod(cab,'Wiper',black,(side*.87,2.425,6.25),(side*.18,2.55,6.215),.018)

box(van,'Insulated van',white,(0,2.632,-2.96),(2.50,2.86,9.80),.043)
box(van,'Underframe',black,(0,1.14,-3.12),(1.88,.153,9.38))
box(van,'Roof',steel,(0,4.078,-2.96),(2.56,.06,9.84),.018)
box(van,'ICC bar',chrome,(0,.51,-7.77),(2.42,.135,.11))
for z in (-6.39,-5.19):
    axle(van,z)
for side in (-1,1):
    box(van,'Landing gear',steel,(side*.86,.79,-.43),(.124,.72,.152))
    box(van,'Foot',black,(side*.86,.42,-.43),(.24,.046,.29))
    box(van,'Door',white,(side*.619,2.63,-7.878),(1.213,2.788,.069))
    box(van,'Underride support',steel,(side*.81,.853,-7.77),(.097,.617,.098))
    box(van,'Mud flap',black,(side*.94,.536,-6.998),(.572,.854,.04))
    for x in (.206, .994):
        rod(van,'Lock rod',steel,(side*x,1.28,-7.932),(side*x,3.964,-7.932),.017)
    for y in (1.51,2.29,3.07,3.81):
        box(van,'Hinge',steel,(side*1.129,y,-7.935),(.185,.087,.029))
    for y in (1.19,4.021):
        box(van,'Rail',chrome,(side*1.26,y,-2.96),(.06,.106,9.83))
    for i in range(24):
        z = -7.695 + i*.41
        box(van,'Rib',chrome,(side*1.25,2.612,z),(.031,2.756,.029))
        box(van,'Conspicuity tape',red if i%2 else white,(side*1.293,1.193,z),(.01,.061,.405))
        if i%4 == 0:
            box(van,'Clearance lamp',amber,(side*1.282,4.021,z),(.028,.067,.135))
    for x in (.85,1.015,1.18):
        rod(van,'Stop light',red,(side*x,.998,-7.86),(side*x,.998,-7.92),.063)

target = Path(sys.argv[-1]).resolve()
if target.suffix != '.glb':
    raise SystemExit('Supply a .glb output path')
bpy.ops.export_scene.gltf(filepath=str(target), export_format='GLB', export_yup=True,
                          export_apply=True, export_animations=False)
