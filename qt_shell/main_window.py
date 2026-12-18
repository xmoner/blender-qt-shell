"""Qt Shell main window: menus, docks, viewport, render, last operation, search."""
import math
import os
import time
import traceback
import tempfile

import bpy
from PySide6 import QtCore, QtGui, QtWidgets

from . import app as shell_app
from . import icons, keymap
from . import pytips
from . import annotate, api, bridge, fake_ui, rna_widgets as rw, theme
from .bridge import run_op, tr
from .console import Console
from .node_editor import NodeEditor
from .uv_editor import UVEditor
from .outliner import Outliner
from .properties import PropertiesEditor
from .sidebar import Sidebar
from .text_editor import TextEditor
from . import scripts
from .qt_ui import LazyMenu, PopoverMenu
from .timeline import Timeline
from .graph_editor import GraphEditor
from .viewport import ViewportArea
from .render_view import RenderView

MODE_MENUS = {
    "add": {"OBJECT": "VIEW3D_MT_add", "EDIT_MESH": "VIEW3D_MT_mesh_add",
            "EDIT_CURVE": "VIEW3D_MT_curve_add", "EDIT_ARMATURE": "VIEW3D_MT_armature_add"},
    "object": {"OBJECT": "VIEW3D_MT_object", "EDIT_MESH": "VIEW3D_MT_edit_mesh",
               "EDIT_CURVE": "VIEW3D_MT_edit_curve", "POSE": "VIEW3D_MT_pose",
               "SCULPT": "VIEW3D_MT_sculpt", "EDIT_ARMATURE": "VIEW3D_MT_edit_armature",
               "PAINT_VERTEX": "VIEW3D_MT_paint_vertex"},
    "select": {"OBJECT": "VIEW3D_MT_select_object", "EDIT_MESH": "VIEW3D_MT_select_edit_mesh",
               "EDIT_CURVE": "VIEW3D_MT_select_edit_curve", "POSE": "VIEW3D_MT_select_pose",
               "EDIT_ARMATURE": "VIEW3D_MT_select_edit_armature"},
}
MODE_ICONS = {"OBJECT": "object_mode", "EDIT": "edit_mode", "SCULPT": "sculpt_mode", "VERTEX_PAINT": "vertex_paint",
              "WEIGHT_PAINT": "weight_paint", "TEXTURE_PAINT": "texture_paint", "POSE": "pose_mode"}
MODES = [("OBJECT", "Object Mode"), ("EDIT", "Edit Mode"), ("SCULPT", "Sculpt Mode"),
         ("VERTEX_PAINT", "Vertex Paint"), ("WEIGHT_PAINT", "Weight Paint"),
         ("TEXTURE_PAINT", "Texture Paint"), ("POSE", "Pose Mode")]
try:
    from . import bl_info as _bl_info
    _QT_SHELL_VERSION = ".".join(str(v) for v in _bl_info["version"])
except Exception:
    _QT_SHELL_VERSION = "?"

DISCARDING_OPS = {"wm.open_mainfile", "wm.read_homefile", "wm.revert_mainfile",
                  "wm.recover_last_session", "wm.recover_auto_save", "wm.read_factory_settings"}


# icons of the 3D view header menus (View, Select, Add, Object, Mesh, Vertex, Edge, Face, UV …) –
# matched on the menu's idname, first match wins
_HEADER_ICONS = [
    ("_MT_view", "HIDE_OFF"), ("_MT_select", "RESTRICT_SELECT_OFF"), ("_MT_add", "ADD"),
    ("_MT_mesh_add", "ADD"), ("_MT_armature_add", "ADD"), ("_MT_curve_add", "ADD"),
    ("_MT_edit_mesh_vertices", "VERTEXSEL"), ("_MT_edit_mesh_edges", "EDGESEL"),
    ("_MT_edit_mesh_faces", "FACESEL"), ("_MT_uv_map", "UV"), ("_MT_edit_mesh", "EDITMODE_HLT"),
    ("_MT_object", "OBJECT_DATAMODE"), ("_MT_pose", "POSE_HLT"), ("_MT_edit_armature", "ARMATURE_DATA"),
    ("_MT_edit_curve_ctrlpoints", "CURVE_BEZCURVE"), ("_MT_edit_curve_segments", "CURVE_BEZCURVE"),
    ("_MT_edit_curve", "CURVE_DATA"), ("_MT_edit_surface", "SURFACE_DATA"), ("_MT_edit_text", "FONT_DATA"),
    ("_MT_edit_meta", "META_DATA"), ("_MT_edit_lattice", "LATTICE_DATA"), ("_MT_edit_font", "FONT_DATA"),
    ("_MT_edit_greasepencil", "GREASEPENCIL"), ("_MT_greasepencil", "GREASEPENCIL"), ("_MT_gpencil", "GREASEPENCIL"),
    ("_MT_stroke", "STROKE"), ("_MT_weight", "MOD_VERTEX_WEIGHT"), ("_MT_paint_weight", "MOD_VERTEX_WEIGHT"),
    ("_MT_paint_vertex", "VPAINT_HLT"), ("_MT_paint", "TPAINT_HLT"), ("_MT_brush", "BRUSH_DATA"),
    ("_MT_sculpt", "SCULPTMODE_HLT"), ("_MT_mask", "MOD_MASK"), ("_MT_face_sets", "FACE_MAPS"),
    ("_MT_particle", "PARTICLEMODE"), ("_MT_image", "IMAGE_DATA"),
]


def _header_menu_icon(mid):
    """Blender icon for a 3D view header menu (None when there is no fitting one)."""
    from . import blicons
    m = mid.lower()
    for key, name in _HEADER_ICONS:
        if key.lower() in m and blicons.has(name):
            return blicons.icon(name)
    return None


def _mode_menu(kind):
    def resolve():
        mode = bpy.context.mode
        table = MODE_MENUS[kind]
        return table.get(mode, table["OBJECT"])
    return resolve


class _HeaderScroll(QtWidgets.QScrollArea):
    """The 3D view header: when it is wider than the view, the mouse wheel scrolls it (like Blender)."""

    def wheelEvent(self, ev):
        sb = self.horizontalScrollBar()
        if sb.maximum() <= 0:
            return super().wheelEvent(ev)
        d = ev.angleDelta()
        step = d.y() if abs(d.y()) >= abs(d.x()) else d.x()
        sb.setValue(sb.value() - int(step / 2))
        ev.accept()


# ---------------------------------------------------------------- last operation (redo)
class LastOperatorPanel(QtWidgets.QWidget):
    """Redo panel. Blender does not register operators called from Python in wm.operators,
    so we keep the parameters ourselves (dict) and build the widgets from the operator's RNA definitions."""

    SKIP = {"filepath", "directory", "files", "filter_glob", "filename", "check_existing"}

    def __init__(self, hub):
        super().__init__()
        self.lay = QtWidgets.QVBoxLayout(self)
        self.lay.setContentsMargins(4, 4, 4, 4)
        self.title = QtWidgets.QLabel("No operation")
        self.title.setStyleSheet("font-weight:bold;")
        self.lay.addWidget(self.title)
        self.lay.addStretch(1)
        self.form = None
        self.idname = None
        self.values = {}
        self._redoing = False         # an undo + run is in flight (the run happens in a later tick)
        self._pending = False         # values changed while it was in flight → redo again afterwards
        self._applied = None          # values of the last finished run
        self._has_step = False        # the last run left an undo step (else the next redo must not undo)
        self._mark = None             # undo state right after the last run – see _stale()
        self._mode0 = None            # the mode the operator started in – an undo must land there again
        # throttle, not debounce: while a number is dragged the operator is redone continuously
        # (~30 ms apart, one redo at a time) instead of only 250 ms after the last change
        self._timer = QtCore.QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(30)
        self._timer.timeout.connect(self._redo)
        self.hub = hub
        hub.op_done.connect(self.on_op)
        hub.file_loaded.connect(self.clear)
        hub.undo_done.connect(self._check_stale)
        # later steps (selection clicks, Qt G / R / S, mode changes …) hide the panel like Blender's
        for sig in (hub.selection_changed, hub.data_changed, hub.mode_changed):
            sig.connect(lambda *_a: QtCore.QTimer.singleShot(0, self._check_stale))

    def clear(self):
        if self.form is not None:
            # out of the layout now – deleteLater alone left old forms stacked when operators ran
            # quickly one after another (Blender timer, no Qt event loop pass in between)
            self.form.hide()
            self.lay.removeWidget(self.form)
            self.form.setParent(None)
            self.form.deleteLater()
            self.form = None
        self.title.setText("No operation")
        self.idname = None
        self._mark = None

    @staticmethod
    def _now_mark():
        try:
            mode = bpy.context.mode
        except Exception:
            mode = ""
        return (bridge.Flags.undo_pushes, bridge.Flags.reload_count, mode)

    def _stale(self):
        """The operator's undo step is no longer the last one: an undo / redo, a selection click or any other
        edit came after it. A redo (undo + run again) would then undo that later step instead – after Ctrl+Z
        even the step before the operator (Bisect ran again in Object Mode: poll() failed). Blender hides
        its panel then too."""
        return self._mark is not None and self._mark != self._now_mark()

    def _check_stale(self):
        if self.idname and not self._redoing and self._stale():
            self.clear()

    def on_op(self, idname, props, result):
        if self._redoing or idname.startswith(("ed.", "wm.", "screen.", "qtshell.")):
            return
        if "FINISHED" not in (result or set()):
            return
        try:
            op = bridge.get_op(idname)
            rna = op.get_rna_type()
            opts = set(getattr(op, "bl_options", None) or getattr(rna, "bl_options", None) or {"UNDO"})
        except Exception:
            return
        if "UNDO" not in opts:
            return
        defs = [p for p in rna.properties
                if p.identifier != "rna_type" and p.identifier not in self.SKIP
                and not getattr(p, "is_hidden", False) and p.type not in ("POINTER", "COLLECTION")]
        self.clear()
        if not defs:
            return
        self.idname = idname
        self.values = dict(props)
        self._applied = dict(props)
        self._pending = False
        self._has_step = True
        self._mark = self._now_mark()
        self._mode0 = bridge.Flags.mode_before_op or None
        self.title.setText(tr(rna.name))
        self.form = QtWidgets.QWidget()
        fl = QtWidgets.QVBoxLayout(self.form)
        fl.setContentsMargins(0, 0, 0, 0)
        fl.setSpacing(3)
        for p in defs:
            w = self._widget(p)
            if w is None:
                continue
            if p.type == "BOOLEAN" and not getattr(p, "array_length", 0):
                fl.addWidget(w)
            else:
                fl.addWidget(rw.labeled_row(tr(p.name), w))
        self.lay.insertWidget(1, self.form)

    def _default(self, p):
        if p.identifier in self.values:
            return self.values[p.identifier]
        if p.type == "ENUM":
            return set(p.default_flag) if p.is_enum_flag else p.default
        if getattr(p, "array_length", 0) and p.type in ("INT", "FLOAT", "BOOLEAN"):
            return tuple(p.default_array)
        return p.default

    def _set(self, ident, value):
        self.values[ident] = value
        if not self._timer.isActive():
            self._timer.start()

    def _widget(self, p):
        ident = p.identifier
        val = self._default(p)
        if p.type == "BOOLEAN" and not getattr(p, "array_length", 0):
            w = QtWidgets.QCheckBox(tr(p.name))
            w.setChecked(bool(val))
            w.toggled.connect(lambda v, i=ident: self._set(i, bool(v)))
            return w
        if p.type in ("INT", "FLOAT"):
            n = getattr(p, "array_length", 0)
            vals = list(val) if n else [val]
            box = QtWidgets.QWidget()
            bl = QtWidgets.QVBoxLayout(box)
            bl.setContentsMargins(0, 0, 0, 0)
            bl.setSpacing(1)
            angle = p.subtype == "ANGLE"
            spins = []
            for k, v in enumerate(vals):
                s = rw.DragSpin(p.type == "INT")
                s.setRange(max(p.hard_min, -1e9) if not angle else -1e6, min(p.hard_max, 1e9) if not angle else 1e6)
                if p.type == "FLOAT":
                    s.setDecimals(3)
                    s.drag_step = 1.0 if angle else max((p.step or 3) / 100.0, 0.001)
                if angle:
                    s.setSuffix("°")
                    v = math.degrees(v)
                elif p.subtype in ("DISTANCE",):
                    s.setSuffix(" m")
                if n:
                    s.setPrefix(rw.AXES[k] + ": " if k < 4 else "")
                s.setValue(v)
                spins.append(s)
                bl.addWidget(s)

            def changed(_v=None, spins=spins, ident=ident, n=n, angle=angle, is_int=p.type == "INT"):
                out = []
                for s in spins:
                    x = s.value()
                    x = math.radians(x) if angle else x
                    out.append(int(round(x)) if is_int else x)
                self._set(ident, tuple(out) if n else out[0])
            for s in spins:
                s.valueChanged.connect(changed)
            return box
        if p.type == "ENUM" and not p.is_enum_flag:
            if not len(p.enum_items):        # dynamic enum (e.g. Orientation) – Python sees no items
                return None
            w = rw.NoWheelCombo()
            for e in p.enum_items:
                w.addItem(tr(e.name), e.identifier)
            w.setCurrentIndex(max(0, w.findData(val)))
            w.activated.connect(lambda i, w=w, ident=ident: self._set(ident, w.itemData(i)))
            return w
        if p.type == "STRING":
            w = QtWidgets.QLineEdit(str(val or ""))
            w.editingFinished.connect(lambda w=w, ident=ident: self._set(ident, w.text()))
            return w
        return None

    def _redo(self):
        if not self.idname:
            return
        if self._redoing:                    # never a second undo before the previous run finished
            self._pending = True
            return
        if self.values == self._applied:
            return
        if self._stale():
            self.clear()
            return
        # undo and the re-run must happen in different ticks of Blender's loop,
        # otherwise the depsgraph works with data that undo has just freed (crash).
        self._redoing = True
        self.hub.redo_burst()               # Properties waits with its full rebuild until the drag settles
        idname, values = self.idname, dict(self.values)
        if self._has_step:
            self.hub.hold_frame(True)       # the 3D view keeps its picture until the new run
            run_op("ed.undo")

        mode = self._mode0

        def again():
            try:
                if self._has_step and mode and self._now_mark()[2] != mode:
                    # the undo left the mode the operator ran in – it went past the operator's own step
                    # (a mode change without an undo step): put it back and stop adjusting
                    run_op("ed.redo")
                    bridge.log(f"Adjust Last Operation: {idname} can't be adjusted any more "
                               "(its undo step is gone).", "WARNING")
                    self.clear()
                    return
                res = run_op(idname, values)
                self._has_step = "FINISHED" in (res or set())
                self._applied = values
                self._mark = self._now_mark()
                self._mode0 = bridge.Flags.mode_before_op or mode
            finally:
                self._redoing = False
                self.hub.hold_frame(False)
            if self._pending and self.idname == idname:
                self._pending = False
                self._timer.start()
        bridge.later(again, 0.0)


