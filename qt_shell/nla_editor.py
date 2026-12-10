"""Nonlinear Animation – Blender's NLA editor with the feel of Maya's Time Editor (+ Animation Layers).

Rows (left column): every animated object of the selection (or the scene) – its data and shape keys too –
with the active action on top (orange, Blender's action line: *Push Down* makes it a clip) and the NLA
tracks below it, the top track first (it is evaluated last). Each track has Mute / Solo / Lock switches.

Clips (Blender's strips) are drawn like Maya's Time Editor clips:
  * drag a clip to move it in time or onto another track of the same object (whole frames; Alt = free);
  * drag its left / right edge to trim the clip (which part of the action it plays),
    Ctrl+drag an edge to scale it, Shift+drag an edge to loop it (repeat);
  * drag the small triangles at the top corners for Blend In / Blend Out (ramps are drawn);
  * click / Shift+click / box select, double click (or the Tweak button) edits the clip's action (Blender's
    tweak mode – keys go into that action), Del deletes, Ctrl+D duplicates, Y splits at the current frame.
The panel on the right edits the picked clip / track (frames, action range, scale, repeat, blend in / out,
blend mode Replace / Combine / Add / Subtract / Multiply, extrapolation, influence, reverse, mute …).
*Add Layer* is Maya's Animation Layer: a new additive track with an empty action, opened for keying.

Everything is addressed by name (owner, track name, strip name – Blender keeps them unique) and read again
after every edit; a drag notes `bridge.Flags.reload_count` and drops itself after an undo.
Python: qt_shell.api.nla().
"""
import math
import traceback
from contextlib import contextmanager

import bpy
from PySide6 import QtCore, QtGui, QtWidgets

from . import bridge, theme, pytips, keymap
from .drivers_editor import resolve_owner, _owner_label
from .graph_editor import nice_step

PY = "import qt_shell\nnla = qt_shell.api.nla()\n"
BLEND_TYPES = [("REPLACE", "Replace"), ("COMBINE", "Combine"), ("ADD", "Add"), ("SUBTRACT", "Subtract"),
               ("MULTIPLY", "Multiply")]
EXTRAPOLATIONS = [("HOLD", "Hold"), ("HOLD_FORWARD", "Hold Forward"), ("NOTHING", "Nothing")]
CLIP_COLOR = QtGui.QColor("#4f7bb0")          # Maya Time Editor-like blue clips
CLIP_SEL = QtGui.QColor("#7fb0e8")
ADD_COLOR = QtGui.QColor("#4f9a7a")           # additive / layer clips
ACTION_COLOR = QtGui.QColor("#c8822e")        # Blender's orange action line
TWEAK_COLOR = QtGui.QColor("#7ccf5a")
MUTED_COLOR = QtGui.QColor("#5a5a5a")
TRANS_COLOR = QtGui.QColor("#8a63b8")
META_COLOR = QtGui.QColor("#9a8a4a")
COPY_PROPS = ("blend_in", "blend_out", "use_auto_blend", "blend_type", "extrapolation", "influence",
              "use_animated_influence", "mute", "use_reverse", "use_sync_length", "scale", "repeat",
              "action_frame_start", "action_frame_end")


# ---------------------------------------------------------------- data (kept by name)
def owner_refs(only_selected=True):
    """[ref] – objects (selected / all), their data and shape keys that have or can have animation."""
    out, seen = [], set()

    def add(ref, idb, always):
        if idb is None or idb.as_pointer() in seen:
            return
        ad = getattr(idb, "animation_data", None)
        if not always and (ad is None or (ad.action is None and not len(ad.nla_tracks))):
            return
        seen.add(idb.as_pointer())
        out.append(ref)

    ctx = bpy.context
    try:
        sel = list(ctx.selected_objects)
        act = ctx.view_layer.objects.active
        if act is not None and act not in sel:
            sel.insert(0, act)
        obs = sel if only_selected else list(ctx.view_layer.objects)
    except Exception:
        obs, sel = [], []
    for ob in obs:
        add(("objects", ob.name), ob, only_selected)
        data = getattr(ob, "data", None)
        if data is not None and hasattr(data, "animation_data"):
            add(("objects", ob.name, "data"), data, False)
            sk = getattr(data, "shape_keys", None)
            if sk is not None:
                add(("objects", ob.name, "data.shape_keys"), sk, False)
    return out


def anim_data(ref):
    idb = resolve_owner(ref)
    return getattr(idb, "animation_data", None) if idb is not None else None


def get_track(ref, tname):
    ad = anim_data(ref)
    return ad.nla_tracks.get(tname) if ad is not None else None


def get_strip(ref, tname, sname):
    """The strip by name – looked up on every track of that name first (Blender doesn't keep track names
    unique), then on any track (strip names are unique per object)."""
    ad = anim_data(ref)
    if ad is None:
        return None
    for t in ad.nla_tracks:
        if t.name == tname and t.strips.get(sname) is not None:
            return t.strips.get(sname)
    for t in ad.nla_tracks:
        if t.strips.get(sname) is not None:
            return t.strips.get(sname)
    return None


def unique_track_name(ad, base, track=None):
    """base, or base.001 / .002 … when another track of the object already has that name."""
    names = {t.name for t in ad.nla_tracks if track is None or t.as_pointer() != track.as_pointer()}
    if base not in names:
        return base
    i = 1
    while f"{base}.{i:03d}" in names:
        i += 1
    return f"{base}.{i:03d}"


def dedupe_track_names(ad):
    """Blender allows two tracks with the same name (Push Down of the same action twice, renames from Python),
    but everything that names a track (Qt Shell, data paths nla_tracks["…"], scripts) then finds only the
    first one. Renames the later duplicates to Name.001 … Returns how many were renamed."""
    seen, n = set(), 0
    for t in ad.nla_tracks:
        if t.name in seen:
            t.name = unique_track_name(ad, t.name, t)
            n += 1
        seen.add(t.name)
    return n


def no_hold(strip, track):
    """Maya's Time Editor: a clip on an upper track plays only in its own frames. Blender's default Hold makes
    the first clip of every track keep its first / last pose over the whole timeline – an upper track with
    Replace then covers every track below all the time ("only the top clip plays"). Clips on the bottom
    track keep Hold. Returns True when it changed the strip."""
    try:
        ad = strip.id_data.animation_data
        bottom = ad.nla_tracks[0] if len(ad.nla_tracks) else None
        if bottom is not None and track.as_pointer() != bottom.as_pointer() and strip.extrapolation != "NOTHING":
            strip.extrapolation = "NOTHING"
            return True
    except Exception:
        pass
    return False


class SStrip:
    """A copy of a strip for painting – never the strip itself."""
    __slots__ = ("name", "type", "start", "end", "action", "astart", "aend", "scale", "repeat", "bin", "bout",
                 "auto", "blend", "extrap", "influence", "anim_infl", "mute", "select", "reverse", "sync", "active")

    def __init__(self, s):
        self.name = s.name
        self.type = s.type
        self.start, self.end = s.frame_start, s.frame_end
        self.action = s.action.name if s.action is not None else None
        self.astart, self.aend = s.action_frame_start, s.action_frame_end
        self.scale, self.repeat = s.scale, s.repeat
        self.bin, self.bout = s.blend_in, s.blend_out
        self.auto = s.use_auto_blend
        self.blend = s.blend_type
        self.extrap = s.extrapolation
        self.influence = s.influence
        self.anim_infl = s.use_animated_influence
        self.mute = s.mute
        self.select = s.select
        self.reverse = s.use_reverse
        self.sync = s.use_sync_length
        self.active = s.active


class STrack:
    __slots__ = ("name", "mute", "solo", "lock", "select", "active", "strips")

    def __init__(self, t, active):
        self.name = t.name
        self.mute, self.solo, self.lock, self.select = t.mute, t.is_solo, t.lock, t.select
        self.active = active
        self.strips = [SStrip(s) for s in t.strips]


class SOwner:
    __slots__ = ("ref", "label", "action", "arange", "tweak", "tracks", "blend", "influence", "use_nla", "tweak_strip")

    def __init__(self, ref):
        self.ref = ref
        self.label = _owner_label(ref)
        ad = anim_data(ref)
        self.action = self.arange = None
        self.tweak = False
        self.tracks = []
        self.blend, self.influence, self.use_nla = "REPLACE", 1.0, True
        self.tweak_strip = None
        if ad is None:
            return
        self.tweak = bool(ad.use_tweak_mode)
        if ad.action is not None:
            self.action = ad.action.name
            r = ad.action.frame_range
            self.arange = (float(r[0]), float(r[1]))
        self.blend, self.influence, self.use_nla = ad.action_blend_type, ad.action_influence, ad.use_nla
        act = ad.nla_tracks.active
        for t in reversed(ad.nla_tracks):         # the top track first – Blender's order on screen
            st = STrack(t, act is not None and t.as_pointer() == act.as_pointer())
            self.tracks.append(st)
            if self.tweak:
                for s in st.strips:
                    if s.active:
                        self.tweak_strip = (st.name, s.name)


@contextmanager
def nla_context():
    """An NLA editor area of a hidden Blender window for bpy.ops.nla.* (a borrowed area for a moment)."""
    if not bridge.ensure_view3d():
        raise RuntimeError("No Blender window.")
    win, area = bridge.spare_area(("DOPESHEET_EDITOR", "GRAPH_EDITOR", "IMAGE_EDITOR"))
    if area is None:
        raise RuntimeError("No Blender editor area to borrow for the NLA editor.")
    old = area.ui_type
    try:
        area.ui_type = "NLA_EDITOR"
        sp = area.spaces.active
        ds = getattr(sp, "dopesheet", None)
        only = getattr(ds, "show_only_selected", None)
        if ds is not None:
            ds.show_only_selected = False
        region = next(r for r in area.regions if r.type == "WINDOW")
        try:
            with bpy.context.temp_override(window=win, screen=win.screen, area=area, region=region, space_data=sp):
                yield
        finally:
            if ds is not None and only is not None:
                ds.show_only_selected = only
    finally:
        try:
            area.ui_type = old
        except Exception:
            pass


def run_nla_op(name, **props):
    """Runs bpy.ops.nla.<name> on the selected strips / tracks. Returns the result set (or {'CANCELLED'})."""
    op = getattr(bpy.ops.nla, name)
    try:
        with nla_context():
            if not op.poll():
                return {"CANCELLED"}
            return op("EXEC_DEFAULT", **props)
    except Exception as ex:
        bridge.log(f"NLA {name}: {ex}", "WARNING")
        return {"CANCELLED"}


