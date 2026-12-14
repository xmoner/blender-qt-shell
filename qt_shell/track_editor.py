"""Track Editor – motion tracking like Blender's Movie Clip Editor, made simpler (Window → Track Editor…).

The editor is a guided workflow: the panel on the right has numbered steps
  1 Clip   – open a movie / image sequence (or pick a clip of the file), use its frames for the scene;
  2 Points – Find Points (Blender's Detect Features with an Amount slider instead of thresholds), or
             double click / Ctrl+click into the picture to add a point there; Quality preset Fast /
             Balanced / Precise sets pattern / search sizes, motion model and correlation;
  3 Track  – track the selected points forwards / backwards (whole clip or one frame), Auto Track = find
             points and track them both ways;
  4 Clean  – remove short tracks / tracks with a big error, delete the selected ones;
  5 Solve  – solve the camera; the error is shown in colour with a verdict;
  6 Scene  – Apply to Camera (Camera Solver constraint, the clip as the camera background, lens, frame
             range, resolution), floor / origin / X axis / scale from the selected points, empties.
The frame bar under the picture shows how many points are tracked on every frame – red where there are
fewer than 8 (the camera can't be solved there), so it is clear where more points are needed. A hint line
says what to do next.

The picture: a separate Blender in the background (`blender -b --factory-startup`, no window, no GPU) renders
the clip once through a sequencer scene into JPEG files in %TEMP%/qtshell_track_frames (`FrameDecoder`) –
the editor shows the frames as they appear; image sequences Qt can read are read directly. Decoded frames are
cached in memory (LRU, about 600 MB). (0.140.0 decoded with Image.gl_load(frame) – GPU uploads that hung and
crashed Blender with the Vulkan backend.)

Tracks are copied on refresh (`STrack`, by name – painting never reads Blender's data), every edit reads
them again. Blender's clip.* operators run in a borrowed Clip Editor area (`clip_context`).
Python: qt_shell.api.track_editor().
"""
import math
import os
import re
import tempfile
import time
import traceback
from collections import OrderedDict
from contextlib import contextmanager

import bpy
from PySide6 import QtCore, QtGui, QtWidgets

from . import bridge, theme, pytips, keymap
from .dockable import Dockable

PY = "import qt_shell\nte = qt_shell.api.track_editor()\n"
SETTINGS = "QtShell"
MIN_TRACKS = 8                               # the solver needs at least 8 common tracks
CACHE_BYTES = 600 * 1024 * 1024
PATH_FRAMES = 20                              # path drawn before / after the current frame

SEL_COLOR = QtGui.QColor("#ffb43a")
TRACK_COLOR = QtGui.QColor("#e8e8e8")
GOOD_COLOR = QtGui.QColor("#5fd068")
OK_COLOR = QtGui.QColor("#e8d44d")
BAD_COLOR = QtGui.QColor("#ff5a4e")
LOCK_COLOR = QtGui.QColor("#8a8a8a")
EST_COLOR = QtGui.QColor("#7ab6ff")           # marker shown from an earlier frame (not tracked here)

QUALITY = {   # preset: pattern px, search px, motion model, correlation min, match
    "FAST": (15, 61, "Loc", 0.70, "PREV_FRAME"),
    "BALANCED": (21, 81, "Loc", 0.75, "KEYFRAME"),
    "PRECISE": (31, 121, "LocScale", 0.85, "KEYFRAME"),
}
AMOUNT = {    # Find Points amount: detect threshold, minimum distance (px at 1920 width)
    "FEW": (0.5, 160), "NORMAL": (0.25, 100), "MANY": (0.08, 60),
}
MOTION_MODELS = [("Loc", "Location"), ("LocRot", "Location + Rotation"), ("LocScale", "Location + Scale"),
                 ("LocRotScale", "Location + Rotation + Scale"), ("Affine", "Affine"),
                 ("Perspective", "Perspective")]
MATCHES = [("KEYFRAME", "Keyframe (stable)"), ("PREV_FRAME", "Previous frame (follows changes)")]


# ---------------------------------------------------------------- Blender helpers
def get_clip(name):
    return bpy.data.movieclips.get(name) if name else None


def clip_frame(clip, scene_frame):
    """Scene frame → the clip's own frame number (markers are stored in clip frames)."""
    return int(scene_frame) - int(clip.frame_start) + 1


def scene_frame(clip, cframe):
    return int(cframe) + int(clip.frame_start) - 1


@contextmanager
def clip_context(clip):
    """A Clip Editor area of a hidden Blender window showing `clip`, for bpy.ops.clip.* (borrowed for a moment)."""
    if not bridge.ensure_view3d():
        raise RuntimeError("No Blender window.")
    win, area = bridge.spare_area(("DOPESHEET_EDITOR", "GRAPH_EDITOR", "IMAGE_EDITOR"))
    if area is None:
        raise RuntimeError("No Blender editor area to borrow for the Clip Editor.")
    old = area.ui_type
    try:
        area.ui_type = "CLIP_EDITOR"
        sp = area.spaces.active
        sp.clip = clip
        try:
            sp.mode = "TRACKING"
            sp.view = "CLIP"
        except Exception:
            pass
        region = next(r for r in area.regions if r.type == "WINDOW")
        with bpy.context.temp_override(window=win, screen=win.screen, area=area, region=region, space_data=sp,
                                       edit_movieclip=clip):
            yield sp
    finally:
        try:
            area.ui_type = old
        except Exception:
            pass


def run_clip_op(clip, name, **props):
    """Runs bpy.ops.clip.<name> on `clip` (selected tracks, current scene frame). Returns (result, message)."""
    op = getattr(bpy.ops.clip, name)
    try:
        with clip_context(clip):
            if not op.poll():
                return {"CANCELLED"}, f"{name}: can't run here (nothing selected?)"
            return op("EXEC_DEFAULT", **props), ""
    except Exception as ex:
        msg = str(ex).strip().replace("Error: ", "")
        bridge.log(f"Track Editor {name}: {msg}", "WARNING")
        return {"CANCELLED"}, msg


# ---------------------------------------------------------------- frames of the clip as QImages
_SEQ_NUM = re.compile(r"(\d+)(?=\.[^.]+$)")


def _sequence_file(clip, cframe):
    """Image sequence: the file of the clip frame (numbering of the clip's file + frame)."""
    path = bpy.path.abspath(clip.filepath)
    m = _SEQ_NUM.search(os.path.basename(path))
    if not m:
        return None
    num = int(m.group(1)) + int(cframe) - 1 + int(getattr(clip, "frame_offset", 0))
    name = os.path.basename(path)
    name = name[:m.start(1)] + str(num).zfill(len(m.group(1))) + name[m.end(1):]
    return os.path.join(os.path.dirname(path), name)


# Movie frames are decoded by a separate Blender in the background (no window, no GPU): it renders the clip
# through a sequencer scene into JPEG files once, the editor shows them as they appear. Decoding in this Blender
# (Image.gl_load(frame) + pixels) went through the GPU – with the Vulkan backend repeated texture uploads hung
# for 30 s and crashed Blender (owner's report on 0.140.0).
CACHE_ROOT = os.path.join(tempfile.gettempdir(), "qtshell_track_frames")
KEEP_CACHES = 6                                    # newest clip caches kept in %TEMP%
MAX_WIDTH = 1920                                   # bigger clips are decoded smaller (the view only shows them)

_DECODE_SCRIPT = r"""
import bpy, json, os, sys
args = json.load(open(sys.argv[sys.argv.index("--") + 1], encoding="utf-8"))
sc = bpy.data.scenes.new("qtshell_track_frames")
r = sc.render
r.resolution_x, r.resolution_y = args["size"]
r.resolution_percentage = args["percent"]
r.pixel_aspect_x = r.pixel_aspect_y = 1.0
r.use_sequencer = True
r.image_settings.file_format = "JPEG"
r.image_settings.quality = 90
r.filepath = os.path.join(args["folder"], "f_#####")
try:
    sc.view_settings.view_transform = "Standard"
    sc.view_settings.look = "None"
except Exception:
    pass
se = sc.sequence_editor_create()
coll = se.strips if hasattr(se, "strips") else se.sequences
if args["source"] == "MOVIE":
    st = coll.new_movie("clip", args["path"], 1, 1 - args["offset"])
else:
    files = args["files"]
    st = coll.new_image("clip", files[0], 1, 1)
    for f in files[1:]:
        st.elements.append(os.path.basename(f))
try:
    st.colorspace_settings.name = args["colorspace"]
except Exception:
    pass
sc.frame_start = 1
sc.frame_end = args["frames"]
bpy.ops.render.render(animation=True, scene=sc.name)
json.dump({"frames": args["frames"]}, open(os.path.join(args["folder"], "done.json"), "w"))
"""


class FrameDecoder:
    """Background decoding of a clip into JPEG frames (one folder per clip file / size / length)."""

    def __init__(self):
        self.procs = {}                              # folder → Popen

    def folder(self, clip):
        import hashlib
        path = bpy.path.abspath(clip.filepath)
        try:
            st = os.stat(path)
            stamp = f"{st.st_size}:{int(st.st_mtime)}"
        except OSError:
            stamp = "?"
        key = f"{path}|{stamp}|{clip.frame_duration}|{getattr(clip, 'frame_offset', 0)}|{clip.source}"
        h = hashlib.sha1(key.encode("utf-8", "replace")).hexdigest()[:12]
        safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", os.path.splitext(os.path.basename(path))[0])[:40]
        return os.path.join(CACHE_ROOT, f"{safe}_{h}")

    def frame_path(self, clip, cframe):
        return os.path.join(self.folder(clip), f"f_{int(cframe):05d}.jpg")

    def done(self, clip):
        return os.path.exists(os.path.join(self.folder(clip), "done.json"))

    def running(self, clip):
        p = self.procs.get(self.folder(clip))
        return p is not None and p.poll() is None

    def failed(self, clip):
        p = self.procs.get(self.folder(clip))
        return p is not None and p.poll() not in (None, 0) and not self.done(clip)

    def count(self, clip):
        try:
            return sum(1 for n in os.listdir(self.folder(clip)) if n.startswith("f_") and n.endswith(".jpg"))
        except OSError:
            return 0

    def ensure(self, clip):
        """Starts the background decoding of the clip unless its frames are ready / being made."""
        folder = self.folder(clip)
        if self.done(clip) or self.running(clip) or folder in self.procs:
            return
        import json
        import subprocess
        os.makedirs(folder, exist_ok=True)
        self._prune(folder)
        w, h = (int(v) for v in clip.size)
        percent = 100 if w <= MAX_WIDTH else max(10, int(100 * MAX_WIDTH / max(1, w)))
        args = {"folder": folder, "path": bpy.path.abspath(clip.filepath), "size": [max(1, w), max(1, h)],
                "percent": percent, "frames": max(1, int(clip.frame_duration)),
                "offset": int(getattr(clip, "frame_offset", 0)), "source": clip.source,
                "colorspace": clip.colorspace_settings.name, "files": []}
        if clip.source == "SEQUENCE":
            args["files"] = [_sequence_file(clip, k) for k in range(1, args["frames"] + 1)]
        with open(os.path.join(folder, "args.json"), "w", encoding="utf-8") as f:
            json.dump(args, f)
        with open(os.path.join(folder, "decode.py"), "w", encoding="utf-8") as f:
            f.write(_DECODE_SCRIPT)
        cmd = [bpy.app.binary_path, "-b", "--factory-startup", "--python-exit-code", "1",
               "--python", os.path.join(folder, "decode.py"), "--", os.path.join(folder, "args.json")]
        flags = 0x08000000 if os.name == "nt" else 0         # CREATE_NO_WINDOW
        try:
            log = open(os.path.join(folder, "decode.log"), "w", encoding="utf-8")
            self.procs[folder] = subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT,
                                                  stdin=subprocess.DEVNULL, creationflags=flags)
            bridge.log(f"Track Editor: decoding {clip.name} in the background ({args['frames']} frames)", "INFO")
        except Exception as ex:
            bridge.log(f"Track Editor: can't start the frame decoder: {ex}", "WARNING")

    def _prune(self, keep):
        """Only the newest few clip caches stay in %TEMP%."""
        import shutil
        try:
            dirs = [os.path.join(CACHE_ROOT, d) for d in os.listdir(CACHE_ROOT)]
        except OSError:
            return
        dirs = sorted((d for d in dirs if os.path.isdir(d) and d != keep), key=os.path.getmtime, reverse=True)
        for d in dirs[KEEP_CACHES - 1:]:
            if d in self.procs and self.procs[d].poll() is None:
                continue
            shutil.rmtree(d, ignore_errors=True)

    def stop_all(self):
        for p in self.procs.values():
            try:
                if p.poll() is None:
                    p.terminate()
            except Exception:
                pass


