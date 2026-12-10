"""Set Driven Key – Maya's Set Driven Key window on Blender's drivers.

Like Maya: load a **driver** (the active object, in Pose Mode the active bone) and pick one of its attributes, load
the **driven** objects / bones and pick their attributes, pose both and press **Key** – every driven attribute gets a
key "driver value → driven value". Repeat for each pose; between the keys the driven attributes follow the curve.

Under the hood it is Blender's own driver (inspiration: Blender's Drivers editor): the driven property gets a driver
of type Sum with one variable – a Transform Channel of the driver object / bone (Transform Space, the values you see
in the channels) or a Single Property (custom properties, shape keys, light / camera data) – and the driver's F-curve
gets the keys (x = driver value, y = driven value). Rotations are shown in degrees. The window shows which attributes
are already driven (purple, like Blender), the driver of the selected attribute (variable, validity), its keys in a
table (editable) and its curve.

Pose / Preview: Blender evaluates a driver on every update, so a driven attribute can't be posed by hand while its
driver works. **Pose** pauses (mutes) the drivers of the loaded driven attributes – pose them and press Key;
**Preview** turns them on – move the driver to see the result. Closing the window, saving the file and Preview
turn the paused drivers back on.

Python: qt_shell.api.set_driven_key().
"""
import math
import traceback

import bpy
from PySide6 import QtCore, QtGui, QtWidgets

from . import bridge, theme, pytips
from .dockable import Dockable

PY = "import qt_shell\nsdk = qt_shell.api.set_driven_key()\n"
DRIVEN_COLOR = "#b46cd6"            # Blender's colour of driven properties
SETTINGS = "QtShell"
TANGENTS = [("SPLINE", "Spline"), ("LINEAR", "Linear"), ("FLAT", "Flat"), ("STEPPED", "Stepped")]
INFINITY = [("CONSTANT", "Constant"), ("LINEAR", "Linear")]
EULER_MODES = {"XYZ", "XZY", "YXZ", "YZX", "ZXY", "ZYX"}

_ACTIVE = None          # the window – for the save handlers


# ---------------------------------------------------------------- items and attributes
class Item:
    """An object or a pose bone, kept by name (never as a Blender object – an undo frees those)."""

    def __init__(self, ob_name, bone=None):
        self.ob_name = ob_name
        self.bone = bone or None

    def key(self):
        return (self.ob_name, self.bone)

    def label(self):
        return f"{self.ob_name} : {self.bone}" if self.bone else self.ob_name

    def resolve(self):
        """(object, pose bone or None) or (None, None) when gone."""
        ob = bpy.data.objects.get(self.ob_name)
        if ob is None:
            return None, None
        if self.bone:
            pb = ob.pose.bones.get(self.bone) if ob.pose else None
            if pb is None:
                return None, None
            return ob, pb
        return ob, None

    def base(self):
        """RNA path of the bone from its object ('' for an object) – paths are base + '.prop' or base + '["key"]'."""
        return f'pose.bones["{_esc(self.bone)}"]' if self.bone else ""

    def prop_path(self, name):
        b = self.base()
        return f"{b}.{name}" if b else name

    def __eq__(self, other):
        return isinstance(other, Item) and other.key() == self.key()

    def __hash__(self):
        return hash(self.key())


def _esc(name):
    return name.replace("\\", "\\\\").replace('"', '\\"')


class Attr:
    """One animatable value: which ID it lives on (OBJECT / DATA / KEY), its RNA path from that ID, the array index
    (None = a single value), rotation (shown in degrees) and – for drivers – the transform channel it reads."""

    def __init__(self, label, idkind, path, index=None, rot=False, transform=None):
        self.label = label
        self.idkind = idkind
        self.path = path
        self.index = index
        self.rot = rot
        self.transform = transform

    def key(self):
        return (self.idkind, self.path, self.index)

    def fac(self):
        return 180.0 / math.pi if self.rot else 1.0


def id_of(item, idkind):
    ob, _pb = item.resolve()
    if ob is None:
        return None
    if idkind == "OBJECT":
        return ob
    data = getattr(ob, "data", None)
    if idkind == "DATA":
        return data
    if idkind == "KEY":
        return getattr(data, "shape_keys", None)
    return None


def attributes(item, for_driver=False):
    """The attributes Set Driven Key offers for item (Maya's keyable attributes + custom properties, shape keys,
    light energy, camera focal length)."""
    ob, pb = item.resolve()
    if ob is None:
        return []
    target = pb if pb is not None else ob
    base = item.base()
    pp = item.prop_path
    out = []
    for i, ax in enumerate("XYZ"):
        out.append(Attr(f"Translate {ax}", "OBJECT", pp("location"), i, transform=f"LOC_{ax}"))
    mode = getattr(target, "rotation_mode", "XYZ")
    if for_driver or mode in EULER_MODES:
        for i, ax in enumerate("XYZ"):
            out.append(Attr(f"Rotate {ax}", "OBJECT", pp("rotation_euler"), i, rot=True, transform=f"ROT_{ax}"))
    elif mode == "QUATERNION":
        for i, ax in enumerate("WXYZ"):
            out.append(Attr(f"Rotate {ax} (quaternion)", "OBJECT", pp("rotation_quaternion"), i))
    else:
        for i, ax in enumerate("WXYZ"):
            out.append(Attr(f"Rotate {ax} (axis-angle)", "OBJECT", pp("rotation_axis_angle"), i, rot=(i == 0)))
    for i, ax in enumerate("XYZ"):
        out.append(Attr(f"Scale {ax}", "OBJECT", pp("scale"), i, transform=f"SCALE_{ax}"))
    try:
        for k in target.keys():
            if k.startswith("_"):
                continue
            v = target[k]
            if isinstance(v, bool) or isinstance(v, (int, float)):
                out.append(Attr(k, "OBJECT", base + f'["{_esc(k)}"]'))
    except Exception:
        pass
    if pb is None:
        data = getattr(ob, "data", None)
        if ob.type == "LIGHT" and data is not None:
            out.append(Attr("Light Power", "DATA", "energy"))
        elif ob.type == "CAMERA" and data is not None:
            out.append(Attr("Focal Length", "DATA", "lens"))
        sk = getattr(data, "shape_keys", None) if data is not None else None
        if sk is not None:
            for kb in list(sk.key_blocks)[1:]:
                out.append(Attr(f"Shape: {kb.name}", "KEY", f'key_blocks["{_esc(kb.name)}"].value'))
    return out


def get_value(item, attr):
    """Current value (Blender units – radians for rotations) or None."""
    idb = id_of(item, attr.idkind)
    if idb is None:
        return None
    try:
        if attr.transform and attr.rot:
            # a driver's Transform Channel reads rotations as Euler angles, whatever the rotation mode
            _ob, pb = item.resolve()
            t = pb if pb is not None else idb
            if getattr(t, "rotation_mode", "XYZ") not in EULER_MODES:
                return float(t.matrix_basis.to_euler()[attr.index])
        v = idb.path_resolve(attr.path)
        if attr.index is not None:
            v = v[attr.index]
        return float(v)
    except Exception:
        return None