# ---------------------------------------------------------------- the view
class NlaView(QtWidgets.QWidget):
    """Channel column (left) + clips on a time ruler, painted from the editor's copies."""

    def __init__(self, ed, parent=None):
        super().__init__(parent)
        self.ed = ed
        self.setMouseTracking(True)
        self.setFocusPolicy(QtCore.Qt.StrongFocus)
        self.setMinimumHeight(theme.px(120))
        self.cw = theme.px(210)              # channel column width
        self.rh = theme.px(20)               # ruler height
        self.f0 = 0.0                        # frame at the left edge of the clips
        self.ppf = 6.0                       # pixels per frame
        self.scroll = 0
        self._drag = None
        self._framed = False

    # rows
    def row_height(self, kind):
        return {"owner": theme.px(22), "action": theme.px(24)}.get(kind, theme.px(28))

    def row_rects(self):
        y = self.rh - self.scroll
        out = []
        for row in self.ed.rows:
            h = self.row_height(row[0])
            out.append((row, QtCore.QRectF(0, y, self.width(), h)))
            y += h
        return out

    def content_height(self):
        return sum(self.row_height(r[0]) for r in self.ed.rows)

    def X(self, f):
        return self.cw + (f - self.f0) * self.ppf

    def F(self, x):
        return self.f0 + (x - self.cw) / self.ppf

    def frame_all(self):
        lo, hi = None, None
        for o in self.ed.owners:
            spans = [(s.start, s.end) for t in o.tracks for s in t.strips]
            if o.arange:
                spans.append(o.arange)
            for a, b in spans:
                lo = a if lo is None else min(lo, a)
                hi = b if hi is None else max(hi, b)
        sc = bpy.context.scene
        if lo is None:
            lo, hi = sc.frame_start, sc.frame_end
        lo, hi = min(lo, sc.frame_start), max(hi, sc.frame_end)
        span = max(10.0, hi - lo)
        w = max(50, self.width() - self.cw - theme.px(20))
        self.ppf = w / (span * 1.06)
        self.f0 = lo - span * 0.03
        self.update()

    # geometry of a clip
    def clip_rect(self, rect, s):
        x0, x1 = self.X(s.start), self.X(s.end)
        return QtCore.QRectF(x0, rect.top() + theme.px(3), max(2.0, x1 - x0), rect.height() - theme.px(6))

    def hit(self, pos):
        """(kind, row, strip or None, zone) under pos; zone = body / left / right / bin / bout / name / ruler."""
        if pos.y() < self.rh:
            return ("ruler", None, None, None)
        for row, rect in self.row_rects():
            if not rect.contains(pos):
                continue
            if pos.x() < self.cw:
                return ("channel", row, None, self._channel_zone(row, rect, pos))
            if row[0] == "track":
                o = self.ed.owners[row[1]]
                t = o.tracks[row[2]]
                for s in t.strips:
                    r = self.clip_rect(rect, s)
                    grab = theme.px(5)
                    if not r.adjusted(-grab, 0, grab, 0).contains(pos):
                        continue
                    if pos.y() < r.top() + theme.px(7):
                        if abs(pos.x() - self.X(s.start + s.bin)) < theme.px(6):
                            return ("clip", row, s, "bin")
                        if abs(pos.x() - self.X(s.end - s.bout)) < theme.px(6):
                            return ("clip", row, s, "bout")
                    if abs(pos.x() - r.left()) <= grab:
                        return ("clip", row, s, "left")
                    if abs(pos.x() - r.right()) <= grab:
                        return ("clip", row, s, "right")
                    return ("clip", row, s, "body")
            if row[0] == "action":
                o = self.ed.owners[row[1]]
                if o.arange and self.X(o.arange[0]) <= pos.x() <= self.X(o.arange[1]):
                    return ("action", row, None, "body")
            return ("empty", row, None, None)
        return ("empty", None, None, None)

    def _switch_rects(self, rect):
        s = theme.px(18)
        y = rect.center().y() - s / 2
        x = self.cw - theme.px(4) - 3 * (s + theme.px(2))
        return {k: QtCore.QRectF(x + i * (s + theme.px(2)), y, s, s) for i, k in enumerate(("solo", "mute", "lock"))}

    def _channel_zone(self, row, rect, pos):
        if row[0] == "track":
            for k, r in self._switch_rects(rect).items():
                if r.contains(pos):
                    return k
        return "name"

    # painting
    def paintEvent(self, _ev):
        p = QtGui.QPainter(self)
        try:
            self._paint(p)
        except Exception:
            bridge.log("NLA paint:\n" + traceback.format_exc(), "ERROR")
        finally:
            p.end()

    def _paint(self, p):
        if not self._framed and self.width() > self.cw + 50:
            self._framed = True
            self.frame_all()
        W, H = self.width(), self.height()
        p.fillRect(self.rect(), QtGui.QColor("#242424"))
        f = p.font()
        f.setPixelSize(theme.fs(11))
        p.setFont(f)
        fm = QtGui.QFontMetrics(f)
        ed = self.ed
        drag = self._drag
        # rows
        for row, rect in self.row_rects():
            if rect.bottom() < self.rh or rect.top() > H:
                continue
            kind = row[0]
            o = ed.owners[row[1]]
            bg = {"owner": "#303540", "action": "#2b2a26"}.get(kind, "#282828")
            p.fillRect(rect, QtGui.QColor(bg))
            if kind == "track" and (o.tracks[row[2]].select or o.tracks[row[2]].active):
                p.fillRect(rect, QtGui.QColor(90, 140, 210, 55 if o.tracks[row[2]].active else 35))
            p.setPen(QtGui.QColor(0, 0, 0, 90))
            p.drawLine(rect.bottomLeft(), rect.bottomRight())
            # channel column
            crect = QtCore.QRectF(0, rect.top(), self.cw, rect.height())
            if kind == "owner":
                p.fillRect(crect, QtGui.QColor("#3a4150"))
                p.setPen(QtGui.QColor("#e6e6e6"))
                ff = QtGui.QFont(f)
                ff.setBold(True)
                p.setFont(ff)
                txt = o.label + ("   (tweaking)" if o.tweak else "")
                p.drawText(crect.adjusted(theme.px(6), 0, -4, 0), QtCore.Qt.AlignVCenter, fm.elidedText(
                    txt, QtCore.Qt.ElideRight, int(self.cw - theme.px(10))))
                p.setFont(f)
            elif kind == "action":
                p.fillRect(crect, QtGui.QColor("#3d3424"))
                p.setPen(QtGui.QColor("#e2b072"))
                txt = (o.action or "<No Action>") + ("  [tweak]" if o.tweak else "")
                p.drawText(crect.adjusted(theme.px(18), 0, -4, 0), QtCore.Qt.AlignVCenter,
                           fm.elidedText(txt, QtCore.Qt.ElideRight, int(self.cw - theme.px(24))))
            else:
                t = o.tracks[row[2]]
                if t.select or t.active:
                    p.fillRect(crect, QtGui.QColor("#40618c" if t.active else "#35506f"))
                    p.fillRect(QtCore.QRectF(0, rect.top(), theme.px(3), rect.height()), QtGui.QColor("#7fb0e8"))
                p.setPen(QtGui.QColor("#8a8a8a" if t.mute else "#dcdcdc"))
                sw = self._switch_rects(rect)
                p.drawText(QtCore.QRectF(theme.px(18), rect.top(), sw["solo"].left() - theme.px(20), rect.height()),
                           QtCore.Qt.AlignVCenter, fm.elidedText(t.name, QtCore.Qt.ElideRight,
                                                                 int(sw["solo"].left() - theme.px(22))))
                for k, r in sw.items():
                    on = {"solo": t.solo, "mute": not t.mute, "lock": t.lock}[k]
                    col = {"solo": "#f0c040", "mute": "#9fd36a", "lock": "#e07a5a"}[k]
                    p.setPen(QtCore.Qt.NoPen)
                    p.setBrush(QtGui.QColor(col) if on else QtGui.QColor("#3a3a3a"))
                    p.drawRoundedRect(r, 3, 3)
                    p.setPen(QtGui.QColor("#111" if on else "#9a9a9a"))
                    p.drawText(r, QtCore.Qt.AlignCenter, {"solo": "★", "mute": "✓", "lock": "🔒"}[k]
                               if k != "lock" else "L")
            # clips
            p.save()
            p.setClipRect(QtCore.QRectF(self.cw, self.rh, W - self.cw, H - self.rh))
            if kind == "action" and o.arange:
                r = QtCore.QRectF(self.X(o.arange[0]), rect.top() + theme.px(4),
                                  max(2.0, (o.arange[1] - o.arange[0]) * self.ppf), rect.height() - theme.px(8))
                col = QtGui.QColor(TWEAK_COLOR if o.tweak else ACTION_COLOR)
                col.setAlpha(150)
                p.setPen(QtGui.QPen(col.lighter(130), 1))
                p.setBrush(col)
                p.drawRoundedRect(r, 3, 3)
                p.setPen(QtGui.QColor("#1b1b1b"))
                p.drawText(r.adjusted(4, 0, -2, 0), QtCore.Qt.AlignVCenter,
                           fm.elidedText(f"{o.action}  (active action)", QtCore.Qt.ElideRight, int(r.width() - 6)))
            elif kind == "track":
                t = o.tracks[row[2]]
                self._paint_holds(p, rect, t)
                for s in t.strips:
                    self._paint_clip(p, fm, rect, o, t, s, drag)
            p.restore()
        # ghosts of a drag
        if drag and drag.get("mode") in ("move", "edge", "blend") and drag.get("ghosts"):
            p.save()
            p.setClipRect(QtCore.QRectF(self.cw, self.rh, W - self.cw, H - self.rh))
            p.setPen(QtGui.QPen(QtGui.QColor("#ffffff"), 1, QtCore.Qt.DashLine))
            p.setBrush(QtGui.QColor(255, 255, 255, 40))
            for g in drag["ghosts"]:
                p.drawRoundedRect(g, 3, 3)
            p.restore()
        if drag and drag.get("mode") == "box":
            p.setPen(QtGui.QPen(QtGui.QColor("#ffffff"), 1, QtCore.Qt.DashLine))
            p.setBrush(QtGui.QColor(120, 170, 255, 40))
            p.drawRect(QtCore.QRectF(drag["start"], drag["now"]).normalized())
        # ruler
        p.fillRect(QtCore.QRectF(0, 0, W, self.rh), QtGui.QColor("#1e1e1e"))
        p.fillRect(QtCore.QRectF(0, 0, self.cw, self.rh), QtGui.QColor("#1b1b1b"))
        p.setPen(QtGui.QColor("#9a9a9a"))
        p.drawText(QtCore.QRectF(theme.px(6), 0, self.cw, self.rh), QtCore.Qt.AlignVCenter, "Tracks")
        step = max(1.0, nice_step(1.0 / max(self.ppf, 1e-6), theme.px(70)))
        v = math.floor(self.F(self.cw) / step) * step
        p.save()
        p.setClipRect(QtCore.QRectF(self.cw, 0, W - self.cw, H))
        while self.X(v) < W:
            x = self.X(v)
            p.setPen(QtGui.QColor(255, 255, 255, 16))
            p.drawLine(QtCore.QPointF(x, self.rh), QtCore.QPointF(x, H))
            p.setPen(QtGui.QColor("#8c8c8c"))
            p.drawText(QtCore.QPointF(x + 2, self.rh - theme.px(5)), f"{v:g}")
            v += step
        sc = bpy.context.scene
        p.fillRect(QtCore.QRectF(self.cw, self.rh, self.X(sc.frame_start) - self.cw, H), QtGui.QColor(0, 0, 0, 50))
        p.fillRect(QtCore.QRectF(self.X(sc.frame_end), self.rh, W, H), QtGui.QColor(0, 0, 0, 50))
        x = self.X(sc.frame_current)
        p.setPen(QtGui.QPen(QtGui.QColor("#e04a4a"), 2))
        p.drawLine(QtCore.QPointF(x, 0), QtCore.QPointF(x, H))
        lab = str(sc.frame_current)
        tw = fm.horizontalAdvance(lab) + theme.px(8)
        p.fillRect(QtCore.QRectF(x - tw / 2, 0, tw, self.rh - 2), QtGui.QColor("#e04a4a"))
        p.setPen(QtGui.QColor("#ffffff"))
        p.drawText(QtCore.QRectF(x - tw / 2, 0, tw, self.rh - 2), QtCore.Qt.AlignCenter, lab)
        p.restore()
        p.setPen(QtGui.QColor("#111"))
        p.drawLine(QtCore.QPointF(self.cw, 0), QtCore.QPointF(self.cw, H))
        if not ed.rows:
            p.setPen(QtGui.QColor("#888"))
            p.drawText(QtCore.QRectF(self.cw, self.rh, W - self.cw, H - self.rh), QtCore.Qt.AlignCenter,
                       "Select an object – animate it, then Push Down its action to make a clip.")

    def _paint_holds(self, p, rect, t):
        """Where a clip keeps acting outside its frames (Extrapolation Hold / Hold Forward): a shaded band –
        on an upper track it covers the tracks below there."""
        strips = sorted((s for s in t.strips if not s.mute), key=lambda s: s.start)
        if t.mute or not strips:
            return
        top, h = rect.top() + theme.px(7), rect.height() - theme.px(14)
        far = self.F(self.width()) + 1
        for i, s in enumerate(strips):
            nxt = strips[i + 1].start if i + 1 < len(strips) else far
            spans = []
            if s.extrap in ("HOLD", "HOLD_FORWARD") and nxt > s.end:
                spans.append((s.end, nxt))
            if s.extrap == "HOLD" and i == 0:
                spans.append((min(self.F(self.cw) - 1, s.start), s.start))
            for a, b in spans:
                x0, x1 = self.X(a), self.X(b)
                if x1 - x0 < 1:
                    continue
                r = QtCore.QRectF(x0, top, x1 - x0, h)
                p.fillRect(r, QtGui.QColor(120, 160, 220, 38))
                p.fillRect(r, QtGui.QBrush(QtGui.QColor(160, 190, 240, 45), QtCore.Qt.FDiagPattern))

    def _paint_clip(self, p, fm, rect, o, t, s, drag):
        r = self.clip_rect(rect, s)
        tweak = o.tweak_strip == (t.name, s.name)
        if s.type == "TRANSITION":
            base = QtGui.QColor(TRANS_COLOR)
        elif s.type == "META":
            base = QtGui.QColor(META_COLOR)
        elif s.blend in ("ADD", "SUBTRACT", "MULTIPLY", "COMBINE"):
            base = QtGui.QColor(ADD_COLOR)
        else:
            base = QtGui.QColor(CLIP_COLOR)
        if s.mute or t.mute:
            base = QtGui.QColor(MUTED_COLOR)
        if s.select:
            base = base.lighter(135)
        grad = QtGui.QLinearGradient(r.topLeft(), r.bottomLeft())
        grad.setColorAt(0, base.lighter(118))
        grad.setColorAt(1, base.darker(112))
        border = QtGui.QColor(TWEAK_COLOR if tweak else ("#ffffff" if s.select else "#1a1a1a"))
        p.setPen(QtGui.QPen(border, 2 if (tweak or s.select) else 1))
        p.setBrush(QtGui.QBrush(grad))
        p.drawRoundedRect(r, 4, 4)
        if s.mute or t.mute:
            p.setBrush(QtGui.QBrush(QtGui.QColor(0, 0, 0, 70), QtCore.Qt.BDiagPattern))
            p.setPen(QtCore.Qt.NoPen)
            p.drawRoundedRect(r, 4, 4)
        # blend ramps
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(QtGui.QColor(0, 0, 0, 80))
        if s.bin > 0:
            x = self.X(s.start + s.bin)
            p.drawPolygon(QtGui.QPolygonF([r.topLeft(), QtCore.QPointF(x, r.top()), r.bottomLeft()]))
        if s.bout > 0:
            x = self.X(s.end - s.bout)
            p.drawPolygon(QtGui.QPolygonF([QtCore.QPointF(x, r.top()), r.topRight(), r.bottomRight()]))
        # repeat dividers
        if s.repeat > 1.0001 and s.type == "CLIP":
            one = (s.end - s.start) / s.repeat
            p.setPen(QtGui.QPen(QtGui.QColor(255, 255, 255, 110), 1, QtCore.Qt.DashLine))
            k = 1
            while k < s.repeat - 1e-4:
                x = self.X(s.start + one * k)
                p.drawLine(QtCore.QPointF(x, r.top() + 2), QtCore.QPointF(x, r.bottom() - 2))
                k += 1
        # blend handles (top corners)
        hs = theme.px(5)
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(QtGui.QColor("#f2f2f2") if s.select else QtGui.QColor(255, 255, 255, 120))
        for x, left in ((self.X(s.start + s.bin), True), (self.X(s.end - s.bout), False)):
            tri = [QtCore.QPointF(x, r.top()), QtCore.QPointF(x + (hs if left else -hs), r.top()),
                   QtCore.QPointF(x, r.top() + hs)]
            p.drawPolygon(QtGui.QPolygonF(tri))
        # text
        p.setPen(QtGui.QColor("#101010") if not (s.mute or t.mute) else QtGui.QColor("#cfcfcf"))
        line = s.name
        if s.action and s.action != s.name:
            line += f"  · {s.action}"
        extra = []
        if s.blend != "REPLACE":
            extra.append(s.blend.title())
        if abs(s.scale - 1) > 1e-4:
            extra.append(f"×{s.scale:.3g}")
        if s.repeat > 1.0001:
            extra.append(f"loop {s.repeat:.3g}")
        if s.reverse:
            extra.append("reversed")
        if s.anim_infl and 0 <= s.influence < 0.999:       # the influence only counts when animated
            extra.append(f"{s.influence * 100:.0f} %")
        if tweak:
            extra.append("TWEAK")
        if extra:
            line += "   [" + ", ".join(extra) + "]"
        p.drawText(r.adjusted(theme.px(6), 0, -3, 0), QtCore.Qt.AlignVCenter,
                   fm.elidedText(line, QtCore.Qt.ElideRight, int(max(0, r.width() - theme.px(9)))))

    # mouse
    def mousePressEvent(self, ev):
        self.setFocus()
        pos = ev.position()
        if ev.button() == QtCore.Qt.MiddleButton or (ev.button() == QtCore.Qt.LeftButton
                                                     and ev.modifiers() & QtCore.Qt.AltModifier
                                                     and pos.x() > self.cw and self.hit(pos)[0] == "empty"):
            self._drag = {"mode": "pan", "start": pos, "f0": self.f0, "scroll": self.scroll}
            return
        if ev.button() == QtCore.Qt.RightButton:
            self._context_menu(pos, ev.globalPosition().toPoint())
            return
        if ev.button() != QtCore.Qt.LeftButton:
            return
        kind, row, s, zone = self.hit(pos)
        shift = bool(ev.modifiers() & QtCore.Qt.ShiftModifier)
        ctrl = bool(ev.modifiers() & QtCore.Qt.ControlModifier)
        if kind == "ruler":
            self._drag = {"mode": "frame"}
            self._set_frame(pos)
            return
        if kind == "channel":
            o = self.ed.owners[row[1]]
            if row[0] == "track":
                t = o.tracks[row[2]]
                if zone in ("solo", "mute", "lock"):
                    self.ed.set_track(o.label, t.name, **{zone: not {"solo": t.solo, "mute": t.mute,
                                                                     "lock": t.lock}[zone]})
                else:
                    self.ed.pick_track(o.label, t.name, add=shift)
            else:
                self.ed.pick_owner(o.label)
            return
        if kind == "clip":
            o = self.ed.owners[row[1]]
            t = o.tracks[row[2]]
            if shift and zone == "body":
                self.ed.select(o.label, t.name, s.name, add=True, toggle=True)
                return
            if not s.select:
                self.ed.select(o.label, t.name, s.name, add=shift)
            gen = bridge.Flags.reload_count
            if zone == "body":
                self._drag = {"mode": "move", "start": pos, "gen": gen, "row": row, "moved": False, "ghosts": [],
                              "clip": (o.label, t.name, s.name), "shift": shift}
            elif zone in ("left", "right"):
                how = "scale" if ctrl else ("repeat" if shift else "trim")
                self._drag = {"mode": "edge", "start": pos, "gen": gen, "row": row, "strip": s.name,
                              "track": t.name, "owner": o.label, "side": zone, "how": how, "moved": False,
                              "ghosts": []}
            else:
                self._drag = {"mode": "blend", "start": pos, "gen": gen, "row": row, "strip": s.name,
                              "track": t.name, "owner": o.label, "side": zone, "moved": False, "ghosts": []}
            return
        # empty space: a click picks the track of that row, a drag box-selects clips
        self._drag = {"mode": "box", "start": pos, "now": pos, "add": shift, "row": row}

    def _set_frame(self, pos):
        f = int(round(self.F(pos.x())))
        sc = bpy.context.scene
        if f != sc.frame_current:
            try:
                sc.frame_set(f)
            except Exception:
                sc.frame_current = f
            try:
                self.ed.hub.frame_changed.emit(f)
            except Exception:
                pass
        self.update()

    def _snap(self, df, ev):
        return df if ev.modifiers() & QtCore.Qt.AltModifier else round(df)

    def mouseMoveEvent(self, ev):
        d = self._drag
        pos = ev.position()
        if d is None:
            kind, row, s, zone = self.hit(pos)
            cur = QtCore.Qt.ArrowCursor
            if kind == "clip":
                cur = {"left": QtCore.Qt.SizeHorCursor, "right": QtCore.Qt.SizeHorCursor,
                       "bin": QtCore.Qt.SplitHCursor, "bout": QtCore.Qt.SplitHCursor}.get(zone,
                                                                                         QtCore.Qt.OpenHandCursor)
            self.setCursor(cur)
            return
        mode = d["mode"]
        if mode == "pan":
            self.f0 = d["f0"] - (pos.x() - d["start"].x()) / self.ppf
            self.scroll = max(0, min(max(0, self.content_height() - (self.height() - self.rh)),
                                     d["scroll"] - (pos.y() - d["start"].y())))
            self.update()
            return
        if mode == "frame":
            self._set_frame(pos)
            return
        if mode == "box":
            d["now"] = pos
            self.update()
            return
        if d.get("gen") != bridge.Flags.reload_count:      # an undo freed the strips under the drag
            self._drag = None
            self.ed.refresh(force=True)
            return
        df = self._snap((pos.x() - d["start"].x()) / self.ppf, ev)
        d["moved"] = d["moved"] or abs(pos.x() - d["start"].x()) > 2 or abs(pos.y() - d["start"].y()) > 4
        d["df"] = df
        ghosts = []
        rects = dict((tuple(row), rect) for row, rect in self.row_rects())
        if mode == "move":
            drow = self._row_offset(d["row"], pos)
            d["drow"] = drow
            for (oi, ti, s) in self.ed.selected_copies():
                row = ("track", oi, ti + drow)
                rect = rects.get(row)
                if rect is None:
                    continue
                g = self.clip_rect(rect, s)
                g.translate(df * self.ppf, 0)
                ghosts.append(g)
        else:
            o = self.ed.owner_by_label(d["owner"])
            if o is not None:
                for ti, t in enumerate(o.tracks):
                    if t.name != d["track"]:
                        continue
                    for s in t.strips:
                        if s.name != d["strip"]:
                            continue
                        rect = rects.get(("track", self.ed.owners.index(o), ti))
                        if rect is None:
                            break
                        g = self.clip_rect(rect, s)
                        if mode == "edge":
                            if d["side"] == "left":
                                g.setLeft(g.left() + df * self.ppf)
                            else:
                                g.setRight(g.right() + df * self.ppf)
                        else:
                            x = self.X(s.start + s.bin + df) if d["side"] == "bin" else self.X(s.end - s.bout + df)
                            g = QtCore.QRectF(min(x, g.left() if d["side"] == "bin" else g.right()), g.top(),
                                              abs(x - (g.left() if d["side"] == "bin" else g.right())), g.height())
                        ghosts.append(g)
        d["ghosts"] = ghosts
        self.update()

    def _row_offset(self, row, pos):
        """How many tracks of the same object the mouse is above (−) / below (+) the grabbed one."""
        for r, rect in self.row_rects():
            if rect.top() <= pos.y() < rect.bottom():
                if r[0] == "track" and r[1] == row[1]:
                    return r[2] - row[2]
                break
        return 0

    def mouseReleaseEvent(self, ev):
        d = self._drag
        self._drag = None
        if d is None:
            return
        mode = d["mode"]
        if mode == "box":
            r = QtCore.QRectF(d["start"], d["now"]).normalized()
            if r.width() <= 3 and r.height() <= 3:          # a click: pick the track (Shift: add / toggle)
                row = d.get("row")
                if row and row[0] == "track":
                    o = self.ed.owners[row[1]]
                    self.ed.pick_track(o.label, o.tracks[row[2]].name, add=d.get("add"))
                elif not d.get("add"):
                    self.ed.deselect_all()
                return
            if not d.get("add"):
                self.ed.deselect_all(refresh=False)
            hits = []
            for row, rect in self.row_rects():
                if row[0] != "track":
                    continue
                o = self.ed.owners[row[1]]
                t = o.tracks[row[2]]
                for s in t.strips:
                    if self.clip_rect(rect, s).intersects(r):
                        hits.append((o.label, t.name, s.name))
            self.ed.select_many(hits, add=True)
            return
        if mode == "move" and not d.get("moved") and not d.get("shift") and d.get("clip") \
                and d.get("gen") == bridge.Flags.reload_count:
            self.ed.select(*d["clip"])          # a click (no drag) on one of several selected clips picks just it
            return
        if mode in ("pan", "frame") or not d.get("moved") or d.get("gen") != bridge.Flags.reload_count:
            self.update()
            return
        df = d.get("df", 0)
        if mode == "move":
            self.ed.move_selected(df, d.get("drow", 0))
        elif mode == "edge":
            self.ed.edge_edit(d["owner"], d["track"], d["strip"], d["side"], d["how"], df)
        elif mode == "blend":
            s = self.ed.copy_of(d["owner"], d["track"], d["strip"])
            if s is not None:
                if d["side"] == "bin":
                    self.ed.set_strip(d["owner"], d["track"], d["strip"], blend_in=max(0.0, s.bin + df))
                else:
                    self.ed.set_strip(d["owner"], d["track"], d["strip"], blend_out=max(0.0, s.bout - df))

    def mouseDoubleClickEvent(self, ev):
        kind, row, s, zone = self.hit(ev.position())
        if kind == "clip":
            o = self.ed.owners[row[1]]
            t = o.tracks[row[2]]
            self.ed.select(o.label, t.name, s.name)
            self.ed.tweak(True)
        elif kind == "channel" and row and row[0] == "track" and zone == "name":
            o = self.ed.owners[row[1]]
            t = o.tracks[row[2]]
            name, ok = QtWidgets.QInputDialog.getText(self, "Rename Track", "Track name:", text=t.name)
            if ok and name.strip():
                self.ed.set_track(o.label, t.name, name=name.strip())
        elif kind == "action":
            self.ed.tweak(False)

    def wheelEvent(self, ev):
        dy = ev.angleDelta().y() / 120.0
        pos = ev.position()
        if ev.modifiers() & QtCore.Qt.ShiftModifier or pos.x() < self.cw:
            self.scroll = max(0, min(max(0, self.content_height() - (self.height() - self.rh)),
                                     self.scroll - dy * theme.px(40)))
        else:
            f = self.F(max(pos.x(), self.cw))
            self.ppf = max(0.05, min(200.0, self.ppf * (1.18 ** dy)))
            self.f0 = f - (max(pos.x(), self.cw) - self.cw) / self.ppf
        self.update()

    def event(self, ev):
        if ev.type() == QtCore.QEvent.ShortcutOverride and self.ed.owns_key(ev):
            ev.accept()
            return True
        if ev.type() == QtCore.QEvent.KeyPress and not self._drag and self.ed.handle_key(ev):
            return True                   # before Qt's Tab focus change
        return super().event(ev)

    def keyPressEvent(self, ev):
        if ev.key() == QtCore.Qt.Key_Escape and self._drag:
            self._drag = None
            self.update()
            return
        if not self.ed.handle_key(ev):
            super().keyPressEvent(ev)

    def _context_menu(self, pos, gpos):
        kind, row, s, zone = self.hit(pos)
        if kind == "clip":
            o = self.ed.owners[row[1]]
            t = o.tracks[row[2]]
            if not s.select:
                self.ed.select(o.label, t.name, s.name)
        m = self.build_context_menu()
        m.exec(gpos)
        m.deleteLater()

    def build_context_menu(self):
        """The right-click menu (every item has its Python tooltip)."""
        m = QtWidgets.QMenu(self)
        ed = self.ed

        def add(menu, text, fn, py):
            a = menu.addAction(text, fn)
            pytips.tag(a, PY + py)
            return a

        add(m, "Tweak (edit the clip's action)", lambda: ed.tweak(True), "nla.tweak(True)")
        add(m, "Stop Tweaking", lambda: ed.tweak(False), "nla.tweak(False)")
        m.addSeparator()
        add(m, "Duplicate", ed.duplicate_selected, "nla.duplicate_selected()")
        add(m, "Split at Current Frame", ed.split_selected, "nla.split_selected()")
        add(m, "Delete", ed.delete_selected, "nla.delete_selected()")
        add(m, "Mute / Unmute", lambda: ed.mute_selected(None), "nla.mute_selected(None)   # True / False / None = toggle")
        m.addSeparator()
        bm = m.addMenu("Blend Mode")
        for bid, label in BLEND_TYPES:
            add(bm, label, lambda b=bid: ed.set_selected(blend_type=b), f"nla.set_selected(blend_type={bid!r})")
        em = m.addMenu("Extrapolation")
        for eid, label in EXTRAPOLATIONS:
            add(em, label, lambda e=eid: ed.set_selected(extrapolation=e), f"nla.set_selected(extrapolation={eid!r})")
        add(m, "Sync Action Length", ed.sync_length, "nla.sync_length()")
        add(m, "Clips Play Only in Their Own Range", lambda: ed.only_own_range(), "nla.only_own_range()")
        for text, op, msg, kw in (("Apply Scale", "apply_scale", "Apply Clip Scale", {}),
                                  ("Clear Scale", "clear_scale", "Clear Clip Scale", {}),
                                  ("Snap to Frames", "snap", "Snap Clips", {"type": "NEAREST_FRAME"}),
                                  ("Add Transition", "transition_add", "Add Transition", {}),
                                  ("Make Meta Clip", "meta_add", "Add Meta Clip", {}),
                                  ("Swap Clips", "swap", "Swap Clips", {})):
            extra = "".join(f", {k}={v!r}" for k, v in kw.items())
            add(m, text, lambda o=op, g=msg, k=kw: ed.nla_op(o, g, **k), f"nla.nla_op({op!r}, {msg!r}{extra})")
        m.addSeparator()
        add(m, "Frame All", self.frame_all, "nla.frame_all()")
        return m

    def qtshell_python_at(self, _w, pos):
        """Python tooltip of what a click there does – with the real names of this scene."""
        try:
            kind, row, s, zone = self.hit(QtCore.QPointF(pos))
        except Exception:
            return None
        ed = self.ed
        if kind == "ruler":
            f = int(round(self.F(pos.x())))
            return ("Set the current frame", f"import bpy\nbpy.context.scene.frame_set({f})")
        if row is None:
            return None
        o = ed.owners[row[1]]
        if kind == "clip":
            t = o.tracks[row[2]]
            return (f"Clip {s.name}", PY + f"nla.select({o.label!r}, {t.name!r}, {s.name!r})")
        if row[0] == "track":
            t = o.tracks[row[2]]
            if kind == "channel" and zone in ("solo", "mute", "lock"):
                now = {"solo": t.solo, "mute": t.mute, "lock": t.lock}[zone]
                return (f"{zone.title()} the track", PY + f"nla.set_track({o.label!r}, {t.name!r}, {zone}={not now})")
            return (f"Track {t.name}", PY + f"nla.pick_track({o.label!r}, {t.name!r})")
        if row[0] == "action":
            if o.action:
                return ("Push Down: the active action becomes a clip", PY + f"nla.push_down({o.label!r})")
            return None
        return (f"{o.label}", PY + f"nla.pick_owner({o.label!r})")


