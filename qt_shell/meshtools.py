"""Edit Mesh tools of the Qt 3D view – Loop Cut (and Slide), Offset Edge Loop Cut, Knife, Bisect and the drag
tools Extrude Region / Inset / Bevel – plus Blender's mesh picking (loop / ring select on a double click,
shortest path, select linked under the mouse).

Blender's own versions are modal operators that read the mouse in its 3D view; Qt Shell's 3D view is hidden,
so the interaction happens here (hover preview, clicks, drags) and Blender's EXEC operators make the result:
mesh.loopcut + transform.edge_slide, mesh.offset_edge_loops + edge slide, mesh.knife_project (a temporary
cutter object along the clicked points), mesh.bisect (the plane of the drawn line).

Started from the toolbar (Edit Mode tools), Blender's tool keys (Industry Compatible: Alt+C, K, I, Ctrl+B,
Ctrl+E – through blkeys / the Mesh keymap), Ctrl+R / K of the default keymap and the Edge / Mesh menus
(special_op → handle_op).
"""
import math

import bmesh
import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree
from PySide6 import QtCore, QtGui

from . import bridge, editmesh

EDIT_TOOLS = ("EXTRUDE", "INSET", "BEVEL", "LOOP_CUT", "KNIFE")     # toolbar tools of Edit Mesh mode
DRAG_TOOLS = ("EXTRUDE", "INSET", "BEVEL")
CUT_COLOR = QtGui.QColor("#ffd23c")
KNIFE_COLOR = QtGui.QColor("#5cf06a")
HOVER_RADIUS = 40.0          # px: the loop cut follows the nearest edge this close to the mouse
SNAP_RADIUS = 10.0           # px: knife points snap to vertices this close
MAX_CUTS = 100

# operators handled here (also: what Blender's embedded view should run itself – main_window._interactive_op)
OPS = {"mesh.loopcut_slide", "mesh.knife_tool", "mesh.bisect", "mesh.offset_edge_loops_slide",
       "mesh.loop_select", "mesh.edgering_select", "mesh.shortest_path_pick", "mesh.select_linked_pick",
       "mesh.dupli_extrude_cursor", "mesh.screw", "mesh.spin", "mesh.rip_move", "mesh.rip"}
NEEDS_BLENDER_VIEW = {
    "mesh.rip_move": "Rip needs the mouse in Blender's own 3D view – use Qt Preferences → Viewport → "
                     "Blender's viewport: Always for it (or Split ▸ Selection, Y).",
    "mesh.rip": "Rip needs the mouse in Blender's own 3D view – use Qt Preferences → Viewport → "
                "Blender's viewport: Always for it (or Split ▸ Selection, Y).",
}


# ---------------------------------------------------------------- mesh helpers
def _edit():
    """(edit object, its BMesh with lookup tables) or None. Never keep the BMesh across Blender operators."""
    r = editmesh.active()
    if not r:
        return None
    ob, bm = r
    bm.verts.ensure_lookup_table()
    bm.edges.ensure_lookup_table()
    bm.faces.ensure_lookup_table()
    return ob, bm


def edge_ring(e):
    """The ring of edge e across quads: [(a, b, edge)] in order, a / b oriented so the same t lines up
    (a cut at t on one edge continues at t on the next), and closed (the ring comes back to e)."""
    def walk(loop, a):
        out, seen = [], {e}
        l = loop
        while True:
            f = l.face
            if len(f.verts) != 4 or f.hide:
                return out, False
            lo = l.link_loop_next.link_loop_next
            if l.vert == a:
                a2, b2 = lo.link_loop_next.vert, lo.vert
            else:
                a2, b2 = lo.vert, lo.link_loop_next.vert
            e2 = lo.edge
            if e2 in seen:
                return out, e2 is e
            seen.add(e2)
            out.append((a2, b2, e2))
            l2 = lo.link_loop_radial_next
            if l2 == lo or len(e2.link_faces) != 2:
                return out, False
            l, a = l2, a2

    a0, b0 = e.verts
    loops = list(e.link_loops)
    if not loops:
        return [(a0, b0, e)], False
    fwd, closed = walk(loops[0], a0)
    if closed:
        return [(a0, b0, e)] + fwd, True
    back = []
    if len(loops) > 1:
        back, _c = walk(loops[1], a0)
    return list(reversed(back)) + [(a0, b0, e)] + fwd, False


def ring_faces(e):
    """The faces the ring of e passes through (a face loop)."""
    ring, _closed = edge_ring(e)
    edges = {x[2] for x in ring}
    out = []
    for a, b, ed in ring:
        for f in ed.link_faces:
            if f not in out and len(f.verts) == 4 and sum(1 for x in f.edges if x in edges) >= 2:
                out.append(f)
    return out


def edge_loop(e):
    """The edge loop through e (straight through valence-4 vertices, along the border at boundaries)."""
    out, seen = [e], {e}
    for v0 in e.verts:
        cur, v = e, v0
        while True:
            faces = set(cur.link_faces)
            nxt = None
            if len(v.link_edges) == 4 and not cur.is_boundary:
                cand = [x for x in v.link_edges if x is not cur and not (set(x.link_faces) & faces)]
                nxt = cand[0] if len(cand) == 1 else None
            elif cur.is_boundary:
                cand = [x for x in v.link_edges if x is not cur and x.is_boundary]
                nxt = cand[0] if len(cand) == 1 else None
            if nxt is None or nxt in seen or nxt.hide:
                break
            seen.add(nxt)
            out.append(nxt)
            v = nxt.other_vert(v)
            cur = nxt
    return out


