"""Drivers – an overview and editor of every driver / driven key of the scene (Blender's Drivers editor + Maya's
driven-key overview).

Left: everything that is driven, grouped by what it lives on (object, bone, object data, shape keys, material …):
the driven attribute, what drives it ("Ctrl · Translate Z", an expression …), how many driven keys its curve has and
its state (OK / invalid / muted) – driven attributes purple like in Blender, invalid red, muted grey.

Right, for the picked driver (Blender's Drivers editor):
  * the driver – type (Sum / Average / Min / Max / Expression), the expression, its variables (name, type, target
    object, bone, channel or data path, space) – everything editable; the current input and output values;
  * the driven-key curve (x = driver value, y = driven value): drag keys, double click adds a key, Del deletes,
    F frames, wheel zooms, MMB / Alt+MMB pans; tangents and Pre / Post Infinity like Maya; the keys as numbers below.
Buttons: Select Driver / Select Driven, Mute, Remove, Edit in Set Driven Key.

Everything is kept by name (owner path + data path + index) and resolved on every use – undo / redo safe.
Python: qt_shell.api.drivers().
"""
import math
import re
import traceback

import bpy
from PySide6 import QtCore, QtGui, QtWidgets

from . import bridge, theme, pytips, keymap
from .graph_editor import nice_step

PY = "import qt_shell\ndrv = qt_shell.api.drivers()\n"
DRIVEN_COLOR = "#b46cd6"
INVALID_COLOR = "#e06060"
MUTED_COLOR = "#7a7a7a"
DRIVER_TYPES = [("SUM", "Sum Values"), ("AVERAGE", "Averaged Value"), ("MIN", "Minimum Value"),
                ("MAX", "Maximum Value"), ("SCRIPTED", "Scripted Expression")]
VAR_TYPES = [("SINGLE_PROP", "Single Property"), ("TRANSFORMS", "Transform Channel"),
             ("ROTATION_DIFF", "Rotational Difference"), ("LOC_DIFF", "Distance"),
             ("CONTEXT_PROP", "Context Property")]
CHANNELS = [("LOC_X", "Translate X"), ("LOC_Y", "Translate Y"), ("LOC_Z", "Translate Z"),
            ("ROT_X", "Rotate X"), ("ROT_Y", "Rotate Y"), ("ROT_Z", "Rotate Z"), ("ROT_W", "Rotate W"),
            ("SCALE_X", "Scale X"), ("SCALE_Y", "Scale Y"), ("SCALE_Z", "Scale Z"), ("SCALE_AVG", "Scale Average")]
SPACES = [("TRANSFORM_SPACE", "Transform Space"), ("LOCAL_SPACE", "Local Space"), ("WORLD_SPACE", "World Space")]
TANGENTS = [("SPLINE", "Spline"), ("LINEAR", "Linear"), ("FLAT", "Flat"), ("STEPPED", "Stepped")]
INFINITY = [("CONSTANT", "Constant"), ("LINEAR", "Linear")]
EULER_MODES = {"XYZ", "XZY", "YXZ", "YZX", "ZXY", "ZYX"}
_CHAN = {"location": ("Translate", "XYZ"), "rotation_euler": ("Rotate", "XYZ"), "scale": ("Scale", "XYZ"),
         "rotation_quaternion": ("Rotate (quat)", "WXYZ"), "rotation_axis_angle": ("Rotate (axis-angle)", "WXYZ"),
         "delta_location": ("Delta Translate", "XYZ"), "delta_rotation_euler": ("Delta Rotate", "XYZ"),
         "delta_scale": ("Delta Scale", "XYZ"), "color": ("Color", "RGBA")}
_ROT_PROPS = {"rotation_euler", "delta_rotation_euler"}


# ---------------------------------------------------------------- finding drivers (kept by name)
def resolve_owner(ref):
    """ref = (bpy.data collection, name[, RNA path below]) → the ID (or embedded ID) or None."""
    try:
        coll = getattr(bpy.data, ref[0])
        idb = coll.get(ref[1])
        if idb is None:
            return None
        if len(ref) > 2 and ref[2]:
            idb = idb.path_resolve(ref[2])
        return idb
    except Exception:
        return None


def _owner_label(ref):
    sub = ref[2] if len(ref) > 2 else ""
    if ref[0] == "objects" and not sub:
        return ref[1]
    if ref[0] == "objects" and sub == "data.shape_keys":
        return f"{ref[1]} · Shape Keys"
    if ref[0] == "objects" and sub == "data":
        return f"{ref[1]} · Data"
    kind = {"materials": "Material", "scenes": "Scene", "worlds": "World"}.get(ref[0], ref[0].title())
    return f"{kind}: {ref[1]}" + (" · Nodes" if sub == "node_tree" else "")


def owners(only_selected=True):
    """[(ref, label)] of every ID that can hold drivers: objects (selected or all of the view layer), their data,
    shape keys, materials and node trees, the scene and its world."""
    out, seen = [], set()

    def add(ref, idb):
        if idb is None:
            return
        key = idb.as_pointer()
        if key in seen:
            return
        seen.add(key)
        out.append(ref)

    ctx = bpy.context
    try:
        obs = list(ctx.selected_objects) if only_selected else list(ctx.view_layer.objects)
        act = ctx.view_layer.objects.active
        if only_selected and act is not None and act not in obs:
            obs.insert(0, act)
    except Exception:
        obs = []
    for ob in obs:
        add(("objects", ob.name), ob)
        data = getattr(ob, "data", None)
        if data is not None:
            add(("objects", ob.name, "data"), data)
            if getattr(data, "shape_keys", None) is not None:
                add(("objects", ob.name, "data.shape_keys"), data.shape_keys)
        for slot in getattr(ob, "material_slots", ()):
            m = slot.material
            if m is not None:
                add(("materials", m.name), m)
                if m.node_tree is not None:
                    add(("materials", m.name, "node_tree"), m.node_tree)
    sc = ctx.scene
    add(("scenes", sc.name), sc)
    if sc.world is not None:
        add(("worlds", sc.world.name), sc.world)
        if sc.world.node_tree is not None:
            add(("worlds", sc.world.name, "node_tree"), sc.world.node_tree)
    return out


def driven_label(path, index):
    """('Rig : hand.L', 'Rotate Z') style names for a driven data path."""
    sub = None
    m = re.match(r'^pose\.bones\["((?:[^"\\]|\\.)*)"\]\.?(.*)$', path)
    if m:
        sub = m.group(1).replace('\\"', '"')
        path = m.group(2)
    m = re.match(r'^key_blocks\["((?:[^"\\]|\\.)*)"\]\.value$', path)
    if m:
        return sub, f"Shape: {m.group(1)}"
    m = re.match(r'^nodes\["((?:[^"\\]|\\.)*)"\]\.inputs\[(\d+|"[^"]*")\]\.default_value$', path)
    if m:
        return sub, f"{m.group(1)} · input {m.group(2).strip(chr(34))}" + (f" [{index}]" if index else "")
    if path.startswith('["'):
        return sub, path[2:-2]
    name, axes = _CHAN.get(path, (None, None))
    if name:
        return sub, f"{name} {axes[index] if index < len(axes) else index}"
    nice = path.rsplit(".", 1)[-1].replace("_", " ").title()
    return sub, nice + (f" [{index}]" if index else "")


_TRANSFORM_NAMES = dict(CHANNELS)


def describe_source(fc):
    """What drives it, short: 'Ctrl · Translate Z', 'Rig : hand · Rotate X', an expression …"""
    try:
        drv = fc.driver
        parts = []
        for v in drv.variables:
            t = v.targets[0]
            who = getattr(t.id, "name", "?")
            if v.type == "TRANSFORMS":
                if t.bone_target:
                    who += f" : {t.bone_target}"
                parts.append(f"{who} · {_TRANSFORM_NAMES.get(t.transform_type, t.transform_type)}")
            elif v.type == "SINGLE_PROP":
                _sub, lab = driven_label(t.data_path, 0) if t.data_path else (None, "?")
                parts.append(f"{who}{' : ' + _sub if _sub else ''} · {lab}")
            else:
                parts.append(f"{v.name} ({dict(VAR_TYPES).get(v.type, v.type)})")
        src = ", ".join(parts) or "(no variable)"
        if drv.type == "SCRIPTED":
            return f"{drv.expression}   [{src}]"
        if drv.type != "SUM" or len(parts) > 1:
            return f"{dict(DRIVER_TYPES).get(drv.type, drv.type)}: {src}"
        return src
    except Exception as ex:
        return f"? ({ex})"


