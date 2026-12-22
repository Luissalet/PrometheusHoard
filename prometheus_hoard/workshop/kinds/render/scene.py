"""Runs inside Blender: opens the model, lights it and frames it (or uses the scene's own camera and lights), and renders with Cycles."""
import json
import math
import os
import sys

import addon_utils
import bmesh
import bpy

sys.path += [p for p in (os.environ.get("TALLER_BLENDER_PY"), "/usr/lib/python3/dist-packages") if p and os.path.isdir(p) and p not in sys.path]
from mathutils import Vector  # noqa: E402

spec = json.load(open(sys.argv[sys.argv.index("--") + 1], encoding="utf-8"))
addon_utils.enable("cycles")
path, ext = spec["model"], os.path.splitext(spec["model"])[1].lower()
if ext == ".blend":
    bpy.ops.wm.open_mainfile(filepath=path)
    addon_utils.enable("cycles")
else:
    bpy.ops.wm.read_factory_settings(use_empty=True)
    addon_utils.enable("cycles")
    if ext in (".glb", ".gltf"):
        addon_utils.enable("io_scene_gltf2")
        bpy.ops.import_scene.gltf(filepath=path)
    elif ext == ".fbx":
        addon_utils.enable("io_scene_fbx")
        bpy.ops.import_scene.fbx(filepath=path)
    elif ext == ".obj":
        bpy.ops.wm.obj_import(filepath=path)
    elif ext == ".ply":
        bpy.ops.wm.ply_import(filepath=path)
    else:
        addon_utils.enable("io_mesh_stl")
        bpy.ops.import_mesh.stl(filepath=path)
scene = bpy.context.scene
meshes = [o for o in scene.objects if o.type == "MESH" and not o.hide_render]
if not meshes:
    raise SystemExit("ERROR: there is nothing to render in " + os.path.basename(path))


def tidy(o):
    """A mesh whose normals disagree with its faces, or a triangle soup, comes out with black specks: it is joined and they are worked out again."""
    import numpy as np

    me = o.data
    if not me.has_custom_normals or len(me.polygons) < 100:
        return
    me.calc_normals_split()
    of_corner, of_face, begin = np.empty(len(me.loops) * 3, np.float32), np.empty(len(me.polygons) * 3, np.float32), np.empty(len(me.polygons), np.int32)
    me.loops.foreach_get("normal", of_corner)
    me.polygons.foreach_get("normal", of_face)
    me.polygons.foreach_get("loop_start", begin)
    against = (np.einsum("ij,ij->i", of_corner.reshape(-1, 3)[begin], of_face.reshape(-1, 3)) < 0).mean()
    if against < 0.01:
        return
    bpy.ops.object.select_all(action="DESELECT")
    bpy.context.view_layer.objects.active = o
    o.select_set(True)
    bpy.ops.mesh.customdata_custom_splitnormals_clear()
    bm = bmesh.new()
    bm.from_mesh(me)
    bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=max(me.vertices[0].co.length, 1e-3) * 1e-5)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    for f in bm.faces:
        f.smooth = True
    bm.to_mesh(me)
    bm.free()


def material(name, colour, rough=0.55):
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    b = m.node_tree.nodes["Principled BSDF"]
    b.inputs["Base Color"].default_value = (*colour, 1)
    b.inputs["Roughness"].default_value = rough
    return m


def light(name, where, size, power, target):
    data = bpy.data.lights.new(name, "AREA")
    data.energy, data.size = power * radius * radius, size * radius
    o = bpy.data.objects.new(name, data)
    o.location = centre + Vector(where) * radius * 1.4
    scene.collection.objects.link(o)
    aim(o, target)


def aim(o, target):
    c = o.constraints.new("TRACK_TO")
    c.target, c.track_axis, c.up_axis = target, "TRACK_NEGATIVE_Z", "UP_Y"


if ext != ".blend":
    for o in meshes:
        tidy(o)
if spec["clay"] or ext in (".stl", ".ply"):
    clay = material("clay", (0.62, 0.58, 0.53))
    for o in meshes:
        if not spec["clay"] and o.data.color_attributes:
            attr = clay.node_tree.nodes.new("ShaderNodeVertexColor")
            attr.layer_name = o.data.color_attributes[0].name
            clay.node_tree.links.new(attr.outputs["Color"], clay.node_tree.nodes["Principled BSDF"].inputs["Base Color"])
        o.data.materials.clear()
        o.data.materials.append(clay)
