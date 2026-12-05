"""Sharp material previews (Properties → Material → Preview, quality "Sharp").

Blender's own preview job (`ID.asset_generate_preview()`) gives only 128 × 128 px – pixelated in a large
panel. This renders the material with EEVEE at the panel's real size instead: a temporary scene (camera,
three area lights, a grey world or the scene's world, one object shaped by `preview_render_type`) is built,
rendered with `render.render(scene=…, write_still=True)` into Qt Shell's own render slot (the user's render
slots stay), read back as a QImage and removed again – nothing is left in the .blend.

The render blocks Blender for its duration (the first one also compiles the material's shaders), so the
panel asks for it only after the edits pause.
"""
import math
import os
import tempfile

import bmesh
import bpy
from mathutils import Matrix, Vector
from PySide6 import QtCore, QtGui

from . import bridge

SCENE = ".Qt Shell material preview"
SLOT_NAME = "Qt Shell preview"      # the render slot the Qt previews render into (shared with the sequencer)
SETTINGS_KEY = "properties/preview_sharp"
MAX_SIZE = 1024


def sharp_enabled():
    """True when previews are rendered sharp (QSettings properties/preview_sharp, default off)."""
    v = QtCore.QSettings("QtShell", "QtShell").value(SETTINGS_KEY, False)
    return v in (True, "true", "1", 1)


def set_sharp(on):
    QtCore.QSettings("QtShell", "QtShell").setValue(SETTINGS_KEY, bool(on))


def _eevee_id():
    items = [e.identifier for e in bpy.types.RenderSettings.bl_rna.properties["engine"].enum_items]
    for ident in ("BLENDER_EEVEE", "BLENDER_EEVEE_NEXT"):
        if ident in items:
            return ident
    return items[0] if items else "BLENDER_EEVEE"


def _mesh(kind):
    """Preview geometry for a preview_render_type (types Blender builds from its own preview file – hair,
    shader ball, cloth, fluid – get a close stand-in)."""
    me = bpy.data.meshes.new(".qtshell_preview_mesh")
    bm = bmesh.new()
    smooth = True
    if kind == "CUBE":
        bmesh.ops.create_cube(bm, size=1.45)
        smooth = False
    elif kind == "FLAT":
        bmesh.ops.create_grid(bm, x_segments=1, y_segments=1, size=1.15)
        bmesh.ops.rotate(bm, verts=bm.verts, cent=(0, 0, 0),
                         matrix=Matrix.Rotation(math.radians(90), 3, "X"))
        smooth = False
    elif kind == "MONKEY":
        bmesh.ops.create_monkey(bm)
        bmesh.ops.subdivide_edges(bm, edges=bm.edges[:], cuts=1, use_grid_fill=True, smooth=0.5)
    elif kind == "CLOTH":
        bmesh.ops.create_grid(bm, x_segments=48, y_segments=48, size=1.1)
        for v in bm.verts:
            v.co.z = 0.12 * math.sin(v.co.x * 4.0) * math.cos(v.co.y * 3.0)
        bmesh.ops.rotate(bm, verts=bm.verts, cent=(0, 0, 0),
                         matrix=Matrix.Rotation(math.radians(70), 3, "X"))
    else:                                   # SPHERE, SHADERBALL, HAIR, FLUID …
        bmesh.ops.create_uvsphere(bm, u_segments=64, v_segments=32, radius=1.0)
    for f in bm.faces:
        f.smooth = smooth
    bm.to_mesh(me)
    bm.free()
    return me


def _look_at(ob, target):
    d = Vector(target) - ob.location
    ob.rotation_euler = d.to_track_quat("-Z", "Y").to_euler()


