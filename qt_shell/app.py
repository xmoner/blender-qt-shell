"""Runs Qt inside the Blender process and 'pumps' Qt events from a Blender timer."""
import os
import sys
import time
import traceback

import bpy
from PySide6 import QtCore, QtWidgets

from . import bridge, native, theme

_app = None
_win = None
_hub = None
_pump_on = False
_prefs = None
_last_input = 0.0       # time.monotonic() of the last mouse / wheel / key event in a Qt window
_INPUT_EVENTS = frozenset((QtCore.QEvent.Wheel, QtCore.QEvent.MouseMove, QtCore.QEvent.MouseButtonPress,
                           QtCore.QEvent.MouseButtonRelease, QtCore.QEvent.KeyPress))


class Hub(QtCore.QObject):
    """Turns changes in Blender into Qt signals (called from the pump)."""

    def redo_burst(self, seconds=0.4):
        """An operator is redone repeatedly (Adjust Last Operation drag, interactive menu operators):
        heavy views (Properties) postpone their full rebuild until it settles."""
        self.redo_until = time.perf_counter() + seconds

    def in_redo(self):
        return time.perf_counter() < self.redo_until

    def hold_frame(self, on):
        """Between the undo and the new run of a redo the scene is in its 'before' state for a tick –
        the 3D view keeps its last picture meanwhile (otherwise the object blinks away)."""
        self.redo_hold_until = time.perf_counter() + 1.0 if on else 0.0   # 1 s: safety if the run never comes

    def frame_held(self):
        return time.perf_counter() < getattr(self, "redo_hold_until", 0.0)
    data_changed = QtCore.Signal()
    selection_changed = QtCore.Signal()
    frame_changed = QtCore.Signal(int)
    play_frame = QtCore.Signal(int)     # during playback: the frame shown (also cached frames – scene unchanged)
    mode_changed = QtCore.Signal(str)
    file_loaded = QtCore.Signal()
    undo_done = QtCore.Signal()
    render_done = QtCore.Signal()
    render_frame = QtCore.Signal(int)   # while rendering: the scene frame changed (the frame being rendered)
    render_stats = QtCore.Signal(str)
    title_changed = QtCore.Signal()
    op_done = QtCore.Signal(str, dict, object)
    log = QtCore.Signal(str, str)

    def __init__(self):
        super().__init__()
        self._last_data = 0.0
        self._last_snap = 0.0
        self._snap = None
        self._title = None
        self._stats = ""
        self._was_rendering = False
        self._render_frame = None
        self.viewport = None     # set by the main window
        self.viewport_area = None   # all 3D views (ViewportArea); viewport is the active one
        self.playing = False     # animation playback in the timeline
        self.seq_solo = False      # the Video Sequencer plays without the Timeline / 3D views following
        self.seq_solo_frame = None  # the frame the Timeline keeps showing meanwhile
        self.display_frame = None  # frame shown from the playback cache (scene frame not changed), else None
        self.main_window = None
        self.redo_until = 0.0    # an operator is being redone again and again (dragging a value) until then

    def tick(self):
        now = time.monotonic()
        F = bridge.Flags
        if F.file_loaded:
            F.file_loaded = False
            self._snap = None
            self.file_loaded.emit()
        if F.undo:
            F.undo = False
            self.undo_done.emit()
        rendering = bridge.is_rendering()
        if self._was_rendering and not rendering:
            self.render_done.emit()
        self._was_rendering = rendering
        if rendering:
            # don't touch the scene while rendering – only report the frame an animation render is on
            try:
                f = bpy.context.scene.frame_current
            except Exception:
                f = None
            if f is not None and f != self._render_frame:
                self._render_frame = f
                self.render_frame.emit(f)
            return  # don't touch the scene while rendering
        self._render_frame = None
        # during playback the viewport is redrawn by the playback itself; the rest of the UI
        # (properties, outliner…) only needs an occasional refresh
        data_interval = 0.5 if self.playing or getattr(self, "seq_solo", False) else 0.06
        if F.depsgraph and now - self._last_data > data_interval:
            F.depsgraph = False
            self._last_data = now
            self.data_changed.emit()
        if now - self._last_snap > 0.05:
            self._last_snap = now
            self._check_snapshot()

    def _check_snapshot(self):
        ctx = bpy.context
        try:
            vl = ctx.view_layer
            active = vl.objects.active.name if vl.objects.active else ""
            sel = tuple(sorted(o.name for o in ctx.selected_objects))
            frame = ctx.scene.frame_current
            mode = ctx.mode
            bones = ()
            if mode == "POSE" and vl.objects.active is not None and vl.objects.active.pose is not None:
                ob = vl.objects.active
                ab = ob.data.bones.active
                bones = ((ab.name if ab else ""),
                         tuple(pb.name for pb in ob.pose.bones if pb.select))
        except Exception:
            return
        snap = (active, sel, frame, mode, bones)
        old = self._snap
        self._snap = snap
        if old is None or old[:2] != snap[:2] or old[4] != snap[4]:
            self.selection_changed.emit()
        if old is None or old[2] != frame:
            self.frame_changed.emit(frame)
        if old is None or old[3] != mode:
            self.mode_changed.emit(mode)
        title = (bpy.data.filepath, bpy.data.is_dirty)
        if title != self._title:
            self._title = title
            self.title_changed.emit()