def _rot_var(v):
    return v.type == "TRANSFORMS" and v.targets[0].transform_type.startswith("ROT") \
        or v.type == "ROTATION_DIFF"


def variable_value(v):
    """The current value of a driver variable (None when it can't be read here)."""
    try:
        t = v.targets[0]
        if v.type == "SINGLE_PROP":
            if t.id is None or not t.data_path:
                return None
            return float(t.id.path_resolve(t.data_path))
        if v.type == "TRANSFORMS":
            ob = t.id
            if ob is None:
                return None
            pb = ob.pose.bones.get(t.bone_target) if (t.bone_target and getattr(ob, "pose", None)) else None
            tt = t.transform_type
            if t.transform_space == "TRANSFORM_SPACE":
                src = pb if pb is not None else ob
                if tt.startswith("LOC"):
                    return float(src.location["XYZ".index(tt[-1])])
                if tt.startswith("SCALE"):
                    s = src.scale
                    return float((s[0] + s[1] + s[2]) / 3 if tt == "SCALE_AVG" else s["XYZ".index(tt[-1])])
                m = src.matrix_basis
            elif t.transform_space == "WORLD_SPACE":
                m = ob.matrix_world @ pb.matrix if pb is not None else ob.matrix_world
            else:
                m = pb.matrix if pb is not None else ob.matrix_local
            loc, rot, sc = m.decompose()
            if tt.startswith("LOC"):
                return float(loc["XYZ".index(tt[-1])])
            if tt.startswith("SCALE"):
                return float((sc[0] + sc[1] + sc[2]) / 3 if tt == "SCALE_AVG" else sc["XYZ".index(tt[-1])])
            if tt == "ROT_W":
                return float(rot.w)
            src = pb if pb is not None else ob
            if t.transform_space == "TRANSFORM_SPACE" and getattr(src, "rotation_mode", "") in EULER_MODES:
                return float(src.rotation_euler["XYZ".index(tt[-1])])
            mode = t.rotation_mode if t.rotation_mode not in ("AUTO", "QUATERNION", "SWING_TWIST_X",
                                                               "SWING_TWIST_Y", "SWING_TWIST_Z") else "XYZ"
            return float(rot.to_euler(mode)["XYZ".index(tt[-1])])
        if v.type == "LOC_DIFF":
            pts = []
            for t in v.targets[:2]:
                ob = t.id
                if ob is None:
                    return None
                pb = ob.pose.bones.get(t.bone_target) if (t.bone_target and getattr(ob, "pose", None)) else None
                m = ob.matrix_world @ pb.matrix if pb is not None else ob.matrix_world
                pts.append(m.translation)
            return float((pts[0] - pts[1]).length)
    except Exception:
        return None
    return None


def driver_input(fc):
    """The value the driver computes from its variables (x of the driven-key curve), or None."""
    try:
        drv = fc.driver
        vals = {}
        for v in drv.variables:
            vals[v.name] = variable_value(v)
        if drv.type == "SCRIPTED":
            if any(x is None for x in vals.values()):
                return None
            ns = {k: getattr(math, k) for k in dir(math) if not k.startswith("_")}
            ns.update(bpy.app.driver_namespace)
            ns.update(vals)
            return float(eval(drv.expression, {"__builtins__": {}}, ns))
        xs = [x for x in vals.values()]
        if not xs or any(x is None for x in xs):
            return None
        if drv.type == "SUM":
            return float(sum(xs))
        if drv.type == "AVERAGE":
            return float(sum(xs) / len(xs))
        if drv.type == "MIN":
            return float(min(xs))
        if drv.type == "MAX":
            return float(max(xs))
    except Exception:
        return None
    return None


def one_to_one(fc):
    """True for the curve Blender gives every new driver: keys (0, 0) and (1, 1), linear extrapolation – the output
    is simply the driver value, no driven keys made by the artist."""
    try:
        kps = fc.keyframe_points
        return (len(kps) == 2 and fc.extrapolation == "LINEAR" and not len(fc.modifiers)
                and tuple(kps[0].co) == (0.0, 0.0) and tuple(kps[1].co) == (1.0, 1.0))
    except Exception:
        return False


def key_count(fc):
    """Driven keys made by the artist (0 for a new driver's default 1:1 line)."""
    return 0 if one_to_one(fc) else len(fc.keyframe_points)


class Entry:
    """One driver, kept by name: owner ref + data path + array index."""

    def __init__(self, ref, path, index):
        self.ref = tuple(ref)
        self.path = path
        self.index = index

    def key(self):
        return (self.ref, self.path, self.index)

    def owner(self):
        return resolve_owner(self.ref)

    def fcurve(self):
        idb = self.owner()
        ad = getattr(idb, "animation_data", None) if idb is not None else None
        if ad is None:
            return None
        try:
            return ad.drivers.find(self.path, index=self.index)
        except Exception:
            return None

    def labels(self):
        """(group label, attribute label)."""
        sub, attr = driven_label(self.path, self.index)
        group = _owner_label(self.ref)
        if sub:
            group = f"{group} : {sub}"
        return group, attr

    def driven_rot(self):
        _sub, attr = driven_label(self.path, self.index)
        return attr.startswith("Rotate ") or attr.startswith("Delta Rotate ")

    def output(self):
        idb = self.owner()
        try:
            v = idb.path_resolve(self.path)
            try:
                return float(v[self.index])
            except TypeError:
                return float(v)
        except Exception:
            return None


def collect(only_selected=True, text=""):
    """[Entry] of every driver on the owners (filtered by text in the labels / source)."""
    flt = (text or "").lower().strip()
    out = []
    for ref in owners(only_selected):
        idb = resolve_owner(ref)
        ad = getattr(idb, "animation_data", None) if idb is not None else None
        if ad is None:
            continue
        for fc in ad.drivers:
            e = Entry(ref, fc.data_path, fc.array_index)
            if flt:
                g, a = e.labels()
                if flt not in g.lower() and flt not in a.lower() and flt not in describe_source(fc).lower():
                    continue
            out.append(e)
    return out