def _split(path):
    """(parent path or '', property name or None, custom property key or None)."""
    if path.endswith('"]'):
        cut = path.rfind('["')
        key = path[cut + 2:-2].replace('\\"', '"').replace("\\\\", "\\")
        return path[:cut].rstrip("."), None, key
    if "." in path:
        parent, prop = path.rsplit(".", 1)
        return parent, prop, None
    return "", path, None


def set_value(item, attr, value):
    """Writes a value (Blender units) – whole vectors, so the other components stay."""
    idb = id_of(item, attr.idkind)
    if idb is None:
        return False
    try:
        parent_path, prop, key = _split(attr.path)
        parent = idb.path_resolve(parent_path) if parent_path else idb
        if key is not None:
            old = parent[key]
            parent[key] = bool(value) if isinstance(old, bool) else type(old)(value)
        elif attr.index is not None:
            arr = list(getattr(parent, prop))
            arr[attr.index] = value
            setattr(parent, prop, arr)
        else:
            setattr(parent, prop, value)
        try:
            idb.update_tag()
        except Exception:
            pass
        return True
    except Exception as ex:
        bridge.log(f"Set Driven Key: cannot set {attr.label}: {ex}", "WARNING")
        return False


def find_driver(item, attr):
    """The driver F-curve of item's attribute, or None."""
    idb = id_of(item, attr.idkind)
    ad = getattr(idb, "animation_data", None) if idb is not None else None
    if ad is None:
        return None
    try:
        return ad.drivers.find(attr.path, index=attr.index or 0)
    except Exception:
        return None


def _var_signature(driver_item, driver_attr):
    """What the variable of a driver must look like for this driver attribute."""
    if driver_attr.transform:
        return ("TRANSFORMS", driver_item.ob_name, driver_item.bone or "", driver_attr.transform)
    idb = id_of(driver_item, driver_attr.idkind)
    return ("SINGLE_PROP", getattr(idb, "name", ""), driver_attr.path)


def _current_signature(fc):
    try:
        drv = fc.driver
        if len(drv.variables) != 1:
            return None
        v = drv.variables[0]
        t = v.targets[0]
        if v.type == "TRANSFORMS":
            return ("TRANSFORMS", getattr(t.id, "name", ""), t.bone_target or "", t.transform_type)
        if v.type == "SINGLE_PROP":
            return ("SINGLE_PROP", getattr(t.id, "name", ""), t.data_path)
    except Exception:
        pass
    return None


def describe(fc):
    """Blender-style one-line description of a driver (type, variable, target) and whether it is valid."""
    try:
        drv = fc.driver
        parts = []
        for v in drv.variables:
            t = v.targets[0]
            who = getattr(t.id, "name", "?")
            if v.type == "TRANSFORMS":
                who += f" : {t.bone_target}" if t.bone_target else ""
                parts.append(f"{v.name} = {who} · {t.transform_type.replace('_', ' ').title()} "
                             f"({t.transform_space.replace('_', ' ').title()})")
            else:
                parts.append(f"{v.name} = {who} · {t.data_path}")
        kind = drv.type.title() if drv.type != "SCRIPTED" else f"Expression '{drv.expression}'"
        ok = drv.is_valid
        return f"Driver: {kind} of " + ", ".join(parts or ["(no variable)"]), ok
    except Exception as ex:
        return f"Driver: {ex}", False


def ensure_driver(item, attr, driver_item, driver_attr):
    """The driver F-curve of the driven attribute reading the driver attribute (created / retargeted). Returns
    (fcurve, message)."""
    idb = id_of(item, attr.idkind)
    if idb is None:
        return None, "the driven object is gone"
    msg = ""
    fc = find_driver(item, attr)
    if fc is None:
        try:
            fc = idb.driver_add(attr.path, attr.index) if attr.index is not None else idb.driver_add(attr.path)
        except Exception as ex:
            return None, f"cannot add a driver to {attr.label}: {ex}"
        if isinstance(fc, (list, tuple)):
            fc = fc[0]
    want = _var_signature(driver_item, driver_attr)
    if _current_signature(fc) != want:
        if len(fc.keyframe_points):
            msg = f"{item.label()} · {attr.label}: the driver read another attribute – its keys were replaced"
            while len(fc.keyframe_points):
                fc.keyframe_points.remove(fc.keyframe_points[0], fast=True)
        drv = fc.driver
        drv.type = "SUM"
        for v in list(drv.variables):
            drv.variables.remove(v)
        v = drv.variables.new()
        v.name = "var"
        if driver_attr.transform:
            v.type = "TRANSFORMS"
            t = v.targets[0]
            t.id = bpy.data.objects.get(driver_item.ob_name)
            t.bone_target = driver_item.bone or ""
            t.transform_type = driver_attr.transform
            t.transform_space = "TRANSFORM_SPACE"
            if driver_attr.rot:
                t.rotation_mode = "AUTO"
        else:
            v.type = "SINGLE_PROP"
            t = v.targets[0]
            did = id_of(driver_item, driver_attr.idkind)
            if driver_attr.idkind == "DATA":
                dob = bpy.data.objects.get(driver_item.ob_name)
                t.id_type = {"LIGHT": "LIGHT", "CAMERA": "CAMERA"}.get(getattr(dob, "type", ""), "OBJECT")
            else:
                t.id_type = driver_attr.idkind          # OBJECT or KEY
            t.id = did
            t.data_path = driver_attr.path
    for m in [m for m in fc.modifiers if m.type == "GENERATOR"]:
        fc.modifiers.remove(m)          # driver_add's default "value = input" generator would hide the keys
    # a new driver is evaluated before its target is set (or before the target's evaluated copy has a new custom
    # property) – Blender then flags it invalid for good: clear the flag and evaluate the IDs again
    try:
        fc.driver.is_valid = True
    except Exception:
        pass
    for x in (idb, bpy.data.objects.get(driver_item.ob_name), id_of(driver_item, driver_attr.idkind)):
        try:
            if x is not None:
                x.update_tag()
        except Exception:
            pass
    return fc, msg


def _apply_tangent(kp, tangent):
    if tangent == "LINEAR":
        kp.interpolation = "LINEAR"
        kp.handle_left_type = kp.handle_right_type = "VECTOR"
    elif tangent == "STEPPED":
        kp.interpolation = "CONSTANT"
    elif tangent == "FLAT":
        kp.interpolation = "BEZIER"
        kp.handle_left_type = kp.handle_right_type = "ALIGNED"
        kp.handle_left = (kp.handle_left[0], kp.co[1])
        kp.handle_right = (kp.handle_right[0], kp.co[1])
    else:
        kp.interpolation = "BEZIER"
        kp.handle_left_type = kp.handle_right_type = "AUTO_CLAMPED"


# ---------------------------------------------------------------- save handlers: paused drivers are never saved
@bpy.app.handlers.persistent
def _on_save_pre(*_args):
    w = _ACTIVE
    if w is not None:
        try:
            w._unmute_all(keep=True)
        except Exception:
            pass