def hub():
    return _hub


def idle_seconds():
    """Seconds since the user last moved the mouse, scrolled or pressed a key in Qt Shell (background work
    such as filling the playback cache waits for this)."""
    return time.monotonic() - _last_input


def prefs():
    return _prefs


def _notify_with_context(app, obj, ev):
    """Delivers a Qt event inside a Blender context when Blender's own loop dispatched it.

    Module-level on purpose: after an add-on reload the running QApplication is still an instance of the
    *old* ShellApp class, so this must not rely on super() or on the class – it looks up the current
    module state through sys.modules every time."""
    base = QtWidgets.QApplication.notify
    et = ev.type()
    if et in _INPUT_EVENTS:
        m = sys.modules.get(__name__)
        if m is not None:
            m._last_input = time.monotonic()
    if et == QtCore.QEvent.ToolTip:
        # Python tooltips (Edit → Qt Preferences… → Interface)
        pt = sys.modules.get(__name__.rsplit(".", 1)[0] + ".pytips")
        if pt is not None and pt.enabled() and pt.handle(obj, ev):
            return True
    if et == QtCore.QEvent.MouseButtonPress:
        # a click into Qt takes the keyboard back from the embedded Blender 3D view (Sculpt Mode)
        sv = sys.modules.get(__name__.rsplit(".", 1)[0] + ".sculptview")
        if sv is not None and sv._views:
            sv.qt_pressed(obj)
    if et == QtCore.QEvent.MouseButtonPress and ev.button() == QtCore.Qt.MiddleButton \
            and ev.modifiers() & QtCore.Qt.ShiftModifier:
        # Shift + middle click: copy the Python command of a button / field / menu item
        pt = sys.modules.get(__name__.rsplit(".", 1)[0] + ".pytips")
        if pt is not None and pt.copy_on_click(obj, ev):
            return True
    mod = sys.modules.get(__name__)
    win = getattr(mod, "_win", None) if mod is not None else None
    if win is not None:
        try:
            need = bpy.context.area is None
        except Exception:
            need = False
        if need:
            try:
                cm = mod.bridge.blender_context()
                cm.__enter__()
            except Exception:
                return base(app, obj, ev)
            try:
                return base(app, obj, ev)
            finally:
                try:
                    cm.__exit__(None, None, None)
                except Exception:
                    pass
    return base(app, obj, ev)


class ShellApp(QtWidgets.QApplication):
    """QApplication that gives every event a Blender context.

    On Windows (and partly elsewhere) Blender's own event loop (GHOST) also dispatches
    messages to Qt windows, i.e. outside the temp_override of our pump. Without this wrapper
    a key press would see bpy.context without a 3D view (mode == 'OBJECT' even in edit mode,
    and operators would fail).
    """

    def notify(self, obj, ev):
        return _notify_with_context(self, obj, ev)


