"""Dope Sheet – the keys of every animated channel over time, the best of Blender's and Maya's Dope Sheet.

Left: the channels – a Summary row on top (Maya's Dope Sheet Summary / Blender's Summary), one row per animated
object (its object data, shape keys and materials included), groups (Object Transforms, one per bone of a rig,
Data, Shape Keys, Material …) and the F-curves; ▸ / ▾ expands, the check box mutes a channel, the padlock locks
it (locked keys don't move). Right: the keys as diamonds coloured by key type (Keyframe, Breakdown, Moving Hold,
Extreme, Jitter, Generated – like Blender), a bar between two keys with the same value (a hold), the playback
range, markers and the current frame. A diamond in a Summary / object / group row stands for all the keys at
that frame below it.

Mouse (Maya navigation, Blender selection):
  LMB on a key                 select (Shift toggles, Ctrl deselects) and drag the selected keys in time
  Alt+LMB on a key             select the whole column (every key at that frame)
  LMB drag on empty space      box select (Shift adds, Ctrl removes)
  MMB drag                     move the selected keys (on empty space without a selection: pan)
  Alt+MMB drag                 pan            Alt+RMB drag / wheel   zoom the time
  Shift+wheel                  scroll the rows             LMB in the frame ruler   change the current frame
  RMB                          menu (keys, interpolation, key type, snap, view)
Keys (Edit → Keyboard Shortcuts → Dope Sheet): F frame selected · A / Home frame all · S / I insert keys ·
Del delete · Ctrl+C / Ctrl+V copy / paste at the current frame · Shift+D duplicate · G grab · Alt+S scale around
the current frame · Ctrl+M mirror · T interpolation · R key type · , / . previous / next key ·
Ctrl+A / Alt+A / Ctrl+I select all / none / invert.

Selection is Blender's own key selection (select_control_point), so the Graph editor shows the same keys selected.
"""
import math
import traceback

import bpy
from PySide6 import QtCore, QtGui, QtWidgets

from . import bridge, theme, pytips, keymap, keying
from .graph_editor import fcurves_of, channel_name, channel_color, nice_step, fmt, PATH_NAMES

ROW = 20            # unscaled px – one channel row
RULER = 22          # unscaled px – frame numbers at the top (also the channel list's header)
MARKERS = 16        # unscaled px – marker strip at the bottom
PICK = 7            # unscaled px – how close a click must be to a key
EPS = 1e-3

PY = "import qt_shell\nds = qt_shell.api.dope_sheet()\n"

KEY_TYPES = [("KEYFRAME", "Keyframe"), ("BREAKDOWN", "Breakdown"), ("MOVING_HOLD", "Moving Hold"),
             ("EXTREME", "Extreme"), ("JITTER", "Jitter"), ("GENERATED", "Generated")]
# key type → (unselected, selected, size) – Blender's theme colours
TYPE_LOOK = {
    "KEYFRAME": ("#e8e8e8", "#ffbe33", 1.0),
    "BREAKDOWN": ("#54bfed", "#b3dbe8", 0.8),
    "MOVING_HOLD": ("#5c5656", "#ffaf23", 0.75),
    "EXTREME": ("#e8b3cc", "#f28080", 1.2),
    "JITTER": ("#61c042", "#b3e8a3", 0.75),
    "GENERATED": ("#585858", "#a28962", 0.8),
}
INTERPOLATIONS = [("CONSTANT", "Constant"), ("LINEAR", "Linear"), ("BEZIER", "Bezier")]
ROW_BG = {"summary": "#3b3428", "owner": "#2f3a4a", "group": "#333d30", "channel": "#2b2b2b"}

_clipboard = None          # copied keys: {"base": frame, "chans": [...]}


def _set_x(kp, nx, x, hlx, hrx, scale=1.0):
    """Moves a key to frame nx; its handles keep their (scaled) time offsets. Whole vectors are written –
    the value (y) of the key and the handles stays."""
    kp.co = (nx, kp.co[1])
    kp.handle_left = (nx + (hlx - x) * scale, kp.handle_left[1])
    kp.handle_right = (nx + (hrx - x) * scale, kp.handle_right[1])


def _hub():
    try:
        from . import app
        return app.hub()
    except Exception:
        return None


# ---------------------------------------------------------------- data
class Chan:
    """One F-curve: its owner object, the animated ID, the curve and a copy of its keys (painting reads only
    the copy – an F-curve can be freed by an undo or a delete elsewhere before the next refresh)."""

    def __init__(self, ob, idb, fc, group, n):
        self.ob = ob
        self.idb = idb
        self.fc = fc
        self.group = group
        self.key = (type(idb).__name__, idb.name, fc.data_path, fc.array_index)
        label = channel_name(fc)
        bone, _p = keying.bone_of_path(fc.data_path)
        if bone and label.startswith(bone + ": "):
            label = label[len(bone) + 2:]
        self.label = label
        self.color = channel_color(fc, n)
        self.frames, self.sel, self.types, self.holds = [], [], [], []
        self.mute = self.lock = False

    def read(self):
        fc = self.fc
        kps = fc.keyframe_points
        n = len(kps)
        co = [0.0] * (2 * n)
        hl = [0.0] * (2 * n)
        hr = [0.0] * (2 * n)
        sel = [False] * n
        if n:
            kps.foreach_get("co", co)
            kps.foreach_get("handle_left", hl)
            kps.foreach_get("handle_right", hr)
            kps.foreach_get("select_control_point", sel)
        self.frames = co[0::2]
        vals = co[1::2]
        self.sel = [bool(s) for s in sel]
        self.types = [kp.type for kp in kps]
        interp = [kp.interpolation for kp in kps]
        self.mute, self.lock = bool(fc.mute), bool(fc.lock)
        # holds: neighbouring keys with the same value and a flat segment between them (Blender's hold bars)
        holds = []
        order = sorted(range(n), key=lambda i: self.frames[i])
        for a, b in zip(order, order[1:]):
            va, vb = vals[a], vals[b]
            tol = 1e-5 * max(1.0, abs(va))
            if abs(va - vb) > tol:
                continue
            if interp[a] == "BEZIER" and (abs(hr[2 * a + 1] - va) > tol or abs(hl[2 * b + 1] - vb) > tol):
                continue
            holds.append((self.frames[a], self.frames[b], self.sel[a] and self.sel[b]))
        self.holds = holds

    def keys_at(self, frame):
        return [i for i, f in enumerate(self.frames) if abs(f - frame) < EPS]


class Row:
    """One line of the Dope Sheet: summary / owner (object) / group / channel."""

    def __init__(self, kind, key, label, depth, chans, color=None):
        self.kind = kind
        self.key = key
        self.label = label
        self.depth = depth
        self.chans = chans
        self.color = color
        self.keys = []          # [(frame, selected, type)] – one per frame
        self.holds = []         # [(f0, f1, selected)]
        self.has_children = kind != "channel"

    def aggregate(self):
        by = {}
        for c in self.chans:
            for f, s, t in zip(c.frames, c.sel, c.types):
                k = round(f, 3)
                cur = by.get(k)
                if cur is None:
                    by[k] = [f, s, t]
                else:
                    cur[1] = cur[1] or s
                    if cur[2] != t:
                        cur[2] = "KEYFRAME"
        self.keys = sorted((tuple(v) for v in by.values()), key=lambda v: v[0])
        if not self.chans:
            self.holds = []
        elif len(self.chans) == 1:
            self.holds = list(self.chans[0].holds)
        else:
            # a hold of an aggregate row: every channel holds between the same two frames
            common = None
            sel = {}
            for c in self.chans:
                pairs = set()
                for f0, f1, s in c.holds:
                    p = (round(f0, 3), round(f1, 3))
                    pairs.add(p)
                    sel[p] = sel.get(p, True) and s
                common = pairs if common is None else common & pairs
            self.holds = [(p[0], p[1], sel.get(p, False)) for p in sorted(common or ())]

    @property
    def mute(self):
        return bool(self.chans) and all(c.mute for c in self.chans)

    @property
    def lock(self):
        return bool(self.chans) and all(c.lock for c in self.chans)


def _group_of(fc):
    bone, path = keying.bone_of_path(fc.data_path)
    if bone:
        return bone
    g = getattr(fc, "group", None)
    if g is not None and g.name:
        return g.name
    return "Object Transforms" if path in PATH_NAMES else "Properties"


def animated_ids(ob):
    """[(ID, group label or None)] – the object itself, its data, shape keys and materials (+ node trees)."""
    out = [(ob, None)]
    seen = {ob.as_pointer()}

    def add(idb, label):
        if idb is None or idb.as_pointer() in seen:
            return
        ad = getattr(idb, "animation_data", None)
        if ad is None or ad.action is None:
            return
        seen.add(idb.as_pointer())
        out.append((idb, label))

    data = getattr(ob, "data", None)
    if data is not None:
        add(data, f"Data: {data.name}")
        sk = getattr(data, "shape_keys", None)
        add(sk, "Shape Keys")
    for slot in getattr(ob, "material_slots", ()):
        m = slot.material
        if m is not None:
            add(m, f"Material: {m.name}")
            add(getattr(m, "node_tree", None), f"Material: {m.name}")
    return out