# ---------------------------------------------------------------- the editor
class NlaEditor(QtWidgets.QWidget):
    """The Nonlinear Animation dock (Window → Nonlinear Animation)."""

    def __init__(self, hub, parent=None):
        super().__init__(parent)
        self.hub = hub
        self.only_selected = True
        self.owners = []
        self.rows = []
        self._sig = None
        self._filling = False
        self.setStyleSheet(theme.hover_qss() + theme.field_hover_qss())
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(self._build_bar())
        split = QtWidgets.QSplitter(QtCore.Qt.Horizontal, self)
        self.view = NlaView(self, split)
        split.addWidget(self.view)
        self.props_scroll = QtWidgets.QScrollArea(split)
        self.props_scroll.setWidgetResizable(True)
        self.props_scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
        self.props_scroll.setWidget(self._build_props())
        split.addWidget(self.props_scroll)
        split.setStretchFactor(0, 1)
        split.setSizes([theme.px(760), theme.px(260)])
        lay.addWidget(split, 1)
        self.status = QtWidgets.QLabel("", self)
        self.status.setStyleSheet("color: #9a9a9a; padding: 1px 6px;")
        lay.addWidget(self.status)
        hub.data_changed.connect(self._changed)
        hub.selection_changed.connect(self._changed)
        hub.frame_changed.connect(lambda _f: self.view.update() if self.isVisible() else None)
        hub.file_loaded.connect(lambda: self.refresh(force=True))
        if hasattr(hub, "undo_done"):
            hub.undo_done.connect(lambda: self.refresh(force=True))

    # --- building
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
            pytips.tag(b, PY + py)
            b.clicked.connect(fn)
            row.addWidget(b)
            return b

        def sep():
            f = QtWidgets.QFrame(bar)
            f.setFrameShape(QtWidgets.QFrame.VLine)
            row.addWidget(f)

        self.only_btn = btn("◉ Only Selected", "Only the selected objects (their data and shape keys too); off: "
                            "every animated object of the scene", lambda on: self.set_only_selected(on),
                            "nla.set_only_selected(False)", True)
        self.only_btn.setChecked(True)
        sep()
        self.push_btn = btn("⤓ Push Down", "Make the active action a clip on a new track (Blender's Push Down / Maya: create a "
            "clip from the animation)", lambda: self.push_down(), "nla.push_down()")
        self.add_clip_btn = btn("+ Clip ▾", "Add an action as a clip at the current frame (on the picked track, or "
                                "a new one)", lambda: self._add_clip_menu(), "nla.add_clip()")
        self.add_track_btn = btn("+ Track", "Add a track above the picked one (or on top)", lambda: self.add_track(),
            "nla.add_track()")
        self.add_layer_btn = btn("+ Layer", "Maya's Animation Layer: a new additive track with an empty action, opened for keying "
            "(Tweak) – keys you set now go into the layer", lambda: self.add_layer(), "nla.add_layer()")
        sep()
        self.tweak_btn = btn("✎ Tweak", "Edit the picked clip's action (Blender's tweak mode) – keys go into "
                             "that action; click again to stop", lambda on: self.tweak(on), "nla.tweak(True)", True)
        keymap.tip(self.tweak_btn, "Tweak – edit the picked clip's action ({nla.tweak}); keys go into it")
        b = btn("Split", "", lambda: self.split_selected(), "nla.split_selected()")
        keymap.tip(b, "Split the selected clips at the current frame ({nla.split})")
        b = btn("Duplicate", "", lambda: self.duplicate_selected(), "nla.duplicate_selected()")
        keymap.tip(b, "Duplicate the selected clips ({nla.duplicate})")
        b = btn("Delete", "", lambda: self.delete_selected(), "nla.delete_selected()")
        keymap.tip(b, "Delete the selected clips ({nla.delete}); the picked empty track when no clip is selected")
        b = btn("Mute", "", lambda: self.mute_selected(None), "nla.mute_selected(True)")
        keymap.tip(b, "Mute / unmute the selected clips ({nla.mute})")
        btn("⇥ Own Range", "Clips on upper tracks play only in their own frames (Extrapolation Nothing, like Maya's "
            "Time Editor).\nBlender's Hold keeps the first clip of every track holding its pose over the whole "
            "timeline – the shaded band after / before a clip – so an upper track covers all tracks below it.",
            lambda: self.only_own_range(), "nla.only_own_range()")
        sep()
        b = btn("⤢", "", lambda: self.view.frame_all(), "nla.frame_all()")
        keymap.tip(b, "Frame all clips ({nla.frame})")
        self.count = QtWidgets.QLabel("", bar)
        self.count.setStyleSheet("color: #9a9a9a;")
        row.addWidget(self.count)
        row.addStretch(1)
        return hscroll.wrap(bar, self)

    def _build_props(self):
        w = QtWidgets.QWidget(self)
        lay = QtWidgets.QVBoxLayout(w)
        lay.setContentsMargins(theme.px(6), theme.px(4), theme.px(6), theme.px(4))
        self.title = QtWidgets.QLabel("–", w)
        self.title.setStyleSheet("font-weight: bold;")
        self.title.setWordWrap(True)
        lay.addWidget(self.title)
        self.clip_box = QtWidgets.QGroupBox("Clip", w)
        g = QtWidgets.QFormLayout(self.clip_box)
        g.setLabelAlignment(QtCore.Qt.AlignRight)
        self.f = {}

        def spin(key, label, lo, hi, dec=2, step=1.0, tip=""):
            s = QtWidgets.QDoubleSpinBox(self.clip_box)
            s.setRange(lo, hi)
            s.setDecimals(dec)
            s.setSingleStep(step)
            s.setKeyboardTracking(False)
            s.setToolTip(tip)
            s.valueChanged.connect(lambda v, k=key: self._prop_changed(k, v))
            pytips.tag(s, PY + f"nla.set_selected({key}={s.value()!r})")
            g.addRow(label, s)
            self.f[key] = s
            return s

        def check(key, label, tip):
            c = QtWidgets.QCheckBox(label, self.clip_box)
            c.setToolTip(tip)
            c.toggled.connect(lambda on, k=key: self._prop_changed(k, on))
            pytips.tag(c, PY + f"nla.set_selected({key}=True)")
            g.addRow("", c)
            self.f[key] = c

        def combo(key, label, items, tip):
            c = QtWidgets.QComboBox(self.clip_box)
            for v, t in items:
                c.addItem(t, v)
            c.setToolTip(tip)
            c.activated.connect(lambda _i, k=key, cb=c: self._prop_changed(k, cb.currentData()))
            pytips.tag(c, PY + f"nla.set_selected({key}={items[0][0]!r})")
            g.addRow(label, c)
            self.f[key] = c

        self.name_edit = QtWidgets.QLineEdit(self.clip_box)
        self.name_edit.setToolTip("Clip name")
        self.name_edit.editingFinished.connect(lambda: self._prop_changed("name", self.name_edit.text()))
        pytips.tag(self.name_edit, PY + "nla.set_strip(name='Walk')   # the picked clip")
        g.addRow("Name", self.name_edit)
        self.action_combo = QtWidgets.QComboBox(self.clip_box)
        self.action_combo.setToolTip("The action the clip plays")
        self.action_combo.activated.connect(lambda _i: self._prop_changed("action", self.action_combo.currentData()))
        pytips.tag(self.action_combo, PY + "nla.set_strip(action=None)   # the picked clip")
        g.addRow("Action", self.action_combo)
        spin("frame_start", "Start", -1e6, 1e6, tip="First frame of the clip (moves it)")
        spin("frame_end", "End", -1e6, 1e6, tip="Last frame of the clip (changes the played part of the action)")
        spin("action_frame_start", "Action Start", -1e6, 1e6, tip="First frame of the action the clip plays (trim)")
        spin("action_frame_end", "Action End", -1e6, 1e6, tip="Last frame of the action the clip plays (trim)")
        spin("scale", "Scale", 0.001, 1000, 3, 0.1, "Speed: 2 = twice as long (Maya: Scale)")
        spin("repeat", "Repeat", 0.1, 1000, 2, 1.0, "How many times the action plays (Maya: Loop)")
        spin("blend_in", "Blend In", 0, 1e6, tip="Frames to fade in (the ramp at the start)")
        spin("blend_out", "Blend Out", 0, 1e6, tip="Frames to fade out (the ramp at the end)")
        check("use_auto_blend", "Auto Blend In / Out", "Blend in / out from the overlap with the clips of other tracks")
        combo("blend_type", "Blend", BLEND_TYPES, "How the clip combines with the tracks below (Maya: layer mode)")
        combo("extrapolation", "Extrapolation", EXTRAPOLATIONS, "What the clip does outside its frames")
        spin("influence", "Influence", 0, 1, 3, 0.05, "Weight of the clip (needs Animated Influence to be keyed)")
        check("use_animated_influence", "Animated Influence", "Influence comes from a keyable curve")
        check("use_reverse", "Reverse", "Play the action backwards")
        check("use_sync_length", "Sync Length", "Update the action range when the action's keys change (Tweak)")
        check("mute", "Mute", "The clip does nothing")
        lay.addWidget(self.clip_box)
        self.track_box = QtWidgets.QGroupBox("Track", w)
        tg = QtWidgets.QFormLayout(self.track_box)
        self.track_name = QtWidgets.QLineEdit(self.track_box)
        self.track_name.editingFinished.connect(self._track_renamed)
        pytips.tag(self.track_name, PY + "nla.set_track(name='Base')   # the picked track")
        tg.addRow("Name", self.track_name)
        self.track_checks = {}
        for k, label in (("mute", "Mute"), ("solo", "Solo"), ("lock", "Lock")):
            c = QtWidgets.QCheckBox(label, self.track_box)
            c.toggled.connect(lambda on, kk=k: self._track_flag(kk, on))
            pytips.tag(c, PY + f"nla.set_track({k}=True)   # the picked track")
            tg.addRow("", c)
            self.track_checks[k] = c
        lay.addWidget(self.track_box)
        self.owner_box = QtWidgets.QGroupBox("Active Action", w)
        og = QtWidgets.QFormLayout(self.owner_box)
        self.owner_action = QtWidgets.QComboBox(self.owner_box)
        self.owner_action.setToolTip("The action evaluated on top of the tracks (Blender's action line)")
        self.owner_action.activated.connect(lambda _i: self.set_action(self._owner_label_now(),
                                                                       self.owner_action.currentData()))
        pytips.tag(self.owner_action, PY + "nla.set_action(action='')   # the picked object")
        og.addRow("Action", self.owner_action)
        self.owner_blend = QtWidgets.QComboBox(self.owner_box)
        for v, t in BLEND_TYPES:
            self.owner_blend.addItem(t, v)
        self.owner_blend.activated.connect(lambda _i: self._owner_prop("action_blend_type",
                                                                       self.owner_blend.currentData()))
        og.addRow("Blend", self.owner_blend)
        self.owner_infl = QtWidgets.QDoubleSpinBox(self.owner_box)
        self.owner_infl.setRange(0, 1)
        self.owner_infl.setDecimals(3)
        self.owner_infl.setSingleStep(0.05)
        self.owner_infl.setKeyboardTracking(False)
        self.owner_infl.valueChanged.connect(lambda v: self._owner_prop("action_influence", v))
        og.addRow("Influence", self.owner_infl)
        self.owner_nla = QtWidgets.QCheckBox("Evaluate the tracks (NLA on)", self.owner_box)
        self.owner_nla.toggled.connect(lambda on: self._owner_prop("use_nla", on))
        og.addRow("", self.owner_nla)
        lay.addWidget(self.owner_box)
        lay.addStretch(1)
        return w

    # --- refresh
    def _changed(self):
        if self.isVisible() and not (self.view._drag and self.view._drag.get("mode") not in ("frame", "pan")):
            QtCore.QTimer.singleShot(0, self, self.refresh)

    def showEvent(self, ev):
        super().showEvent(ev)
        QtCore.QTimer.singleShot(0, self, lambda: self.refresh(force=True))

    def refresh(self, force=False):
        """Reads the tracks and clips again (copies for painting)."""
        try:
            refs = owner_refs(self.only_selected)
            for r in refs:                       # tracks are addressed by name – make the names unique
                ad = anim_data(r)
                if ad is not None and len({t.name for t in ad.nla_tracks}) != len(ad.nla_tracks):
                    dedupe_track_names(ad)
            self.owners = [SOwner(r) for r in refs]
        except Exception:
            bridge.log("NLA:\n" + traceback.format_exc(), "ERROR")
            self.owners = []
        rows = []
        for oi, o in enumerate(self.owners):
            rows.append(("owner", oi, None))
            rows.append(("action", oi, None))
            for ti in range(len(o.tracks)):
                rows.append(("track", oi, ti))
        self.rows = rows
        n = sum(len(t.strips) for o in self.owners for t in o.tracks)
        self.count.setText(f"{len(self.owners)} object{'s' if len(self.owners) != 1 else ''} · "
                           f"{sum(len(o.tracks) for o in self.owners)} tracks · {n} clips")
        tw = any(o.tweak for o in self.owners)
        if self.tweak_btn.isChecked() != tw:
            self.tweak_btn.blockSignals(True)
            self.tweak_btn.setChecked(tw)
            self.tweak_btn.blockSignals(False)
        self._fill_props()
        self._retag()
        self.view.update()

    def owner_by_label(self, label):
        for o in self.owners:
            if o.label == label:
                return o
        return None

    def _names(self):
        return ", ".join(repr(o.label) for o in self.owners) or "none – select an animated object"

    def _need_owner(self, owner):
        """The owner's ref (default: the picked one); LookupError with the listed names when unknown."""
        owner = owner if owner is not None else self._owner_label_now()
        ref = self._ref(owner) if owner is not None else None
        if ref is None or resolve_owner(ref) is None:
            raise LookupError(f"Nonlinear Animation: no object {owner!r} – listed: {self._names()}")
        return owner, ref

    def _need_track(self, owner, track):
        """(owner label, track name, NlaTrack) – default: the picked track."""
        if track is None and owner is None:
            p = self._picked()
            if p:
                owner, track = p[0], p[1]
        owner, ref = self._need_owner(owner)
        ad = anim_data(ref)
        if track is None and ad is not None and ad.nla_tracks.active is not None:
            track = ad.nla_tracks.active.name
        t = ad.nla_tracks.get(track) if (ad is not None and track is not None) else None
        if t is None:
            have = ", ".join(repr(x.name) for x in ad.nla_tracks) if ad is not None else ""
            raise LookupError(f"Nonlinear Animation: {owner!r} has no track {track!r} – tracks: {have or 'none'}")
        return owner, track, t

    def _need_strip(self, owner, track, strip):
        if strip is None and owner is None and track is None:
            sel = self.selected()
            if sel:
                owner, track, strip = sel[-1]
        owner, track, t = self._need_track(owner, track)
        s = t.strips.get(strip) if strip is not None else None
        if s is None:
            have = ", ".join(repr(x.name) for x in t.strips)
            raise LookupError(f"Nonlinear Animation: track {track!r} of {owner!r} has no clip {strip!r} – "
                              f"clips: {have or 'none'}")
        return s

    def _ref(self, owner):
        o = self.owner_by_label(owner) if isinstance(owner, str) else None
        if o is not None:
            return o.ref
        if isinstance(owner, tuple):
            return owner
        ob = bpy.data.objects.get(owner) if isinstance(owner, str) else None
        return ("objects", ob.name) if ob is not None else None

    def copy_of(self, owner, track, strip):
        o = self.owner_by_label(owner)
        if o is None:
            return None
        for t in o.tracks:
            if t.name == track:
                for s in t.strips:
                    if s.name == strip:
                        return s
        return None

    def selected_copies(self):
        """[(owner index, track index, SStrip)] of the selected clips."""
        return [(oi, ti, s) for oi, o in enumerate(self.owners) for ti, t in enumerate(o.tracks)
                for s in t.strips if s.select]

    def selected(self):
        """[(owner, track, clip)] names of the selected clips."""
        return [(self.owners[oi].label, self.owners[oi].tracks[ti].name, s.name) for oi, ti, s in self.selected_copies()]

    def _picked(self):
        """(owner label, track name, strip name or None) of the clip / track the panel shows."""
        sel = self.selected()
        if sel:
            return sel[-1]
        for o in self.owners:
            for t in o.tracks:
                if t.active or t.select:
                    return (o.label, t.name, None)
        return None

    def _owner_label_now(self):
        p = self._picked()
        if p:
            return p[0]
        return self.owners[0].label if self.owners else None

    # --- the panel
    def _fill_props(self):
        self._filling = True
        try:
            p = self._picked()
            s = self.copy_of(*p) if p and p[2] else None
            self.clip_box.setEnabled(s is not None)
            self.track_box.setEnabled(p is not None)
            if p:
                self.title.setText(f"{p[0]}  ›  {p[1]}" + (f"  ›  {p[2]}" if p[2] else ""))
            else:
                self.title.setText("Pick a clip or a track")
            names = sorted(a.name for a in bpy.data.actions)
            if [self.action_combo.itemData(i) for i in range(self.action_combo.count())] != names:
                self.action_combo.clear()
                for n in names:
                    self.action_combo.addItem(n, n)
            if s is not None:
                if not self.name_edit.hasFocus():
                    self.name_edit.setText(s.name)
                self.action_combo.setCurrentIndex(max(0, self.action_combo.findData(s.action)))
                vals = {"frame_start": s.start, "frame_end": s.end, "action_frame_start": s.astart,
                        "action_frame_end": s.aend, "scale": s.scale, "repeat": s.repeat, "blend_in": s.bin,
                        "blend_out": s.bout, "influence": s.influence}
                for k, v in vals.items():
                    w = self.f[k]
                    if not w.hasFocus():
                        w.setValue(v)
                for k, v in (("use_auto_blend", s.auto), ("use_reverse", s.reverse), ("use_sync_length", s.sync),
                             ("mute", s.mute)):
                    self.f[k].setChecked(bool(v))
                self.f["use_animated_influence"].setChecked(bool(s.anim_infl))
                self.f["influence"].setEnabled(bool(s.anim_infl))
                self.f["blend_type"].setCurrentIndex(max(0, self.f["blend_type"].findData(s.blend)))
                self.f["extrapolation"].setCurrentIndex(max(0, self.f["extrapolation"].findData(s.extrap)))
            if p:
                o = self.owner_by_label(p[0])
                t = next((t for t in o.tracks if t.name == p[1]), None) if o else None
                if t is not None:
                    if not self.track_name.hasFocus():
                        self.track_name.setText(t.name)
                    self.track_checks["mute"].setChecked(t.mute)
                    self.track_checks["solo"].setChecked(t.solo)
                    self.track_checks["lock"].setChecked(t.lock)
            o = self.owner_by_label(self._owner_label_now()) if self.owners else None
            self.owner_box.setEnabled(o is not None)
            if o is not None:
                self.owner_box.setTitle(f"Active Action – {o.label}")
                self.owner_action.clear()
                self.owner_action.addItem("<No Action>", "")
                for n in names:
                    self.owner_action.addItem(n, n)
                self.owner_action.setCurrentIndex(max(0, self.owner_action.findData(o.action or "")))
                self.owner_blend.setCurrentIndex(max(0, self.owner_blend.findData(o.blend)))
                if not self.owner_infl.hasFocus():
                    self.owner_infl.setValue(o.influence)
                self.owner_nla.setChecked(o.use_nla)
        finally:
            self._filling = False

    def _retag(self):
        """Python tooltips with the real names / values of this scene (a tag must run by itself)."""
        p = self._picked()
        owner = self._owner_label_now()
        o = self.owner_by_label(owner) if owner else None
        own = f"{owner!r}" if owner else ""
        acts = sorted(a.name for a in bpy.data.actions)
        pytips.tag(self.push_btn, PY + (f"nla.push_down({own})" if o is not None and o.action else "nla.push_down()"))
        pytips.tag(self.add_clip_btn, PY + (f"nla.add_clip({own}, {acts[0]!r})" if (owner and acts)
                                            else "nla.add_clip()   # the picked object, the first action"))
        pytips.tag(self.add_track_btn, PY + f"nla.add_track({own})")
        pytips.tag(self.add_layer_btn, PY + f"nla.add_layer({own})")
        s = self.copy_of(*p) if p and p[2] else None
        if s is not None:
            vals = {"frame_start": s.start, "frame_end": s.end, "action_frame_start": s.astart,
                    "action_frame_end": s.aend, "scale": s.scale, "repeat": s.repeat, "blend_in": s.bin,
                    "blend_out": s.bout, "influence": s.influence, "use_auto_blend": not s.auto,
                    "use_reverse": not s.reverse, "use_sync_length": not s.sync, "mute": not s.mute,
                    "use_animated_influence": not s.anim_infl, "blend_type": s.blend, "extrapolation": s.extrap}
            for k, v in vals.items():
                v = round(v, 4) if isinstance(v, float) else v
                pytips.tag(self.f[k], PY + f"nla.set_strip({p[0]!r}, {p[1]!r}, {p[2]!r}, {k}={v!r})")
            pytips.tag(self.name_edit, PY + f"nla.set_strip({p[0]!r}, {p[1]!r}, {p[2]!r}, name={s.name!r})")
            pytips.tag(self.action_combo, PY + f"nla.set_strip({p[0]!r}, {p[1]!r}, {p[2]!r}, action={s.action!r})")
        if p:
            t = next((t for t in o.tracks if t.name == p[1]), None) if o is not None and o.label == p[0] else None
            if t is None:
                oo = self.owner_by_label(p[0])
                t = next((t for t in oo.tracks if t.name == p[1]), None) if oo else None
            if t is not None:
                pytips.tag(self.track_name, PY + f"nla.set_track({p[0]!r}, {p[1]!r}, name={t.name!r})")
                for k, now in (("mute", t.mute), ("solo", t.solo), ("lock", t.lock)):
                    pytips.tag(self.track_checks[k], PY + f"nla.set_track({p[0]!r}, {p[1]!r}, {k}={not now})")
        if o is not None:
            pytips.tag(self.owner_action, PY + f"nla.set_action({own}, {(o.action or '')!r})")
            pytips.tag(self.owner_blend, PY + f"nla.set_action_props({own}, action_blend_type={o.blend!r})")
            pytips.tag(self.owner_infl, PY + f"nla.set_action_props({own}, action_influence={round(o.influence, 4)!r})")
            pytips.tag(self.owner_nla, PY + f"nla.set_action_props({own}, use_nla={not o.use_nla})")

    def _prop_changed(self, key, value):
        if self._filling:
            return
        self.set_selected(**{key: value})

    def _track_renamed(self):
        if self._filling:
            return
        p = self._picked()
        if p and self.track_name.text().strip() and self.track_name.text().strip() != p[1]:
            self.set_track(p[0], p[1], name=self.track_name.text().strip())

    def _track_flag(self, k, on):
        if self._filling:
            return
        p = self._picked()
        if p:
            self.set_track(p[0], p[1], **{k: on})

    def _owner_prop(self, key, value):
        if self._filling:
            return
        try:
            self.set_action_props(**{key: value})
        except Exception as ex:
            self._say(str(ex))

    def set_action_props(self, owner=None, action_blend_type=None, action_influence=None, use_nla=None):
        """The active action's blend (REPLACE, COMBINE, ADD …) / influence, and whether the tracks are
        evaluated (use_nla) – of owner (default: the picked object)."""
        owner, ref = self._need_owner(owner)
        idb = resolve_owner(ref)
        ad = idb.animation_data or idb.animation_data_create()
        for k, v in (("action_blend_type", action_blend_type), ("action_influence", action_influence),
                     ("use_nla", use_nla)):
            if v is not None:
                setattr(ad, k, v)
        self._done("NLA Action Settings")
        return True

    # --- helpers
    def _say(self, text):
        self.status.setText(text)
        bridge.log(f"NLA: {text}", "INFO")

    def _done(self, message):
        """After an edit: re-evaluate, undo step, refresh."""
        try:
            sc = bpy.context.scene
            for o in self.owners:
                idb = resolve_owner(o.ref)
                if idb is not None and hasattr(idb, "update_tag"):
                    idb.update_tag(refresh={"TIME"}) if isinstance(idb, bpy.types.Object) else idb.update_tag()
            sc.frame_set(sc.frame_current)
        except Exception:
            pass
        bridge.undo_push(message)
        self.refresh()
        try:
            self.hub.data_changed.emit()
        except Exception:
            pass

    # --- selection
    def deselect_all(self, refresh=True):
        for o in self.owners:
            ad = anim_data(o.ref)
            if ad is None:
                continue
            for t in ad.nla_tracks:
                t.select = False
                for s in t.strips:
                    s.select = False
        if refresh:
            self.refresh()

    def select(self, owner, track, strip, add=False, toggle=False):
        """Selects a clip (owner label as listed, track name, clip name); add keeps the others."""
        ref = self._ref(owner)
        s = get_strip(ref, track, strip)
        if s is None:
            self._need_strip(owner, track, strip)          # raises with the names that exist
            return False
        if not add:
            self.deselect_all(refresh=False)
        s.select = (not s.select) if toggle else True
        ad = anim_data(ref)
        t = ad.nla_tracks.get(track)
        ad.nla_tracks.active = t
        t.select = True
        self.refresh()
        return True

    def select_many(self, items, add=True):
        if not add:
            self.deselect_all(refresh=False)
        for owner, track, strip in items:
            s = get_strip(self._ref(owner), track, strip)
            if s is not None:
                s.select = True
        self.refresh()

    def pick_track(self, owner, track, add=False):
        """Selects a track and makes it the active one (new clips / Tweak / + Track work on it); add = Shift
        (toggles it, keeps the other tracks)."""
        ref = self._ref(owner)
        ad = anim_data(ref)
        t = ad.nla_tracks.get(track) if ad else None
        if t is None:
            self._need_track(owner, track)                 # raises with the names that exist
            return False
        if add:
            t.select = not t.select
        else:
            self.deselect_all(refresh=False)
            t.select = True
        if t.select:
            ad.nla_tracks.active = t
        self.refresh()
        return True

    def selected_tracks(self):
        """[(owner, track)] of the selected tracks (the active one marked by Blender as active too)."""
        return [(o.label, t.name) for o in self.owners for t in o.tracks if t.select or t.active]

    def pick_owner(self, owner):
        ref = self._ref(owner)
        if ref and ref[0] == "objects":
            ob = bpy.data.objects.get(ref[1])
            if ob is not None:
                try:
                    bpy.context.view_layer.objects.active = ob
                    ob.select_set(True)
                except Exception:
                    pass
        self.refresh()

    # --- scripting API / edits
    def set_only_selected(self, on=True):
        """Selected objects only (True) or every animated object of the scene (False)."""
        self.only_selected = bool(on)
        if self.only_btn.isChecked() != self.only_selected:
            self.only_btn.setChecked(self.only_selected)
        self.refresh(force=True)
        self.view.frame_all()

    def owners_info(self):
        """[{'owner', 'action', 'tweak', 'tracks': [{'name', 'mute', 'solo', 'lock', 'clips': [{…}]}]}]."""
        out = []
        for o in self.owners:
            out.append({"owner": o.label, "action": o.action, "tweak": o.tweak, "tracks": [
                {"name": t.name, "mute": t.mute, "solo": t.solo, "lock": t.lock, "clips": [
                    {"name": s.name, "action": s.action, "start": s.start, "end": s.end, "action_start": s.astart,
                     "action_end": s.aend, "scale": s.scale, "repeat": s.repeat, "blend_in": s.bin,
                     "blend_out": s.bout, "blend_type": s.blend, "extrapolation": s.extrap, "mute": s.mute,
                     "select": s.select, "type": s.type} for s in t.strips]} for t in o.tracks]})
        return out

    def push_down(self, owner=None):
        """Makes the active action of owner (default: every listed object with one) a clip on a new top track."""
        targets = [self._need_owner(owner)[1]] if owner else [o.ref for o in self.owners if o.action and not o.tweak]
        n = 0
        for ref in targets:
            ad = anim_data(ref)
            if ad is None or ad.action is None or ad.use_tweak_mode:
                continue
            act = ad.action
            slot = getattr(ad, "action_slot", None)
            t = ad.nla_tracks.new()
            t.name = unique_track_name(ad, act.name, t)
            try:
                s = t.strips.new(act.name, int(math.floor(act.frame_range[0])), act)
                if slot is not None:
                    try:
                        s.action_slot = slot
                    except Exception:
                        pass
                s.blend_type = ad.action_blend_type
                s.extrapolation = ad.action_extrapolation
                if any(len(x.strips) for x in ad.nla_tracks if x.as_pointer() != t.as_pointer()):
                    no_hold(s, t)
                ad.action = None
                n += 1
            except Exception as ex:
                ad.nla_tracks.remove(t)
                self._say(f"Push Down: {ex}")
        if n:
            self._done("Push Down")
            self._say(f"{n} action{'s' if n > 1 else ''} pushed down to a clip")
        return n

    def add_track(self, owner=None, name=None):
        """Adds a track above the picked one (or on top) of owner (default: the picked / first object)."""
        owner, ref = self._need_owner(owner)
        idb = resolve_owner(ref)
        ad = idb.animation_data or idb.animation_data_create()
        p = self._picked()
        prev = ad.nla_tracks.get(p[1]) if p and p[0] == owner else None
        t = ad.nla_tracks.new(prev=prev) if prev is not None else ad.nla_tracks.new()
        if name:
            t.name = unique_track_name(t.id_data.animation_data, name, t)
        nm = t.name
        self._done("Add Track")
        return nm

    def add_clip(self, owner=None, action=None, frame=None, track=None):
        """Adds action (default: the first action of the file) as a clip of owner (default: the picked object)
        at frame (default: the current frame) on track (default: the picked track of that object if there is
        room, else a new track). Returns the clip name."""
        owner, ref = self._need_owner(owner)
        idb = resolve_owner(ref)
        if action is None:
            acts = sorted(bpy.data.actions, key=lambda a: a.name)
            act = acts[0] if acts else None
        else:
            act = bpy.data.actions.get(action) if isinstance(action, str) else action
        if act is None:
            raise LookupError(f"Nonlinear Animation: no action {action!r} – actions: "
                              f"{', '.join(repr(a.name) for a in bpy.data.actions) or 'none'}")
        ad = idb.animation_data or idb.animation_data_create()
        start = int(round(bpy.context.scene.frame_current if frame is None else frame))
        t = ad.nla_tracks.get(track) if track else ad.nla_tracks.active
        s = None
        if t is not None:
            try:
                s = t.strips.new(act.name, start, act)
            except RuntimeError:
                s = None
        if s is None:
            t = ad.nla_tracks.new()
            t.name = unique_track_name(ad, act.name, t)
            s = t.strips.new(act.name, start, act)
        self._assign_slot(s, idb)
        no_hold(s, t)
        nm = s.name
        self._done("Add Clip")
        return nm

    def _assign_slot(self, s, idb):
        try:
            if getattr(s, "action_slot", 1) is None and s.action is not None:
                slots = list(getattr(s, "action_suitable_slots", []))
                if slots:
                    s.action_slot = slots[0]
                elif hasattr(s.action, "slots"):
                    s.action_slot = s.action.slots.new(id_type=idb.id_type, name=idb.name)
        except Exception:
            pass

    def _add_clip_menu(self):
        m = QtWidgets.QMenu(self)
        owner = self._owner_label_now()
        if owner is None or not bpy.data.actions:
            m.addAction("(no actions – animate something first)").setEnabled(False)
        else:
            for a in sorted(bpy.data.actions, key=lambda a: a.name):
                m.addAction(f"{a.name}   ({a.frame_range[0]:g} – {a.frame_range[1]:g})",
                            lambda n=a.name: self.add_clip(owner, n))
        m.exec(self.add_clip_btn.mapToGlobal(QtCore.QPoint(0, self.add_clip_btn.height())))
        m.deleteLater()

    def add_layer(self, owner=None, blend="ADD"):
        """Maya's Animation Layer: a new top track with an empty action (blend Add) over the scene range, opened
        in tweak mode so new keys go into it. Returns the clip name."""
        owner, ref = self._need_owner(owner)
        idb = resolve_owner(ref)
        ad = idb.animation_data or idb.animation_data_create()
        if ad.use_tweak_mode:
            ad.use_tweak_mode = False
        sc = bpy.context.scene
        n = 1 + sum(1 for t in ad.nla_tracks if t.name.startswith("Layer"))
        act = bpy.data.actions.new(f"{idb.name}_Layer{n}")
        act.use_frame_range = True
        act.frame_start, act.frame_end = sc.frame_start, sc.frame_end
        try:
            act.slots.new(id_type=idb.id_type, name=idb.name)
        except Exception:
            pass
        if ad.action is not None:              # the active action goes into the stack first (Maya: BaseAnimation)
            self.push_down(owner)
            ad = idb.animation_data
        t = ad.nla_tracks.new()
        t.name = unique_track_name(ad, f"Layer {n}", t)
        s = t.strips.new(act.name, sc.frame_start, act)
        self._assign_slot(s, idb)
        s.blend_type = blend
        s.extrapolation = "NOTHING"
        nm = s.name
        for tt in ad.nla_tracks:
            tt.select = False
            for ss in tt.strips:
                ss.select = False
        s.select = True
        t.select = True
        ad.nla_tracks.active = t
        try:
            ad.use_tweak_mode = True
        except Exception as ex:
            self._say(f"Layer: {ex}")
        self._done("Add Animation Layer")
        self._say(f"{t.name}: keys you set now go into {act.name} (Tweak – click Tweak again to stop)")
        return nm

    def set_action(self, owner=None, action=""):
        """Sets the active action of owner (default: the picked object; '' / None = no action)."""
        owner, ref = self._need_owner(owner)
        idb = resolve_owner(ref)
        if action and bpy.data.actions.get(action) is None:
            raise LookupError(f"Nonlinear Animation: no action {action!r} – actions: "
                              f"{', '.join(repr(a.name) for a in bpy.data.actions) or 'none'}")
        ad = idb.animation_data or idb.animation_data_create()
        try:
            ad.action = bpy.data.actions.get(action) if action else None
        except Exception as ex:
            self._say(str(ex))
            return False
        self._done("Set Action")
        return True

    def set_track(self, owner=None, track=None, name=None, mute=None, solo=None, lock=None):
        """Renames / mutes / solos / locks a track (default: the picked track)."""
        owner, track, t = self._need_track(owner, track)
        if name is not None:
            t.name = unique_track_name(t.id_data.animation_data, name, t)
        if mute is not None:
            t.mute = bool(mute)
        if solo is not None:
            t.is_solo = bool(solo)
        if lock is not None:
            t.lock = bool(lock)
        self._done("Edit Track")
        return True

    def set_strip(self, owner=None, track=None, strip=None, **props):
        """Sets clip properties: name, action, frame_start (moves the clip), frame_end, action_frame_start,
        action_frame_end, scale, repeat, blend_in, blend_out, use_auto_blend, blend_type, extrapolation,
        influence, use_animated_influence, use_reverse, use_sync_length, mute. Default: the picked clip."""
        s = self._need_strip(owner, track, strip)
        ok = self._apply(s, props)
        self._done("Edit Clip")
        return ok

    def _apply(self, s, props):
        ok = True
        for k, v in props.items():
            try:
                if k == "frame_start":
                    s.frame_start_ui = v
                elif k == "frame_end":
                    s.frame_end_ui = v
                elif k == "action":
                    a = bpy.data.actions.get(v) if isinstance(v, str) else v
                    if a is not None:
                        s.action = a
                        self._assign_slot(s, s.id_data)
                elif k == "influence" and not s.use_animated_influence:
                    s.use_animated_influence = True
                    s.influence = v
                else:
                    setattr(s, k, v)
            except Exception as ex:
                ok = False
                self._say(f"{k}: {ex}")
        return ok

    def set_selected(self, **props):
        """Sets properties (see set_strip) on every selected clip."""
        sel = self.selected()
        if not sel:
            return 0
        n = 0
        for owner, track, strip in sel:
            s = get_strip(self._ref(owner), track, strip)
            if s is not None and self._apply(s, props):
                n += 1
        self._done("Edit Clips")
        return n

    def move_selected(self, frames, tracks=0):
        """Moves the selected clips by frames, and tracks up (−) / down (+) on screen within their object."""
        sel = self.selected_copies()
        if not sel:
            return 0
        n, fails = 0, []
        order = sorted(sel, key=lambda x: x[2].start, reverse=frames > 0)
        for oi, ti, cs in order:
            o = self.owners[oi]
            ref = o.ref
            ad = anim_data(ref)
            src = ad.nla_tracks.get(o.tracks[ti].name) if ad else None
            s = src.strips.get(cs.name) if src else None
            if s is None:
                continue
            new_start = cs.start + frames
            dest_i = ti + tracks
            try:
                if tracks and 0 <= dest_i < len(o.tracks):
                    dest = ad.nla_tracks.get(o.tracks[dest_i].name)
                    self._move_to_track(ad, src, s, dest, new_start)
                else:
                    s.frame_start_ui = new_start
                    if abs(s.frame_start - new_start) > 1e-3:
                        fails.append(cs.name)
                n += 1
            except Exception as ex:
                fails.append(f"{cs.name} ({ex})")
        self._done("Move Clips")
        if fails:
            self._say("No room for: " + ", ".join(fails))
        return n

    def _move_to_track(self, ad, src, s, dest, start):
        if s.type != "CLIP" or s.action is None:
            raise RuntimeError("only action clips can change track")
        props = {k: getattr(s, k) for k in COPY_PROPS}
        name, act = s.name, s.action
        slot = getattr(s, "action_slot", None)
        sel = s.select
        n = dest.strips.new(name + ".tmp", int(round(start)), act)
        try:
            if slot is not None:
                n.action_slot = slot
            for k in ("action_frame_start", "action_frame_end", "scale", "repeat"):
                setattr(n, k, props[k])
            n.frame_start_ui = start
            for k in COPY_PROPS:
                if k not in ("action_frame_start", "action_frame_end", "scale", "repeat"):
                    try:
                        setattr(n, k, props[k])
                    except Exception:
                        pass
        except Exception:
            dest.strips.remove(n)
            raise
        src.strips.remove(s)
        n.name = name
        n.select = sel
        if n.extrapolation == "HOLD":            # Hold on an upper track would cover the tracks below
            no_hold(n, dest)

    def edge_edit(self, owner, track, strip, side, how, frames):
        """Drags an edge by frames: how = trim (the action range), scale or repeat (loop)."""
        s = get_strip(self._ref(owner), track, strip)
        if s is None or not frames:
            return False
        try:
            if how == "trim":
                da = frames / max(1e-6, s.scale) / max(1e-6, s.repeat)
                if side == "left":
                    end = s.frame_end
                    s.action_frame_start = min(s.action_frame_start + da, s.action_frame_end - 0.01)
                    s.frame_start_ui = end - (s.frame_end - s.frame_start)     # the right edge stays
                else:
                    s.action_frame_end = max(s.action_frame_end + da, s.action_frame_start + 0.01)
            elif how == "scale":
                length = s.frame_end - s.frame_start
                new = length + (frames if side == "right" else -frames)
                if new > 0.01:
                    start = s.frame_start
                    end = s.frame_end
                    s.scale = s.scale * new / length
                    if side == "left":
                        s.frame_start_ui = end - (s.frame_end - s.frame_start)
                    else:
                        s.frame_start_ui = start
            else:
                one = (s.frame_end - s.frame_start) / max(1e-6, s.repeat)
                rep = max(0.1, s.repeat + (frames if side == "right" else -frames) / max(1e-6, one))
                end = s.frame_end
                s.repeat = rep
                if side == "left":
                    s.frame_start_ui = end - (s.frame_end - s.frame_start)
        except Exception as ex:
            self._say(str(ex))
        self._done({"trim": "Trim Clip", "scale": "Scale Clip", "repeat": "Loop Clip"}[how])
        return True

    def delete_selected(self):
        """Deletes the selected clips (or the picked track when no clip is selected)."""
        sel = self.selected()
        if not sel:
            p = self._picked()
            if p:
                ad = anim_data(self._ref(p[0]))
                t = ad.nla_tracks.get(p[1]) if ad else None
                if t is not None:
                    ad.nla_tracks.remove(t)
                    self._done("Delete Track")
                    return 1
            return 0
        n = 0
        for owner, track, strip in sel:
            t = get_track(self._ref(owner), track)
            s = t.strips.get(strip) if t else None
            if s is not None:
                t.strips.remove(s)
                n += 1
        self._done("Delete Clips")
        return n

    def nla_op(self, name, message, **props):
        """Runs Blender's bpy.ops.nla.<name> on the selected clips, then an undo step."""
        r = run_nla_op(name, **props)
        if "FINISHED" in r:
            self._done(message)
        else:
            self._say(f"{message}: nothing done")
            self.refresh()
        return r

    def _strip_keys(self):
        out = set()
        for o in self.owners:
            ad = anim_data(o.ref)
            if ad is not None:
                for t in ad.nla_tracks:
                    for st in t.strips:
                        out.add((o.ref, t.name, st.name))
        return out

    def duplicate_selected(self):
        """Duplicates the selected clips (Blender puts the copies on a free track above). Copies on an upper
        track play only in their own frames (Extrapolation Nothing – see only_own_range)."""
        before = self._strip_keys()
        sources = {(self._ref(o), t, n) for o, t, n in self.selected()}
        bottoms = {}
        for o in self.owners:
            ad = anim_data(o.ref)
            if ad is not None and len(ad.nla_tracks):
                bottoms[o.ref] = ad.nla_tracks[0].name
        r = run_nla_op("duplicate", linked=False)
        if "FINISHED" not in r:
            self._say("Duplicate: nothing done")
            self.refresh()
            return False
        # Blender puts each copy on a new track *below* the original: the copy, the original and the clips of
        # the track that was the bottom one until now must not hold over the tracks below them
        for o in self.owners:
            ad = anim_data(o.ref)
            if ad is None:
                continue
            for t in ad.nla_tracks:
                for st in t.strips:
                    key = (o.ref, t.name, st.name)
                    if key not in before or key in sources or t.name == bottoms.get(o.ref):
                        no_hold(st, t)
        self._done("Duplicate Clips")
        return True

    def only_own_range(self, owner=None):
        """Every clip above the bottom track plays only in its own frames (Extrapolation Nothing) – like Maya's
        Time Editor. Fixes "only the top track plays": Blender's Hold keeps the first clip of every track
        holding its pose over the whole timeline, so an upper track covers all tracks below it.
        owner: an object (default: every listed one). Returns how many clips changed."""
        refs = [self._need_owner(owner)[1]] if owner else [o.ref for o in self.owners]
        n = 0
        for ref in refs:
            ad = anim_data(ref)
            if ad is None:
                continue
            for t in ad.nla_tracks:
                for st in t.strips:
                    n += no_hold(st, t)
        self._done("Clips Play in Their Own Range")
        self._say(f"{n} clip{'s' if n != 1 else ''} set to play only in their own frames" if n else
                  "Every clip above the bottom track already plays only in its own frames")
        return n

    def split_selected(self):
        """Splits the selected clips at the current frame (Blender's Split)."""
        return "FINISHED" in self.nla_op("split", "Split Clips")

    def sync_length(self):
        """Updates the selected clips' action range to their action's keys."""
        return "FINISHED" in self.nla_op("action_sync_length", "Sync Action Length", active=False)

    def mute_selected(self, on=None):
        """Mutes (True) / unmutes (False) the selected clips; None toggles."""
        sel = self.selected()
        for owner, track, strip in sel:
            s = get_strip(self._ref(owner), track, strip)
            if s is not None:
                s.mute = (not s.mute) if on is None else bool(on)
        if sel:
            self._done("Mute Clips")
        return len(sel)

    def tweak(self, on=True):
        """True: edit the picked clip's action (Blender's tweak mode – keys go into it); False: stop."""
        if not on:
            n = 0
            for o in self.owners:
                ad = anim_data(o.ref)
                if ad is not None and ad.use_tweak_mode:
                    ad.use_tweak_mode = False
                    n += 1
            if n:
                self._done("Stop Tweaking")
            else:
                self.refresh()
            return n > 0
        sel = self.selected()
        if not sel:
            self._say("Tweak: pick a clip first")
            self.refresh()
            return False
        owner, track, strip = sel[-1]
        ref = self._ref(owner)
        ad = anim_data(ref)
        t = ad.nla_tracks.get(track)
        if ad.use_tweak_mode:
            ad.use_tweak_mode = False
        for tt in ad.nla_tracks:
            for ss in tt.strips:
                ss.select = tt.name == track and ss.name == strip
        ad.nla_tracks.active = t
        try:
            ad.use_tweak_mode = True
        except Exception as ex:
            self._say(f"Tweak: {ex}")
        self._done("Tweak Clip")
        ok = bool(anim_data(ref).use_tweak_mode)
        if ok:
            self._say(f"Tweaking {strip}: keys go into {getattr(anim_data(ref).action, 'name', '?')}")
        return ok

    def frame_all(self):
        """Frames every clip."""
        self.view.frame_all()

    # --- keys
    KEYS = ("nla.delete", "nla.duplicate", "nla.split", "nla.tweak", "nla.mute", "nla.frame", "nla.select_all")

    def owns_key(self, ev):
        names = keymap.event_names(ev)
        return any(keymap.hit(a, ev, names) for a in self.KEYS)

    def handle_key(self, ev):
        names = keymap.event_names(ev)
        if keymap.hit("nla.delete", ev, names):
            self.delete_selected()
        elif keymap.hit("nla.duplicate", ev, names):
            self.duplicate_selected()
        elif keymap.hit("nla.split", ev, names):
            self.split_selected()
        elif keymap.hit("nla.tweak", ev, names):
            self.tweak(not any(o.tweak for o in self.owners))
        elif keymap.hit("nla.mute", ev, names):
            self.mute_selected(None)
        elif keymap.hit("nla.frame", ev, names):
            self.view.frame_all()
        elif keymap.hit("nla.select_all", ev, names):
            self.select_many([(o.label, t.name, s.name) for o in self.owners for t in o.tracks for s in t.strips])
        else:
            return False
        return True