# ---- sleep / freeze handling (since 0.128.2)
WAKE_GAP = 15.0          # seconds without a pump pass (wall clock) = the PC slept / Blender was blocked
FREEZE_SECONDS = 30      # main loop stuck this long → Python stacks of all threads to qtshell_freeze.log
_last_pump_wall = 0.0
_freeze_file = None
_resumes = []            # (time.time(), gap) of the detected wake-ups – tests / diagnostics
_armed_at = 0.0          # re-arming starts a new watchdog thread (CPython) – at most once a second


def freeze_log_path():
    import tempfile
    return os.path.join(tempfile.gettempdir(), "qtshell_freeze.log")


def _arm_watchdog():
    """faulthandler's own C thread dumps every thread's Python stack when the pump has not run for
    FREEZE_SECONDS – it works while the main thread hangs in C code (no GIL needed). Re-armed every pass."""
    global _freeze_file
    try:
        import faulthandler
        if _freeze_file is None or _freeze_file.closed:
            path = freeze_log_path()
            if os.path.exists(path) and os.path.getsize(path) > 512 * 1024:
                os.replace(path, path + ".old")
            _freeze_file = open(path, "a", encoding="utf-8")
        faulthandler.dump_traceback_later(FREEZE_SECONDS, repeat=False, file=_freeze_file, exit=False)
    except Exception:
        pass


def _freeze_note(text):
    """A time stamp line in qtshell_freeze.log (faulthandler's dumps carry none)."""
    try:
        _arm_watchdog()
        _freeze_file.write(f"--- {time.strftime('%Y-%m-%d %H:%M:%S')} {text}\n")
        _freeze_file.flush()
    except Exception:
        pass


def _stop_watchdog():
    try:
        import faulthandler
        faulthandler.cancel_dump_traceback_later()
    except Exception:
        pass


def _on_resume(gap):
    """The pump did not run for `gap` seconds (wall clock) – usually Windows sleep / hibernation. Right after
    waking the display driver and the monitors come back; drawing into Blender's GPU context then can hang
    (the whole UI froze after sleep). So: no viewport drawing and no background work for a moment, then the
    GPU context is made current again, Blender's windows hidden again if Windows showed them, and the views
    redrawn."""
    global _last_input
    _resumes.append((time.time(), gap))
    del _resumes[:-20]
    bridge.log(f"Qt Shell: the main loop was paused for {gap:.0f} s (sleep?) – resuming carefully.", "WARNING")
    _freeze_note(f"resumed after {gap:.0f} s without a pump pass")
    bridge.hold_gpu(3.0)                     # viewport / previews / caches don't draw meanwhile
    _last_input = time.monotonic()           # background caching waits for idleness again
    bridge.later(_after_resume, 2.5)


def _after_resume():
    if _win is None:
        return
    try:
        bridge.restore_gpu_context()
        p = prefs()
        act = getattr(_win, "blender_visible_act", None)
        if (p is None or getattr(p, "hide_blender", True)) and not (act is not None and act.isChecked()):
            native.rehide_visible_blender_windows()   # only when the user keeps Blender's window hidden
        bridge.hold_gpu(0.3)
        area = getattr(_hub, "viewport_area", None)
        if area is not None:
            bridge.later(lambda: area.request_redraw(), 0.4)
    except Exception:
        bridge.log("Resume: " + traceback.format_exc(), "WARNING")


_in_pump = False
_reentries = 0           # times _pump was started again while running (diagnostics, since 0.146.0)


def _pump():
    """One pass of Qt Shell's main loop, run by Blender's timer. Never runs inside itself: switching between
    Blender's window and Qt Shell makes Windows send activation messages, Blender's window procedure can
    run its timers while our processEvents() dispatches them, and a second processEvents() inside the first
    one hung the whole UI (qtshell_freeze.log: _pump inside _pump inside _pump …, 2026-12-18)."""
    global _in_pump, _reentries
    if _in_pump:
        _reentries += 1
        return 0.01
    _in_pump = True
    try:
        return _pump_pass()
    finally:
        _in_pump = False