# ---------------------------------------------------------------- F3 search
class OperatorSearch(QtWidgets.QDialog):
    """F3: like Blender's menu search – the menu items of the current mode (Object ▸ Apply ▸ Scale …)
    first, then all operators; operators that can't run here (poll fails) are greyed at the end."""
    _cache = None
    MENUS = True

    def __init__(self, parent):
        super().__init__(parent, QtCore.Qt.Popup)
        self.resize(520, 420)
        lay = QtWidgets.QVBoxLayout(self)
        self.edit = QtWidgets.QLineEdit()
        self.edit.setPlaceholderText("Search menus and operators…" if self.MENUS else "Search operator…")
        self.edit.textChanged.connect(self._filter)
        self.edit.returnPressed.connect(self._accept)
        lay.addWidget(self.edit)
        self.list = QtWidgets.QListWidget()
        self.list.itemActivated.connect(lambda _i: self._accept())
        lay.addWidget(self.list)
        self.edit.installEventFilter(self)
        self._entries = None
        if self.MENUS:
            from . import menufind
            try:
                ents = menufind.menu_entries(parent.window() if parent is not None else parent)
            except Exception:
                ents = []
            for name, idname in self.items():
                e = menufind.Entry(name, idname, menufind.OPERATOR, lambda i=idname: run_op(i))
                e.idname = idname
                ents.append(e)
            self._entries = ents
        self._filter("")

    @classmethod
    def items(cls):
        if cls._cache is None:
            out = []
            for mod_name in dir(bpy.ops):
                if mod_name.startswith("_"):
                    continue
                mod = getattr(bpy.ops, mod_name)
                for op_name in dir(mod):
                    if op_name.startswith("_"):
                        continue
                    idname = f"{mod_name}.{op_name}"
                    try:
                        name = tr(getattr(mod, op_name).get_rna_type().name)
                    except Exception:
                        continue
                    out.append((name or idname, idname))
            out.sort(key=lambda t: t[0].lower())
            cls._cache = out
        return cls._cache

    def _filter(self, text):
        self.list.clear()
        if self._entries is not None:
            from . import menufind
            if text.strip():
                hits = menufind.search(self._entries, text)[:300]
            else:
                hits = [e for e in self._entries if e.kind == menufind.MENU][:300]
            for e in hits:
                label = (f"{e.where} ▸ {e.name}" if e.kind == menufind.MENU
                         else f"{e.name}    —  {e.where}")
                it = QtWidgets.QListWidgetItem(label)
                if e.icon is not None and not e.icon.isNull():
                    it.setIcon(e.icon)
                if not e.enabled:
                    it.setFlags(it.flags() & ~QtCore.Qt.ItemIsEnabled)
                    it.setToolTip("Can't run here (wrong editor / mode or nothing selected)")
                it.setData(QtCore.Qt.UserRole, e)
                self.list.addItem(it)
            self._select_first()
            return
        words = text.lower().split()
        n = 0
        for name, idname in self.items():
            hay = f"{name} {idname}".lower()
            if all(w in hay for w in words):
                it = QtWidgets.QListWidgetItem(f"{name}    —  {idname}")
                it.setData(QtCore.Qt.UserRole, idname)
                self.list.addItem(it)
                n += 1
                if n > 300:
                    break
        self._select_first()

    def _select_first(self):
        for i in range(self.list.count()):
            if self.list.item(i).flags() & QtCore.Qt.ItemIsEnabled:
                self.list.setCurrentRow(i)
                return
        self.list.setCurrentRow(0)

    def eventFilter(self, obj, ev):
        if ev.type() == QtCore.QEvent.KeyPress and ev.key() in (QtCore.Qt.Key_Up, QtCore.Qt.Key_Down):
            row = self.list.currentRow() + (1 if ev.key() == QtCore.Qt.Key_Down else -1)
            self.list.setCurrentRow(max(0, min(self.list.count() - 1, row)))
            return True
        return False

    def _accept(self):
        it = self.list.currentItem()
        if it is not None and not (it.flags() & QtCore.Qt.ItemIsEnabled):
            return
        self.close()
        if it is None:
            return
        data = it.data(QtCore.Qt.UserRole)
        if isinstance(data, str):
            run_op(data)
        else:      # a menu item / operator entry – after the popup is gone (menus need the focus)
            QtCore.QTimer.singleShot(0, data.run)


class MenuSearch(OperatorSearch):
    """Search inside one Blender menu and its submenus (wm.search_single_menu), e.g. Add Modifier → Search…"""
    MENUS = False

    def __init__(self, parent, menu_id):
        self._menu = LazyMenu(menu_id)          # kept alive: the found actions belong to it
        self._found = []          # own list – OperatorSearch.__init__ sets self._entries = None
        self._collect(self._menu, "", set())
        super().__init__(parent)
        self.edit.setPlaceholderText("Search…")

    def _collect(self, menu, path, seen):
        if id(menu) in seen or len(seen) > 200:
            return
        seen.add(id(menu))
        menu.aboutToShow.emit()                 # LazyMenu / PopoverMenu fill themselves on show
        for act in menu.actions():
            if act.isSeparator():
                continue
            text = act.text().replace("&", "").rstrip("…").strip()
            sub = act.menu()
            if sub is not None:
                self._collect(sub, f"{path}{text} ▸ ", seen)
            elif text and act.isEnabled() and not text.startswith("Search"):
                self._found.append((path + text, act))

    def items(self):
        return [(label, i) for i, (label, _a) in enumerate(self._found)]

    def _filter(self, text):
        words = text.lower().split()
        self.list.clear()
        for label, act in self._found:
            if all(w in label.lower() for w in words):
                it = QtWidgets.QListWidgetItem(act.icon(), label)
                it.setData(QtCore.Qt.UserRole, act)
                self.list.addItem(it)
        self.list.setCurrentRow(0)

    def _accept(self):
        it = self.list.currentItem()
        self.close()
        if it is not None:
            it.data(QtCore.Qt.UserRole).trigger()


# ---------------------------------------------------------------- interface size
class InterfaceSizeDialog(QtWidgets.QDialog):
    """Window → Interface Size…: scale of the whole Qt UI and of the text.

    Moving a slider previews the change right away (text, buttons, fields, spacing);
    OK saves it to the add-on preferences and rebuilds the window so every fixed size follows.
    """
    PRESETS = (0.8, 1.0, 1.25, 1.5, 2.0)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Interface Size")
        self._orig = (theme.ui_scale, theme.font_scale)
        self._ui_s = self._font_s = None
        lay = QtWidgets.QVBoxLayout(self)
        form = QtWidgets.QFormLayout()
        self._ui_s = self._slider(50, 300, theme.ui_scale)
        self._font_s = self._slider(50, 250, theme.font_scale)
        form.addRow("Interface scale", self._ui_s[0])
        form.addRow("Text size", self._font_s[0])
        lay.addLayout(form)
        row = QtWidgets.QHBoxLayout()
        row.addWidget(QtWidgets.QLabel("Presets:"))
        for v in self.PRESETS:
            b = QtWidgets.QPushButton(f"{int(v * 100)} %")
            b.clicked.connect(lambda _=False, v=v: (self._ui_s[2].setValue(int(v * 100)),
                                                    self._font_s[2].setValue(100)))
            row.addWidget(b)
        row.addStretch(1)
        lay.addLayout(row)
        hint = QtWidgets.QLabel("Interface scale changes buttons, fields, icons, spacing and text. "
                                "Text size changes only the text. OK rebuilds the window.")
        hint.setWordWrap(True)
        hint.setProperty("dim", True)
        lay.addWidget(hint)
        bb = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel
                                        | QtWidgets.QDialogButtonBox.Reset)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        bb.button(QtWidgets.QDialogButtonBox.Reset).clicked.connect(
            lambda: (self._ui_s[2].setValue(100), self._font_s[2].setValue(100)))
        lay.addWidget(bb)
        self.setMinimumWidth(theme.px(440))

    def _slider(self, lo, hi, value):
        w = QtWidgets.QWidget()
        h = QtWidgets.QHBoxLayout(w)
        h.setContentsMargins(0, 0, 0, 0)
        sl = QtWidgets.QSlider(QtCore.Qt.Horizontal)
        sl.setRange(lo, hi)
        sl.setSingleStep(5)
        sl.setPageStep(25)
        sp = QtWidgets.QSpinBox()
        sp.setRange(lo, hi)
        sp.setSingleStep(5)
        sp.setSuffix(" %")
        sp.setMinimumWidth(theme.px(70))
        sl.valueChanged.connect(sp.setValue)
        sp.valueChanged.connect(sl.setValue)
        sp.valueChanged.connect(lambda _v: self._preview())
        sp.setValue(int(round(value * 100)))
        h.addWidget(sl, 1)
        h.addWidget(sp)
        return w, sl, sp

    def values(self):
        return self._ui_s[2].value() / 100.0, self._font_s[2].value() / 100.0

    def _preview(self):
        # QWidget.font() is a method – the sliders get their own names, and the preview waits until both exist
        if getattr(self, "_font_s", None) is not None:
            shell_app.preview_interface_size(*self.values())
            QtCore.QTimer.singleShot(0, self.adjustSize)

    def reject(self):
        shell_app.preview_interface_size(*self._orig)
        super().reject()

    def accept(self):
        ui, font = self.values()
        super().accept()
        p = shell_app.prefs()
        if p is None:
            shell_app.preview_interface_size(ui, font)
            return
        if abs(p.ui_scale - ui) < 1e-4 and abs(p.font_scale - font) < 1e-4:
            shell_app.apply_interface_size()   # values unchanged in prefs – still rebuild after preview
        else:
            p.ui_scale = ui          # the update callback rebuilds the window and marks the preferences
            p.font_scale = font      # as changed (saved on quit / at once without auto-save)


# ---------------------------------------------------------------- main window
def status_history():
    """Messages shown in the status bar: deque of (time 'HH:MM:SS', text, timestamp), newest last.
    Kept for the whole Blender session (survives rebuilding the window)."""
    from collections import deque
    st = api.state_store("status")
    h = st.get("history")
    if not isinstance(h, deque):
        h = st["history"] = deque(maxlen=200)
    return h


class StatusHistoryDialog(QtWidgets.QDialog):
    """List of the status bar messages, newest first."""

    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("Status History")
        self.resize(theme.px(560), theme.px(360))
        lay = QtWidgets.QVBoxLayout(self)
        self.list = QtWidgets.QListWidget(self)
        self.list.setSelectionMode(QtWidgets.QAbstractItemView.ExtendedSelection)
        self.list.setWordWrap(True)
        lay.addWidget(self.list, 1)
        row = QtWidgets.QHBoxLayout()
        lay.addLayout(row)
        info = QtWidgets.QLabel("Newest first · the last 200 messages of this Blender session", self)
        info.setProperty("dim", True)
        row.addWidget(info, 1)
        copy = QtWidgets.QPushButton("Copy", self)
        copy.setToolTip("Copy the selected messages (all when nothing is selected)")
        copy.clicked.connect(self.copy)
        row.addWidget(copy)
        clear = QtWidgets.QPushButton("Clear", self)
        clear.clicked.connect(self.clear)
        row.addWidget(clear)
        close = QtWidgets.QPushButton("Close", self)
        close.clicked.connect(self.close)
        row.addWidget(close)

    def refresh(self):
        self.list.clear()
        for stamp, msg, _t in reversed(status_history()):
            self.list.addItem(f"{stamp}   {msg}")

    def copy(self):
        items = self.list.selectedItems() or [self.list.item(i) for i in range(self.list.count())]
        QtWidgets.QApplication.clipboard().setText("\n".join(it.text() for it in items))

    def clear(self):
        status_history().clear()
        self.refresh()


def _render_result_image():
    return bpy.data.images.get("Render Result")