# ---------------------------------------------------------------- the curve editor
class CurveEdit(QtWidgets.QWidget):
    """The driven-key curve of a driver: x = driver value, y = driven value. Keys can be dragged, added (double
    click) and deleted (Del)."""
    key_selected = QtCore.Signal(int)

    def __init__(self, ed, parent=None):
        super().__init__(parent)
        self.ed = ed
        self.setMinimumSize(theme.px(220), theme.px(150))
        self.setFocusPolicy(QtCore.Qt.StrongFocus)
        self.setMouseTracking(True)
        self.x0, self.x1, self.y0, self.y1 = -1.0, 1.0, -1.0, 1.0
        self.sel = None
        self._drag = None
        self._framed_for = None
        self.setToolTip("Driven-key curve: x = driver value, y = driven value.\nDrag a key to move it, double click "
                        "to add a key, Del deletes the selected key, F frames, wheel zooms, MMB pans.")

    # coordinates
    def _m(self):
        return theme.px(10)

    def X(self, v):
        m = self._m()
        return m + (v - self.x0) / (self.x1 - self.x0) * (self.width() - 2 * m)

    def Y(self, v):
        m = self._m()
        return self.height() - m - (v - self.y0) / (self.y1 - self.y0) * (self.height() - 2 * m)

    def vx(self, x):
        m = self._m()
        return self.x0 + (x - m) / max(1, self.width() - 2 * m) * (self.x1 - self.x0)

    def vy(self, y):
        m = self._m()
        return self.y0 + (self.height() - m - y) / max(1, self.height() - 2 * m) * (self.y1 - self.y0)

    def frame(self):
        fc = self.ed.current_fcurve()
        xs, ys = [], []
        if fc is not None:
            for kp in fc.keyframe_points:
                xs.append(kp.co[0])
                ys.append(kp.co[1])
            x = driver_input(fc)
            if x is not None:
                xs.append(x)
            y = self.ed.current.output() if self.ed.current is not None else None
            if y is not None:
                ys.append(y)
        if not xs:
            xs, ys = [0.0, 1.0], [0.0, 1.0]
        lo, hi = min(xs), max(xs)
        if hi - lo < 1e-6:
            lo, hi = lo - 1, hi + 1
        pad = (hi - lo) * 0.15
        self.x0, self.x1 = lo - pad, hi + pad
        if fc is not None:
            try:
                ys += [fc.evaluate(self.x0 + (self.x1 - self.x0) * i / 40) for i in range(41)]
            except Exception:
                pass
        lo, hi = min(ys), max(ys)
        if hi - lo < 1e-6:
            lo, hi = lo - 1, hi + 1
        pad = (hi - lo) * 0.15
        self.y0, self.y1 = lo - pad, hi + pad
        self.update()

    def paintEvent(self, _ev):
        p = QtGui.QPainter(self)
        try:
            self._paint(p)
        except Exception:
            bridge.log("Drivers curve:\n" + traceback.format_exc(), "ERROR")
        finally:
            p.end()

    def _paint(self, p):
        W, H = self.width(), self.height()
        p.fillRect(self.rect(), QtGui.QColor("#262626"))
        f = p.font()
        f.setPixelSize(theme.fs(10))
        p.setFont(f)
        ed = self.ed
        fc = ed.current_fcurve()
        if fc is None:
            p.setPen(QtGui.QColor("#808080"))
            p.drawText(self.rect(), QtCore.Qt.AlignCenter, "Pick a driver on the left.")
            return
        if self._framed_for != ed.current.key():
            self._framed_for = ed.current.key()
            self.frame()
        fx, fy = ed.x_factor(), ed.y_factor()
        # grid
        p.setPen(QtGui.QColor(255, 255, 255, 18))
        sx = nice_step((self.x1 - self.x0) / max(1, W) * fx, theme.px(60)) / fx
        v = math.floor(self.x0 / sx) * sx
        while v <= self.x1:
            p.drawLine(QtCore.QPointF(self.X(v), 0), QtCore.QPointF(self.X(v), H))
            p.setPen(QtGui.QColor("#7a7a7a"))
            p.drawText(QtCore.QPointF(self.X(v) + 2, H - 3), f"{v * fx:g}")
            p.setPen(QtGui.QColor(255, 255, 255, 18))
            v += sx
        sy = nice_step((self.y1 - self.y0) / max(1, H) * fy, theme.px(36)) / fy
        v = math.floor(self.y0 / sy) * sy
        while v <= self.y1:
            p.drawLine(QtCore.QPointF(0, self.Y(v)), QtCore.QPointF(W, self.Y(v)))
            p.setPen(QtGui.QColor("#7a7a7a"))
            p.drawText(QtCore.QPointF(3, self.Y(v) - 2), f"{v * fy:g}")
            p.setPen(QtGui.QColor(255, 255, 255, 18))
            v += sy
        p.setPen(QtGui.QColor(255, 255, 255, 45))
        if self.x0 < 0 < self.x1:
            p.drawLine(QtCore.QPointF(self.X(0), 0), QtCore.QPointF(self.X(0), H))
        if self.y0 < 0 < self.y1:
            p.drawLine(QtCore.QPointF(0, self.Y(0)), QtCore.QPointF(W, self.Y(0)))
        # curve
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        path = QtGui.QPainterPath()
        for i in range(0, W + 2, 2):
            try:
                y = fc.evaluate(self.vx(i))
            except Exception:
                break
            pt = QtCore.QPointF(i, max(-1e5, min(1e5, self.Y(y))))
            path.moveTo(pt) if i == 0 else path.lineTo(pt)
        p.setPen(QtGui.QPen(QtGui.QColor(DRIVEN_COLOR), theme.px(1.8)))
        p.drawPath(path)
        r = theme.px(4)
        for i, kp in enumerate(fc.keyframe_points):
            pt = QtCore.QPointF(self.X(kp.co[0]), self.Y(kp.co[1]))
            p.setPen(QtGui.QPen(QtGui.QColor("#111111"), 1))
            p.setBrush(QtGui.QColor("#ffbe33") if i == self.sel else QtGui.QColor("#e8e8e8"))
            p.drawRect(QtCore.QRectF(pt.x() - r, pt.y() - r, 2 * r, 2 * r))
        # current input / output
        x = driver_input(fc)
        if x is not None:
            p.setPen(QtGui.QPen(QtGui.QColor("#e04a4a"), 1, QtCore.Qt.DashLine))
            p.drawLine(QtCore.QPointF(self.X(x), 0), QtCore.QPointF(self.X(x), H))
            y = ed.current.output()
            if y is not None:
                p.setPen(QtCore.Qt.NoPen)
                p.setBrush(QtGui.QColor("#e04a4a"))
                p.drawEllipse(QtCore.QPointF(self.X(x), self.Y(y)), r, r)
        p.setRenderHint(QtGui.QPainter.Antialiasing, False)
        if not key_count(fc):
            p.setPen(QtGui.QColor("#9a9a9a"))
            p.drawText(QtCore.QRectF(0, 0, W, theme.px(20)), QtCore.Qt.AlignCenter,
                       "No driven keys – output = driver value (double click adds a key)")

    def _hit(self, pos):
        fc = self.ed.current_fcurve()
        if fc is None:
            return None
        best, bd = None, theme.px(8)
        for i, kp in enumerate(fc.keyframe_points):
            d = abs(self.X(kp.co[0]) - pos.x()) + abs(self.Y(kp.co[1]) - pos.y())
            if d < bd:
                best, bd = i, d
        return best

    def mousePressEvent(self, ev):
        self.setFocus()
        pos = ev.position()
        if ev.button() == QtCore.Qt.MiddleButton or (ev.button() == QtCore.Qt.LeftButton and
                                                     ev.modifiers() & QtCore.Qt.AltModifier):
            self._drag = {"mode": "pan", "start": pos, "view": (self.x0, self.x1, self.y0, self.y1)}
            return
        if ev.button() != QtCore.Qt.LeftButton:
            return
        i = self._hit(pos)
        self.sel = i
        self.key_selected.emit(-1 if i is None else i)
        if i is not None:
            fc = self.ed.current_fcurve()
            kp = fc.keyframe_points[i]
            self._drag = {"mode": "key", "index": i, "start": pos, "co": tuple(kp.co),
                          "hl": tuple(kp.handle_left), "hr": tuple(kp.handle_right),
                          "gen": bridge.Flags.reload_count, "moved": False}
        self.update()

    def mouseMoveEvent(self, ev):
        d = self._drag
        if d is None:
            self.setCursor(QtCore.Qt.PointingHandCursor if self._hit(ev.position()) is not None
                           else QtCore.Qt.ArrowCursor)
            return
        pos = ev.position()
        if d["mode"] == "pan":
            x0, x1, y0, y1 = d["view"]
            dx = (pos.x() - d["start"].x()) / max(1, self.width()) * (x1 - x0)
            dy = (pos.y() - d["start"].y()) / max(1, self.height()) * (y1 - y0)
            self.x0, self.x1, self.y0, self.y1 = x0 - dx, x1 - dx, y0 + dy, y1 + dy
            self.update()
            return
        if d["gen"] != bridge.Flags.reload_count:        # an undo freed the curve under the drag
            self._drag = None
            self.ed.refresh(force=True)
            return
        fc = self.ed.current_fcurve()
        if fc is None or d["index"] >= len(fc.keyframe_points):
            self._drag = None
            return
        nx = self.vx(pos.x())
        ny = self.vy(pos.y())
        if ev.modifiers() & QtCore.Qt.ShiftModifier:      # Shift: only along the bigger move
            if abs(pos.x() - d["start"].x()) > abs(pos.y() - d["start"].y()):
                ny = d["co"][1]
            else:
                nx = d["co"][0]
        dx, dy = nx - d["co"][0], ny - d["co"][1]
        kp = fc.keyframe_points[d["index"]]
        kp.co = (nx, ny)
        kp.handle_left = (d["hl"][0] + dx, d["hl"][1] + dy)
        kp.handle_right = (d["hr"][0] + dx, d["hr"][1] + dy)
        d["moved"] = True
        self.ed._live()
        self.update()

    def mouseReleaseEvent(self, ev):
        d = self._drag
        self._drag = None
        if d and d["mode"] == "key" and d["moved"] and d["gen"] == bridge.Flags.reload_count:
            fc = self.ed.current_fcurve()
            if fc is not None:
                fc.update()
                # the dragged key may have changed its index while sorting: select it by position
                self.sel = min(range(len(fc.keyframe_points)), key=lambda k: abs(fc.keyframe_points[k].co[0] -
                                                                                      self.vx(ev.position().x())),
                               default=None)
            self.ed.after_edit("Move Driven Key")

    def mouseDoubleClickEvent(self, ev):
        if ev.button() == QtCore.Qt.LeftButton and self._hit(ev.position()) is None:
            self.ed.insert_key(self.vx(ev.position().x()), self.vy(ev.position().y()))

    def wheelEvent(self, ev):
        s = 0.85 ** (ev.angleDelta().y() / 120.0)
        pos = ev.position()
        cx, cy = self.vx(pos.x()), self.vy(pos.y())
        if not ev.modifiers() & QtCore.Qt.ControlModifier:      # Ctrl: only the driver axis
            self.y0, self.y1 = cy + (self.y0 - cy) * s, cy + (self.y1 - cy) * s
        if not ev.modifiers() & QtCore.Qt.ShiftModifier:        # Shift: only the driven axis
            self.x0, self.x1 = cx + (self.x0 - cx) * s, cx + (self.x1 - cx) * s
        self.update()

    def event(self, ev):
        if ev.type() == QtCore.QEvent.ShortcutOverride and self.ed.owns_key(ev):
            ev.accept()
            return True
        return super().event(ev)

    def keyPressEvent(self, ev):
        if not self.ed.handle_key(ev):
            super().keyPressEvent(ev)