class _Cache:
    """Projected vertices of the edited mesh for hover picking – rebuilt when the view or the mesh changes."""

    def __init__(self):
        self.key = None
        self.data = None

    def get(self, vp):
        r = _edit()
        if r is None:
            self.key = self.data = None
            return None
        ob, bm = r
        w, h = vp.width(), vp.height()
        vm, pm = vp.matrices(w, h)
        key = (bridge.Flags.edit_version, ob.as_pointer(), len(bm.verts), len(bm.edges), w, h,
               tuple(round(x, 5) for row in vm for x in row), tuple(round(x, 5) for row in pm for x in row),
               tuple(round(x, 5) for row in ob.matrix_world for x in row))
        if key != self.key or self.data is None:
            pr = editmesh.Projector(vp, ob, bm)
            co = editmesh._vert_coords(bm)
            X, Y, ok = pr.project(co)
            idx = np.array([(x.verts[0].index, x.verts[1].index) for x in bm.edges], dtype=np.int64).reshape(-1, 2)
            self.data = {"pr": pr, "X": X, "Y": Y, "ok": ok, "idx": idx}
            self.key = key
        else:
            self.data["pr"].bm = bm          # the same mesh, a fresh Python wrapper
        return ob, bm, self.data


_cache = _Cache()


def nearest_edge(vp, x, y, radius=HOVER_RADIUS):
    """(object, edge) nearest to (x, y) on screen (visible, not hidden), or None."""
    got = _cache.get(vp)
    if got is None:
        return None
    ob, bm, d = got
    idx = d["idx"]
    if not len(idx):
        return None
    X, Y, ok, pr = d["X"], d["Y"], d["ok"], d["pr"]
    ax, ay, bx, by = X[idx[:, 0]], Y[idx[:, 0]], X[idx[:, 1]], Y[idx[:, 1]]
    vx, vy = bx - ax, by - ay
    ll = vx * vx + vy * vy
    t = np.clip(((x - ax) * vx + (y - ay) * vy) / np.where(ll > 0, ll, 1), 0, 1)
    dist = np.hypot(ax + t * vx - x, ay + t * vy - y)
    dist[~(ok[idx[:, 0]] & ok[idx[:, 1]])] = np.inf
    for i in np.argsort(dist)[:24]:
        if dist[i] > radius:
            break
        e = bm.edges[int(i)]
        if e.hide:
            continue
        p = e.verts[0].co.lerp(e.verts[1].co, float(t[i]))
        if pr.visible(p) or pr.visible((e.verts[0].co + e.verts[1].co) * 0.5):
            return ob, e
    return None


def _after(vp):
    from . import gizmo
    gizmo.invalidate(vp)
    vp.request_redraw()
    try:
        vp.selection_edited.emit()
    except Exception:
        pass
    vp.update()


def _deselect_all(bm):
    for seq in (bm.faces, bm.edges, bm.verts):
        for el in seq:
            el.select = False


def _selected(bm):
    return ([v for v in bm.verts if v.select], [e for e in bm.edges if e.select], [f for f in bm.faces if f.select])


# ---------------------------------------------------------------- picking (Mesh keymap mouse items)
def loop_select_at(vp, x, y, extend=False, deselect=False, toggle=False, ring=False):
    """Blender's mesh.loop_select / mesh.edgering_select under the mouse (Industry Compatible: double click,
    Shift adds, Ctrl removes, Alt: ring). Face select mode: the face loop."""
    got = nearest_edge(vp, x, y, radius=editmesh.PICK_RADIUS * 1.6)
    if got is None:
        vp.status.emit("Loop Select: no edge under the mouse.")
        return False
    ob, e = got
    r = _edit()
    if r is None:
        return False
    ob, bm = r
    vmode, emode, fmode = editmesh.select_mode()
    if fmode and not (vmode or emode):
        elems = ring_faces(e)
        if not elems:
            elems = list(e.link_faces)
    elif ring:
        elems = [x[2] for x in edge_ring(e)[0]]
    else:
        elems = edge_loop(e)
    if toggle:
        deselect = all(el.select for el in elems)
    if not (extend or deselect or toggle):
        _deselect_all(bm)
    for el in elems:
        el.select_set(not deselect)
    if not deselect:
        try:
            bm.select_history.add(e if not (fmode and not (vmode or emode)) else elems[0])
        except Exception:
            pass
    bm.select_flush_mode()
    bmesh.update_edit_mesh(ob.data, loop_triangles=False, destructive=False)
    bridge.undo_push("Edge Ring Select" if ring else "Loop Select")
    _after(vp)
    return True


def shortest_path_at(vp, x, y, use_fill=False):
    """Blender's mesh.shortest_path_pick: from the active element to the one under the mouse."""
    r = _edit()
    if r is None:
        return False
    ob, bm = r
    target = editmesh.element_at(vp, x, y)
    if target is None:
        vp.status.emit("Shortest Path: nothing under the mouse.")
        return False
    act = bm.select_history.active
    if act is None or type(act) is not type(target) or act == target:
        target.select_set(True)
        bm.select_history.add(target)
        bm.select_flush_mode()
        bmesh.update_edit_mesh(ob.data, loop_triangles=False, destructive=False)
        bridge.undo_push("Pick Shortest Path")
        _after(vp)
        return True
    kind = type(target).__name__
    keep = _selected(bm)
    keep = ([v.index for v in keep[0]], [e.index for e in keep[1]], [f.index for f in keep[2]])
    ai, ti = act.index, target.index
    _deselect_all(bm)
    bm.select_history.clear()
    act.select_set(True)
    target.select_set(True)
    bm.select_history.add(act)
    bm.select_history.add(target)
    bmesh.update_edit_mesh(ob.data, loop_triangles=False, destructive=False)
    with bridge.blender_context():
        try:
            bpy.ops.mesh.shortest_path_select(use_fill=bool(use_fill))
        except Exception as ex:
            bridge.log(f"Shortest Path: {ex}", "WARNING")
    r = _edit()
    if r is None:
        return False
    ob, bm = r
    for i in keep[0]:
        bm.verts[i].select = True
    for i in keep[1]:
        bm.edges[i].select = True
    for i in keep[2]:
        bm.faces[i].select = True
    seq = {"BMVert": bm.verts, "BMEdge": bm.edges, "BMFace": bm.faces}[kind]
    try:
        bm.select_history.add(seq[ti])
    except Exception:
        pass
    bm.select_flush_mode()
    bmesh.update_edit_mesh(ob.data, loop_triangles=False, destructive=False)
    bridge.undo_push("Pick Shortest Path")
    _after(vp)
    return True