class _Scene:
    """The temporary preview scene; removed with everything in it by cleanup()."""

    def __init__(self, idb, size):
        self.ids = []
        sc = bpy.data.scenes.new(SCENE)
        self.scene = sc
        r = sc.render
        r.engine = _eevee_id()
        r.resolution_x = r.resolution_y = size
        r.resolution_percentage = 100
        r.film_transparent = True
        r.use_file_extension = True
        s = r.image_settings
        try:
            if hasattr(s, "media_type"):
                s.media_type = "IMAGE"
            s.file_format = "PNG"
            s.color_mode = "RGBA"
            s.color_depth = "8"
            s.compression = 0
        except Exception:
            pass
        ee = getattr(sc, "eevee", None)
        if ee is not None:
            for attr, val in (("taa_render_samples", 24), ("use_raytracing", True)):
                try:
                    setattr(ee, attr, val)
                except Exception:
                    pass
        user_scene = bpy.context.scene
        try:
            sc.view_settings.view_transform = user_scene.view_settings.view_transform
            sc.view_settings.look = user_scene.view_settings.look
        except Exception:
            pass
        # world: the scene's world when "World" is on (like Blender), else a soft grey studio
        if getattr(idb, "use_preview_world", False) and user_scene.world is not None:
            sc.world = user_scene.world
        else:
            w = bpy.data.worlds.new(".qtshell_preview_world")
            self.ids.append(w)
            try:
                w.use_nodes = True
                bg = w.node_tree.nodes.get("Background")
                if bg is not None:
                    bg.inputs["Color"].default_value = (0.18, 0.18, 0.18, 1.0)
                    bg.inputs["Strength"].default_value = 0.6
            except Exception:
                w.color = (0.18, 0.18, 0.18)
            sc.world = w
        # object
        kind = getattr(idb, "preview_render_type", "SPHERE")
        me = _mesh(kind)
        self.ids.append(me)
        me.materials.append(idb)
        ob = bpy.data.objects.new(".qtshell_preview_object", me)
        self.ids.insert(0, ob)
        if kind == "CUBE":
            ob.rotation_euler = (math.radians(-12), 0, math.radians(35))
        elif kind == "MONKEY":
            ob.rotation_euler = (0, 0, math.radians(-20))
            ob.scale = (0.95, 0.95, 0.95)
        sc.collection.objects.link(ob)
        # camera
        cd = bpy.data.cameras.new(".qtshell_preview_camera")
        cd.lens = 85
        cd.clip_start, cd.clip_end = 0.1, 100
        cam = bpy.data.objects.new(".qtshell_preview_camera", cd)
        self.ids[0:0] = [cam]
        self.ids.append(cd)
        cam.location = (0, -6.0, 2.0)
        _look_at(cam, (0, 0, 0))
        sc.collection.objects.link(cam)
        sc.camera = cam
        # lights: key, fill, rim
        for name, loc, power, sz in ((".qtshell_key", (-3.0, -4.0, 4.0), 650, 3.0),
                                     (".qtshell_fill", (4.5, -2.5, 0.5), 160, 4.0),
                                     (".qtshell_rim", (1.0, 4.5, 3.5), 350, 2.5)):
            ld = bpy.data.lights.new(name, "AREA")
            ld.energy = power
            ld.size = sz
            lo = bpy.data.objects.new(name, ld)
            lo.location = loc
            _look_at(lo, (0, 0, 0))
            sc.collection.objects.link(lo)
            self.ids[0:0] = [lo]
            self.ids.append(ld)

    def cleanup(self):
        try:
            bpy.data.scenes.remove(self.scene)
        except Exception:
            pass
        for idb in self.ids:            # objects first, then their data
            try:
                coll = {bpy.types.Object: bpy.data.objects, bpy.types.Mesh: bpy.data.meshes,
                        bpy.types.Camera: bpy.data.cameras, bpy.types.Light: bpy.data.lights,
                        bpy.types.World: bpy.data.worlds}
                for t, c in coll.items():
                    if isinstance(idb, t):
                        c.remove(idb)
                        break
            except Exception:
                pass


def _window():
    wm = bpy.context.window_manager
    return bpy.context.window or (wm.windows[0] if wm and len(wm.windows) else None)


def render(idb, size):
    """The material rendered sharp at size × size px (EEVEE) as a QImage, or None (rendering not possible
    right now – the caller falls back to Blender's own preview)."""
    if not isinstance(idb, bpy.types.Material) or bridge.is_rendering():
        return None
    size = max(64, min(MAX_SIZE, int(size)))
    path = os.path.join(tempfile.gettempdir(), f"qtshell_matpreview_{os.getpid()}.png")
    try:
        if os.path.exists(path):
            os.remove(path)
    except Exception:
        pass
    win = _window()
    if win is None:
        return None
    rr = bpy.data.images.get("Render Result")
    keep_slot = None
    tmp = None
    try:
        with bridge.quiet_updates():
            if rr is not None:
                slots = rr.render_slots
                keep_slot = slots.active_index
                mine = next((i for i, sl in enumerate(slots) if sl.name == SLOT_NAME), None)
                if mine is None:
                    slots.new(name=SLOT_NAME)
                    mine = len(slots) - 1
                slots.active_index = mine
            tmp = _Scene(idb, size)
            tmp.scene.render.filepath = path
            with bpy.context.temp_override(window=win):
                res = bpy.ops.render.render("EXEC_DEFAULT", write_still=True, scene=tmp.scene.name)
            if "FINISHED" not in res:
                return None
    except Exception as ex:
        bridge.log(f"Material preview: {ex}", "WARNING")
        return None
    finally:
        with bridge.quiet_updates():
            if tmp is not None:
                tmp.cleanup()
            if rr is not None and keep_slot is not None:
                try:
                    rr.render_slots.active_index = keep_slot
                except Exception:
                    pass
    if not os.path.exists(path):
        # Blender may have added a frame number
        d, base = os.path.split(path)
        stem = os.path.splitext(base)[0]
        cand = [f for f in os.listdir(d) if f.startswith(stem) and f.endswith(".png")]
        if not cand:
            return None
        path = os.path.join(d, sorted(cand)[-1])
    img = QtGui.QImage(path)
    try:
        os.remove(path)
    except Exception:
        pass
    return None if img.isNull() else img