bpy.context.view_layer.update()
corners = [o.matrix_world @ Vector(c) for o in meshes for c in o.bound_box]
low, high = Vector([min(c[i] for c in corners) for i in range(3)]), Vector([max(c[i] for c in corners) for i in range(3)])
centre, radius = (low + high) / 2, max((high - low).length / 2, 1e-4)
own = ext == ".blend" and scene.camera is not None and spec["what"] != "turntable"
if not own:
    pivot = bpy.data.objects.new("pivot", None)
    pivot.location = centre
    scene.collection.objects.link(pivot)
    camera = bpy.data.objects.new("camera", bpy.data.cameras.new("camera"))
    camera.data.lens = 70
    camera.data.clip_start, camera.data.clip_end = radius / 100, radius * 200
    scene.collection.objects.link(camera)
    scene.camera = camera
    ratio = spec["width"] / spec["height"]
    wide = math.atan(18 / camera.data.lens)                    # half the angle of the long side; the short one is what limits
    half = math.atan(math.tan(wide) * min(ratio, 1 / ratio))
    distance, angle, lift = radius / math.sin(half) * 0.98, math.radians(-32), math.radians(16)
    camera.location = (distance * math.cos(lift) * math.sin(angle), -distance * math.cos(lift) * math.cos(angle), distance * math.sin(lift))
    camera.parent = pivot
    aim(camera, pivot)
    if not [o for o in scene.objects if o.type == "LIGHT"]:
        still = bpy.data.objects.new("centre", None)
        still.location = centre
        scene.collection.objects.link(still)
        light("key", (-1.6, -2.0, 2.2), 1.6, 330, still)
        light("fill", (2.4, -1.2, 0.8), 2.4, 90, still)
        light("rim", (0.8, 2.4, 1.9), 1.2, 260, still)
        world = scene.world or bpy.data.worlds.new("world")
        scene.world = world
        world.use_nodes = True
        world.node_tree.nodes["Background"].inputs[0].default_value = (0.045, 0.047, 0.05, 1)
        if not spec["transparent"]:
            floor, s = bpy.data.meshes.new("floor"), radius * 40
            floor.from_pydata([(-s, -s, 0), (s, -s, 0), (s, s, 0), (-s, s, 0)], [], [(0, 1, 2, 3)])
            f = bpy.data.objects.new("floor", floor)
            f.location = (centre.x, centre.y, low.z)
            floor.materials.append(material("floor", (0.055, 0.057, 0.06), 0.7))
            scene.collection.objects.link(f)
scene.render.engine = "CYCLES"
scene.cycles.device = "CPU"
scene.cycles.samples = spec["samples"]
scene.cycles.use_denoising = False
scene.cycles.use_adaptive_sampling = True
scene.cycles.adaptive_threshold = 0.012
for layer in scene.view_layers:
    layer.cycles.use_denoising = False
scene.render.resolution_x, scene.render.resolution_y, scene.render.resolution_percentage = spec["width"], spec["height"], 100
scene.render.film_transparent = spec["transparent"]
scene.render.use_persistent_data = True
scene.render.image_settings.file_format = "PNG"
scene.render.image_settings.color_mode = "RGBA" if spec["transparent"] else "RGB"
if spec["what"] == "still":
    scene.render.filepath = spec["out"]
    bpy.ops.render.render(write_still=True)
else:
    if spec["what"] == "turntable":
        scene.render.fps, scene.render.fps_base = 24, 1
        scene.frame_start, scene.frame_end = 1, max(2, round(spec["seconds"] * 24))
        pivot.rotation_euler = (0, 0, 0)
        pivot.keyframe_insert("rotation_euler", frame=1)
        pivot.rotation_euler = (0, 0, math.tau)
        pivot.keyframe_insert("rotation_euler", frame=scene.frame_end + 1)
        for curve in pivot.animation_data.action.fcurves:
            for k in curve.keyframe_points:
                k.interpolation = "LINEAR"
    print("FRAMES", scene.frame_end - scene.frame_start + 1, scene.render.fps / scene.render.fps_base, flush=True)
    scene.render.filepath = spec["out"]
    bpy.ops.render.render(animation=True)
print("RENDERED", flush=True)