def select_linked_at(vp, x, y, deselect=False, delimit=None):
    """Blender's mesh.select_linked_pick (L / Shift+L): the connected part under the mouse (seams delimit)."""
    r = _edit()
    if r is None:
        return False
    ob, bm = r
    el = editmesh.element_at(vp, x, y)
    if el is None:
        got = nearest_edge(vp, x, y, radius=editmesh.PICK_RADIUS * 1.6)
        el = got[1] if got else None
    if el is None:
        vp.status.emit("Select Linked: nothing under the mouse.")
        return False
    delimit = {"SEAM"} if delimit is None else set(delimit)
    faces0 = [el] if isinstance(el, bmesh.types.BMFace) else list(el.link_faces)
    if faces0 and "SEAM" in delimit:
        seen, todo = set(faces0), list(faces0)
        while todo:
            f = todo.pop()
            for ed in f.edges:
                if ed.seam:
                    continue
                for g in ed.link_faces:
                    if g not in seen and not g.hide:
                        seen.add(g)
                        todo.append(g)
        elems = list(seen)
    else:
        v0 = el if isinstance(el, bmesh.types.BMVert) else el.verts[0]
        seen, todo = {v0}, [v0]
        while todo:
            v = todo.pop()
            for ed in v.link_edges:
                w = ed.other_vert(v)
                if w not in seen and not w.hide:
                    seen.add(w)
                    todo.append(w)
        elems = [ed for ed in bm.edges if ed.verts[0] in seen and ed.verts[1] in seen] + list(seen)
    for x_ in elems:
        x_.select_set(not deselect)
    bm.select_flush_mode()
    bmesh.update_edit_mesh(ob.data, loop_triangles=False, destructive=False)
    bridge.undo_push("Select Linked")
    _after(vp)
    return True


def keymap_pick(vp, x, y, mods, double):
    """A click (or double click) in Edit Mesh mode that Blender's Mesh keymap gives to a picking operator
    (loop / ring select, shortest path). True when one ran. Alt clicks belong to the navigation here."""
    if mods & QtCore.Qt.AltModifier:
        return False                    # Alt + mouse belongs to the navigation in Qt Shell
    want = {"ctrl": bool(mods & QtCore.Qt.ControlModifier), "shift": bool(mods & QtCore.Qt.ShiftModifier),
            "alt": bool(mods & QtCore.Qt.AltModifier)}
    wm = bpy.context.window_manager
    found = None
    for kc in (wm.keyconfigs.user, wm.keyconfigs.default):
        km = kc.keymaps.get("Mesh") if kc is not None else None
        if km is None:
            continue
        for it in km.keymap_items:
            if not it.active or it.type != "LEFTMOUSE":
                continue
            if it.idname not in ("mesh.loop_select", "mesh.edgering_select", "mesh.shortest_path_pick"):
                continue
            if (it.value == "DOUBLE_CLICK") != double or it.value not in ("DOUBLE_CLICK", "PRESS", "CLICK"):
                continue
            if all((getattr(it, k) == -1) or bool(getattr(it, k)) == want[k] for k in want) and not it.oskey:
                found = it
                break
        if found is not None:
            break
    if found is None:
        return False
    p = found.properties
    get = (lambda n: bool(getattr(p, n, False)) if p is not None else False)
    if found.idname == "mesh.shortest_path_pick":
        return shortest_path_at(vp, x, y, use_fill=get("use_fill"))
    return loop_select_at(vp, x, y, extend=get("extend"), deselect=get("deselect"), toggle=get("toggle"),
                          ring=found.idname == "mesh.edgering_select" or get("ring"))