@bpy.app.handlers.persistent
def _on_save_post(*_args):
    w = _ACTIVE
    if w is not None:
        try:
            w._remute()
        except Exception:
            pass


def _register_handlers():
    for name, fn in (("save_pre", _on_save_pre), ("save_post", _on_save_post)):
        lst = getattr(bpy.app.handlers, name)
        for old in [f for f in lst if getattr(f, "__name__", "") == fn.__name__
                    and getattr(f, "__module__", "") == fn.__module__]:
            lst.remove(old)
        lst.append(fn)


# ---------------------------------------------------------------- curve preview
class CurvePreview(QtWidgets.QWidget):
    """The driver curve of the selected driven attribute: x = driver value, y = driven value."""
    key_clicked = QtCore.Signal(int)

    def __init__(self, win, parent=None):
        super().__init__(parent)
        self.win = win
        self.setMinimumSize(theme.px(200), theme.px(140))
        self.setToolTip("The driver curve: driver value → driven value. Click a key to select it in the table.")
        self._pts = []

    def paintEvent(self, _ev):
        p = QtGui.QPainter(self)
        try:
            self._paint(p)
        except Exception:
            bridge.log("Set Driven Key preview:\n" + traceback.format_exc(), "ERROR")
        finally:
            p.end()

    def _paint(self, p):
        W, H = self.width(), self.height()
        p.fillRect(self.rect(), QtGui.QColor("#2b2b2b"))
        f = p.font()
        f.setPixelSize(theme.fs(10))
        p.setFont(f)
        self._pts = []
        w = self.win
        info = w.current_curve()
        if info is None:
            p.setPen(QtGui.QColor("#808080"))
            p.drawText(self.rect(), QtCore.Qt.AlignCenter, "No driven key yet.\nPick a driven attribute and press Key.")
            return
        fc, dattr, vattr, xcur, ycur = info
        kps = list(fc.keyframe_points)
        xs = [kp.co[0] for kp in kps] + ([xcur] if xcur is not None else [])
        ys = [kp.co[1] for kp in kps] + ([ycur] if ycur is not None else [])
        if not xs:
            xs, ys = [0.0, 1.0], [0.0, 1.0]
        x0, x1 = min(xs), max(xs)
        if x1 - x0 < 1e-6:
            x0, x1 = x0 - 1, x1 + 1
        pad = (x1 - x0) * 0.15
        x0, x1 = x0 - pad, x1 + pad
        try:
            ys += [fc.evaluate(x0 + (x1 - x0) * i / 40) for i in range(41)]
        except Exception:
            pass
        y0, y1 = min(ys), max(ys)
        if y1 - y0 < 1e-6:
            y0, y1 = y0 - 1, y1 + 1
        pady = (y1 - y0) * 0.12
        y0, y1 = y0 - pady, y1 + pady
        m = theme.px(8)

        def X(v):
            return m + (v - x0) / (x1 - x0) * (W - 2 * m)

        def Y(v):
            return H - m - (v - y0) / (y1 - y0) * (H - 2 * m)
        # axes through 0
        p.setPen(QtGui.QColor("#3c3c3c"))
        if x0 < 0 < x1:
            p.drawLine(QtCore.QPointF(X(0), 0), QtCore.QPointF(X(0), H))
        if y0 < 0 < y1:
            p.drawLine(QtCore.QPointF(0, Y(0)), QtCore.QPointF(W, Y(0)))
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        path = QtGui.QPainterPath()
        for i in range(0, W + 1, 2):
            xv = x0 + (i - m) / max(1, (W - 2 * m)) * (x1 - x0)
            try:
                yv = fc.evaluate(xv)
            except Exception:
                return
            pt = QtCore.QPointF(i, max(-1e4, min(1e4, Y(yv))))
            path.moveTo(pt) if i == 0 else path.lineTo(pt)
        p.setPen(QtGui.QPen(QtGui.QColor(DRIVEN_COLOR), theme.px(1.6)))
        p.drawPath(path)
        sel = w.selected_key_index()
        r = theme.px(4)
        for i, kp in enumerate(kps):
            pt = QtCore.QPointF(X(kp.co[0]), Y(kp.co[1]))
            self._pts.append((i, pt))
            p.setPen(QtGui.QPen(QtGui.QColor("#111111"), 1))
            p.setBrush(QtGui.QColor("#ffbe33") if i == sel else QtGui.QColor("#e8e8e8"))
            p.drawRect(QtCore.QRectF(pt.x() - r, pt.y() - r, 2 * r, 2 * r))
        if xcur is not None:
            p.setPen(QtGui.QPen(QtGui.QColor("#e04a4a"), 1, QtCore.Qt.DashLine))
            p.drawLine(QtCore.QPointF(X(xcur), 0), QtCore.QPointF(X(xcur), H))
            if ycur is not None:
                p.setPen(QtCore.Qt.NoPen)
                p.setBrush(QtGui.QColor("#e04a4a"))
                p.drawEllipse(QtCore.QPointF(X(xcur), Y(ycur)), r * 0.9, r * 0.9)
        p.setRenderHint(QtGui.QPainter.Antialiasing, False)
        p.setPen(QtGui.QColor("#9a9a9a"))
        fx, fy = dattr.fac(), vattr.fac()
        p.drawText(QtCore.QPointF(m, H - 3), f"{dattr.label}  {x0 * fx:.3g} … {x1 * fx:.3g}")
        p.drawText(QtCore.QPointF(m, theme.px(12)), f"{vattr.label}  {y0 * fy:.3g} … {y1 * fy:.3g}")

    def mousePressEvent(self, ev):
        best, bd = None, theme.px(8)
        for i, pt in self._pts:
            d = (pt - ev.position()).manhattanLength()
            if d < bd:
                best, bd = i, d
        if best is not None:
            self.key_clicked.emit(best)