def _pump_pass():
    global _pump_on, _last_pump_wall
    if _win is None:
        _pump_on = False
        _stop_watchdog()
        return None
    now = time.time()
    if _last_pump_wall and now - _last_pump_wall > WAKE_GAP:
        _on_resume(now - _last_pump_wall)
    _last_pump_wall = now
    global _armed_at
    if now - _armed_at > 1.0:
        _armed_at = now
        _arm_watchdog()
    playing = False
    try:
        with bridge.blender_context():
            _hub.tick()
            playing = _hub.playing
            if playing:
                _win.timeline.playback_tick()
            _app.processEvents(QtCore.QEventLoop.ProcessEventsFlag.AllEvents, 4 if playing else 15)
            # Next frame due soon → keep Blender's loop from sleeping its idle 5 ms. Posted *after*
            # processEvents, otherwise Qt's dispatcher takes the message off the queue first.
            if playing and getattr(_win.timeline, "_next", 0.0) - time.perf_counter() < 0.0055:
                native.wake_event_loop()
    except Exception:
        traceback.print_exc()
    # while playing, run again on the next pass of Blender's event loop
    return 0.0 if playing else 0.01


def qt_window_ids():
    """Native ids of our own Qt windows (only needed on X11 to tell them apart from Blender's).

    Deliberately does not use QApplication.topLevelWidgets(): that also returns Qt's internal windows
    (combo box popups, …) which have no Python wrapper yet, and creating one from a Blender timer
    re-enters our notify() with a half-built object – a crash in Python."""
    ids = []
    if _win is None or not sys.platform.startswith("linux"):
        return ids
    wins = [_win] + [d for d in getattr(_win, "docks", {}).values() if d.isFloating()]
    for w in wins:
        try:
            if w.testAttribute(QtCore.Qt.WA_WState_Created):
                ids.append(int(w.winId()))
        except Exception:
            pass
    return ids


def hover_activate(widget):
    """Editors take the keyboard when the mouse enters them (like Blender). Their window is activated only
    when the active window is the Qt Shell window or one of its floating docks – never over another
    program, Blender's own windows or a Qt Shell window like the Render View / Animation Player (activating
    the main window there pushed those windows behind it)."""
    win = widget.window()
    if win.isActiveWindow():
        return
    act = QtWidgets.QApplication.activeWindow()
    if act is None:
        return                         # another program (or a Blender window) is in front – leave it there
    main = _win
    is_dock = isinstance(act, QtWidgets.QDockWidget) or (main is not None and act is main)
    if is_dock and (win is main or isinstance(win, QtWidgets.QDockWidget)):
        win.activateWindow()


def set_blender_visible(visible):
    ok, msg = native.set_blender_windows_visible(visible, qt_window_ids())
    if not ok:
        bridge.log(f"Blender window: {msg}", "WARNING")
    return ok


_fault_file = None


def _enable_faulthandler():
    """On a hard crash, write the Python stack to <temp>/qtshell_crash.log (Blender's console is hidden)."""
    global _fault_file
    try:
        import faulthandler
        import tempfile
        import os
        if _fault_file is None or _fault_file.closed:
            _fault_file = open(os.path.join(tempfile.gettempdir(), "qtshell_crash.log"), "a", encoding="utf-8")
        faulthandler.enable(file=_fault_file, all_threads=True)
    except Exception:
        pass