# ---------------------------------------------------------------- sessions
class LoopCut:
    """Loop Cut (and Slide) / Offset Edge Loop Cut: the ring (or loop) under the mouse is previewed; a click
    cuts it, then the mouse slides the new loop (release confirms when dragged with the tool, a click
    otherwise). Mouse wheel / + − / digits: number of cuts."""

    def __init__(self, tools, oneshot, offset=False, cuts=1):
        self.t = tools
        self.oneshot = oneshot
        self.offset = offset
        self.cuts = max(1, int(cuts))
        self.hover = None              # (object name, edge index)
        self.lines = []                # [(world a, world b)] of the preview
        self.closed = False

    def name(self):
        return "Offset Edge Loop Cut" if self.offset else "Loop Cut"

    def text(self):
        if self.offset:
            return (f"{self.name()}: click an edge – its loop gets two parallel loops, then move the mouse to "
                    "slide them" + ("   (Esc cancels)" if self.oneshot else ""))
        wheel = "mouse wheel" if self.oneshot else "Ctrl + mouse wheel"
        return (f"{self.name()}: cuts {self.cuts} ({wheel}, + −, 1–9) – click an edge to cut its ring, then "
                "move the mouse to slide" + ("   (Esc / right click cancels)" if self.oneshot else ""))

    def move(self, pos):
        got = nearest_edge(self.t.vp, pos.x(), pos.y())
        key = (got[0].name, got[1].index) if got else None
        if key != self.hover or not self.lines:
            self.hover = key
            self._preview(got[1] if got else None)
            self.t.vp.update()
        return False

    def _preview(self, e):
        self.lines = []
        if e is None:
            return
        ob = bpy.context.edit_object
        mw = ob.matrix_world
        if self.offset:
            self.lines = [(mw @ x.verts[0].co, mw @ x.verts[1].co) for x in edge_loop(e)]
            return
        ring, self.closed = edge_ring(e)
        n = self.cuts
        for i in range(1, n + 1):
            t = i / (n + 1)
            pts = [mw @ a.co.lerp(b.co, t) for a, b, _e in ring]
            segs = list(zip(pts, pts[1:]))
            if self.closed and len(pts) > 2:
                segs.append((pts[-1], pts[0]))
            self.lines.extend(segs)

    def set_cuts(self, n):
        self.cuts = max(1, min(MAX_CUTS, int(n)))
        if not self.oneshot:
            QtCore.QSettings("QtShell", "QtShell").setValue("viewport/loop_cuts", self.cuts)
            self.t.vp.status.emit(f"Loop Cut: {self.cuts} cut{'s' if self.cuts != 1 else ''}")
        self.hover = None
        self.move(self.t.vp.mapFromGlobal(QtGui.QCursor.pos()).toPointF())
        self.t.vp.update()

    def wheel(self, ev):
        if not self.oneshot and not ev.modifiers() & QtCore.Qt.ControlModifier:
            return False
        if self.offset:
            return False
        steps = ev.angleDelta().y() / 120.0
        if steps:
            self.set_cuts(self.cuts + (1 if steps > 0 else -1))
        return True

    def key(self, ev):
        k, text = ev.key(), ev.text()
        if k == QtCore.Qt.Key_Escape:
            self.t.end()
            return True
        if self.offset or not self.oneshot:     # the tool: digits stay the select modes, Ctrl + wheel = cuts
            return False
        if k in (QtCore.Qt.Key_Plus, QtCore.Qt.Key_Equal, QtCore.Qt.Key_PageUp):
            self.set_cuts(self.cuts + 1)
            return True
        if k in (QtCore.Qt.Key_Minus, QtCore.Qt.Key_PageDown):
            self.set_cuts(self.cuts - 1)
            return True
        if text and text.isdigit() and text != "0":
            self.set_cuts(int(text))
            return True
        return False

    def press(self, ev, pos):
        if ev.button() == QtCore.Qt.RightButton:
            if self.oneshot:
                self.t.end()
                return True
            return False
        if ev.button() != QtCore.Qt.LeftButton:
            return False
        got = nearest_edge(self.t.vp, pos.x(), pos.y())
        if got is None:
            if self.oneshot:
                self.t.vp.status.emit(f"{self.name()}: move the mouse over an edge first.")
                return True
            return False                    # the tool: an empty click selects (Select tool behaviour)
        ob, e = got
        drag = not self.oneshot
        if self.offset:
            self.t.end_keep_tool()
            offset_cut(self.t.vp, ob, e.index, drag)
        else:
            cuts = self.cuts
            self.t.end_keep_tool()
            loop_cut(self.t.vp, ob, e.index, cuts, drag, pos)
        return True

    def paint(self, p):
        if not self.lines:
            return
        vp = self.t.vp
        mats = vp.matrices(vp.width(), vp.height())
        from . import theme
        p.save()
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        p.setPen(QtGui.QPen(CUT_COLOR, 2.0 * theme.ui_scale))
        for a, b in self.lines:
            pa, pb = vp.project(a, mats), vp.project(b, mats)
            if pa is not None and pb is not None:
                p.drawLine(pa, pb)
        p.restore()