# ---------------------------------------------------------------- the editor
class DriversEditor(QtWidgets.QWidget):
    """The Drivers dock (Window → Drivers)."""

    def __init__(self, hub, parent=None):
        super().__init__(parent)
        self.hub = hub
        self.only_selected = True
        self.text_filter = ""
        self.entries = []
        self.current = None             # Entry
        self._sig = None
        self._var_sig = None
        self._building = False
        self.setStyleSheet(theme.hover_qss() + theme.field_hover_qss())
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(self._build_bar())
        split = QtWidgets.QSplitter(QtCore.Qt.Horizontal, self)
        lay.addWidget(split, 1)

        self.tree = QtWidgets.QTreeWidget(split)
        self.tree.setHeaderLabels(["Driven", "Driver", "Keys", "State"])
        self.tree.setRootIsDecorated(True)
        self.tree.setUniformRowHeights(True)
        self.tree.setToolTip("Everything driven: purple = driven, red = invalid driver, grey = muted.\n"
                             "Double click: select the driven object / bone in the 3D view.")
        self.tree.itemSelectionChanged.connect(self._tree_selected)
        self.tree.itemDoubleClicked.connect(lambda *_a: self.select_in_scene("driven"))
        self.tree.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._tree_menu)
        hh = self.tree.header()
        hh.setStretchLastSection(False)
        hh.setSectionResizeMode(0, QtWidgets.QHeaderView.Interactive)
        hh.setSectionResizeMode(1, QtWidgets.QHeaderView.Stretch)
        hh.setSectionResizeMode(2, QtWidgets.QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(3, QtWidgets.QHeaderView.ResizeToContents)
        self.tree.setColumnWidth(0, theme.px(200))
        split.addWidget(self.tree)

        right = QtWidgets.QWidget(split)
        rl = QtWidgets.QVBoxLayout(right)
        rl.setContentsMargins(theme.px(4), theme.px(2), theme.px(4), theme.px(2))
        rl.setSpacing(theme.px(4))
        self.title = QtWidgets.QLabel("–", right)
        self.title.setStyleSheet(f"font-weight: bold; color: {DRIVEN_COLOR};")
        rl.addWidget(self.title)
        # driver settings
        g = QtWidgets.QGridLayout()
        g.addWidget(QtWidgets.QLabel("Type", right), 0, 0)
        self.type_combo = QtWidgets.QComboBox(right)
        for tid, label in DRIVER_TYPES:
            self.type_combo.addItem(label, tid)
        self.type_combo.setToolTip("How the variables are combined (Blender's driver type)")
        self.type_combo.activated.connect(lambda _i: self.set_type(self.type_combo.currentData()))
        pytips.tag(self.type_combo, PY + "drv.set_type('AVERAGE')   # SUM, AVERAGE, MIN, MAX, SCRIPTED")
        g.addWidget(self.type_combo, 0, 1)
        g.addWidget(QtWidgets.QLabel("Expression", right), 1, 0)
        self.expr_edit = QtWidgets.QLineEdit(right)
        self.expr_edit.setToolTip("Python expression of a Scripted Expression driver – the variables by name, math "
                                  "functions (sin, radians …)")
        self.expr_edit.editingFinished.connect(lambda: self.set_expression(self.expr_edit.text()))
        pytips.tag(self.expr_edit, PY + "drv.set_expression('var * 2')")
        g.addWidget(self.expr_edit, 1, 1)
        self.values = QtWidgets.QLabel("", right)
        self.values.setStyleSheet("color: #b0b0b0;")
        g.addWidget(self.values, 2, 0, 1, 2)
        rl.addLayout(g)
        # variables
        vh = QtWidgets.QHBoxLayout()
        vh.addWidget(QtWidgets.QLabel("Variables", right))
        vh.addStretch(1)
        b = QtWidgets.QToolButton(right)
        b.setText("+ Variable")
        b.setToolTip("Add a variable (a Transform Channel of the active object)")
        b.clicked.connect(lambda _c=False: self.add_variable())
        pytips.tag(b, PY + "drv.add_variable('TRANSFORMS')")
        vh.addWidget(b)
        b = QtWidgets.QToolButton(right)
        b.setText("− Variable")
        b.setToolTip("Remove the selected variable")
        b.clicked.connect(lambda _c=False: self.remove_variable())
        pytips.tag(b, PY + "drv.remove_variable(0)")
        vh.addWidget(b)
        rl.addLayout(vh)
        self.var_table = QtWidgets.QTableWidget(0, 6, right)
        self.var_table.setHorizontalHeaderLabels(["Name", "Type", "Object", "Bone", "Channel / Path", "Space"])
        self.var_table.verticalHeader().setVisible(False)
        self.var_table.horizontalHeader().setStretchLastSection(True)
        self.var_table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.var_table.setMaximumHeight(theme.px(110))
        rl.addWidget(self.var_table)
        # curve + keys
        ch = QtWidgets.QHBoxLayout()
        ch.addWidget(QtWidgets.QLabel("Driven keys", right))
        ch.addStretch(1)
        ch.addWidget(QtWidgets.QLabel("Tangents", right))
        self.tan_combo = QtWidgets.QComboBox(right)
        for tid, label in TANGENTS:
            self.tan_combo.addItem(label, tid)
        self.tan_combo.setToolTip("Tangents of the selected key (all keys when none is selected)")
        self.tan_combo.activated.connect(lambda _i: self.set_tangents(self.tan_combo.currentData()))
        pytips.tag(self.tan_combo, PY + "drv.set_tangents('LINEAR')   # SPLINE, LINEAR, FLAT, STEPPED")
        ch.addWidget(self.tan_combo)
        ch.addWidget(QtWidgets.QLabel("Infinity", right))
        self.inf_combo = QtWidgets.QComboBox(right)
        for iid, label in INFINITY:
            self.inf_combo.addItem(label, iid)
        self.inf_combo.setToolTip("Before the first / after the last key (Maya's Pre / Post Infinity)")
        self.inf_combo.activated.connect(lambda _i: self.set_infinity(self.inf_combo.currentData()))
        pytips.tag(self.inf_combo, PY + "drv.set_infinity('LINEAR')   # CONSTANT, LINEAR")
        ch.addWidget(self.inf_combo)
        b = QtWidgets.QToolButton(right)
        b.setText("⤢")
        keymap.tip(b, "Frame the curve ({drv.frame})")
        b.clicked.connect(lambda _c=False: self.curve.frame())
        pytips.tag(b, PY + "drv.frame()")
        ch.addWidget(b)
        rl.addLayout(ch)
        cs = QtWidgets.QSplitter(QtCore.Qt.Horizontal, right)
        self.key_table = QtWidgets.QTableWidget(0, 2, cs)
        self.key_table.setHorizontalHeaderLabels(["Driver", "Driven"])
        self.key_table.verticalHeader().setVisible(False)
        self.key_table.horizontalHeader().setStretchLastSection(True)
        self.key_table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.key_table.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
        self.key_table.verticalHeader().setDefaultSectionSize(theme.px(20))
        self.key_table.setToolTip("The driven keys as numbers – double click to type (rotations in degrees)")
        self.key_table.itemChanged.connect(self._key_edited)
        self.key_table.itemSelectionChanged.connect(self._key_row_selected)
        self.curve = CurveEdit(self, cs)
        self.curve.key_selected.connect(self._curve_key_selected)
        cs.addWidget(self.key_table)
        cs.addWidget(self.curve)
        cs.setSizes([theme.px(170), theme.px(420)])
        rl.addWidget(cs, 1)
        split.addWidget(right)
        split.setSizes([theme.px(430), theme.px(560)])

        hub.data_changed.connect(self._changed)
        hub.selection_changed.connect(self._changed)
        hub.frame_changed.connect(lambda _f: self._changed())
        hub.file_loaded.connect(lambda: self.refresh(force=True))
        if hasattr(hub, "undo_done"):
            hub.undo_done.connect(lambda: self.refresh(force=True))
        self._show_driver()

    def _build_bar(self):
        from . import hscroll
        bar = QtWidgets.QWidget(self)
        row = QtWidgets.QHBoxLayout(bar)
        row.setContentsMargins(theme.px(4), theme.px(2), theme.px(4), theme.px(2))
        row.setSpacing(theme.px(3))

        def btn(text, tip, fn, py, checkable=False):
            b = QtWidgets.QToolButton(bar)
            b.setText(text)
            b.setCheckable(checkable)
            b.setToolTip(tip)
            pytips.tag(b, py)
            b.clicked.connect(fn)
            row.addWidget(b)
            return b

        self.only_btn = btn("◉ Only Selected", "Only the drivers of the selected objects (their data, shape keys and "
                            "materials). Off: every object of the scene.", lambda on: self.set_only_selected(on),
                            PY + "drv.set_only_selected(False)", True)
        self.only_btn.setChecked(True)
        self.filter_edit = QtWidgets.QLineEdit(bar)
        self.filter_edit.setPlaceholderText("Filter…")
        self.filter_edit.setClearButtonEnabled(True)
        self.filter_edit.setFixedWidth(theme.px(140))
        self.filter_edit.setToolTip("Show only drivers whose driven attribute, owner or driver contains this text")
        self.filter_edit.textChanged.connect(self.set_filter)
        pytips.tag(self.filter_edit, PY + "drv.set_filter('Rotate')")
        row.addWidget(self.filter_edit)
        f = QtWidgets.QFrame(bar)
        f.setFrameShape(QtWidgets.QFrame.VLine)
        row.addWidget(f)
        btn("Select Driver", "Select the object / bone the picked driver reads", lambda: self.select_in_scene("driver"),
            PY + "drv.select_in_scene('driver')")
        btn("Select Driven", "Select the driven object / bone", lambda: self.select_in_scene("driven"),
            PY + "drv.select_in_scene('driven')")
        self.mute_btn = btn("Mute", "Turn the picked driver off / on (the attribute keeps its value)",
                            lambda: self.set_mute(None), PY + "drv.set_mute(True)")
        btn("Remove", "Remove the picked driver (the attribute keeps its current value)", lambda: self.remove_driver(),
            PY + "drv.remove_driver()")
        btn("Edit in Set Driven Key", "Open the Set Driven Key window with this driver and driven attribute loaded",
            lambda: self.edit_in_set_driven_key(), PY + "drv.edit_in_set_driven_key()")
        btn("Set Driven Key…", "Open the Set Driven Key window to make new driven keys",
            lambda: self.window().show_set_driven_key(), "import qt_shell\nqt_shell.api.set_driven_key()")
        self.count = QtWidgets.QLabel("", bar)
        self.count.setStyleSheet("color: #9a9a9a;")
        row.addWidget(self.count)
        row.addStretch(1)
        return hscroll.wrap(bar, self)

    # --- refresh
    def _changed(self):
        if self.isVisible() and not self.curve._drag:
            QtCore.QTimer.singleShot(0, self, self.refresh)

    def showEvent(self, ev):
        super().showEvent(ev)
        QtCore.QTimer.singleShot(0, self, lambda: self.refresh(force=True))

    def refresh(self, force=False):
        """Reads the drivers again (the list is rebuilt only when it changed; values / states always)."""
        try:
            entries = collect(self.only_selected, self.text_filter)
        except Exception:
            bridge.log("Drivers:\n" + traceback.format_exc(), "ERROR")
            entries = []
        sig = tuple(e.key() for e in entries)
        if force or sig != self._sig:
            self._sig = sig
            self.entries = entries
            self._rebuild_tree()
        self._update_states()
        self._show_driver()

    def _rebuild_tree(self):
        self._building = True
        try:
            keep = self.current.key() if self.current is not None else None
            self.tree.clear()
            groups = {}
            for e in self.entries:
                glabel, alabel = e.labels()
                g = groups.get(glabel)
                if g is None:
                    g = QtWidgets.QTreeWidgetItem(self.tree, [glabel, "", "", ""])
                    f = g.font(0)
                    f.setBold(True)
                    g.setFont(0, f)
                    g.setExpanded(True)
                    groups[glabel] = g
                it = QtWidgets.QTreeWidgetItem(g, [alabel, "", "", ""])
                it.setData(0, QtCore.Qt.UserRole, e)
                if keep == e.key():
                    it.setSelected(True)
                    self.tree.setCurrentItem(it)
            if keep is not None and not any(e.key() == keep for e in self.entries):
                self.current = None
            if self.current is None and self.entries:
                first = self.tree.topLevelItem(0).child(0) if self.tree.topLevelItemCount() else None
                if first is not None:
                    first.setSelected(True)
                    self.tree.setCurrentItem(first)
                    self.current = first.data(0, QtCore.Qt.UserRole)
            n = len(self.entries)
            self.count.setText(f"{n} driver{'s' if n != 1 else ''}" + (" (selection)" if self.only_selected else ""))
        finally:
            self._building = False

    def _update_states(self):
        it = QtWidgets.QTreeWidgetItemIterator(self.tree)
        while it.value():
            item = it.value()
            e = item.data(0, QtCore.Qt.UserRole)
            if isinstance(e, Entry):
                fc = e.fcurve()
                if fc is None:
                    item.setText(3, "gone")
                else:
                    n = key_count(fc)
                    item.setText(1, describe_source(fc))
                    item.setText(2, str(n) if n else ("1:1" if one_to_one(fc) else "–"))
                    item.setToolTip(2, f"{n} driven keys" if n else
                                    "No driven keys – the output is the driver value (Blender's default line)")
                    ok = fc.driver.is_valid
                    state = "muted" if fc.mute else ("OK" if ok else "invalid")
                    item.setText(3, state)
                    col = QtGui.QColor(MUTED_COLOR if fc.mute else (DRIVEN_COLOR if ok else INVALID_COLOR))
                    for c in range(4):
                        item.setForeground(c, col if c != 1 else QtGui.QColor("#d0d0d0"))
                    item.setToolTip(0, f"{e.path}[{e.index}] on {_owner_label(e.ref)}")
                    item.setToolTip(1, describe_source(fc))
            it += 1

    def _tree_selected(self):
        if self._building:
            return
        items = self.tree.selectedItems()
        e = items[0].data(0, QtCore.Qt.UserRole) if items else None
        if isinstance(e, Entry):
            self.current = e
            self.curve.sel = None
            self.curve._framed_for = None
            self._var_sig = None
            self._building = True
            self.key_table.setRowCount(0)        # fresh rows for the new driver
            self._building = False
            self._show_driver()

    def _tree_menu(self, pos):
        m = QtWidgets.QMenu(self)
        m.addAction("Select Driver", lambda: self.select_in_scene("driver"))
        m.addAction("Select Driven", lambda: self.select_in_scene("driven"))
        m.addSeparator()
        m.addAction("Mute / Unmute", lambda: self.set_mute(None))
        m.addAction("Remove Driver", self.remove_driver)
        m.addAction("Edit in Set Driven Key", self.edit_in_set_driven_key)
        m.addSeparator()
        m.addAction("Expand All", self.tree.expandAll)
        m.addAction("Collapse All", self.tree.collapseAll)
        m.exec(self.tree.viewport().mapToGlobal(pos))
        m.deleteLater()

    # --- the picked driver
    def current_fcurve(self):
        return self.current.fcurve() if self.current is not None else None

    def _first_var(self, fc):
        try:
            return fc.driver.variables[0] if len(fc.driver.variables) == 1 else None
        except Exception:
            return None

    def x_factor(self):
        fc = self.current_fcurve()
        v = self._first_var(fc) if fc is not None else None
        return 180.0 / math.pi if (v is not None and _rot_var(v) and fc.driver.type != "SCRIPTED") else 1.0

    def y_factor(self):
        return 180.0 / math.pi if (self.current is not None and self.current.driven_rot()) else 1.0

    def _fmt(self, v, fac):
        if v is None:
            return "–"
        v *= fac
        return f"{v:.4f}".rstrip("0").rstrip(".") if abs(v) < 1e6 else f"{v:.5g}"

    def _show_driver(self):
        fc = self.current_fcurve()
        en = fc is not None
        for w in (self.type_combo, self.expr_edit, self.var_table, self.key_table, self.tan_combo, self.inf_combo):
            w.setEnabled(en)
        if not en:
            self.title.setText("No driver picked" if not self.entries else "–")
            self.values.setText("")
            self.var_table.setRowCount(0)
            self.key_table.setRowCount(0)
            self.curve.update()
            return
        g, a = self.current.labels()
        self.title.setText(f"{g}  ›  {a}")
        drv = fc.driver
        i = self.type_combo.findData(drv.type)
        if i >= 0 and self.type_combo.currentIndex() != i:
            self.type_combo.setCurrentIndex(i)
        if not self.expr_edit.hasFocus():
            self.expr_edit.setText(drv.expression)
        self.expr_edit.setEnabled(drv.type == "SCRIPTED")
        x = driver_input(fc)
        y = self.current.output()
        state = "" if drv.is_valid else "   ⚠ invalid – check the variables"
        if fc.mute:
            state += "   (muted)"
        self.values.setText(f"Driver value: {self._fmt(x, self.x_factor())}    →    Driven value: "
                            f"{self._fmt(y, self.y_factor())}{state}")
        self.values.setStyleSheet(f"color: {INVALID_COLOR};" if not drv.is_valid else "color: #b0b0b0;")
        self.mute_btn.setText("Unmute" if fc.mute else "Mute")
        i = self.inf_combo.findData(fc.extrapolation)
        if i >= 0:
            self.inf_combo.setCurrentIndex(i)
        self._fill_vars(fc)
        self._fill_keys(fc)
        self.curve.update()

    def _var_signature(self, fc):
        try:
            out = [fc.driver.type, self.current.key()]
            for v in fc.driver.variables:
                t = v.targets[0]
                out.append((v.name, v.type, getattr(t.id, "name", None), t.bone_target, t.transform_type,
                            t.transform_space, t.data_path, t.id_type))
            return tuple(out)
        except Exception:
            return None

    def _fill_vars(self, fc):
        sig = self._var_signature(fc)
        if sig == self._var_sig:
            return
        self._var_sig = sig
        t = self.var_table
        t.setRowCount(0)
        obs = sorted(o.name for o in bpy.data.objects)
        for r, v in enumerate(fc.driver.variables):
            t.insertRow(r)
            tg = v.targets[0]
            name = QtWidgets.QLineEdit(v.name, t)
            name.editingFinished.connect(lambda r=r, w=name: self.set_variable(r, name=w.text()))
            t.setCellWidget(r, 0, name)
            ty = QtWidgets.QComboBox(t)
            for vid, label in VAR_TYPES:
                ty.addItem(label, vid)
            ty.setCurrentIndex(max(0, ty.findData(v.type)))
            ty.activated.connect(lambda _i, r=r, w=ty: self.set_variable(r, type=w.currentData()))
            t.setCellWidget(r, 1, ty)
            if v.type in ("SINGLE_PROP", "TRANSFORMS", "ROTATION_DIFF", "LOC_DIFF"):
                ob = QtWidgets.QComboBox(t)
                ob.addItem("–", "")
                if v.type == "SINGLE_PROP" and tg.id_type != "OBJECT":
                    ob.addItem(getattr(tg.id, "name", "–"), getattr(tg.id, "name", ""))
                    ob.setCurrentIndex(1 if tg.id is not None else 0)
                    ob.setEnabled(False)
                    ob.setToolTip(f"{tg.id_type.title()} datablock")
                else:
                    for n in obs:
                        ob.addItem(n, n)
                    ob.setCurrentIndex(max(0, ob.findData(getattr(tg.id, "name", ""))))
                    ob.activated.connect(lambda _i, r=r, w=ob: self.set_variable(r, target=w.currentData()))
                t.setCellWidget(r, 2, ob)
            if v.type in ("TRANSFORMS", "ROTATION_DIFF", "LOC_DIFF"):
                bone = QtWidgets.QComboBox(t)
                bone.addItem("–", "")
                arm = tg.id if getattr(tg.id, "type", "") == "ARMATURE" else None
                if arm is not None:
                    for b in arm.data.bones:
                        bone.addItem(b.name, b.name)
                bone.setCurrentIndex(max(0, bone.findData(tg.bone_target)))
                bone.setEnabled(arm is not None)
                bone.activated.connect(lambda _i, r=r, w=bone: self.set_variable(r, bone=w.currentData()))
                t.setCellWidget(r, 3, bone)
            if v.type == "TRANSFORMS":
                chn = QtWidgets.QComboBox(t)
                for cid, label in CHANNELS:
                    chn.addItem(label, cid)
                chn.setCurrentIndex(max(0, chn.findData(tg.transform_type)))
                chn.activated.connect(lambda _i, r=r, w=chn: self.set_variable(r, channel=w.currentData()))
                t.setCellWidget(r, 4, chn)
                sp = QtWidgets.QComboBox(t)
                for sid, label in SPACES:
                    sp.addItem(label, sid)
                sp.setCurrentIndex(max(0, sp.findData(tg.transform_space)))
                sp.activated.connect(lambda _i, r=r, w=sp: self.set_variable(r, space=w.currentData()))
                t.setCellWidget(r, 5, sp)
            elif v.type == "SINGLE_PROP":
                pe = QtWidgets.QLineEdit(tg.data_path, t)
                pe.setToolTip("RNA path from the target, e.g. location[2], [\"prop\"], pose.bones[\"b\"][\"prop\"]")
                pe.editingFinished.connect(lambda r=r, w=pe: self.set_variable(r, path=w.text()))
                t.setCellWidget(r, 4, pe)
            else:
                t.setItem(r, 4, QtWidgets.QTableWidgetItem("(edit in Blender's Drivers editor)"))
        t.resizeColumnsToContents()
        t.setColumnWidth(4, max(t.columnWidth(4), theme.px(170)))

    def _fill_keys(self, fc):
        self._building = True
        try:
            sel = self.curve.sel
            n = len(fc.keyframe_points)
            if self.key_table.rowCount() != n:
                self.key_table.setRowCount(n)
            fx, fy = self.x_factor(), self.y_factor()
            for i, kp in enumerate(fc.keyframe_points):
                for c, (v, f) in enumerate(((kp.co[0], fx), (kp.co[1], fy))):
                    text = self._fmt(v, f)
                    it = self.key_table.item(i, c)
                    if it is None:
                        self.key_table.setItem(i, c, QtWidgets.QTableWidgetItem(text))
                    elif it.text() != text and not (self.key_table.state() ==
                                                    QtWidgets.QAbstractItemView.EditingState and
                                                    self.key_table.currentItem() is it):
                        it.setText(text)
            if sel is not None and sel < n:
                self.key_table.selectRow(sel)
                kp = fc.keyframe_points[sel]
                tan = {"LINEAR": "LINEAR", "CONSTANT": "STEPPED"}.get(kp.interpolation)
                if tan is None:
                    tan = "FLAT" if kp.handle_left_type == "ALIGNED" and abs(kp.handle_left[1] - kp.co[1]) < 1e-6 \
                        else "SPLINE"
                self.tan_combo.setCurrentIndex(max(0, self.tan_combo.findData(tan)))
            else:
                self.key_table.clearSelection()
        finally:
            self._building = False

    def _key_edited(self, cell):
        if self._building:
            return
        fc = self.current_fcurve()
        if fc is None or cell.row() >= len(fc.keyframe_points):
            return
        try:
            val = float(cell.text().replace(",", "."))
        except ValueError:
            self._show_driver()
            return
        self.move_key(cell.row(), **({"x": val} if cell.column() == 0 else {"y": val}))

    def _key_row_selected(self):
        if self._building:
            return
        rows = self.key_table.selectionModel().selectedRows()
        self.curve.sel = rows[0].row() if rows else None
        self.curve.update()

    def _curve_key_selected(self, i):
        self._building = True
        try:
            if i >= 0:
                self.key_table.selectRow(i)
            else:
                self.key_table.clearSelection()
        finally:
            self._building = False
        self._show_driver()

    # --- edits (also the scripting API: qt_shell.api.drivers())
    def _live(self):
        try:
            idb = self.current.owner()
            if idb is not None and hasattr(idb, "update_tag"):
                idb.update_tag()
            bpy.context.view_layer.update()
        except Exception:
            pass
        self._show_driver()

    def after_edit(self, message):
        """Re-evaluates the scene, pushes an undo step and refreshes."""
        try:
            idb = self.current.owner() if self.current is not None else None
            if idb is not None and hasattr(idb, "update_tag"):
                idb.update_tag()
            fc = self.current_fcurve()
            if fc is not None:
                try:
                    fc.driver.is_valid = True       # let Blender try the (changed) driver again
                except Exception:
                    pass
            sc = bpy.context.scene
            bpy.context.view_layer.update()
            sc.frame_set(sc.frame_current)
        except Exception:
            pass
        bridge.undo_push(message)
        self._var_sig = None
        self.refresh()
        try:
            self.hub.data_changed.emit()
        except Exception:
            pass

    def set_only_selected(self, on=True):
        """Drivers of the selected objects only (True) or of every object of the scene (False)."""
        self.only_selected = bool(on)
        if self.only_btn.isChecked() != self.only_selected:
            self.only_btn.setChecked(self.only_selected)
        self.refresh(force=True)

    def set_filter(self, text=""):
        """Shows only the drivers whose driven attribute, owner or driver contains text."""
        self.text_filter = text or ""
        if self.filter_edit.text() != self.text_filter:
            self.filter_edit.setText(self.text_filter)
        self.refresh(force=True)

    def entries_info(self):
        """[{'owner', 'attribute', 'driver', 'keys', 'state', 'path', 'index'}] of the listed drivers."""
        out = []
        for e in self.entries:
            fc = e.fcurve()
            g, a = e.labels()
            out.append({"owner": g, "attribute": a, "path": e.path, "index": e.index,
                        "driver": describe_source(fc) if fc else None,
                        "keys": key_count(fc) if fc else 0,
                        "state": None if fc is None else ("muted" if fc.mute else
                                                         ("OK" if fc.driver.is_valid else "invalid"))})
        return out

    def pick(self, owner, attribute):
        """Picks a driver by its labels as listed (owner like 'Door' / 'Rig : hand.L', attribute like 'Rotate Z')."""
        for e in self.entries:
            if e.labels() == (owner, attribute):
                self.current = e
                self._var_sig = None
                self.curve._framed_for = None
                self.curve.sel = None
                self.key_table.setRowCount(0)
                self._rebuild_tree()
                self._show_driver()
                return True
        return False

    def set_type(self, kind):
        """SUM, AVERAGE, MIN, MAX or SCRIPTED."""
        fc = self.current_fcurve()
        if fc is None:
            return False
        fc.driver.type = kind
        if kind == "SCRIPTED" and not fc.driver.expression.strip():
            fc.driver.expression = fc.driver.variables[0].name if len(fc.driver.variables) else "0.0"
        self.after_edit("Driver Type")
        return True

    def set_expression(self, text):
        """The expression of a Scripted Expression driver."""
        fc = self.current_fcurve()
        if fc is None or fc.driver.expression == text:
            return False
        fc.driver.expression = text
        self.after_edit("Driver Expression")
        return True

    def add_variable(self, kind="TRANSFORMS"):
        """Adds a variable reading the active object (TRANSFORMS: its Translate X; SINGLE_PROP: no path yet)."""
        fc = self.current_fcurve()
        if fc is None:
            return False
        names = {v.name for v in fc.driver.variables}
        n = "var"
        k = 1
        while n in names:
            n = f"var_{k:03d}"
            k += 1
        v = fc.driver.variables.new()
        v.name = n
        v.type = kind
        ob = bpy.context.view_layer.objects.active
        if ob is not None:
            v.targets[0].id = ob
        if kind == "TRANSFORMS":
            v.targets[0].transform_space = "TRANSFORM_SPACE"
        self.after_edit("Add Driver Variable")
        return True

    def remove_variable(self, index=None):
        """Removes a variable (default: the one selected in the table)."""
        fc = self.current_fcurve()
        if fc is None:
            return False
        if index is None:
            rows = self.var_table.selectionModel().selectedRows()
            index = rows[0].row() if rows else (len(fc.driver.variables) - 1)
        if not (0 <= index < len(fc.driver.variables)):
            return False
        fc.driver.variables.remove(fc.driver.variables[index])
        self.after_edit("Remove Driver Variable")
        return True

    def set_variable(self, index, name=None, type=None, target=None, bone=None, channel=None, space=None,
                     path=None):
        """Changes a variable: name, type (SINGLE_PROP / TRANSFORMS / …), target (object name), bone, channel
        (LOC_X … SCALE_AVG), space (TRANSFORM_SPACE / LOCAL_SPACE / WORLD_SPACE), path (Single Property)."""
        fc = self.current_fcurve()
        if fc is None or not (0 <= index < len(fc.driver.variables)):
            return False
        v = fc.driver.variables[index]
        t = v.targets[0]
        changed = False
        try:
            if name is not None and name != v.name:
                v.name = name
                changed = True
            if type is not None and type != v.type:
                v.type = type
                changed = True
            if target is not None:
                ob = bpy.data.objects.get(target) if target else None
                if t.id_type != "OBJECT" and v.type == "SINGLE_PROP":
                    t.id_type = "OBJECT"
                if t.id != ob:
                    t.id = ob
                    changed = True
            if bone is not None and bone != t.bone_target:
                t.bone_target = bone
                changed = True
            if channel is not None and channel != t.transform_type:
                t.transform_type = channel
                changed = True
            if space is not None and space != t.transform_space:
                t.transform_space = space
                changed = True
            if path is not None and path != t.data_path:
                t.data_path = path
                changed = True
        except Exception as ex:
            bridge.log(f"Drivers: {ex}", "WARNING")
        if changed:
            self.after_edit("Edit Driver Variable")
        return changed

    def insert_key(self, x, y=None):
        """Adds a driven key at driver value x (display units: degrees for a rotation driver); y in display units
        too, default: the curve's value there."""
        fc = self.current_fcurve()
        if fc is None:
            return None
        bx = x / self.x_factor()
        by = (y / self.y_factor()) if y is not None else fc.evaluate(bx)
        for m in [m for m in fc.modifiers if m.type == "GENERATOR"]:
            fc.modifiers.remove(m)
        kp = fc.keyframe_points.insert(bx, by)
        kp.handle_left_type = kp.handle_right_type = "AUTO_CLAMPED"
        fc.update()
        for i, k in enumerate(fc.keyframe_points):
            if abs(k.co[0] - bx) < 1e-6:
                self.curve.sel = i
        self.after_edit("Add Driven Key")
        return self.curve.sel

    def move_key(self, index, x=None, y=None):
        """Sets a key's driver value x and / or driven value y (display units: degrees for rotations)."""
        fc = self.current_fcurve()
        if fc is None or not (0 <= index < len(fc.keyframe_points)):
            return False
        kp = fc.keyframe_points[index]
        co = list(kp.co)
        if x is not None:
            co[0] = x / self.x_factor()
        if y is not None:
            co[1] = y / self.y_factor()
        dx, dy = co[0] - kp.co[0], co[1] - kp.co[1]
        kp.co = co
        kp.handle_left = (kp.handle_left[0] + dx, kp.handle_left[1] + dy)
        kp.handle_right = (kp.handle_right[0] + dx, kp.handle_right[1] + dy)
        fc.update()
        self.after_edit("Edit Driven Key")
        return True

    def delete_key(self, index=None):
        """Deletes a driven key (default: the selected one)."""
        fc = self.current_fcurve()
        if fc is None:
            return False
        i = self.curve.sel if index is None else index
        if i is None or not (0 <= i < len(fc.keyframe_points)):
            return False
        fc.keyframe_points.remove(fc.keyframe_points[i])
        fc.update()
        self.curve.sel = None
        self.after_edit("Delete Driven Key")
        return True

    def keys(self):
        """[(driver value, driven value)] of the picked driver's curve (Blender units – radians)."""
        fc = self.current_fcurve()
        return [(kp.co[0], kp.co[1]) for kp in fc.keyframe_points] if fc is not None else []

    def set_tangents(self, tangent, index=None):
        """SPLINE, LINEAR, FLAT or STEPPED for a key (default: the selected one, all when none is selected)."""
        from .setdrivenkey import _apply_tangent
        fc = self.current_fcurve()
        if fc is None:
            return False
        i = self.curve.sel if index is None else index
        kps = [fc.keyframe_points[i]] if i is not None and i < len(fc.keyframe_points) else list(fc.keyframe_points)
        for kp in kps:
            _apply_tangent(kp, tangent)
        fc.update()
        self.after_edit("Driven Key Tangents")
        return True

    def set_infinity(self, mode):
        """CONSTANT or LINEAR before the first / after the last key."""
        fc = self.current_fcurve()
        if fc is None:
            return False
        fc.extrapolation = mode
        self.after_edit("Driven Key Infinity")
        return True

    def set_mute(self, on=None):
        """Mutes (True) / unmutes (False) the picked driver; None toggles."""
        fc = self.current_fcurve()
        if fc is None:
            return False
        fc.mute = (not fc.mute) if on is None else bool(on)
        self.after_edit("Mute Driver")
        return True

    def remove_driver(self):
        """Removes the picked driver; the attribute keeps its current value."""
        e = self.current
        if e is None or e.fcurve() is None:
            return False
        idb = e.owner()
        val = e.output()
        try:
            try:
                idb.driver_remove(e.path, e.index)
            except TypeError:
                idb.driver_remove(e.path)
        except Exception as ex:
            bridge.log(f"Drivers: {ex}", "WARNING")
            return False
        if val is not None:              # the attribute keeps the value the driver gave it
            try:
                from .setdrivenkey import _split
                parent_path, prop, key = _split(e.path)
                parent = idb.path_resolve(parent_path) if parent_path else idb
                if key is not None:
                    old = parent[key]
                    parent[key] = bool(val) if isinstance(old, bool) else type(old)(val)
                else:
                    cur = getattr(parent, prop)
                    if hasattr(cur, "__len__") and not isinstance(cur, str):
                        vals = list(cur)
                        vals[e.index] = val
                        setattr(parent, prop, vals)
                    else:
                        setattr(parent, prop, val)
            except Exception:
                pass
        self.current = None
        self.after_edit("Remove Driver")
        return True

    def _driver_items(self):
        """(object, bone or None) pairs the picked driver reads."""
        fc = self.current_fcurve()
        out = []
        if fc is None:
            return out
        for v in fc.driver.variables:
            for t in v.targets[:2 if v.type in ("ROTATION_DIFF", "LOC_DIFF") else 1]:
                if isinstance(t.id, bpy.types.Object):
                    out.append((t.id.name, t.bone_target or None))
                elif t.id is not None and v.type == "SINGLE_PROP":
                    m = re.match(r'^pose\.bones\["((?:[^"\\]|\\.)*)"\]', t.data_path)
                    for ob in bpy.data.objects:
                        if getattr(ob, "data", None) is t.id or ob == t.id:
                            out.append((ob.name, m.group(1) if m else None))
                            break
        return out

    def _driven_item(self):
        e = self.current
        if e is None:
            return None
        if e.ref[0] != "objects":
            return None
        sub, _a = driven_label(e.path, e.index)
        return (e.ref[1], sub)

    def select_in_scene(self, which="driver"):
        """Selects the driver's object / bone ('driver') or the driven one ('driven') in the 3D view."""
        items = self._driver_items() if which == "driver" else ([self._driven_item()] if self._driven_item() else [])
        if not items:
            return 0
        n = 0
        try:
            ctx = bpy.context
            pose = ctx.mode == "POSE"
            if pose:
                for ob in ctx.selected_objects:
                    if ob.pose:
                        for pb in ob.pose.bones:
                            pb.select = False
            else:
                for ob in ctx.selected_objects:
                    ob.select_set(False)
            for name, bone in items:
                ob = bpy.data.objects.get(name)
                if ob is None:
                    continue
                if bone and pose and ob.pose and ob.pose.bones.get(bone):
                    ob.pose.bones[bone].select = True
                    ob.data.bones.active = ob.data.bones.get(bone)
                elif not pose:
                    ob.select_set(True)
                    ctx.view_layer.objects.active = ob
                n += 1
        except Exception as ex:
            bridge.log(f"Drivers select: {ex}", "WARNING")
        try:
            self.hub.selection_changed.emit()
        except Exception:
            pass
        return n

    def edit_in_set_driven_key(self):
        """Opens Set Driven Key with this driver's source and the driven attribute loaded."""
        fc = self.current_fcurve()
        if fc is None:
            return None
        win = self.window()
        sdk = win.show_set_driven_key()
        v = self._first_var(fc)
        src = self._driver_items()
        if src:
            name, bone = src[0]
            sdk.load_driver(name, bone=bone)
            if v is not None and v.type == "TRANSFORMS":
                sdk.set_driver_attribute(_TRANSFORM_NAMES.get(v.targets[0].transform_type, ""))
            elif v is not None and v.type == "SINGLE_PROP":
                _sub, lab = driven_label(v.targets[0].data_path, 0)
                sdk.set_driver_attribute(lab)
        e = self.current
        if e.ref[0] == "objects":
            sub, attr = driven_label(e.path, e.index)
            sdk.load_driven([(e.ref[1], sub)] if sub else [e.ref[1]])
            want = {"energy": "Light Power", "lens": "Focal Length"}.get(e.path, attr)
            sdk.set_driven_attributes([want])
        sdk.refresh()
        return sdk

    def frame(self):
        """Frames the curve."""
        self.curve.frame()

    # --- keys
    KEYS = ("drv.frame", "drv.delete_key")

    def owns_key(self, ev):
        names = keymap.event_names(ev)
        return any(keymap.hit(a, ev, names) for a in self.KEYS)

    def handle_key(self, ev):
        names = keymap.event_names(ev)
        if keymap.hit("drv.frame", ev, names):
            self.curve.frame()
            return True
        if keymap.hit("drv.delete_key", ev, names):
            self.delete_key()
            return True
        return False