# ---------------------------------------------------------------- the editor
class DopeSheet(QtWidgets.QWidget):
    """The dock: tool row, channel list | keys."""

    def __init__(self, hub, parent=None):
        super().__init__(parent)
        self.hub = hub
        self.chans = []
        self.rows = []
        self.owner_count = 0
        self.only_selected = True
        self.text_filter = ""
        self.snap = True
        self.expanded = {}
        self.channel_sel = set()        # row keys selected in the channel list
        self._owners = []
        self.scroll = 0
        self._dirty = True
        self._sig = None
        self.setStyleSheet(theme.hover_qss() + theme.field_hover_qss())
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(self._build_bar())

        split = QtWidgets.QSplitter(QtCore.Qt.Horizontal, self)
        self.channels = ChannelList(self, split)
        right = QtWidgets.QWidget(split)
        rl = QtWidgets.QHBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(0)
        self.view = KeyView(self, right)
        self.vbar = QtWidgets.QScrollBar(QtCore.Qt.Vertical, right)
        self.vbar.valueChanged.connect(self._scrolled)
        rl.addWidget(self.view, 1)
        rl.addWidget(self.vbar)
        split.addWidget(self.channels)
        split.addWidget(right)
        split.setStretchFactor(1, 1)
        split.setSizes([theme.px(230), theme.px(700)])
        lay.addWidget(split, 1)

        hub.frame_changed.connect(lambda _f: self.view.update())
        if hasattr(hub, "play_frame"):
            hub.play_frame.connect(lambda _f: self.view.isVisible() and self.view.update())
        hub.selection_changed.connect(self._changed)
        hub.data_changed.connect(self._changed)
        hub.mode_changed.connect(lambda _m: self._changed())
        hub.file_loaded.connect(self._reloaded)
        if hasattr(hub, "undo_done"):
            hub.undo_done.connect(self._reloaded)

    # --- tool row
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
            if "{" in tip:
                keymap.tip(b, tip)
            else:
                b.setToolTip(tip)
            pytips.tag(b, py)
            b.clicked.connect(fn)
            row.addWidget(b)
            return b

        def menu_btn(text, tip, items, py):
            b = QtWidgets.QToolButton(bar)
            b.setText(text)
            b.setPopupMode(QtWidgets.QToolButton.InstantPopup)
            if "{" in tip:
                keymap.tip(b, tip)
            else:
                b.setToolTip(tip)
            m = QtWidgets.QMenu(b)
            for label, fn, ipy in items:
                a = m.addAction(label, fn)
                pytips.tag(a, ipy)
            b.setMenu(m)
            pytips.tag(b, py)
            row.addWidget(b)
            return b

        def sep():
            f = QtWidgets.QFrame(bar)
            f.setFrameShape(QtWidgets.QFrame.VLine)
            f.setStyleSheet("color: #454545;")
            row.addWidget(f)

        self.only_btn = btn("◉ Only Selected", "Show only the selected objects – in Pose Mode only the selected "
                            "bones (Blender's Only Show Selected). Off: every animated object of the scene.",
                            lambda on: self.set_only_selected(on), PY + "ds.set_only_selected(True)", True)
        self.only_btn.setChecked(True)
        self.filter_edit = QtWidgets.QLineEdit(bar)
        self.filter_edit.setPlaceholderText("Filter channels…")
        self.filter_edit.setClearButtonEnabled(True)
        self.filter_edit.setFixedWidth(theme.px(140))
        self.filter_edit.setToolTip("Show only the channels whose name (or group / bone) contains this text")
        self.filter_edit.textChanged.connect(self.set_filter)
        pytips.tag(self.filter_edit, PY + "ds.set_filter('Location')")
        row.addWidget(self.filter_edit)
        sep()
        btn("⤢ All", "Frame all keys ({dope.frame_all})", lambda: self.frame_all(), PY + "ds.frame_all()")
        btn("⤢ Sel", "Frame the selected keys ({dope.frame_selected})", lambda: self.frame_selected(),
            PY + "ds.frame_selected()")
        sep()
        btn("+◆", "Insert keys at the current frame – on the channels selected in the list, else on every "
            "channel shown ({dope.insert_keys})", lambda: self.insert_keys(), PY + "ds.insert_keys()")
        btn("−◆", "Delete the selected keys ({dope.delete_keys})", lambda: self.delete_keys(), PY + "ds.delete_keys()")
        btn("Copy", "Copy the selected keys ({dope.copy})", lambda: self.copy_keys(), PY + "ds.copy_keys()")
        btn("Paste", "Paste the copied keys at the current frame ({dope.paste})", lambda: self.paste_keys(),
            PY + "ds.paste_keys()")
        btn("Duplicate", "Duplicate the selected keys and move them with the mouse ({dope.duplicate})",
            lambda: self.duplicate_keys(), PY + "ds.duplicate_keys(offset=10)")
        sep()
        menu_btn("Interpolation", "Interpolation of the selected keys ({dope.interpolation})",
                 [(label, (lambda _c=False, m=mode: self.set_interpolation(m)),
                   PY + f"ds.set_interpolation('{mode}')") for mode, label in INTERPOLATIONS],
                 PY + "ds.set_interpolation('LINEAR')   # CONSTANT, LINEAR, BEZIER")
        menu_btn("Key Type", "Key type of the selected keys – Keyframe, Breakdown, Moving Hold, Extreme, Jitter, "
                 "Generated ({dope.key_type})",
                 [(label, (lambda _c=False, t=kt: self.set_key_type(t)), PY + f"ds.set_key_type('{kt}')")
                  for kt, label in KEY_TYPES],
                 PY + "ds.set_key_type('BREAKDOWN')   # KEYFRAME, BREAKDOWN, MOVING_HOLD, EXTREME, JITTER, GENERATED")
        menu_btn("Snap", "Snap the selected keys",
                 [("Nearest Frame", lambda: self.snap_keys("NEAREST"), PY + "ds.snap_keys('NEAREST')"),
                  ("Current Frame", lambda: self.snap_keys("CURRENT"), PY + "ds.snap_keys('CURRENT')")],
                 PY + "ds.snap_keys('NEAREST')   # NEAREST, CURRENT")
        btn("Mirror", "Mirror the selected keys over the current frame ({dope.mirror})", lambda: self.mirror_keys(),
            PY + "ds.mirror_keys()")
        btn("Scale", "Scale the selected keys in time around the current frame – move the mouse, click to finish "
            "({dope.scale})", lambda: self.view.start_modal("scale"), PY + "ds.scale_keys(2.0)")
        self.snap_btn = btn("⌗", "Snap key times to whole frames while moving", lambda on: self.set_snap(on),
                            PY + "ds.set_snap(True)", True)
        self.snap_btn.setChecked(True)
        sep()
        btn("◀◆", "Jump to the previous key ({dope.prev_key})", lambda: self.jump_key(-1), PY + "ds.jump_key(-1)")
        btn("◆▶", "Jump to the next key ({dope.next_key})", lambda: self.jump_key(1), PY + "ds.jump_key(1)")
        sep()
        self.info = QtWidgets.QLabel("", bar)
        self.info.setStyleSheet("color: #9a9a9a;")
        row.addWidget(self.info)
        row.addStretch(1)
        return hscroll.wrap(bar, self)

    # --- data
    def _changed(self):
        self._dirty = True
        if self.isVisible():
            QtCore.QTimer.singleShot(0, self, self._refresh_if_dirty)

    def _reloaded(self):
        """Undo / redo / file load: every kept F-curve is invalid – drop a running move, read everything again."""
        self.view.abort()
        self.refresh(force=True)

    def _refresh_if_dirty(self):
        if self._dirty:
            self.refresh()

    def showEvent(self, ev):
        super().showEvent(ev)
        QtCore.QTimer.singleShot(0, self, lambda: self.refresh(force=True))

    def _objects(self):
        ctx = bpy.context
        if self.only_selected:
            try:
                obs = list(ctx.selected_objects)
                act = ctx.view_layer.objects.active
                if act is not None and act not in obs:
                    obs.insert(0, act)
            except Exception:
                obs = []
            return obs
        try:
            return list(ctx.view_layer.objects)
        except Exception:
            return []

    def _collect(self):
        """[(owner key, label, [(group label, [Chan])])] and the flat channel list."""
        flt = self.text_filter.lower().strip()
        owners = []
        chans = []
        n = 0

        def take(ob, idb, glabel, groups, names):
            nonlocal n
            for fc in fcurves_of(idb):
                if ob is not None and idb is ob and names is not None and not keying.fcurve_visible(ob, fc, names):
                    continue
                g = glabel or _group_of(fc)
                c = Chan(ob, idb, fc, g, n)
                n += 1
                if flt and flt not in c.label.lower() and flt not in g.lower() and flt not in fc.data_path.lower():
                    continue
                c.read()
                groups.setdefault(g, []).append(c)
                chans.append(c)

        for ob in self._objects():
            groups = {}
            names = None
            if self.only_selected and ob.type == "ARMATURE" and ob.mode == "POSE":
                names = keying.selected_bone_names(ob)
            for idb, glabel in animated_ids(ob):
                take(ob, idb, glabel, groups, names)
            if groups:
                owners.append((("owner", ob.name), ob.name, list(groups.items())))
        # scene and world animation (always shown, like Blender)
        sc = bpy.context.scene
        groups = {}
        for idb, glabel in ((sc, None), (sc.world, "World"),
                            (getattr(sc.world, "node_tree", None) if sc.world else None, "World")):
            if idb is not None and getattr(idb, "animation_data", None) is not None:
                take(None, idb, glabel, groups, None)
        if groups:
            owners.append((("owner", "\0scene"), f"Scene: {sc.name}", list(groups.items())))
        return owners, chans

    def refresh(self, force=False):
        """Reads the channels and keys again."""
        self._dirty = False
        try:
            owners, chans = self._collect()
        except Exception:
            bridge.log("Dope Sheet:\n" + traceback.format_exc(), "ERROR")
            owners, chans = [], []
        self.chans = chans
        self.owner_count = len(owners)
        self._owners = owners
        self._build_rows()
        sig = tuple(c.key for c in chans)
        if force or sig != self._sig:
            self.view.frame_pending = self.view.frame_pending or self._sig is None
        self._sig = sig
        n = sum(len(c.frames) for c in chans)
        s = sum(sum(c.sel) for c in chans)
        self.info.setText(f"{len(chans)} channels · {n} keys" + (f" · {s} selected" if s else ""))
        self._update_scroll()
        self.channels.update()
        self.view.update()

    def _expanded(self, key, default=True):
        return self.expanded.get(key, default)

    def _build_rows(self):
        rows = []
        summary = Row("summary", ("summary",), "Summary", 0, list(self.chans))
        rows.append(summary)
        if self._expanded(summary.key):
            for okey, label, groups in self._owners:
                ochans = [c for _g, cs in groups for c in cs]
                orow = Row("owner", okey, label, 1, ochans)
                rows.append(orow)
                if not self._expanded(okey):
                    continue
                many = len(groups) > 6
                for g, cs in groups:
                    gkey = ("group", okey[1], g)
                    grow = Row("group", gkey, g, 2, cs)
                    rows.append(grow)
                    if not self._expanded(gkey, not many):
                        continue
                    for c in cs:
                        rows.append(Row("channel", ("channel",) + c.key, c.label, 3, [c], c.color))
        for r in rows:
            r.aggregate()
        self.rows = rows

    def reread(self):
        """Keys changed (selection / times) – read them again without rebuilding the channels."""
        try:
            for c in self.chans:
                c.read()
        except Exception:                       # a curve was freed – rebuild everything
            self.refresh()
            return
        for r in self.rows:
            r.aggregate()
        s = sum(sum(c.sel) for c in self.chans)
        n = sum(len(c.frames) for c in self.chans)
        self.info.setText(f"{len(self.chans)} channels · {n} keys" + (f" · {s} selected" if s else ""))
        self.channels.update()
        self.view.update()

    # --- rows / scrolling
    def row_h(self):
        return theme.px(ROW)

    def top(self):
        return theme.px(RULER)

    def row_at(self, y):
        if y < self.top():
            return None
        i = int((y - self.top() + self.scroll) // self.row_h())
        return self.rows[i] if 0 <= i < len(self.rows) else None

    def row_y(self, i):
        return self.top() + i * self.row_h() - self.scroll

    def _update_scroll(self):
        visible = max(0, self.view.height() - self.top() - theme.px(MARKERS))
        total = len(self.rows) * self.row_h()
        mx = max(0, total - visible)
        self.vbar.blockSignals(True)
        self.vbar.setRange(0, mx)
        self.vbar.setPageStep(max(1, visible))
        self.vbar.setSingleStep(self.row_h())
        self.scroll = min(self.scroll, mx)
        self.vbar.setValue(self.scroll)
        self.vbar.blockSignals(False)
        self.vbar.setVisible(mx > 0)

    def _scrolled(self, v):
        self.scroll = v
        self.channels.update()
        self.view.update()

    def scroll_by(self, dy):
        self.vbar.setValue(max(0, min(self.vbar.maximum(), self.scroll + int(dy))))

    def toggle_expand(self, row, all_below=False):
        default = not (row.kind == "group" and self._group_many(row))
        on = not self._expanded(row.key, default)
        self.expanded[row.key] = on
        if all_below and row.kind == "owner":
            for okey, _l, groups in self._owners:
                if okey == row.key:
                    for g, _cs in groups:
                        self.expanded[("group", okey[1], g)] = on
        self._build_rows()
        self._update_scroll()
        self.channels.update()
        self.view.update()

    def _group_many(self, row):
        for okey, _l, groups in self._owners:
            if okey[1] == row.key[1]:
                return len(groups) > 6
        return False

    def expand_all(self, on=True):
        """Expands (True) or collapses (False) every object and group row."""
        for okey, _l, groups in self._owners:
            self.expanded[okey] = on
            for g, _cs in groups:
                self.expanded[("group", okey[1], g)] = on
        self.expanded[("summary",)] = True
        self._build_rows()
        self._update_scroll()
        self.channels.update()
        self.view.update()

    # --- key helpers
    def _editable(self, chans=None):
        return [c for c in (self.chans if chans is None else chans) if not c.lock]

    def selected_keys(self):
        """[(chan, key index)] of the selected keys (locked channels included)."""
        return [(c, i) for c in self.chans for i, s in enumerate(c.sel) if s]

    @staticmethod
    def _set_sel(c, i, on):
        kp = c.fc.keyframe_points[i]
        kp.select_control_point = on
        kp.select_left_handle = on
        kp.select_right_handle = on

    def deselect_all(self, reread=True):
        for c in self.chans:
            for i, s in enumerate(c.sel):
                if s:
                    self._set_sel(c, i, False)
        if reread:
            self.reread()

    def select_row_keys(self, row, frame, mode="set"):
        """Selects the keys a diamond of row stands for. mode: set / add / toggle / sub."""
        items = [(c, i) for c in row.chans for i in c.keys_at(frame)]
        if mode == "set":
            self.deselect_all(reread=False)
        on = True
        if mode == "toggle":
            on = not all(c.sel[i] for c, i in items)
        elif mode == "sub":
            on = False
        for c, i in items:
            self._set_sel(c, i, on)
        self.reread()

    def select_column(self, frame, extend=False):
        """Selects every key at that frame (Blender's column select)."""
        if not extend:
            self.deselect_all(reread=False)
        for c in self.chans:
            for i in c.keys_at(frame):
                self._set_sel(c, i, True)
        self.reread()

    def select_all(self, action="SELECT"):
        """SELECT, DESELECT or INVERT every key shown."""
        for c in self.chans:
            for i, s in enumerate(c.sel):
                on = True if action == "SELECT" else (False if action == "DESELECT" else not s)
                if on != s:
                    self._set_sel(c, i, on)
        self.reread()

    def select_channel_keys(self, row, extend=False):
        """Selects all keys of a row (double click on a channel name)."""
        if not extend:
            self.deselect_all(reread=False)
        for c in row.chans:
            for i in range(len(c.frames)):
                self._set_sel(c, i, True)
        self.reread()

    def _reevaluate(self):
        sc = bpy.context.scene
        try:
            sc.frame_set(sc.frame_current)
        except Exception:
            pass

    def _sync_graph(self):
        """Removed / added F-curves reallocate the curve lists – the Graph editor must read its curves again."""
        try:
            w = self.window()
            ge = getattr(w, "graph_editor", None)
            if ge is not None:
                ge.recollect()
                ge.refresh(force=True)
        except Exception:
            pass

    def finish_edit(self, message, fcs=None, structural=False):
        """Sorts the touched curves, removes keys that ended on the same frame (the moved one stays),
        re-evaluates the scene and pushes an undo step."""
        fcs = list(fcs) if fcs is not None else [c.fc for c in self.chans]
        for fc in fcs:
            try:
                fc.update()
                kps = fc.keyframe_points
                drop = []
                prev = None
                for i, kp in enumerate(kps):
                    if prev is not None and abs(kp.co[0] - kps[prev].co[0]) < EPS:
                        # keep the selected (moved) one
                        if kp.select_control_point and not kps[prev].select_control_point:
                            drop.append(prev)
                            prev = i
                        else:
                            drop.append(i)
                        continue
                    prev = i
                for i in sorted(set(drop), reverse=True):
                    kps.remove(kps[i], fast=True)
                if drop:
                    fc.update()
            except Exception:
                pass
        for ob in {c.idb for c in self.chans}:
            try:
                ob.update_tag()
            except Exception:
                pass
        self._reevaluate()
        bridge.undo_push(message)
        if structural:
            self.refresh(force=True)
            self._sync_graph()
        else:
            self.reread()
        try:
            w = self.window()
            ge = getattr(w, "graph_editor", None)
            if ge is not None:
                ge.view.update()
            tl = getattr(w, "timeline", None)
            if tl is not None:
                tl.update()
        except Exception:
            pass

    # --- operations (also the scripting API: qt_shell.api.dope_sheet())
    def set_only_selected(self, on=True):
        """Only the selected objects / bones (True) or every animated object of the scene (False)."""
        self.only_selected = bool(on)
        if self.only_btn.isChecked() != self.only_selected:
            self.only_btn.setChecked(self.only_selected)
        self.refresh(force=True)

    def set_filter(self, text=""):
        """Shows only the channels whose name, group / bone or data path contains text."""
        self.text_filter = text or ""
        if self.filter_edit.text() != self.text_filter:
            self.filter_edit.setText(self.text_filter)
        self.refresh(force=True)

    def set_snap(self, on=True):
        """Snap key times to whole frames while moving / scaling keys."""
        self.snap = bool(on)
        if self.snap_btn.isChecked() != self.snap:
            self.snap_btn.setChecked(self.snap)

    def frame_all(self):
        self.view.frame(False)

    def frame_selected(self):
        self.view.frame(True)

    def _target_chans(self):
        rows = [r for r in self.rows if r.key in self.channel_sel]
        if rows:
            seen, out = set(), []
            for r in rows:
                for c in r.chans:
                    if id(c) not in seen:
                        seen.add(id(c))
                        out.append(c)
            return out
        return list(self.chans)

    def insert_keys(self):
        """Keys the channels selected in the list (else every channel shown) at the current frame with their
        current values; with no channel shown, keys the selection like I in the 3D view."""
        self.refresh()
        f = bpy.context.scene.frame_current
        chans = self._editable(self._target_chans())
        if not chans:
            keying.insert()
            self.finish_edit("Insert Keyframe", fcs=[], structural=True)
            return
        for c in chans:
            try:
                c.fc.keyframe_points.insert(f, keying.current_value(c.idb, c.fc))
            except Exception as ex:
                bridge.log(f"Dope Sheet insert key: {ex}", "WARNING")
        self.finish_edit("Insert Keyframe", fcs=[c.fc for c in chans])

    def delete_keys(self):
        """Deletes the selected keys; curves left without keys are removed, like in Blender."""
        self.refresh()
        removed = False
        touched = []
        for c in self._editable():
            idx = [i for i, s in enumerate(c.sel) if s]
            if not idx:
                continue
            kps = c.fc.keyframe_points
            for i in sorted(idx, reverse=True):
                kps.remove(kps[i], fast=True)
            try:
                c.fc.update()
            except Exception:
                pass
            if len(kps) == 0:
                removed = True
                self._remove_fcurve(c)
            else:
                touched.append(c.fc)
        if removed:
            # the freed curves reallocate the channel bag: every kept F-curve may now be invalid
            self.chans = []
            self.refresh(force=True)
            self._sync_graph()
            self._reevaluate()
            bridge.undo_push("Delete Keyframes")
            return
        self.finish_edit("Delete Keyframes", fcs=touched)

    @staticmethod
    def _remove_fcurve(c):
        ad = c.idb.animation_data
        try:
            from bpy_extras import anim_utils
            cb = anim_utils.action_get_channelbag_for_slot(ad.action, ad.action_slot)
            cb.fcurves.remove(c.fc)
        except Exception:
            try:
                ad.action.fcurves.remove(c.fc)
            except Exception:
                pass

    def copy_keys(self):
        """Copies the selected keys (Paste puts them at the current frame)."""
        global _clipboard
        self.refresh()
        out = []
        base = None
        for c in self.chans:
            idx = [i for i, s in enumerate(c.sel) if s]
            if not idx:
                continue
            keys = []
            for i in idx:
                kp = c.fc.keyframe_points[i]
                x, y = kp.co
                keys.append(dict(f=x, v=y, interp=kp.interpolation, type=kp.type, easing=kp.easing,
                                 hlt=kp.handle_left_type, hrt=kp.handle_right_type,
                                 hl=(kp.handle_left[0] - x, kp.handle_left[1] - y),
                                 hr=(kp.handle_right[0] - x, kp.handle_right[1] - y)))
                base = x if base is None else min(base, x)
            out.append(dict(key=c.key, path=c.fc.data_path, index=c.fc.array_index, group=c.group,
                            idtype=type(c.idb).__name__, keys=keys))
        if out:
            _clipboard = {"base": base, "chans": out}
            bridge.log(f"Dope Sheet: copied {sum(len(o['keys']) for o in out)} key(s)", "INFO")
        return len(out)

    def paste_keys(self, offset=None):
        """Pastes the copied keys at the current frame (offset: frames to add to the copied times instead).
        Keys go to the same channel, else to channels with the same property on the shown objects / bones,
        else to the active object."""
        if not _clipboard:
            return 0
        self.refresh()
        cur = bpy.context.scene.frame_current
        d = (cur - _clipboard["base"]) if offset is None else float(offset)
        self.deselect_all(reread=False)
        touched = []
        created = False
        n = 0
        for entry in _clipboard["chans"]:
            targets = [c for c in self.chans if c.key == entry["key"]]
            if not targets:
                targets = [c for c in self.chans
                           if c.fc.data_path == entry["path"] and c.fc.array_index == entry["index"]]
            fcs = [c.fc for c in targets if not c.lock]
            if not targets:
                fc = self._new_fcurve(entry)
                if fc is not None:
                    fcs = [fc]
                    created = True
            for fc in fcs:
                for k in entry["keys"]:
                    f = k["f"] + d
                    kp = fc.keyframe_points.insert(f, k["v"])
                    kp.interpolation = k["interp"]
                    kp.type = k["type"]
                    kp.easing = k["easing"]
                    kp.handle_left_type = k["hlt"]
                    kp.handle_right_type = k["hrt"]
                    kp.handle_left = (f + k["hl"][0], k["v"] + k["hl"][1])
                    kp.handle_right = (f + k["hr"][0], k["v"] + k["hr"][1])
                    kp.select_control_point = kp.select_left_handle = kp.select_right_handle = True
                    n += 1
                touched.append(fc)
        if created:
            self.chans = []
        self.finish_edit("Paste Keyframes", fcs=touched, structural=True)
        return n

    def _new_fcurve(self, entry):
        """A curve for pasted keys on the active object (Blender pastes into the active object too)."""
        ob = bpy.context.view_layer.objects.active
        if ob is None or entry["idtype"] != "Object":
            return None
        try:
            ob.path_resolve(entry["path"])
            group = entry["group"] if entry["group"] not in ("Properties",) else None
            if group:
                ob.keyframe_insert(entry["path"], index=entry["index"], frame=bpy.context.scene.frame_current,
                                   group=group)
            else:
                ob.keyframe_insert(entry["path"], index=entry["index"], frame=bpy.context.scene.frame_current)
            for fc in fcurves_of(ob):
                if fc.data_path == entry["path"] and fc.array_index == entry["index"]:
                    # the helper key of keyframe_insert goes away – the pasted keys replace it
                    kps = fc.keyframe_points
                    if len(kps) == 1:
                        kps.remove(kps[0])
                    return fc
        except Exception as ex:
            bridge.log(f"Dope Sheet paste: {ex}", "WARNING")
        return None

    def duplicate_keys(self, offset=None):
        """Duplicates the selected keys; without offset they follow the mouse until a click (like Shift+D),
        with offset (frames) they are moved by it at once."""
        self.refresh()
        new = []
        for c in self._editable():
            idx = [i for i, s in enumerate(c.sel) if s]
            if not idx:
                continue
            kps = c.fc.keyframe_points
            base = len(kps)
            src = []
            for i in idx:
                kp = kps[i]
                src.append((tuple(kp.co), tuple(kp.handle_left), tuple(kp.handle_right), kp.handle_left_type,
                            kp.handle_right_type, kp.interpolation, kp.type, kp.easing))
                kp.select_control_point = kp.select_left_handle = kp.select_right_handle = False
            kps.add(len(src))
            for j, (co, hl, hr, hlt, hrt, interp, kt, easing) in enumerate(src):
                kp = kps[base + j]
                kp.handle_left_type, kp.handle_right_type = hlt, hrt
                kp.co = co
                kp.handle_left, kp.handle_right = hl, hr
                kp.interpolation, kp.type, kp.easing = interp, kt, easing
                kp.select_control_point = kp.select_left_handle = kp.select_right_handle = True
                new.append((c, base + j))
        if not new:
            return 0
        self.reread()
        if offset is not None:
            self.move_keys(float(offset), message="Duplicate Keyframes")
        else:
            self.view.start_modal("move", message="Duplicate Keyframes")
        return len(new)

    def _move_items(self):
        out = []
        for c in self._editable():
            kps = c.fc.keyframe_points
            for i, s in enumerate(c.sel):
                if s:
                    kp = kps[i]
                    out.append((c, i, kp.co[0], kp.handle_left[0], kp.handle_right[0]))
        return out

    @staticmethod
    def _apply_times(items, fn):
        """items: (chan, index, x, hl x, hr x); fn(x) → new x. Handles keep their offsets."""
        for c, i, x, hlx, hrx in items:
            _set_x(c.fc.keyframe_points[i], fn(x), x, hlx, hrx)

    def move_keys(self, frames, message="Move Keys"):
        """Moves the selected keys by frames (time only)."""
        items = self._move_items()
        if not items:
            return 0
        self._apply_times(items, lambda x: x + frames)
        self.finish_edit(message, fcs={c.fc for c, *_r in items})
        return len(items)

    def scale_keys(self, factor, pivot=None):
        """Scales the selected keys in time around pivot (default: the current frame)."""
        items = self._move_items()
        if not items:
            return 0
        p = bpy.context.scene.frame_current if pivot is None else pivot

        def fn(x):
            nx = p + (x - p) * factor
            return round(nx) if self.snap else nx
        for c, i, x, hlx, hrx in items:
            _set_x(c.fc.keyframe_points[i], fn(x), x, hlx, hrx, abs(factor))
        self.finish_edit("Scale Keys", fcs={c.fc for c, *_r in items})
        return len(items)

    def mirror_keys(self):
        """Mirrors the selected keys over the current frame (in time)."""
        self.refresh()
        cur = bpy.context.scene.frame_current
        fcs = set()
        for c in self._editable():
            kps = c.fc.keyframe_points
            for i, s in enumerate(c.sel):
                if not s:
                    continue
                kp = kps[i]
                x = kp.co[0]
                hl, hr = tuple(kp.handle_left), tuple(kp.handle_right)
                hlt, hrt = kp.handle_left_type, kp.handle_right_type
                kp.co = (2 * cur - x, kp.co[1])
                kp.handle_left_type, kp.handle_right_type = hrt, hlt
                kp.handle_left = (2 * cur - hr[0], hr[1])
                kp.handle_right = (2 * cur - hl[0], hl[1])
                fcs.add(c.fc)
        if fcs:
            self.finish_edit("Mirror Keys", fcs=fcs)

    def snap_keys(self, mode="NEAREST"):
        """NEAREST: the selected keys to whole frames; CURRENT: to the current frame."""
        self.refresh()
        items = self._move_items()
        if not items:
            return 0
        cur = bpy.context.scene.frame_current
        self._apply_times(items, (lambda x: float(round(x))) if mode == "NEAREST" else (lambda x: float(cur)))
        self.finish_edit("Snap Keys", fcs={c.fc for c, *_r in items})
        return len(items)

    def set_interpolation(self, mode):
        """CONSTANT, LINEAR or BEZIER for the selected keys."""
        self.refresh()
        fcs = set()
        for c, i in self.selected_keys():
            if not c.lock:
                c.fc.keyframe_points[i].interpolation = mode
                fcs.add(c.fc)
        if fcs:
            self.finish_edit("Set Interpolation", fcs=fcs)

    def set_key_type(self, kind):
        """KEYFRAME, BREAKDOWN, MOVING_HOLD, EXTREME, JITTER or GENERATED for the selected keys."""
        self.refresh()
        fcs = set()
        for c, i in self.selected_keys():
            if not c.lock:
                c.fc.keyframe_points[i].type = kind
                fcs.add(c.fc)
        if fcs:
            self.finish_edit("Set Keyframe Type", fcs=fcs)

    def set_channel_flag(self, row, flag, on=None):
        """Mutes ('mute') or locks ('lock') the channels of row; on=None toggles."""
        if on is None:
            on = not getattr(row, flag)
        for c in row.chans:
            setattr(c.fc, flag, bool(on))
        if flag == "mute":
            self._reevaluate()
        bridge.undo_push(("Mute" if flag == "mute" else "Lock") + " Channels")
        self.reread()

    def jump_key(self, direction=1):
        """Jumps to the next (1) or previous (-1) key of the shown channels."""
        cur = bpy.context.scene.frame_current
        frames = sorted({round(f, 3) for c in self.chans for f in c.frames})
        if direction > 0:
            nxt = [f for f in frames if f > cur + 0.5]
            target = nxt[0] if nxt else None
        else:
            prv = [f for f in frames if f < cur - 0.5]
            target = prv[-1] if prv else None
        if target is not None:
            bpy.context.scene.frame_set(int(round(target)))
            self.view.update()
        return target

    def show_in_graph_editor(self, row):
        """Raises the Graph editor showing the curves of row."""
        w = self.window()
        ge = getattr(w, "graph_editor", None)
        dock = getattr(w, "docks", {}).get("graph_editor")
        if ge is None or dock is None:
            return
        dock.show()
        dock.raise_()
        ge.refresh(force=True)
        keys = {(c.ob.name, c.fc.data_path, c.fc.array_index) for c in row.chans if c.ob is not None}
        ge.tree.clearSelection()
        it = QtWidgets.QTreeWidgetItemIterator(ge.tree)
        while it.value():
            item = it.value()
            d = item.data(0, QtCore.Qt.UserRole)
            if isinstance(d, list) and tuple(d) in keys:
                item.setSelected(True)
            it += 1
        QtCore.QTimer.singleShot(50, lambda: ge.view.frame(False))

    # --- channel menu
    def channel_menu(self, row, gpos):
        m = QtWidgets.QMenu(self)
        if row is not None:
            m.addAction("Select Keys", lambda: self.select_channel_keys(row))
            m.addAction("Mute" if not row.mute else "Unmute", lambda: self.set_channel_flag(row, "mute"))
            m.addAction("Lock" if not row.lock else "Unlock", lambda: self.set_channel_flag(row, "lock"))
            m.addAction("Show in Graph Editor", lambda: self.show_in_graph_editor(row))
            m.addSeparator()
        m.addAction("Expand All", lambda: self.expand_all(True))
        m.addAction("Collapse All", lambda: self.expand_all(False))
        m.exec(gpos)
        m.deleteLater()

    def key_menu(self, gpos):
        r = keymap.render
        m = QtWidgets.QMenu(self)
        m.addAction(r("Insert Keys\t{dope.insert_keys}"), self.insert_keys)
        m.addAction(r("Delete Keys\t{dope.delete_keys}"), self.delete_keys)
        m.addSeparator()
        m.addAction(r("Copy\t{dope.copy}"), self.copy_keys)
        a = m.addAction(r("Paste\t{dope.paste}"), self.paste_keys)
        a.setEnabled(bool(_clipboard))
        m.addAction(r("Duplicate\t{dope.duplicate}"), self.duplicate_keys)
        m.addSeparator()
        im = m.addMenu("Interpolation")
        for mode, label in INTERPOLATIONS:
            im.addAction(label, lambda md=mode: self.set_interpolation(md))
        tm = m.addMenu("Key Type")
        for kt, label in KEY_TYPES:
            tm.addAction(label, lambda k=kt: self.set_key_type(k))
        sm = m.addMenu("Snap")
        sm.addAction("Nearest Frame", lambda: self.snap_keys("NEAREST"))
        sm.addAction("Current Frame", lambda: self.snap_keys("CURRENT"))
        m.addAction(r("Mirror over Current Frame\t{dope.mirror}"), self.mirror_keys)
        m.addAction(r("Scale (around Current Frame)\t{dope.scale}"), lambda: self.view.start_modal("scale"))
        m.addAction(r("Grab (move with the mouse)\t{dope.grab}"), lambda: self.view.start_modal("move"))
        m.addSeparator()
        m.addAction(r("Select All\t{dope.select_all}"), lambda: self.select_all("SELECT"))
        m.addAction(r("Deselect All\t{dope.deselect_all}"), lambda: self.select_all("DESELECT"))
        m.addAction(r("Invert Selection\t{dope.select_invert}"), lambda: self.select_all("INVERT"))
        m.addSeparator()
        m.addAction(r("Frame All\t{dope.frame_all}"), self.frame_all)
        m.addAction(r("Frame Selected\t{dope.frame_selected}"), self.frame_selected)
        m.exec(gpos)
        m.deleteLater()

    def popup_menu(self, which):
        """T / R keys: the Interpolation or Key Type menu at the mouse."""
        m = QtWidgets.QMenu(self)
        if which == "interpolation":
            for mode, label in INTERPOLATIONS:
                m.addAction(label, lambda md=mode: self.set_interpolation(md))
        else:
            for kt, label in KEY_TYPES:
                m.addAction(label, lambda k=kt: self.set_key_type(k))
        m.exec(QtGui.QCursor.pos())
        m.deleteLater()

    # --- keys handled by both panes
    KEYS = ("dope.frame_selected", "dope.frame_all", "dope.insert_keys", "dope.delete_keys", "dope.copy",
            "dope.paste", "dope.duplicate", "dope.grab", "dope.scale", "dope.mirror", "dope.interpolation",
            "dope.key_type", "dope.prev_key", "dope.next_key", "dope.select_all", "dope.deselect_all",
            "dope.select_invert")

    def handle_key(self, ev):
        names = keymap.event_names(ev)
        for aid, fn in (("dope.frame_selected", self.frame_selected), ("dope.frame_all", self.frame_all),
                        ("dope.insert_keys", self.insert_keys), ("dope.delete_keys", self.delete_keys),
                        ("dope.copy", self.copy_keys), ("dope.paste", self.paste_keys),
                        ("dope.duplicate", self.duplicate_keys),
                        ("dope.grab", lambda: self.view.start_modal("move")),
                        ("dope.scale", lambda: self.view.start_modal("scale")),
                        ("dope.mirror", self.mirror_keys),
                        ("dope.interpolation", lambda: self.popup_menu("interpolation")),
                        ("dope.key_type", lambda: self.popup_menu("key_type")),
                        ("dope.prev_key", lambda: self.jump_key(-1)), ("dope.next_key", lambda: self.jump_key(1)),
                        ("dope.select_all", lambda: self.select_all("SELECT")),
                        ("dope.deselect_all", lambda: self.select_all("DESELECT")),
                        ("dope.select_invert", lambda: self.select_all("INVERT"))):
            if keymap.hit(aid, ev, names):
                fn()
                return True
        return False

    def owns_key(self, ev):
        names = keymap.event_names(ev)
        return any(keymap.hit(a, ev, names) for a in self.KEYS)


# ---------------------------------------------------------------- channel list (left)
class ChannelList(QtWidgets.QWidget):
    def __init__(self, ed, parent=None):
        super().__init__(parent)
        self.ed = ed
        self.setMinimumWidth(theme.px(120))
        self.setFocusPolicy(QtCore.Qt.StrongFocus)
        self.setMouseTracking(True)
        self._anchor = None

    def _parts(self, row, y):
        """Rectangles of a row: arrow, label, mute box, lock."""
        h = self.ed.row_h()
        x = theme.px(6) + row.depth * theme.px(12)
        arrow = QtCore.QRectF(x, y, theme.px(14), h)
        lock = QtCore.QRectF(self.width() - theme.px(20), y, theme.px(18), h)
        mute = QtCore.QRectF(self.width() - theme.px(40), y, theme.px(18), h)
        return arrow, mute, lock

    def paintEvent(self, _ev):
        p = QtGui.QPainter(self)
        try:
            self._paint(p)
        except Exception:
            bridge.log("Dope Sheet channels:\n" + traceback.format_exc(), "ERROR")
        finally:
            p.end()

    def _paint(self, p):
        ed = self.ed
        W, H = self.width(), self.height()
        h = ed.row_h()
        p.fillRect(self.rect(), QtGui.QColor("#262626"))
        f = p.font()
        f.setPixelSize(theme.fs(11))
        p.setFont(f)
        bold = QtGui.QFont(f)
        bold.setBold(True)
        for i, row in enumerate(ed.rows):
            y = ed.row_y(i)
            if y + h < ed.top() or y > H:
                continue
            r = QtCore.QRectF(0, y, W, h)
            bg = QtGui.QColor(ROW_BG[row.kind])
            if row.kind == "channel" and i % 2:
                bg = bg.lighter(108)
            if row.key in ed.channel_sel:
                bg = QtGui.QColor("#3e5878")
            p.fillRect(r.adjusted(0, 0, 0, -1), bg)
            arrow, mute, lock = self._parts(row, y)
            if row.has_children:
                default = not (row.kind == "group" and ed._group_many(row))
                exp = ed._expanded(row.key, default)
                p.setPen(QtGui.QColor("#b0b0b0"))
                p.drawText(arrow, QtCore.Qt.AlignCenter, "▾" if exp else "▸")
            if row.kind == "channel" and row.color is not None:
                p.fillRect(QtCore.QRectF(arrow.left() + theme.px(3), y + h * 0.3, theme.px(4), h * 0.4), row.color)
            text_r = QtCore.QRectF(arrow.right() + theme.px(2), y, mute.left() - arrow.right() - theme.px(4), h)
            p.setFont(bold if row.kind in ("summary", "owner") else f)
            col = QtGui.QColor("#e0e0e0")
            if row.kind == "channel" and row.color is not None:
                col = QtGui.QColor(row.color).lighter(115)
            if row.mute:
                col = QtGui.QColor("#777777")
            p.setPen(col)
            label = row.label
            if row.kind == "summary":
                label = f"Summary  ({ed.owner_count})"
            p.drawText(text_r, QtCore.Qt.AlignVCenter | QtCore.Qt.AlignLeft,
                       p.fontMetrics().elidedText(label, QtCore.Qt.ElideRight, int(text_r.width())))
            p.setFont(f)
            if row.kind != "summary" and row.chans:
                self._paint_mute(p, mute, row.mute)
                self._paint_lock(p, lock, row.lock)
        # header (aligned with the frame ruler)
        p.fillRect(QtCore.QRectF(0, 0, W, ed.top()), QtGui.QColor("#232323"))
        p.setPen(QtGui.QColor("#9a9a9a"))
        p.drawText(QtCore.QRectF(theme.px(6), 0, W, ed.top()), QtCore.Qt.AlignVCenter, "Channels")
        p.drawText(QtCore.QRectF(0, 0, W - theme.px(6), ed.top()), QtCore.Qt.AlignVCenter | QtCore.Qt.AlignRight,
                   "mute  lock")
        if len(ed.rows) <= 1 and not ed.chans:
            p.setPen(QtGui.QColor("#7a7a7a"))
            p.drawText(QtCore.QRectF(theme.px(8), ed.top() + h * 1.5, W - theme.px(16), h * 4),
                       QtCore.Qt.AlignLeft | QtCore.Qt.TextWordWrap,
                       "No animated channels." + (" Select an animated object." if ed.only_selected else ""))

    @staticmethod
    def _paint_mute(p, r, muted):
        s = theme.px(10)
        box = QtCore.QRectF(r.center().x() - s / 2, r.center().y() - s / 2, s, s)
        p.setPen(QtGui.QPen(QtGui.QColor("#8a8a8a"), 1))
        p.setBrush(QtCore.Qt.NoBrush)
        p.drawRect(box)
        if not muted:                         # Blender: checked = the channel plays
            p.setPen(QtGui.QPen(QtGui.QColor("#d0d0d0"), theme.px(1.5)))
            p.drawLine(QtCore.QPointF(box.left() + s * 0.2, box.top() + s * 0.55),
                       QtCore.QPointF(box.left() + s * 0.42, box.bottom() - s * 0.2))
            p.drawLine(QtCore.QPointF(box.left() + s * 0.42, box.bottom() - s * 0.2),
                       QtCore.QPointF(box.right() - s * 0.15, box.top() + s * 0.2))

    @staticmethod
    def _paint_lock(p, r, locked):
        s = theme.px(9)
        cx, cy = r.center().x(), r.center().y() + theme.px(1)
        body = QtCore.QRectF(cx - s / 2, cy - s * 0.15, s, s * 0.65)
        col = QtGui.QColor("#e0b040") if locked else QtGui.QColor("#6a6a6a")
        p.setPen(QtGui.QPen(col, theme.px(1.3)))
        p.setBrush(col if locked else QtCore.Qt.NoBrush)
        p.drawRect(body)
        p.setBrush(QtCore.Qt.NoBrush)
        arc = QtCore.QRectF(cx - s * 0.32, cy - s * 0.65, s * 0.64, s * 0.9)
        p.drawArc(arc, 0 if locked else 30 * 16, 180 * 16)

    def mousePressEvent(self, ev):
        self.setFocus()
        ed = self.ed
        pos = ev.position()
        i = int((pos.y() - ed.top() + ed.scroll) // ed.row_h()) if pos.y() >= ed.top() else -1
        row = ed.rows[i] if 0 <= i < len(ed.rows) else None
        if ev.button() == QtCore.Qt.RightButton:
            return
        if ev.button() != QtCore.Qt.LeftButton:
            return
        if row is None:
            ed.channel_sel.clear()
            self.update()
            ed.view.update()
            return
        arrow, mute, lock = self._parts(row, ed.row_y(i))
        if row.has_children and arrow.adjusted(-4, 0, 4, 0).contains(pos):
            ed.toggle_expand(row, all_below=bool(ev.modifiers() & QtCore.Qt.ShiftModifier))
            return
        if row.kind != "summary" and row.chans:
            if mute.contains(pos):
                ed.refresh()
                ed.set_channel_flag(ed.rows[i] if i < len(ed.rows) else row, "mute")
                return
            if lock.contains(pos):
                ed.refresh()
                ed.set_channel_flag(ed.rows[i] if i < len(ed.rows) else row, "lock")
                return
        mods = ev.modifiers()
        if mods & QtCore.Qt.ShiftModifier and self._anchor is not None:
            keys = [r.key for r in ed.rows]
            try:
                a, b = sorted((keys.index(self._anchor), i))
                ed.channel_sel |= set(keys[a:b + 1])
            except ValueError:
                ed.channel_sel = {row.key}
        elif mods & QtCore.Qt.ControlModifier:
            ed.channel_sel ^= {row.key}
            self._anchor = row.key
        else:
            ed.channel_sel = {row.key}
            self._anchor = row.key
        self.update()
        ed.view.update()

    def mouseDoubleClickEvent(self, ev):
        ed = self.ed
        row = ed.row_at(ev.position().y())
        if row is None:
            return
        arrow, mute, lock = self._parts(row, 0)
        if ev.position().x() >= mute.left() or ev.position().x() <= arrow.right():
            return
        ed.refresh()
        row = ed.row_at(ev.position().y())
        if row is not None:
            ed.select_channel_keys(row, extend=bool(ev.modifiers() & QtCore.Qt.ShiftModifier))

    def contextMenuEvent(self, ev):
        self.ed.refresh()
        self.ed.channel_menu(self.ed.row_at(ev.pos().y()), ev.globalPos())

    def wheelEvent(self, ev):
        self.ed.scroll_by(-ev.angleDelta().y() / 120.0 * self.ed.row_h() * 3)

    def event(self, ev):
        if ev.type() == QtCore.QEvent.ShortcutOverride and self.ed.owns_key(ev):
            ev.accept()
            return True
        return super().event(ev)

    def keyPressEvent(self, ev):
        if not self.ed.handle_key(ev):
            super().keyPressEvent(ev)


# ---------------------------------------------------------------- keys (right)
class KeyView(QtWidgets.QWidget):
    def __init__(self, ed, parent=None):
        super().__init__(parent)
        self.ed = ed
        self.setFocusPolicy(QtCore.Qt.StrongFocus)
        self.setMouseTracking(True)
        self.setMinimumSize(theme.px(120), theme.px(60))
        self.f0 = -5.0          # frame at x = 0
        self.sx = 8.0           # px per frame
        self._drag = None
        self._hover = None
        self._no_menu = False        # an RMB that cancelled a grab must not open the menu
        self.frame_pending = True

    # --- coordinates
    def fx(self, f):
        return (f - self.f0) * self.sx

    def xf(self, x):
        return self.f0 + x / self.sx

    # --- framing
    def frame(self, selected_only=False, scene_range=False):
        if not (self.isVisible() and self.width() > theme.px(80)):
            self.frame_pending = True
            return
        self.frame_pending = False
        fs = []
        if not scene_range:
            for c in self.ed.chans:
                for f, s in zip(c.frames, c.sel):
                    if s or not selected_only:
                        fs.append(f)
        if not fs:
            if selected_only:
                return self.frame(False)
            sc = bpy.context.scene
            fs = [sc.frame_start, sc.frame_end]
        lo, hi = min(fs), max(fs)
        if hi - lo < 10:
            mid = (lo + hi) / 2
            lo, hi = mid - 5, mid + 5
        pad = theme.px(24)
        self.sx = max(0.02, (self.width() - 2 * pad) / (hi - lo))
        self.f0 = lo - pad / self.sx
        self.update()

    def showEvent(self, ev):
        super().showEvent(ev)
        if self.frame_pending:
            QtCore.QTimer.singleShot(60, lambda: self.frame(scene_range=True))

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        self.ed._update_scroll()
        if self.frame_pending and self.isVisible() and self.width() > theme.px(80):
            QtCore.QTimer.singleShot(0, lambda: self.frame(scene_range=True))

    # --- painting
    def paintEvent(self, _ev):
        p = QtGui.QPainter(self)
        try:
            self._paint(p)
        except Exception:
            bridge.log("Dope Sheet paint:\n" + traceback.format_exc(), "ERROR")
        finally:
            p.end()

    def _paint(self, p):
        ed = self.ed
        W, H = self.width(), self.height()
        h = ed.row_h()
        top = ed.top()
        p.fillRect(self.rect(), QtGui.QColor("#262626"))
        sc = bpy.context.scene
        f = p.font()
        f.setPixelSize(theme.fs(10))
        p.setFont(f)
        # rows
        for i, row in enumerate(ed.rows):
            y = ed.row_y(i)
            if y + h < top or y > H:
                continue
            bg = QtGui.QColor(ROW_BG[row.kind]).darker(112)
            if row.kind == "channel" and i % 2:
                bg = bg.lighter(108)
            if row.key in ed.channel_sel:
                bg = QtGui.QColor("#34465c")
            p.fillRect(QtCore.QRectF(0, y, W, h - 1), bg)
        # playback range (lighter), outside darker
        x0, x1 = self.fx(sc.frame_start), self.fx(sc.frame_end)
        shade = QtGui.QColor(0, 0, 0, 60)
        if x0 > 0:
            p.fillRect(QtCore.QRectF(0, top, x0, H), shade)
        if x1 < W:
            p.fillRect(QtCore.QRectF(x1, top, W - x1, H), shade)
        if sc.use_preview_range:
            px0, px1 = self.fx(sc.frame_preview_start), self.fx(sc.frame_preview_end)
            p.fillRect(QtCore.QRectF(px0, top, px1 - px0, H), QtGui.QColor(210, 120, 40, 22))
        # grid
        fstep = max(1.0, nice_step(1.0 / self.sx, theme.px(55)))
        fr = math.floor(self.xf(0) / fstep) * fstep
        p.setPen(QtGui.QColor(255, 255, 255, 14))
        while self.fx(fr) < W:
            x = self.fx(fr)
            p.drawLine(QtCore.QPointF(x, top), QtCore.QPointF(x, H))
            fr += fstep
        # holds and keys
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        for i, row in enumerate(ed.rows):
            y = ed.row_y(i)
            if y + h < top or y > H:
                continue
            self._paint_row(p, row, y + h / 2, W)
        p.setRenderHint(QtGui.QPainter.Antialiasing, False)
        # markers (bottom strip)
        mh = theme.px(MARKERS)
        p.fillRect(QtCore.QRectF(0, H - mh, W, mh), QtGui.QColor(30, 30, 30, 220))
        for m in sc.timeline_markers:
            x = self.fx(m.frame)
            if -50 < x < W + 50:
                col = QtGui.QColor("#ffffff") if m.select else QtGui.QColor("#b0b0b0")
                p.setPen(QtGui.QPen(QtGui.QColor(255, 255, 255, 40), 1, QtCore.Qt.DashLine))
                p.drawLine(QtCore.QPointF(x, top), QtCore.QPointF(x, H - mh))
                tri = QtGui.QPolygonF([QtCore.QPointF(x - 4, H - mh + 2), QtCore.QPointF(x + 4, H - mh + 2),
                                       QtCore.QPointF(x, H - mh + 8)])
                p.setPen(QtCore.Qt.NoPen)
                p.setBrush(col)
                p.drawPolygon(tri)
                p.setPen(col)
                p.drawText(QtCore.QPointF(x + 6, H - 3), m.name)
        # ruler
        p.fillRect(QtCore.QRectF(0, 0, W, top), QtGui.QColor("#232323"))
        fr = math.floor(self.xf(0) / fstep) * fstep
        p.setPen(QtGui.QColor("#9a9a9a"))
        while self.fx(fr) < W:
            x = self.fx(fr)
            p.drawLine(QtCore.QPointF(x, top - theme.px(5)), QtCore.QPointF(x, top))
            p.drawText(QtCore.QPointF(x + 2, theme.px(13)), fmt(fr))
            fr += fstep
        # current frame
        hub = _hub()
        shown = getattr(hub, "display_frame", None) if hub is not None else None
        cur = sc.frame_current if shown is None else shown
        x = self.fx(cur)
        p.setPen(QtGui.QPen(QtGui.QColor("#e04a4a"), 2))
        p.drawLine(QtCore.QPointF(x, 0), QtCore.QPointF(x, H))
        lab = str(cur)
        fm = QtGui.QFontMetrics(p.font())
        r = QtCore.QRectF(x - fm.horizontalAdvance(lab) / 2 - 4, 1, fm.horizontalAdvance(lab) + 8, top - 2)
        p.fillRect(r, QtGui.QColor("#e04a4a"))
        p.setPen(QtGui.QColor("#ffffff"))
        p.drawText(r, QtCore.Qt.AlignCenter, lab)
        # box selection
        d = self._drag
        if d and d["mode"] == "box":
            rect = QtCore.QRectF(d["start"], d["cur"]).normalized()
            p.setPen(QtGui.QPen(QtGui.QColor("#dddddd"), 1, QtCore.Qt.DashLine))
            p.setBrush(QtGui.QColor(255, 255, 255, 20))
            p.drawRect(rect)
        if d and d["mode"] in ("move", "scale") and d.get("modal"):
            hint = ("Move" if d["mode"] == "move" else "Scale") + f": {d.get('label', '')}   " \
                   "LMB / Enter confirm · RMB / Esc cancel"
            mh = theme.px(MARKERS)
            p.fillRect(QtCore.QRectF(0, H - mh, W, mh), QtGui.QColor("#3a3a3a"))
            p.setPen(QtGui.QColor("#ffffff"))
            p.drawText(QtCore.QRectF(theme.px(8), H - mh, W, mh), QtCore.Qt.AlignVCenter, hint)
        if not ed.chans:
            p.setPen(QtGui.QColor("#8a8a8a"))
            p.drawText(QtCore.QRectF(0, top, W, H - top), QtCore.Qt.AlignCenter,
                       "No keys.\nSelect an animated object or key one: S in this editor, I in the 3D view.")

    def _paint_row(self, p, row, cy, W):
        h = self.ed.row_h()
        # holds
        bh = h * 0.28
        for f0, f1, sel in row.holds:
            a, b = self.fx(f0), self.fx(f1)
            if b < -10 or a > W + 10:
                continue
            col = QtGui.QColor("#ffaf23" if sel else "#5c5c5c")
            col.setAlpha(150 if sel else 200)
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(col)
            p.drawRect(QtCore.QRectF(a, cy - bh / 2, b - a, bh))
        # keys
        base = h * 0.32
        aggregate = row.kind != "channel"
        muted = row.mute
        for f, sel, kt in row.keys:
            x = self.fx(f)
            if x < -10 or x > W + 10:
                continue
            unsel, selc, size = TYPE_LOOK.get(kt, TYPE_LOOK["KEYFRAME"])
            r = base * size
            fill = QtGui.QColor(selc if sel else unsel)
            if muted:
                fill.setAlpha(110)
            if self._hover == (row.key, round(f, 3)):
                fill = fill.lighter(125)
            poly = QtGui.QPolygonF([QtCore.QPointF(x, cy - r), QtCore.QPointF(x + r, cy),
                                    QtCore.QPointF(x, cy + r), QtCore.QPointF(x - r, cy)])
            p.setPen(QtGui.QPen(QtGui.QColor("#000000") if not aggregate else QtGui.QColor("#1a1a1a"),
                                theme.px(1.4) if aggregate else 1))
            p.setBrush(fill)
            p.drawPolygon(poly)

    # --- hit testing
    def hit(self, pos):
        """(row, frame) of the diamond under the mouse, or None."""
        ed = self.ed
        row = ed.row_at(pos.y())
        if row is None or pos.y() > self.height() - theme.px(MARKERS):
            return None
        best, best_d = None, theme.px(PICK)
        for f, _s, _t in row.keys:
            dx = abs(self.fx(f) - pos.x())
            if dx <= best_d:
                best, best_d = (row, f), dx
        return best

    # --- mouse
    def mousePressEvent(self, ev):
        self.setFocus()
        ed = self.ed
        pos = ev.position()
        mods = ev.modifiers()
        alt = mods & QtCore.Qt.AltModifier
        shift = mods & QtCore.Qt.ShiftModifier
        ctrl = mods & QtCore.Qt.ControlModifier
        btn = ev.button()
        d = self._drag
        if d is not None and d.get("modal"):
            if btn == QtCore.Qt.LeftButton:
                self._finish_modal()
            else:
                self._no_menu = btn == QtCore.Qt.RightButton
                self._cancel_modal()
            return
        if btn == QtCore.Qt.LeftButton and pos.y() < ed.top() and not alt:
            self._drag = {"mode": "scrub"}
            self._scrub(pos.x())
            return
        ed.refresh()                      # the keys may have changed elsewhere – work on fresh data
        if btn == QtCore.Qt.MiddleButton and (alt or not ed.selected_keys()):
            self._drag = {"mode": "pan", "start": pos, "f0": self.f0, "scroll": ed.scroll}
            self.setCursor(QtCore.Qt.ClosedHandCursor)
            return
        if btn == QtCore.Qt.RightButton and alt:
            self._drag = {"mode": "zoom", "start": pos, "sx": self.sx, "anchor": self.xf(pos.x())}
            return
        if btn == QtCore.Qt.MiddleButton:
            self._begin("move", pos)
            return
        if btn == QtCore.Qt.LeftButton:
            h = self.hit(pos)
            if h is not None:
                row, f = h
                if alt:
                    ed.select_column(f, extend=bool(shift))
                    return
                items = [(c, i) for c in row.chans for i in c.keys_at(f)]
                all_sel = bool(items) and all(c.sel[i] for c, i in items)
                if shift:
                    ed.select_row_keys(row, f, "toggle")
                elif ctrl:
                    ed.select_row_keys(row, f, "sub")
                elif not all_sel:
                    ed.select_row_keys(row, f, "set")
                if not (shift or ctrl):
                    self._begin("move", pos)
                return
            self._drag = {"mode": "box", "start": pos, "cur": pos,
                          "op": "add" if shift else ("sub" if ctrl else "set")}

    def contextMenuEvent(self, ev):
        if self._no_menu:
            self._no_menu = False
            return
        if ev.modifiers() & QtCore.Qt.AltModifier or (self._drag and self._drag.get("modal")):
            return
        self.ed.refresh()
        self.ed.key_menu(ev.globalPos())

    def mouseMoveEvent(self, ev):
        pos = ev.position()
        d = self._drag
        if d is None:
            h = self.hit(pos)
            hk = (h[0].key, round(h[1], 3)) if h else None
            if hk != self._hover:
                self._hover = hk
                self.setCursor(QtCore.Qt.PointingHandCursor if h else QtCore.Qt.ArrowCursor)
                self.update()
            return
        m = d["mode"]
        if m == "scrub":
            self._scrub(pos.x())
        elif m == "pan":
            delta = pos - d["start"]
            self.f0 = d["f0"] - delta.x() / self.sx
            self.ed.vbar.setValue(max(0, min(self.ed.vbar.maximum(), int(d["scroll"] - delta.y()))))
            self.update()
        elif m == "zoom":
            delta = pos - d["start"]
            self.sx = min(2000.0, max(0.02, d["sx"] * math.exp(delta.x() * 0.01)))
            self.f0 = d["anchor"] - d["start"].x() / self.sx
            self.update()
        elif m == "box":
            d["cur"] = pos
            self.update()
        elif m in ("move", "scale"):
            self._do_transform(pos)

    def mouseReleaseEvent(self, ev):
        d = self._drag
        if d is None or d.get("modal"):
            return
        self._drag = None
        self.unsetCursor()
        m = d["mode"]
        if m == "box":
            rect = QtCore.QRectF(d["start"], d["cur"]).normalized()
            if rect.width() < 3 and rect.height() < 3:
                if d["op"] == "set":
                    self.ed.deselect_all()
            else:
                self._box_select(rect, d["op"])
        elif m in ("move", "scale"):
            if d.get("moved") and d.get("gen") == bridge.Flags.reload_count:
                self._finish(d)
            elif d.get("gen") != bridge.Flags.reload_count:
                self.ed.refresh(force=True)
        self.update()

    def mouseDoubleClickEvent(self, ev):
        h = self.hit(ev.position())
        if h is not None and ev.button() == QtCore.Qt.LeftButton:
            self.ed.select_channel_keys(h[0], extend=bool(ev.modifiers() & QtCore.Qt.ShiftModifier))

    def wheelEvent(self, ev):
        steps = ev.angleDelta().y() / 120.0
        if not steps:
            return
        mods = ev.modifiers()
        if mods & QtCore.Qt.ShiftModifier:
            self.ed.scroll_by(-steps * self.ed.row_h() * 3)
            return
        if mods & QtCore.Qt.ControlModifier:
            self.f0 -= steps * theme.px(40) / self.sx
            self.update()
            return
        pos = ev.position()
        fa = self.xf(pos.x())
        self.sx = min(2000.0, max(0.02, self.sx * 1.15 ** steps))
        self.f0 = fa - pos.x() / self.sx
        self.update()

    def _moving(self):
        d = self._drag
        return d is not None and d.get("mode") in ("move", "scale")

    def event(self, ev):
        # while keys are being moved every key belongs to the move (no window shortcut – Ctrl+Z, Ctrl+S … – may
        # change the data under it)
        if ev.type() == QtCore.QEvent.ShortcutOverride and (self.ed.owns_key(ev) or self._moving()):
            ev.accept()
            return True
        return super().event(ev)

    def _undo_during_move(self):
        """Ctrl+Z while moving: the move is cancelled; a duplicate is taken back as well (Blender would keep the
        copies on Esc, but Ctrl+Z means 'not this')."""
        d = self._drag
        dup = bool(d.get("message"))
        if d.get("modal"):
            self._cancel_modal()            # restores the times; a duplicate gets its undo step here
        else:
            self._drag = None
            self.unsetCursor()
            if not self._stale_items(d):
                for c, i, x, hlx, hrx in d["items"]:
                    _set_x(c.fc.keyframe_points[i], x, x, hlx, hrx)
                self.ed._reevaluate()
            self.ed.refresh(force=True)
        if dup:
            w = self.window()
            if hasattr(w, "undo"):
                w.undo()
            else:
                bpy.ops.ed.undo()
        self.update()

    @staticmethod
    def _stale_items(d):
        return d.get("gen") != bridge.Flags.reload_count

    def keyPressEvent(self, ev):
        if self._moving():
            d = self._drag
            if keymap.hit("window.undo", ev):
                self._undo_during_move()
            elif d.get("modal") and ev.key() == QtCore.Qt.Key_Escape:
                self._cancel_modal()
            elif d.get("modal") and ev.key() in (QtCore.Qt.Key_Return, QtCore.Qt.Key_Enter):
                self._finish_modal()
            return
        if not self.ed.handle_key(ev):
            super().keyPressEvent(ev)

    def _scrub(self, x):
        sc = bpy.context.scene
        f = int(round(self.xf(x)))
        if f != sc.frame_current:
            sc.frame_set(f)
        self.update()

    # --- transform (move / scale)
    def _begin(self, mode, pos, modal=False, message=None):
        items = self.ed._move_items()
        if not items:
            return False
        self._drag = {"mode": mode, "start": pos, "items": items, "moved": modal, "modal": modal,
                      "message": message, "pivot": bpy.context.scene.frame_current,
                      "gen": bridge.Flags.reload_count}
        return True

    def start_modal(self, mode="move", message=None):
        """G / Alt+S / Shift+D: the selected keys follow the mouse until a click (LMB / Enter confirm,
        RMB / Esc cancel)."""
        self.ed.refresh()
        pos = QtCore.QPointF(self.mapFromGlobal(QtGui.QCursor.pos()))
        if not self.rect().contains(pos.toPoint()):
            pos = QtCore.QPointF(self.width() / 2, self.height() / 2)
        if self._begin(mode, pos, modal=True, message=message):
            self.setFocus()
            self.grabMouse()
            self.grabKeyboard()          # Ctrl+Z / Esc … reach the move even if the focus was elsewhere
            self.update()

    def _stale(self):
        """True (and the move dropped) when an undo / redo / file load happened since the move started – its keys
        belong to freed F-curves then and must not be touched."""
        d = self._drag
        if d is None or "items" not in d or d.get("gen") == bridge.Flags.reload_count:
            return False
        self.abort()
        self.ed.refresh(force=True)
        return True

    def abort(self):
        """Drops a running move without touching its keys (they may be gone)."""
        d = self._drag
        if d is None:
            return
        self._drag = None
        if d.get("modal"):
            self.releaseMouse()
            self.releaseKeyboard()
        self.unsetCursor()
        self.update()

    def _do_transform(self, pos):
        if self._stale():
            return
        d = self._drag
        dx = pos.x() - d["start"].x()
        if not d["moved"] and abs(dx) < theme.px(3):
            return
        d["moved"] = True
        snap = self.ed.snap
        if d["mode"] == "move":
            df = dx / self.sx
            if snap:
                df = round(df)
            d["label"] = f"{df:+g} frames"
            DopeSheet._apply_times(d["items"], lambda x: x + df)
        else:
            px = self.fx(d["pivot"])
            sx = d["start"].x() - px
            if abs(sx) > theme.px(8):
                fac = (pos.x() - px) / sx
            else:
                fac = math.exp(dx / theme.px(120))
            d["label"] = f"× {fac:.2f}"
            p = d["pivot"]
            for c, i, x, hlx, hrx in d["items"]:
                nx = p + (x - p) * fac
                if snap:
                    nx = round(nx)
                _set_x(c.fc.keyframe_points[i], nx, x, hlx, hrx, abs(fac))
        for c in {c for c, *_r in d["items"]}:
            try:
                c.read()
            except Exception:
                pass
        for r in self.ed.rows:
            r.aggregate()
        self.ed._reevaluate()
        self.ed.channels.update()
        self.update()

    def _finish(self, d):
        msg = d.get("message") or ("Move Keys" if d["mode"] == "move" else "Scale Keys")
        self.ed.finish_edit(msg, fcs={c.fc for c, *_r in d["items"]})

    def _finish_modal(self):
        if self._stale():
            return
        d = self._drag
        self._drag = None
        self.releaseMouse()
        self.releaseKeyboard()
        self.unsetCursor()
        if d is not None:
            self._finish(d)
        self.update()

    def _cancel_modal(self):
        if self._stale():
            return
        d = self._drag
        self._drag = None
        self.releaseMouse()
        self.releaseKeyboard()
        self.unsetCursor()
        if d is not None:
            for c, i, x, hlx, hrx in d["items"]:
                _set_x(c.fc.keyframe_points[i], x, x, hlx, hrx)
            if d.get("message"):            # a duplicate stays where it was copied (like Blender)
                self._finish(d)
            else:
                for fc in {c.fc for c, *_r in d["items"]}:
                    try:
                        fc.update()
                    except Exception:
                        pass
                self.ed._reevaluate()
                self.ed.reread()
        self.update()

    def _box_select(self, rect, op):
        ed = self.ed
        if op == "set":
            ed.deselect_all(reread=False)
        on = op != "sub"
        f_lo, f_hi = self.xf(rect.left()), self.xf(rect.right())
        for i, row in enumerate(ed.rows):
            cy = ed.row_y(i) + ed.row_h() / 2
            if not (rect.top() <= cy <= rect.bottom()):
                continue
            for c in row.chans:
                for k, f in enumerate(c.frames):
                    if f_lo - EPS <= f <= f_hi + EPS:
                        ed._set_sel(c, k, on)
        ed.reread()