class MainWindow(QtWidgets.QMainWindow):
    def __init__(self, hub):
        super().__init__()
        self.hub = hub
        hub.main_window = self
        self.setWindowTitle("Qt Shell")
        self.resize(1500, 920)
        self.setDockOptions(QtWidgets.QMainWindow.AnimatedDocks | QtWidgets.QMainWindow.AllowTabbedDocks)

        # viewport + header
        center = QtWidgets.QWidget(self)
        # one or several 3D views (View ▸ Viewport Layout); self.viewport is the active view
        self.viewports = ViewportArea(hub, shell_app.prefs(), center)
        cl = QtWidgets.QVBoxLayout(center)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(0)
        cl.addWidget(self._viewport_header())
        cl.addWidget(self.viewports, 1)
        self.setCentralWidget(center)

        # docks
        self.outliner = Outliner(hub)
        self.properties = PropertiesEditor(hub)
        self.timeline = Timeline(hub)
        self.console = Console(hub)
        self.last_op = LastOperatorPanel(hub)
        self.node_editor = NodeEditor(hub)
        self.uv_editor = UVEditor(hub)
        self.sidebar = Sidebar(hub)
        self.text_editor = TextEditor(hub)
        self.graph_editor = GraphEditor(hub, self)
        from .image_editor import ImageEditor
        self.image_editor = ImageEditor(hub, self)
        from .sequencer import VideoSequencer
        self.sequencer = VideoSequencer(hub, self)
        from .spreadsheet import Spreadsheet
        self.spreadsheet = Spreadsheet(hub, self)
        from .dopesheet import DopeSheet
        self.dope_sheet = DopeSheet(hub, self)
        from .drivers_editor import DriversEditor
        self.drivers = DriversEditor(hub, self)
        from .nla_editor import NlaEditor
        self.nla = NlaEditor(hub, self)
        self.uv_editor.canvas.status.connect(lambda s: self.statusBar().showMessage(s, 4000))
        self.docks = {}
        self._dock("outliner", "Outliner", self.outliner, QtCore.Qt.RightDockWidgetArea)
        self._dock("properties", "Properties", self.properties, QtCore.Qt.RightDockWidgetArea)
        self._dock("timeline", "Timeline", self.timeline, QtCore.Qt.BottomDockWidgetArea)
        self._dock("console", "Console", self.console, QtCore.Qt.BottomDockWidgetArea)
        self._dock("last_op", "Adjust Last Operation", self.last_op, QtCore.Qt.LeftDockWidgetArea)
        self._dock("node_editor", "Node editor", self.node_editor, QtCore.Qt.BottomDockWidgetArea)
        self._dock("uv_editor", "UV editor", self.uv_editor, QtCore.Qt.BottomDockWidgetArea)
        self._dock("text_editor", "Text editor", self.text_editor, QtCore.Qt.BottomDockWidgetArea)
        self._dock("graph_editor", "Graph editor", self.graph_editor, QtCore.Qt.BottomDockWidgetArea)
        self._dock("dope_sheet", "Dope Sheet", self.dope_sheet, QtCore.Qt.BottomDockWidgetArea)
        self._dock("drivers", "Drivers", self.drivers, QtCore.Qt.BottomDockWidgetArea)
        self._dock("nla", "Nonlinear Animation", self.nla, QtCore.Qt.BottomDockWidgetArea)
        self._dock("image_editor", "Image editor", self.image_editor, QtCore.Qt.BottomDockWidgetArea)
        self._dock("sequencer", "Video sequencer", self.sequencer, QtCore.Qt.BottomDockWidgetArea)
        self._dock("spreadsheet", "Spreadsheet", self.spreadsheet, QtCore.Qt.BottomDockWidgetArea)
        # 3D viewport sidebar (N panel): next to the viewport, hidden by default like in Blender
        self._dock("sidebar", "Sidebar", self.sidebar, QtCore.Qt.RightDockWidgetArea)
        self.addDockWidget(QtCore.Qt.RightDockWidgetArea, self.docks["sidebar"], QtCore.Qt.Horizontal)
        self.docks["sidebar"].hide()
        self.tabifyDockWidget(self.docks["timeline"], self.docks["console"])
        self.tabifyDockWidget(self.docks["timeline"], self.docks["node_editor"])
        self.tabifyDockWidget(self.docks["timeline"], self.docks["uv_editor"])
        self.tabifyDockWidget(self.docks["timeline"], self.docks["text_editor"])
        self.tabifyDockWidget(self.docks["timeline"], self.docks["graph_editor"])
        self.tabifyDockWidget(self.docks["timeline"], self.docks["dope_sheet"])
        self.docks["dope_sheet"].hide()          # Window → Dope Sheet / the Animation workspace
        self.tabifyDockWidget(self.docks["timeline"], self.docks["drivers"])
        self.docks["drivers"].hide()             # Window → Drivers / Timeline → Keying → Drivers
        self.tabifyDockWidget(self.docks["timeline"], self.docks["nla"])
        self.docks["nla"].hide()                 # Window → Nonlinear Animation / Timeline → Keying
        self.tabifyDockWidget(self.docks["timeline"], self.docks["image_editor"])
        self.tabifyDockWidget(self.docks["timeline"], self.docks["sequencer"])
        self.docks["sequencer"].hide()           # Window → Video sequencer / the Video Editing workspace
        self.tabifyDockWidget(self.docks["timeline"], self.docks["spreadsheet"])
        self.docks["spreadsheet"].hide()         # Window → Spreadsheet / the Geometry Nodes workspace
        self.docks["timeline"].raise_()
        self.resizeDocks([self.docks["outliner"], self.docks["properties"]], [260, 560], QtCore.Qt.Vertical)
        self.resizeDocks([self.docks["properties"]], [400], QtCore.Qt.Horizontal)
        self.resizeDocks([self.docks["last_op"]], [230], QtCore.Qt.Horizontal)

        # Shelf (like Maya): script buttons; a dock at the top – can float as its own window
        from .shelf import ShelfBar
        self.shelf = ShelfBar(hub)
        self._dock("shelf", "Shelf", self.shelf, QtCore.Qt.TopDockWidgetArea)
        # Blue Pencil panel (toolbox, ghosting, frames, retiming, layers) – shown with its tool
        from .bluepencil import BluePencilPanel
        self.bluepencil = BluePencilPanel(hub)
        self._dock("bluepencil", "Blue Pencil", self.bluepencil, QtCore.Qt.RightDockWidgetArea)
        self.docks["bluepencil"].hide()
        self._bp_panel_shown = False
        # Annotations panel (3D Viewport / Video Sequencer notes: tools, colour, layers, drawings) – like Blue Pencil
        from .annotate_panel import AnnotationPanel
        self.annotations = AnnotationPanel(hub)
        self._dock("annotations", "Annotations", self.annotations, QtCore.Qt.RightDockWidgetArea)
        self.docks["annotations"].hide()
        self._ann_panel_shown = False
        try:                                    # the panel opens on a real pick, not because the saved tool is Annotate
            from . import gizmo as _gz0
            self._ann_prev_tool = _gz0.tool_state(hub).tool
        except Exception:
            self._ann_prev_tool = None
        from .sculpt_panel import SculptPanel
        self.sculpt_panel = SculptPanel(hub)
        self._dock("sculpt", "Sculpt", self.sculpt_panel, QtCore.Qt.RightDockWidgetArea)
        self.docks["sculpt"].hide()          # opens the first time Sculpt Mode is entered (_on_mode)
        from .paint_panel import VertexPaintPanel
        self.vpaint_panel = VertexPaintPanel(hub)
        self._dock("vpaint", "Vertex Paint", self.vpaint_panel, QtCore.Qt.RightDockWidgetArea)
        self.docks["vpaint"].hide()          # opens the first time Vertex Paint is entered (_on_mode)
        from .paint_panel import TexturePaintPanel
        self.tpaint_panel = TexturePaintPanel(hub)
        self._dock("tpaint", "Texture Paint", self.tpaint_panel, QtCore.Qt.RightDockWidgetArea)
        self.docks["tpaint"].hide()          # opens the first time Texture Paint is entered (_on_mode)
        from . import gizmo as _gz
        _gz.tool_state(hub).changed.connect(self._bp_tool_changed)

        self.render_window = RenderView(self)      # Blender's render window (Render Result)
        self._build_menus()
        self._build_shortcuts()
        self.status_right = QtWidgets.QLabel(self.statusBar())
        self.statusBar().addPermanentWidget(self.status_right)
        # shown while rendering: Cancel Render (also Esc, Render → Cancel Render)
        self.render_cancel_btn = QtWidgets.QToolButton(self.statusBar())
        icons.set_icon(self.render_cancel_btn, "render_cancel")
        self.render_cancel_btn.setText("Cancel Render")
        self.render_cancel_btn.setToolButtonStyle(QtCore.Qt.ToolButtonTextBesideIcon)
        self.render_cancel_btn.setAutoRaise(True)
        keymap.tip(self.render_cancel_btn, "Stop the running render ({window.render_cancel})")
        self.render_cancel_btn.clicked.connect(self.cancel_render)
        pytips.tag(self.render_cancel_btn, "import qt_shell\nqt_shell.api.main_window().cancel_render()")
        self.render_cancel_btn.hide()
        self.statusBar().addPermanentWidget(self.render_cancel_btn)
        # status history: every message is kept (newest 200) and also written to the Console
        self._last_log_line = None
        hist_btn = QtWidgets.QToolButton(self.statusBar())
        hist_btn.setText("🕘")
        hist_btn.setAutoRaise(True)
        hist_btn.setToolTip("Status history (or click the status bar)")
        hist_btn.clicked.connect(self.show_status_history)
        pytips.tag(hist_btn, "import qt_shell\nqt_shell.api.main_window().show_status_history()")
        self.statusBar().addPermanentWidget(hist_btn)
        # bottom right: "Do not touch it." with a colourful heart → About the Author / Donate (about.py)
        # "Sponsors" (palm holding coins) next to it → the Sponsor window; "Get Support" left of it → paid support
        from . import about
        self.support_btn = about.make_support_button(self.statusBar(), lambda: about.show_support(self))
        pytips.tag(self.support_btn, "from qt_shell import about\nabout.show_support()")
        self.statusBar().addPermanentWidget(self.support_btn)
        self.sponsor_btn = about.make_sponsor_button(self.statusBar(), lambda: about.show_sponsor(self))
        self.statusBar().addPermanentWidget(self.sponsor_btn)
        pytips.tag(self.sponsor_btn, "from qt_shell import about\nabout.show_sponsor()")
        self.about_btn = about.make_button(self.statusBar(), lambda: about.show(self))
        self.statusBar().addPermanentWidget(self.about_btn)
        pytips.tag(self.about_btn, "from qt_shell import about\nabout.show()")
        self.statusBar().messageChanged.connect(self._on_status_message)
        self.statusBar().installEventFilter(self)
        self._status_dialog = None

        # hooks in bridge
        bridge.file_dialog_hook = self.file_dialog
        bridge.special_op_hook = self.special_op
        bridge.after_op_hook = lambda i, p, r: hub.op_done.emit(i, p, r)
        hub.log.connect(self._on_log)
        hub.title_changed.connect(self._update_title)
        hub.selection_changed.connect(self._update_status)
        hub.data_changed.connect(self._update_status)
        hub.data_changed.connect(self._sync_shading)
        hub.selection_changed.connect(lambda: self._sync_selmode())
        hub.selection_changed.connect(lambda: self._sync_mode_combo())
        self.viewports.selection_edited.connect(self._sync_selmode)
        hub.mode_changed.connect(self._on_mode)
        hub.render_done.connect(self._on_render_done)
        hub.render_frame.connect(self._on_render_frame)
        hub.file_loaded.connect(self._on_file_loaded)
        from . import sculptview                  # Blender's own viewport in the Qt view (Qt Preferences)
        sculptview.register_handlers()
        QtCore.QTimer.singleShot(1500, lambda: sculptview.start(self))
        self.viewports.status.connect(lambda s: self.statusBar().showMessage(s, 4000))
        self._rendering = False
        self._render_win = None             # hidden Blender window the running render was started from
        self._render_cancelled = False
        # while rendering: end of the render (a render shorter than one hub tick was missed before) and the
        # live preview of an image render
        self._render_poll = QtCore.QTimer(self)
        self._render_poll.setInterval(250)
        self._render_poll.timeout.connect(self._poll_render)

        pytips.install()        # Python tooltips (Edit → Qt Preferences… → Interface)
        # window icon (the Hex Turtle logo, docs/logo/)
        try:
            icon = QtGui.QIcon(os.path.join(os.path.dirname(__file__), "qt_shell_icon.png"))
            if not icon.isNull():
                self.setWindowIcon(icon)
                QtWidgets.QApplication.instance().setWindowIcon(icon)
        except Exception:
            pass
        self._settings = QtCore.QSettings("QtShell", "QtShell")
        st = None
        try:
            geo = self._settings.value("geometry")
            st = self._settings.value("state")
            if geo is not None:
                self.restoreGeometry(geo)
            old = float(self._settings.value("size_factor", 1.0) or 1.0)
        except Exception:
            old = 1.0
        mode = self._settings.value("viewport_layout", "single")
        if mode in ViewportArea.LAYOUTS and mode != "single":
            try:
                self.viewports.set_layout(mode)
            except Exception:
                bridge.log("Viewport layout: " + __import__("traceback").format_exc(), "ERROR")
        # The saved dock layout is restored only AFTER the window has been shown. Restoring it before the
        # first show() crashed Qt on Windows again and again (access violation in show(), 2026-10-18…20 –
        # also without floating docks), while the same restoreState() at run time (workspace switch)
        # never crashed. The window therefore appears with the default layout for a moment.
        if st is not None:
            QtCore.QTimer.singleShot(0, lambda s=st: self._restore_saved_layout(s))
        # Help → Check for Qt Shell Updates: the optional quiet check at startup (off by default)
        QtCore.QTimer.singleShot(8000, self, self._auto_update_check)
        # windows that were floating when Qt Shell closed float again a moment after the start
        # (shutdown() docks them before saving the layout and remembers them here)
        try:
            import json
            self._float_later = json.loads(self._settings.value("floating_docks", "{}") or "{}")
        except Exception:
            self._float_later = {}
        if self._float_later:
            QtCore.QTimer.singleShot(1500, self._float_saved_docks)
        # dock sizes are stored in pixels → follow a change of the interface size
        self._size_factor = theme.ui_scale * theme.font_scale ** 0.5
        ratio = self._size_factor / old if old > 0 else 1.0
        if abs(ratio - 1.0) > 0.01:
            QtCore.QTimer.singleShot(0, lambda r=ratio: self._scale_docks(r))
        self._update_title()
        self._update_status()
        self._on_mode(bpy.context.mode)
        self.viewport.frame_all()
        # workspaces (like Blender): tabs on the right of the menu bar, each with its own layout
        try:
            from .workspaces import Workspaces, WorkspaceTabs
            self.workspaces = Workspaces(self)
            self.workspace_tabs = WorkspaceTabs(self.workspaces, self.menuBar())
            self.menuBar().setCornerWidget(self.workspace_tabs, QtCore.Qt.TopRightCorner)
            if st is None:
                # no saved window layout (first start / safe start): use the current workspace's one
                QtCore.QTimer.singleShot(0, lambda: self.workspaces.current() and
                                         self.workspaces._apply(self.workspaces.current()))
        except Exception:
            self.workspaces = None
            bridge.log("Workspaces: " + __import__("traceback").format_exc(), "ERROR")
        # docks, menu items, overlays and event handlers registered by add-ons (qt_shell.api)
        try:
            api.apply_to_window(self)
        except Exception:
            bridge.log("Qt Shell API: " + __import__("traceback").format_exc(), "ERROR")
        # auto-load scripts (files: once per session, texts of the .blend: once per file)
        QtCore.QTimer.singleShot(0, self._scripts_startup)

    def _float_saved_docks(self):
        for key, geo in getattr(self, "_float_later", {}).items():
            d = self.docks.get(key)
            if d is None or d.isHidden():
                continue
            try:
                d.setFloating(True)
                if isinstance(geo, list) and len(geo) == 4:
                    d.setGeometry(*[int(v) for v in geo])
            except RuntimeError:
                pass
        self._float_later = {}

    def _scripts_startup(self):
        try:
            scripts.startup()
        except Exception:
            bridge.log("Scripts: " + __import__("traceback").format_exc(), "ERROR")

    # ------------------------------------------------------------ building the UI
    def _dock(self, key, title, widget, area):
        d = QtWidgets.QDockWidget(title, self)
        d.setObjectName(f"dock_{key}")
        d.setWidget(widget)
        self.addDockWidget(area, d)
        self.docks[key] = d
        # showing / hiding a dock can grow the window past the screen edge – put it back afterwards
        d.visibilityChanged.connect(lambda _v=False: self._fit_screen_later())
        return d

    def _fit_screen_later(self):
        if getattr(self, "_fit_pending", False):
            return
        self._fit_pending = True

        def run():
            self._fit_pending = False
            try:
                from . import workspaces
                workspaces.fit_to_screen(self)
            except Exception:
                pass
        QtCore.QTimer.singleShot(50, self, run)

    def _viewport_header(self):
        bar = QtWidgets.QWidget()
        # checked buttons (shading Wireframe / Solid / Material / Rendered, X-Ray, overlays, select modes …) in blue
        # like everywhere else – the header's "QWidget { background }" would hide the app style's :checked colour
        bar.setStyleSheet("QWidget { background: #303030; }\n" + theme.checked_qss() + theme.hover_qss()
                          + theme.field_hover_qss())
        lay = QtWidgets.QHBoxLayout(bar)
        lay.setContentsMargins(4, 3, 4, 3)
        lay.setSpacing(3)
        self.mode_combo = rw.NoWheelCombo()
        for ident, label in MODES:
            self.mode_combo.addItem(icons.icon(MODE_ICONS.get(ident, "")), tr(label), ident)
        self.mode_combo.setSizeAdjustPolicy(QtWidgets.QComboBox.AdjustToContents)
        self.mode_combo.setMinimumContentsLength(11)
        self.mode_combo.activated.connect(self._set_mode)
        pytips.tag(self.mode_combo, "import qt_shell\nqt_shell.api.run_op('object.mode_set', mode='OBJECT')   # 'EDIT', 'POSE', 'SCULPT', "
                                    "'WEIGHT_PAINT', 'VERTEX_PAINT', 'TEXTURE_PAINT'")
        from . import keymap
        keymap.tip(self.mode_combo, "Interaction mode – Object ({view3d.mode_object}), Edit ({view3d.mode_edit}), "
                                    "Pose ({view3d.mode_pose}), Sculpt ({view3d.mode_sculpt}), Weight Paint "
                                    "({view3d.mode_weight_paint}), Vertex Paint ({view3d.mode_vertex_paint}), "
                                    "Texture Paint ({view3d.mode_texture_paint}); toggle Edit ({view3d.edit_toggle}), "
                                    "mode menu ({view3d.mode_menu})")
        lay.addWidget(self.mode_combo)
        # the menus Blender shows for the current mode (View, Select, Add, Object / Mesh, Vertex, Edge, …)
        self.menu_box = QtWidgets.QWidget(bar)
        mb = QtWidgets.QHBoxLayout(self.menu_box)
        mb.setContentsMargins(0, 0, 0, 0)
        mb.setSpacing(0)
        lay.addWidget(self.menu_box)
        self._menus_mode = None
        # options of the active tool (Annotate: colour / thickness / placement, Add: base and height, Measure)
        self.tool_header = annotate.ToolHeader(self, bar)
        lay.addWidget(self.tool_header)
        self.selmode_buttons = []
        for i, (txt, tip) in enumerate((("•", "Vertices (1)"), ("╱", "Edges (2)"), ("■", "Faces (3)"))):
            b = QtWidgets.QToolButton()
            b.setText(txt)
            b.setToolTip(tip)
            icons.set_icon(b, ("select_vert", "select_edge", "select_face")[i])
            pytips.tag(b, f"bpy.ops.mesh.select_mode(type={('VERT', 'EDGE', 'FACE')[i]!r})")
            b.setCheckable(True)
            b.clicked.connect(lambda _=False, i=i: self._set_selmode(i))
            lay.addWidget(b)
            self.selmode_buttons.append(b)
        lay.addStretch(1)
        self._hdr_syncs = []
        self._build_tool_settings(bar, lay)          # orientation, pivot, snapping, proportional editing
        lay.addStretch(1)
        self._build_view_toggles(bar, lay)           # object types, gizmos, overlays, X-ray
        lay.addSpacing(theme.px(6))
        self.shading_group = QtWidgets.QButtonGroup(bar)
        self.shading_buttons = {}
        for kind, txt, tip in (("WIREFRAME", "◇", "Wireframe"), ("SOLID", "●", "Solid"),
                               ("MATERIAL", "◐", "Material Preview"), ("RENDERED", "☀", "Rendered")):
            b = QtWidgets.QToolButton()
            b.setText(txt)
            b.setToolTip(tip)
            icons.set_icon(b, {"WIREFRAME": "shading_wire", "SOLID": "shading_solid", "MATERIAL": "shading_material",
                               "RENDERED": "shading_rendered"}[kind])
            pytips.tag(b, f"qt_shell.api.view3d_space().shading.type = {kind!r}   # 'WIREFRAME', 'SOLID', 'MATERIAL', 'RENDERED'")
            b.setCheckable(True)
            b.clicked.connect(lambda _=False, k=kind: self.viewport.set_shading(k))
            self.shading_group.addButton(b)
            self.shading_buttons[kind] = b
            lay.addWidget(b)
        sb = QtWidgets.QToolButton()
        sb.setText("▾")
        sb.setToolTip("Shading settings")
        sb.setPopupMode(QtWidgets.QToolButton.InstantPopup)
        sb.setMenu(PopoverMenu("VIEW3D_PT_shading", sb, on_change=lambda *_a: self._after_header_change()))
        sb.menu().aboutToHide.connect(self._sync_header)
        pytips.tag(sb, 'bpy.ops.wm.call_panel(name="VIEW3D_PT_shading")')
        lay.addWidget(sb)
        lb = QtWidgets.QToolButton(bar)
        lb.setText("▦ Layout ▾")
        icons.set_icon(lb, "layout", "Layout ▾")
        from . import keymap
        keymap.tip(lb, "Split the 3D view: one, two or four views ({window.quad} = Four Views)")
        lb.setPopupMode(QtWidgets.QToolButton.InstantPopup)
        lb.setMenu(self._layout_menu(lb))
        pytips.tag(lb, 'import qt_shell\nqt_shell.api.set_viewport_layout("quad")   # "single", "side", "stacked", "quad"')
        lay.addWidget(lb)
        QtCore.QTimer.singleShot(0, self._sync_shading)
        QtCore.QTimer.singleShot(0, self._rebuild_editor_menus)
        QtCore.QTimer.singleShot(0, self._sync_header)
        # like Blender's header: scrolls instead of making the window wider
        area = _HeaderScroll()
        area.setToolTip("")
        area.setFrameShape(QtWidgets.QFrame.NoFrame)
        area.setWidgetResizable(True)
        area.setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        area.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        area.setWidget(bar)
        area.setFixedHeight(bar.sizeHint().height())
        area.setStyleSheet("QScrollArea { background: #303030; border: none; }")
        return area

    # ------------------------------------------------------------ 3D view header (like Blender 5.2)
    # glyph at the start of a header button's text → icon (the rest of the text stays beside it)
    _HDR_ICONS = {"⤧": "orientation", "⊙": "pivot", "🧲": "snap", "◎": "proportional", "👁": "visibility",
                  "✥": "gizmo", "◫": "overlays", "▣": "xray"}

    def _hdr_button(self, parent, text, tip, py=None, checkable=False):
        b = QtWidgets.QToolButton(parent)
        b.setText(text)
        for g, name in self._HDR_ICONS.items():
            if text.startswith(g):
                icons.set_icon(b, name, text[len(g):].strip() or None)
                break
        b.setToolTip(tip)
        b.setAutoRaise(True)
        b.setCheckable(checkable)
        pytips.tag(b, py)
        return b

    def _hdr_popover(self, parent, lay, text, panel, tip):
        b = self._hdr_button(parent, text, tip, f'bpy.ops.wm.call_panel(name="{panel}")')
        b.setPopupMode(QtWidgets.QToolButton.InstantPopup)
        # a change in the popover (Overlays, Shading, Snapping …) redraws the views at once
        b.setMenu(PopoverMenu(panel, b, on_change=lambda *_a: self._after_header_change()))
        b.menu().aboutToHide.connect(self._sync_header)
        lay.addWidget(b)
        return b

    def _hdr_toggle(self, parent, lay, text, tip, get, put, py):
        """Checkable button bound to a Blender setting (get() / put(on))."""
        b = self._hdr_button(parent, text, tip, py, checkable=True)

        def clicked(on):
            try:
                put(bool(on))
            except Exception as ex:
                bridge.log(f"{tip.splitlines()[0]}: {ex}", "ERROR")
            self._after_header_change()

        def sync():
            try:
                b.setChecked(bool(get()))
                b.setEnabled(True)
            except Exception:
                b.setEnabled(False)
        b.clicked.connect(clicked)
        self._hdr_syncs.append(sync)
        lay.addWidget(b)
        return b

    def _after_header_change(self):
        try:
            self.viewport.redraw_scene()
        except Exception:
            pass
        self._sync_header()

    def _space3d(self):
        sp, _r = self.viewport.space()
        return sp

    def _build_tool_settings(self, bar, lay):
        ts = lambda: bpy.context.scene.tool_settings
        # Transform orientation
        self.orient_btn = self._hdr_popover(bar, lay, "⤧ Global ▾", "VIEW3D_PT_transform_orientations",
                                            "Transform Orientation")
        pytips.tag(self.orient_btn, "bpy.context.scene.transform_orientation_slots[0].type = 'GLOBAL'")
        self._hdr_syncs.append(lambda: self.orient_btn.setText(
            ("" if not self.orient_btn.icon().isNull() else "⤧ ")
            + tr(bpy.context.scene.transform_orientation_slots[0].type.title().replace("_", " ")) + " ▾"))
        # Pivot point
        self.pivot_btn = self._hdr_button(bar, "⊙ ▾", "Transform Pivot Point",
                                          "bpy.context.scene.tool_settings.transform_pivot_point = 'MEDIAN_POINT'")
        self.pivot_btn.setPopupMode(QtWidgets.QToolButton.InstantPopup)
        pm = QtWidgets.QMenu(self.pivot_btn)
        pm.aboutToShow.connect(lambda m=pm: self._fill_enum_menu(m, ts(), "transform_pivot_point"))
        self.pivot_btn.setMenu(pm)
        lay.addWidget(self.pivot_btn)
        lay.addSpacing(theme.px(4))
        # Snapping
        self._hdr_toggle(bar, lay, "🧲", "Snap (Shift+Tab)", lambda: ts().use_snap,
                         lambda on: setattr(ts(), "use_snap", on),
                         "bpy.context.scene.tool_settings.use_snap = True")
        self._hdr_popover(bar, lay, "▾", "VIEW3D_PT_snapping", "Snapping")
        lay.addSpacing(theme.px(4))
        # Proportional editing (objects in Object Mode, elements in Edit Mode – like Blender)
        def prop_attr():
            return "use_proportional_edit_objects" if bpy.context.mode == "OBJECT" else "use_proportional_edit"
        self._hdr_toggle(bar, lay, "◎", "Proportional Editing (O)", lambda: getattr(ts(), prop_attr()),
                         lambda on: setattr(ts(), prop_attr(), on),
                         "bpy.context.scene.tool_settings.use_proportional_edit_objects = True   "
                         "# Edit Mode: use_proportional_edit")
        self._hdr_popover(bar, lay, "▾", "VIEW3D_PT_proportional_edit", "Proportional Editing Falloff")

    def _build_view_toggles(self, bar, lay):
        sp = self._space3d
        self._hdr_popover(bar, lay, "👁 ▾", "VIEW3D_PT_object_type_visibility",
                          "Selectability & Visibility of object types")
        lay.addSpacing(theme.px(4))
        self._hdr_toggle(bar, lay, "✥", "Show Gizmo", lambda: sp().show_gizmo,
                         lambda on: setattr(sp(), "show_gizmo", on),
                         "qt_shell.api.view3d_space().show_gizmo = True")
        self._hdr_popover(bar, lay, "▾", "VIEW3D_PT_gizmo_display", "Gizmos")
        lay.addSpacing(theme.px(4))
        self._hdr_toggle(bar, lay, "◫", "Show Overlays (Shift+Alt+Z)", lambda: sp().overlay.show_overlays,
                         lambda on: setattr(sp().overlay, "show_overlays", on),
                         "qt_shell.api.view3d_space().overlay.show_overlays = True")
        self._hdr_popover(bar, lay, "Overlays ▾", "VIEW3D_PT_overlay", "Overlays")
        lay.addSpacing(theme.px(4))

        def xray_attr():
            return "show_xray_wireframe" if sp().shading.type == "WIREFRAME" else "show_xray"
        self._hdr_toggle(bar, lay, "▣", "Toggle X-Ray (Alt+Z)", lambda: getattr(sp().shading, xray_attr()),
                         lambda on: setattr(sp().shading, xray_attr(), on),
                         "qt_shell.api.view3d_space().shading.show_xray = True   # in Wireframe: show_xray_wireframe")
        # the whole 3D Viewport on / off (off = nothing is drawn, Qt Shell keeps running)
        from . import viewport as _vpm
        lay.addSpacing(theme.px(4))
        vb = self._hdr_toggle(bar, lay, "⏻", "3D Viewport On / Off", _vpm.enabled, _vpm.set_enabled,
                              "from qt_shell import viewport\nviewport.set_enabled(False)   # True = on again")
        keymap.tip(vb, "3D Viewport On / Off ({window.toggle_viewport}) – off: nothing is drawn (no GPU work, no "
                       "background caching), the rest of Qt Shell keeps running")
        # Blender's viewport: its asset shelf (brushes at the bottom in Sculpt Mode …) shown / hidden
        from . import sculptview, blicons
        lay.addSpacing(theme.px(4))
        sb = self._hdr_toggle(bar, lay, "Brushes", "Asset Shelf: brushes / assets at the bottom of Blender's viewport",
                              sculptview.asset_shelf_on, sculptview.set_asset_shelf,
                              "from qt_shell import sculptview\nsculptview.set_asset_shelf(True)")
        if blicons.has("ASSET_MANAGER"):
            sb.setIcon(blicons.icon("ASSET_MANAGER"))
            sb.setToolButtonStyle(QtCore.Qt.ToolButtonTextBesideIcon)
        keymap.tip(sb, "Asset Shelf: brushes / assets at the bottom of Blender's viewport ({view3d.asset_shelf})")
        self._hdr_syncs.append(lambda b=sb: b.setVisible(sculptview.active()))
        try:
            sculptview.signals.asset_shelf.connect(self._sync_header, QtCore.Qt.UniqueConnection)
        except (RuntimeError, TypeError):
            pass                                           # already connected (header rebuilt)

    def _fill_enum_menu(self, menu, data, prop):
        menu.clear()
        grp = QtGui.QActionGroup(menu)
        cur = getattr(data, prop)
        for ident, name, desc in rw.enum_items(data, prop):
            a = menu.addAction(name)
            a.setCheckable(True)
            a.setChecked(ident == cur)
            a.setToolTip(desc)
            pytips.tag(a, f"{pytips.prop_text(data, prop)} = {ident!r}")
            grp.addAction(a)
            a.triggered.connect(lambda _c=False, i=ident: (setattr(data, prop, i), self._after_header_change()))

    def _sync_header(self, *_args):
        for fn in getattr(self, "_hdr_syncs", []):
            try:
                fn()
            except Exception:
                pass

    def _rebuild_editor_menus(self):
        """Fills the header with the menus Blender's VIEW3D_MT_editor_menus draws for the current mode."""
        mode = bpy.context.mode
        if mode == self._menus_mode:
            return
        self._menus_mode = mode
        lay = self.menu_box.layout()
        while lay.count():
            w = lay.takeAt(0).widget()
            if w is not None:
                w.deleteLater()
        menus = []
        try:
            with bridge.blender_context():
                node, _label = fake_ui.record_menu("VIEW3D_MT_editor_menus")

            def walk(n):
                if n is None:
                    return
                if n.kind == "menu" and n.args.get("menu"):
                    menus.append((n.args["menu"], n.args.get("text")))
                for ch in getattr(n, "children", []):
                    walk(ch)
            walk(node)
        except Exception:
            bridge.log("3D view header menus:\n" + __import__("traceback").format_exc(), "WARNING")
        if not menus:
            menus = [("VIEW3D_MT_view", None), (_mode_menu("select")(), None), (_mode_menu("add")(), None),
                     (_mode_menu("object")(), None)]
        for mid, text in menus:
            cls = fake_ui.find_menu_class(mid)
            label = text if text else tr(getattr(cls, "bl_label", mid)) if cls else mid
            b = QtWidgets.QToolButton(self.menu_box)
            b.setText(label)
            ic = _header_menu_icon(mid)
            if ic is not None:
                b.setIcon(ic)
                b.setIconSize(QtCore.QSize(theme.px(14), theme.px(14)))
                b.setToolButtonStyle(QtCore.Qt.ToolButtonTextBesideIcon)
            b.setPopupMode(QtWidgets.QToolButton.InstantPopup)
            b.setAutoRaise(True)
            # View keeps Qt Shell's own menu: Blender's view3d.* operators would move the hidden Blender view
            if mid == "VIEW3D_MT_view":
                hm = self._view_menu(b)
                from . import menuicons
                menuicons.apply(hm)              # Qt's own items: icons by their names
            else:
                hm = LazyMenu(mid, b)
                hm.auto_icons = True             # menuicons: an icon for every item
            b.setMenu(hm)
            pytips.tag(b, f'bpy.ops.wm.call_menu(name="{mid}")')
            lay.addWidget(b)

    @property
    def viewport(self):
        """The active 3D view."""
        return self.viewports.active

    def _layout_menu(self, parent):
        m = QtWidgets.QMenu("Viewport Layout", parent)
        group = QtGui.QActionGroup(m)
        acts = {}
        for key, label in ViewportArea.LAYOUTS.items():
            a = m.addAction(label + ("   Ctrl+Alt+Q" if key == "quad" else ""),
                            lambda k=key: self.viewports.set_layout(k))
            a.setCheckable(True)
            pytips.tag(a, f"import qt_shell; qt_shell.api.set_viewport_layout({key!r})")
            group.addAction(a)
            acts[key] = a
        m.aboutToShow.connect(lambda: acts[self.viewports.mode].setChecked(True))
        return m

    def _view_menu(self, parent):
        m = QtWidgets.QMenu(parent)
        vp = lambda: self.viewport        # the active view at the time the item is used
        from . import keymap
        keymap.tip(m.addAction("", lambda: vp().frame_selected()), "Frame Selected\t{view3d.frame_selected}",
                   "setText")
        keymap.tip(m.addAction("", lambda: vp().frame_all()), "Frame All\t{view3d.frame_all}", "setText")
        m.addSeparator()
        for key, label in (("FRONT", "Front"), ("BACK", "Back"), ("RIGHT", "Right"), ("LEFT", "Left"),
                           ("TOP", "Top"), ("BOTTOM", "Bottom"), ("CAMERA", "Camera")):
            keymap.tip(m.addAction("", lambda k=key: vp().set_view(k)),
                       f"{label}\t{{view3d.view_{key.lower()}}}", "setText")
        keymap.tip(m.addAction("", lambda: vp().toggle_ortho()),
                   "Perspective / Orthographic\t{view3d.view_persp}", "setText")
        # camera view (also in the 3D header: View ▸ Cameras / View ▸ Navigation, like Blender)
        m.addAction("Frame Camera Bounds", lambda: run_op("view3d.view_center_camera"))
        m.addAction("Zoom Camera 1:1", lambda: run_op("view3d.zoom_camera_1_to_1"))
        m.addSeparator()
        m.addMenu(self._layout_menu(m))
        m.addSeparator()
        a = m.addAction("Selection boxes in Qt")
        a.setCheckable(True)
        a.setChecked(False)

        def boxes(on):
            for v in self.viewports.views:
                v.show_boxes = on
            self.viewports.update_all()
        a.toggled.connect(boxes)
        m.addAction("Camera to View", self._camera_to_view)
        m.addSeparator()
        from . import viewport as _vpm
        a = m.addAction("")
        keymap.tip(a, "3D Viewport On\t{window.toggle_viewport}", "setText")
        a.setCheckable(True)
        a.setChecked(_vpm.enabled())
        a.setToolTip("Off: the 3D Viewport draws nothing (no GPU work, no background caching, no Blender "
                     "viewport) – the rest of Qt Shell keeps running")
        a.toggled.connect(lambda on: _vpm.set_enabled(on))
        pytips.tag(a, "from qt_shell import viewport\nviewport.set_enabled(False)   # True = on again")
        self._vp_enable_acts = [x for x in getattr(self, "_vp_enable_acts", []) if _alive(x)] + [a]
        m.aboutToShow.connect(lambda a=a: (a.blockSignals(True), a.setChecked(_vpm.enabled()),
                                           a.blockSignals(False)))
        return m

    def toggle_viewport_enabled(self):
        """3D Viewport on / off (View menu, 3D header ⏻, keymap window.toggle_viewport)."""
        from . import viewport as _vpm
        return _vpm.set_enabled(not _vpm.enabled())

    def _build_menus(self):
        mb = self.menuBar()
        mb.clear()

        def blender_menu(title, menu_id=None, resolver=None):
            m = LazyMenu(menu_id, mb, title=tr(title), resolver=resolver)
            m.setProperty("qtshell_key", title)        # untranslated name for qt_shell.api
            m.setProperty("qtshell_generated", True)   # filled on open → api.extend_menu()
            mb.addMenu(m)
            return m

        blender_menu("File", "TOPBAR_MT_file")
        blender_menu("Edit", "TOPBAR_MT_edit")
        blender_menu("Add", resolver=_mode_menu("add"))
        blender_menu("Object", resolver=_mode_menu("object"))
        blender_menu("Select", resolver=_mode_menu("select"))
        self.mesh_menus = [blender_menu(t, mid) for t, mid in (
            ("Vertex", "VIEW3D_MT_edit_mesh_vertices"), ("Edge", "VIEW3D_MT_edit_mesh_edges"),
            ("Face", "VIEW3D_MT_edit_mesh_faces"), ("UV", "VIEW3D_MT_uv_map"))]
        view = mb.addMenu(tr("View"))
        view.setProperty("qtshell_key", "View")
        for a in self._view_menu(view).actions():
            view.addAction(a)
        render_menu = blender_menu("Render", "TOPBAR_MT_render")
        render_menu.aboutToShow.connect(lambda m=render_menu: self._extend_render_menu(m))   # after it is filled

        win = mb.addMenu(tr("Window"))
        win.setProperty("qtshell_key", "Window")
        for key, d in self.docks.items():
            act = d.toggleViewAction()
            if key == "sidebar":
                from . import keymap
                keymap.tip(act, "Sidebar\t{view3d.sidebar}", "setText")
            win.addAction(act)
        self.window_menu = win
        self.window_menu_docks_end = win.addSeparator()
        self.blender_visible_act = win.addAction("Show Blender Window")
        self.blender_visible_act.setCheckable(True)
        self.blender_visible_act.toggled.connect(lambda on: shell_app.set_blender_visible(on))
        win.addAction("Return to the Blender UI (close Qt Shell)",
                      lambda: QtCore.QTimer.singleShot(0, shell_app.stop))
        win.addAction("Reset Window Layout", self._reset_layout)
        win.addAction("Interface Size…", self._interface_size)
        win.addSeparator()
        sdk_act = win.addAction("Set Driven Key…", lambda: self.show_set_driven_key())
        trk_act = win.addAction("Track Editor…", lambda: self.show_track_editor())
        trk_act.setToolTip("Motion tracking of a movie clip (Blender's Movie Clip Editor, simpler): points, "
                           "tracking, camera solve")
        from . import keymap as _km
        _km.bind_action(trk_act, "window.track_editor")
        pytips.tag(trk_act, "import qt_shell\nte = qt_shell.api.track_editor(show=True)")
        sdk_act.setToolTip("Maya's Set Driven Key: a driver attribute drives other attributes (Blender drivers)")
        help_menu = blender_menu("Help", "TOPBAR_MT_help")
        # Help → Search (like Maya): finds menu items, buttons, tabs and operators – after the menu is filled
        help_menu.aboutToShow.connect(lambda m=help_menu: self._extend_help_menu(m))

    def _build_shortcuts(self):
        """Window shortcuts – their keys come from the keymap (Edit → Keyboard Shortcuts…)."""
        from . import keymap

        def sc(aid, fn):
            a = QtGui.QAction(self)
            a.setShortcutContext(QtCore.Qt.WindowShortcut)
            a.triggered.connect(fn)
            keymap.bind_action(a, aid)
            self.addAction(a)
        sc("window.new", lambda: run_op("wm.read_homefile", {"app_template": ""}))
        sc("window.open", lambda: run_op("wm.open_mainfile"))
        sc("window.open_recent", lambda: LazyMenu("TOPBAR_MT_file_open_recent", self).exec(QtGui.QCursor.pos()))
        sc("window.save", lambda: run_op("wm.save_mainfile"))
        sc("window.save_as", lambda: run_op("wm.save_as_mainfile"))
        sc("window.undo", self.undo)
        sc("window.redo", self.redo)
        sc("window.search", self.search)
        sc("window.find_all", lambda: self.find_all())
        sc("window.set_driven_key", lambda: self.show_set_driven_key())
        sc("window.drivers", lambda: self.show_drivers())
        sc("window.nla", lambda: self.show_nla())
        sc("window.track_editor", lambda: self.show_track_editor())
        sc("window.awesome_blender", lambda: self.show_awesome_blender())
        sc("window.toggle_viewport", lambda: self.toggle_viewport_enabled())
        sc("window.render", lambda: self.render_image(False))
        sc("window.render_anim", lambda: self.render_image(True))
        # Esc cancels a running render; enabled only while rendering, so Esc keeps its other uses
        self.render_cancel_act = QtGui.QAction(self)
        self.render_cancel_act.setShortcutContext(QtCore.Qt.WindowShortcut)
        self.render_cancel_act.triggered.connect(self.cancel_render)
        keymap.bind_action(self.render_cancel_act, "window.render_cancel")
        self.render_cancel_act.setEnabled(False)
        self.addAction(self.render_cancel_act)
        sc("window.show_render", self.show_render)
        sc("window.view_anim", self.view_animation)
        sc("window.quit", self.close)
        sc("window.play", lambda: self.timeline.toggle_play())
        sc("window.play_reverse", lambda: self.timeline.toggle_play(reverse=True))
        sc("window.frame_prev", lambda: self.timeline.step(-1))
        sc("window.frame_next", lambda: self.timeline.step(1))
        sc("window.maximize", self._toggle_maximize_viewport)
        sc("window.quad", self.viewports.toggle_quad)

    # ------------------------------------------------------------ operator handling
    @staticmethod
    def _macro_parts(idname):
        """(base operator, its property name in the macro, 'G' / 'R' / 'S' / 'N' (= along the normal)) of a
        transform macro such as
        mesh.extrude_region_move / mesh.extrude_faces_move / mesh.duplicate_move, else None."""
        names = bridge.op_rna_props(idname)
        subs = [n for n in names if "_OT_" in n]
        trs = [n for n in subs if n.startswith("TRANSFORM_OT_")]
        bases = [n for n in subs if not n.startswith("TRANSFORM_OT_")]
        if not trs or not bases:
            return None
        mod, name = bases[0].split("_OT_", 1)
        base = f"{mod.lower()}.{name}"
        if not bridge.op_exists(base):
            return None
        kind = {"TRANSFORM_OT_translate": "G", "TRANSFORM_OT_rotate": "R", "TRANSFORM_OT_resize": "S",
                "TRANSFORM_OT_shrink_fatten": "N"}.get(trs[0], "G")
        return base, bases[0], kind

    def _extrude_then_move(self, base, base_props, normal=False, kind="G"):
        vp = self.viewport
        res = run_op(base, dict(base_props))
        if "FINISHED" in res:
            vp.start_modal(kind)
            m = vp._modal
            if m and normal and kind == "G":
                m["axis"] = "Z"                    # along the normal of the selection (Blender's extrude)
                vp._set_modal_orient("NORMAL")
        return True

    def _interactive_op(self, idname, props):
        """Operators that follow the mouse (Qt Shell runs its own version of them in the Qt view)."""
        from . import valuemodal
        if idname.startswith("transform.") or idname.startswith("view3d.edit_mesh_extrude"):
            return True
        if idname in valuemodal.UNSUPPORTED or valuemodal.spec_for(idname, props) is not None:
            return True
        from . import meshtools
        if idname in meshtools.OPS:
            return True
        if self._macro_parts(idname) is not None:
            return True
        return idname.endswith("_move") and bridge.op_exists(idname[:-5])

    def _apply_shared(self, props, ctx=None):
        """Apply ▸ Location / Rotation / Scale … on objects whose data other objects use too (linked
        duplicates, instanced meshes): Blender refuses (\"Cannot apply to a multi user\") and, from its own
        menu, offers to make the data single-user first. Same question here. True = handled (asked)."""
        try:
            sel = [o for o in bpy.context.view_layer.objects if o.select_get() and o.data is not None]
        except Exception:
            return False
        shared = []
        for o in sel:
            if sum(1 for x in bpy.data.objects if x.data == o.data) > 1:
                shared.append(o)
        if not shared:
            return False
        names = ", ".join(o.name for o in shared[:5]) + (" …" if len(shared) > 5 else "")
        box = QtWidgets.QMessageBox(self)
        box.setIcon(QtWidgets.QMessageBox.Warning)
        box.setWindowTitle(tr("Apply Object Transform"))
        box.setText(f"The data of {len(shared)} object(s) is shared with other objects ({names}).")
        box.setInformativeText("Blender can't apply transforms to shared (multi-user) data. "
                               "Create new object-data users and apply the transformation? "
                               "The objects will no longer share their data.")
        ok = box.addButton("Make Single User and Apply", QtWidgets.QMessageBox.AcceptRole)
        box.addButton(QtWidgets.QMessageBox.Cancel)
        box.setDefaultButton(ok)
        box.exec()
        if box.clickedButton() is ok:
            p = dict(props)
            p["isolate_users"] = True
            res = run_op("object.transform_apply", p, ctx)
            if "FINISHED" in res:
                self.statusBar().showMessage(f"Applied – {len(shared)} object(s) got their own data.", 4000)
        else:
            self.statusBar().showMessage("Apply cancelled – the data is shared with other objects.", 4000)
        return True

    def special_op(self, idname, props, ctx=None):
        vp = self.viewport
        if idname == "wm.properties_edit":          # Blender's dialog can't open from Qt – our own one
            from . import propedit
            return propedit.edit_property(self, props, ctx)
        from . import sculptview, valuemodal
        if sculptview.covers() and self._interactive_op(idname, props) and sculptview.invoke(idname, props):
            return True                            # Blender's viewport shown: Blender's own modal operator there
        from . import meshtools                    # Loop Cut, Knife, Bisect, loop / ring / path picking …
        if idname in meshtools.OPS and meshtools.handle_op(vp, idname, props):
            return True
        if idname in ("transform.translate", "transform.rotate", "transform.resize"):
            vp.start_modal({"transform.translate": "G", "transform.rotate": "R", "transform.resize": "S"}[idname])
            return True
        from . import blkeys                       # Parent ▸ Make (Connected / Keep Offset), Move to Bone
        if blkeys.wants_menu(idname, props):       # Collection …: Blender's invoke asks first – a Qt menu
            blkeys.run(vp, idname, props)
            return True
        from . import valuemodal                   # Shear, Bevel, Adjust Light Power … following the mouse
        if valuemodal.start(vp, idname, props, ctx):
            return True
        if idname == "object.transform_apply" and not props.get("isolate_users") and self._apply_shared(props, ctx):
            return True
        if idname == "transform.mirror" and not any(props.get("constraint_axis") or ()):
            # Interactive Mirror: Blender's modal transform can't run in the hidden 3D view –
            # choose the axis from a menu instead (the same items as Mirror ▸ X Global …)
            self._mirror_menu(props, ctx)
            return True
        if idname in ("object.duplicate_move", "object.duplicate_move_linked"):
            res = run_op("object.duplicate", {"linked": idname.endswith("linked")})
            if "FINISHED" in res:
                vp.start_modal("G")
            return True
        # Blender's extrude menu items (Python operators) invoke a transform macro – Blender's own modal
        # transform would then run in the hidden 3D view and crash in recalcData_mesh (2026-10-25).
        # Extrude without moving, then Qt Shell's G along the normal (like Blender's default).
        extrude = {"view3d.edit_mesh_extrude_move_normal": "mesh.extrude_region",
                   "view3d.edit_mesh_extrude_move_shrink_fatten": "mesh.extrude_region",
                   "view3d.edit_mesh_extrude_manifold_normal": "mesh.extrude_region",
                   "view3d.edit_mesh_extrude_individual_move": "mesh.extrude_faces_indiv"}
        if idname in extrude:
            return self._extrude_then_move(extrude[idname], {}, normal=True)
        # any transform macro ("…_move", "…_shrink_fatten" …): run its first operator, then the Qt transform
        macro = self._macro_parts(idname)
        if macro is not None:
            base, key, tkind = macro
            sub_props = props.get(key) if isinstance(props.get(key), dict) else {}
            return self._extrude_then_move(base, sub_props, normal=tkind == "N", kind="G" if tkind == "N" else tkind)
        # "<operator>_move" macros (extrude, duplicate, …): run the operator, then an interactive G
        if idname.endswith("_move") and bridge.op_exists(idname[:-5]):
            mod, name = idname[:-5].split(".", 1)
            base_props = props.get(f"{mod.upper()}_OT_{name}", None)
            res = run_op(idname[:-5], dict(base_props) if isinstance(base_props, dict) else {})
            if "FINISHED" in res:
                vp.start_modal("G")
            return True
        if idname == "render.render":
            self.render_image(bool(props.get("animation")))
            return True
        if idname == "render.view_show":
            self.show_render()
            return True
        if idname == "render.play_rendered_anim":
            self.view_animation()       # Qt player with a timeline instead of Blender's separate window
            return True
        if idname == "wm.quit_blender":
            self.close()
            return True
        if idname == "wm.search_single_menu" and props.get("menu_idname"):
            dlg = MenuSearch(self, props["menu_idname"])
            dlg.move(QtGui.QCursor.pos() - QtCore.QPoint(20, 10))
            dlg.show()
            dlg.edit.setFocus()
            return True
        if idname in ("wm.search_menu", "wm.search_operator", "wm.search_single_menu"):
            self.search()
            return True
        if idname in ("wm.call_menu", "wm.call_menu_pie") and props.get("name"):
            m = LazyMenu(props["name"], self)
            m.auto_icons = "context_menu" in props["name"]     # right-click menus: an icon for every item
            m.exec(QtGui.QCursor.pos())
            return True
        if idname == "wm.call_panel" and props.get("name"):
            PopoverMenu(props["name"], self).exec(QtGui.QCursor.pos())
            return True
        if idname in ("wm.append", "wm.link"):
            self.append_dialog(link=idname == "wm.link")
            return True
        if idname == "view3d.view_selected":
            vp.frame_selected()
            return True
        if idname == "view3d.view_all":
            vp.frame_all()
            return True
        if idname == "view3d.view_center_camera":       # View → Frame Camera Bounds
            if not vp.camera_view and bpy.context.scene.camera is not None:
                vp.set_view("CAMERA")
            vp.camera_view_reset()
            return True
        if idname == "view3d.zoom_camera_1_to_1":        # View → Zoom Camera 1:1 (frame = render pixels)
            if vp.camera_view and bpy.context.scene.camera is not None:
                r = bpy.context.scene.render
                fw = vp.camera_frame_rect().width() / vp.cam_zoom
                px = r.resolution_x * r.resolution_percentage / 100 / vp.devicePixelRatioF()
                vp.cam_zoom = max(0.05, min(40.0, px / max(fw, 1)))
                vp.request_redraw()
                vp.update()
            return True
        if idname in DISCARDING_OPS and bpy.data.is_dirty:
            if not self._confirm_discard():
                return True
        return False

    def _mirror_menu(self, props, ctx=None):
        m = QtWidgets.QMenu(self)
        for space, orient in (("Global", "GLOBAL"), ("Local", "LOCAL")):
            for i, axis in enumerate("XYZ"):
                act = m.addAction(f"{axis} {space}")
                p = dict(props)
                p["constraint_axis"] = [j == i for j in range(3)]
                p["orient_type"] = orient
                act.triggered.connect(lambda _=False, p=p: run_op("transform.mirror", p, ctx))
            m.addSeparator()
        m.exec(QtGui.QCursor.pos())

    def _confirm_discard(self):
        r = QtWidgets.QMessageBox.question(
            self, "Unsaved Changes", "The file has unsaved changes. Save?",
            QtWidgets.QMessageBox.Save | QtWidgets.QMessageBox.Discard | QtWidgets.QMessageBox.Cancel)
        if r == QtWidgets.QMessageBox.Cancel:
            return False
        if r == QtWidgets.QMessageBox.Save:
            res = run_op("wm.save_mainfile")
            return "FINISHED" in res
        return True

    def file_dialog(self, idname, rna_props, props):
        start_dir = os.path.dirname(bpy.data.filepath) or os.path.expanduser("~")
        title = bridge.op_label(idname)
        globs = ""
        if "filter_glob" in rna_props:
            globs = rna_props["filter_glob"].default or ""
        if "filter_blender" in rna_props and not globs:
            globs = "*.blend"
        patterns = " ".join(g for g in globs.replace(",", ";").split(";") if g)
        filt = f"{title} ({patterns});;All files (*)" if patterns else "All files (*)"
        save = any(s in idname for s in ("export", "save", "write")) or idname.endswith("_as")
        multi = "files" in rna_props and not save
        if "directory" in rna_props and "filepath" not in rna_props and "files" not in rna_props:
            d = QtWidgets.QFileDialog.getExistingDirectory(self, title, start_dir)
            if not d:
                return False
            props["directory"] = d
            return True
        if save:
            stem = bpy.path.display_name_from_filepath(bpy.data.filepath) or "untitled"
            ext = ""
            if patterns:
                first = patterns.split()[0]
                if first.startswith("*."):
                    ext = first[1:]
            path, _ = QtWidgets.QFileDialog.getSaveFileName(self, title, os.path.join(start_dir, stem + ext), filt)
            if not path:
                return False
            if ext and not os.path.splitext(path)[1]:
                path += ext
            props["filepath"] = path
            return True
        if multi:
            paths, _ = QtWidgets.QFileDialog.getOpenFileNames(self, title, start_dir, filt)
            if not paths:
                return False
            props["filepath"] = paths[0]
            props["directory"] = os.path.dirname(paths[0])
            props["files"] = [{"name": os.path.basename(p)} for p in paths]
            return True
        path, _ = QtWidgets.QFileDialog.getOpenFileName(self, title, start_dir, filt)
        if not path:
            return False
        if "filepath" in rna_props:
            props["filepath"] = path
        if "directory" in rna_props:
            props["directory"] = os.path.dirname(path)
        if "filename" in rna_props:
            props["filename"] = os.path.basename(path)
        return True

    def append_dialog(self, link=False):
        start = os.path.dirname(bpy.data.filepath) or os.path.expanduser("~")
        title = "Link" if link else "Append"
        path, _ = QtWidgets.QFileDialog.getOpenFileName(self, title, start, "Blender (*.blend)")
        if not path:
            return
        src = path
        tmp = None
        if bpy.data.filepath and os.path.normcase(os.path.abspath(path)) == \
                os.path.normcase(os.path.abspath(bpy.data.filepath)):
            # Blender can't load from the open file ("Cannot load from the current blend file") – append from a
            # copy of its saved version instead (linking to yourself makes no sense)
            if link:
                QtWidgets.QMessageBox.information(self, title, "This file is the one that is open – it can't be "
                                                               "linked into itself. Use Append instead.")
                return
            import shutil
            tmp = os.path.join(tempfile.gettempdir(), "qtshell_append_" + os.path.basename(path))
            try:
                shutil.copy2(path, tmp)
            except Exception as ex:
                QtWidgets.QMessageBox.warning(self, title, f"Cannot read the saved file:\n{ex}")
                return
            src = tmp
            self.statusBar().showMessage("Appending from the saved version of the open file.", 6000)
        try:
            self._append_from(src, path, link, title)
        finally:
            if tmp is not None:
                try:
                    os.remove(tmp)
                except Exception:
                    pass

    def _append_from(self, src, path, link, title):
        try:
            with bpy.data.libraries.load(src) as (data_from, _data_to):
                cats = {a: list(getattr(data_from, a)) for a in dir(data_from)
                        if not a.startswith("_") and isinstance(getattr(data_from, a), list)
                        and getattr(data_from, a)}
        except Exception as ex:
            QtWidgets.QMessageBox.warning(self, title, str(ex))
            return
        dlg = QtWidgets.QDialog(self)
        dlg.setWindowTitle(os.path.basename(path))
        dlg.resize(420, 480)
        lay = QtWidgets.QVBoxLayout(dlg)
        combo = QtWidgets.QComboBox()
        for a in sorted(cats):
            combo.addItem(a, a)
        lst = QtWidgets.QListWidget()
        lst.setSelectionMode(QtWidgets.QAbstractItemView.ExtendedSelection)
        combo.currentIndexChanged.connect(lambda _i: (lst.clear(), lst.addItems(cats[combo.currentData()])))
        lay.addWidget(combo)
        lay.addWidget(lst)
        bb = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        bb.accepted.connect(dlg.accept)
        bb.rejected.connect(dlg.reject)
        lay.addWidget(bb)
        if "objects" in cats:
            combo.setCurrentIndex(combo.findData("objects"))
        if combo.count() and lst.count() == 0:      # setCurrentIndex above may have filled it already
            lst.addItems(cats[combo.currentData()])
        if dlg.exec() != QtWidgets.QDialog.Accepted:
            return
        attr = combo.currentData()
        # every name once: the list used to hold each object twice, and duplicate names in data_to make
        # Blender's BKE_blendfile_append crash (access violation in BLI_strncpy) – Select All + Append
        # closed Blender
        names = list(dict.fromkeys(i.text() for i in lst.selectedItems()))
        if not names:
            return
        try:
            with bpy.data.libraries.load(src, link=link) as (_df, data_to):
                setattr(data_to, attr, names)
        except Exception as ex:
            QtWidgets.QMessageBox.warning(self, title, str(ex))
            return
        ctx = bpy.context
        target = ctx.view_layer.active_layer_collection.collection
        new_obs = []
        for item in getattr(data_to, attr):
            if item is None:
                continue
            try:
                if attr == "objects":
                    target.objects.link(item)
                    new_obs.append(item)
                elif attr == "collections":
                    ctx.scene.collection.children.link(item)
                    new_obs.extend(item.all_objects)
            except Exception as ex:
                bridge.log(f"{title}: {item.name}: {ex}", "WARNING")
        # like Blender: the appended objects end up selected
        if new_obs:
            for o in ctx.view_layer.objects:
                try:
                    o.select_set(o in new_obs)
                except RuntimeError:
                    pass
            act = next((o for o in new_obs if o.name in ctx.view_layer.objects), None)
            if act is not None:
                ctx.view_layer.objects.active = act
        bridge.undo_push(title)
        n = len([i for i in getattr(data_to, attr) if i is not None])
        self.statusBar().showMessage(f"{title}: {n} {attr} from {os.path.basename(path)}", 5000)

    # ------------------------------------------------------------ render
    def render_image(self, animation=False):
        if self._rendering:
            return
        view = bpy.context.preferences.view
        old = view.render_display_type
        try:
            view.render_display_type = "NONE"
            # The render runs in a hidden helper window: Blender's render operator waits for Esc in the
            # window it was started from and stops the render job when that window closes – closing the
            # helper is the only way to cancel a render from Python (Esc can't be sent to Blender).
            win = self._render_helper_window()
            ctx = self._window_context(win) if win is not None else None
            if ctx is not None:
                with bpy.context.temp_override(**ctx):
                    res = bpy.ops.render.render("INVOKE_DEFAULT", animation=animation)
                sp = ctx["area"].spaces.active
                if getattr(sp, "image", 1) is None and _render_result_image() is not None:
                    sp.image = _render_result_image()    # created by the render operator on the first render
            else:
                with bridge.blender_context():
                    res = bpy.ops.render.render("INVOKE_DEFAULT", animation=animation)
            if "RUNNING_MODAL" in res:
                self._render_win = win if ctx is not None else None
                self._set_rendering(True, animation)
                if not animation:
                    self.render_window.render_started()     # like Blender: the render window opens
                    self.render_window.present()
                return
            self._close_render_helper(win)
        except Exception as ex:
            bridge.log(f"Asynchronous render failed ({ex}), rendering in blocking mode.", "WARNING")
            self._close_render_helper(getattr(self, "_render_win", None))
        finally:
            view.render_display_type = old
        # fallback: blocking render
        if not animation:
            self.render_window.render_started()
        QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.WaitCursor)
        try:
            with bridge.blender_context():
                bpy.ops.render.render(animation=animation, write_still=False)
        except Exception as ex:
            bridge.log(str(ex), "ERROR")
        finally:
            QtWidgets.QApplication.restoreOverrideCursor()
        self._render_anim = animation
        self._rendering = True
        self._on_render_done()

    # --- render helper window (for cancelling)
    def _render_helper_window(self):
        """A new (hidden) Blender window to start the render from; None if it can't be made."""
        wm = bpy.context.window_manager
        from . import native
        try:
            before = {w.as_pointer() for w in wm.windows}
            native_before = set(native.ghost_windows())
            with bridge.blender_context():
                bpy.ops.wm.window_new()
            new = [w for w in wm.windows if w.as_pointer() not in before]
        except Exception as ex:
            bridge.log(f"Render: no helper window ({ex}) – the render can't be cancelled.", "WARNING")
            return None
        if not new:
            return None
        win = new[0]
        active = self.isActiveWindow()
        act = getattr(self, "blender_visible_act", None)
        if act is None or not act.isChecked():
            # hidden but not minimized: Blender keeps drawing it, so its Image Editor (below) follows the
            # render – that is what the live preview reads (Blender skips minimized windows)
            native.hide_windows([h for h in native.ghost_windows() if h not in native_before])
        if active:
            self.activateWindow()                      # the new Blender window took the focus
        try:
            areas = list(win.screen.areas)
            area = max(areas, key=lambda a: a.width * a.height)
            area.type = "IMAGE_EDITOR"
            sp = area.spaces.active
            img = _render_result_image()
            if img is not None:
                sp.image = img
            for attr in ("show_region_header", "show_region_tool_header", "show_region_toolbar", "show_region_ui"):
                if hasattr(sp, attr):
                    setattr(sp, attr, False)        # the editor is only the picture (live preview capture)
            if hasattr(sp, "overlay"):
                sp.overlay.show_overlays = False
        except Exception as ex:
            bridge.log(f"Render: helper window has no Image Editor ({ex})", "WARNING")
        return win

    def _hide_blender_windows(self):
        act = getattr(self, "blender_visible_act", None)
        if act is None or not act.isChecked():          # Window → Show Blender Window keeps them visible
            shell_app.set_blender_visible(False)       # also refreshes the list of Blender's native windows

    @staticmethod
    def _window_context(win):
        try:
            areas = list(win.screen.areas)
        except Exception:
            return None
        if not areas:
            return None
        area = next((a for a in areas if a.type == "IMAGE_EDITOR"), None) or \
            max(areas, key=lambda a: a.width * a.height)
        region = next((r for r in area.regions if r.type == "WINDOW"), None)
        ctx = dict(window=win, screen=win.screen, area=area)
        if region is not None:
            ctx["region"] = region
        return ctx

    def _close_render_helper(self, win):
        self._render_win = None
        return self.close_blender_window(win)

    def close_blender_window(self, win):
        """Closes a helper Blender window (render helper, sculpt view) and makes drawing safe again."""
        if win is None:
            return False
        try:
            if win.as_pointer() not in {w.as_pointer() for w in bpy.context.window_manager.windows}:
                return False
            with bpy.context.temp_override(window=win, screen=win.screen):
                bpy.ops.wm.window_close()
        except Exception as ex:
            bridge.log(f"Render: closing the helper window failed ({ex})", "WARNING")
            return False
        # Closing a Blender window leaves no GPU context active: pause offscreen drawing until Blender has
        # made the main window drawable again (WM_PAINT → GHOST WindowUpdate), otherwise draw_view3d crashes.
        bridge.hold_gpu()
        self._hide_blender_windows()            # also refreshes the list of Blender's native windows
        bridge.restore_gpu_context()
        from . import native
        native.repaint_blender_windows()
        return True

    def _set_rendering(self, on, animation=False):
        self._rendering = on
        self._render_anim = animation
        if on:
            self._render_t0 = time.monotonic()
            self._live_t = 0.0
            self._render_poll.start()
        else:
            self._render_poll.stop()
        cancellable = on and getattr(self, "_render_win", None) is not None
        self.render_cancel_btn.setVisible(on)
        self.render_cancel_btn.setEnabled(cancellable)
        self.render_cancel_act.setEnabled(cancellable)
        if on:
            self.statusBar().showMessage("Rendering… (" + keymap.text("window.render_cancel") + " to cancel)"
                                         if cancellable else "Rendering…")
        rv = getattr(self, "render_window", None)
        if rv is not None and hasattr(rv, "set_rendering"):
            rv.set_rendering(on, cancellable)

    def is_rendering(self):
        return bool(self._rendering)

    def _poll_render(self):
        if not self._rendering:
            self._render_poll.stop()
            return
        if not bridge.is_rendering():
            self._on_render_done()
            return
        if getattr(self, "_render_anim", False):
            return
        now = time.monotonic()
        rv = self.render_window
        if now - self._live_t >= 1.0 and rv.is_shown():
            self._live_t = now
            self._live_preview()
            self._live_t = time.monotonic()          # the next one a second after this one finished

    def _live_preview(self):
        """Image render in progress: the picture so far, about once a second (like Blender's render window).

        Python can't read the Render Result while rendering (Image.pixels / save_render / image.save_as all
        refuse), so the hidden helper window shows it in an Image Editor (hidden, not minimized → Blender
        draws it) and its area is captured with screen.screenshot_area, then cropped to the picture."""
        win = getattr(self, "_render_win", None)
        if win is None:
            return False
        ctx = self._window_context(win)
        if ctx is None or ctx["area"].type != "IMAGE_EDITOR" or "region" not in ctx:
            return False
        area, region = ctx["area"], ctx["region"]
        sp = area.spaces.active
        path = os.path.join(tempfile.gettempdir(), "qtshell_render_live.png")
        import contextlib
        import io
        try:
            if sp.image is None and _render_result_image() is not None:
                sp.image = _render_result_image()
            r = bpy.context.scene.render
            iw, ih = r.resolution_x * r.resolution_percentage / 100.0, r.resolution_y * r.resolution_percentage / 100.0
            # centred with a margin: the editor draws its render info text over the top of its region
            margin = 90
            ratio = min((region.width - 2 * margin) / max(1.0, iw), (region.height - 2 * margin) / max(1.0, ih))
            with contextlib.redirect_stdout(io.StringIO()):
                with bpy.context.temp_override(**ctx):
                    bpy.ops.image.view_all(fit_view=True)
                    if ratio > 0:
                        bpy.ops.image.view_zoom_ratio(ratio=ratio)
                with bpy.context.temp_override(window=win, screen=win.screen):
                    bpy.ops.wm.redraw_timer(type="DRAW_WIN_SWAP", iterations=1)      # draw the helper now
                if os.path.exists(path):
                    os.remove(path)
                with bpy.context.temp_override(**ctx):
                    bpy.ops.screen.screenshot_area(filepath=path, check_existing=False)
            zx, zy = tuple(sp.zoom)
            rx, ry, rw, rh = region.x - area.x, region.y - area.y, region.width, region.height
            ah = area.height
        except Exception as ex:
            bridge.log(f"Render: live preview failed ({ex})", "WARNING")
            return False
        from .anim_player import load_image
        shot = load_image(path)
        if shot is None or shot.isNull():
            return False
        # the screenshot is the whole area (pixels, origin top-left); the picture is centred in the region
        sx = shot.width() / max(1, area.width)
        sy = shot.height() / max(1, ah)
        dw, dh = iw * zx * sx, ih * zy * sy
        cx = (rx + rw / 2.0) * sx
        cy = (ah - (ry + rh / 2.0)) * sy
        rect = QtCore.QRect(int(round(cx - dw / 2)) + 1, int(round(cy - dh / 2)) + 1,
                            int(round(dw)) - 2, int(round(dh)) - 2)        # without the editor's image frame
        rect = rect.intersected(shot.rect())
        if rect.width() < 2 or rect.height() < 2:
            return False
        return self.render_window.show_live(shot.copy(rect))

    def cancel_render(self):
        """Render → Cancel Render, Esc, the Cancel Render button: stops the running render (image or animation)."""
        if not self._rendering:
            return False
        win = getattr(self, "_render_win", None)
        if win is None or not self._close_render_helper(win):
            self.statusBar().showMessage("This render can't be cancelled from Qt Shell.", 4000)
            return False
        self._render_cancelled = True
        self.statusBar().showMessage("Cancelling render…")
        if not bridge.is_rendering():
            shell_app.hub().render_done.emit()         # the job is gone already
        return True

    def _on_render_frame(self, frame):
        """While an animation renders: the Timeline playhead follows the frame being rendered."""
        if not (self._rendering and getattr(self, "_render_anim", False)):
            return
        sc = bpy.context.scene
        try:
            self.timeline.sync()
        except Exception:
            pass
        n = sc.frame_end - sc.frame_start + 1
        self.statusBar().showMessage(f"Rendering frame {frame} ({frame - sc.frame_start + 1} / {n})… "
                                     f"{keymap.text('window.render_cancel')} to cancel")

    def _extend_render_menu(self, menu):
        """Render menu: Cancel Render under Render Animation (enabled while rendering)."""
        acts = menu.actions()
        after = next((a for a in acts if a.text().replace("&", "").startswith("Render Animation")), None)
        idx = acts.index(after) + 1 if after is not None else 0
        before = acts[idx] if idx < len(acts) else None
        act = QtGui.QAction(icons.icon("render_cancel"), "Cancel Render", menu)
        act.setText(keymap.render("Cancel Render\t{window.render_cancel}"))   # the window action has the key
        act.setEnabled(self._rendering and getattr(self, "_render_win", None) is not None)
        act.setToolTip("Stop the running render (image or animation)")
        act.triggered.connect(self.cancel_render)
        if before is not None:
            menu.insertAction(before, act)
        else:
            menu.addAction(act)
        # Blue Pencil / annotations in renders, Viewport Render (playblast)
        from . import burnin

        def sep():
            x = QtGui.QAction(menu)
            x.setSeparator(True)
            return x
        extra = [sep()]
        bi = QtGui.QAction(icons.icon("tool_blue_pencil"), "Burn In Blue Pencil / Annotations", menu)
        bi.setCheckable(True)
        bi.setChecked(burnin.enabled())
        bi.setToolTip("Draw the Blue Pencil layers of the camera and the annotations into renders: Render Image "
                      "shows / saves them, Render Animation writes the frames again into the folder 'overlay'")
        bi.toggled.connect(lambda on: burnin.set_enabled(on))
        extra.append(bi)
        now = QtGui.QAction("Burn In Rendered Animation Now", menu)
        now.setToolTip("Write the rendered frames with the drawings into the folder 'overlay' (no new render)")
        now.triggered.connect(lambda: self.burn_in_animation(show=True))
        extra += [now, sep()]
        vi = QtGui.QAction(icons.icon("camera"), "Viewport Render Image", menu)
        vi.setToolTip("The scene drawn like the 3D view through the camera at the render size, with the drawings")
        vi.triggered.connect(self.viewport_render_image)
        va = QtGui.QAction(icons.icon("camera"), "Viewport Render Animation", menu)
        va.setToolTip("Playblast of the frame range (folder 'playblast' next to the output, PNG) – opens in the "
                      "Animation Player")
        va.triggered.connect(self.viewport_render_animation)
        extra += [vi, va]
        for x in extra:
            if before is not None:
                menu.insertAction(before, x)
            else:
                menu.addAction(x)

    def _on_render_done(self):
        if not self._rendering:
            return
        win = getattr(self, "_render_win", None)
        if win is not None:
            self._close_render_helper(win)
        cancelled = getattr(self, "_render_cancelled", False)
        self._render_cancelled = False
        anim = getattr(self, "_render_anim", False)
        self._set_rendering(False, anim)
        hooks, self._render_done_hooks = list(getattr(self, "_render_done_hooks", ())), []
        if hooks:                                # someone borrowed the render (Video Sequencer → Export)
            for fn in hooks:
                try:
                    fn(cancelled)
                except Exception:
                    bridge.log(f"Render: after-render hook failed:\n{traceback.format_exc()}", "ERROR")
            try:
                self.timeline.sync()
            except Exception:
                pass
            return
        if anim:
            try:
                self.timeline.sync()            # Blender puts the scene frame back after the render
            except Exception:
                pass
            if cancelled:
                self.statusBar().showMessage("Animation render cancelled.", 6000)
            else:
                self.statusBar().showMessage(f"Animation rendered to {bpy.context.scene.render.filepath}", 8000)
                from . import burnin
                if burnin.enabled() and burnin.has_content():
                    self.burn_in_animation()
            ap = getattr(self, "anim_player", None)
            if ap is not None and ap.is_shown():
                ap.update_animation()          # an open player shows the new frames right away
            return
        self.statusBar().showMessage("Render cancelled." if cancelled else "Render finished.", 4000)
        self.render_window.render_finished()
        self.render_window.present()

    # ------------------------------------------------------------ burn-in / Viewport Render
    def burn_in_animation(self, show=False):
        """The rendered frames with Blue Pencil / annotations → folder 'overlay' (Render → Burn In …)."""
        from . import burnin
        QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.WaitCursor)
        try:
            n, msg = burnin.burn_animation()
        except Exception as ex:
            n, msg = 0, f"Burn-in failed: {ex}"
            bridge.log(msg, "WARNING")
        finally:
            QtWidgets.QApplication.restoreOverrideCursor()
        self.statusBar().showMessage(msg, 10000)
        if n and show:
            self.view_animation(source="OVERLAY")
        return n

    def viewport_render_image(self):
        from . import burnin
        sc = bpy.context.scene
        vp = self.viewport
        if sc.camera is None and vp.camera_view:
            self.statusBar().showMessage("Viewport Render: the scene has no camera.", 5000)
            return None
        img = burnin.viewport_render(sc, overlays=True, vp=vp)
        if img is None:
            self.statusBar().showMessage("Viewport Render: no 3D view to draw with.", 5000)
            return None
        info = self.render_window._collect_info()
        info["engine"] = "Viewport"
        if not vp.camera_view:
            info["camera"] = vp.view_name
        self.render_window.present()               # shown first: the picture is fitted to its real size
        self.render_window.show_external(img, info)
        self.statusBar().showMessage("Viewport Render done (Image → Save As saves it).", 5000)
        return img

    def viewport_render_animation(self):
        from . import burnin
        QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.WaitCursor)
        try:
            n, folder = burnin.playblast(vp=self.viewport)
        except Exception as ex:
            n, folder = 0, f"Viewport Render failed: {ex}"
            bridge.log(folder, "WARNING")
        finally:
            QtWidgets.QApplication.restoreOverrideCursor()
        if n:
            self.statusBar().showMessage(f"Viewport Render: {n} frames in {folder}", 10000)
            self.view_animation(source="PLAYBLAST")
        else:
            self.statusBar().showMessage(folder, 8000)
        return n

    def undo(self):
        """Ctrl+Z – a sculpt stroke (sent to Blender in pieces) goes back as a whole."""
        from . import sculpt
        for _i in range(max(1, sculpt.undo_steps())):
            run_op("ed.undo")

    def redo(self):
        from . import sculpt
        for _i in range(max(1, sculpt.redo_steps())):
            run_op("ed.redo")

    def _bp_tool_changed(self):
        """The first time the Blue Pencil tool is picked in a session its panel opens."""
        from . import bluepencil
        if bluepencil.tool_active() and not self._bp_panel_shown:
            self._bp_panel_shown = True
            if not self.docks["bluepencil"].isVisible():
                bluepencil.show_panel()
        from . import gizmo as _gz
        cur_tool = _gz.tool_state(self.hub).tool
        prev_tool, self._ann_prev_tool = getattr(self, "_ann_prev_tool", None), cur_tool
        if cur_tool == "ANNOTATE" and prev_tool not in (None, "ANNOTATE") and not self._ann_panel_shown:
            self._ann_panel_shown = True          # the first time Annotate is picked its panel opens
            if not self.docks["annotations"].isVisible():
                from . import annotate_panel
                annotate_panel.show_panel("VIEW3D")

    def view_animation(self, source=None):
        """Render → View Animation (Ctrl+F11): the Animation Player (rendered frames + timeline).
        source: RENDER / OVERLAY / PLAYBLAST – what it shows (None: as last time)."""
        from .anim_player import AnimPlayer
        if getattr(self, "anim_player", None) is None:
            self.anim_player = AnimPlayer(self)
        if source is not None and source != getattr(self.anim_player, "source", None):
            self.anim_player.source = source            # present() reads the frames
            self.anim_player.source_combo.setCurrentIndex(self.anim_player.source_combo.findData(source))
            QtCore.QSettings("QtShell", "QtShell").setValue("anim_player/source", source)
        self.anim_player.present()

    def show_render(self):
        """View Render (F11): opens the render window with the last result; F11 again closes it."""
        rv = self.render_window
        if rv.isVisible() and rv.isActiveWindow():
            rv.close()
            return
        rv.load_result(keep_view=rv.isVisible())
        rv.present()

    def _extend_help_menu(self, menu):
        from . import menufind
        try:
            menufind.add_to_menu(menu, self)
        except Exception as ex:
            bridge.log(f"Help search: {ex}", "ERROR")
        menu.addSeparator()
        try:
            from . import blicons as _bi
            aw_icon = _bi.icon("BLENDER") if _bi.has("BLENDER") else QtGui.QIcon()
        except Exception:
            aw_icon = QtGui.QIcon()
        a = menu.addAction(aw_icon, "Awesome Blender…")
        a.setToolTip("Add-ons, free resources, tools and tutorials from github.com/agmmnn/awesome-blender – "
                     "search, open the web page or the download page")
        a.setShortcut(QtGui.QKeySequence(_km_text("window.awesome_blender")))
        pytips.tag(a, "import qt_shell\naw = qt_shell.api.awesome_blender(show=True)")
        a.triggered.connect(lambda: QtCore.QTimer.singleShot(0, self.show_awesome_blender))
        act = menu.addAction("Check for Qt Shell Updates…")
        act.setToolTip(f"Qt Shell {_QT_SHELL_VERSION} – look for a newer release on GitHub (release notes, "
                       "Install, Open Release Page)")
        pytips.tag(act, "import qt_shell; qt_shell.api.check_for_updates()")
        act.triggered.connect(lambda: QtCore.QTimer.singleShot(0, self.check_for_updates))
        from . import about
        a = menu.addAction(about.heart_icon(16), "About the Author…")
        a.setToolTip("Who makes Qt Shell – and how to support it")
        a.triggered.connect(lambda: about.show(self))
        a = menu.addAction(about.coins_icon(16), "Sponsors…")
        a.setToolTip("Become a sponsor of Qt Shell")
        a.triggered.connect(lambda: about.show_sponsor(self))
        a = menu.addAction(about.support_icon(16), "Get Support…")
        a.setToolTip("Paid help with Qt Shell – online and remote, paid in advance via PayPal")
        pytips.tag(a, "import qt_shell.about as about; about.show_support()")
        a.triggered.connect(lambda: about.show_support(self))
        from . import splash
        a = menu.addAction(QtGui.QIcon(splash.ICON), "Show Qt Shell Banner")
        a.setToolTip("Shows the startup banner again – it goes away when the mouse moves")
        a.triggered.connect(lambda: QtCore.QTimer.singleShot(120, lambda: splash.show(self, force=True)))
        # links to the project on the web (opened in the default browser)
        menu.addSeparator()
        try:
            from . import blicons
            icon = blicons.icon("URL") if blicons.has("URL") else QtGui.QIcon()
        except Exception:
            icon = QtGui.QIcon()
        for text, url, tip in QT_SHELL_LINKS:
            a = menu.addAction(icon, text)
            a.setToolTip(f"{tip}\n{url}")
            a.setStatusTip(url)
            a.setData(url)
            a.triggered.connect(lambda _=False, u=url: open_url(u))

    def check_for_updates(self):
        """Help → Check for Qt Shell Updates…: the dialog (compares with the GitHub releases)."""
        from . import updates
        return updates.open_dialog(self)

    def _auto_update_check(self):
        try:
            from . import updates
            updates.auto_check(self)
        except Exception as ex:
            bridge.log(f"Update check: {ex}", "WARNING")

    def show_nla(self):
        """Window → Nonlinear Animation: tracks, clips and animation layers (Blender's NLA, Maya's Time Editor)."""
        d = self.docks.get("nla")
        if d is not None:
            if not d.isVisible() and not d.isFloating():      # it needs width: next to the Timeline / Dope Sheet
                t = self.docks.get("timeline")
                if t is not None and t.isVisible() and not t.isFloating():
                    self.tabifyDockWidget(t, d)
            d.show()
            d.raise_()
        self.nla.refresh(force=True)
        return self.nla

    def show_drivers(self):
        """Window → Drivers: the overview / editor of every driver and driven key."""
        d = self.docks.get("drivers")
        if d is not None:
            if not d.isVisible() and not d.isFloating():      # it needs width: next to the Timeline / Dope Sheet
                t = self.docks.get("timeline")
                if t is not None and t.isVisible() and not t.isFloating():
                    self.tabifyDockWidget(t, d)
            d.show()
            d.raise_()
        self.drivers.refresh(force=True)
        return self.drivers

    def show_track_editor(self):
        """Window → Track Editor…: motion tracking (Blender's Movie Clip Editor, simpler)."""
        from . import track_editor
        return track_editor.show(self)

    def show_awesome_blender(self):
        """Help → Awesome Blender…: the community list of add-ons / resources / tutorials, searchable."""
        from . import awesome
        return awesome.show(self)

    def show_set_driven_key(self):
        """Key → Set Driven Key… (Maya): the Set Driven Key window on Blender's drivers."""
        from . import setdrivenkey
        return setdrivenkey.show(self)

    def find_all(self, text=""):
        """Help → Search: menu items, buttons, tabs and operators of the whole window."""
        from . import menufind
        return menufind.open_popup(self, text)

    # ------------------------------------------------------------ misc
    def search(self):
        dlg = OperatorSearch(self)
        dlg.move(self.mapToGlobal(QtCore.QPoint(self.width() // 2 - 260, 80)))
        dlg.show()
        dlg.edit.setFocus()

    def modes_of_active(self):
        """[(mode, label)] the active object can switch to (like the header's mode menu)."""
        ob = bpy.context.view_layer.objects.active
        if ob is None:
            return []
        allowed = self._TYPE_MODES.get(ob.type, ("OBJECT",))
        labels = dict(MODES)
        return [(m, labels.get(m, m.replace("_", " ").title())) for m in allowed]

    def switch_mode(self, mode):
        """Mode shortcuts (Alt+1 … / Ctrl+Tab menu): switches the active object to a mode it supports."""
        ob = bpy.context.view_layer.objects.active
        if ob is None:
            self.statusBar().showMessage("No active object.", 3000)
            return False
        avail = [m for m, _l in self.modes_of_active()]
        if mode not in avail:
            self.statusBar().showMessage(
                f"{dict(MODES).get(mode, mode)} is not available for {ob.type.title()} objects.", 3000)
            return False
        if ob.mode != mode:
            run_op("object.mode_set", {"mode": mode})
        self._on_mode(bpy.context.mode)
        return True

    def mode_menu(self, pos=None):
        """Ctrl+Tab: the modes of the active object at the mouse – 1, 2, 3 … pick one (like Blender's mode pie)."""
        modes = self.modes_of_active()
        if not modes:
            self.statusBar().showMessage("No active object.", 3000)
            return
        ob = bpy.context.view_layer.objects.active
        m = QtWidgets.QMenu(self)
        m.setTitle("Mode")
        for i, (mode, label) in enumerate(modes):
            act = m.addAction(icons.icon(MODE_ICONS.get(mode, "")), f"&{i + 1}  {tr(label)}")
            act.setCheckable(True)
            act.setChecked(ob.mode == mode)
            act.triggered.connect(lambda _=False, md=mode: self.switch_mode(md))
        m.exec(pos or QtGui.QCursor.pos())

    def _set_mode(self, idx):
        mode = self.mode_combo.itemData(idx)
        run_op("object.mode_set", {"mode": mode})
        self._on_mode(bpy.context.mode)

    def _set_selmode(self, i):
        from . import editmesh
        shift = QtWidgets.QApplication.keyboardModifiers() & QtCore.Qt.ShiftModifier
        cur = list(editmesh.select_mode())
        if shift:
            cur[i] = not cur[i]
            if not any(cur):
                cur[i] = True
        else:
            cur = [k == i for k in range(3)]
        editmesh.set_select_mode(*cur)
        self._sync_selmode()
        self.viewports.request_redraw()

    def _sync_selmode(self):
        try:
            mode = tuple(bpy.context.tool_settings.mesh_select_mode)
        except Exception:
            return
        edit = bpy.context.mode == "EDIT_MESH"
        for b, on in zip(self.selmode_buttons, mode):
            b.setVisible(edit)
            b.setChecked(bool(on))

    def _on_mode(self, mode):
        from . import sculpt, sculptview
        sculpt.forget()                      # undo groups of strokes belong to one Sculpt Mode session
        # Blender's own 3D view embedded in the Qt view (Sculpt Mode / always – Qt Preferences → Viewport);
        # deferred – the mode may have been switched from inside that Blender window
        QtCore.QTimer.singleShot(0, sculptview.sync)
        if mode == "SCULPT" and not getattr(self, "_sculpt_panel_shown", False) and "sculpt" in self.docks:
            self._sculpt_panel_shown = True  # the Sculpt panel opens the first time Sculpt Mode is entered
            self.docks["sculpt"].show()
            self.docks["sculpt"].raise_()
        if mode == "PAINT_VERTEX" and not getattr(self, "_vpaint_panel_shown", False) and "vpaint" in self.docks:
            self._vpaint_panel_shown = True  # the Vertex Paint panel opens the first time Vertex Paint is entered
            self.docks["vpaint"].show()
            self.docks["vpaint"].raise_()
        if mode == "PAINT_TEXTURE" and not getattr(self, "_tpaint_panel_shown", False) and "tpaint" in self.docks:
            self._tpaint_panel_shown = True  # the Texture Paint panel opens the first time Texture Paint is entered
            self.docks["tpaint"].show()
            self.docks["tpaint"].raise_()
        ob = bpy.context.view_layer.objects.active
        cur = ob.mode if ob else "OBJECT"
        self.mode_combo.blockSignals(True)
        self.mode_combo.setCurrentIndex(max(0, self.mode_combo.findData(cur)))
        self.mode_combo.blockSignals(False)
        for m in getattr(self, "mesh_menus", []):
            m.menuAction().setVisible(mode == "EDIT_MESH")
        self._sync_selmode()
        self._sync_mode_combo()
        try:
            self._rebuild_editor_menus()
            self._sync_header()
        except Exception:
            bridge.log("3D view header:\n" + __import__("traceback").format_exc(), "WARNING")
        self.viewports.request_redraw()

    # modes offered by the mode menu, per object type (like Blender)
    _TYPE_MODES = {
        "MESH": ("OBJECT", "EDIT", "SCULPT", "VERTEX_PAINT", "WEIGHT_PAINT", "TEXTURE_PAINT"),
        "ARMATURE": ("OBJECT", "EDIT", "POSE"),
        "CURVE": ("OBJECT", "EDIT"), "SURFACE": ("OBJECT", "EDIT"), "META": ("OBJECT", "EDIT"),
        "FONT": ("OBJECT", "EDIT"), "LATTICE": ("OBJECT", "EDIT"),
        "CURVES": ("OBJECT", "EDIT", "SCULPT_CURVES"),
        "GREASEPENCIL": ("OBJECT", "EDIT", "SCULPT_GREASE_PENCIL", "PAINT_GREASE_PENCIL",
                         "WEIGHT_GREASE_PENCIL", "VERTEX_GREASE_PENCIL"),
    }

    def _sync_mode_combo(self):
        ob = bpy.context.view_layer.objects.active
        modes = self._TYPE_MODES.get(ob.type if ob else "", ("OBJECT",))
        if tuple(self.mode_combo.itemData(i) for i in range(self.mode_combo.count())) != modes:
            items = bpy.types.Object.bl_rna.properties["mode"].enum_items
            self.mode_combo.blockSignals(True)
            self.mode_combo.clear()
            for m in modes:
                it = items.get(m)
                self.mode_combo.addItem(icons.icon(MODE_ICONS.get(m, "")), tr(it.name) if it else m.title(), m)
            self.mode_combo.blockSignals(False)
        cur = ob.mode if ob else "OBJECT"
        self.mode_combo.blockSignals(True)
        self.mode_combo.setCurrentIndex(max(0, self.mode_combo.findData(cur)))
        self.mode_combo.blockSignals(False)

    def _sync_shading(self):
        b = self.shading_buttons.get(self.viewport.shading())
        if b:
            b.setChecked(True)
        self._sync_header()

    def _camera_to_view(self):
        cam = bpy.context.scene.camera
        if cam is None:
            return
        vp = self.viewport
        vm, _pm = vp.matrices(vp.width(), vp.height())
        cam.matrix_world = vm.inverted()
        bridge.undo_push("Camera to View")

    def _toggle_maximize_viewport(self):
        vis = any(d.isVisible() for d in self.docks.values())
        if vis:
            self._hidden_docks = [d for d in self.docks.values() if d.isVisible()]
            for d in self._hidden_docks:
                d.hide()
        else:
            for d in getattr(self, "_hidden_docks", []):
                d.show()

    def _scale_docks(self, ratio):
        """Side docks get wider/narrower with the interface size; the viewport keeps ≥ 40 % of the width."""
        side = {}
        for d in self.docks.values():
            if d.isFloating() or not d.isVisible():
                continue
            area = self.dockWidgetArea(d)
            if area in (QtCore.Qt.LeftDockWidgetArea, QtCore.Qt.RightDockWidgetArea):
                side.setdefault(area, []).append(d)
        if not side:
            return
        # one width per side (docks stacked on one side share it)
        widths = {a: max(d.width() for d in ds) * ratio for a, ds in side.items()}
        limit = self.width() * 0.6
        total = sum(widths.values())
        if total > limit:
            widths = {a: w * limit / total for a, w in widths.items()}
        docks = [ds[0] for ds in side.values()]
        self.resizeDocks(docks, [int(widths[a]) for a in side], QtCore.Qt.Horizontal)

    def toggle_sidebar(self):
        d = self.docks["sidebar"]
        d.setVisible(not d.isVisible())
        if d.isVisible():
            d.raise_()
            if not d.isFloating() and d.width() < theme.px(180):
                self.resizeDocks([d], [theme.px(260)], QtCore.Qt.Horizontal)

    def show_qt_preferences(self):
        from . import prefs_window
        prefs_window.show(self)

    def extend_builtin_menu(self, menu, key):
        """Adds Qt Shell's own items to menus generated from Blender (called when they open)."""
        if key != "edit":
            return
        act = QtGui.QAction("Qt Preferences…", menu)
        act.setToolTip("Settings of Qt Shell (Blender's own settings: Preferences…)")
        act.triggered.connect(self.show_qt_preferences)
        keys = QtGui.QAction("Keyboard Shortcuts…", menu)
        keys.setToolTip("All Qt Shell shortcuts in one window – search and change them; "
                        "mouse navigation Blender / Maya")
        keys.triggered.connect(self.show_shortcuts)
        after = None
        acts = menu.actions()
        for i, a in enumerate(acts):
            if a.text().replace("&", "").strip().lower().startswith("preferences"):
                after = acts[i + 1] if i + 1 < len(acts) else None
                for x in (act, keys):
                    menu.insertAction(after, x) if after is not None else menu.addAction(x)
                return
        menu.addSeparator()
        menu.addAction(act)
        menu.addAction(keys)

    def show_shortcuts(self):
        from . import shortcuts_window
        shortcuts_window.show(self)

    def _interface_size(self):
        InterfaceSizeDialog(self).exec()

    def _restore_saved_layout(self, st):
        try:
            self.restoreState(st)
        except Exception:
            bridge.log("Saved window layout: " + __import__("traceback").format_exc(), "WARNING")
        try:
            # a layout saved before the Shelf dock existed: put it at the top
            if not self.restoreDockWidget(self.docks["shelf"]):
                self.addDockWidget(QtCore.Qt.TopDockWidgetArea, self.docks["shelf"])
                self.docks["shelf"].show()
            # a layout saved before the sidebar existed: give it its own full-height column
            sb = self.docks["sidebar"]
            if not self.restoreDockWidget(sb):
                self.addDockWidget(QtCore.Qt.RightDockWidgetArea, sb, QtCore.Qt.Horizontal)
                sb.hide()
            # never float from a restored state (floating docks float again later, see _float_saved_docks)
            for d in self.docks.values():
                if d.isFloating():
                    d.setFloating(False)
        except RuntimeError:
            pass

    def _reset_layout(self):
        for key, area in (("outliner", QtCore.Qt.RightDockWidgetArea), ("properties", QtCore.Qt.RightDockWidgetArea),
                          ("timeline", QtCore.Qt.BottomDockWidgetArea), ("console", QtCore.Qt.BottomDockWidgetArea),
                          ("last_op", QtCore.Qt.LeftDockWidgetArea),
                          ("node_editor", QtCore.Qt.BottomDockWidgetArea),
                          ("uv_editor", QtCore.Qt.BottomDockWidgetArea),
                          ("text_editor", QtCore.Qt.BottomDockWidgetArea),
                          ("graph_editor", QtCore.Qt.BottomDockWidgetArea),
                          ("image_editor", QtCore.Qt.BottomDockWidgetArea),
                          ("shelf", QtCore.Qt.TopDockWidgetArea)):
            d = self.docks[key]
            d.setFloating(False)
            self.addDockWidget(area, d)
            d.show()
        self.tabifyDockWidget(self.docks["timeline"], self.docks["console"])
        self.tabifyDockWidget(self.docks["timeline"], self.docks["node_editor"])
        self.tabifyDockWidget(self.docks["timeline"], self.docks["uv_editor"])
        self.tabifyDockWidget(self.docks["timeline"], self.docks["text_editor"])
        self.tabifyDockWidget(self.docks["timeline"], self.docks["graph_editor"])
        self.tabifyDockWidget(self.docks["timeline"], self.docks["image_editor"])
        for name in ("dope_sheet", "drivers", "nla"):  # hidden unless asked for (Window menu / Animation workspace)
            ds = self.docks[name]
            ds.setFloating(False)
            self.addDockWidget(QtCore.Qt.BottomDockWidgetArea, ds)
            self.tabifyDockWidget(self.docks["timeline"], ds)
            ds.hide()
        sq = self.docks["sequencer"]            # hidden unless asked for (it embeds a Blender window)
        sq.setFloating(False)
        self.addDockWidget(QtCore.Qt.BottomDockWidgetArea, sq)
        self.tabifyDockWidget(self.docks["timeline"], sq)
        sq.hide()

    def _on_log(self, msg, level):
        if level in ("ERROR", "WARNING"):
            line = msg.splitlines()[-1] if msg else msg
            self._last_log_line = line          # already in the Console as a log message
            self.statusBar().showMessage(line, 6000)

    # ------------------------------------------------------------ status history
    def _on_status_message(self, msg):
        if not msg:
            return                               # the message timed out / was cleared
        hist = status_history()
        stamp = time.strftime("%H:%M:%S")
        if hist and hist[-1][1] == msg and time.time() - hist[-1][2] < 0.5:
            return                               # the same message set twice in a row
        hist.append((stamp, msg, time.time()))
        if msg != self._last_log_line:
            try:
                self.console.write(f"[status {stamp}] {msg}\n", "#8a8a8a")
            except Exception:
                pass
        self._last_log_line = None
        if self._status_dialog is not None and self._status_dialog.isVisible():
            self._status_dialog.refresh()

    def show_status_history(self):
        if self._status_dialog is None:
            self._status_dialog = StatusHistoryDialog(self)
        self._status_dialog.refresh()
        self._status_dialog.show()
        self._status_dialog.raise_()
        self._status_dialog.activateWindow()

    def eventFilter(self, obj, ev):
        if obj is self.statusBar() and ev.type() == QtCore.QEvent.MouseButtonRelease \
                and ev.button() == QtCore.Qt.LeftButton:
            self.show_status_history()
            return True
        return super().eventFilter(obj, ev)

    def _on_file_loaded(self):
        try:
            scripts.on_file_loaded()
        except Exception:
            bridge.log("Scripts: " + __import__("traceback").format_exc(), "ERROR")
        self._update_title()
        self._sync_shading()
        for v in self.viewports.visible_views():
            v.frame_all()
        p = shell_app.prefs()
        if (p is None or p.hide_blender) and not self.blender_visible_act.isChecked():
            bridge.later(lambda: shell_app.set_blender_visible(False), 0.3)

    def _update_title(self):
        path = bpy.data.filepath
        name = os.path.basename(path) if path else "(unsaved)"
        dirty = "*" if bpy.data.is_dirty else ""
        self.setWindowTitle(f"Qt Shell · {name}{dirty}")

    def _update_status(self):
        try:
            ctx = bpy.context
            sel = len(ctx.selected_objects)
            total = len(ctx.view_layer.objects)
            self.status_right.setText(f"Objects {sel}/{total}  |  Blender {bpy.app.version_string}  |  "
                                      f"Qt Shell {_QT_SHELL_VERSION}")
        except Exception:
            pass

    def closeEvent(self, ev):
        box = QtWidgets.QMessageBox(self)
        box.setWindowTitle("Close Qt Shell")
        box.setText("What do you want to do?")
        quit_b = box.addButton("Quit Blender", QtWidgets.QMessageBox.DestructiveRole)
        restart_b = box.addButton("Restart Blender", QtWidgets.QMessageBox.ActionRole)
        restart_b.setToolTip("Quit Blender and start it again (the current file is opened again when it is saved)")
        back_b = box.addButton("Return to the Blender UI", QtWidgets.QMessageBox.AcceptRole)
        box.addButton("Cancel", QtWidgets.QMessageBox.RejectRole)
        box.exec()
        clicked = box.clickedButton()
        if clicked is quit_b:
            if bpy.data.is_dirty and not self._confirm_discard():
                ev.ignore()
                return
            ev.ignore()
            shell_app.stop()

            def _quit():
                with bridge.blender_context():
                    bpy.ops.wm.quit_blender()
            bridge.later(_quit, 0.1)
            return
        if clicked is restart_b:
            ev.ignore()
            QtCore.QTimer.singleShot(0, self.restart_blender)
            return
        if clicked is back_b:
            ev.ignore()
            QtCore.QTimer.singleShot(0, shell_app.stop)
            return
        ev.ignore()

    def restart_blender(self, confirm=True):
        """Quits Blender and starts it again (with the current file when it is saved). Unsaved changes: asks
        Save / Discard / Cancel first. A small helper process waits until this Blender has exited (preferences
        and the Qt Shell layout are saved) and then starts the new one. Returns False when cancelled."""
        if confirm and bpy.data.is_dirty and not self._confirm_discard():
            return False
        args = [bpy.app.binary_path]
        if bpy.data.filepath and os.path.isfile(bpy.data.filepath):
            args.append(bpy.data.filepath)
        try:
            _spawn_restart_helper(os.getpid(), args)
        except Exception as ex:
            bridge.log(f"Restart Blender: {ex}", "ERROR")
            QtWidgets.QMessageBox.warning(self, "Restart Blender", f"Blender could not be restarted:\n{ex}")
            return False
        shell_app.stop()

        def _quit():
            with bridge.blender_context():
                bpy.ops.wm.quit_blender()
        bridge.later(_quit, 0.1)
        return True

    def shutdown(self):
        try:
            from . import sculptview              # Blender's embedded view closed while the Qt window still exists
            sculptview.stop()
            sculptview.unregister_handlers()
        except Exception:
            pass
        try:
            self.sequencer.shutdown()             # closes the embedded preview window
        except Exception:
            pass
        try:
            self.image_editor.shutdown()          # gives Blender's borrowed area its old type back
        except Exception:
            pass
        # A saved layout with a floating dock crashes Qt on Windows on the next start (access
        # violation in show(), even when the dock is docked again before that). Floating works at
        # run time, so floating docks are docked before the layout is saved.
        floating = {}
        for key, d in self.docks.items():
            try:
                if d.isFloating() and not d.isHidden():
                    g = d.geometry()
                    floating[key] = [g.x(), g.y(), g.width(), g.height()]
            except RuntimeError:
                pass
        try:
            if getattr(self, "workspaces", None) is not None:
                # the current workspace keeps the layout it was left with (docks are not re-floated here)
                self.workspaces.shutdown(floating)
        except Exception:
            pass
        try:
            import json
            self._settings.setValue("floating_docks", json.dumps(floating))
        except Exception:
            pass
        # Render View / Animation Player docks are never part of the saved layout (see dockable.py)
        for w in (self.render_window, getattr(self, "anim_player", None), getattr(self, "set_driven_key_win", None),
                  getattr(self, "track_editor_win", None)):
            try:
                if w is not None:
                    w.release_dock()
            except Exception:
                pass
        for d in list(self.docks.values()) + list(getattr(self, "api_docks", {}).values()):
            try:
                if d.isFloating():
                    d.setFloating(False)
            except RuntimeError:
                pass
        try:
            self._settings.setValue("geometry", self.saveGeometry())
            self._settings.setValue("state", self.saveState())
            self._settings.setValue("size_factor", self._size_factor)
        except Exception:
            pass
        try:
            self._settings.setValue("viewport_layout", self.viewports.mode)
        except Exception:
            pass
        self.viewports.shutdown()
        self.timeline.stop()
        try:
            self.text_editor.shutdown()   # keep the last typed text in bpy.data.texts
        except Exception:
            pass
        self.render_window.close()
        if getattr(self, "anim_player", None) is not None:
            self.anim_player.close()


QT_SHELL_REPO = "https://github.com/xmoner/blender-qt-shell"
# Help menu: (label, url, tooltip)
QT_SHELL_LINKS = (
    ("Qt Shell Website", "https://xmoner.github.io/blender-qt-shell/", "The Qt Shell home page"),
    ("Qt Shell Python API", QT_SHELL_REPO + "/blob/main/docs/API.md",
     "The public Python API of Qt Shell (qt_shell.api) for scripts and other add-ons"),
    ("Qt Shell Releases (GitHub)", QT_SHELL_REPO + "/releases", "All Qt Shell versions with their release notes"),
    ("Report a Qt Shell Bug…", QT_SHELL_REPO + "/issues/new",
     "Open a new issue on GitHub – please add the version from the status bar and <temp>/qtshell.log"),
    ("Qt Shell on GitHub", QT_SHELL_REPO, "The Qt Shell source code repository"),
)


def _alive(obj):
    try:
        import shiboken6
        return shiboken6.isValid(obj)
    except Exception:
        return True


def _km_text(aid):
    from . import keymap
    try:
        return keymap.text(aid, sep=", ")
    except Exception:
        return ""


def open_url(url):
    """Opens a web page in the default browser."""
    if not QtGui.QDesktopServices.openUrl(QtCore.QUrl(url)):
        import webbrowser
        webbrowser.open(url)


_RESTART_HELPER = r"""
import os, subprocess, sys, time
pid = int(sys.argv[1])
args = sys.argv[2:]


def alive(p):
    if os.name == "nt":
        import ctypes
        k = ctypes.windll.kernel32
        k.OpenProcess.restype = ctypes.c_void_p
        h = k.OpenProcess(0x00100000, False, p)          # SYNCHRONIZE
        if not h:
            return False
        r = k.WaitForSingleObject(ctypes.c_void_p(h), 0)
        k.CloseHandle(ctypes.c_void_p(h))
        return r == 0x102                                 # WAIT_TIMEOUT: still running
    try:
        os.kill(p, 0)
        return True
    except OSError:
        return False


end = time.time() + 120
while alive(pid) and time.time() < end:
    time.sleep(0.25)
flags = 0x00000008 | 0x00000200 if os.name == "nt" else 0   # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
subprocess.Popen(args, close_fds=True, creationflags=flags, cwd=os.path.dirname(args[0]) or None)
"""


def _spawn_restart_helper(pid, args):
    """Starts a detached Python process (Blender's own Python) that waits for process pid to exit and then
    runs args (the Blender executable [+ the .blend file])."""
    import subprocess
    import sys
    py = sys.executable
    if not py or not os.path.isfile(py) or "blender" in os.path.basename(py).lower():
        raise RuntimeError(f"Blender's Python executable was not found ({py!r})")
    flags = 0
    if os.name == "nt":
        flags = 0x00000008 | 0x00000200 | 0x08000000      # DETACHED_PROCESS | NEW_PROCESS_GROUP | NO_WINDOW
    subprocess.Popen([py, "-I", "-c", _RESTART_HELPER, str(pid)] + list(args), close_fds=True,
                     creationflags=flags, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL)