class Knife:
    """Knife: click points on the mesh (they snap to vertices – Ctrl: no snap); Enter / Space / double click
    cuts, Backspace removes the last point, Z cuts through, Esc / right click cancels. The cut is Blender's
    Knife Project with a temporary cutter along the points."""

    def __init__(self, tools, oneshot, occlude=True):
        self.t = tools
        self.oneshot = oneshot
        self.cut_through = not occlude
        self.points = []               # world positions
        self.mouse = None              # QPointF
        self.preview = None            # world position under the mouse

    def name(self):
        return "Knife"

    def text(self):
        n = len(self.points)
        return (f"Knife: {n} point{'s' if n != 1 else ''} – click to add (Ctrl: no snapping), Enter / Space / "
                f"double click cuts, Backspace removes the last, Z cut through: "
                f"{'on' if self.cut_through else 'off'}, Esc cancels")

    def _point(self, pos, snap=True):
        vp = self.t.vp
        r = _edit()
        if r is None:
            return None
        ob, bm = r
        mw = ob.matrix_world
        inv = mw.inverted()
        x, y = pos.x(), pos.y()
        if snap:
            got = _cache.get(vp)
            if got is not None:
                _o, _b, d = got
                X, Y, ok = d["X"], d["Y"], d["ok"]
                if len(X):
                    dist = np.hypot(X - x, Y - y)
                    dist[~ok] = np.inf
                    i = int(np.argmin(dist))
                    if dist[i] <= SNAP_RADIUS and not bm.verts[i].hide and (
                            self.cut_through or d["pr"].visible(bm.verts[i].co)):
                        return mw @ bm.verts[i].co
        o, dvec = vp.ray(x, y)
        got = _cache.get(vp)
        if got is None:
            return None
        d = got[2]
        bvh = d.get("bvh")
        if bvh is None:
            bvh = d["bvh"] = BVHTree.FromBMesh(bm)
        ol = inv @ o
        dl = (inv.to_3x3() @ dvec).normalized()
        loc, _n, _i, _d = bvh.ray_cast(ol, dl)
        if loc is not None:
            return mw @ loc
        # off the mesh: on the plane facing the view through the last point (or the object)
        ref = self.points[-1] if self.points else mw.translation
        fwd = vp.view_vectors()[2]
        den = dvec.dot(fwd)
        if abs(den) < 1e-9:
            return None
        return o + dvec * ((ref - o).dot(fwd) / den)

    def move(self, pos):
        self.mouse = pos
        self.preview = self._point(pos, snap=not (QtGui.QGuiApplication.keyboardModifiers()
                                                   & QtCore.Qt.ControlModifier))
        self.t.vp.update()
        return False

    def press(self, ev, pos):
        if ev.button() == QtCore.Qt.RightButton:
            if self.points or self.oneshot:
                self.cancel()
                return True
            return False                       # the tool without points: the right-click menu
        if ev.button() != QtCore.Qt.LeftButton:
            return False
        pt = self._point(pos, snap=not (ev.modifiers() & QtCore.Qt.ControlModifier))
        if pt is None:
            return True
        if self.points and (self.points[-1] - pt).length < 1e-6:
            return True
        self.points.append(pt)
        self.t.vp.update()
        return True

    def double_click(self, ev, pos):
        self.finish()
        return True

    def cancel(self):
        if self.oneshot or not self.points:
            self.t.end()
        else:
            self.points = []
            self.t.vp.update()

    def key(self, ev):
        k = ev.key()
        if k == QtCore.Qt.Key_Escape:
            self.cancel()
        elif k in (QtCore.Qt.Key_Return, QtCore.Qt.Key_Enter, QtCore.Qt.Key_Space):
            self.finish()
        elif k == QtCore.Qt.Key_Backspace or (k == QtCore.Qt.Key_Z and ev.modifiers() & QtCore.Qt.ControlModifier):
            if self.points:
                self.points.pop()
        elif k == QtCore.Qt.Key_Z:
            self.cut_through = not self.cut_through
        else:
            return False
        self.t.vp.update()
        return True

    def finish(self):
        pts = list(self.points)
        self.points = []
        if self.oneshot:
            self.t.end()
        if len(pts) < 2:
            self.t.vp.status.emit("Knife: click at least two points.")
            self.t.vp.update()
            return
        knife_cut(self.t.vp, pts, self.cut_through)

    def paint(self, p):
        vp = self.t.vp
        mats = vp.matrices(vp.width(), vp.height())
        from . import theme
        sc = theme.ui_scale
        pts = [vp.project(x, mats) for x in self.points]
        p.save()
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        p.setPen(QtGui.QPen(KNIFE_COLOR, 2.0 * sc))
        for a, b in zip(pts, pts[1:]):
            if a is not None and b is not None:
                p.drawLine(a, b)
        prev = vp.project(self.preview, mats) if self.preview is not None else None
        if pts and pts[-1] is not None and prev is not None:
            p.setPen(QtGui.QPen(KNIFE_COLOR, 1.2 * sc, QtCore.Qt.DashLine))
            p.drawLine(pts[-1], prev)
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(KNIFE_COLOR)
        r = 3.0 * sc
        for a in pts:
            if a is not None:
                p.drawRect(QtCore.QRectF(a.x() - r, a.y() - r, 2 * r, 2 * r))
        if prev is not None:
            p.setBrush(QtGui.QColor(255, 255, 255))
            p.drawEllipse(prev, r, r)
        p.restore()


class Bisect:
    """Bisect: drag a line over the view – the selected geometry is cut by the plane through that line
    (looking along the view). Fill / Clear Inner / Outer: Adjust Last Operation."""

    def __init__(self, tools, oneshot):
        self.t = tools
        self.oneshot = oneshot
        self.a = None
        self.b = None

    def name(self):
        return "Bisect"

    def text(self):
        return ("Bisect: drag a line over the selected geometry – it is cut along the line"
                + ("   (Esc / right click cancels)" if self.oneshot else ""))

    def press(self, ev, pos):
        if ev.button() == QtCore.Qt.RightButton:
            if self.oneshot:
                self.t.end()
                return True
            return False
        if ev.button() != QtCore.Qt.LeftButton:
            return False
        self.a = self.b = QtCore.QPointF(pos)
        return True

    def move(self, pos):
        if self.a is not None:
            self.b = QtCore.QPointF(pos)
            self.t.vp.update()
        return self.a is not None

    def release(self, ev, pos):
        if self.a is None or ev.button() != QtCore.Qt.LeftButton:
            return False
        a, b = self.a, QtCore.QPointF(pos)
        self.a = self.b = None
        if (b - a).manhattanLength() < 6:
            if self.oneshot:
                self.t.vp.status.emit("Bisect: drag a line.")
                return True
            self.t.vp.select_click(a.x(), a.y(), bool(ev.modifiers() & QtCore.Qt.ShiftModifier))
            return True
        if self.oneshot:
            self.t.end()
        bisect_line(self.t.vp, a, b)
        return True

    def key(self, ev):
        if ev.key() == QtCore.Qt.Key_Escape:
            self.a = self.b = None
            if self.oneshot:
                self.t.end()
            self.t.vp.update()
            return True
        return False

    def paint(self, p):
        if self.a is None or self.b is None:
            return
        from . import theme
        p.save()
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        p.setPen(QtGui.QPen(QtGui.QColor("#ffffff"), 1.5 * theme.ui_scale, QtCore.Qt.DashLine))
        p.drawLine(self.a, self.b)
        p.restore()