DECODER = FrameDecoder()


def read_frame(clip, cframe):
    """QImage of the clip frame `cframe` – None while it isn't decoded yet (the background decoder makes it)."""
    if clip.source == "SEQUENCE":
        f = _sequence_file(clip, cframe)
        if f and os.path.exists(f):
            q = QtGui.QImage(f)
            if not q.isNull():
                return q.convertToFormat(QtGui.QImage.Format_RGB32)
    f = DECODER.frame_path(clip, cframe)
    nxt = DECODER.frame_path(clip, int(cframe) + 1)
    # a file is complete once the next one exists or the decoder finished
    if os.path.exists(f) and (DECODER.done(clip) or os.path.exists(nxt) or int(cframe) >= int(clip.frame_duration)
                              and not DECODER.running(clip)):
        q = QtGui.QImage(f)
        if not q.isNull():
            return q
    DECODER.ensure(clip)
    return None


class FrameCache:
    """LRU of decoded frames: (clip name, filepath, clip frame) → QImage."""

    def __init__(self, budget=CACHE_BYTES):
        self.budget = budget
        self.items = OrderedDict()
        self.bytes = 0

    def key(self, clip, cframe):
        return (clip.name, clip.filepath, int(cframe))

    def get(self, clip, cframe):
        k = self.key(clip, cframe)
        q = self.items.get(k)
        if q is not None:
            self.items.move_to_end(k)
        return q

    def has(self, clip, cframe):
        return self.key(clip, cframe) in self.items

    def put(self, clip, cframe, q):
        if q is None:
            return
        k = self.key(clip, cframe)
        if k in self.items:
            return
        self.items[k] = q
        self.bytes += q.sizeInBytes()
        while self.bytes > self.budget and len(self.items) > 1:
            _k, old = self.items.popitem(last=False)
            self.bytes -= old.sizeInBytes()

    def clear(self):
        self.items.clear()
        self.bytes = 0


# ---------------------------------------------------------------- copies of the tracks (painting reads these)
class SMarker:
    __slots__ = ("frame", "co", "mute", "keyed", "pattern", "search")

    def __init__(self, frame, co, mute, keyed, pattern=None, search=None):
        self.frame = frame
        self.co = co
        self.mute = mute
        self.keyed = keyed
        self.pattern = pattern                    # 4 corners relative to co (normalized)
        self.search = search                      # (min, max) relative to co


class STrack:
    def __init__(self, t, cframe):
        self.name = t.name
        self.select = bool(t.select)
        self.hide = bool(t.hide)
        self.lock = bool(t.lock)
        self.has_bundle = bool(t.has_bundle)
        self.error = float(t.average_error) if t.has_bundle else None
        self.color = tuple(t.color) if t.use_custom_color else None
        self.motion_model = t.motion_model
        self.pattern_match = t.pattern_match
        self.correlation_min = float(t.correlation_min)
        self.frames_limit = int(t.frames_limit)
        self.margin = int(t.margin)
        n = len(t.markers)
        self.frames = []                          # sorted clip frames of enabled markers
        self.co = {}                              # frame → (x, y) normalized, y up
        self.muted = set()
        self.keyed = set()
        if n:
            try:
                import numpy as np
                fr = np.empty(n, np.int32)
                co = np.empty(n * 2, np.float32)
                mu = np.zeros(n, bool)
                ke = np.zeros(n, bool)
                t.markers.foreach_get("frame", fr)
                t.markers.foreach_get("co", co)
                t.markers.foreach_get("mute", mu)
                t.markers.foreach_get("is_keyed", ke)
                for i in range(n):
                    f = int(fr[i])
                    self.co[f] = (float(co[2 * i]), float(co[2 * i + 1]))
                    if mu[i]:
                        self.muted.add(f)
                    if ke[i]:
                        self.keyed.add(f)
            except Exception:
                for m in t.markers:
                    self.co[m.frame] = tuple(m.co)
                    if m.mute:
                        self.muted.add(m.frame)
                    if m.is_keyed:
                        self.keyed.add(m.frame)
        self.frames = sorted(f for f in self.co if f not in self.muted)
        self.all_frames = sorted(self.co)
        self.cur = None                           # SMarker at the editor's frame (exact or the one before)
        self.exact = False
        m = t.markers.find_frame(cframe, exact=False) if n else None
        if m is not None and not m.mute:
            self.exact = m.frame == cframe
            self.cur = SMarker(m.frame, tuple(m.co), m.mute, m.is_keyed,
                               [tuple(c) for c in m.pattern_corners], (tuple(m.search_min), tuple(m.search_max)))

    def first(self):
        return self.frames[0] if self.frames else None

    def last(self):
        return self.frames[-1] if self.frames else None

    def length(self):
        return len(self.frames)

    def pattern_px(self, size):
        """Pattern width in pixels at the current marker."""
        if self.cur is None or not self.cur.pattern:
            return 0
        xs = [c[0] for c in self.cur.pattern]
        return int(round((max(xs) - min(xs)) * size[0]))

    def search_px(self, size):
        if self.cur is None or not self.cur.search:
            return 0
        return int(round((self.cur.search[1][0] - self.cur.search[0][0]) * size[0]))


def error_color(err):
    if err is None:
        return TRACK_COLOR
    if err < 0.3:
        return GOOD_COLOR
    if err < 1.0:
        return OK_COLOR
    return BAD_COLOR