# ---------------------------------------------------------------- the window
class SetDrivenKey(QtWidgets.QWidget, Dockable):
    """Maya's Set Driven Key window (Key → Set Driven Key… / Window → Set Driven Key…)."""

    def __init__(self, hub, parent=None):
        super().__init__(parent, QtCore.Qt.Window)
        global _ACTIVE
        _ACTIVE = self
        self.hub = hub
        self.setObjectName("set_driven_key")
        self.setWindowTitle("Set Driven Key")
        # a window in front of Qt Shell, or a dock of the Qt Shell window (Dock button; QSettings sdk/docked)
        self._init_dockable(parent, "sdk", "Set Driven Key", QtCore.Qt.RightDockWidgetArea)
        self.setStyleSheet(theme.hover_qss() + theme.field_hover_qss())
        self.driver = None              # Item
        self.driver_attrs = []
        self.driven = []                # [Item]
        self.mode = "POSE"
        self.tangent = "SPLINE"
        self.infinity = "CONSTANT"
        self._muted = set()             # (ob name, bone, idkind, path, index) paused by the Pose mode
        self._ever = set()              # every driver this window ever paused (an undo / redo may bring one back)
        self._building = False
        self._build()
        _register_handlers()
        geo = QtCore.QSettings(SETTINGS, SETTINGS).value("sdk/geometry")
        if geo is not None:
            self.restoreGeometry(geo)
        else:
            self.resize(theme.px(820), theme.px(820))
        self.timer = QtCore.QTimer(self)
        self.timer.setInterval(300)
        self.timer.timeout.connect(self._tick)
        hub.file_loaded.connect(self._file_loaded)
        if hasattr(hub, "undo_done"):
            hub.undo_done.connect(self._undone)

    # --- layout
    def _build(self):
        # the controls sit in a scroll area: their minimum height (two lists, the key table, the curve) would
        # otherwise push a maximized Qt Shell window past the screen when the window is docked
        outer = QtWidgets.QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.scroll = QtWidgets.QScrollArea(self)
        self.scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
        self.scroll.setWidgetResizable(True)
        outer.addWidget(self.scroll)
        body = QtWidgets.QWidget(self.scroll)
        self.scroll.setWidget(body)
        lay = QtWidgets.QVBoxLayout(body)
        lay.setContentsMargins(theme.px(6), theme.px(6), theme.px(6), theme.px(6))
        lay.setSpacing(theme.px(6))

        top = QtWidgets.QHBoxLayout()
        top.addWidget(QtWidgets.QLabel("Mode", self))
        self.pose_btn = QtWidgets.QToolButton(self)
        self.pose_btn.setText("Pose")
        self.preview_btn = QtWidgets.QToolButton(self)
        self.preview_btn.setText("Preview")
        grp = QtWidgets.QButtonGroup(self)
        for b, mode, tip in ((self.pose_btn, "POSE", "Pose: the drivers of the loaded driven attributes are paused – "
                              "pose the driver and the driven, then press Key"),
                             (self.preview_btn, "PREVIEW", "Preview: the drivers work – move the driver to see the "
                              "driven attributes follow")):
            b.setCheckable(True)
            b.setToolTip(tip)
            grp.addButton(b)
            b.clicked.connect(lambda _c=False, m=mode: self.set_mode(m))
            pytips.tag(b, PY + f"sdk.set_mode('{mode}')")
            top.addWidget(b)
        self.pose_btn.setChecked(True)
        top.addSpacing(theme.px(12))
        top.addWidget(QtWidgets.QLabel("Tangents", self))
        self.tangent_combo = QtWidgets.QComboBox(self)
        for tid, label in TANGENTS:
            self.tangent_combo.addItem(label, tid)
        self.tangent_combo.setToolTip("Tangents of new driven keys (Maya: Spline by default)")
        self.tangent_combo.currentIndexChanged.connect(lambda _i: setattr(self, "tangent", self.tangent_combo.currentData()))
        pytips.tag(self.tangent_combo, PY + "sdk.set_tangents('LINEAR')   # SPLINE, LINEAR, FLAT, STEPPED")
        top.addWidget(self.tangent_combo)
        top.addWidget(QtWidgets.QLabel("Infinity", self))
        self.inf_combo = QtWidgets.QComboBox(self)
        for iid, label in INFINITY:
            self.inf_combo.addItem(label, iid)
        self.inf_combo.setToolTip("Before the first and after the last key: hold the value (Constant) or continue "
                                  "the line (Linear) – Maya's Pre / Post Infinity")
        self.inf_combo.currentIndexChanged.connect(lambda _i: self.set_infinity(self.inf_combo.currentData()))
        pytips.tag(self.inf_combo, PY + "sdk.set_infinity('LINEAR')   # CONSTANT, LINEAR")
        top.addWidget(self.inf_combo)
        top.addStretch(1)
        self.dock_btn = QtWidgets.QToolButton(self)
        self.dock_btn.setText("⧉ Dock")
        self.dock_btn.setCheckable(True)
        self.dock_btn.setChecked(self.docked)
        self.dock_btn.setToolTip("Dock – put Set Driven Key into the Qt Shell window (drag its title to any side, tab "
                                 "it with other editors, float it); off: a separate window")
        self.dock_btn.toggled.connect(self.set_docked)
        pytips.tag(self.dock_btn, PY + "sdk.set_docked(True)   # False: a separate window")
        top.addWidget(self.dock_btn)
        lay.addLayout(top)
        self.hint = QtWidgets.QLabel(self)
        self.hint.setWordWrap(True)
        self.hint.setStyleSheet("color: #9a9a9a;")
        lay.addWidget(self.hint)

        split = QtWidgets.QSplitter(QtCore.Qt.Vertical, self)
        lay.addWidget(split, 1)

        # driver
        dbox = QtWidgets.QGroupBox("Driver", split)
        dl = QtWidgets.QVBoxLayout(dbox)
        row = QtWidgets.QHBoxLayout()
        b = QtWidgets.QPushButton("Load Driver", dbox)
        b.setToolTip("The active object – in Pose Mode the active bone – becomes the driver")
        b.clicked.connect(lambda _c=False: self.load_driver())
        pytips.tag(b, PY + "sdk.load_driver()   # or sdk.load_driver('Ctrl', bone='hand.L')")
        row.addWidget(b)
        self.driver_label = QtWidgets.QLabel("–", dbox)
        self.driver_label.setStyleSheet("font-weight: bold;")
        row.addWidget(self.driver_label, 1)
        b = QtWidgets.QPushButton("Select", dbox)
        b.setToolTip("Select the driver in the 3D view")
        b.clicked.connect(lambda _c=False: self.select_in_scene("driver"))
        pytips.tag(b, PY + "sdk.select_in_scene('driver')")
        row.addWidget(b)
        dl.addLayout(row)
        self.driver_tree = QtWidgets.QTreeWidget(dbox)
        self.driver_tree.setHeaderLabels(["Attribute", "Value"])
        self.driver_tree.setRootIsDecorated(False)
        self.driver_tree.setToolTip("Pick the attribute that drives (one)")
        self.driver_tree.itemSelectionChanged.connect(self._selection_changed)
        dl.addWidget(self.driver_tree)
        split.addWidget(dbox)

        # driven
        vbox = QtWidgets.QGroupBox("Driven", split)
        vl = QtWidgets.QVBoxLayout(vbox)
        row = QtWidgets.QHBoxLayout()
        b = QtWidgets.QPushButton("Load Driven", vbox)
        b.setToolTip("The selected objects – in Pose Mode the selected bones – become the driven (the driver is left "
                     "out)")
        b.clicked.connect(lambda _c=False: self.load_driven())
        pytips.tag(b, PY + "sdk.load_driven()   # or sdk.load_driven(['Door'])")
        row.addWidget(b)
        b = QtWidgets.QPushButton("Add Selected", vbox)
        b.setToolTip("Add the selected objects / bones to the driven list")
        b.clicked.connect(lambda _c=False: self.load_driven(add=True))
        pytips.tag(b, PY + "sdk.load_driven(add=True)")
        row.addWidget(b)
        b = QtWidgets.QPushButton("Select", vbox)
        b.setToolTip("Select the driven in the 3D view")
        b.clicked.connect(lambda _c=False: self.select_in_scene("driven"))
        pytips.tag(b, PY + "sdk.select_in_scene('driven')")
        row.addWidget(b)
        row.addStretch(1)
        vl.addLayout(row)
        h = QtWidgets.QHBoxLayout()
        self.driven_list = QtWidgets.QListWidget(vbox)
        self.driven_list.setSelectionMode(QtWidgets.QAbstractItemView.ExtendedSelection)
        self.driven_list.setToolTip("Driven objects / bones – the selected ones get the keys (all when none is "
                                    "selected)")
        self.driven_list.itemSelectionChanged.connect(self._driven_items_changed)
        h.addWidget(self.driven_list, 2)
        self.driven_tree = QtWidgets.QTreeWidget(vbox)
        self.driven_tree.setHeaderLabels(["Attribute", "Value"])
        self.driven_tree.setRootIsDecorated(False)
        self.driven_tree.setSelectionMode(QtWidgets.QAbstractItemView.ExtendedSelection)
        self.driven_tree.setToolTip("Pick the attributes to drive (several). Purple = already driven.")
        self.driven_tree.itemSelectionChanged.connect(self._selection_changed)
        h.addWidget(self.driven_tree, 3)
        vl.addLayout(h)
        split.addWidget(vbox)

        # keys of the selected driven attribute (Blender's Drivers editor: curve + driver)
        kbox = QtWidgets.QGroupBox("Driven keys", split)
        kl = QtWidgets.QVBoxLayout(kbox)
        self.driver_info = QtWidgets.QLabel("", kbox)
        self.driver_info.setWordWrap(True)
        kl.addWidget(self.driver_info)
        h = QtWidgets.QHBoxLayout()
        self.key_table = QtWidgets.QTableWidget(0, 2, kbox)
        self.key_table.setHorizontalHeaderLabels(["Driver", "Driven"])
        self.key_table.horizontalHeader().setStretchLastSection(True)
        self.key_table.verticalHeader().setVisible(False)
        self.key_table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.key_table.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
        self.key_table.setToolTip("The keys of the first selected driven attribute: driver value → driven value "
                                  "(double click to type). Selecting a key moves the driver (and in Pose mode the "
                                  "driven) to it.")
        self.key_table.itemChanged.connect(self._key_edited)
        self.key_table.itemSelectionChanged.connect(self._key_selected)
        h.addWidget(self.key_table, 2)
        self.preview = CurvePreview(self, kbox)
        self.preview.key_clicked.connect(lambda i: self.key_table.selectRow(i))
        h.addWidget(self.preview, 3)
        kl.addLayout(h)
        row = QtWidgets.QHBoxLayout()
        b = QtWidgets.QPushButton("Delete Key", kbox)
        b.setToolTip("Delete the selected key of the curve")
        b.clicked.connect(lambda _c=False: self.delete_key())
        pytips.tag(b, PY + "sdk.delete_key(0)   # index of the key")
        row.addWidget(b)
        b = QtWidgets.QPushButton("Remove Driver", kbox)
        b.setToolTip("Remove the drivers of the selected driven attributes (the attributes keep their value)")
        b.clicked.connect(lambda _c=False: self.remove_drivers())
        pytips.tag(b, PY + "sdk.remove_drivers()")
        row.addWidget(b)
        row.addStretch(1)
        kl.addLayout(row)
        split.addWidget(kbox)
        split.setSizes([theme.px(230), theme.px(260), theme.px(240)])

        bottom = QtWidgets.QHBoxLayout()
        self.key_btn = QtWidgets.QPushButton("Key", self)
        self.key_btn.setMinimumHeight(theme.px(30))
        self.key_btn.setStyleSheet("QPushButton{font-weight: bold;}")
        self.key_btn.setToolTip("Key every selected driven attribute at the driver's current value")
        self.key_btn.clicked.connect(lambda _c=False: self.key())
        pytips.tag(self.key_btn, PY + "sdk.key()")
        bottom.addWidget(self.key_btn, 2)
        b = QtWidgets.QPushButton("Drivers…", self)
        b.setToolTip("Overview of every driver / driven key of the scene (the Drivers editor)")
        b.clicked.connect(lambda _c=False: self._dk_mw.show_drivers() if hasattr(self._dk_mw, "show_drivers")
                          else None)
        pytips.tag(b, "import qt_shell\nqt_shell.api.drivers(show=True)")
        bottom.addWidget(b, 1)
        b = QtWidgets.QPushButton("Close", self)
        b.clicked.connect(self.close)
        bottom.addWidget(b, 1)
        lay.addLayout(bottom)
        self.status = QtWidgets.QLabel("", self)
        self.status.setStyleSheet("color: #9a9a9a;")
        lay.addWidget(self.status)
        self._update_hint()

    # --- show / hide
    def showEvent(self, ev):
        super().showEvent(ev)
        self.timer.start()
        if self.mode == "POSE":
            self._mute_loaded()
        self.refresh()

    def hideEvent(self, ev):
        self.timer.stop()
        self._unmute_all()
        if self.isWindow():                 # a dock's size is not the window's size
            try:
                QtCore.QSettings(SETTINGS, SETTINGS).setValue("sdk/geometry", self.saveGeometry())
            except Exception:
                pass
        super().hideEvent(ev)

    def set_docked(self, on):
        """True: a dock of the Qt Shell window (drag it to any side, tab it, float it); False: a separate window."""
        first = on and not QtCore.QSettings(SETTINGS, SETTINGS).contains("sdk/dock_area")
        Dockable.set_docked(self, on)
        if first:            # the first time: a tab next to Properties – the right column has no room for another dock
            mw = self._dk_mw
            props = getattr(mw, "docks", {}).get("properties")
            d = self._dk_dock
            try:
                if (props is not None and d is not None and props.isVisible() and not props.isFloating()
                        and mw.dockWidgetArea(props) == mw.dockWidgetArea(d)):
                    mw.tabifyDockWidget(props, d)
                    d.show()
                    d.raise_()
            except RuntimeError:
                pass
        if on:
            QtCore.QTimer.singleShot(0, self, self._dock_size)

    def _dock_size(self):
        """A new dock gets the room it needs (Qt gives a new dock next to others only its minimum)."""
        d = self._dk_dock
        mw = self._dk_mw
        try:
            if d is None or not d.isVisible() or d.isFloating():
                return
            area = mw.dockWidgetArea(d)
            if area in (QtCore.Qt.LeftDockWidgetArea, QtCore.Qt.RightDockWidgetArea):
                if d.height() < theme.px(520):
                    mw.resizeDocks([d], [min(theme.px(620), int(mw.height() * 0.7))], QtCore.Qt.Vertical)
                if d.width() < theme.px(440):
                    mw.resizeDocks([d], [theme.px(480)], QtCore.Qt.Horizontal)
            elif d.height() < theme.px(300):
                mw.resizeDocks([d], [theme.px(360)], QtCore.Qt.Vertical)
        except RuntimeError:
            pass

    def close(self):
        """Close: hides the window – or its dock when docked."""
        self.hide_window()
        return True

    def closeEvent(self, ev):
        self._unmute_all()
        super().closeEvent(ev)

    def _undone(self):
        """Undo steps are pushed with the drivers on – after an undo pause them again (Pose), or make sure none
        this window paused stays paused (Preview / closed)."""
        if self.isVisible() and self.mode == "POSE":
            self._muted.clear()
            self._mute_loaded()
        else:
            for ob_name, bone, idkind, path, index in list(self._ever):
                fc = find_driver(Item(ob_name, bone), Attr("", idkind, path, index))
                if fc is not None and fc.mute:
                    fc.mute = False
        if self.isVisible():
            self.refresh()

    def _file_loaded(self):
        self._muted.clear()          # the new file has its own drivers
        self.refresh()

    # --- state helpers
    def _update_hint(self):
        if self.mode == "POSE":
            t = ("Pose: the drivers of the loaded driven attributes are paused. Pose the driver, pose the driven, "
                 "press Key – repeat for every pose. Switch to Preview to try it.")
        else:
            t = "Preview: the drivers work – move the driver to see the driven follow. Switch to Pose to add keys."
        self.hint.setText(t)

    def _driven_items(self):
        sel = [self.driven[self.driven_list.row(i)] for i in self.driven_list.selectedItems()]
        return sel or list(self.driven)

    def _first_item(self):
        items = self._driven_items()
        return items[0] if items else None

    def _driver_attr(self):
        it = self.driver_tree.selectedItems()
        if not it or self.driver is None:
            return None
        i = self.driver_tree.indexOfTopLevelItem(it[0])
        return self.driver_attrs[i] if 0 <= i < len(self.driver_attrs) else None

    def _driven_attr_keys(self):
        return [tuple(it.data(0, QtCore.Qt.UserRole)) for it in self.driven_tree.selectedItems()]

    # --- loading
    def _selected_items(self):
        ctx = bpy.context
        out = []
        try:
            if ctx.mode == "POSE":
                for ob in [o for o in ctx.selected_objects if o.type == "ARMATURE"] or \
                        ([ctx.object] if ctx.object else []):
                    for pb in ob.pose.bones:
                        if pb.select:
                            out.append(Item(ob.name, pb.name))
            else:
                obs = list(ctx.selected_objects)
                act = ctx.view_layer.objects.active
                if act is not None and act not in obs:
                    obs.insert(0, act)
                out = [Item(o.name) for o in obs]
        except Exception:
            pass
        return out

    def load_driver(self, ob_name=None, bone=None):
        """The driver: by name, else the active object (in Pose Mode the active bone)."""
        if ob_name is None:
            ctx = bpy.context
            ob = ctx.view_layer.objects.active
            if ob is None:
                self._say("Select the driver first.")
                return None
            bone = None
            if ctx.mode == "POSE" and ob.type == "ARMATURE":
                ab = ob.data.bones.active
                bone = ab.name if ab is not None else None
            item = Item(ob.name, bone)
        else:
            item = Item(ob_name, bone)
        if item.resolve()[0] is None:
            self._say(f"No such driver: {item.label()}")
            return None
        self._unmute_all()
        self.driver = item
        self.driven = [d for d in self.driven if d != item]
        self._rebuild()
        if self.mode == "POSE" and self.isVisible():
            self._mute_loaded()
        self._say(f"Driver: {item.label()}")
        return item

    def load_driven(self, names=None, add=False):
        """The driven: object names (or (object, bone) pairs), else the selected objects / bones; add=True keeps
        the ones loaded before."""
        if names is None:
            items = self._selected_items()
        else:
            items = [Item(n[0], n[1]) if isinstance(n, (tuple, list)) else Item(n) for n in names]
        items = [i for i in items if i.resolve()[0] is not None and i != self.driver]
        self._unmute_all()
        if add:
            items = list(self.driven) + [i for i in items if i not in self.driven]
        self.driven = items
        self._rebuild()
        if self.mode == "POSE" and self.isVisible():
            self._mute_loaded()
        self._say(f"Driven: {', '.join(i.label() for i in items) or '–'}")
        return items

    def set_driver_attribute(self, label):
        """Picks the driver attribute by its label ('Translate X', 'Rotate Z', a custom property …)."""
        for i, a in enumerate(self.driver_attrs):
            if a.label == label:
                it = self.driver_tree.topLevelItem(i)
                self.driver_tree.setCurrentItem(it)
                self.driver_tree.scrollToItem(it)
                return True
        return False

    def set_driven_attributes(self, labels):
        """Picks the driven attributes by their labels."""
        self.driven_tree.clearSelection()
        n = 0
        for i in range(self.driven_tree.topLevelItemCount()):
            it = self.driven_tree.topLevelItem(i)
            if it.text(0) in labels:
                it.setSelected(True)
                if not n:
                    self.driven_tree.scrollToItem(it)
                n += 1
        return n

    def select_driven_items(self, names):
        """Picks driven objects / bones of the list (labels 'Obj' or 'Rig : bone'); empty = all."""
        self.driven_list.clearSelection()
        for i, d in enumerate(self.driven):
            if d.label() in names:
                self.driven_list.item(i).setSelected(True)

    def _rebuild(self):
        self._building = True
        try:
            keep_d = self._driver_attr().label if self._driver_attr() else None
            keep_v = set(self._driven_attr_keys())
            self.driver_tree.clear()
            self.driver_attrs = attributes(self.driver, for_driver=True) if self.driver else []
            self.driver_label.setText(self.driver.label() if self.driver else "–")
            for a in self.driver_attrs:
                QtWidgets.QTreeWidgetItem(self.driver_tree, [a.label, ""])
            if keep_d:
                self.set_driver_attribute(keep_d)
            elif self.driver_attrs:
                self.driver_tree.setCurrentItem(self.driver_tree.topLevelItem(0))
            sel_names = {self.driven_list.item(i).text() for i in range(self.driven_list.count())
                         if self.driven_list.item(i).isSelected()}
            self.driven_list.clear()
            for d in self.driven:
                it = QtWidgets.QListWidgetItem(d.label(), self.driven_list)
                if d.label() in sel_names:
                    it.setSelected(True)
            self._fill_driven_attrs(keep_v)
        finally:
            self._building = False
        self.refresh()

    def _fill_driven_attrs(self, keep=()):
        self.driven_tree.clear()
        item = self._first_item()
        if item is None:
            return
        # the attributes all chosen driven items have (same label + path tail)
        common = None
        for d in self._driven_items():
            ks = [(a.label, a.idkind, a.path[len(d.base()):] if a.path.startswith(d.base()) else a.path, a.index)
                  for a in attributes(d)]
            common = ks if common is None else [k for k in common if k in ks]
        for a in attributes(item):
            tail = a.path[len(item.base()):] if a.path.startswith(item.base()) else a.path
            if (a.label, a.idkind, tail, a.index) not in (common or []):
                continue
            it = QtWidgets.QTreeWidgetItem(self.driven_tree, [a.label, ""])
            it.setData(0, QtCore.Qt.UserRole, [a.idkind, tail, a.index])
            if (a.idkind, tail, a.index) in keep:
                it.setSelected(True)

    def _driven_items_changed(self):
        if self._building:
            return
        keep = set(self._driven_attr_keys())
        self._building = True
        try:
            self._fill_driven_attrs(keep)
        finally:
            self._building = False
        self.refresh()

    def _selection_changed(self):
        if not self._building:
            self.refresh()

    def _attr_of(self, item, row_key):
        """Attr of item for a driven-tree row key (idkind, path tail, index)."""
        idkind, tail, index = row_key
        path = (item.base() + tail) if idkind == "OBJECT" else tail
        for a in attributes(item):
            if a.idkind == idkind and a.path == path and a.index == index:
                return a
        return None

    # --- live values
    def _tick(self):
        if not self.isVisible():
            return
        self._update_values()
        self.preview.update()

    def _fmt(self, v, attr):
        if v is None:
            return "–"
        v = v * attr.fac()
        return f"{v:.3f}".rstrip("0").rstrip(".") if abs(v) < 1e5 else f"{v:.4g}"

    def _update_values(self):
        if self.driver is not None:
            for i, a in enumerate(self.driver_attrs):
                it = self.driver_tree.topLevelItem(i)
                if it is not None:
                    it.setText(1, self._fmt(get_value(self.driver, a), a))
        item = self._first_item()
        if item is None:
            return
        purple = QtGui.QBrush(QtGui.QColor(DRIVEN_COLOR))
        plain = QtGui.QBrush(QtGui.QColor("#d0d0d0"))
        by_item = {}
        for d in self._driven_items():
            amap = {}
            for a in attributes(d):
                tail = a.path[len(d.base()):] if a.idkind == "OBJECT" and a.path.startswith(d.base()) else a.path
                amap[(a.idkind, tail, a.index)] = a
            by_item[d] = amap
        for i in range(self.driven_tree.topLevelItemCount()):
            it = self.driven_tree.topLevelItem(i)
            k = tuple(it.data(0, QtCore.Qt.UserRole))
            a = by_item.get(item, {}).get(k)
            if a is None:
                continue
            it.setText(1, self._fmt(get_value(item, a), a))
            driven = any(amap.get(k) is not None and find_driver(d, amap[k]) is not None
                         for d, amap in by_item.items())
            it.setForeground(0, purple if driven else plain)
            it.setForeground(1, purple if driven else plain)

    def refresh(self):
        """Reads the values, the driver and its keys again."""
        try:
            self._update_values()
            self._fill_keys()
        except Exception:
            bridge.log("Set Driven Key:\n" + traceback.format_exc(), "ERROR")
        self.preview.update()

    # --- the curve of the first selected driven attribute
    def current_curve(self):
        """(fcurve, driver attr, driven attr, driver value now, driven value now) or None."""
        item = self._first_item()
        keys = self._driven_attr_keys()
        if item is None or not keys:
            return None
        vattr = self._attr_of(item, keys[0])
        if vattr is None:
            return None
        fc = find_driver(item, vattr)
        if fc is None:
            return None
        dattr = self._driver_attr()
        if dattr is None:
            dattr = Attr("Driver", "OBJECT", "", None)
        xcur = get_value(self.driver, dattr) if self.driver is not None and dattr.path else None
        return fc, dattr, vattr, xcur, get_value(item, vattr)

    def selected_key_index(self):
        rows = self.key_table.selectionModel().selectedRows() if self.key_table.selectionModel() else []
        return rows[0].row() if rows else None

    def _fill_keys(self):
        info = self.current_curve()
        self._building = True
        try:
            sel = self.selected_key_index()
            self.key_table.setRowCount(0)
            if info is None:
                item = self._first_item()
                keys = self._driven_attr_keys()
                if item is not None and keys:
                    self.driver_info.setText("No driver on this attribute yet – Key creates one.")
                else:
                    self.driver_info.setText("Pick a driven attribute to see its driver and keys.")
                self.driver_info.setStyleSheet("color: #9a9a9a;")
                return
            fc, dattr, vattr, _x, _y = info
            text, ok = describe(fc)
            self.driver_info.setText(text + ("" if ok else "   ⚠ invalid – check the driver object / attribute"))
            self.driver_info.setStyleSheet(f"color: {DRIVEN_COLOR};" if ok else "color: #e06060;")
            self.key_table.setHorizontalHeaderLabels([f"Driver ({dattr.label})", f"Driven ({vattr.label})"])
            for i, kp in enumerate(fc.keyframe_points):
                self.key_table.insertRow(i)
                for c, (v, a) in enumerate(((kp.co[0], dattr), (kp.co[1], vattr))):
                    self.key_table.setItem(i, c, QtWidgets.QTableWidgetItem(self._fmt(v, a)))
            if sel is not None and sel < self.key_table.rowCount():
                self.key_table.selectRow(sel)
        finally:
            self._building = False

    def _key_edited(self, cell):
        if self._building:
            return
        info = self.current_curve()
        if info is None:
            return
        fc, dattr, vattr, _x, _y = info
        try:
            val = float(cell.text().replace(",", "."))
        except ValueError:
            self._fill_keys()
            return
        i, c = cell.row(), cell.column()
        if i >= len(fc.keyframe_points):
            return
        kp = fc.keyframe_points[i]
        fac = (dattr if c == 0 else vattr).fac()
        new = val / fac
        d = new - kp.co[c]
        co, hl, hr = list(kp.co), list(kp.handle_left), list(kp.handle_right)
        co[c] += d
        hl[c] += d
        hr[c] += d
        kp.co, kp.handle_left, kp.handle_right = co, hl, hr
        fc.update()
        self._after_edit("Edit Driven Key")

    def _key_selected(self):
        if self._building:
            return
        i = self.selected_key_index()
        if i is not None:
            self.go_to_key(i)
        self.preview.update()

    def go_to_key(self, index):
        """Moves the driver to the key's driver value; in Pose mode also the driven attribute to its value."""
        info = self.current_curve()
        if info is None or self.driver is None:
            return False
        fc, dattr, vattr, _x, _y = info
        if index >= len(fc.keyframe_points) or not dattr.path:
            return False
        kp = fc.keyframe_points[index]
        set_value(self.driver, dattr, kp.co[0])
        if self.mode == "POSE":
            keys = self._driven_attr_keys()
            for d in self._driven_items():
                a = self._attr_of(d, keys[0]) if keys else None
                if a is not None:
                    dfc = find_driver(d, a)
                    if dfc is not None:
                        set_value(d, a, dfc.evaluate(kp.co[0]))
        self._reevaluate()
        self.refresh()
        return True

    # --- Pose / Preview
    def set_mode(self, mode):
        """POSE (drivers of the loaded driven attributes paused – pose and Key) or PREVIEW (drivers work)."""
        self.mode = "PREVIEW" if mode == "PREVIEW" else "POSE"
        (self.preview_btn if self.mode == "PREVIEW" else self.pose_btn).setChecked(True)
        if self.mode == "POSE":
            self._mute_loaded()
        else:
            self._unmute_all()
            self._reevaluate()
        self._update_hint()
        self.refresh()

    def _mute_loaded(self):
        for d in self.driven:
            for a in attributes(d):
                fc = find_driver(d, a)
                if fc is not None and not fc.mute:
                    fc.mute = True
                    k = (d.ob_name, d.bone, a.idkind, a.path, a.index)
                    self._muted.add(k)
                    self._ever.add(k)

    def _iter_muted(self):
        for ob_name, bone, idkind, path, index in list(self._muted):
            it = Item(ob_name, bone)
            fc = find_driver(it, Attr("", idkind, path, index))
            yield (ob_name, bone, idkind, path, index), fc

    def _unmute_all(self, keep=False):
        for k, fc in self._iter_muted():
            if fc is not None:
                fc.mute = False
            if not keep:
                self._muted.discard(k)
        if not keep:
            self._muted.clear()

    def _remute(self):
        for _k, fc in self._iter_muted():
            if fc is not None:
                fc.mute = True

    # --- keying
    def set_tangents(self, tangent):
        """Tangents of new keys: SPLINE, LINEAR, FLAT or STEPPED."""
        i = self.tangent_combo.findData(tangent)
        if i >= 0:
            self.tangent_combo.setCurrentIndex(i)
        self.tangent = tangent

    def set_infinity(self, mode):
        """CONSTANT or LINEAR before the first / after the last key – for new keys and the shown curves."""
        self.infinity = mode
        i = self.inf_combo.findData(mode)
        if i >= 0 and self.inf_combo.currentIndex() != i:
            self.inf_combo.setCurrentIndex(i)
        changed = False
        keys = self._driven_attr_keys()
        for d in self._driven_items():
            for k in keys:
                a = self._attr_of(d, k)
                fc = find_driver(d, a) if a is not None else None
                if fc is not None and fc.extrapolation != mode:
                    fc.extrapolation = mode
                    changed = True
        if changed:
            self._after_edit("Driven Key Infinity")

    def key(self):
        """Keys every selected driven attribute of the chosen driven items at the driver's current value
        (Maya's Key button). Returns the number of keys set."""
        if self.driver is None:
            self._say("Load a driver first.")
            return 0
        dattr = self._driver_attr()
        if dattr is None:
            self._say("Pick a driver attribute.")
            return 0
        keys = self._driven_attr_keys()
        if not keys:
            self._say("Pick the driven attributes.")
            return 0
        x = get_value(self.driver, dattr)
        if x is None:
            self._say("The driver attribute can't be read.")
            return 0
        n = 0
        notes = []
        for d in self._driven_items():
            for k in keys:
                a = self._attr_of(d, k)
                if a is None:
                    continue
                y = get_value(d, a)
                if y is None:
                    continue
                fc, msg = ensure_driver(d, a, self.driver, dattr)
                if fc is None:
                    notes.append(msg)
                    continue
                if msg:
                    notes.append(msg)
                kp = fc.keyframe_points.insert(x, y)
                _apply_tangent(kp, self.tangent)
                fc.extrapolation = self.infinity
                fc.update()
                if self.mode == "POSE":
                    fc.mute = True
                    k = (d.ob_name, d.bone, a.idkind, a.path, a.index)
                    self._muted.add(k)
                    self._ever.add(k)
                n += 1
        self._after_edit("Set Driven Key")
        self._say(f"Keyed {n} driven attribute{'s' if n != 1 else ''} at {dattr.label} = "
                  f"{self._fmt(x, dattr)}" + ("  ·  " + "; ".join(notes) if notes else ""))
        return n

    def delete_key(self, index=None):
        """Deletes a key (index, default: the selected one) of the first selected driven attribute's curve."""
        info = self.current_curve()
        if info is None:
            return False
        fc = info[0]
        i = self.selected_key_index() if index is None else index
        if i is None or i >= len(fc.keyframe_points):
            return False
        fc.keyframe_points.remove(fc.keyframe_points[i])
        fc.update()
        self._after_edit("Delete Driven Key")
        return True

    def remove_drivers(self):
        """Removes the drivers of the selected driven attributes (the attributes keep their current value)."""
        keys = self._driven_attr_keys()
        n = 0
        for d in self._driven_items():
            for k in keys:
                a = self._attr_of(d, k)
                if a is None or find_driver(d, a) is None:
                    continue
                val = get_value(d, a)
                idb = id_of(d, a.idkind)
                try:
                    if a.index is not None:
                        idb.driver_remove(a.path, a.index)
                    else:
                        idb.driver_remove(a.path)
                    n += 1
                except Exception as ex:
                    bridge.log(f"Set Driven Key: {ex}", "WARNING")
                self._muted.discard((d.ob_name, d.bone, a.idkind, a.path, a.index))
                if val is not None:
                    set_value(d, a, val)
        self._after_edit("Remove Drivers")
        self._say(f"Removed {n} driver{'s' if n != 1 else ''}")
        return n

    def keys(self):
        """[(driver value, driven value)] of the first selected driven attribute (Blender units)."""
        info = self.current_curve()
        if info is None:
            return []
        return [(kp.co[0], kp.co[1]) for kp in info[0].keyframe_points]

    def select_in_scene(self, which="driver"):
        """Selects the driver or the driven objects / bones in the 3D view."""
        items = [self.driver] if which == "driver" and self.driver else list(self.driven)
        if not items:
            return
        try:
            if bpy.context.mode == "POSE":
                for ob in bpy.context.selected_objects:
                    if ob.pose:
                        for pb in ob.pose.bones:
                            pb.select = False
            else:
                for ob in bpy.context.selected_objects:
                    ob.select_set(False)
            for it in items:
                ob, pb = it.resolve()
                if ob is None:
                    continue
                if pb is not None:
                    pb.select = True
                    if bpy.context.mode == "POSE":
                        ob.data.bones.active = ob.data.bones.get(pb.name)
                else:
                    ob.select_set(True)
                    bpy.context.view_layer.objects.active = ob
        except Exception as ex:
            bridge.log(f"Set Driven Key select: {ex}", "WARNING")
        try:
            self.hub.selection_changed.emit()
        except Exception:
            pass

    # --- helpers
    @staticmethod
    def _reevaluate():
        try:
            bpy.context.view_layer.update()
            sc = bpy.context.scene
            sc.frame_set(sc.frame_current)
        except Exception:
            pass

    def _after_edit(self, message):
        self._reevaluate()
        # the undo step is stored with the drivers on: undo / redo never bring back a paused driver
        self._unmute_all(keep=True)
        bridge.undo_push(message)
        self._remute()
        self.refresh()
        try:
            self.hub.data_changed.emit()
        except Exception:
            pass

    def _say(self, text):
        self.status.setText(text)
        bridge.log(f"Set Driven Key: {text}", "INFO")


def show(win):
    """Opens (raises) the Set Driven Key window of the main window."""
    w = getattr(win, "set_driven_key_win", None)
    try:
        if w is not None:
            w.isVisible()
    except RuntimeError:
        w = None
    if w is None:
        w = SetDrivenKey(win.hub, win)
        win.set_driven_key_win = w
    w.present_window()          # a window in front of Qt Shell, or its dock (Dock button)
    if w.docked:
        QtCore.QTimer.singleShot(0, w, w._dock_size)
    if w.driver is None:
        try:
            if bpy.context.view_layer.objects.active is not None:
                w.load_driver()
        except Exception:
            pass
    return w