class MeshTools:
    """The Edit Mesh tools of one Qt view: the toolbar tool's session or a one-shot one (Ctrl+R, K, menus)."""

    def __init__(self, vp):
        self.vp = vp
        self.oneshot = None
        self._tool = None              # (tool, variant) of the tool session below
        self.session = None
        self._drag = None              # drag tools: press position until the drag starts

    # ---- which session
    def _tool_session(self):
        vp = self.vp
        try:
            if bpy.context.mode != "EDIT_MESH":
                return None
        except Exception:
            return None
        tool = vp.tools.tool
        if tool not in ("LOOP_CUT", "KNIFE"):
            self._tool, self.session = None, None
            return None
        variant = vp.tools.variant(tool)
        if self._tool != (tool, variant) or self.session is None:
            self._tool = (tool, variant)
            if tool == "LOOP_CUT":
                self.session = LoopCut(self, False, offset=variant == "OFFSET", cuts=tool_cuts())
            elif variant == "BISECT":
                self.session = Bisect(self, False)
            else:
                self.session = Knife(self, False)
        return self.session

    def current(self):
        if self.oneshot is not None:
            try:
                if bpy.context.mode != "EDIT_MESH":
                    self.oneshot = None
                    return None
            except Exception:
                return None
            return self.oneshot
        return self._tool_session()

    def start(self, session):
        if getattr(self.vp, "_vmodal", None) is not None:
            self.vp._vmodal.finish(True)
        self.oneshot = session
        self.vp.setFocus()
        self.vp.setMouseTracking(True)
        if hasattr(session, "move"):
            session.move(self.vp.mapFromGlobal(QtGui.QCursor.pos()).toPointF())
        self.vp.update()

    def end(self):
        if self.oneshot is not None:
            self.oneshot = None
        elif self.session is not None:
            self.session = None
            self._tool = None
        self.vp.update()

    def end_keep_tool(self):
        """A cut was made: a one-shot session ends, the tool's session starts over (fresh preview)."""
        if self.oneshot is not None:
            self.oneshot = None
        else:
            self.session = None
            self._tool = None
        self.vp.update()

    def active(self):
        return self.current() is not None

    def text(self):
        s = self.current()
        return s.text() if s is not None else ""

    def owns_key(self, ev):
        return self.oneshot is not None or (self.current() is not None and ev.key() in (
            QtCore.Qt.Key_Escape, QtCore.Qt.Key_Return, QtCore.Qt.Key_Enter))

    # ---- events from the viewport
    def press(self, ev, pos):
        s = self.current()
        if s is not None:
            return s.press(ev, pos)
        if ev.button() == QtCore.Qt.LeftButton and self._drag_tool():
            self._drag = (QtCore.QPointF(pos), ev.modifiers())
            return True
        return False

    def move(self, ev, pos):
        if self._drag is not None:
            start, mods = self._drag
            if (pos - start).manhattanLength() > 5:
                self._drag = None
                start_drag_tool(self.vp, self._drag_tool())
            return True
        s = self.current()
        if s is not None and hasattr(s, "move"):
            if ev.buttons() & (QtCore.Qt.MiddleButton | QtCore.Qt.RightButton):
                return False
            return s.move(pos)
        return False

    def release(self, ev, pos):
        if self._drag is not None and ev.button() == QtCore.Qt.LeftButton:
            start, mods = self._drag
            self._drag = None
            self.vp.select_click(start.x(), start.y(), bool(mods & QtCore.Qt.ShiftModifier))
            self.vp.update()
            return True
        s = self.current()
        if s is not None and hasattr(s, "release"):
            return s.release(ev, pos)
        return False

    def double_click(self, ev, pos):
        s = self.current()
        if s is not None and hasattr(s, "double_click"):
            return s.double_click(ev, pos)
        if s is not None:
            return True
        try:
            if bpy.context.mode != "EDIT_MESH" or ev.button() != QtCore.Qt.LeftButton:
                return False
        except Exception:
            return False
        return keymap_pick(self.vp, pos.x(), pos.y(), ev.modifiers(), True)

    def wheel(self, ev):
        s = self.current()
        return s is not None and hasattr(s, "wheel") and s.wheel(ev)

    def key(self, ev):
        s = self.current()
        return s is not None and s.key(ev)

    def paint(self, p):
        s = self.current()
        if s is None:
            return
        try:
            s.paint(p)
        except Exception as ex:
            bridge.log(f"{s.name()}: {ex}", "WARNING")

    def _drag_tool(self):
        try:
            if bpy.context.mode != "EDIT_MESH":
                return None
        except Exception:
            return None
        t = self.vp.tools.tool
        return t if t in DRAG_TOOLS else None


# ---------------------------------------------------------------- actions
def tool_cuts():
    try:
        return max(1, min(MAX_CUTS, int(QtCore.QSettings("QtShell", "QtShell").value("viewport/loop_cuts", 1))))
    except (TypeError, ValueError):
        return 1


def _object_index(ob):
    try:
        objs = list(bpy.context.objects_in_mode_unique_data)
        return objs.index(ob)
    except Exception:
        return 0


def _slide_sign(vp, ob, ref_world, u):
    """+1 when a positive edge slide moves the new loop towards u (screen direction), else -1 – tried on the
    mesh and put back."""
    r = _edit()
    if r is None:
        return 1.0
    ob, bm = r
    sel = [v for v in bm.verts if v.select]
    if not sel:
        return 1.0
    mw = ob.matrix_world
    inv = mw.inverted()
    near = min(sel, key=lambda v: (v.co - inv @ ref_world).length)
    ni = near.index
    saved = [(v.index, v.co.copy()) for v in sel]
    p0 = vp.project(mw @ near.co)
    with bridge.blender_context():
        try:
            bpy.ops.transform.edge_slide(value=0.5)
        except Exception:
            return 1.0
    r = _edit()
    if r is None:
        return 1.0
    ob, bm = r
    p1 = vp.project(mw @ bm.verts[ni].co)
    for i, co in saved:
        bm.verts[i].co = co
    bmesh.update_edit_mesh(ob.data, loop_triangles=True, destructive=False)
    if p0 is None or p1 is None:
        return 1.0
    d = p1 - p0
    return 1.0 if d.x() * u[0] + d.y() * u[1] >= 0 else -1.0