def start(addon_prefs=None):
    global _app, _win, _hub, _pump_on, _prefs
    _enable_faulthandler()
    _prefs = addon_prefs
    if _win is not None:
        _win.show()
        _win.raise_()
        _win.activateWindow()
        return
    QtWidgets.QApplication.setHighDpiScaleFactorRoundingPolicy(
        QtCore.Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    _app = QtWidgets.QApplication.instance() or ShellApp(["blender"])
    # NOTE: never reassign notify on the running QApplication's class after a reload. Shiboken caches
    # the Python override; replacing it frees the old function and the next event crashes Blender.
    # ShellApp.notify calls the module-level _notify_with_context by name, so the old class picks up
    # the reloaded code by itself.
    if type(_app).__name__ != "ShellApp":
        bridge.log("QApplication was created before Qt Shell – event context is not guaranteed "
                   "(restart Blender).", "WARNING")
    _app.setQuitOnLastWindowClosed(False)
    if addon_prefs is not None:
        theme.set_scale(getattr(addon_prefs, "ui_scale", 1.0), getattr(addon_prefs, "font_scale", 1.0))
    theme.apply(_app)

    _hub = Hub()
    bridge.add_log_listener(lambda m, lvl: _hub.log.emit(m, lvl))

    # safe start: a marker file exists while the window is being created and shown. If it is still
    # there on the next start, the previous start crashed Blender – the saved window layout is then
    # discarded (a broken layout is the usual cause) and the window starts with the default one.
    import os
    import tempfile
    marker = os.path.join(tempfile.gettempdir(), "qtshell_starting")
    safe = os.path.exists(marker)
    if safe:
        bridge.log("The previous start of Qt Shell did not finish – starting with the default window "
                   "layout.", "WARNING")
        try:
            st = QtCore.QSettings("QtShell", "QtShell")
            st.remove("state")
            st.remove("geometry")
            st.remove("floating_docks")
            st.sync()
        except Exception:
            pass
    try:
        with open(marker, "w") as f:
            f.write(str(time.time()))
    except Exception:
        pass

    def _started():
        try:
            os.remove(marker)
        except Exception:
            pass

    try:
        from .main_window import MainWindow
        with bridge.blender_context():
            _win = MainWindow(_hub)
            _win.show()
        bridge.later(_started, 3.0)
        try:
            from . import splash            # the Qt Shell banner in the middle; gone when the mouse moves
            QtCore.QTimer.singleShot(150, lambda w=_win: splash.show(w))
        except Exception:
            bridge.log("Splash: " + traceback.format_exc(), "WARNING")
        try:
            from . import errorwin          # program errors → a window with "Report on GitHub"
            errorwin.install(_win)
        except Exception:
            bridge.log("Error window: " + traceback.format_exc(), "WARNING")
    except Exception:
        # never leave the user without a window: log the error and bring Blender back
        bridge.log("Qt Shell window could not be created:\n" + traceback.format_exc(), "ERROR")
        _started()
        _win = None
        set_blender_visible(True)
        return
    if not _pump_on:
        _pump_on = True
        bpy.app.timers.register(_pump, first_interval=0.0, persistent=True)
    if addon_prefs is None or addon_prefs.hide_blender:
        # wait a moment until the Qt window really exists (so it is excluded from the X11 search)
        bridge.later(lambda: set_blender_visible(False), 0.5)


_rebuild_pending = False


def preview_interface_size(ui, font):
    """Live preview: fonts and style sheet only (fixed widget sizes update on rebuild)."""
    if _app is None:
        return
    theme.set_scale(ui, font)
    theme.apply(_app)


def apply_interface_size():
    """Applies the size from the add-on preferences and rebuilds the Qt window (once per burst)."""
    global _rebuild_pending
    if _rebuild_pending or _win is None:
        return
    _rebuild_pending = True

    def run():
        global _rebuild_pending
        _rebuild_pending = False
        p = _prefs
        if p is not None:
            theme.set_scale(p.ui_scale, p.font_scale)
        stop(show_blender=False)
        start(p)

    bridge.later(run, 0.05)


def stop(show_blender=True):
    global _win, _hub, _last_pump_wall
    _stop_watchdog()
    _last_pump_wall = 0.0
    if show_blender:
        set_blender_visible(True)
    try:
        from . import errorwin
        errorwin.uninstall()
    except Exception:
        pass
    if _win is not None:
        try:
            _win.shutdown()
            _win.hide()
            _win.deleteLater()
        except Exception:
            pass
    _win = None
    bridge.file_dialog_hook = None
    bridge.special_op_hook = None
    bridge.after_op_hook = None
    if _app is not None:
        _app.processEvents()