# ---------------------------------------------------------------- the picture with the markers
class ClipView(QtWidgets.QWidget):
    """The frame of the clip with the tracks: click = select, drag = move a marker / box select,
    double click / Ctrl+click on an empty spot = new point, wheel = zoom, middle mouse (Alt+middle) = pan."""

    def __init__(self, ed):
        super().__init__(ed)
        self.ed = ed
        self.setMouseTracking(True)
        self.setFocusPolicy(QtCore.Qt.StrongFocus)
        self.setMinimumSize(theme.px(320), theme.px(200))
        self.zoom = 1.0
        self.center = QtCore.QPointF(0.5, 0.5)    # image point (normalized, y down) in the middle of the view
        self._fit = True
        self._drag = None
        self.image = None

    # --- coordinates: normalized clip space (x right, y up) ↔ widget
    def _scale(self):
        size = self.ed.clip_size()
        if not size[0] or not size[1]:
            return 1.0
        return self.zoom * min(self.width() / size[0], self.height() / size[1])

    def to_widget(self, u, v):
        w, h = self.ed.clip_size()
        s = self._scale()
        x = (u - self.center.x()) * w * s + self.width() / 2
        y = ((1.0 - v) - self.center.y()) * h * s + self.height() / 2
        return QtCore.QPointF(x, y)

    def to_clip(self, p):
        w, h = self.ed.clip_size()
        s = self._scale()
        if not w or not h:
            return 0.0, 0.0
        u = (p.x() - self.width() / 2) / (w * s) + self.center.x()
        yd = (p.y() - self.height() / 2) / (h * s) + self.center.y()
        return u, 1.0 - yd

    def frame_all(self):
        self.zoom = 1.0
        self.center = QtCore.QPointF(0.5, 0.5)
        self.update()

    def frame_selected(self):
        sel = [t for t in self.ed.tracks if t.select and t.cur is not None]
        if not sel:
            self.frame_all()
            return
        xs = [t.cur.co[0] for t in sel]
        ys = [1.0 - t.cur.co[1] for t in sel]
        self.center = QtCore.QPointF((min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2)
        span = max(max(xs) - min(xs), max(ys) - min(ys), 0.08)
        self.zoom = max(1.0, min(16.0, 0.7 / span))
        self.update()

    # --- painting
    def paintEvent(self, ev):
        p = QtGui.QPainter(self)
        p.fillRect(self.rect(), QtGui.QColor("#1e1e1e"))
        clip = self.ed.clip()
        if clip is None:
            p.setPen(QtGui.QColor("#9a9a9a"))
            p.drawText(self.rect(), QtCore.Qt.AlignCenter,
                       "No clip – step 1: Open a movie or an image sequence\n(or drop one here)")
            return
        p.setRenderHint(QtGui.QPainter.SmoothPixmapTransform, self.zoom < 2.0)
        tl = self.to_widget(0.0, 1.0)
        br = self.to_widget(1.0, 0.0)
        target = QtCore.QRectF(tl, br)
        if self.image is not None:
            p.drawImage(target, self.image)
        else:
            p.fillRect(target, QtGui.QColor("#2b2b2b"))
            p.setPen(QtGui.QColor("#b8b8b8"))
            p.drawText(target, QtCore.Qt.AlignCenter, self.ed.decode_text() or "reading the frame…")
        p.setPen(QtGui.QPen(QtGui.QColor("#555555"), 1))
        p.setBrush(QtCore.Qt.NoBrush)
        p.drawRect(target)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        cf = self.ed.cframe()
        for t in self.ed.tracks:
            if t.hide:
                continue
            self._paint_path(p, t, cf)
        for t in sorted(self.ed.tracks, key=lambda t: t.select):
            if not t.hide and t.cur is not None:
                self._paint_marker(p, t)
        if self._drag and self._drag.get("kind") == "box":
            r = QtCore.QRectF(self._drag["start"], self._drag["pos"]).normalized()
            p.setPen(QtGui.QPen(QtGui.QColor(255, 255, 255, 180), 1, QtCore.Qt.DashLine))
            p.setBrush(QtGui.QColor(255, 255, 255, 25))
            p.drawRect(r)
        # info
        p.setPen(QtGui.QColor("#d8d8d8"))
        f = theme.font(0.9) if hasattr(theme, "font") else p.font()
        p.setFont(f)
        n = sum(1 for t in self.ed.tracks if t.cur is not None and t.exact)
        txt = f"Frame {self.ed.frame}   ·   {n} points tracked here"
        if n < MIN_TRACKS and self.ed.tracks:
            txt += f"  (the solver needs {MIN_TRACKS})"
        p.drawText(QtCore.QRectF(8, 4, self.width() - 16, 20), QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter, txt)
        p.end()

    def _color(self, t):
        if t.select:
            return SEL_COLOR
        if t.lock:
            return LOCK_COLOR
        if t.color is not None:
            return QtGui.QColor.fromRgbF(*t.color[:3])
        return error_color(t.error)

    def _paint_path(self, p, t, cf):
        pts = [(f, t.co[f]) for f in range(cf - PATH_FRAMES, cf + PATH_FRAMES + 1)
               if f in t.co and f not in t.muted]
        if len(pts) < 2:
            return
        base = self._color(t)
        for (f0, a), (f1, b) in zip(pts, pts[1:]):
            if f1 - f0 != 1:
                continue
            c = QtGui.QColor(base)
            c.setAlpha(int(200 * (1.0 - min(abs(f0 - cf), PATH_FRAMES) / (PATH_FRAMES + 1))) + 30)
            if f0 >= cf:
                c = c.lighter(115)
            p.setPen(QtGui.QPen(c, 1.2 if not t.select else 1.8))
            p.drawLine(self.to_widget(*a), self.to_widget(*b))

    def _paint_marker(self, p, t):
        m = t.cur
        col = self._color(t)
        if not t.exact:
            col = QtGui.QColor(EST_COLOR) if not t.select else col
        x, y = m.co
        c = self.to_widget(x, y)
        style = QtCore.Qt.SolidLine if t.exact else QtCore.Qt.DashLine
        # pattern
        if m.pattern:
            poly = QtGui.QPolygonF([self.to_widget(x + q[0], y + q[1]) for q in m.pattern])
            p.setPen(QtGui.QPen(QtGui.QColor(0, 0, 0, 150), 3))
            p.setBrush(QtCore.Qt.NoBrush)
            p.drawPolygon(poly)
            p.setPen(QtGui.QPen(col, 1.6 if t.select else 1.1, style))
            p.drawPolygon(poly)
        # search area of the selected points
        if t.select and m.search:
            a = self.to_widget(x + m.search[0][0], y + m.search[1][1])
            b = self.to_widget(x + m.search[1][0], y + m.search[0][1])
            p.setPen(QtGui.QPen(QtGui.QColor(col.red(), col.green(), col.blue(), 120), 1, QtCore.Qt.DotLine))
            p.drawRect(QtCore.QRectF(a, b))
        # centre
        r = theme.px(4)
        p.setPen(QtGui.QPen(col, 1.4))
        p.drawLine(QtCore.QPointF(c.x() - r, c.y()), QtCore.QPointF(c.x() + r, c.y()))
        p.drawLine(QtCore.QPointF(c.x(), c.y() - r), QtCore.QPointF(c.x(), c.y() + r))
        if m.frame in t.keyed and t.exact:            # a keyframe set by hand: small filled square
            p.setBrush(col)
            p.drawRect(QtCore.QRectF(c.x() - 2.5, c.y() - 2.5, 5, 5))
            p.setBrush(QtCore.Qt.NoBrush)
        if t.select or self.zoom >= 2.5:
            label = t.name if t.error is None else f"{t.name}  {t.error:.2f}px"
            p.setPen(QtGui.QColor(0, 0, 0, 200))
            p.drawText(QtCore.QPointF(c.x() + r + 5, c.y() - r - 3), label)
            p.setPen(col)
            p.drawText(QtCore.QPointF(c.x() + r + 4, c.y() - r - 4), label)

    # --- hit test
    def hit(self, pos):
        """Name of the track under pos (pattern box or centre), the selected ones first."""
        best, bd = None, None
        for t in sorted(self.ed.tracks, key=lambda t: not t.select):
            if t.hide or t.cur is None:
                continue
            m = t.cur
            c = self.to_widget(*m.co)
            d = math.hypot(c.x() - pos.x(), c.y() - pos.y())
            inside = False
            if m.pattern:
                poly = QtGui.QPolygonF([self.to_widget(m.co[0] + q[0], m.co[1] + q[1]) for q in m.pattern])
                inside = poly.containsPoint(pos, QtCore.Qt.OddEvenFill)
            if inside or d < theme.px(9):
                if bd is None or d < bd:
                    best, bd = t.name, d
        return best

    # --- mouse
    def mousePressEvent(self, ev):
        self.setFocus()
        pos = ev.position()
        mods = ev.modifiers()
        if ev.button() == QtCore.Qt.MiddleButton:
            self._drag = {"kind": "pan", "last": pos}
            return
        if ev.button() == QtCore.Qt.RightButton:
            name = self.hit(pos)
            if name and not self.ed.track_copy(name).select:
                self.ed.select([name])
            self.ed.build_context_menu(self).exec(ev.globalPosition().toPoint())
            return
        if ev.button() != QtCore.Qt.LeftButton or self.ed.clip() is None:
            return
        name = self.hit(pos)
        if name is None and mods & QtCore.Qt.ControlModifier:
            self.ed.add_point(*self._px(pos))
            return
        if name is not None:
            t = self.ed.track_copy(name)
            if mods & QtCore.Qt.ShiftModifier:
                self.ed.select([name], add=True, toggle=True)
                return
            if not t.select:
                self.ed.select([name])
            self._drag = {"kind": "move", "start": pos, "pos": pos, "name": name, "moved": False,
                          "reload": bridge.Flags.reload_count,
                          "orig": {s.name: s.cur.co for s in self.ed.tracks if s.select and s.cur is not None}}
            return
        self._drag = {"kind": "box", "start": pos, "pos": pos, "add": bool(mods & QtCore.Qt.ShiftModifier)}

    def _px(self, pos):
        u, v = self.to_clip(pos)
        w, h = self.ed.clip_size()
        return u * w, v * h

    def mouseMoveEvent(self, ev):
        d = self._drag
        pos = ev.position()
        if d is None:
            name = self.hit(pos)
            self.setCursor(QtCore.Qt.SizeAllCursor if name else QtCore.Qt.CrossCursor)
            return
        if d["kind"] == "pan":
            w, h = self.ed.clip_size()
            s = self._scale()
            if w and h:
                dx = (pos.x() - d["last"].x()) / (w * s)
                dy = (pos.y() - d["last"].y()) / (h * s)
                self.center = QtCore.QPointF(self.center.x() - dx, self.center.y() - dy)
            d["last"] = pos
            self.update()
            return
        d["pos"] = pos
        if d["kind"] == "move":
            if bridge.Flags.reload_count != d["reload"]:       # undone while dragging – data is gone
                self._drag = None
                return
            if not d["moved"] and (pos - d["start"]).manhattanLength() < 3:
                return
            d["moved"] = True
            u0, v0 = self.to_clip(d["start"])
            u1, v1 = self.to_clip(pos)
            fine = 0.25 if ev.modifiers() & QtCore.Qt.ShiftModifier else 1.0
            du, dv = (u1 - u0) * fine, (v1 - v0) * fine
            for t in self.ed.tracks:                           # preview on the copies
                o = d["orig"].get(t.name)
                if o is not None and t.cur is not None:
                    t.cur.co = (o[0] + du, o[1] + dv)
            d["delta"] = (du, dv)
        self.update()

    def mouseReleaseEvent(self, ev):
        d, self._drag = self._drag, None
        if d is None:
            return
        if d["kind"] == "move":
            if d.get("moved") and "delta" in d and bridge.Flags.reload_count == d["reload"]:
                self.ed.move_selected(*d["delta"])
            elif not d.get("moved"):
                self.ed.select([d["name"]])                   # a click picks just this point
        elif d["kind"] == "box":
            r = QtCore.QRectF(d["start"], d["pos"]).normalized()
            if r.width() < 3 and r.height() < 3:
                if not d["add"]:
                    self.ed.select([])
            else:
                names = [t.name for t in self.ed.tracks if not t.hide and t.cur is not None
                         and r.contains(self.to_widget(*t.cur.co))]
                self.ed.select(names, add=d["add"])
        self.update()

    def mouseDoubleClickEvent(self, ev):
        if ev.button() == QtCore.Qt.LeftButton and self.ed.clip() is not None and self.hit(ev.position()) is None:
            self._drag = None
            self.ed.add_point(*self._px(ev.position()))

    def wheelEvent(self, ev):
        dy = ev.angleDelta().y() / 120.0
        if not dy:
            return
        pos = ev.position()
        before = self.to_clip(pos)
        self.zoom = max(0.1, min(64.0, self.zoom * (1.2 ** dy)))
        after = self.to_clip(pos)
        self.center = QtCore.QPointF(self.center.x() + before[0] - after[0],
                                     self.center.y() - (before[1] - after[1]))
        self.update()

    # --- keys / drops
    def event(self, ev):
        if ev.type() == QtCore.QEvent.ShortcutOverride and self.ed.owns_key(ev):
            ev.accept()
            return True
        return super().event(ev)

    def keyPressEvent(self, ev):
        if ev.key() == QtCore.Qt.Key_Escape and self._drag:
            self._drag = None
            self.ed.refresh(force=True)
            return
        if not self.ed.handle_key(ev):
            super().keyPressEvent(ev)

    def qtshell_python_at(self, w, pos):
        name = self.hit(pos)
        if name:
            return PY + f"te.select([{name!r}])\nprint(te.track_info({name!r}))"
        if self.ed.clip() is not None:
            x, y = self._px(pos)
            return PY + f"te.add_point({x:.1f}, {y:.1f})   # a new point here (pixels, from the bottom left)"
        return PY + "te.open_dialog()   # te.open_clip(path) opens a file directly"


class FrameBar(QtWidgets.QWidget):
    """Frames of the clip: coverage (points tracked per frame – red below 8), the selected points' ranges,
    the current frame; click / drag = go to the frame."""

    def __init__(self, ed):
        super().__init__(ed)
        self.ed = ed
        self.setMinimumHeight(theme.px(34))
        self.setMaximumHeight(theme.px(34))
        self.setMouseTracking(True)
        self._drag = False

    def _range(self):
        clip = self.ed.clip()
        if clip is None:
            return 1, 100
        return int(clip.frame_start), int(clip.frame_start) + max(1, int(clip.frame_duration)) - 1

    def x_of(self, f):
        a, b = self._range()
        w = self.width() - 2
        return 1 + (f - a + 0.5) * w / max(1, b - a + 1)

    def f_of(self, x):
        a, b = self._range()
        w = self.width() - 2
        return int(max(a, min(b, a + math.floor((x - 1) * (b - a + 1) / max(1, w)))))

    def paintEvent(self, ev):
        p = QtGui.QPainter(self)
        p.fillRect(self.rect(), QtGui.QColor("#262626"))
        clip = self.ed.clip()
        if clip is None:
            return
        a, b = self._range()
        cov = self.ed.coverage_by_frame
        h = self.height()
        top = 2
        ch = h - theme.px(14)
        for f in range(a, b + 1):
            n = cov.get(clip_frame(clip, f), 0)
            x0, x1 = self.x_of(f - 0.5), self.x_of(f + 0.5)
            if n <= 0:
                c = QtGui.QColor("#3a3a3a")
            elif n < MIN_TRACKS:
                c = QtGui.QColor("#b8433a")
            elif n < MIN_TRACKS + 4:
                c = QtGui.QColor("#c9a43a")
            else:
                c = QtGui.QColor("#4c9a55")
            p.fillRect(QtCore.QRectF(x0, top, max(1.0, x1 - x0), ch * 0.55), c)
        # the selected points' tracked frames
        sel = [t for t in self.ed.tracks if t.select]
        y = top + ch * 0.62
        for t in sel[:6]:
            for f0 in t.frames:
                sf = scene_frame(clip, f0)
                x0, x1 = self.x_of(sf - 0.5), self.x_of(sf + 0.5)
                p.fillRect(QtCore.QRectF(x0, y, max(1.0, x1 - x0), max(2.0, ch * 0.3 / max(1, len(sel[:6])))),
                           SEL_COLOR)
                if f0 in t.keyed:
                    p.fillRect(QtCore.QRectF(x0, y - 2, max(2.0, x1 - x0), 2), QtGui.QColor("#ffffff"))
            y += ch * 0.3 / max(1, len(sel[:6]))
        # frame numbers
        p.setPen(QtGui.QColor("#9a9a9a"))
        step = max(1, int(10 ** math.floor(math.log10(max(1, (b - a) / 6)))))
        f = (a // step) * step
        while f <= b:
            if f >= a:
                x = self.x_of(f)
                p.drawLine(QtCore.QPointF(x, h - theme.px(12)), QtCore.QPointF(x, h - theme.px(9)))
                p.drawText(QtCore.QPointF(x + 2, h - 1), str(f))
            f += step
        # current frame
        x = self.x_of(self.ed.frame)
        p.setPen(QtGui.QPen(QtGui.QColor("#4d9dff"), 2))
        p.drawLine(QtCore.QPointF(x, 0), QtCore.QPointF(x, h))
        p.end()

    def mousePressEvent(self, ev):
        if ev.button() == QtCore.Qt.LeftButton:
            self._drag = True
            self.ed.set_frame(self.f_of(ev.position().x()))

    def mouseMoveEvent(self, ev):
        clip = self.ed.clip()
        if clip is not None:
            f = self.f_of(ev.position().x())
            n = self.ed.coverage_by_frame.get(clip_frame(clip, f), 0)
            self.setToolTip(f"Frame {f}: {n} points tracked" + ("" if n >= MIN_TRACKS else
                            f" – fewer than {MIN_TRACKS}, add / track more points here"))
        if self._drag:
            self.ed.set_frame(self.f_of(ev.position().x()))

    def mouseReleaseEvent(self, ev):
        self._drag = False

    def qtshell_python_at(self, w, pos):
        f = self.f_of(pos.x())
        return PY + f"te.set_frame({f})\nprint(te.coverage()[{f}])   # points tracked on this frame"


class _Step(QtWidgets.QGroupBox):
    def __init__(self, num, title, parent):
        super().__init__(f"{num}  ·  {title}", parent)
        self.lay = QtWidgets.QVBoxLayout(self)
        self.lay.setContentsMargins(6, 8, 6, 6)
        self.lay.setSpacing(4)

    def row(self, *widgets):
        h = QtWidgets.QHBoxLayout()
        h.setSpacing(4)
        for w in widgets:
            if w is None:
                h.addStretch(1)
            else:
                h.addWidget(w)
        self.lay.addLayout(h)
        return h


# ---------------------------------------------------------------- the editor
class TrackEditor(QtWidgets.QWidget, Dockable):
    """Window → Track Editor: motion tracking with a guided workflow."""

    KEYS = ("trk.track_forward", "trk.track_backward", "trk.next_frame", "trk.prev_frame", "trk.delete",
            "trk.select_all", "trk.frame", "trk.frame_selected", "trk.hide", "trk.lock", "trk.play")

    def __init__(self, hub, parent=None):
        super().__init__(parent, QtCore.Qt.Window)
        self.hub = hub
        self.setObjectName("track_editor")
        self.setWindowTitle("Track Editor")
        self._init_dockable(parent, "trackeditor", "Track Editor", QtCore.Qt.BottomDockWidgetArea)
        self.setStyleSheet(theme.hover_qss() + theme.field_hover_qss())
        self.clip_name = ""
        self.tracks = []
        self.frame = 1
        self.coverage_by_frame = {}
        self.cache = FrameCache()
        self._sig = None
        self._filling = False
        self._playing = False
        self._build()
        self.timer = QtCore.QTimer(self)
        self.timer.setInterval(700)
        self.timer.timeout.connect(self._poll)
        self.prefetch_timer = QtCore.QTimer(self)
        self.prefetch_timer.setInterval(60)
        self.prefetch_timer.timeout.connect(self._prefetch)
        self.play_timer = QtCore.QTimer(self)
        self.play_timer.timeout.connect(self._play_tick)
        hub.frame_changed.connect(self._scene_frame)
        hub.undo_done.connect(lambda: self.refresh(force=True))
        hub.file_loaded.connect(self._file_loaded)
        geo = QtCore.QSettings(SETTINGS, SETTINGS).value("trackeditor/geometry")
        if geo is not None:
            try:
                self.restoreGeometry(geo)
            except Exception:
                pass
        else:
            self.resize(theme.px(1280), theme.px(780))

    # ------------------------------------------------------------ UI
    def _btn(self, text, fn, tip, py, icon=None):
        b = QtWidgets.QPushButton(text, self)
        b.clicked.connect(lambda _=False: fn())
        if "{" in tip:
            keymap.tip(b, tip)
        else:
            b.setToolTip(tip)
        pytips.tag(b, PY + py)
        return b

    def _build(self):
        root = QtWidgets.QHBoxLayout(self)
        root.setContentsMargins(4, 4, 4, 4)
        root.setSpacing(4)
        left = QtWidgets.QVBoxLayout()
        left.setSpacing(3)
        root.addLayout(left, 1)
        # top bar
        top = QtWidgets.QHBoxLayout()
        self.clip_combo = QtWidgets.QComboBox(self)
        self.clip_combo.setMinimumWidth(theme.px(180))
        self.clip_combo.setToolTip("The clip being tracked (Movie Clips of this file)")
        self.clip_combo.activated.connect(lambda _i: self.set_clip(self.clip_combo.currentData() or ""))
        pytips.tag(self.clip_combo, PY + "print(te.clips())   # te.set_clip(name) shows one")
        top.addWidget(QtWidgets.QLabel("Clip:", self))
        top.addWidget(self.clip_combo)
        top.addWidget(self._btn("Open…", self.open_dialog, "Open a movie or an image sequence for tracking",
                                "te.open_dialog()   # te.open_clip(path) opens a file directly"))
        top.addStretch(1)
        self.hint = QtWidgets.QLabel(self)
        self.hint.setStyleSheet("color:#9fd0ff;")
        top.addWidget(self.hint, 3)
        self.dock_btn = QtWidgets.QToolButton(self)
        self.dock_btn.setText("⧉ Dock")
        self.dock_btn.setCheckable(True)
        self.dock_btn.setChecked(self.docked)
        self.dock_btn.setToolTip("Dock – put the Track Editor into the Qt Shell window (drag its title to any "
                                 "side, tab or float it); off = a separate window")
        self.dock_btn.toggled.connect(self.set_docked)
        pytips.tag(self.dock_btn, PY + "te.set_docked(True)   # False: a separate window")
        top.addWidget(self.dock_btn)
        left.addLayout(top)
        # picture
        self.view = ClipView(self)
        left.addWidget(self.view, 1)
        # frame bar + transport
        self.bar = FrameBar(self)
        left.addWidget(self.bar)
        tr = QtWidgets.QHBoxLayout()
        tr.setSpacing(3)
        self.tr_back_all = self._btn("◀◀ Track", lambda: self.track("BACKWARD"),
                                     "Track the selected points backwards through the clip ({trk.track_backward})",
                                     "te.track('BACKWARD')")
        self.tr_back1 = self._btn("◀ 1", lambda: self.track("BACKWARD", whole=False),
                                  "Track the selected points one frame back", "te.track('BACKWARD', whole=False)")
        self.prev_btn = self._btn("◁", lambda: self.step_frame(-1), "Previous frame ({trk.prev_frame})",
                                  "te.set_frame(te.frame - 1)")
        self.play_btn = self._btn("▶ Play", self.toggle_play, "Play / stop the clip in the editor ({trk.play})",
                                  "te.play()   # te.stop()")
        self.next_btn = self._btn("▷", lambda: self.step_frame(1), "Next frame ({trk.next_frame})",
                                  "te.set_frame(te.frame + 1)")
        self.frame_spin = QtWidgets.QSpinBox(self)
        self.frame_spin.setRange(-100000, 1000000)
        self.frame_spin.setToolTip("Current frame")
        self.frame_spin.editingFinished.connect(lambda: self.set_frame(self.frame_spin.value()))
        pytips.tag(self.frame_spin, PY + "te.set_frame(1)")
        self.tr_fwd1 = self._btn("1 ▶", lambda: self.track("FORWARD", whole=False),
                                 "Track the selected points one frame forward", "te.track('FORWARD', whole=False)")
        self.tr_fwd_all = self._btn("Track ▶▶", lambda: self.track("FORWARD"),
                                    "Track the selected points forwards through the clip ({trk.track_forward})",
                                    "te.track('FORWARD')")
        for w in (self.tr_back_all, self.tr_back1, None, self.prev_btn, self.play_btn, self.next_btn,
                  self.frame_spin, None, self.tr_fwd1, self.tr_fwd_all):
            if w is None:
                tr.addStretch(1)
            else:
                tr.addWidget(w)
        left.addLayout(tr)
        self.status = QtWidgets.QLabel(self)
        self.status.setStyleSheet("color:#bdbdbd;")
        left.addWidget(self.status)

        # --- right: steps
        scroll = QtWidgets.QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
        scroll.setMinimumWidth(theme.px(300))
        scroll.setMaximumWidth(theme.px(380))
        body = QtWidgets.QWidget(scroll)
        col = QtWidgets.QVBoxLayout(body)
        col.setContentsMargins(2, 2, 2, 2)
        col.setSpacing(6)
        scroll.setWidget(body)
        root.addWidget(scroll)

        # 1 clip
        s1 = _Step(1, "Clip", body)
        self.clip_lbl = QtWidgets.QLabel("No clip", s1)
        self.clip_lbl.setWordWrap(True)
        s1.lay.addWidget(self.clip_lbl)
        s1.row(self._btn("Open Clip…", self.open_dialog, "Open a movie (mp4, mov …) or an image sequence",
                         "te.open_dialog()   # te.open_clip(path) opens a file directly"),
               self._btn("Scene Frames", self.use_clip_frames,
                         "The scene's frame range and fps follow the clip", "te.use_clip_frames()"))
        col.addWidget(s1)

        # 2 points
        s2 = _Step(2, "Points", body)
        lab = QtWidgets.QLabel("Double click (or Ctrl+click) in the picture adds a point. Points on sharp "
                               "corners and high-contrast spots track best.", s2)
        lab.setWordWrap(True)
        lab.setStyleSheet("color:#a8a8a8;")
        s2.lay.addWidget(lab)
        self.quality = QtWidgets.QComboBox(s2)
        for k, t in (("FAST", "Fast"), ("BALANCED", "Balanced"), ("PRECISE", "Precise")):
            self.quality.addItem(t, k)
        self.quality.setCurrentIndex(1)
        self.quality.setToolTip("Tracking quality of new points (and of the selected ones): pattern / search size, "
                                "motion model, how strict the match is")
        self.quality.activated.connect(lambda _i: self.set_quality(self.quality.currentData()))
        pytips.tag(self.quality, PY + "te.set_quality('BALANCED')   # 'FAST' / 'PRECISE'")
        self.amount = QtWidgets.QComboBox(s2)
        for k, t in (("FEW", "Few points"), ("NORMAL", "Normal"), ("MANY", "Many points")):
            self.amount.addItem(t, k)
        self.amount.setCurrentIndex(1)
        self.amount.setToolTip("How many points Find Points places")
        pytips.tag(self.amount, PY + "te.find_points('NORMAL')   # 'FEW' / 'MANY'")
        s2.row(QtWidgets.QLabel("Quality", s2), self.quality)
        s2.row(self._btn("Find Points", lambda: self.find_points(self.amount.currentData()),
                         "Find good points on the current frame (Blender's Detect Features)",
                         "te.find_points('NORMAL')"), self.amount)
        s2.row(self._btn("Auto Track", self.auto_track,
                         "Find points on the current frame and track them forwards and backwards",
                         "te.auto_track()"))
        col.addWidget(s2)

        # 3 track
        s3 = _Step(3, "Track", body)
        s3.row(self._btn("◀◀ Backwards", lambda: self.track("BACKWARD"),
                         "Track the selected points backwards ({trk.track_backward})", "te.track('BACKWARD')"),
               self._btn("Forwards ▶▶", lambda: self.track("FORWARD"),
                         "Track the selected points forwards ({trk.track_forward})", "te.track('FORWARD')"))
        s3.row(self._btn("Both Ways", self.track_both, "Track the selected points forwards, then backwards",
                         "te.track_both()"),
               self._btn("Select All", lambda: self.select_all(True), "Select all points ({trk.select_all})",
                         "te.select_all(True)"))
        s3.row(self._btn("Clear Before", lambda: self.clear_path("UPTO"),
                         "Clear the selected points' path before the current frame", "te.clear_path('UPTO')"),
               self._btn("Clear After", lambda: self.clear_path("REMAINED"),
                         "Clear the selected points' path after the current frame", "te.clear_path('REMAINED')"))
        col.addWidget(s3)

        # 4 clean
        s4 = _Step(4, "Clean", body)
        self.clean_frames = QtWidgets.QSpinBox(s4)
        self.clean_frames.setRange(0, 10000)
        self.clean_frames.setValue(10)
        self.clean_frames.setSuffix(" frames")
        self.clean_frames.setToolTip("Points tracked on fewer frames are removed")
        pytips.tag(self.clean_frames, PY + "te.clean(frames=10)")
        self.clean_error = QtWidgets.QDoubleSpinBox(s4)
        self.clean_error.setRange(0.0, 100.0)
        self.clean_error.setDecimals(2)
        self.clean_error.setSingleStep(0.1)
        self.clean_error.setValue(0.0)
        self.clean_error.setSuffix(" px")
        self.clean_error.setToolTip("After solving: points with a bigger error are removed (0 = off)")
        pytips.tag(self.clean_error, PY + "te.clean(frames=10, error=1.0)")
        s4.row(QtWidgets.QLabel("Shorter than", s4), self.clean_frames)
        s4.row(QtWidgets.QLabel("Error above", s4), self.clean_error)
        s4.row(self._btn("Remove Bad Points", lambda: self.clean(self.clean_frames.value(),
                                                                 self.clean_error.value()),
                         "Remove short points and (after solving) points with a big error",
                         "te.clean(frames=10, error=0.0)"),
               self._btn("Delete Selected", self.delete_selected, "Delete the selected points ({trk.delete})",
                         "te.delete_selected()"))
        col.addWidget(s4)

        # 5 solve
        s5 = _Step(5, "Solve Camera", body)
        self.focal = QtWidgets.QDoubleSpinBox(s5)
        self.focal.setRange(1.0, 5000.0)
        self.focal.setDecimals(2)
        self.focal.setSuffix(" mm")
        self.focal.setToolTip("Focal length of the camera that shot the clip (lens)")
        self.focal.editingFinished.connect(lambda: self.set_camera(focal=self.focal.value()))
        pytips.tag(self.focal, PY + "te.set_camera(focal=35.0)")
        self.sensor = QtWidgets.QDoubleSpinBox(s5)
        self.sensor.setRange(1.0, 200.0)
        self.sensor.setDecimals(2)
        self.sensor.setSuffix(" mm")
        self.sensor.setToolTip("Sensor width of the camera (36 mm = full frame)")
        self.sensor.editingFinished.connect(lambda: self.set_camera(sensor=self.sensor.value()))
        pytips.tag(self.sensor, PY + "te.set_camera(sensor=36.0)")
        s5.row(QtWidgets.QLabel("Focal length", s5), self.focal)
        s5.row(QtWidgets.QLabel("Sensor width", s5), self.sensor)
        self.refine = QtWidgets.QCheckBox("Find the focal length too", s5)
        self.refine.setToolTip("When the lens is not known: the solver refines the focal length")
        pytips.tag(self.refine, PY + "te.solve(refine_focal=True)")
        self.tripod = QtWidgets.QCheckBox("Tripod (the camera only turns)", s5)
        self.tripod.setToolTip("The camera stood on a tripod – it only rotated, did not move")
        pytips.tag(self.tripod, PY + "te.solve(tripod=True)")
        s5.lay.addWidget(self.refine)
        s5.lay.addWidget(self.tripod)
        s5.row(self._btn("Solve Camera", lambda: self.solve(refine_focal=self.refine.isChecked(),
                                                             tripod=self.tripod.isChecked()),
                         "Compute the camera motion from the tracked points", "te.solve()"))
        self.solve_info = QtWidgets.QLabel("Not solved yet", s5)
        self.solve_info.setWordWrap(True)
        s5.lay.addWidget(self.solve_info)
        col.addWidget(s5)

        # 6 scene
        s6 = _Step(6, "Scene", body)
        s6.row(self._btn("Apply to Camera", self.apply_to_camera,
                         "The scene camera follows the solve: Camera Solver constraint, the clip as its background, "
                         "lens, frame range and resolution", "te.apply_to_camera()"))
        s6.row(self._btn("Floor", lambda: self.orient("FLOOR"),
                         "Three selected points lie on the floor", "te.orient('FLOOR')"),
               self._btn("Wall", lambda: self.orient("WALL"),
                         "Three selected points lie on a wall", "te.orient('WALL')"))
        s6.row(self._btn("Origin", lambda: self.orient("ORIGIN"),
                         "The selected point is the world origin", "te.orient('ORIGIN')"),
               self._btn("X Axis", lambda: self.orient("X"),
                         "The selected point lies on the X axis", "te.orient('X')"))
        self.distance = QtWidgets.QDoubleSpinBox(s6)
        self.distance.setRange(0.001, 100000.0)
        self.distance.setDecimals(3)
        self.distance.setValue(1.0)
        self.distance.setSuffix(" m")
        self.distance.setToolTip("Real distance between the two selected points")
        pytips.tag(self.distance, PY + "te.set_scale(1.0)")
        s6.row(self._btn("Scale", lambda: self.set_scale(self.distance.value()),
                         "The two selected points are this far apart", "te.set_scale(1.0)"), self.distance)
        s6.row(self._btn("Empties", self.to_empties, "An empty follows every selected point (3D)",
                       "te.to_empties()"))
        col.addWidget(s6)

        # points list + settings of the selected ones
        s7 = _Step("•", "Points", body)
        self.list = QtWidgets.QTreeWidget(s7)
        self.list.setHeaderLabels(["Point", "Frames", "Error"])
        self.list.setRootIsDecorated(False)
        self.list.setSelectionMode(QtWidgets.QAbstractItemView.ExtendedSelection)
        self.list.setMinimumHeight(theme.px(160))
        self.list.itemSelectionChanged.connect(self._list_selected)
        self.list.itemDoubleClicked.connect(lambda it, _c: self.view.frame_selected())
        self.list.header().setStretchLastSection(False)
        self.list.header().setSectionResizeMode(0, QtWidgets.QHeaderView.Stretch)
        pytips.tag(self.list, PY + "for t in te.tracks_info():\n    print(t['name'], t['frames'], t['error'])")
        s7.lay.addWidget(self.list)
        self.name_edit = QtWidgets.QLineEdit(s7)
        self.name_edit.setPlaceholderText("Name of the selected point")
        self.name_edit.editingFinished.connect(self._rename)
        pytips.tag(self.name_edit, PY + "print(te.selected())")
        s7.row(QtWidgets.QLabel("Name", s7), self.name_edit)
        self.pattern = QtWidgets.QSpinBox(s7)
        self.pattern.setRange(5, 1000)
        self.pattern.setSuffix(" px")
        self.pattern.setToolTip("Size of the pattern that is followed (the inner box)")
        self.pattern.editingFinished.connect(lambda: self.set_selected(pattern_size=self.pattern.value()))
        pytips.tag(self.pattern, PY + "te.set_selected(pattern_size=21)")
        self.search = QtWidgets.QSpinBox(s7)
        self.search.setRange(10, 4000)
        self.search.setSuffix(" px")
        self.search.setToolTip("Size of the area the pattern is searched in (the outer box) – bigger for fast motion")
        self.search.editingFinished.connect(lambda: self.set_selected(search_size=self.search.value()))
        pytips.tag(self.search, PY + "te.set_selected(search_size=81)")
        s7.row(QtWidgets.QLabel("Pattern", s7), self.pattern, QtWidgets.QLabel("Search", s7), self.search)
        self.motion = QtWidgets.QComboBox(s7)
        for k, t in MOTION_MODELS:
            self.motion.addItem(t, k)
        self.motion.setToolTip("How the pattern may change between frames")
        self.motion.activated.connect(lambda _i: self.set_selected(motion_model=self.motion.currentData()))
        pytips.tag(self.motion, PY + "te.set_selected(motion_model='Loc')")
        s7.row(QtWidgets.QLabel("Motion", s7), self.motion)
        self.match = QtWidgets.QComboBox(s7)
        for k, t in MATCHES:
            self.match.addItem(t, k)
        self.match.setToolTip("Compare with the keyframe (stable) or with the previous frame (follows slow changes)")
        self.match.activated.connect(lambda _i: self.set_selected(pattern_match=self.match.currentData()))
        pytips.tag(self.match, PY + "te.set_selected(pattern_match='KEYFRAME')")
        s7.row(QtWidgets.QLabel("Match", s7), self.match)
        self.corr = QtWidgets.QDoubleSpinBox(s7)
        self.corr.setRange(0.0, 1.0)
        self.corr.setSingleStep(0.05)
        self.corr.setDecimals(2)
        self.corr.setToolTip("Minimum correlation: tracking stops when the match is worse")
        self.corr.editingFinished.connect(lambda: self.set_selected(correlation_min=self.corr.value()))
        pytips.tag(self.corr, PY + "te.set_selected(correlation_min=0.75)")
        s7.row(QtWidgets.QLabel("Correlation", s7), self.corr)
        s7.row(self._btn("Hide", lambda: self.set_selected(hide=True), "Hide the selected points ({trk.hide})",
                         "te.set_selected(hide=True)"),
               self._btn("Show All", self.show_all, "Show the hidden points", "te.show_all()"),
               self._btn("Lock", lambda: self.set_selected(lock=None), "Lock / unlock the selected points ({trk.lock})",
                         "te.set_selected(lock=True)"))
        col.addWidget(s7)
        col.addStretch(1)
        self.setAcceptDrops(True)
        self._retag()

    # ------------------------------------------------------------ show / hide
    def showEvent(self, ev):
        super().showEvent(ev)
        self.timer.start()
        self.prefetch_timer.start()
        self.refresh(force=True)

    def hideEvent(self, ev):
        self.timer.stop()
        self.prefetch_timer.stop()
        self.stop()
        if self.isWindow():
            try:
                QtCore.QSettings(SETTINGS, SETTINGS).setValue("trackeditor/geometry", self.saveGeometry())
            except Exception:
                pass
        super().hideEvent(ev)

    def set_docked(self, on):
        """True: a dock of the Qt Shell window; False: a separate window."""
        Dockable.set_docked(self, on)
        if on:
            QtCore.QTimer.singleShot(0, self, self._dock_size)

    def _dock_size(self):
        d = self._dk_dock
        mw = self._dk_mw
        try:
            if d is None or not d.isVisible() or d.isFloating():
                return
            if mw.dockWidgetArea(d) in (QtCore.Qt.TopDockWidgetArea, QtCore.Qt.BottomDockWidgetArea):
                if d.height() < theme.px(420):
                    mw.resizeDocks([d], [min(theme.px(520), int(mw.height() * 0.6))], QtCore.Qt.Vertical)
            elif d.width() < theme.px(700):
                mw.resizeDocks([d], [theme.px(760)], QtCore.Qt.Horizontal)
        except RuntimeError:
            pass

    def close(self):
        self.hide_window()
        return True

    def _file_loaded(self):
        self.cache.clear()
        self.clip_name = ""
        self.refresh(force=True)

    # ------------------------------------------------------------ data
    def clip(self):
        c = get_clip(self.clip_name)
        if c is None and len(bpy.data.movieclips):
            sc = bpy.context.scene
            c = getattr(sc, "active_clip", None) or bpy.data.movieclips[0]
            self.clip_name = c.name
        return c

    def clips(self):
        """Names of the Movie Clips of the file."""
        return [c.name for c in bpy.data.movieclips]

    def clip_size(self):
        c = get_clip(self.clip_name)
        if c is None:
            return (0, 0)
        w, h = c.size
        return (int(w), int(h))

    def cframe(self):
        c = get_clip(self.clip_name)
        return clip_frame(c, self.frame) if c is not None else self.frame

    def track_copy(self, name):
        for t in self.tracks:
            if t.name == name:
                return t
        return None

    def _tracks(self, clip=None):
        clip = clip or self.clip()
        return clip.tracking.objects.active.tracks if clip is not None else None

    def _need_clip(self):
        c = self.clip()
        if c is None:
            raise LookupError("Track Editor: no clip – open one first (te.open_clip(path))")
        return c

    def _need_track(self, name):
        tracks = self._tracks(self._need_clip())
        t = tracks.get(name)
        if t is None:
            have = ", ".join(repr(x.name) for x in list(tracks)[:30])
            raise LookupError(f"Track Editor: no point {name!r} – points: {have or 'none'}")
        return t

    def _signature(self):
        c = get_clip(self.clip_name)
        if c is None:
            return (None, len(bpy.data.movieclips))
        tr = c.tracking.objects.active.tracks
        return (c.as_pointer(), c.filepath, len(bpy.data.movieclips), len(tr), sum(len(t.markers) for t in tr),
                tuple(t.name for t in tr if t.select), c.tracking.reconstruction.is_valid,
                bridge.Flags.reload_count)

    def decode_text(self):
        """'Preparing the clip's frames … n / N' while the background decoder works."""
        clip = get_clip(self.clip_name)
        if clip is None:
            return ""
        if DECODER.failed(clip):
            return ("The clip's frames could not be decoded – see decode.log in\n"
                    + DECODER.folder(clip))
        if DECODER.done(clip):
            return ""
        return (f"Preparing the clip's frames in the background … {DECODER.count(clip)} / {clip.frame_duration}\n"
                "(once per clip – you can already find and track points)")

    def _poll(self):
        if self.view.image is None and get_clip(self.clip_name) is not None and not self._playing:
            self._update_image()
            self.view.update()
        if self._playing or self.view._drag:
            return
        try:
            sig = self._signature()
        except Exception:
            return
        if sig != self._sig:
            self.refresh(force=True)

    def refresh(self, force=False):
        """Reads the clip's tracks again (copies) and updates the panel."""
        try:
            if not self.is_shown() and not force:
                return
        except RuntimeError:
            return
        clip = self.clip()
        try:
            self.frame = int(bpy.context.scene.frame_current)
        except Exception:
            pass
        self.tracks = []
        self.coverage_by_frame = {}
        if clip is not None:
            cf = clip_frame(clip, self.frame)
            try:
                for t in clip.tracking.objects.active.tracks:
                    s = STrack(t, cf)
                    self.tracks.append(s)
                    for f in s.frames:
                        self.coverage_by_frame[f] = self.coverage_by_frame.get(f, 0) + 1
            except Exception:
                bridge.log(traceback.format_exc(), "WARNING")
        try:
            self._sig = self._signature()
        except Exception:
            self._sig = None
        self._fill_panel()
        self._update_image()
        self.view.update()
        self.bar.update()

    def _fill_panel(self):
        self._filling = True
        try:
            clip = get_clip(self.clip_name)
            self.clip_combo.clear()
            for c in bpy.data.movieclips:
                self.clip_combo.addItem(c.name, c.name)
            if clip is not None:
                self.clip_combo.setCurrentIndex(max(0, self.clip_combo.findData(clip.name)))
                w, h = clip.size
                self.clip_lbl.setText(f"{clip.name}\n{w} × {h} px · {clip.frame_duration} frames · "
                                       f"{clip.fps:g} fps · frames {clip.frame_start}–"
                                       f"{clip.frame_start + clip.frame_duration - 1}")
                cam = clip.tracking.camera
                self.focal.setValue(cam.focal_length)
                self.sensor.setValue(cam.sensor_width)
                rec = clip.tracking.objects.active.reconstruction
                if rec.is_valid:
                    err = rec.average_error
                    col = error_color(err).name()
                    verdict = ("excellent" if err < 0.3 else "good" if err < 1.0 else
                               "weak – remove points with a big error (step 4) and solve again")
                    self.solve_info.setText(f"<span style='color:{col}'><b>Solved: {err:.3f} px</b></span> – {verdict}")
                else:
                    self.solve_info.setText("Not solved yet")
                self.frame_spin.setValue(self.frame)
            else:
                self.clip_lbl.setText("No clip – open a movie or an image sequence")
                self.solve_info.setText("Not solved yet")
            # list
            self.list.blockSignals(True)
            self.list.clear()
            for t in self.tracks:
                it = QtWidgets.QTreeWidgetItem([t.name, str(t.length()), "" if t.error is None else f"{t.error:.2f}"])
                it.setData(0, QtCore.Qt.UserRole, t.name)
                if t.error is not None:
                    it.setForeground(2, QtGui.QBrush(error_color(t.error)))
                if t.hide:
                    it.setForeground(0, QtGui.QBrush(QtGui.QColor("#777777")))
                self.list.addTopLevelItem(it)
                if t.select:
                    it.setSelected(True)
            self.list.blockSignals(False)
            sel = [t for t in self.tracks if t.select]
            cur = sel[-1] if sel else None
            self.name_edit.setText(cur.name if cur else "")
            self.name_edit.setEnabled(len(sel) == 1)
            for w in (self.pattern, self.search, self.motion, self.match, self.corr):
                w.setEnabled(bool(sel))
            if cur is not None:
                size = self.clip_size()
                if cur.pattern_px(size):
                    self.pattern.setValue(cur.pattern_px(size))
                if cur.search_px(size):
                    self.search.setValue(cur.search_px(size))
                self.motion.setCurrentIndex(max(0, self.motion.findData(cur.motion_model)))
                self.match.setCurrentIndex(max(0, self.match.findData(cur.pattern_match)))
                self.corr.setValue(cur.correlation_min)
            self._hint()
            self._retag()
        finally:
            self._filling = False

    def _hint(self):
        clip = get_clip(self.clip_name)
        if clip is None:
            h = "Next: open a clip (step 1)"
        elif not self.tracks:
            h = "Next: Find Points or double click on good spots (step 2)"
        elif max((t.length() for t in self.tracks), default=0) <= 1:
            h = "Next: select the points and Track ▶▶ (step 3)"
        else:
            weak = [f for f in range(1, int(clip.frame_duration) + 1) if self.coverage_by_frame.get(f, 0) < MIN_TRACKS]
            rec = clip.tracking.objects.active.reconstruction
            if weak and len(weak) > clip.frame_duration * 0.1:
                h = (f"{len(weak)} frames have fewer than {MIN_TRACKS} points (red in the frame bar) – "
                     "add / track points there")
            elif not rec.is_valid:
                h = "Next: Solve Camera (step 5)"
            elif rec.average_error >= 1.0:
                h = "The solve is weak – remove points with a big error (step 4) and solve again"
            else:
                h = "Next: Apply to Camera, then set the Floor / Origin (step 6)"
        self.hint.setText(h)

    def _retag(self):
        """Python tooltips that name the scene's real clip / points."""
        clip = get_clip(self.clip_name)
        sel = [t.name for t in self.tracks if t.select]
        first = sel[0] if sel else (self.tracks[0].name if self.tracks else None)
        if clip is not None:
            pytips.tag(self.clip_combo, PY + f"te.set_clip({clip.name!r})   # te.clips() = {self.clips()!r}")
        if first:
            pytips.tag(self.name_edit, PY + f"te.set_track({first!r}, name={first!r})")
            pytips.tag(self.list, PY + f"te.select([{first!r}])\nfor t in te.tracks_info():\n"
                                       "    print(t['name'], t['frames'], t['error'])")

    # ------------------------------------------------------------ frames / picture
    def _scene_frame(self, f):
        if self._playing:
            return
        if int(f) != self.frame:
            self.frame = int(f)
            if self.is_shown():
                self.refresh(force=True)

    def set_frame(self, f):
        """Goes to scene frame f (the clip shows its frame for it)."""
        f = int(f)
        clip = get_clip(self.clip_name)
        if clip is not None:
            a = int(clip.frame_start)
            f = max(a, min(a + int(clip.frame_duration) - 1, f))
        self.frame = f
        try:
            if bpy.context.scene.frame_current != f:
                bpy.context.scene.frame_set(f)
        except Exception:
            pass
        self.refresh(force=True)
        return f

    def step_frame(self, d):
        return self.set_frame(self.frame + d)

    def _update_image(self):
        clip = get_clip(self.clip_name)
        if clip is None:
            self.view.image = None
            return
        cf = clip_frame(clip, self.frame)
        q = self.cache.get(clip, cf)
        if q is None and 1 <= cf <= int(clip.frame_duration):
            q = read_frame(clip, cf)
            self.cache.put(clip, cf, q)
        self.view.image = q

    def _prefetch(self):
        """Idle: decode the next frames into the cache."""
        if self._playing or self.view._drag or bridge.op_depth:
            return
        try:
            from . import app
            if app.idle_seconds() < 0.4:
                return
        except Exception:
            pass
        clip = get_clip(self.clip_name)
        if clip is None:
            return
        cf = clip_frame(clip, self.frame)
        n = int(clip.frame_duration)
        for f in list(range(cf + 1, min(n, cf + 48) + 1)) + list(range(max(1, cf - 8), cf)):
            if not self.cache.has(clip, f):
                self.cache.put(clip, f, read_frame(clip, f))
                return

    # --- playing in the editor
    def play(self):
        """Plays the clip in the editor (cached frames are fast, others are decoded on the way)."""
        clip = get_clip(self.clip_name)
        if clip is None:
            return False
        self._playing = True
        self.play_btn.setText("■ Stop")
        self.play_timer.setInterval(max(10, int(1000 / max(1.0, clip.fps or 24))))
        self.play_timer.start()
        return True

    def stop(self):
        if self._playing:
            self._playing = False
            self.play_timer.stop()
            self.play_btn.setText("▶ Play")
            self.set_frame(self.frame)

    def toggle_play(self):
        if self._playing:
            self.stop()
        else:
            self.play()

    def _play_tick(self):
        clip = get_clip(self.clip_name)
        if clip is None:
            self.stop()
            return
        a = int(clip.frame_start)
        b = a + int(clip.frame_duration) - 1
        self.frame = a if self.frame >= b else self.frame + 1
        cf = clip_frame(clip, self.frame)
        for t in self.tracks:                     # markers of the frame from the copies
            co = t.co.get(cf)
            if co is not None and cf not in t.muted:
                if t.cur is None:
                    t.cur = SMarker(cf, co, False, cf in t.keyed)
                t.cur.co = co
                t.cur.frame = cf
                t.exact = True
            else:
                t.exact = False
        self._update_image()
        self.frame_spin.setValue(self.frame)
        self.view.update()
        self.bar.update()

    # ------------------------------------------------------------ actions (API)
    def _done(self, label, say=None):
        bridge.undo_push(f"Track Editor: {label}")
        self.refresh(force=True)
        if say:
            self._say(say)

    def _say(self, text):
        self.status.setText(text)
        bridge.log(f"Track Editor: {text}", "INFO")

    def open_dialog(self):
        """A file dialog: opens the chosen movie / image sequence (see open_clip)."""
        pats = "Movies and images (*.mp4 *.mov *.avi *.mkv *.webm *.m4v *.mpg *.mpeg *.mxf *.png *.jpg *.jpeg " \
               "*.exr *.tif *.tiff *.dpx);;All files (*)"
        start = QtCore.QSettings(SETTINGS, SETTINGS).value("trackeditor/last_dir", "") or ""
        path, _f = QtWidgets.QFileDialog.getOpenFileName(self, "Open a clip for tracking", str(start), pats)
        if path:
            QtCore.QSettings(SETTINGS, SETTINGS).setValue("trackeditor/last_dir", os.path.dirname(path))
            try:
                self.open_clip(path)
            except Exception as ex:
                self._say(f"Open: {ex}")

    def open_clip(self, filepath):
        """Opens a movie / an image sequence (its first file) as a Movie Clip and shows it. Returns its name."""
        clip = bpy.data.movieclips.load(filepath, check_existing=True)
        self.clip_name = clip.name
        try:
            bpy.context.scene.active_clip = clip
        except Exception:
            pass
        bridge.undo_push("Track Editor: Open Clip")
        self.set_frame(int(clip.frame_start))
        self.view.frame_all()
        self._say(f"Opened {clip.name}: {clip.size[0]} × {clip.size[1]}, {clip.frame_duration} frames")
        return clip.name

    def set_clip(self, name):
        """Shows the Movie Clip `name` of the file."""
        if not name:
            return None
        if get_clip(name) is None:
            raise LookupError(f"Track Editor: no clip {name!r} – clips: {self.clips()!r}")
        self.clip_name = name
        try:
            bpy.context.scene.active_clip = get_clip(name)
        except Exception:
            pass
        self.view.frame_all()
        self.refresh(force=True)
        return name

    def clip_info(self):
        """{'name', 'filepath', 'size', 'frames', 'frame_start', 'fps', 'solved', 'error'} of the shown clip."""
        c = self._need_clip()
        rec = c.tracking.objects.active.reconstruction
        return {"name": c.name, "filepath": c.filepath, "size": tuple(c.size), "frames": int(c.frame_duration),
                "frame_start": int(c.frame_start), "fps": float(c.fps), "solved": bool(rec.is_valid),
                "error": float(rec.average_error) if rec.is_valid else None}

    def use_clip_frames(self):
        """The scene's frame range (and fps) follow the clip."""
        c = self._need_clip()
        sc = bpy.context.scene
        sc.frame_start = int(c.frame_start)
        sc.frame_end = int(c.frame_start) + int(c.frame_duration) - 1
        try:
            if c.fps:
                sc.render.fps = int(round(c.fps))
                sc.render.fps_base = 1.0
        except Exception:
            pass
        self._done("Scene Frames", f"Scene frames {sc.frame_start}–{sc.frame_end}")
        return (sc.frame_start, sc.frame_end)

    def tracks_info(self):
        """[{'name', 'frames', 'first', 'last', 'error', 'select', 'hide', 'lock'}] of the clip's points."""
        self.refresh(force=True)
        return [self._info(t) for t in self.tracks]

    def _info(self, t):
        clip = get_clip(self.clip_name)
        return {"name": t.name, "frames": t.length(),
                "first": scene_frame(clip, t.first()) if t.first() is not None else None,
                "last": scene_frame(clip, t.last()) if t.last() is not None else None,
                "error": t.error, "select": t.select, "hide": t.hide, "lock": t.lock,
                "position": None if t.cur is None else (t.cur.co[0] * self.clip_size()[0],
                                                       t.cur.co[1] * self.clip_size()[1])}

    def track_info(self, name):
        """The info dict of the point `name` (see tracks_info)."""
        self._need_track(name)
        self.refresh(force=True)
        return self._info(self.track_copy(name))

    def selected(self):
        """Names of the selected points."""
        return [t.name for t in self.tracks if t.select]

    def select(self, names, add=False, toggle=False):
        """Selects the points `names` (add=True keeps the others, toggle=True flips them)."""
        clip = self._need_clip()
        tracks = self._tracks(clip)
        names = list(names or [])
        for n in names:
            if tracks.get(n) is None:
                self._need_track(n)
        for t in tracks:
            if t.name in names:
                if toggle:
                    t.select = not t.select
                else:
                    t.select = True
            elif not add and not toggle:
                t.select = False
        last = tracks.get(names[-1]) if names else None
        if last is not None and last.select:
            try:
                tracks.active = last
            except Exception:
                pass
        self.refresh(force=True)
        return self.selected()

    def select_all(self, on=True):
        """Selects (on=True) or deselects every visible point."""
        clip = self._need_clip()
        for t in self._tracks(clip):
            if not t.hide:
                t.select = bool(on)
        self.refresh(force=True)
        return self.selected()

    def _list_selected(self):
        if self._filling:
            return
        names = [it.data(0, QtCore.Qt.UserRole) for it in self.list.selectedItems()]
        self.select(names)

    def add_point(self, x, y, name=""):
        """A new point at pixel (x, y) of the clip (from the bottom left) on the current frame; it is selected.
        Returns its name."""
        clip = self._need_clip()
        w, h = clip.size
        tracks = self._tracks(clip)
        cf = clip_frame(clip, self.frame)
        for t in tracks:
            t.select = False
        t = tracks.new(name=name or "", frame=cf)
        m = t.markers.find_frame(cf)
        if m is None:
            m = t.markers.insert_frame(cf)
        m.co = (float(x) / w, float(y) / h)
        self._apply_quality([t], self.quality.currentData() or "BALANCED")
        t.select = True
        try:
            tracks.active = t
        except Exception:
            pass
        self._done("Add Point", f"Added {t.name} – Track ▶▶ follows it through the clip")
        return t.name

    def move_selected(self, du, dv):
        """Moves the selected points on the current frame by (du, dv) in normalized clip units (keyframes)."""
        clip = self._need_clip()
        cf = clip_frame(clip, self.frame)
        n = 0
        for t in self._tracks(clip):
            if not t.select or t.lock or t.hide:
                continue
            m = t.markers.find_frame(cf)
            if m is None:
                prev = t.markers.find_frame(cf, exact=False)
                co = tuple(prev.co) if prev is not None else (0.5, 0.5)
                m = t.markers.insert_frame(cf, co=co)
            m.co = (m.co[0] + du, m.co[1] + dv)
            n += 1
        self._done("Move Point", f"Moved {n} point(s) – a keyframe on this frame")
        return n

    def delete_selected(self):
        """Deletes the selected points."""
        clip = self._need_clip()
        sel = self.selected()
        if not sel:
            self._say("Delete: select points first")
            return 0
        res, msg = run_clip_op(clip, "delete_track", confirm=False)
        self._done("Delete Points", f"Deleted {len(sel)} point(s)" if "FINISHED" in res else f"Delete: {msg}")
        return len(sel) if "FINISHED" in res else 0

    def _apply_quality(self, tracks, preset):
        pat, srch, model, corr, match = QUALITY.get(preset, QUALITY["BALANCED"])
        for t in tracks:
            t.motion_model = model
            t.correlation_min = corr
            t.pattern_match = match
            self._set_sizes(t, pat, srch)

    def _set_sizes(self, t, pattern=None, search=None):
        clip = self._need_clip()
        w, h = clip.size
        for m in t.markers:
            if pattern:
                px, py = pattern / 2.0 / w, pattern / 2.0 / h
                m.pattern_corners = ((-px, -py), (px, -py), (px, py), (-px, py))
            if search:
                sx, sy = search / 2.0 / w, search / 2.0 / h
                m.search_min = (-sx, -sy)
                m.search_max = (sx, sy)

    def set_quality(self, preset="BALANCED"):
        """Quality preset 'FAST' / 'BALANCED' / 'PRECISE' for new points and the selected ones."""
        preset = str(preset).upper()
        if preset not in QUALITY:
            raise ValueError(f"Track Editor: quality {preset!r} – use one of {list(QUALITY)}")
        self.quality.setCurrentIndex(max(0, self.quality.findData(preset)))
        clip = self.clip()
        if clip is None:
            return preset
        pat, srch, model, corr, match = QUALITY[preset]
        st = clip.tracking.settings
        st.default_pattern_size = pat
        st.default_search_size = srch
        st.default_motion_model = model
        st.default_correlation_min = corr
        st.default_pattern_match = match
        sel = [t for t in self._tracks(clip) if t.select]
        self._apply_quality(sel, preset)
        self._done("Quality", f"Quality {preset.title()}" + (f" – {len(sel)} selected point(s) changed" if sel else ""))
        return preset

    def find_points(self, amount="NORMAL"):
        """Finds good points on the current frame ('FEW' / 'NORMAL' / 'MANY'); they are selected. Returns how many."""
        clip = self._need_clip()
        amount = str(amount).upper()
        if amount not in AMOUNT:
            raise ValueError(f"Track Editor: amount {amount!r} – use one of {list(AMOUNT)}")
        thr, dist = AMOUNT[amount]
        before = {t.name for t in self._tracks(clip)}
        w = clip.size[0] or 1920
        try:
            self.set_quality(self.quality.currentData() or "BALANCED")
        except Exception:
            pass
        res, msg = run_clip_op(clip, "detect_features", placement="FRAME", margin=max(8, int(16 * w / 1920)),
                               threshold=thr, min_distance=max(10, int(dist * w / 1920)))
        new = [t for t in self._tracks(clip) if t.name not in before]
        self._apply_quality(new, self.quality.currentData() or "BALANCED")
        for t in self._tracks(clip):
            t.select = t.name not in before
        self._done("Find Points", f"Found {len(new)} points – now Track ▶▶ / ◀◀" if new else
                   f"No points found {('– ' + msg) if msg else '– try Many points'}")
        return len(new)

    def track(self, direction="FORWARD", whole=True):
        """Tracks the selected points from the current frame: direction 'FORWARD' / 'BACKWARD', whole=False = one
        frame. Returns how many points reached the end of the run."""
        clip = self._need_clip()
        sel = [t.name for t in self._tracks(clip) if t.select and not t.hide and not t.lock]
        if not sel:
            self._say("Track: select points first (Select All, or click them)")
            return 0
        back = str(direction).upper().startswith("B")
        self.stop()
        start = self.frame
        QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.WaitCursor)
        try:
            res, msg = run_clip_op(clip, "track_markers", backwards=back, sequence=bool(whole))
        finally:
            QtWidgets.QApplication.restoreOverrideCursor()
        if not whole:
            self.set_frame(start + (-1 if back else 1))
        else:
            self.frame = int(bpy.context.scene.frame_current)
        bridge.undo_push("Track Editor: Track")
        self.refresh(force=True)
        cf = clip_frame(clip, self.frame)
        alive = sum(1 for t in self.tracks if t.name in sel and cf in t.co and cf not in t.muted)
        self._say(f"Tracked {len(sel)} point(s) {'backwards' if back else 'forwards'} to frame {self.frame}: "
                  f"{alive} still tracked here" + (f" ({msg})" if msg else ""))
        return alive

    def track_both(self):
        """Tracks the selected points forwards and backwards from the current frame, then comes back to it."""
        start = self.frame
        a = self.track("FORWARD")
        self.set_frame(start)
        b = self.track("BACKWARD")
        self.set_frame(start)
        self._say(f"Tracked both ways from frame {start}")
        return a, b

    def auto_track(self, amount=None):
        """Find Points on the current frame + track them both ways. Returns the number of points."""
        n = self.find_points(amount or self.amount.currentData() or "NORMAL")
        if n:
            self.track_both()
            self._say(f"Auto Track: {n} points tracked both ways – check the frame bar for red frames")
        return n

    def clear_path(self, action="REMAINED"):
        """Clears the selected points' path: 'UPTO' (before the frame), 'REMAINED' (after), 'ALL'."""
        clip = self._need_clip()
        res, msg = run_clip_op(clip, "clear_track_path", action=action, clear_active=False)
        self._done("Clear Path", "Cleared" if "FINISHED" in res else f"Clear: {msg}")
        return "FINISHED" in res

    def clean(self, frames=10, error=0.0):
        """Removes points tracked on fewer than `frames` frames and (after solving) with an error above `error`.
        Returns how many were removed."""
        clip = self._need_clip()
        before = len(self._tracks(clip))
        for t in self._tracks(clip):
            t.select = True
        res, msg = run_clip_op(clip, "clean_tracks", frames=int(frames), error=float(error), action="DELETE_TRACK")
        removed = before - len(self._tracks(clip))
        for t in self._tracks(clip):
            t.select = False
        self._done("Clean", f"Removed {removed} point(s)" if "FINISHED" in res else f"Clean: {msg}")
        return removed

    def set_camera(self, focal=None, sensor=None):
        """Camera of the clip: focal length / sensor width in mm."""
        clip = self._need_clip()
        cam = clip.tracking.camera
        if focal:
            cam.focal_length = float(focal)
        if sensor:
            cam.sensor_width = float(sensor)
        self._done("Camera")
        return (cam.focal_length, cam.sensor_width)

    def solve(self, refine_focal=False, tripod=False):
        """Solves the camera motion. Returns the average error in pixels (None when it failed)."""
        clip = self._need_clip()
        st = clip.tracking.settings
        st.use_keyframe_selection = True
        st.use_tripod_solver = bool(tripod)
        try:
            st.refine_intrinsics_focal_length = bool(refine_focal)
        except Exception:
            pass
        QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.WaitCursor)
        try:
            res, msg = run_clip_op(clip, "solve_camera")
        finally:
            QtWidgets.QApplication.restoreOverrideCursor()
        rec = clip.tracking.objects.active.reconstruction
        bridge.undo_push("Track Editor: Solve Camera")
        self.refresh(force=True)
        if rec.is_valid:
            self._say(f"Solved: average error {rec.average_error:.3f} px")
            return float(rec.average_error)
        self._say(f"Solve failed: {msg or 'not enough points tracked through the clip'}")
        return None

    def apply_to_camera(self):
        """The scene camera follows the solve (Camera Solver constraint), shows the clip as its background and
        gets the clip's lens, frame range and resolution. Returns the camera's name."""
        clip = self._need_clip()
        sc = bpy.context.scene
        cam = sc.camera
        if cam is None:
            data = bpy.data.cameras.new("Camera")
            cam = bpy.data.objects.new("Camera", data)
            sc.collection.objects.link(cam)
            sc.camera = cam
        sc.active_clip = clip
        con = next((c for c in cam.constraints if c.type == "CAMERA_SOLVER"), None)
        if con is None:
            con = cam.constraints.new("CAMERA_SOLVER")
        con.use_active_clip = True
        tc = clip.tracking.camera
        cd = cam.data
        cd.sensor_width = tc.sensor_width
        cd.lens = tc.focal_length
        cd.show_background_images = True
        bg = next((b for b in cd.background_images if b.source == "MOVIE_CLIP"), None)
        if bg is None:
            bg = cd.background_images.new()
            bg.source = "MOVIE_CLIP"
        bg.clip = clip
        try:
            bg.use_camera_clip = True
        except Exception:
            pass
        sc.render.resolution_x, sc.render.resolution_y = int(clip.size[0]), int(clip.size[1])
        sc.render.resolution_percentage = 100
        sc.frame_start = int(clip.frame_start)
        sc.frame_end = int(clip.frame_start) + int(clip.frame_duration) - 1
        self._done("Apply to Camera", f"{cam.name} follows the solve – look through it in the 3D view")
        return cam.name

    def orient(self, what="FLOOR"):
        """Orients the solved scene by the selected points: 'FLOOR' / 'WALL' (3 points), 'ORIGIN' (1 point),
        'X' / 'Y' (1 point on that axis)."""
        clip = self._need_clip()
        what = str(what).upper()
        if what in ("FLOOR", "WALL"):
            res, msg = run_clip_op(clip, "set_plane", plane=what)
        elif what == "ORIGIN":
            res, msg = run_clip_op(clip, "set_origin", use_median=False)
        elif what in ("X", "Y"):
            res, msg = run_clip_op(clip, "set_axis", axis=what)
        else:
            raise ValueError("Track Editor: orient 'FLOOR' / 'WALL' / 'ORIGIN' / 'X' / 'Y'")
        ok = "FINISHED" in res
        self._done(f"Orient {what.title()}", f"{what.title()} set" if ok else
                   f"{what.title()}: {msg or 'solve first and select the points (Floor / Wall: 3)'}")
        return ok

    def set_scale(self, distance=1.0):
        """The two selected points are `distance` (scene units) apart – scales the solved scene."""
        clip = self._need_clip()
        res, msg = run_clip_op(clip, "set_scale", distance=float(distance))
        ok = "FINISHED" in res
        self._done("Scale", f"Scale set ({distance:g})" if ok else f"Scale: {msg or 'select two solved points'}")
        return ok

    def to_empties(self):
        """An empty follows each selected point in 3D (solved points). Returns how many points."""
        clip = self._need_clip()
        sel = self.selected()
        res, msg = run_clip_op(clip, "track_to_empty")
        self._done("Empties", f"{len(sel)} empties" if "FINISHED" in res else f"Empties: {msg}")
        return len(sel) if "FINISHED" in res else 0

    def set_track(self, track, **props):
        """Changes the point `track`: name=, hide=, lock=, pattern_size=, search_size=, motion_model=,
        pattern_match=, correlation_min=, color=(r, g, b)."""
        t = self._need_track(track)
        self._set_props([t], props)
        self._done("Point Settings")
        return t.name

    def set_selected(self, **props):
        """Changes every selected point (see set_track; lock=None flips the lock)."""
        clip = self._need_clip()
        sel = [t for t in self._tracks(clip) if t.select]
        if not sel:
            self._say("Select points first")
            return 0
        self._set_props(sel, props)
        self._done("Point Settings")
        return len(sel)

    def _set_props(self, tracks, props):
        for t in tracks:
            for k, v in props.items():
                if k == "pattern_size":
                    self._set_sizes(t, pattern=int(v))
                elif k == "search_size":
                    self._set_sizes(t, search=int(v))
                elif k == "lock" and v is None:
                    t.lock = not t.lock
                elif k == "color":
                    t.use_custom_color = v is not None
                    if v is not None:
                        t.color = tuple(v)[:3]
                elif k == "hide":
                    t.hide = bool(v)
                    if v:
                        t.select = False
                elif k in ("name", "lock", "motion_model", "pattern_match", "correlation_min", "frames_limit",
                           "margin"):
                    setattr(t, k, v)
                else:
                    raise ValueError(f"Track Editor: unknown setting {k!r}")

    def show_all(self):
        """Shows every hidden point."""
        clip = self._need_clip()
        n = 0
        for t in self._tracks(clip):
            if t.hide:
                t.hide = False
                n += 1
        self._done("Show All", f"{n} point(s) shown")
        return n

    def _rename(self):
        if self._filling:
            return
        sel = self.selected()
        new = self.name_edit.text().strip()
        if len(sel) == 1 and new and new != sel[0]:
            self.set_track(sel[0], name=new)

    def coverage(self):
        """{scene frame: number of points tracked on it} for the whole clip."""
        clip = self._need_clip()
        self.refresh(force=True)
        a = int(clip.frame_start)
        return {a + i: self.coverage_by_frame.get(i + 1, 0) for i in range(int(clip.frame_duration))}

    def weak_frames(self):
        """Scene frames with fewer than 8 tracked points (the camera can't be solved there)."""
        return [f for f, n in self.coverage().items() if n < MIN_TRACKS]

    def frame_all(self):
        """Fits the whole picture into the view."""
        self.view.frame_all()

    # ------------------------------------------------------------ menu / keys / drops
    def build_context_menu(self, parent=None):
        m = QtWidgets.QMenu(parent or self)
        sel = self.selected()
        first = sel[0] if sel else None

        def act(text, fn, py, key=None):
            a = m.addAction(text)
            a.triggered.connect(lambda _=False: fn())
            if key:
                keymap.tip(a, text + "\t{" + key + "}", "setText")
            pytips.tag(a, PY + py)
            return a
        act("Track Forwards", lambda: self.track("FORWARD"), "te.track('FORWARD')", "trk.track_forward")
        act("Track Backwards", lambda: self.track("BACKWARD"), "te.track('BACKWARD')", "trk.track_backward")
        act("Track Both Ways", self.track_both, "te.track_both()")
        m.addSeparator()
        act("Clear Path Before", lambda: self.clear_path("UPTO"), "te.clear_path('UPTO')")
        act("Clear Path After", lambda: self.clear_path("REMAINED"), "te.clear_path('REMAINED')")
        m.addSeparator()
        act("Hide", lambda: self.set_selected(hide=True), "te.set_selected(hide=True)", "trk.hide")
        act("Lock / Unlock", lambda: self.set_selected(lock=None), "te.set_selected(lock=True)", "trk.lock")
        act("Frame Selected", self.view.frame_selected, "te.view.frame_selected()", "trk.frame_selected")
        m.addSeparator()
        act("Delete", self.delete_selected, "te.delete_selected()", "trk.delete")
        for a in m.actions():
            if not a.isSeparator() and a.text().split("\t")[0] not in ("Frame Selected",):
                a.setEnabled(bool(first))
        if first:
            for a in m.actions():
                code = a.property(pytips.PROP) if hasattr(pytips, "PROP") else None
                if code and "te.select" not in code:
                    pytips.tag(a, code.replace(PY, PY + f"te.select({sel!r})\n", 1))
        return m

    def _window_keys(self):
        """As a separate window the main window's Undo / Redo shortcuts don't reach it – it takes them itself."""
        return ("window.undo", "window.redo") if self.isWindow() else ()

    def owns_key(self, ev):
        names = keymap.event_names(ev)
        return any(keymap.hit(a, ev, names) for a in self.KEYS + self._window_keys())

    def handle_key(self, ev):
        names = keymap.event_names(ev)
        if self._window_keys():
            if keymap.hit("window.undo", ev, names):
                self._dk_mw.undo()
                return True
            if keymap.hit("window.redo", ev, names):
                self._dk_mw.redo()
                return True
        if self.clip() is None:
            return False
        if keymap.hit("trk.track_forward", ev, names):
            self.track("FORWARD")
        elif keymap.hit("trk.track_backward", ev, names):
            self.track("BACKWARD")
        elif keymap.hit("trk.next_frame", ev, names):
            self.step_frame(1)
        elif keymap.hit("trk.prev_frame", ev, names):
            self.step_frame(-1)
        elif keymap.hit("trk.delete", ev, names):
            self.delete_selected()
        elif keymap.hit("trk.select_all", ev, names):
            self.select_all(not all(t.select for t in self.tracks if not t.hide))
        elif keymap.hit("trk.frame", ev, names):
            self.view.frame_all()
        elif keymap.hit("trk.frame_selected", ev, names):
            self.view.frame_selected()
        elif keymap.hit("trk.hide", ev, names):
            self.set_selected(hide=True)
        elif keymap.hit("trk.lock", ev, names):
            self.set_selected(lock=None)
        elif keymap.hit("trk.play", ev, names):
            self.toggle_play()
        else:
            return False
        return True

    def event(self, ev):
        if ev.type() == QtCore.QEvent.ShortcutOverride and self._window_keys():
            names = keymap.event_names(ev)
            if any(keymap.hit(a, ev, names) for a in self._window_keys()):
                ev.accept()
                return True
        if ev.type() == QtCore.QEvent.KeyPress and self._window_keys():
            names = keymap.event_names(ev)
            if any(keymap.hit(a, ev, names) for a in self._window_keys()) and self.handle_key(ev):
                return True
        return super().event(ev)

    def dragEnterEvent(self, ev):
        if ev.mimeData().hasUrls():
            ev.acceptProposedAction()

    def dropEvent(self, ev):
        for u in ev.mimeData().urls():
            if u.isLocalFile():
                try:
                    self.open_clip(u.toLocalFile())
                except Exception as ex:
                    self._say(f"Open: {ex}")
                break


def show(win):
    """Opens (raises) the Track Editor of the main window."""
    w = getattr(win, "track_editor_win", None)
    try:
        if w is not None:
            w.isVisible()
    except RuntimeError:
        w = None
    if w is None:
        w = TrackEditor(win.hub, win)
        win.track_editor_win = w
    w.present_window()
    if w.docked:
        QtCore.QTimer.singleShot(0, w, w._dock_size)
    w.refresh(force=True)
    return w