def _slide_modal(vp, drag, screen_dir=None, half_len=None, sign=1.0):
    from . import valuemodal

    class SlideModal(valuemodal.ValueModal):
        def mouse_move(self, pos, fine=False):
            if self.numeric:
                return
            if screen_dir is None:
                return super().mouse_move(pos, fine)
            d = pos - self.start_pos
            t = (d.x() * screen_dir[0] + d.y() * screen_dir[1]) / max(half_len, 1.0)
            if fine:
                t *= 0.1
            self.set_value(sign * t)

    spec = ("value", None, "factor", 0.0, -1.0, 1.0)
    m = SlideModal(vp, "transform.edge_slide", {}, None, spec)
    m.start_pos = vp.mapFromGlobal(QtGui.QCursor.pos()).toPointF()
    m.release_confirm = bool(drag)
    if getattr(vp, "_vmodal", None) is not None:
        vp._vmodal.finish(True)
    if not m.begin():
        return False
    vp._vmodal = m
    vp.setFocus()
    vp.grabMouse()
    vp.update()
    return True


def loop_cut(vp, ob, edge_index, cuts, drag, pos=None):
    """mesh.loopcut on the ring of the edge, then (one cut) the new loop slides with the mouse."""
    r = _edit()
    if r is None:
        return False
    ob, bm = r
    e = bm.edges[edge_index]
    mw = ob.matrix_world
    a, b = mw @ e.verts[0].co, mw @ e.verts[1].co
    res = bridge.run_op("mesh.loopcut", {"number_cuts": int(cuts), "smoothness": 0.0, "falloff": "INVERSE_SQUARE",
                                         "object_index": _object_index(ob), "edge_index": int(edge_index)})
    _cache.key = None
    if "FINISHED" not in res:
        vp.status.emit("Loop Cut: this edge can't be cut.")
        return False
    _after(vp)
    if int(cuts) != 1:
        return True
    pa, pb = vp.project(a), vp.project(b)
    if pa is None or pb is None:
        return _slide_modal(vp, drag)
    dx, dy = pb.x() - pa.x(), pb.y() - pa.y()
    ln = math.hypot(dx, dy)
    if ln < 1.0:
        return _slide_modal(vp, drag)
    u = (dx / ln, dy / ln)
    sign = _slide_sign(vp, ob, (a + b) * 0.5, u)
    return _slide_modal(vp, drag, u, ln * 0.5, sign)


def offset_cut(vp, ob, edge_index, drag):
    """Offset Edge Loop Cut: the loop of the edge gets two parallel loops that slide apart with the mouse."""
    r = _edit()
    if r is None:
        return False
    ob, bm = r
    loop = edge_loop(bm.edges[edge_index])
    _deselect_all(bm)
    for ed in loop:
        ed.select_set(True)
    bm.select_flush_mode()
    bmesh.update_edit_mesh(ob.data, loop_triangles=False, destructive=False)
    res = bridge.run_op("mesh.offset_edge_loops", {"use_cap_endpoint": False})
    _cache.key = None
    if "FINISHED" not in res:
        vp.status.emit("Offset Edge Loop Cut: this loop can't be offset.")
        return False
    _after(vp)
    return _slide_modal(vp, drag)


def knife_cut(vp, points, cut_through):
    """Cuts the edited mesh along the world points (Blender's Knife Project with a temporary cutter)."""
    from . import sculpt
    ob = bpy.context.edit_object
    if ob is None:
        return False
    if sculpt._sync_hidden(vp) is None:
        vp.status.emit("Knife: no 3D view to project from.")
        return False
    me = bpy.data.meshes.new("QtShell_knife")
    me.from_pydata([tuple(p) for p in points], [(i, i + 1) for i in range(len(points) - 1)], [])
    cut = bpy.data.objects.new("QtShell_knife", me)
    vl = bpy.context.view_layer
    others = [o for o in vl.objects if o.select_get() and o.mode != "EDIT"]
    ok = False
    try:
        bpy.context.scene.collection.objects.link(cut)
        for o in others:
            o.select_set(False)
        cut.select_set(True)
        vl.update()
        with bridge.blender_context():
            res = bpy.ops.mesh.knife_project(cut_through=bool(cut_through))
        ok = "FINISHED" in res
    except Exception as ex:
        bridge.log(f"Knife: {ex}", "WARNING")
    finally:
        try:
            bpy.data.objects.remove(cut)
        except Exception:
            pass
        try:
            bpy.data.meshes.remove(me)
        except Exception:
            pass
        for o in others:
            try:
                o.select_set(True)
            except Exception:
                pass
    _cache.key = None
    if ok:
        bridge.undo_push("Knife")
    else:
        vp.status.emit("Knife: nothing was cut (the line must cross faces you can see – Z cuts through).")
    vp.redraw_scene() if hasattr(vp, "redraw_scene") else None
    _after(vp)
    return ok


def bisect_line(vp, a, b):
    """mesh.bisect with the plane through the screen line a → b, looking along the view."""
    r = _edit()
    if r is None:
        return False
    ob, bm = r
    sel = [v for v in bm.verts if v.select and not v.hide]
    if not sel:
        vp.status.emit("Bisect: select the geometry to cut first.")
        return False
    mw = ob.matrix_world
    c = mw @ (sum((v.co for v in sel), Vector()) / len(sel))
    oa, da = vp.ray(a.x(), a.y())
    ob_, db = vp.ray(b.x(), b.y())
    fwd = vp.view_vectors()[2]

    def at_depth(o, d):
        den = d.dot(fwd)
        return o + d * ((c - o).dot(fwd) / den) if abs(den) > 1e-9 else o + d

    pa, pb = at_depth(oa, da), at_depth(ob_, db)
    om, dm = vp.ray((a.x() + b.x()) * 0.5, (a.y() + b.y()) * 0.5)
    n = (pb - pa).cross(dm)
    if n.length < 1e-9:
        return False
    n.normalize()
    res = bridge.run_op("mesh.bisect", {"plane_co": tuple(pa), "plane_no": tuple(n)})
    _cache.key = None
    _after(vp)
    return "FINISHED" in res


def start_drag_tool(vp, tool):
    """The drag tools: Extrude Region (along the normal), Inset, Bevel – following the mouse, released = done."""
    if tool == "EXTRUDE":
        from . import app
        win = app._win
        if win is None:
            return
        win._extrude_then_move("mesh.extrude_region", {}, normal=True)
        m = getattr(vp, "_modal", None)
        if m:
            m["drag"] = True
        return
    from . import valuemodal
    op = {"INSET": "mesh.inset", "BEVEL": "mesh.bevel"}[tool]
    if valuemodal.start(vp, op, {}) and getattr(vp, "_vmodal", None) is not None:
        vp._vmodal.release_confirm = True


def _mouse(vp):
    return vp.mapFromGlobal(QtGui.QCursor.pos()).toPointF()


def handle_op(vp, idname, props):
    """Operators of the menus / keys that are done here. True when handled."""
    if idname not in OPS:
        return False
    try:
        if bpy.context.mode != "EDIT_MESH":
            return False
    except Exception:
        return False
    tools = getattr(vp, "mesh_tools", None)
    if tools is None:
        return False
    if idname in NEEDS_BLENDER_VIEW:
        vp.status.emit(NEEDS_BLENDER_VIEW[idname])
        return True
    if idname == "mesh.loopcut_slide":
        sub = props.get("MESH_OT_loopcut") if isinstance(props.get("MESH_OT_loopcut"), dict) else {}
        tools.start(LoopCut(tools, True, cuts=sub.get("number_cuts", 1) or 1))
        return True
    if idname == "mesh.knife_tool":
        tools.start(Knife(tools, True, occlude=props.get("use_occlude_geometry", True)))
        return True
    if idname == "mesh.bisect":
        if "plane_no" in props or "plane_co" in props:
            return False
        tools.start(Bisect(tools, True))
        return True
    if idname == "mesh.offset_edge_loops_slide":
        sub = props.get("MESH_OT_offset_edge_loops")
        res = bridge.run_op("mesh.offset_edge_loops", dict(sub) if isinstance(sub, dict) else {})
        if "FINISHED" in res:
            _after(vp)
            _slide_modal(vp, False)
        return True
    if idname in ("mesh.screw", "mesh.spin"):
        if "axis" in props:
            return False
        p = dict(props)
        fwd = vp.view_vectors()[2]
        p["axis"] = tuple(-fwd)
        p.setdefault("center", tuple(bpy.context.scene.cursor.location))
        bridge.run_op(idname, p)
        _after(vp)
        return True
    pos = _mouse(vp)
    if idname in ("mesh.loop_select", "mesh.edgering_select"):
        if any(k in props for k in ("edge_index", "vert_index", "face_index")):
            return False
        loop_select_at(vp, pos.x(), pos.y(), extend=props.get("extend", False),
                       deselect=props.get("deselect", False), toggle=props.get("toggle", False),
                       ring=idname == "mesh.edgering_select" or props.get("ring", False))
        return True
    if idname == "mesh.shortest_path_pick":
        if "index" in props:
            return False
        shortest_path_at(vp, pos.x(), pos.y(), use_fill=props.get("use_fill", False))
        return True
    if idname == "mesh.select_linked_pick":
        if "index" in props:
            return False
        select_linked_at(vp, pos.x(), pos.y(), deselect=props.get("deselect", False),
                         delimit=props.get("delimit"))
        return True
    if idname == "mesh.dupli_extrude_cursor":
        return extrude_to_mouse(vp, pos)
    return False


def extrude_to_mouse(vp, pos):
    """Extrude to Cursor or Add (Blender: Ctrl + right click): the selection is extruded to the point under
    the mouse; with nothing selected a new vertex is added there."""
    r = _edit()
    if r is None:
        return True
    ob, bm = r
    mw = ob.matrix_world
    sel = [v for v in bm.verts if v.select and not v.hide]
    ref = mw @ (sum((v.co for v in sel), Vector()) / len(sel)) if sel else bpy.context.scene.cursor.location
    o, d = vp.ray(pos.x(), pos.y())
    fwd = vp.view_vectors()[2]
    den = d.dot(fwd)
    if abs(den) < 1e-9:
        return True
    target = o + d * ((ref - o).dot(fwd) / den)
    if not sel:
        v = bm.verts.new(mw.inverted() @ target)
        _deselect_all(bm)
        v.select = True
        bm.select_history.add(v)
        bmesh.update_edit_mesh(ob.data)
        bridge.undo_push("Extrude to Cursor or Add")
        _after(vp)
        return True
    res = bridge.run_op("mesh.extrude_region", {})
    if "FINISHED" not in res:
        return True
    r = _edit()
    ob, bm = r
    off = mw.inverted().to_3x3() @ (target - ref)
    for v in bm.verts:
        if v.select and not v.hide:
            v.co += off
    bmesh.update_edit_mesh(ob.data)
    bridge.undo_push("Extrude to Cursor or Add")
    _after(vp)
    return True
