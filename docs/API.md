# Qt Shell – Python API reference

`qt_shell.api` lets scripts and add-ons extend the Qt Shell window: add dockable panels and menu items,
control the 3D views, draw over the viewport, react to events and show messages.

- **API version:** `1.14` (`qt_shell.api.API_VERSION == (1, 14)`), Qt Shell 0.110.0 – every command with an example: [Command reference](#15-command-reference)
- **Requires:** Blender 4.2+, PySide6 (installed from the add-on preferences)

---

## Contents

1. [Getting started](#1-getting-started)
2. [Basics: threads, context, errors](#2-basics-threads-context-errors)
3. [Window and status bar](#3-window-and-status-bar)
4. [Docks (panels)](#4-docks-panels)
5. [Menu items and shortcuts](#5-menu-items-and-shortcuts)
6. [3D views](#6-3d-views)
7. [Viewport layout (split views)](#7-viewport-layout-split-views)
8. [Overlays (drawing over the viewport)](#8-overlays-drawing-over-the-viewport) · [Buttons over the viewport](#buttons-over-the-viewport)
9. [Events](#9-events)
10. [Ownership and cleanup](#10-ownership-and-cleanup)
11. [Scripts: run, reload, unload, auto-load](#11-scripts-run-reload-unload-auto-load)
12. [Using the API from an add-on](#12-using-the-api-from-an-add-on)
13. [Complete example](#13-complete-example)
14. [Version history](#14-version-history)
15. [Command reference](#15-command-reference) – every command: synopsis, return value, parameters, example

---

## 1. Getting started

```python
import qt_shell.api as qs

qs.set_viewport_layout("quad")      # four views
qs.status("Hello from my script")   # message in the status bar
```

Where to run it:

| Where | How |
|---|---|
| **Console** (bottom tabs) | Type a line, press Enter. Good for trying things out. |
| **Text editor** (bottom tabs) | `+ New`, write a script, **▶ Run Script** (Alt+P). **Ctrl+Enter** runs the selected lines / the current line. Names are suggested after `.` (e.g. `qs.` lists this API) – **Ctrl+Space** shows suggestions any time. |
| **On startup** | See [Auto-load](#auto-load). |
| **From an add-on** | See [section 12](#12-using-the-api-from-an-add-on). |

`bpy` is Blender itself (objects, materials, animation, operators). `qs` is the Qt Shell window
(panels, menus, views, status bar). Most scripts use both.

---

## 2. Basics: threads, context, errors

- **Main thread, valid context.** Every callback you give to the API (dock factories, menu actions,
  overlays, event handlers) runs on Blender's main thread with a valid context, so `bpy.context` and
  `bpy.ops` work inside it.
- **Errors don't break the UI.** An exception in a callback is caught and written to the Console and
  to `%TEMP%\qtshell.log` (Windows) / `$TMPDIR/qtshell.log`. A failing **overlay** is removed after its
  first error, so it does not flood the log on every repaint.
- **Registrations persist.** Docks, menu items, overlays and event handlers are kept in a registry
  that lives for the whole Blender session. When the Qt window is rebuilt (Interface Size, add-on
  reload) they are installed again automatically. They also survive opening another .blend file.
- **Register any time.** You can register before Qt Shell is started; everything is applied when the
  window opens.
- **No PySide6 needed to import.** `import qt_shell.api` works even when PySide6 is missing –
  `is_running()` is then `False`. Import PySide6 only inside your callbacks.
- **IDs.** Functions that take an id (`dock_id`, `action_id`, `overlay_id`) replace an existing item with
  the same id, so running a script twice does not create duplicates.

---

## 3. Window and status bar

### Restart Blender
`qt_shell.api.main_window().restart_blender(confirm=True)` (Qt Shell 0.74.0) quits Blender and starts it again with
the current file (when saved); `confirm=True` asks Save / Discard / Cancel when the file has unsaved changes.

### `is_running() -> bool`
`True` when the Qt Shell window exists.

### `main_window() -> QMainWindow | None`
The Qt main window. Useful as a parent for your own dialogs. Its attributes are **not** part of the
stable API.

```python
from PySide6 import QtWidgets
QtWidgets.QMessageBox.information(qs.main_window(), "Info", "Done")
```

### `status(text, timeout_ms=4000)`
Shows `text` in the status bar at the bottom of the window.

| Parameter | Description |
|---|---|
| `text` | Message (converted with `str()`). |
| `timeout_ms` | How long it stays, in milliseconds. `0` = until the next message replaces it. |

Every message is also written to the Console (grey) and kept in the status history.

### `status_history() -> list[tuple[str, str]]`
The status bar messages of this Blender session, `[("19:25:59", "text"), …]`, newest **last**, at most 200.
In the UI: click the status bar or the 🕘 button at its right end.

---

## 4. Docks (panels)

### `add_dock(dock_id, title, factory, area="right", visible=True) -> str`
Adds a dockable panel. It also appears in the **Window** menu, so the user can show/hide it.

| Parameter | Description |
|---|---|
| `dock_id` | Unique id (string). Calling again with the same id replaces the dock. |
| `title` | Title of the dock. |
| `factory` | `fn() -> QWidget`. Called every time the Qt window is built – it must create a **new** widget each time. |
| `area` | `"left"`, `"right"`, `"bottom"` or `"top"` – where it appears the first time. The position the user drags it to is remembered. |
| `visible` | Shown the first time (later the saved state wins). |

Returns `dock_id`.

### `remove_dock(dock_id)`
Removes the dock.

```python
def make_panel():
    from PySide6 import QtWidgets
    w = QtWidgets.QWidget()
    lay = QtWidgets.QVBoxLayout(w)
    for name in ("TOP", "FRONT", "RIGHT"):
        b = QtWidgets.QPushButton(name.title(), w)
        b.clicked.connect(lambda _=False, n=name: qs.set_view(n))
        lay.addWidget(b)
    lay.addStretch(1)
    return w

qs.add_dock("my_views", "My Views", make_panel, area="left")
```

> **Tip:** give every widget its parent when you create it (`QPushButton("…", w)`). A widget added to
> a layout that is not yet installed on a widget can be freed by Python and crash Qt when the
> window is shown.

> **Tip:** the factory runs again when the window is rebuilt, and the old widget is deleted.
> If you keep a reference to a widget, catch `RuntimeError` when using it (see the
> [complete example](#13-complete-example)).

---

## 5. Menu items and shortcuts

### `add_menu_action(menu, text, callback, shortcut=None, tooltip=None, action_id=None) -> str`
Adds an item to a menu of the menu bar.

| Parameter | Description |
|---|---|
| `menu` | Title of a top-level menu. An existing one – `File`, `Edit`, `Add`, `Object`, `Select`, `View`, `Render`, `Window`, `Help` – or a new one (e.g. `Tools` or the name of your add-on), which is created before **Help**. |
| `text` | Text of the item. |
| `callback` | `fn()` – runs in Blender's context. |
| `shortcut` | Optional key, e.g. `"Ctrl+Alt+H"`. Active in the whole Qt window and shown in the menu. |
| `tooltip` | Optional tooltip / status tip. |
| `action_id` | Optional id; default `"<menu>/<text>"`. |

Returns the action id.

### `remove_menu_action(action_id)`
Removes the item (and its shortcut).

```python
qs.add_menu_action("Tools", "Frame Selected", qs.frame_selected,
                   shortcut="Ctrl+Alt+F", action_id="my_frame")
qs.remove_menu_action("my_frame")
```

Items are added at the end of the menu, after a separator. Menus generated from Blender (File, Add,
Object, …) get them when they open.

> Functions appended to Blender's own menus (`bpy.types.VIEW3D_MT_add.append(draw_fn)`) also appear in
> Qt Shell automatically – no API needed.

---

## 6. 3D views

All functions in this section act on the **active view** – the view under the mouse / last clicked
(it has a blue frame when there are several views). They do nothing / return `None` when Qt Shell is
not running.

### `get_view() -> dict | None`
The current view:

| Key | Description |
|---|---|
| `target` | `(x, y, z)` – the point the view orbits around |
| `distance` | Distance from the target |
| `yaw` | Rotation around Z, radians |
| `pitch` | Tilt, radians: `0` = from above, `π/2` = horizontal, `π` = from below |
| `ortho` | `True` for orthographic |
| `camera_view` | `True` when looking through the scene camera |
| `name` | e.g. `"User Perspective"`, `"Top Orthographic"` |

### `set_view(preset=None, target=None, distance=None, yaw=None, pitch=None, ortho=None) -> bool`
Changes the view.

| Parameter | Description |
|---|---|
| `preset` | `"FRONT"`, `"BACK"`, `"LEFT"`, `"RIGHT"`, `"TOP"`, `"BOTTOM"` (orthographic views) or `"CAMERA"` (toggles the camera view). |
| `target`, `distance`, `yaw`, `pitch` | Set the orbit view directly (leaves the camera view). |
| `ortho` | `True` / `False` – orthographic / perspective. |

Returns `False` when Qt Shell is not running.

```python
import math
qs.set_view("TOP")
qs.set_view(target=(0, 0, 1), distance=12, yaw=math.radians(45), pitch=math.radians(60), ortho=False)
v = qs.get_view()
qs.set_view(yaw=v["yaw"] + math.radians(15))     # orbit 15°
```

### `frame_all()` / `frame_selected()`
Fit all visible objects / the selected objects into the view (like Home / Numpad .).

### `redraw()`
Redraws **all** views (scene and overlays). Call it after changing what your overlay draws.

### `viewport() -> QWidget | None`
The active view widget. Prefer the functions above – its attributes are not stable API.

### `viewport_size() -> (width, height) | None`
Size of the active view in Qt (logical) pixels.

### `view_matrix()` / `projection_matrix()` -> `mathutils.Matrix | None`
4×4 matrices of the active view for its current size.

### `project(co) -> (x, y) | None`
World coordinates → pixel position in the active view widget (`(0, 0)` = top-left), or `None` when
the point is behind the view.

```python
ob = bpy.context.object
print(qs.project(ob.matrix_world.translation))
```

---

## 7. Viewport layout (split views)

### `set_viewport_layout(mode) -> bool`

| `mode` | Layout |
|---|---|
| `"single"` | One view |
| `"side"` | Two views side by side |
| `"stacked"` | Two views, one above the other |
| `"quad"` | Four views: Top · Perspective / Front · Right |

Returns `False` when Qt Shell is not running. Raises `ValueError` for an unknown mode.
Each view keeps its own camera; when switching to `"quad"`, the Top / Front / Right views are set and
framed. In the UI: **▦ Layout** in the viewport header, *View → Viewport Layout*, or **Ctrl+Alt+Q**.

### `viewport_layout() -> str | None`
The current layout (`"single"`, `"side"`, `"stacked"` or `"quad"`).

### `viewports() -> list[QWidget]`
All visible view widgets of the current layout.

The shading (Solid / Material / Rendered) is Blender's own setting and is shared by all views.

---

## 8. Overlays (drawing over the viewport)

### `add_overlay(overlay_id, fn) -> str`
Draws over **every** 3D view with Qt's `QPainter`. `fn(painter, ctx)` is called on every repaint of
each view – keep it fast.

`ctx` (`OverlayContext`):

| Attribute | Description |
|---|---|
| `ctx.width`, `ctx.height` | Size of the view being painted |
| `ctx.view_matrix`, `ctx.projection_matrix` | Matrices of that view |
| `ctx.project(co)` | World coordinates → `QPointF` in that view, or `None` if behind the view |

The painter state is saved and restored around your function. If `fn` raises, the overlay is
removed and the error is logged.

### `remove_overlay(overlay_id)`

```python
def draw_names(painter, ctx):
    from PySide6 import QtCore, QtGui
    painter.setPen(QtGui.QColor("#ffcc33"))
    for ob in bpy.context.visible_objects:
        p = ctx.project(ob.matrix_world.translation)
        if p is not None:
            painter.drawText(p + QtCore.QPointF(8, -8), ob.name)

qs.add_overlay("names", draw_names)
qs.remove_overlay("names")
```

The overlay is repainted when the view changes. If it shows something that changes on its own
(a timer, external data), call `qs.redraw()`.


### Buttons over the viewport

An overlay only draws – it can't be clicked. For a clickable button in the 3D view, create a normal
PySide widget with the **viewport as its parent**: it then floats over the view. The full script is
[`examples/viewport_button.py`](../examples/viewport_button.py).

```python
import bpy
import qt_shell.api as qs

_buttons = []          # the Qt buttons we created (to remove them again)


def add_cube():
    """What the button does – runs inside Blender, bpy and bpy.ops work here."""
    bpy.ops.mesh.primitive_cube_add(location=bpy.context.scene.cursor.location)
    qs.status("Cube added")


def _make_buttons(*_args):
    _remove_buttons()
    from PySide6 import QtWidgets
    for vp in qs.viewports():                          # every visible 3D view
        b = QtWidgets.QPushButton("+ Cube", vp)        # parent = the viewport -> it floats over it
        b.setToolTip("Add a cube at the 3D cursor")
        b.clicked.connect(add_cube)
        b.move(10, 50)                                 # x, y from the top-left corner of the view
        b.show()
        _buttons.append(b)


def _remove_buttons():
    for b in _buttons:
        try:
            b.deleteLater()
        except RuntimeError:                           # already deleted with its viewport
            pass
    _buttons.clear()


def register():
    _make_buttons()
    qs.on("window", _make_buttons)    # the Qt window was rebuilt (Interface Size…) -> add them again


def unregister():
    _remove_buttons()


if __name__ == "__main__":
    register()
```

How it works:

- `qs.viewports()` returns the visible 3D views; the button is created as their child, so it is shown on
  top of the view and moves with it.
- The button's `clicked` handler runs inside Blender's context, so `bpy` and `bpy.ops` work in it.
- The Qt window is rebuilt e.g. after *Window → Interface Size*; the `"window"` event creates the buttons
  again.
- **■ Unload** removes the `"window"` handler automatically and calls `unregister()`, which deletes the
  buttons (Qt widgets you create yourself are not tracked, so remove them in `unregister()`).

Adapt it:

| What | Where |
|---|---|
| Text of the button | `QPushButton("+ Cube", vp)` |
| What it does | the body of `add_cube()` – e.g. `bpy.ops.object.shade_smooth()` or `qs.set_viewport_layout("quad")` |
| Position | `b.move(10, 50)` – pixels from the top-left corner of the view |
| More buttons | create another `QPushButton` in `_make_buttons()`, e.g. at `move(10, 85)` |

> The buttons are added to the views that are visible when the script runs. After switching the
> layout (e.g. to Four Views) run the script again. For buttons in a panel *next to* the viewport, use a
> [dock](#4-docks-panels) instead.

---

## 9. Events

### `on(event, fn) -> handle`
Calls `fn` when something happens. Returns a handle for `off()`. Raises `ValueError` for an unknown
event name.

### `off(handle)`
Removes the handler.

| Event | Arguments | When |
|---|---|---|
| `"data"` | `fn()` | Scene data changed (throttled) |
| `"selection"` | `fn()` | Selection or active object changed |
| `"frame"` | `fn(frame: int)` | Current frame changed |
| `"mode"` | `fn(mode: str)` | Mode changed: `"OBJECT"`, `"EDIT_MESH"`, … |
| `"file"` | `fn()` | A .blend file was loaded |
| `"undo"` | `fn()` | Undo / redo |
| `"render"` | `fn()` | F12 render finished |
| `"operator"` | `fn(idname, props, result)` | An operator was run from Qt Shell |
| `"playback"` | `fn(playing: bool)` | Animation playback started / stopped |
| `"window"` | `fn(main_window)` | The Qt window was (re)built |
| `"script"` | `fn(key: str, state: str)` | A script changed state (see [section 11](#11-scripts-run-reload-unload-auto-load)) |

`qs.EVENTS` contains the list of names.

```python
h = qs.on("frame", lambda f: qs.status(f"Frame {f}", 1000))
qs.off(h)
```

---

## 10. Ownership and cleanup

Everything registered inside `with qs.owner(name):` belongs to that owner and can be removed in one
call. This is the easiest way to clean up in an add-on's `unregister()`.

### `owner(name)` – context manager
### `current_owner() -> str | None`
### `owned(name) -> list[tuple[str, str]]`
What the owner registered: `[("dock", "my_panel"), ("action", "Tools/Hello"), ("overlay", …), ("event", "h3")]`.

### `cleanup(name) -> int`
Removes everything the owner registered. Returns the number of removed items.

```python
with qs.owner("my_addon"):
    qs.add_dock("my_panel", "My Panel", make_panel)
    qs.add_menu_action("Tools", "Hello", lambda: qs.status("Hello"))

qs.cleanup("my_addon")
```

Scripts run by Qt Shell (Text editor, auto-load) are owners automatically – their key (see below) is
the owner name.

---

## 11. Scripts: run, reload, unload, auto-load

Qt Shell records what a script registers while it runs:

- Qt Shell API docks, menu items, overlays, event handlers,
- `bpy` classes (`bpy.utils.register_class`),
- `bpy.app.handlers`.

**■ Unload** (Text editor) calls the script's `unregister()` if it has one, and then removes everything
that is still registered. **Run** on a loaded script unloads it first (= **⟳ Reload**), so editing and
re-running never leaves duplicates.

Not tracked automatically: `bpy.app.timers`, keymaps and functions appended to Blender menus –
remove those in `unregister()`.

Recommended structure (the same as a Blender add-on):

```python
import bpy
import qt_shell.api as qs

def register():
    qs.add_menu_action("Tools", "Hello", lambda: qs.status("Hello"), action_id="hello")

def unregister():          # optional in Qt Shell
    qs.remove_menu_action("hello")

if __name__ == "__main__":
    register()
```

### Script keys
A script is identified by a key:

- `"text:<name>"` – a text in `bpy.data.texts` without a file (saved in the .blend),
- `"file:<path>"` – a `.py` file (also a text opened from that file; its current content is run).

### `qt_shell.scripts` – managing scripts from Python

```python
import qt_shell.scripts as s
```

| Function | Description |
|---|---|
| `s.key_for_text(text)` | Key of a `bpy.types.Text`. |
| `s.run(key)` | Runs the script (unloads it first if loaded). Returns a result with `.ok`, `.output`, `.error_line`, `.removed`. |
| `s.unload(key)` | Calls `unregister()` and removes what is left. Returns a result (`.removed` = number of removed items). |
| `s.unload_all()` | Unloads every loaded script. |
| `s.is_loaded(key)` | `True` when the script has run in this session and was not unloaded. |
| `s.info(key)` | `None` or `{"status": "loaded" | "ran" | "error", "items": n, "error_line", "time", "has_unregister"}`. |
| `s.items(key)` | Human-readable list of what the script registered. |
| `s.add_file(path)` | Adds a .py file to the script list; returns its key. |
| `s.remove_file(key)` | Removes the file from the list (the file itself is kept). |
| `s.set_autoload(key, on)` | Turns auto-load on / off (see below). |
| `s.autoload(key)` | `True` when auto-load is on. |

The `"script"` event is emitted with these states: `loaded`, `ran`, `error`, `unloaded`, `added`,
`removed`, `autoload`, `blocked`.

### Auto-load

**A file on every start of Qt Shell** (once per Blender session):

```python
import qt_shell.scripts as s
s.set_autoload(s.add_file(r"C:\Users\me\Documents\qt_start.py"), True)
```

The list is stored in Blender's config folder: `config/qt_shell/scripts.json`.

**A text when its .blend file is opened:**

```python
bpy.data.texts["Text"]["qtshell_autoload"] = True    # then save the .blend
```

This needs *Edit → Preferences → Save & Load → Auto Run Python Scripts*. When it is off, the script is
not run and a message appears in the Console.

When another .blend is opened, scripts from the texts of the old file are unloaded.

### Which scripts are loaded

Paste into the **Console** and press Enter:

```python
import qt_shell.scripts as s; print("\n".join(f'{s.info(k)["status"]:8} {s.location(k)}' for k in s.all_keys() if s.info(k)) or "No script is loaded")
```

```
ran      c:\users\me\documents\qt_start.py
loaded   in the .blend
```

| Status | Meaning |
|---|---|
| `loaded` | The script registered something (menu item, dock, overlay, handler, class) that is still active. **■ Unload** removes it. |
| `ran` | The script ran but registered nothing lasting. |
| `error` | The script stopped with an error (see the Console). |

Scripts set to auto-load on startup: `s.managed_files()` → `[(key, autoload), …]`.

### Removing a script

**In the Text editor** (a script opened or written there):

1. Choose the script in the list at the top left of the **Text editor**.
2. **■ Unload** – removes what the script registered (greyed out when there is nothing to remove).
3. **✕** – deletes the text from the .blend file. A file on disk is kept; delete it in your file manager
   if you don't need it.

**A file set to auto-load on startup** – deleting it from the Text editor is not enough, it would run
again on the next start. Remove it from the script list (this also unloads it):

```python
import qt_shell.scripts as s; k = s.add_file(r"C:\Users\me\Documents\qt_start.py"); s.unload(k); s.remove_file(k)
```

`add_file` only turns the path into the script's key – a file that is already in the list is not added
twice. To keep the file in the list and only stop it from running on startup:

```python
import qt_shell.scripts as s; s.set_autoload(s.add_file(r"C:\Users\me\Documents\qt_start.py"), False)
```

**A text set to auto-load with its .blend:**

```python
del bpy.data.texts["Text"]["qtshell_autoload"]    # then save the .blend
```

> **Unload does not undo one-time changes.** It removes what a script *registered*, not what it *did*:
> objects it created stay in the scene (delete them or use Ctrl+Z), and a layout it switched to stays
> (`qs.set_viewport_layout("single")` or Ctrl+Alt+Q).

---

## 12. Using the API from an add-on

Make Qt Shell optional – your add-on keeps working without it:

```python
try:
    import qt_shell.api as qs
except ImportError:
    qs = None

def register():
    # … your normal registration …
    if qs is not None:
        with qs.owner(__package__):
            qs.add_menu_action("Tools", "My Tool", my_tool, action_id=f"{__package__}.my_tool")

def unregister():
    if qs is not None:
        qs.cleanup(__package__)
    # … your normal unregistration …
```

Most add-ons need nothing special, because Qt Shell runs Blender's own UI code:

- **Properties editor panels** (`bl_space_type = 'PROPERTIES'`) appear in the Properties dock,
- **3D view sidebar panels** (`bl_space_type = 'VIEW_3D'`, `bl_region_type = 'UI'`) appear in the
  Sidebar (N), one tab per `bl_category`,
- **menu entries** appended to Blender menus appear in Qt Shell menus,
- **operators** work from menus, F3 search and panel buttons.

Use `qt_shell.api` for things that exist only in Qt Shell: Qt docks, Qt menu items with shortcuts,
QPainter overlays, view control and the viewport layout.

---

## 13. Complete example

A dock that shows the active object and updates on selection / frame changes, a menu with a shortcut
and an overlay with object names. Open it in the Text editor and press Alt+P; **■ Unload** removes
everything. (A shorter version of [`examples/api_demo.py`](../examples/api_demo.py).)

```python
import bpy
import qt_shell.api as qs

_state = {"label": None}


def _update_label(*_args):
    lab = _state["label"]
    if lab is None:
        return
    ob = bpy.context.view_layer.objects.active
    try:
        lab.setText(f"Active object: {ob.name if ob else '—'}\n"
                    f"Selected: {len(bpy.context.selected_objects)}\n"
                    f"Frame: {bpy.context.scene.frame_current}")
    except RuntimeError:          # the widget was deleted (window rebuilt)
        _state["label"] = None


def make_dock():
    from PySide6 import QtWidgets
    w = QtWidgets.QWidget()
    lay = QtWidgets.QVBoxLayout(w)
    _state["label"] = QtWidgets.QLabel(w)
    lay.addWidget(_state["label"])
    for text, fn in (("Top view", lambda: qs.set_view("TOP")),
                     ("Four views", lambda: qs.set_viewport_layout("quad")),
                     ("Frame all", qs.frame_all)):
        b = QtWidgets.QPushButton(text, w)
        b.clicked.connect(fn)
        lay.addWidget(b)
    lay.addStretch(1)
    _update_label()
    return w


def draw_names(painter, ctx):
    from PySide6 import QtCore, QtGui
    painter.setPen(QtGui.QColor("#ffcc33"))
    for ob in bpy.context.visible_objects:
        p = ctx.project(ob.matrix_world.translation)
        if p is not None:
            painter.drawText(p + QtCore.QPointF(8, -8), ob.name)


def register():
    qs.add_dock("api_demo", "API Demo", make_dock, area="left")
    qs.add_menu_action("Tools", "Say Hello", lambda: qs.status("Hello!"),
                       shortcut="Ctrl+Alt+H", action_id="demo_hello")
    qs.add_overlay("demo_names", draw_names)
    qs.on("selection", _update_label)
    qs.on("frame", _update_label)


if __name__ == "__main__":
    register()
```

No `unregister()` is needed here – Unload removes what `register()` added.

---

## 14. Version history

Oldest first. `qt_shell.api.API_VERSION` is the last row.

| API | Qt Shell | Changes |
|---|---|---|
| 1.0 | 0.6.0 | First version: docks, menu actions, status, view control, overlays, events. |
| 1.1 | 0.8.0 | `owner()`, `current_owner()`, `owned()`, `cleanup()`; `"script"` event; registrations survive opening another .blend; script manager (`qt_shell.scripts`). |
| 1.2 | 0.9.0 – 0.9.1 | `set_viewport_layout()`, `viewport_layout()`, `viewports()`; overlays drawn in every view. 0.9.1: `status_history()`, status messages also in the Console. |
| 1.3 | 0.31.1 | `outliner()` – the Outliner from a script (modes, search, options, columns, collections, parenting, visibility). |
| 1.4 | 0.33.0 | `render_view()` – the Render View window (slots, channels, zoom, save, clipboard). |
| 1.5 | 0.34.0 | `set_tool()`, `active_tool()`, `TOOLS` – the 3D viewport's toolbar tools (incl. Annotate, Measure, Add); Render View: `set_tool()`, annotations (`add_annotation`, `annotations`, `clear_annotations`, `undo_annotation`, `set_annotation_style`), `set_overlays`, `set_gizmos`, `set_toolbar`. |
| 1.6 | 0.36.0 | `timeline()` – the Timeline: view range / zoom, play / stop / step, loop mode, preview range, frame rate, seconds, key selection / moving, markers. |
| 1.7 | 0.53.1 | `uv_editor()` – the UV editor: component mode, Blender UV operators in a UV editor context, projections, unwrap / layout, move / rotate / flip / align / normalize, texel density, display toggles, image. |
| 1.8 | 0.58.0 | `run_op(idname, invoke=False, **props)` – a Blender operator run like Qt Shell's menus (3D view context, Qt-handled operators, undo). |
| 1.9 | 0.64.0 | `image_editor()` – the Image editor: sources (compositor Viewer, render result, rendered animation, images), live compositor updates, channels, zoom, frames / playback, export image / animation (MP4, image sequences). |
| 1.10 | 0.68.0 | Render View `set_tool("BLUE_PENCIL", variant)`, `picture()`, `has_drawings()`; Animation Player `set_blue_pencil()`; `bluepencil.ImageBPTools`, `bluepencil.set_variant()`, `bluepencil.paint_layers()`. |
| 1.11 | 0.71.0 | Animation Player `export_animation(path, kind, start, end, blue_pencil)` – Save Animation clean or with Blue Pencil burnt in; `bluepencil.has_drawings()`, `bluepencil.paint_layers(…, always=True)`. |
| 1.12 | 0.72.0 | `check_for_updates()` (Help → Check for Qt Shell Updates… dialog), `latest_release()` – the newest GitHub release. |
| 1.13 | 0.102.0 | `video_sequencer()` – the Video Sequencer: add movies / sounds / images / scenes / camera shots / text / colour / adjustment / transitions, cut, delete (ripple), duplicate, move, trim, meta strips, play with sound. |
| 1.14 | 0.109.0 | Video Sequencer `export_video(path, fmt, start, end, quality, scale, audio)`, `last_export`; `qt_shell.seq_export.formats()`. |

Check the version in your code:

```python
if qs.API_VERSION >= (1, 2):
    qs.set_viewport_layout("quad")
```

## Render View from a script

`qt_shell.api.render_view()` (API 1.4) returns Qt Shell's render window (Blender's Image Editor with the Render Result):

```python
import qt_shell
rv = qt_shell.api.render_view()
rv.present()                         # show it (F11)
rv.set_slot(1)                       # Slot 2 – the next render goes there (J / Alt+J cycle the slots)
rv.set_channel("ALPHA")              # COLOR_ALPHA, COLOR, ALPHA, RED, GREEN, BLUE
rv.passes()                          # {"ViewLayer": ["Combined", "Depth", "Normal", …]}
rv.set_pass("Depth"); rv.set_layer("ViewLayer")
rv.zoom(1); rv.fit()                 # 1:1, Frame All
rv.save_as("C:/renders/frame.png")   # the format follows the extension (.png .jpg .exr .tif .webp .bmp)
rv.copy_to_clipboard()
# API 1.5 – toolbar (T), annotations, header toggles
rv.set_tool("ANNOTATE", "LINE")      # SAMPLE, or ANNOTATE with FREEHAND / LINE / POLYGON / ERASER
rv.set_tool("BLUE_PENCIL", "BRUSH")  # API 1.10 – Blue Pencil over the render (the Render View's own layers)
rv.picture()                         # API 1.10 – QImage as shown: render + Blue Pencil + annotations
rv.add_annotation([(10, 10), (200, 120)], color="#ff4040", width=4)   # image pixels from the top-left
rv.annotations()                     # strokes of the active render slot: [{"pts", "color", "width"}, …]
rv.undo_annotation(); rv.clear_annotations()
rv.set_annotation_style(color="#619bc7", width=3)   # colour / thickness of new strokes
rv.set_overlays(False); rv.set_gizmos(True); rv.set_toolbar(True)
```

Render View annotations are kept per render slot for the Blender session. Since Qt Shell 0.67.3 Save / Save As
(PNG, JPEG, TIFF, WebP, BMP), Copy to Clipboard and Edit Externally write the picture as shown – with the
annotations and the Blue Pencil of the render's camera (OpenEXR keeps the clean render).

**Animation Player** (API 1.10): `qs.main_window().anim_player.set_blue_pencil(True)` draws Blue Pencil on the
frame shown – the strokes go to the Animation Player's own layers at that frame. Since Qt Shell 0.69.0 every Blue
Pencil layer has a `"space"`: `VIEWPORT`, `RENDER` or `ANIM` (`bluepencil.SPACES`, `bluepencil.in_space(layer, camera,
space)`, `bluepencil.new_layer(..., space=…)`); each window draws only its own layers.
Since Qt Shell 0.71.0 (API 1.11) `anim_player.export_animation(path=None, kind=None, start=None, end=None, blue_pencil=None)` saves the frames played: kind `MP4`, `PNG`, `JPEG`, `TIFF` or `COPY`; `blue_pencil=True` burns in the Animation Player's Blue Pencil layers (COPY then becomes PNG); without a path a dialog asks. Returns the number of frames saved. `bluepencil.has_drawings(camera, space)`; `bluepencil.paint_layers(..., always=True)` draws even when Show drawings is off.
Since Qt Shell 0.70.0 the Blue Pencil panel lists one window at a time: `bluepencil.panel_space()` / `bluepencil.set_panel_space("RENDER")` (signal `bluepencil.signals.space(str)`); `bluepencil.new_space_layer(space=None)` creates a layer for a window (default: the panel's tab) with `bluepencil.space_camera(space)` – the 3D view's camera or View, the Render View's render camera, or the scene camera.

## Timeline from a script

`qt_shell.api.timeline()` (API 1.6) returns the Timeline of the Qt Shell window (None when Qt Shell is closed):

```python
import qt_shell
tl = qt_shell.api.timeline()
tl.set_view_range(0, 120)          # visible frames (zoom / pan); tl.view_range()
tl.zoom(0.5); tl.frame_all()       # < 1 zooms in; Frame All = the scene (or preview) range
tl.play(); tl.play(reverse=True); tl.stop(); tl.step(1)
tl.set_loop_mode("OSCILLATE")      # LOOP, ONCE, OSCILLATE (Maya)
tl.set_preview_range(True, 10, 50); tl.set_preview_range(False)
tl.set_fps(25); tl.set_fps(30, 1.001)   # 29.97 fps
tl.set_show_seconds(True)
tl.select_keys([10, 20]); tl.move_selected_keys(5); tl.selected_keys()
tl.add_marker("Contact", 24)       # bpy.context.scene.timeline_markers
```

## Toolbar tools from a script

`qt_shell.api.set_tool(tool, variant=None)` (API 1.5) activates a tool of the 3D viewport's toolbar (shared by all
views); `active_tool()` returns `(tool, variant)`; `qt_shell.api.TOOLS` lists the tools and their variants:

```python
import qt_shell
qs = qt_shell.api
qs.set_tool("SELECT", "LASSO")      # TWEAK, BOX, CIRCLE, LASSO
qs.set_tool("SCALE", "CAGE")
qs.set_tool("ANNOTATE", "POLYGON")  # FREEHAND, LINE, POLYGON, ERASER
qs.set_tool("MEASURE")
qs.set_tool("ADD", "UV_SPHERE")     # CUBE, CONE, CYLINDER, UV_SPHERE, ICO_SPHERE (Object Mode)
qs.set_tool("BLUE_PENCIL", "BRUSH") # PENCIL, BRUSH, ERASER, TEXT, LINE, ARROW, ELLIPSE, RECT, TRANSFORM
qs.active_tool()                    # ('BLUE_PENCIL', 'BRUSH')
```

Blue Pencil drawings (0.44) live in `qt_shell.bluepencil`: `data()` (layers → frames → strokes, JSON in
`scene["qtshell_bluepencil"]`), `new_layer(name, camera)`, `insert_frame()`, `duplicate_frame()`, `delete_frame()`,
`copy_frame()`, `paste_frame()`, `step(1 | -1)`, `retime("ABS", 2)` / `retime("REL", -1)`; after editing `data()`
yourself call `commit("message")` (saves to the scene, one undo step).

Burn-in and Viewport Render (0.47): `qt_shell.burnin.set_enabled(True)`, `burnin.burn_animation()` (rendered frames → folder `overlay`), `burnin.viewport_render()` (QImage), `burnin.playblast()` (folder `playblast`); the Animation Player's `set_source("RENDER" | "OVERLAY" | "PLAYBLAST")`.

3D view annotations are Blender data: `bpy.context.scene.annotation` (layers → frames → strokes → points `co`),
rulers of the Measure tool are the strokes of its layer `RulerData3D`. `qt_shell.annotate.add_stroke(coords)`
adds a stroke to the active note layer.

## Outliner from a script

`qt_shell.api.outliner()` (API 1.3) returns the Outliner of the Qt Shell window (None when Qt Shell is closed).
These are also the commands the Outliner's Python tooltips show:

```python
import qt_shell, bpy
ol = qt_shell.api.outliner()
ol.set_mode("BLENDER_FILE")        # VIEW_LAYER, BLENDER_FILE, ORPHAN
ol.search("*foot*")                # wildcards * and ?; "" clears the search
ol.set_option("sort_alpha", False) # filter / display options, keys in qt_shell.outliner.DEFAULTS
ol.show_column("select", True)     # exclude, select, hide, viewport, render, holdout, indirect
ol.show_selected(); ol.show_hierarchy(); ol.one_level(True); ol.expand_toggle()
ol.new_collection()
ol.move_to(bpy.data.collections["Props"])   # selected objects / collections
ol.parent_to_active(); ol.clear_parent()     # keep the world transform
ol.hide_selected(); ol.unhide_all()
ol.isolate(("OBJECT", "Cube"))     # like Ctrl+click on the eye
ol.collection_visibility(bpy.data.collections["Props"], hide=True, inside=True)
ol.duplicate_collection(bpy.data.collections["Props"]); ol.instance_collection(bpy.data.collections["Props"])
ol.delete(hierarchy=False)
```

Blender's own `bpy.ops.outliner.*` operators need a Blender Outliner area and fail from a script in Qt Shell.

## Graph editor from a script

`qt_shell.api.graph_editor()` returns the Graph editor of the Qt Shell window (None when Qt Shell is closed):

```python
import qt_shell
ge = qt_shell.api.graph_editor()
ge.set_snap(True)               # snap key times to whole frames (the ⌗ Snap button)
ge.set_tangents("LINEAR")       # AUTO, AUTO_CLAMPED (Spline), LINEAR, FLAT, CONSTANT (Stepped)
ge.set_handle_type("FREE")      # FREE = Break tangents, ALIGNED = Unify
ge.set_infinity("REPEAT")       # CONSTANT, LINEAR, REPEAT (Cycle), REPEAT_OFFSET, MIRROR (Oscillate)
ge.insert_keys()                # key the shown curves at the current frame
ge.delete_keys()                # delete the selected keys
ge.frame_all(); ge.frame_selected()
```

Tangents and infinity apply to the selected keys, or to all shown curves when no key is selected.
Blender's own `bpy.ops.graph.*` operators and `bpy.context.space_data.auto_snap` only work inside a Blender
Graph Editor area – from a script in Qt Shell `space_data` is the 3D view.

## Dope Sheet from a script

`qt_shell.api.dope_sheet()` returns the Dope Sheet of the Qt Shell window (None when Qt Shell is closed):

```python
import qt_shell
ds = qt_shell.api.dope_sheet()
ds.set_only_selected(False)     # every animated object (True: the selected objects / bones)
ds.select_column(12)            # every key at frame 12 (Alt+click)
ds.move_keys(4)                 # the selected keys 4 frames later
ds.set_key_type("BREAKDOWN")    # KEYFRAME, BREAKDOWN, MOVING_HOLD, EXTREME, JITTER, GENERATED
ds.copy_keys(); ds.paste_keys() # paste at the current frame
```

Operations work on the selected keys – Blender's own key selection, so the Graph editor shows the same keys selected.

## Set Driven Key from a script

`qt_shell.api.set_driven_key()` opens Maya's Set Driven Key window (Blender drivers underneath):

```python
import qt_shell
sdk = qt_shell.api.set_driven_key()
sdk.load_driver("Ctrl"); sdk.set_driver_attribute("Translate Z")
sdk.load_driven(["Door"]); sdk.set_driven_attributes(["Rotate Z"])
sdk.key()                      # pose 1
# … move Ctrl and pose Door …
sdk.key()                      # pose 2
sdk.set_mode("PREVIEW")        # the drivers work; POSE pauses them so the driven can be posed
```

## UV editor from a script

`qt_shell.api.uv_editor()` (API 1.7) returns the UV editor of the Qt Shell window (None when Qt Shell is closed).
Every button of the UV editor shows its Python line in the tooltip (Shift + middle click copies it).

```python
import qt_shell
uv = qt_shell.api.uv_editor()
uv.set_mode("FACE")                          # VERT, EDGE, FACE, ISLAND (shell)
uv.tool("uv.pack_islands", {"margin": 0.01}) # any bpy.ops.uv operator, run in a UV editor context
uv.mesh_tool("uv.smart_project")             # projections on the selected faces (all when none)
uv.unwrap(); uv.layout_shells()
uv.move_by(0.1, 0); uv.rotate_by(90); uv.flip(True)   # flip(True) = horizontally (U)
uv.align("UMIN"); uv.normalize()
uv.texel_get(); uv.set_texel_density(512)
uv.set_display("checker", True)             # also shown on the mesh in the 3D viewport (0.54.0)
uv.set_image("UV Grid")
uv.canvas.select_all("SELECT"); uv.canvas.frame_selected()
```

The UV editor works on the active mesh in Edit Mode (Tab).

## Operators from a script

`qt_shell.api.run_op(idname, invoke=False, **props)` (API 1.8) runs a Blender operator the way Qt Shell's menus
do: in a 3D view context, with Qt Shell's own handling where it has one (e.g. `render.render` opens the
Render View like F12, `transform.translate` starts the interactive move) and an undo step. Shelf buttons can
also call `bpy.ops` directly – their code runs in a 3D view context.

```python
import qt_shell
qt_shell.api.run_op("mesh.primitive_cube_add", size=2)
qt_shell.api.run_op("render.render", animation=True)
```

Shelf button icons: an emoji / symbol, an image file, or `bl:NAME` for any Blender icon (`bl:MESH_CUBE`).

## Updates from a script

`qt_shell.api.check_for_updates()` (API 1.12, Qt Shell 0.72.0) opens Help → Check for Qt Shell Updates… (returns the
dialog; since 0.73.0 `dlg.select_version("0.65.0")` picks a release in its Version list, `dlg.selected()` returns it,
`dlg.install()` installs the picked one). `qt_shell.api.latest_release()` reads the newest published release from GitHub (blocking; raises when
Blender's online access is off): `{"version": (0, 72, 0), "tag", "name", "notes", "url", "zip", "date"}` or None.
The startup check is QSettings `updates/auto` ("true" / "false", default off) – at most once a day
(`updates/last_check`).

## Shelf files

Shelves can be saved to and loaded from `.json` files (the button next to the shelf's **+**), also from Python:

```python
from qt_shell import shelf
shelf.export_shelves(r"C:/shelves/modeling.json", ["Modeling"])   # None = all shelves
shelf.import_shelves(r"C:/shelves/modeling.json")                 # added as new tabs of the open Shelf
shelf.shelf_folder()                                              # default folder: config/qt_shell/shelves
```

## Video Sequencer from a script

`qt_shell.api.video_sequencer()` (API 1.13) returns the Video Sequencer dock (None when Qt Shell is closed). It edits
Blender's own strips (`scene.sequence_editor`), so plain bpy works alongside it; each method makes one undo step.

```python
import bpy, qt_shell
vs = qt_shell.api.video_sequencer()
vs.add_files(["C:/clips/a.mp4", "C:/music/song.wav"], frame=1)   # movies (+ their sound), sounds, images
vs.add_camera_shot(bpy.data.objects["Camera.001"])  # Maya-style shot after the last one (preview / scene range)
vs.add_camera_shot(cam, 1, 48)                       # … of scene frames 1–48
vs.add_scene(bpy.data.scenes["Intro"]); vs.add_text(); vs.add_color(); vs.add_adjustment()
vs.select([s1, s2]); vs.add_transition("CROSS")      # CROSS, GAMMA_CROSS, WIPE between two strips
vs.cut(48)                         # split the selected strips (none selected: all) at frame 48
vs.delete(ripple=True)             # delete the selection and close the gap on its channel
vs.duplicate(); vs.move_strips(vs.selected(), 10, 1); vs.trim(strip, "r", 120)
vs.make_meta(); vs.enter_meta(meta); vs.exit_meta(); vs.separate_meta()
vs.set_flag("mute", True); vs.range_to_strips(); vs.play_sound()

# Export (API 1.14) – rendered by Blender like Render Animation; the scene's output settings are put back
vs.export_video()                                    # the Export dialog
vs.export_video("C:/out/edit.mp4", "MP4_H264")       # the scene range, High quality, 100 %, with sound
vs.export_video("C:/out/web.webm", "WEBM_VP9", start=1, end=240, quality="MEDIUM", scale=50, audio=False)
vs.export_video("C:/out/frames/shot.png", "SEQ_PNG") # shot_0001.png …
vs.export_video("C:/out/mix.wav", "AUDIO_WAV")       # the sound alone
vs.last_export                                       # {"path", "format", "start", "end", "state", "files"}
qt_shell.seq_export.formats()                        # ids this Blender can write:
# MP4_H264 MP4_H265 MP4_AV1 MOV_H264 MOV_PRORES MKV_H264 MKV_FFV1 WEBM_VP9 AVI_H264 OGG_THEORA
# SEQ_PNG SEQ_JPEG SEQ_TIFF SEQ_EXR SEQ_WEBP   AUDIO_WAV AUDIO_MP3 AUDIO_FLAC AUDIO_OGG
# quality: "LOSSLESS" / "HIGH" / "MEDIUM" / "LOW";  scale: per cent of the scene resolution
```

## Image editor from a script

`qt_shell.api.image_editor()` (API 1.9) returns the Image editor dock (None when Qt Shell is closed). With the
source **COMPOSITOR** it shows the compositor's Viewer node and follows every change of the compositor nodes
(the compositor works on the last render).

```python
import qt_shell
ie = qt_shell.api.image_editor()
ie.set_source("COMPOSITOR")           # COMPOSITOR (result), VIEWER, RENDER, ANIMATION or an image name
ie.set_live(True)                     # re-read the Viewer whenever the compositor ran (False = freeze the picture)
ie.refresh()                          # Reload: the compositor's current result
ie.set_auto_reload(True)              # Auto: an image shown follows Texture Paint live (default on)
ie.reload(); ie.fit(); ie.zoom(1)     # 1 = 1:1
ie.set_channel("ALPHA")               # COLOR_ALPHA, COLOR, ALPHA, RED, GREEN, BLUE
ie.export_image("C:/renders/comp.exr")              # .png .jpg .exr .tif .webp .bmp
ie.set_source("ANIMATION"); ie.set_frame(12); ie.play(); ie.pause()
ie.set_cache_range(10, 40)            # From / To (None, None = the scene range)
ie.render_raw()                       # frames without compositing → Live composites the animation (cached)
ie.use_frames(r"C:/frames")           # frames rendered before (any image sequence); None = this file's own
ie.export_animation("C:/renders/anim.mp4", "MP4", 1, 120)   # MP4, PNG, JPEG, TIFF, COPY

from qt_shell import image_editor
image_editor.ensure_compositor()      # compositor nodes (Render Layers → Group Output) + a Viewer node
```

<!-- BEGIN COMMAND REFERENCE (generated by tools/make_api_reference.py) -->

## 15. Command reference

Every command of the API on its own, like Maya's command documentation: synopsis, return value, description, parameters and an example you can paste into the **Console** or the **Text editor**. The same text appears in the Text editor's **Quick Help** (F1 on a name). The examples use `C:/out/…` and `C:/clips/…` for files – change the paths to yours. Every example marked ✔ is run by an automatic test in Blender 5.2.

[Window and status bar](#15-window-and-status-bar) · [Docks (panels)](#15-docks-panels) · [Menu items and shortcuts](#15-menu-items-and-shortcuts) · [3D views](#15-3d-views) · [Viewport layout](#15-viewport-layout) · [Overlays](#15-overlays) · [Events](#15-events) · [Ownership and cleanup](#15-ownership-and-cleanup) · [Toolbar tools and operators](#15-toolbar-tools-and-operators) · [Scripts (qt_shell.scripts)](#15-scripts-qt_shellscripts) · [Shelf files (qt_shell.shelf)](#15-shelf-files-qt_shellshelf) · [Timeline](#15-timeline) · [Outliner](#15-outliner) · [Graph editor](#15-graph-editor) · [Dope Sheet](#15-dope-sheet) · [Set Driven Key](#15-set-driven-key) · [Drivers](#15-drivers) · [Nonlinear Animation](#15-nonlinear-animation) · [Track Editor (motion tracking)](#15-track-editor-motion-tracking) · [UV editor](#15-uv-editor) · [Render View](#15-render-view) · [Animation Player](#15-animation-player) · [Image editor](#15-image-editor) · [Video Sequencer](#15-video-sequencer) · [Spreadsheet](#15-spreadsheet) · [Blue Pencil, burn-in and annotations](#15-blue-pencil-burn-in-and-annotations) · [Updates](#15-updates) · [Awesome Blender (Help menu)](#15-awesome-blender-help-menu)

### 15 Window and status bar

| Command | Description |
|---|---|
| [`is_running`](#is_running) | True when the Qt Shell window exists. |
| [`main_window`](#main_window) | The Qt main window – use it as the parent of your own dialogs. |
| [`MainWindow.restart_blender`](#mainwindowrestart_blender) | Quits Blender and starts it again with the current file (when it is saved). |
| [`status`](#status) | Shows a message in the status bar. |
| [`status_history`](#status_history) | The status bar messages of this Blender session, newest last (at most 200). |

#### is_running

**Synopsis:** `qt_shell.api.is_running()`  
**Returns:** bool

True when the Qt Shell window exists. Use it before calling functions that need the window.

**Example** (✔ tested)

```python
import qt_shell.api as qs

if qs.is_running():
    qs.status("Qt Shell is open")
```

#### main_window

**Synopsis:** `qt_shell.api.main_window()`  
**Returns:** QMainWindow or None

The Qt main window – use it as the parent of your own dialogs. Its attributes are not part of the stable API.

**Example** (✔ tested)

```python
import qt_shell.api as qs
from PySide6 import QtWidgets

box = QtWidgets.QMessageBox(qs.main_window())
box.setWindowTitle("My tool")
box.setText("Done")
box.show()                      # box.exec() waits for the user instead
box.close()
```

#### MainWindow.restart_blender

**Synopsis:** `MainWindow.restart_blender(confirm=True)`  
**Returns:** None

Quits Blender and starts it again with the current file (when it is saved). With confirm=True it asks Save / Discard / Cancel when the file has unsaved changes.

| Parameter | Type | Description |
|---|---|---|
| `confirm` | bool | Ask about unsaved changes first. |

**Example** (not run by the test – restarts Blender)

```python
import qt_shell.api as qs

qs.main_window().restart_blender()            # File → Restart Blender
```

#### status

**Synopsis:** `qt_shell.api.status(text, timeout_ms=4000)`  
**Returns:** None

Shows a message in the status bar. Every message is also written to the Console and kept in the status history.

| Parameter | Type | Description |
|---|---|---|
| `text` | str | The message (converted with str()). |
| `timeout_ms` | int | How long it stays, in milliseconds; 0 = until the next message. |

**Example** (✔ tested)

```python
import qt_shell.api as qs

qs.status("Export finished")                 # 4 seconds
qs.status("Rendering… please wait", 0)       # stays until the next message
```

#### status_history

**Synopsis:** `qt_shell.api.status_history()`  
**Returns:** list of (time, text)

The status bar messages of this Blender session, newest last (at most 200). In the UI: click the status bar.

**Example** (✔ tested)

```python
import qt_shell.api as qs

qs.status("Hello")
for stamp, text in qs.status_history()[-5:]:
    print(stamp, text)                         # 19:25:59 Hello
```

### 15 Docks (panels)

| Command | Description |
|---|---|
| [`add_dock`](#add_dock) | Adds a dockable panel; it also appears in the Window menu. |
| [`remove_dock`](#remove_dock) | Removes a dock added with add_dock(). |

#### add_dock

**Synopsis:** `qt_shell.api.add_dock(dock_id, title, factory, area="right", visible=True)`  
**Returns:** str – the dock id

Adds a dockable panel; it also appears in the Window menu. The factory runs every time the Qt window is built and must create a new widget each time. Calling it again with the same id replaces the dock.

| Parameter | Type | Description |
|---|---|---|
| `dock_id` | str | Unique id. |
| `title` | str | Title of the dock. |
| `factory` | fn() -> QWidget | Creates the dock's widget. |
| `area` | str | "left", "right", "bottom" or "top" – where it appears the first time. |
| `visible` | bool | Shown the first time (later the saved state wins). |

**Example** (✔ tested)

```python
import qt_shell.api as qs

def make_panel():
    from PySide6 import QtWidgets
    w = QtWidgets.QWidget()
    lay = QtWidgets.QVBoxLayout(w)
    for name in ("TOP", "FRONT", "RIGHT"):
        b = QtWidgets.QPushButton(name.title(), w)      # give every widget its parent
        b.clicked.connect(lambda _=False, n=name: qs.set_view(n))
        lay.addWidget(b)
    lay.addStretch(1)
    return w

qs.add_dock("my_views", "My Views", make_panel, area="left")
qs.remove_dock("my_views")
```

#### remove_dock

**Synopsis:** `qt_shell.api.remove_dock(dock_id)`  
**Returns:** None

Removes a dock added with add_dock().

| Parameter | Type | Description |
|---|---|---|
| `dock_id` | str | The id given to add_dock(). |

**Example** (✔ tested)

```python
import qt_shell.api as qs
from PySide6 import QtWidgets

qs.add_dock("notes", "Notes", lambda: QtWidgets.QTextEdit(), area="right")
qs.remove_dock("notes")
```

### 15 Menu items and shortcuts

| Command | Description |
|---|---|
| [`add_menu_action`](#add_menu_action) | Adds an item to a menu of the menu bar (after a separator at its end). |
| [`run_menu`](#run_menu) | Chooses an item of the Qt window's menu bar by its path, like a click (menus that fill themselves when they open are filled first). |
| [`menu_path`](#menu_path) | The run_menu() path of a menu item – None when the menu is not part of the menu bar (a right-click menu …). |
| [`remove_menu_action`](#remove_menu_action) | Removes a menu item (and its shortcut) added with add_menu_action(). |

#### add_menu_action

**Synopsis:** `qt_shell.api.add_menu_action(menu, text, callback, shortcut=None, tooltip=None, action_id=None)`  
**Returns:** str – the action id

Adds an item to a menu of the menu bar (after a separator at its end). A menu that does not exist yet is created before Help. Calling it again with the same id replaces the item.

| Parameter | Type | Description |
|---|---|---|
| `menu` | str | Title of a top-level menu: File, Edit, Add, Object, Select, View, Render, Window, Help or a new one. |
| `text` | str | Text of the item. |
| `callback` | fn() | Runs in Blender's context. |
| `shortcut` | str | Optional key, e.g. "Ctrl+Alt+H" – active in the whole window. |
| `tooltip` | str | Optional tooltip / status tip. |
| `action_id` | str | Optional id; default "<menu>/<text>". |

**Example** (✔ tested)

```python
import qt_shell.api as qs

qs.add_menu_action("Tools", "Frame Selected", qs.frame_selected,
                   shortcut="Ctrl+Alt+F", tooltip="Fit the selection into the view", action_id="my_frame")
qs.remove_menu_action("my_frame")
```

#### run_menu

**Synopsis:** `qt_shell.api.run_menu(*path)`  
**Returns:** bool – True when the item was found

Chooses an item of the Qt window's menu bar by its path, like a click (menus that fill themselves when they open are filled first). The Python tooltips of the menu bar items show this call.

| Parameter | Type | Description |
|---|---|---|
| `*path` | str | Menu titles and the item text, e.g. "Window", "Outliner" (no & and no shortcut). |

**Example** (✔ tested)

```python
import qt_shell.api as qs

qs.run_menu("Window", "Outliner")              # show / hide the Outliner
qs.run_menu("Window", "Outliner")              # … and back
print(qs.run_menu("Window", "No such item"))   # False
```

#### menu_path

**Synopsis:** `qt_shell.api.menu_path(menu, action)`  
**Returns:** tuple of str or None

The run_menu() path of a menu item – None when the menu is not part of the menu bar (a right-click menu …).

| Parameter | Type | Description |
|---|---|---|
| `menu` | QMenu | The menu that holds the item. |
| `action` | QAction | The item. |

**Example** (✔ tested)

```python
import qt_shell.api as qs

bar = qs.main_window().menuBar()
win = next(a.menu() for a in bar.actions() if a.text().replace("&", "") == "Window")
win.aboutToShow.emit()
item = next(a for a in win.actions() if a.text().replace("&", "") == "Outliner")
print(qs.menu_path(win, item))                 # ('Window', 'Outliner')
```

#### remove_menu_action

**Synopsis:** `qt_shell.api.remove_menu_action(action_id)`  
**Returns:** None

Removes a menu item (and its shortcut) added with add_menu_action().

| Parameter | Type | Description |
|---|---|---|
| `action_id` | str | The returned id. |

**Example** (✔ tested)

```python
import qt_shell.api as qs

aid = qs.add_menu_action("Tools", "Say Hello", lambda: qs.status("Hello"))
qs.remove_menu_action(aid)                    # aid == "Tools/Say Hello"
```

### 15 3D views

| Command | Description |
|---|---|
| [`get_view`](#get_view) | The active 3D view: target (x, y, z), distance, yaw and pitch (radians), ortho, camera_view and name. |
| [`set_view`](#set_view) | Changes the active 3D view: a preset, or the orbit view directly (this leaves the camera view). |
| [`frame_all`](#frame_all) | Fits all visible objects into the active view (Home). |
| [`frame_selected`](#frame_selected) | Fits the selected objects into the active view (Numpad . |
| [`redraw`](#redraw) | Redraws all 3D views (scene and overlays). |
| [`viewport_enabled`](#viewport_enabled) | False when the whole 3D Viewport is turned off (View → 3D Viewport On, the 3D header's ⏻ button). |
| [`set_viewport_enabled`](#set_viewport_enabled) | Turns the whole 3D Viewport on / off. |
| [`viewport`](#viewport) | The active 3D view widget. |
| [`viewport_size`](#viewport_size) | Size of the active view in Qt (logical) pixels. |
| [`view_matrix`](#view_matrix) | The 4×4 view matrix of the active view. |
| [`projection_matrix`](#projection_matrix) | The 4×4 projection matrix of the active view for its current size. |
| [`project`](#project) | World coordinates → pixel position in the active view widget ((0, 0) = top-left); None when the point is behind the view. |
| [`view3d_space`](#view3d_space) | The 3D view space the active Qt Shell view draws with – shading, overlays, gizmos, clipping. |

#### get_view

**Synopsis:** `qt_shell.api.get_view()`  
**Returns:** dict or None

The active 3D view: target (x, y, z), distance, yaw and pitch (radians), ortho, camera_view and name. None when Qt Shell is not running.

**Example** (✔ tested)

```python
import math
import qt_shell.api as qs

v = qs.get_view()
print(v["name"], round(math.degrees(v["yaw"])), v["distance"])
```

#### set_view

**Synopsis:** `qt_shell.api.set_view(preset=None, target=None, distance=None, yaw=None, pitch=None, ortho=None)`  
**Returns:** bool – False when Qt Shell is not running

Changes the active 3D view: a preset, or the orbit view directly (this leaves the camera view).

| Parameter | Type | Description |
|---|---|---|
| `preset` | str | "FRONT", "BACK", "LEFT", "RIGHT", "TOP", "BOTTOM" or "CAMERA" (toggles the camera view). |
| `target` | (x, y, z) | The point the view orbits around. |
| `distance` | float | Distance from the target. |
| `yaw` | float | Rotation around Z, radians. |
| `pitch` | float | Tilt, radians: 0 = from above, π/2 = horizontal. |
| `ortho` | bool | Orthographic (True) or perspective (False). |

**Example** (✔ tested)

```python
import math
import qt_shell.api as qs

qs.set_view("TOP")
qs.set_view(target=(0, 0, 1), distance=12, yaw=math.radians(45), pitch=math.radians(60), ortho=False)
v = qs.get_view()
qs.set_view(yaw=v["yaw"] + math.radians(15))          # orbit 15°
```

#### frame_all

**Synopsis:** `qt_shell.api.frame_all()`  
**Returns:** None

Fits all visible objects into the active view (Home).

**Example** (✔ tested)

```python
import qt_shell.api as qs

qs.frame_all()
```

#### frame_selected

**Synopsis:** `qt_shell.api.frame_selected()`  
**Returns:** None

Fits the selected objects into the active view (Numpad . / Maya F).

**Example** (✔ tested)

```python
import bpy
import qt_shell.api as qs

bpy.ops.mesh.primitive_monkey_add(location=(4, 0, 0))   # the new object is selected
qs.frame_selected()
```

#### redraw

**Synopsis:** `qt_shell.api.redraw()`  
**Returns:** None

Redraws all 3D views (scene and overlays). Call it after changing what an overlay draws.

**Example** (✔ tested)

```python
import qt_shell.api as qs

qs.redraw()
```

#### viewport_enabled

**Synopsis:** `qt_shell.api.viewport_enabled()`  
**Returns:** bool

False when the whole 3D Viewport is turned off (View → 3D Viewport On, the 3D header's ⏻ button).

**Example** (✔ tested)

```python
import qt_shell
print(qt_shell.api.viewport_enabled())
```

#### set_viewport_enabled

**Synopsis:** `qt_shell.api.set_viewport_enabled(on=True)`  
**Returns:** bool

Turns the whole 3D Viewport on / off. Off: nothing is drawn into it – no GPU work, no background caching, no embedded Blender viewport; the rest of Qt Shell keeps running. Kept for the next start.

| Parameter | Type | Description |
|---|---|---|
| `on` | bool | True = on, False = off. |

**Example** (✔ tested)

```python
import qt_shell
was = qt_shell.api.viewport_enabled()
qt_shell.api.set_viewport_enabled(False)
print(qt_shell.api.viewport_enabled())
qt_shell.api.set_viewport_enabled(was)
```

#### viewport

**Synopsis:** `qt_shell.api.viewport()`  
**Returns:** QWidget or None

The active 3D view widget. Prefer the view functions – its attributes are not stable API.

**Example** (✔ tested)

```python
import qt_shell.api as qs

vp = qs.viewport()
print(vp.width(), vp.height())
```

#### viewport_size

**Synopsis:** `qt_shell.api.viewport_size()`  
**Returns:** (width, height) or None

Size of the active view in Qt (logical) pixels.

**Example** (✔ tested)

```python
import qt_shell.api as qs

w, h = qs.viewport_size()
qs.status(f"The view is {w} × {h} px")
```

#### view_matrix

**Synopsis:** `qt_shell.api.view_matrix()`  
**Returns:** mathutils.Matrix or None

The 4×4 view matrix of the active view.

**Example** (✔ tested)

```python
import qt_shell.api as qs

m = qs.view_matrix()
print(m.inverted().translation)                 # where the view's eye is
```

#### projection_matrix

**Synopsis:** `qt_shell.api.projection_matrix()`  
**Returns:** mathutils.Matrix or None

The 4×4 projection matrix of the active view for its current size.

**Example** (✔ tested)

```python
import qt_shell.api as qs

full = qs.projection_matrix() @ qs.view_matrix()    # world → clip space
print(full)
```

#### project

**Synopsis:** `qt_shell.api.project(co)`  
**Returns:** (x, y) or None

World coordinates → pixel position in the active view widget ((0, 0) = top-left); None when the point is behind the view.

| Parameter | Type | Description |
|---|---|---|
| `co` | Vector / (x, y, z) | A point in world space. |

**Example** (✔ tested)

```python
import bpy
import qt_shell.api as qs

ob = bpy.context.view_layer.objects.active or bpy.context.scene.objects[0]
print(ob.name, qs.project(ob.matrix_world.translation))
```

#### view3d_space

**Synopsis:** `qt_shell.api.view3d_space()`  
**Returns:** bpy.types.SpaceView3D or None

The 3D view space the active Qt Shell view draws with – shading, overlays, gizmos, clipping. It is what bpy.context.space_data is inside a 3D view, but usable from the Console, the Text editor or any script (the Python tooltips of the 3D header use it).

**Example** (✔ tested)

```python
import qt_shell.api as qs

sp = qs.view3d_space()
old = sp.shading.type
sp.shading.type = 'SOLID'                       # 'WIREFRAME', 'SOLID', 'MATERIAL', 'RENDERED'
print(sp.overlay.show_overlays)
sp.shading.type = old
```

### 15 Viewport layout

| Command | Description |
|---|---|
| [`set_viewport_layout`](#set_viewport_layout) | Splits the 3D view. |
| [`viewport_layout`](#viewport_layout) | The current layout: "single", "side", "stacked" or "quad". |
| [`viewports`](#viewports) | All visible 3D view widgets of the current layout. |

#### set_viewport_layout

**Synopsis:** `qt_shell.api.set_viewport_layout(mode)`  
**Returns:** bool – False when Qt Shell is not running

Splits the 3D view. Each view keeps its own camera; "quad" sets and frames Top / Front / Right. Raises ValueError for an unknown mode.

| Parameter | Type | Description |
|---|---|---|
| `mode` | str | "single", "side" (two side by side), "stacked" (one above the other) or "quad" (Top · Perspective / Front · Right). |

**Example** (✔ tested)

```python
import qt_shell.api as qs

qs.set_viewport_layout("quad")
qs.set_viewport_layout("single")
```

#### viewport_layout

**Synopsis:** `qt_shell.api.viewport_layout()`  
**Returns:** str or None

The current layout: "single", "side", "stacked" or "quad".

**Example** (✔ tested)

```python
import qt_shell.api as qs

if qs.viewport_layout() != "single":
    qs.set_viewport_layout("single")
```

#### viewports

**Synopsis:** `qt_shell.api.viewports()`  
**Returns:** list of QWidget

All visible 3D view widgets of the current layout.

**Example** (✔ tested)

```python
import qt_shell.api as qs

qs.set_viewport_layout("side")
print(len(qs.viewports()))                     # 2
qs.set_viewport_layout("single")
```

### 15 Overlays

| Command | Description |
|---|---|
| [`add_overlay`](#add_overlay) | Draws over every 3D view with Qt's QPainter. |
| [`remove_overlay`](#remove_overlay) | Removes an overlay. |

#### add_overlay

**Synopsis:** `qt_shell.api.add_overlay(overlay_id, fn)`  
**Returns:** str – the overlay id

Draws over every 3D view with Qt's QPainter. fn(painter, ctx) runs on every repaint – keep it fast. ctx has width, height, view_matrix, projection_matrix and project(co) → QPointF or None. A failing overlay is removed.

| Parameter | Type | Description |
|---|---|---|
| `overlay_id` | str | Unique id; the same id replaces the overlay. |
| `fn` | fn(painter, ctx) | The drawing function. |

**Example** (✔ tested)

```python
import bpy
import qt_shell.api as qs

def draw_names(painter, ctx):
    from PySide6 import QtCore, QtGui
    painter.setPen(QtGui.QColor("#ffcc33"))
    for ob in bpy.context.visible_objects:
        p = ctx.project(ob.matrix_world.translation)
        if p is not None:
            painter.drawText(p + QtCore.QPointF(8, -8), ob.name)

qs.add_overlay("names", draw_names)
qs.redraw()
qs.remove_overlay("names")
```

#### remove_overlay

**Synopsis:** `qt_shell.api.remove_overlay(overlay_id)`  
**Returns:** None

Removes an overlay.

| Parameter | Type | Description |
|---|---|---|
| `overlay_id` | str | The id given to add_overlay(). |

**Example** (✔ tested)

```python
import qt_shell.api as qs

qs.add_overlay("frame", lambda p, ctx: p.drawRect(4, 4, ctx.width - 8, ctx.height - 8))
qs.remove_overlay("frame")
```

### 15 Events

| Command | Description |
|---|---|
| [`on`](#on) | Calls fn when something happens. |
| [`off`](#off) | Removes an event handler. |

#### on

**Synopsis:** `qt_shell.api.on(event, fn)`  
**Returns:** handle for off()

Calls fn when something happens. Events (qt_shell.api.EVENTS): data, selection, frame(frame), mode(mode), file, undo, render, operator(idname, props, result), playback(playing), window(main_window), script(key, state). Raises ValueError for an unknown name.

| Parameter | Type | Description |
|---|---|---|
| `event` | str | Event name. |
| `fn` | callable | The handler; its arguments depend on the event. |

**Example** (✔ tested)

```python
import qt_shell.api as qs

h = qs.on("frame", lambda f: qs.status(f"Frame {f}", 1000))
qs.off(h)
```

#### off

**Synopsis:** `qt_shell.api.off(handle)`  
**Returns:** None

Removes an event handler.

| Parameter | Type | Description |
|---|---|---|
| `handle` |  | What on() returned. |

**Example** (✔ tested)

```python
import qt_shell.api as qs

h = qs.on("selection", lambda: print("selection changed"))
qs.off(h)
```

### 15 Ownership and cleanup

| Command | Description |
|---|---|
| [`owner`](#owner) | Everything registered inside `with owner(name):` belongs to that owner and can be removed with cleanup(name) – the easiest clean-up for an add-on's unregister(). |
| [`current_owner`](#current_owner) | The owner of what is registered right now (inside `with owner():` or a script run by Qt Shell). |
| [`owned`](#owned) | What an owner registered: [("dock", "my_panel"), ("action", "Tools/Hello"), ("overlay", …), ("event", "h3")]. |
| [`cleanup`](#cleanup) | Removes everything an owner registered (docks, menu items, overlays, event handlers). |

#### owner

**Synopsis:** `qt_shell.api.owner(name)`  
**Returns:** context manager

Everything registered inside `with owner(name):` belongs to that owner and can be removed with cleanup(name) – the easiest clean-up for an add-on's unregister(). Scripts run by Qt Shell are owners automatically.

| Parameter | Type | Description |
|---|---|---|
| `name` | str | Owner name, e.g. your add-on's __package__. |

**Example** (✔ tested)

```python
import qt_shell.api as qs

with qs.owner("my_addon"):
    qs.add_menu_action("Tools", "Hello", lambda: qs.status("Hello"))
    qs.on("frame", lambda f: None)
print(qs.owned("my_addon"))
qs.cleanup("my_addon")
```

#### current_owner

**Synopsis:** `qt_shell.api.current_owner()`  
**Returns:** str or None

The owner of what is registered right now (inside `with owner():` or a script run by Qt Shell).

**Example** (✔ tested)

```python
import qt_shell.api as qs

with qs.owner("my_addon"):
    print(qs.current_owner())                  # my_addon
```

#### owned

**Synopsis:** `qt_shell.api.owned(name)`  
**Returns:** list of (kind, id)

What an owner registered: [("dock", "my_panel"), ("action", "Tools/Hello"), ("overlay", …), ("event", "h3")].

| Parameter | Type | Description |
|---|---|---|
| `name` | str | Owner name. |

**Example** (✔ tested)

```python
import qt_shell.api as qs

with qs.owner("demo"):
    qs.add_overlay("demo_dot", lambda p, ctx: p.drawEllipse(10, 10, 6, 6))
print(qs.owned("demo"))                        # [('overlay', 'demo_dot')]
qs.cleanup("demo")
```

#### cleanup

**Synopsis:** `qt_shell.api.cleanup(name)`  
**Returns:** int – number of removed items

Removes everything an owner registered (docks, menu items, overlays, event handlers).

| Parameter | Type | Description |
|---|---|---|
| `name` | str | Owner name. |

**Example** (✔ tested)

```python
import qt_shell.api as qs

with qs.owner("demo"):
    qs.add_menu_action("Tools", "Demo", lambda: None)
print(qs.cleanup("demo"))                      # 1
```

### 15 Toolbar tools and operators

| Command | Description |
|---|---|
| [`set_tool`](#set_tool) | Activates a tool of the 3D viewport's toolbar (shared by all views). |
| [`active_tool`](#active_tool) | The active toolbar tool, e.g. |
| [`run_op`](#run_op) | Runs a Blender operator the way Qt Shell's menus do: in a 3D view context, with Qt Shell's own handling where it has one (render.render opens the Render View like F12, transform.translate starts the interactive move) and an undo step. |

#### set_tool

**Synopsis:** `qt_shell.api.set_tool(tool, variant=None)`  
**Returns:** bool

Activates a tool of the 3D viewport's toolbar (shared by all views). qt_shell.api.TOOLS lists the tools and their variants. Raises ValueError for an unknown tool or variant.

| Parameter | Type | Description |
|---|---|---|
| `tool` | str | SELECT, CURSOR, MOVE, ROTATE, SCALE, TRANSFORM, ANNOTATE, MEASURE, ADD, BLUE_PENCIL or the Edit Mesh tools EXTRUDE, INSET, BEVEL, LOOP_CUT, KNIFE. |
| `variant` | str | SELECT: TWEAK BOX CIRCLE LASSO · SCALE: SCALE CAGE · ANNOTATE: FREEHAND LINE POLYGON ERASER · ADD: CUBE CONE CYLINDER UV_SPHERE ICO_SPHERE · BLUE_PENCIL: PENCIL BRUSH ERASER TEXT LINE ARROW ELLIPSE RECT TRANSFORM · LOOP_CUT: LOOP_CUT OFFSET · KNIFE: KNIFE BISECT. |

**Example** (✔ tested)

```python
import qt_shell.api as qs

old = qs.active_tool()
qs.set_tool("SELECT", "LASSO")
qs.set_tool("MEASURE")
qs.set_tool(*old)                              # back to what it was
```

#### active_tool

**Synopsis:** `qt_shell.api.active_tool()`  
**Returns:** (tool, variant) or None

The active toolbar tool, e.g. ('SELECT', 'BOX') or ('MEASURE', None).

**Example** (✔ tested)

```python
import qt_shell.api as qs

tool, variant = qs.active_tool()
qs.status(f"Tool: {tool} {variant or ''}")
```

#### run_op

**Synopsis:** `qt_shell.api.run_op(idname, invoke=False, **props)`  
**Returns:** set – the operator's result

Runs a Blender operator the way Qt Shell's menus do: in a 3D view context, with Qt Shell's own handling where it has one (render.render opens the Render View like F12, transform.translate starts the interactive move) and an undo step.

| Parameter | Type | Description |
|---|---|---|
| `idname` | str | Operator id, e.g. "mesh.primitive_cube_add". |
| `invoke` | bool | Run it like a click (INVOKE_DEFAULT) instead of with the given values. |
| `**props` |  | Operator properties. |

**Example** (✔ tested)

```python
import qt_shell.api as qs

qs.run_op("mesh.primitive_cube_add", size=2, location=(0, 3, 0))
qs.run_op("object.shade_smooth")
```

### 15 Scripts (qt_shell.scripts)

| Command | Description |
|---|---|
| [`key_for_text`](#key_for_text) | The script key of a bpy.types.Text: "text:<name>" (saved in the .blend) or "file:<path>". |
| [`run`](#run) | Runs a script (unloads it first when it is loaded – a reload). |
| [`unload`](#unload) | Calls the script's unregister() (when it has one) and removes what it registered and is still there. |
| [`unload_all`](#unload_all) | Unloads every loaded script. |
| [`is_loaded`](#is_loaded) | True when the script ran in this session, registered something and was not unloaded. |
| [`info`](#info) | {"status": "loaded" | "ran" | "error", "items", "error_line", "time", "has_unregister"}; None for a script that has not run. |
| [`items`](#items) | Human-readable list of what a script registered. |
| [`all_keys`](#all_keys) | Keys of all known scripts: texts of the .blend, files in the script list and scripts that ran. |
| [`location`](#location) | Where a script lives: its file path, or "in the .blend" for a text without a file. |
| [`add_file`](#add_file) | Adds a .py file to the script list (config/qt_shell/scripts.json). |
| [`remove_file`](#remove_file) | Removes a file from the script list (the file itself is kept) and unloads it. |
| [`set_autoload`](#set_autoload) | Turns auto-load on / off: a file in the script list runs on every start of Qt Shell (once per session); a text gets the property qtshell_autoload and runs when its .blend is opened (needs Auto Run Python Scripts). |
| [`autoload`](#autoload) | True when auto-load is on for the script. |
| [`managed_files`](#managed_files) | The .py files in the script list (config/qt_shell/scripts.json). |

#### key_for_text

**Synopsis:** `qt_shell.scripts.key_for_text(t)`  
**Returns:** str

The script key of a bpy.types.Text: "text:<name>" (saved in the .blend) or "file:<path>".

| Parameter | Type | Description |
|---|---|---|
| `t` | bpy.types.Text | A text. |

**Example** (✔ tested)

```python
import bpy
import qt_shell.scripts as s

t = bpy.data.texts.new("hello.py")
print(s.key_for_text(t))                       # text:hello.py
bpy.data.texts.remove(t)
```

#### run

**Synopsis:** `qt_shell.scripts.run(key)`  
**Returns:** result with .ok, .output, .error_line, .removed

Runs a script (unloads it first when it is loaded – a reload). What it registers is recorded for unload().

| Parameter | Type | Description |
|---|---|---|
| `key` | str | Script key. |

**Example** (✔ tested)

```python
import bpy
import qt_shell.scripts as s

t = bpy.data.texts.new("hello.py")
t.write('import qt_shell.api as qs\nqs.add_menu_action("Tools", "Hello", lambda: qs.status("Hi"))\n')
r = s.run(s.key_for_text(t))
print(r.ok, s.items(s.key_for_text(t)))
s.unload(s.key_for_text(t))
bpy.data.texts.remove(t)
```

#### unload

**Synopsis:** `qt_shell.scripts.unload(key)`  
**Returns:** result (.removed = number of removed items)

Calls the script's unregister() (when it has one) and removes what it registered and is still there.

| Parameter | Type | Description |
|---|---|---|
| `key` | str | Script key. |

**Example** (✔ tested)

```python
import bpy
import qt_shell.scripts as s

t = bpy.data.texts.new("overlay.py")
t.write('import qt_shell.api as qs\nqs.add_overlay("dot", lambda p, c: p.drawEllipse(9, 9, 5, 5))\n')
key = s.key_for_text(t)
s.run(key)
print(s.unload(key).removed)                    # 1
bpy.data.texts.remove(t)
```

#### unload_all

**Synopsis:** `qt_shell.scripts.unload_all()`  
**Returns:** None

Unloads every loaded script.

**Example** (✔ tested)

```python
import qt_shell.scripts as s

s.unload_all()
```

#### is_loaded

**Synopsis:** `qt_shell.scripts.is_loaded(key)`  
**Returns:** bool

True when the script ran in this session, registered something and was not unloaded.

| Parameter | Type | Description |
|---|---|---|
| `key` | str | Script key. |

**Example** (✔ tested)

```python
import bpy
import qt_shell.scripts as s

t = bpy.data.texts.new("demo.py")
t.write('import qt_shell.api as qs\nqs.on("frame", lambda f: None)\n')
key = s.key_for_text(t)
s.run(key)
print(s.is_loaded(key))                         # True
s.unload(key)
bpy.data.texts.remove(t)
```

#### info

**Synopsis:** `qt_shell.scripts.info(key)`  
**Returns:** dict or None

{"status": "loaded" | "ran" | "error", "items", "error_line", "time", "has_unregister"}; None for a script that has not run.

| Parameter | Type | Description |
|---|---|---|
| `key` | str | Script key. |

**Example** (✔ tested)

```python
import bpy
import qt_shell.scripts as s

t = bpy.data.texts.new("calc.py")
t.write("x = 6 * 7\n")
key = s.key_for_text(t)
s.run(key)
print(s.info(key)["status"])                    # ran
bpy.data.texts.remove(t)
```

#### items

**Synopsis:** `qt_shell.scripts.items(key)`  
**Returns:** list of str

Human-readable list of what a script registered.

| Parameter | Type | Description |
|---|---|---|
| `key` | str | Script key. |

**Example** (✔ tested)

```python
import bpy
import qt_shell.scripts as s

t = bpy.data.texts.new("menu.py")
t.write('import qt_shell.api as qs\nqs.add_menu_action("Tools", "Ping", lambda: None)\n')
key = s.key_for_text(t)
s.run(key)
print(s.items(key))
s.unload(key)
bpy.data.texts.remove(t)
```

#### all_keys

**Synopsis:** `qt_shell.scripts.all_keys()`  
**Returns:** list of str

Keys of all known scripts: texts of the .blend, files in the script list and scripts that ran.

**Example** (✔ tested)

```python
import qt_shell.scripts as s

for key in s.all_keys():
    info = s.info(key)
    if info:
        print(f'{info["status"]:8} {s.location(key)}')
```

#### location

**Synopsis:** `qt_shell.scripts.location(key)`  
**Returns:** str

Where a script lives: its file path, or "in the .blend" for a text without a file.

| Parameter | Type | Description |
|---|---|---|
| `key` | str | Script key. |

**Example** (✔ tested)

```python
import bpy
import qt_shell.scripts as s

t = bpy.data.texts.new("where.py")
print(s.location(s.key_for_text(t)))            # in the .blend
bpy.data.texts.remove(t)
```

#### add_file

**Synopsis:** `qt_shell.scripts.add_file(path)`  
**Returns:** str – the script key

Adds a .py file to the script list (config/qt_shell/scripts.json). A file already in the list is not added twice, so add_file() also just turns a path into its key.

| Parameter | Type | Description |
|---|---|---|
| `path` | str | A .py file. |

**Example** (✔ tested)

```python
import os, tempfile
import qt_shell.scripts as s

path = os.path.join(tempfile.gettempdir(), "qt_start.py")
open(path, "w").write('print("Qt Shell started")\n')
key = s.add_file(path)
s.remove_file(key)
```

#### remove_file

**Synopsis:** `qt_shell.scripts.remove_file(key)`  
**Returns:** None

Removes a file from the script list (the file itself is kept) and unloads it.

| Parameter | Type | Description |
|---|---|---|
| `key` | str | Script key. |

**Example** (✔ tested)

```python
import os, tempfile
import qt_shell.scripts as s

path = os.path.join(tempfile.gettempdir(), "old_tool.py")
open(path, "w").write("")
s.remove_file(s.add_file(path))
```

#### set_autoload

**Synopsis:** `qt_shell.scripts.set_autoload(key, on)`  
**Returns:** None

Turns auto-load on / off: a file in the script list runs on every start of Qt Shell (once per session); a text gets the property qtshell_autoload and runs when its .blend is opened (needs Auto Run Python Scripts).

| Parameter | Type | Description |
|---|---|---|
| `key` | str | Script key. |
| `on` | bool | Auto-load on / off. |

**Example** (✔ tested)

```python
import os, tempfile
import qt_shell.scripts as s

path = os.path.join(tempfile.gettempdir(), "qt_start.py")
open(path, "w").write('import qt_shell.api as qs\nqs.status("Welcome")\n')
key = s.add_file(path)
s.set_autoload(key, True)
print(s.autoload(key))                          # True
s.set_autoload(key, False)
s.remove_file(key)
```

#### autoload

**Synopsis:** `qt_shell.scripts.autoload(key)`  
**Returns:** bool

True when auto-load is on for the script.

| Parameter | Type | Description |
|---|---|---|
| `key` | str | Script key. |

**Example** (✔ tested)

```python
import qt_shell.scripts as s

for key, on in s.managed_files():
    print(key, s.autoload(key))
```

#### managed_files

**Synopsis:** `qt_shell.scripts.managed_files()`  
**Returns:** list of (key, autoload)

The .py files in the script list (config/qt_shell/scripts.json).

**Example** (✔ tested)

```python
import qt_shell.scripts as s

print(s.managed_files())
```

### 15 Shelf files (qt_shell.shelf)

| Command | Description |
|---|---|
| [`export_shelves`](#export_shelves) | Writes shelves to a .json file (the save button next to the shelf's +). |
| [`import_shelves`](#import_shelves) | Adds the shelves of a saved file as new tabs (a name that exists gets " (2)" …). |
| [`shelf_folder`](#shelf_folder) | The default folder for shelf files: config/qt_shell/shelves (created when missing). |

#### export_shelves

**Synopsis:** `qt_shell.shelf.export_shelves(path, names=None, data=None)`  
**Returns:** int – shelves saved

Writes shelves to a .json file (the save button next to the shelf's +).

| Parameter | Type | Description |
|---|---|---|
| `path` | str | The .json file. |
| `names` | list of str | Shelf names; None = all. |
| `data` | dict | Shelf data to write instead of the user's shelves (internal use). |

**Example** (✔ tested)

```python
import os, tempfile
from qt_shell import shelf

path = os.path.join(tempfile.gettempdir(), "modeling.json")
print(shelf.export_shelves(path, ["Modeling"]))     # 1
```

#### import_shelves

**Synopsis:** `qt_shell.shelf.import_shelves(path, data=None)`  
**Returns:** list of str – the added names

Adds the shelves of a saved file as new tabs (a name that exists gets " (2)" …).

| Parameter | Type | Description |
|---|---|---|
| `path` | str | A file written by export_shelves(). |
| `data` | dict | Shelf data to add to instead of the user's shelves (internal use). |

**Example** (not run by the test – changes the user's shelves)

```python
from qt_shell import shelf

shelf.import_shelves("C:/shelves/modeling.json")
```

#### shelf_folder

**Synopsis:** `qt_shell.shelf.shelf_folder()`  
**Returns:** str

The default folder for shelf files: config/qt_shell/shelves (created when missing).

**Example** (✔ tested)

```python
import os
from qt_shell import shelf

print(os.listdir(shelf.shelf_folder()))
```

### 15 Timeline

The methods below belong to the object you get with `tl = qt_shell.api.timeline()`.

| Command | Description |
|---|---|
| [`timeline`](#timeline) | The Timeline of the Qt Shell window (None when Qt Shell is not open). |
| [`Timeline.set_view_range`](#timelineset_view_range) | Shows frames first … last in the time bar (zoom / pan). |
| [`Timeline.view_range`](#timelineview_range) | The first and last visible frame of the time bar. |
| [`Timeline.zoom`](#timelinezoom) | Zooms the time bar around its middle: factor < 1 zooms in, > 1 out. |
| [`Timeline.frame_all`](#timelineframe_all) | Shows the whole scene range (or the preview range when it is on). |
| [`Timeline.play`](#timelineplay) | Starts playback (from the playback cache when it is filled). |
| [`Timeline.stop`](#timelinestop) | Stops playback. |
| [`Timeline.toggle_play`](#timelinetoggle_play) | Play / pause like Space; reverse=True plays backwards. |
| [`Timeline.is_playing`](#timelineis_playing) | True while the Timeline plays. |
| [`Timeline.step`](#timelinestep) | Moves the current frame by n frames (respects the preview range and the loop mode). |
| [`Timeline.set_loop_mode`](#timelineset_loop_mode) | What playback does at the end of the range. |
| [`Timeline.set_preview_range`](#timelineset_preview_range) | Preview range on / off (Blender's clock button); start / end also set it. |
| [`Timeline.set_fps`](#timelineset_fps) | The scene frame rate (Output Properties → Frame Rate): fps / base frames per second. |
| [`Timeline.set_show_seconds`](#timelineset_show_seconds) | Shows seconds instead of frames in the time bar. |
| [`Timeline.select_keys`](#timelineselect_keys) | Selects the keys of the selected objects at these frames in the time bar. |
| [`Timeline.selected_keys`](#timelineselected_keys) | Frames of the keys selected in the time bar. |
| [`Timeline.move_selected_keys`](#timelinemove_selected_keys) | Moves the selected keys by delta frames, like dragging them. |
| [`Timeline.add_marker`](#timelineadd_marker) | Adds a marker (scene.timeline_markers) at a frame. |

#### timeline

**Synopsis:** `qt_shell.api.timeline()`  
**Returns:** Timeline or None

The Timeline of the Qt Shell window (None when Qt Shell is not open).

**Example** (✔ tested)

```python
import qt_shell

tl = qt_shell.api.timeline()
print(tl.view_range())
```

#### Timeline.set_view_range

**Synopsis:** `Timeline.set_view_range(first, last)`  
**Returns:** None

Shows frames first … last in the time bar (zoom / pan).

| Parameter | Type | Description |
|---|---|---|
| `first` | float | First visible frame. |
| `last` | float | Last visible frame. |

**Example** (✔ tested)

```python
import qt_shell

tl = qt_shell.api.timeline()
tl.set_view_range(0, 120)
```

#### Timeline.view_range

**Synopsis:** `Timeline.view_range()`  
**Returns:** (first, last)

The first and last visible frame of the time bar.

**Example** (✔ tested)

```python
import qt_shell

tl = qt_shell.api.timeline()
first, last = tl.view_range()
print(first, last)
```

#### Timeline.zoom

**Synopsis:** `Timeline.zoom(factor)`  
**Returns:** None

Zooms the time bar around its middle: factor < 1 zooms in, > 1 out.

| Parameter | Type | Description |
|---|---|---|
| `factor` | float | 0.5 = twice as close. |

**Example** (✔ tested)

```python
import qt_shell

tl = qt_shell.api.timeline()
tl.zoom(0.5)
tl.zoom(2)
```

#### Timeline.frame_all

**Synopsis:** `Timeline.frame_all()`  
**Returns:** None

Shows the whole scene range (or the preview range when it is on).

**Example** (✔ tested)

```python
import qt_shell

tl = qt_shell.api.timeline()
tl.frame_all()
```

#### Timeline.play

**Synopsis:** `Timeline.play(reverse=False)`  
**Returns:** None

Starts playback (from the playback cache when it is filled).

| Parameter | Type | Description |
|---|---|---|
| `reverse` | bool | Play backwards. |

**Example** (✔ tested)

```python
import qt_shell

tl = qt_shell.api.timeline()
tl.play()
tl.stop()
```

#### Timeline.stop

**Synopsis:** `Timeline.stop()`  
**Returns:** None

Stops playback.

**Example** (✔ tested)

```python
import qt_shell

tl = qt_shell.api.timeline()
tl.play(reverse=True)
tl.stop()
```

#### Timeline.toggle_play

**Synopsis:** `Timeline.toggle_play(reverse=False)`  
**Returns:** None

Play / pause like Space; reverse=True plays backwards. The other direction while playing turns around.

| Parameter | Type | Description |
|---|---|---|
| `reverse` | bool | Backwards. |

**Example** (✔ tested)

```python
import qt_shell

tl = qt_shell.api.timeline()
tl.toggle_play()
print(tl.is_playing())     # True
tl.toggle_play()
```

#### Timeline.is_playing

**Synopsis:** `Timeline.is_playing()`  
**Returns:** bool

True while the Timeline plays.

**Example** (✔ tested)

```python
import qt_shell

tl = qt_shell.api.timeline()
if tl.is_playing():
    tl.stop()
```

#### Timeline.step

**Synopsis:** `Timeline.step(n)`  
**Returns:** None

Moves the current frame by n frames (respects the preview range and the loop mode).

| Parameter | Type | Description |
|---|---|---|
| `n` | int | Frames, negative = back. |

**Example** (✔ tested)

```python
import qt_shell

tl = qt_shell.api.timeline()
tl.step(1)
tl.step(-1)
```

#### Timeline.set_loop_mode

**Synopsis:** `Timeline.set_loop_mode(mode)`  
**Returns:** None

What playback does at the end of the range.

| Parameter | Type | Description |
|---|---|---|
| `mode` | str | "LOOP" (continuous), "ONCE" (stop at the end) or "OSCILLATE" (ping-pong, Maya). |

**Example** (✔ tested)

```python
import qt_shell

tl = qt_shell.api.timeline()
tl.set_loop_mode("OSCILLATE")
tl.set_loop_mode("LOOP")
```

#### Timeline.set_preview_range

**Synopsis:** `Timeline.set_preview_range(on, start=None, end=None)`  
**Returns:** None

Preview range on / off (Blender's clock button); start / end also set it.

| Parameter | Type | Description |
|---|---|---|
| `on` | bool | On / off. |
| `start` | int | First frame. |
| `end` | int | Last frame. |

**Example** (✔ tested)

```python
import qt_shell

tl = qt_shell.api.timeline()
tl.set_preview_range(True, 10, 50)
tl.set_preview_range(False)
```

#### Timeline.set_fps

**Synopsis:** `Timeline.set_fps(fps, base=1.0)`  
**Returns:** None

The scene frame rate (Output Properties → Frame Rate): fps / base frames per second.

| Parameter | Type | Description |
|---|---|---|
| `fps` | int | Frames per second. |
| `base` | float | Divisor – 1.001 for NTSC rates. |

**Example** (✔ tested)

```python
import qt_shell

tl = qt_shell.api.timeline()
tl.set_fps(25)
tl.set_fps(30, 1.001)      # 29.97 fps
tl.set_fps(24)
```

#### Timeline.set_show_seconds

**Synopsis:** `Timeline.set_show_seconds(on)`  
**Returns:** None

Shows seconds instead of frames in the time bar.

| Parameter | Type | Description |
|---|---|---|
| `on` | bool | Seconds on / off. |

**Example** (✔ tested)

```python
import qt_shell

tl = qt_shell.api.timeline()
tl.set_show_seconds(True)
tl.set_show_seconds(False)
```

#### Timeline.select_keys

**Synopsis:** `Timeline.select_keys(frames)`  
**Returns:** None

Selects the keys of the selected objects at these frames in the time bar.

| Parameter | Type | Description |
|---|---|---|
| `frames` | list of int | Frames with keys. |

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.mesh.primitive_cube_add()
ob = bpy.context.object
for f, x in ((10, 0), (20, 2)):
    ob.location.x = x
    ob.keyframe_insert("location", frame=f)
tl = qt_shell.api.timeline()
tl.select_keys([10, 20])
print(tl.selected_keys())                       # [10, 20]
```

#### Timeline.selected_keys

**Synopsis:** `Timeline.selected_keys()`  
**Returns:** list of int

Frames of the keys selected in the time bar.

**Example** (✔ tested)

```python
import qt_shell

tl = qt_shell.api.timeline()
print(tl.selected_keys())
```

#### Timeline.move_selected_keys

**Synopsis:** `Timeline.move_selected_keys(delta)`  
**Returns:** int – keys moved

Moves the selected keys by delta frames, like dragging them.

| Parameter | Type | Description |
|---|---|---|
| `delta` | int | Frames, negative = earlier. |

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.mesh.primitive_cube_add()
ob = bpy.context.object
ob.keyframe_insert("location", frame=10)
tl = qt_shell.api.timeline()
tl.select_keys([10])
tl.move_selected_keys(5)                         # the key is now at frame 15
```

#### Timeline.add_marker

**Synopsis:** `Timeline.add_marker(name=None, frame=None)`  
**Returns:** TimelineMarker

Adds a marker (scene.timeline_markers) at a frame.

| Parameter | Type | Description |
|---|---|---|
| `name` | str | Marker name; default F_<frame>. |
| `frame` | int | Default: the current frame. |

**Example** (✔ tested)

```python
import qt_shell

tl = qt_shell.api.timeline()
m = tl.add_marker("Contact", 24)
print(m.name, m.frame)
```

### 15 Outliner

The methods below belong to the object you get with `ol = qt_shell.api.outliner()`.

| Command | Description |
|---|---|
| [`outliner`](#outliner) | The Outliner of the Qt Shell window. |
| [`Outliner.set_mode`](#outlinerset_mode) | What the Outliner lists. |
| [`Outliner.search`](#outlinersearch) | Filters the rows by name; wildcards * and ?; "" clears the search. |
| [`Outliner.set_option`](#outlinerset_option) | A filter / display option. |
| [`Outliner.show_column`](#outlinershow_column) | Shows / hides a restriction column. |
| [`Outliner.show_selected`](#outlinershow_selected) | Opens the rows down to every selected object / bone and centres the active one (Maya: Reveal Selected). |
| [`Outliner.show_hierarchy`](#outlinershow_hierarchy) | Opens all collections and objects with children, closes the rest. |
| [`Outliner.one_level`](#outlinerone_level) | Numpad + / −: opens the shallowest closed level, or closes the deepest open level. |
| [`Outliner.expand_toggle`](#outlinerexpand_toggle) | Shift+A: expands all collections and objects, or collapses when something is open. |
| [`Outliner.new_collection`](#outlinernew_collection) | A new collection in the active collection; the selected objects are moved into it. |
| [`Outliner.move_to`](#outlinermove_to) | Moves (or links) the selected objects / collections into a collection. |
| [`Outliner.parent_to_active`](#outlinerparent_to_active) | Parents the selected objects to the active one (or to target), keeping their world transform. |
| [`Outliner.clear_parent`](#outlinerclear_parent) | Clears the parent of the selected objects, keeping their world transform. |
| [`Outliner.hide_selected`](#outlinerhide_selected) | Hides the selected objects / collections in the viewport (H). |
| [`Outliner.unhide_all`](#outlinerunhide_all) | Shows everything that is hidden (Alt+H). |
| [`Outliner.isolate`](#outlinerisolate) | Like Ctrl+click in a restriction column: only this item stays visible (click again to restore). |
| [`Outliner.collection_visibility`](#outlinercollection_visibility) | Hides / shows a collection in this view layer (inside=True: also everything in it). |
| [`Outliner.duplicate_collection`](#outlinerduplicate_collection) | Duplicates a collection with its objects (references between them remapped, like Blender). |
| [`Outliner.instance_collection`](#outlinerinstance_collection) | Adds an instance of the collection (an Empty) at the 3D cursor. |
| [`Outliner.delete`](#outlinerdelete) | Deletes the selected objects / collections; hierarchy=True also their children. |

#### outliner

**Synopsis:** `qt_shell.api.outliner()`  
**Returns:** Outliner or None

The Outliner of the Qt Shell window. Commands that act on a selection use the Outliner's selected rows (or the selected objects).

**Example** (✔ tested)

```python
import bpy, qt_shell

ol = qt_shell.api.outliner()
ol.search("Cube")
```

#### Outliner.set_mode

**Synopsis:** `Outliner.set_mode(mode)`  
**Returns:** None

What the Outliner lists.

| Parameter | Type | Description |
|---|---|---|
| `mode` | str | "VIEW_LAYER", "BLENDER_FILE" or "ORPHAN" (unused data). |

**Example** (✔ tested)

```python
import bpy, qt_shell

ol = qt_shell.api.outliner()
ol.set_mode("BLENDER_FILE")
ol.set_mode("VIEW_LAYER")
```

#### Outliner.search

**Synopsis:** `Outliner.search(text="")`  
**Returns:** None

Filters the rows by name; wildcards * and ?; "" clears the search.

| Parameter | Type | Description |
|---|---|---|
| `text` | str | Search text. |

**Example** (✔ tested)

```python
import bpy, qt_shell

ol = qt_shell.api.outliner()
ol.search("*foot*")
ol.search("")
```

#### Outliner.set_option

**Synopsis:** `Outliner.set_option(key, value)`  
**Returns:** None

A filter / display option. Keys: qt_shell.outliner.DEFAULTS (sort_alpha, sync, exact, case, collections, objects, children, state, invert, the object types …).

| Parameter | Type | Description |
|---|---|---|
| `key` | str | Option. |
| `value` |  | Its value. |

**Example** (✔ tested)

```python
import bpy, qt_shell

ol = qt_shell.api.outliner()
ol.set_option("sort_alpha", False)
ol.set_option("sort_alpha", True)
```

#### Outliner.show_column

**Synopsis:** `Outliner.show_column(cid, on=True)`  
**Returns:** None

Shows / hides a restriction column.

| Parameter | Type | Description |
|---|---|---|
| `cid` | str | exclude, select, hide, viewport, render, holdout or indirect. |
| `on` | bool | Shown. |

**Example** (✔ tested)

```python
import bpy, qt_shell

ol = qt_shell.api.outliner()
ol.show_column("select", True)
ol.show_column("select", False)
```

#### Outliner.show_selected

**Synopsis:** `Outliner.show_selected()`  
**Returns:** None

Opens the rows down to every selected object / bone and centres the active one (Maya: Reveal Selected).

**Example** (✔ tested)

```python
import bpy, qt_shell

ol = qt_shell.api.outliner()
bpy.ops.mesh.primitive_cube_add()
ol.show_selected()
```

#### Outliner.show_hierarchy

**Synopsis:** `Outliner.show_hierarchy()`  
**Returns:** None

Opens all collections and objects with children, closes the rest.

**Example** (✔ tested)

```python
import bpy, qt_shell

ol = qt_shell.api.outliner()
ol.show_hierarchy()
```

#### Outliner.one_level

**Synopsis:** `Outliner.one_level(open_)`  
**Returns:** None

Numpad + / −: opens the shallowest closed level, or closes the deepest open level.

| Parameter | Type | Description |
|---|---|---|
| `open_` | bool | True opens, False closes. |

**Example** (✔ tested)

```python
import bpy, qt_shell

ol = qt_shell.api.outliner()
ol.one_level(True)
ol.one_level(False)
```

#### Outliner.expand_toggle

**Synopsis:** `Outliner.expand_toggle()`  
**Returns:** None

Shift+A: expands all collections and objects, or collapses when something is open.

**Example** (✔ tested)

```python
import bpy, qt_shell

ol = qt_shell.api.outliner()
ol.expand_toggle()
```

#### Outliner.new_collection

**Synopsis:** `Outliner.new_collection()`  
**Returns:** None

A new collection in the active collection; the selected objects are moved into it.

**Example** (✔ tested)

```python
import bpy, qt_shell

ol = qt_shell.api.outliner()
bpy.ops.mesh.primitive_cube_add()
ol.new_collection()
```

#### Outliner.move_to

**Synopsis:** `Outliner.move_to(target, link=False, objs=None, colls=None)`  
**Returns:** None

Moves (or links) the selected objects / collections into a collection.

| Parameter | Type | Description |
|---|---|---|
| `target` | bpy.types.Collection | The collection. |
| `link` | bool | Link instead of move. |
| `objs` | list | Objects instead of the selection. |
| `colls` | list | Collections instead of the selection. |

**Example** (✔ tested)

```python
import bpy, qt_shell

ol = qt_shell.api.outliner()
props = bpy.data.collections.new("Props")
bpy.context.scene.collection.children.link(props)
bpy.ops.mesh.primitive_cone_add()
ol.move_to(props, objs=[bpy.context.object])
```

#### Outliner.parent_to_active

**Synopsis:** `Outliner.parent_to_active(target=None, objs=None)`  
**Returns:** None

Parents the selected objects to the active one (or to target), keeping their world transform.

| Parameter | Type | Description |
|---|---|---|
| `target` | Object | The parent; default the active object. |
| `objs` | list | Children instead of the selection. |

**Example** (✔ tested)

```python
import bpy, qt_shell

ol = qt_shell.api.outliner()
bpy.ops.mesh.primitive_cube_add(location=(0, 0, 0))
parent = bpy.context.object
bpy.ops.mesh.primitive_uv_sphere_add(location=(0, 0, 3))
ol.parent_to_active(target=parent, objs=[bpy.context.object])
```

#### Outliner.clear_parent

**Synopsis:** `Outliner.clear_parent(objs=None)`  
**Returns:** None

Clears the parent of the selected objects, keeping their world transform.

| Parameter | Type | Description |
|---|---|---|
| `objs` | list | Objects instead of the selection. |

**Example** (✔ tested)

```python
import bpy, qt_shell

ol = qt_shell.api.outliner()
bpy.ops.mesh.primitive_cube_add()
ol.clear_parent([bpy.context.object])
```

#### Outliner.hide_selected

**Synopsis:** `Outliner.hide_selected()`  
**Returns:** None

Hides the selected objects / collections in the viewport (H).

**Example** (✔ tested)

```python
import bpy, qt_shell

ol = qt_shell.api.outliner()
bpy.ops.mesh.primitive_cube_add()
ol.hide_selected()
ol.unhide_all()
```

#### Outliner.unhide_all

**Synopsis:** `Outliner.unhide_all()`  
**Returns:** None

Shows everything that is hidden (Alt+H).

**Example** (✔ tested)

```python
import bpy, qt_shell

ol = qt_shell.api.outliner()
ol.unhide_all()
```

#### Outliner.isolate

**Synopsis:** `Outliner.isolate(key, cid="hide")`  
**Returns:** None

Like Ctrl+click in a restriction column: only this item stays visible (click again to restore).

| Parameter | Type | Description |
|---|---|---|
| `key` | (type, name) | e.g. ("OBJECT", "Cube") or ("COLLECTION", "Props"). |
| `cid` | str | The column: hide, viewport, render, select … |

**Example** (✔ tested)

```python
import bpy, qt_shell

ol = qt_shell.api.outliner()
bpy.ops.mesh.primitive_cube_add()
name = bpy.context.object.name
ol.isolate(("OBJECT", name))
ol.isolate(("OBJECT", name))                     # everything visible again
```

#### Outliner.collection_visibility

**Synopsis:** `Outliner.collection_visibility(c, hide, inside=False)`  
**Returns:** None

Hides / shows a collection in this view layer (inside=True: also everything in it).

| Parameter | Type | Description |
|---|---|---|
| `c` | Collection | The collection. |
| `hide` | bool | Hide (True) or show. |
| `inside` | bool | Also its contents. |

**Example** (✔ tested)

```python
import bpy, qt_shell

ol = qt_shell.api.outliner()
props = bpy.data.collections.get("Props") or bpy.data.collections.new("Props")
if props.name not in bpy.context.scene.collection.children:
    bpy.context.scene.collection.children.link(props)
ol.collection_visibility(props, hide=True, inside=True)
ol.collection_visibility(props, hide=False, inside=True)
```

#### Outliner.duplicate_collection

**Synopsis:** `Outliner.duplicate_collection(c)`  
**Returns:** None

Duplicates a collection with its objects (references between them remapped, like Blender).

| Parameter | Type | Description |
|---|---|---|
| `c` | Collection | The collection. |

**Example** (✔ tested)

```python
import bpy, qt_shell

ol = qt_shell.api.outliner()
props = bpy.data.collections.new("Set")
bpy.context.scene.collection.children.link(props)
ol.duplicate_collection(props)
```

#### Outliner.instance_collection

**Synopsis:** `Outliner.instance_collection(c)`  
**Returns:** None

Adds an instance of the collection (an Empty) at the 3D cursor.

| Parameter | Type | Description |
|---|---|---|
| `c` | Collection | The collection. |

**Example** (✔ tested)

```python
import bpy, qt_shell

ol = qt_shell.api.outliner()
tree = bpy.data.collections.new("Tree")
bpy.context.scene.collection.children.link(tree)
ol.instance_collection(tree)
```

#### Outliner.delete

**Synopsis:** `Outliner.delete(hierarchy=False)`  
**Returns:** None

Deletes the selected objects / collections; hierarchy=True also their children.

| Parameter | Type | Description |
|---|---|---|
| `hierarchy` | bool | Delete children too. |

**Example** (✔ tested)

```python
import bpy, qt_shell

ol = qt_shell.api.outliner()
bpy.ops.mesh.primitive_cube_add()
ol.delete(hierarchy=False)
```

### 15 Graph editor

The methods below belong to the object you get with `ge = qt_shell.api.graph_editor()`.

| Command | Description |
|---|---|
| [`graph_editor`](#graph_editor) | The Graph editor of the Qt Shell window. |
| [`GraphEditor.set_tangents`](#grapheditorset_tangents) | Key tangents (interpolation / handles). |
| [`GraphEditor.set_handle_type`](#grapheditorset_handle_type) | Handle type of the keys: break or unify the tangents. |
| [`GraphEditor.set_infinity`](#grapheditorset_infinity) | What the curves do before the first and after the last key. |
| [`GraphEditor.insert_keys`](#grapheditorinsert_keys) | Keys the shown curves at the current frame (the selected objects when no curve is shown). |
| [`GraphEditor.delete_keys`](#grapheditordelete_keys) | Deletes the selected keys. |
| [`GraphEditor.set_snap`](#grapheditorset_snap) | Snaps key times to whole frames while moving keys (the ⌗ Snap button). |
| [`GraphEditor.frame_all`](#grapheditorframe_all) | Fits all shown curves into the view. |
| [`GraphEditor.frame_selected`](#grapheditorframe_selected) | Fits the selected keys into the view. |

#### graph_editor

**Synopsis:** `qt_shell.api.graph_editor()`  
**Returns:** GraphEditor or None

The Graph editor of the Qt Shell window. Tangents and infinity apply to the selected keys, or to all shown curves when no key is selected.

**Example** (✔ tested)

```python
import qt_shell

ge = qt_shell.api.graph_editor()
ge.frame_all()
```

#### GraphEditor.set_tangents

**Synopsis:** `GraphEditor.set_tangents(kind)`  
**Returns:** None

Key tangents (interpolation / handles).

| Parameter | Type | Description |
|---|---|---|
| `kind` | str | "AUTO", "AUTO_CLAMPED" (Spline), "LINEAR", "FLAT" or "CONSTANT" (Stepped). |

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.mesh.primitive_cube_add()
ob = bpy.context.object
for f, z in ((1, 0), (12, 3), (24, 0)):
    ob.location.z = z
    ob.keyframe_insert("location", index=2, frame=f)
ge = qt_shell.api.graph_editor()
ge.set_tangents("LINEAR")
```

#### GraphEditor.set_handle_type

**Synopsis:** `GraphEditor.set_handle_type(kind)`  
**Returns:** None

Handle type of the keys: break or unify the tangents.

| Parameter | Type | Description |
|---|---|---|
| `kind` | str | "FREE" (Break Tangents), "ALIGNED" (Unify), "VECTOR", "AUTO", "AUTO_CLAMPED". |

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.mesh.primitive_cube_add()
ob = bpy.context.object
for f, z in ((1, 0), (12, 3), (24, 0)):
    ob.location.z = z
    ob.keyframe_insert("location", index=2, frame=f)
ge = qt_shell.api.graph_editor()
ge.set_handle_type("FREE")
```

#### GraphEditor.set_infinity

**Synopsis:** `GraphEditor.set_infinity(mode)`  
**Returns:** None

What the curves do before the first and after the last key.

| Parameter | Type | Description |
|---|---|---|
| `mode` | str | "CONSTANT", "LINEAR", "REPEAT" (Cycle), "REPEAT_OFFSET" (Cycle with Offset) or "MIRROR" (Oscillate). |

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.mesh.primitive_cube_add()
ob = bpy.context.object
for f, z in ((1, 0), (12, 3), (24, 0)):
    ob.location.z = z
    ob.keyframe_insert("location", index=2, frame=f)
ge = qt_shell.api.graph_editor()
ge.set_infinity("REPEAT")
```

#### GraphEditor.insert_keys

**Synopsis:** `GraphEditor.insert_keys()`  
**Returns:** None

Keys the shown curves at the current frame (the selected objects when no curve is shown).

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.mesh.primitive_cube_add()
ob = bpy.context.object
for f, z in ((1, 0), (12, 3), (24, 0)):
    ob.location.z = z
    ob.keyframe_insert("location", index=2, frame=f)
ge = qt_shell.api.graph_editor()
bpy.context.scene.frame_set(6)
ge.insert_keys()
```

#### GraphEditor.delete_keys

**Synopsis:** `GraphEditor.delete_keys()`  
**Returns:** None

Deletes the selected keys.

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.mesh.primitive_cube_add()
ob = bpy.context.object
for f, z in ((1, 0), (12, 3), (24, 0)):
    ob.location.z = z
    ob.keyframe_insert("location", index=2, frame=f)
ge = qt_shell.api.graph_editor()
ge.delete_keys()
```

#### GraphEditor.set_snap

**Synopsis:** `GraphEditor.set_snap(on=True)`  
**Returns:** None

Snaps key times to whole frames while moving keys (the ⌗ Snap button).

| Parameter | Type | Description |
|---|---|---|
| `on` | bool | Snap on / off. |

**Example** (✔ tested)

```python
import qt_shell

ge = qt_shell.api.graph_editor()
ge.set_snap(True)
```

#### GraphEditor.frame_all

**Synopsis:** `GraphEditor.frame_all()`  
**Returns:** None

Fits all shown curves into the view.

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.mesh.primitive_cube_add()
ob = bpy.context.object
for f, z in ((1, 0), (12, 3), (24, 0)):
    ob.location.z = z
    ob.keyframe_insert("location", index=2, frame=f)
ge = qt_shell.api.graph_editor()
ge.frame_all()
```

#### GraphEditor.frame_selected

**Synopsis:** `GraphEditor.frame_selected()`  
**Returns:** None

Fits the selected keys into the view.

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.mesh.primitive_cube_add()
ob = bpy.context.object
for f, z in ((1, 0), (12, 3), (24, 0)):
    ob.location.z = z
    ob.keyframe_insert("location", index=2, frame=f)
ge = qt_shell.api.graph_editor()
ge.frame_selected()
```

### 15 Dope Sheet

The methods below belong to the object you get with `ds = qt_shell.api.dope_sheet()`.

| Command | Description |
|---|---|
| [`dope_sheet`](#dope_sheet) | The Dope Sheet of the Qt Shell window (Window → Dope Sheet, Animation workspace): the keys of the animated channels over time. |
| [`DopeSheet.refresh`](#dopesheetrefresh) | Reads the channels and keys again (after keys were changed from a script). |
| [`DopeSheet.set_only_selected`](#dopesheetset_only_selected) | Only the selected objects – in Pose Mode the selected bones (True) – or every animated object of the scene. |
| [`DopeSheet.set_filter`](#dopesheetset_filter) | Shows only the channels whose name, group / bone or data path contains text (empty: all). |
| [`DopeSheet.select_all`](#dopesheetselect_all) | Selects, deselects or inverts the selection of every key shown. |
| [`DopeSheet.select_column`](#dopesheetselect_column) | Selects every key at that frame (Alt+click in the editor). |
| [`DopeSheet.selected_keys`](#dopesheetselected_keys) | The selected keys: (channel, key index); chan.fc is the F-curve, chan.frames its key times. |
| [`DopeSheet.insert_keys`](#dopesheetinsert_keys) | Keys the channels selected in the channel list – else every channel shown – at the current frame with their current values; with no channel shown it keys the selection like I in the 3D view. |
| [`DopeSheet.delete_keys`](#dopesheetdelete_keys) | Deletes the selected keys (curves left without keys are removed, like in Blender). |
| [`DopeSheet.move_keys`](#dopesheetmove_keys) | Moves the selected keys by frames in time; returns the number of keys moved. |
| [`DopeSheet.scale_keys`](#dopesheetscale_keys) | Scales the selected keys in time around pivot (default: the current frame). |
| [`DopeSheet.mirror_keys`](#dopesheetmirror_keys) | Mirrors the selected keys in time over the current frame. |
| [`DopeSheet.snap_keys`](#dopesheetsnap_keys) | Snaps the selected keys to whole frames (NEAREST) or to the current frame (CURRENT). |
| [`DopeSheet.copy_keys`](#dopesheetcopy_keys) | Copies the selected keys; returns the number of channels copied. |
| [`DopeSheet.paste_keys`](#dopesheetpaste_keys) | Pastes the copied keys at the current frame (offset: frames added to the copied times instead) – into the same channel, else channels with the same property, else the active object. |
| [`DopeSheet.duplicate_keys`](#dopesheetduplicate_keys) | Duplicates the selected keys. |
| [`DopeSheet.set_interpolation`](#dopesheetset_interpolation) | Interpolation of the selected keys. |
| [`DopeSheet.set_key_type`](#dopesheetset_key_type) | Key type of the selected keys (the colour of the diamond). |
| [`DopeSheet.jump_key`](#dopesheetjump_key) | Sets the current frame to the next (1) or previous (-1) key of the shown channels; returns the frame. |
| [`DopeSheet.set_snap`](#dopesheetset_snap) | Snap key times to whole frames while moving / scaling with the mouse (the ⌗ button). |
| [`DopeSheet.expand_all`](#dopesheetexpand_all) | Expands (True) or collapses (False) every object and group row of the channel list. |
| [`DopeSheet.frame_all`](#dopesheetframe_all) | Fits all keys into the view. |
| [`DopeSheet.frame_selected`](#dopesheetframe_selected) | Fits the selected keys into the view. |

#### dope_sheet

**Synopsis:** `qt_shell.api.dope_sheet()`  
**Returns:** DopeSheet or None

The Dope Sheet of the Qt Shell window (Window → Dope Sheet, Animation workspace): the keys of the animated channels over time. Operations work on the selected keys – Blender's own key selection, shared with the Graph editor.

**Example** (✔ tested)

```python
import qt_shell

ds = qt_shell.api.dope_sheet()
ds.frame_all()
```

#### DopeSheet.refresh

**Synopsis:** `DopeSheet.refresh(force=False)`  
**Returns:** None

Reads the channels and keys again (after keys were changed from a script).

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.mesh.primitive_cube_add()
ob = bpy.context.object
for f, z in ((1, 0), (12, 3), (24, 0)):
    ob.location.z = z
    ob.keyframe_insert("location", frame=f)
ds = qt_shell.api.dope_sheet()
ds.refresh()
print(len(ds.chans), 'channels')
```

#### DopeSheet.set_only_selected

**Synopsis:** `DopeSheet.set_only_selected(on=True)`  
**Returns:** None

Only the selected objects – in Pose Mode the selected bones (True) – or every animated object of the scene.

| Parameter | Type | Description |
|---|---|---|
| `on` | bool | Only Selected on / off. |

**Example** (✔ tested)

```python
import qt_shell

ds = qt_shell.api.dope_sheet()
ds.set_only_selected(False)
ds.set_only_selected(True)
```

#### DopeSheet.set_filter

**Synopsis:** `DopeSheet.set_filter(text="")`  
**Returns:** None

Shows only the channels whose name, group / bone or data path contains text (empty: all).

| Parameter | Type | Description |
|---|---|---|
| `text` | str | Part of a channel name, e.g. "Location" or a bone name. |

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.mesh.primitive_cube_add()
ob = bpy.context.object
for f, z in ((1, 0), (12, 3), (24, 0)):
    ob.location.z = z
    ob.keyframe_insert("location", frame=f)
ds = qt_shell.api.dope_sheet()
ds.refresh()
ds.set_filter("Z Location")
ds.set_filter("")
```

#### DopeSheet.select_all

**Synopsis:** `DopeSheet.select_all(action="SELECT")`  
**Returns:** None

Selects, deselects or inverts the selection of every key shown.

| Parameter | Type | Description |
|---|---|---|
| `action` | str | SELECT, DESELECT or INVERT. |

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.mesh.primitive_cube_add()
ob = bpy.context.object
for f, z in ((1, 0), (12, 3), (24, 0)):
    ob.location.z = z
    ob.keyframe_insert("location", frame=f)
ds = qt_shell.api.dope_sheet()
ds.refresh()
ds.select_all("SELECT")
```

#### DopeSheet.select_column

**Synopsis:** `DopeSheet.select_column(frame, extend=False)`  
**Returns:** None

Selects every key at that frame (Alt+click in the editor).

| Parameter | Type | Description |
|---|---|---|
| `frame` | float | The frame. |
| `extend` | bool | Keep the keys selected before. |

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.mesh.primitive_cube_add()
ob = bpy.context.object
for f, z in ((1, 0), (12, 3), (24, 0)):
    ob.location.z = z
    ob.keyframe_insert("location", frame=f)
ds = qt_shell.api.dope_sheet()
ds.refresh()
ds.select_column(12)
```

#### DopeSheet.selected_keys

**Synopsis:** `DopeSheet.selected_keys()`  
**Returns:** list of (Chan, int)

The selected keys: (channel, key index); chan.fc is the F-curve, chan.frames its key times.

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.mesh.primitive_cube_add()
ob = bpy.context.object
for f, z in ((1, 0), (12, 3), (24, 0)):
    ob.location.z = z
    ob.keyframe_insert("location", frame=f)
ds = qt_shell.api.dope_sheet()
ds.refresh()
ds.select_all("SELECT")
for chan, i in ds.selected_keys():
    print(chan.label, chan.frames[i])
```

#### DopeSheet.insert_keys

**Synopsis:** `DopeSheet.insert_keys()`  
**Returns:** None

Keys the channels selected in the channel list – else every channel shown – at the current frame with their current values; with no channel shown it keys the selection like I in the 3D view.

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.mesh.primitive_cube_add()
ob = bpy.context.object
for f, z in ((1, 0), (12, 3), (24, 0)):
    ob.location.z = z
    ob.keyframe_insert("location", frame=f)
ds = qt_shell.api.dope_sheet()
ds.refresh()
bpy.context.scene.frame_set(6)
ds.insert_keys()
```

#### DopeSheet.delete_keys

**Synopsis:** `DopeSheet.delete_keys()`  
**Returns:** None

Deletes the selected keys (curves left without keys are removed, like in Blender).

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.mesh.primitive_cube_add()
ob = bpy.context.object
for f, z in ((1, 0), (12, 3), (24, 0)):
    ob.location.z = z
    ob.keyframe_insert("location", frame=f)
ds = qt_shell.api.dope_sheet()
ds.refresh()
ds.select_column(12)
ds.delete_keys()
```

#### DopeSheet.move_keys

**Synopsis:** `DopeSheet.move_keys(frames, message="Move Keys")`  
**Returns:** int

Moves the selected keys by frames in time; returns the number of keys moved. Keys of locked channels stay.

| Parameter | Type | Description |
|---|---|---|
| `frames` | float | Frames to add (negative: earlier). |
| `message` | str | Undo step name. |

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.mesh.primitive_cube_add()
ob = bpy.context.object
for f, z in ((1, 0), (12, 3), (24, 0)):
    ob.location.z = z
    ob.keyframe_insert("location", frame=f)
ds = qt_shell.api.dope_sheet()
ds.refresh()
ds.select_column(12)
ds.move_keys(4)
```

#### DopeSheet.scale_keys

**Synopsis:** `DopeSheet.scale_keys(factor, pivot=None)`  
**Returns:** int

Scales the selected keys in time around pivot (default: the current frame).

| Parameter | Type | Description |
|---|---|---|
| `factor` | float | Scale factor (2 = twice as long). |
| `pivot` | float or None | Frame to scale around. |

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.mesh.primitive_cube_add()
ob = bpy.context.object
for f, z in ((1, 0), (12, 3), (24, 0)):
    ob.location.z = z
    ob.keyframe_insert("location", frame=f)
ds = qt_shell.api.dope_sheet()
ds.refresh()
ds.select_all("SELECT")
ds.scale_keys(2.0, pivot=1)
```

#### DopeSheet.mirror_keys

**Synopsis:** `DopeSheet.mirror_keys()`  
**Returns:** None

Mirrors the selected keys in time over the current frame.

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.mesh.primitive_cube_add()
ob = bpy.context.object
for f, z in ((1, 0), (12, 3), (24, 0)):
    ob.location.z = z
    ob.keyframe_insert("location", frame=f)
ds = qt_shell.api.dope_sheet()
ds.refresh()
bpy.context.scene.frame_set(12)
ds.select_all("SELECT")
ds.mirror_keys()
```

#### DopeSheet.snap_keys

**Synopsis:** `DopeSheet.snap_keys(mode="NEAREST")`  
**Returns:** int

Snaps the selected keys to whole frames (NEAREST) or to the current frame (CURRENT).

| Parameter | Type | Description |
|---|---|---|
| `mode` | str | NEAREST or CURRENT. |

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.mesh.primitive_cube_add()
ob = bpy.context.object
for f, z in ((1, 0), (12, 3), (24, 0)):
    ob.location.z = z
    ob.keyframe_insert("location", frame=f)
ds = qt_shell.api.dope_sheet()
ds.refresh()
ds.select_all("SELECT")
ds.snap_keys("NEAREST")
```

#### DopeSheet.copy_keys

**Synopsis:** `DopeSheet.copy_keys()`  
**Returns:** int

Copies the selected keys; returns the number of channels copied.

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.mesh.primitive_cube_add()
ob = bpy.context.object
for f, z in ((1, 0), (12, 3), (24, 0)):
    ob.location.z = z
    ob.keyframe_insert("location", frame=f)
ds = qt_shell.api.dope_sheet()
ds.refresh()
ds.select_column(12)
ds.copy_keys()
```

#### DopeSheet.paste_keys

**Synopsis:** `DopeSheet.paste_keys(offset=None)`  
**Returns:** int

Pastes the copied keys at the current frame (offset: frames added to the copied times instead) – into the same channel, else channels with the same property, else the active object. Returns the number of keys.

| Parameter | Type | Description |
|---|---|---|
| `offset` | float or None | None: the first copied key lands on the current frame. |

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.mesh.primitive_cube_add()
ob = bpy.context.object
for f, z in ((1, 0), (12, 3), (24, 0)):
    ob.location.z = z
    ob.keyframe_insert("location", frame=f)
ds = qt_shell.api.dope_sheet()
ds.refresh()
ds.select_column(12)
ds.copy_keys()
bpy.context.scene.frame_set(30)
ds.paste_keys()
```

#### DopeSheet.duplicate_keys

**Synopsis:** `DopeSheet.duplicate_keys(offset=None)`  
**Returns:** int

Duplicates the selected keys. Without offset they follow the mouse until a click (Shift+D); with offset (frames) they are moved by it at once.

| Parameter | Type | Description |
|---|---|---|
| `offset` | float or None | Frames to move the copies. |

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.mesh.primitive_cube_add()
ob = bpy.context.object
for f, z in ((1, 0), (12, 3), (24, 0)):
    ob.location.z = z
    ob.keyframe_insert("location", frame=f)
ds = qt_shell.api.dope_sheet()
ds.refresh()
ds.select_column(12)
ds.duplicate_keys(offset=10)
```

#### DopeSheet.set_interpolation

**Synopsis:** `DopeSheet.set_interpolation(mode)`  
**Returns:** None

Interpolation of the selected keys.

| Parameter | Type | Description |
|---|---|---|
| `mode` | str | CONSTANT, LINEAR or BEZIER. |

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.mesh.primitive_cube_add()
ob = bpy.context.object
for f, z in ((1, 0), (12, 3), (24, 0)):
    ob.location.z = z
    ob.keyframe_insert("location", frame=f)
ds = qt_shell.api.dope_sheet()
ds.refresh()
ds.select_all("SELECT")
ds.set_interpolation("CONSTANT")
```

#### DopeSheet.set_key_type

**Synopsis:** `DopeSheet.set_key_type(kind)`  
**Returns:** None

Key type of the selected keys (the colour of the diamond).

| Parameter | Type | Description |
|---|---|---|
| `kind` | str | KEYFRAME, BREAKDOWN, MOVING_HOLD, EXTREME, JITTER or GENERATED. |

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.mesh.primitive_cube_add()
ob = bpy.context.object
for f, z in ((1, 0), (12, 3), (24, 0)):
    ob.location.z = z
    ob.keyframe_insert("location", frame=f)
ds = qt_shell.api.dope_sheet()
ds.refresh()
ds.select_column(12)
ds.set_key_type("BREAKDOWN")
```

#### DopeSheet.jump_key

**Synopsis:** `DopeSheet.jump_key(direction=1)`  
**Returns:** float or None

Sets the current frame to the next (1) or previous (-1) key of the shown channels; returns the frame.

| Parameter | Type | Description |
|---|---|---|
| `direction` | int | 1 next, -1 previous. |

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.mesh.primitive_cube_add()
ob = bpy.context.object
for f, z in ((1, 0), (12, 3), (24, 0)):
    ob.location.z = z
    ob.keyframe_insert("location", frame=f)
ds = qt_shell.api.dope_sheet()
ds.refresh()
bpy.context.scene.frame_set(1)
print(ds.jump_key(1))
```

#### DopeSheet.set_snap

**Synopsis:** `DopeSheet.set_snap(on=True)`  
**Returns:** None

Snap key times to whole frames while moving / scaling with the mouse (the ⌗ button).

| Parameter | Type | Description |
|---|---|---|
| `on` | bool | Snap on / off. |

**Example** (✔ tested)

```python
import qt_shell

ds = qt_shell.api.dope_sheet()
ds.set_snap(True)
```

#### DopeSheet.expand_all

**Synopsis:** `DopeSheet.expand_all(on=True)`  
**Returns:** None

Expands (True) or collapses (False) every object and group row of the channel list.

| Parameter | Type | Description |
|---|---|---|
| `on` | bool | Expand / collapse. |

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.mesh.primitive_cube_add()
ob = bpy.context.object
for f, z in ((1, 0), (12, 3), (24, 0)):
    ob.location.z = z
    ob.keyframe_insert("location", frame=f)
ds = qt_shell.api.dope_sheet()
ds.refresh()
ds.expand_all(True)
```

#### DopeSheet.frame_all

**Synopsis:** `DopeSheet.frame_all()`  
**Returns:** None

Fits all keys into the view.

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.mesh.primitive_cube_add()
ob = bpy.context.object
for f, z in ((1, 0), (12, 3), (24, 0)):
    ob.location.z = z
    ob.keyframe_insert("location", frame=f)
ds = qt_shell.api.dope_sheet()
ds.refresh()
ds.frame_all()
```

#### DopeSheet.frame_selected

**Synopsis:** `DopeSheet.frame_selected()`  
**Returns:** None

Fits the selected keys into the view.

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.mesh.primitive_cube_add()
ob = bpy.context.object
for f, z in ((1, 0), (12, 3), (24, 0)):
    ob.location.z = z
    ob.keyframe_insert("location", frame=f)
ds = qt_shell.api.dope_sheet()
ds.refresh()
ds.frame_selected()
```

### 15 Set Driven Key

The methods below belong to the object you get with `sdk = qt_shell.api.set_driven_key()`.

| Command | Description |
|---|---|
| [`set_driven_key`](#set_driven_key) | Maya's Set Driven Key window on Blender's drivers (Window → Set Driven Key…, Timeline → Keying): a driver attribute drives the chosen attributes of the driven objects / bones through a keyed driver curve. |
| [`SetDrivenKey.set_docked`](#setdrivenkeyset_docked) | True: Set Driven Key becomes a dock of the Qt Shell window (drag it to any side, tab it, float it); False: a separate window. |
| [`SetDrivenKey.load_driver`](#setdrivenkeyload_driver) | The driver: an object (or a bone of an armature) by name, else the active object – in Pose Mode the active bone. |
| [`SetDrivenKey.set_driver_attribute`](#setdrivenkeyset_driver_attribute) | Picks the driver attribute by its label as shown in the window. |
| [`SetDrivenKey.load_driven`](#setdrivenkeyload_driven) | The driven objects / bones: names or (object, bone) pairs, else the selection (the driver is left out). |
| [`SetDrivenKey.set_driven_attributes`](#setdrivenkeyset_driven_attributes) | Picks the driven attributes by their labels; returns how many were found. |
| [`SetDrivenKey.key`](#setdrivenkeykey) | Maya's Key button: keys every picked driven attribute at the driver's current value (creates the drivers). |
| [`SetDrivenKey.keys`](#setdrivenkeykeys) | The keys of the first picked driven attribute: (driver value, driven value) in Blender units (radians). |
| [`SetDrivenKey.set_mode`](#setdrivenkeyset_mode) | POSE pauses the drivers of the loaded driven attributes so they can be posed; PREVIEW turns them on. |
| [`SetDrivenKey.set_tangents`](#setdrivenkeyset_tangents) | Tangents of new keys. |
| [`SetDrivenKey.set_infinity`](#setdrivenkeyset_infinity) | Before the first / after the last key (Maya's Pre / Post Infinity) – for new keys and the picked attributes. |
| [`SetDrivenKey.go_to_key`](#setdrivenkeygo_to_key) | Moves the driver to a key's driver value (in Pose mode the driven too). |
| [`SetDrivenKey.delete_key`](#setdrivenkeydelete_key) | Deletes a key of the first picked driven attribute's curve (default: the key selected in the table). |
| [`SetDrivenKey.remove_drivers`](#setdrivenkeyremove_drivers) | Removes the drivers of the picked driven attributes; they keep their current value. |
| [`SetDrivenKey.select_in_scene`](#setdrivenkeyselect_in_scene) | Selects the driver or the driven objects / bones. |

#### set_driven_key

**Synopsis:** `qt_shell.api.set_driven_key(show=True)`  
**Returns:** SetDrivenKey or None

Maya's Set Driven Key window on Blender's drivers (Window → Set Driven Key…, Timeline → Keying): a driver attribute drives the chosen attributes of the driven objects / bones through a keyed driver curve. show=True opens it; show=False returns it only when it exists.

| Parameter | Type | Description |
|---|---|---|
| `show` | bool | Open (raise) the window. |

**Example** (✔ tested)

```python
import qt_shell

sdk = qt_shell.api.set_driven_key()
sdk.close()
```

#### SetDrivenKey.set_docked

**Synopsis:** `SetDrivenKey.set_docked(on)`  
**Returns:** None

True: Set Driven Key becomes a dock of the Qt Shell window (drag it to any side, tab it, float it); False: a separate window. Remembered (QSettings sdk/docked).

| Parameter | Type | Description |
|---|---|---|
| `on` | bool | Docked. |

**Example** (✔ tested)

```python
import qt_shell

sdk = qt_shell.api.set_driven_key()
sdk.set_docked(True)
sdk.set_docked(False)
```

#### SetDrivenKey.load_driver

**Synopsis:** `SetDrivenKey.load_driver(ob_name=None, bone=None)`  
**Returns:** Item or None

The driver: an object (or a bone of an armature) by name, else the active object – in Pose Mode the active bone.

| Parameter | Type | Description |
|---|---|---|
| `ob_name` | str or None | Object name. |
| `bone` | str or None | Pose bone name. |

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.object.empty_add(location=(0, 0, 0)); ctrl = bpy.context.object; ctrl.name = "Ctrl"
bpy.ops.mesh.primitive_cube_add(location=(3, 0, 0)); door = bpy.context.object; door.name = "Door"
sdk = qt_shell.api.set_driven_key()
sdk.load_driver("Ctrl"); sdk.set_driver_attribute("Translate Z")
sdk.load_driven(["Door"]); sdk.set_driven_attributes(["Rotate Z"])
sdk.key()                                       # Ctrl Z 0 → Door rotation 0
ctrl.location.z = 1; door.rotation_euler.z = 1.57
sdk.key()                                       # Ctrl Z 1 → Door rotation 90°
sdk.load_driver()
```

#### SetDrivenKey.set_driver_attribute

**Synopsis:** `SetDrivenKey.set_driver_attribute(label)`  
**Returns:** bool

Picks the driver attribute by its label as shown in the window.

| Parameter | Type | Description |
|---|---|---|
| `label` | str | "Translate X" … "Scale Z", a custom property name, "Shape: <name>", "Light Power", "Focal Length". |

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.object.empty_add(location=(0, 0, 0)); ctrl = bpy.context.object; ctrl.name = "Ctrl"
bpy.ops.mesh.primitive_cube_add(location=(3, 0, 0)); door = bpy.context.object; door.name = "Door"
sdk = qt_shell.api.set_driven_key()
sdk.load_driver("Ctrl"); sdk.set_driver_attribute("Translate Z")
sdk.load_driven(["Door"]); sdk.set_driven_attributes(["Rotate Z"])
sdk.key()                                       # Ctrl Z 0 → Door rotation 0
ctrl.location.z = 1; door.rotation_euler.z = 1.57
sdk.key()                                       # Ctrl Z 1 → Door rotation 90°
sdk.set_driver_attribute("Translate X")
```

#### SetDrivenKey.load_driven

**Synopsis:** `SetDrivenKey.load_driven(names=None, add=False)`  
**Returns:** list

The driven objects / bones: names or (object, bone) pairs, else the selection (the driver is left out).

| Parameter | Type | Description |
|---|---|---|
| `names` | list or None | e.g. ["Door"] or [("Rig", "finger.01")]. |
| `add` | bool | Keep the ones loaded before. |

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.object.empty_add(location=(0, 0, 0)); ctrl = bpy.context.object; ctrl.name = "Ctrl"
bpy.ops.mesh.primitive_cube_add(location=(3, 0, 0)); door = bpy.context.object; door.name = "Door"
sdk = qt_shell.api.set_driven_key()
sdk.load_driver("Ctrl"); sdk.set_driver_attribute("Translate Z")
sdk.load_driven(["Door"]); sdk.set_driven_attributes(["Rotate Z"])
sdk.key()                                       # Ctrl Z 0 → Door rotation 0
ctrl.location.z = 1; door.rotation_euler.z = 1.57
sdk.key()                                       # Ctrl Z 1 → Door rotation 90°
sdk.load_driven(["Door"], add=True)
```

#### SetDrivenKey.set_driven_attributes

**Synopsis:** `SetDrivenKey.set_driven_attributes(labels)`  
**Returns:** int

Picks the driven attributes by their labels; returns how many were found.

| Parameter | Type | Description |
|---|---|---|
| `labels` | list of str | e.g. ["Rotate Z", "Scale X"]. |

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.object.empty_add(location=(0, 0, 0)); ctrl = bpy.context.object; ctrl.name = "Ctrl"
bpy.ops.mesh.primitive_cube_add(location=(3, 0, 0)); door = bpy.context.object; door.name = "Door"
sdk = qt_shell.api.set_driven_key()
sdk.load_driver("Ctrl"); sdk.set_driver_attribute("Translate Z")
sdk.load_driven(["Door"]); sdk.set_driven_attributes(["Rotate Z"])
sdk.key()                                       # Ctrl Z 0 → Door rotation 0
ctrl.location.z = 1; door.rotation_euler.z = 1.57
sdk.key()                                       # Ctrl Z 1 → Door rotation 90°
sdk.set_driven_attributes(["Rotate Z", "Translate X"])
```

#### SetDrivenKey.key

**Synopsis:** `SetDrivenKey.key()`  
**Returns:** int

Maya's Key button: keys every picked driven attribute at the driver's current value (creates the drivers). Returns the number of keys.

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.object.empty_add(location=(0, 0, 0)); ctrl = bpy.context.object; ctrl.name = "Ctrl"
bpy.ops.mesh.primitive_cube_add(location=(3, 0, 0)); door = bpy.context.object; door.name = "Door"
sdk = qt_shell.api.set_driven_key()
sdk.load_driver("Ctrl"); sdk.set_driver_attribute("Translate Z")
sdk.load_driven(["Door"]); sdk.set_driven_attributes(["Rotate Z"])
sdk.key()                                       # Ctrl Z 0 → Door rotation 0
ctrl.location.z = 1; door.rotation_euler.z = 1.57
sdk.key()                                       # Ctrl Z 1 → Door rotation 90°
ctrl.location.z = 2; door.rotation_euler.z = 3.14
sdk.key()
```

#### SetDrivenKey.keys

**Synopsis:** `SetDrivenKey.keys()`  
**Returns:** list of (float, float)

The keys of the first picked driven attribute: (driver value, driven value) in Blender units (radians).

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.object.empty_add(location=(0, 0, 0)); ctrl = bpy.context.object; ctrl.name = "Ctrl"
bpy.ops.mesh.primitive_cube_add(location=(3, 0, 0)); door = bpy.context.object; door.name = "Door"
sdk = qt_shell.api.set_driven_key()
sdk.load_driver("Ctrl"); sdk.set_driver_attribute("Translate Z")
sdk.load_driven(["Door"]); sdk.set_driven_attributes(["Rotate Z"])
sdk.key()                                       # Ctrl Z 0 → Door rotation 0
ctrl.location.z = 1; door.rotation_euler.z = 1.57
sdk.key()                                       # Ctrl Z 1 → Door rotation 90°
print(sdk.keys())
```

#### SetDrivenKey.set_mode

**Synopsis:** `SetDrivenKey.set_mode(mode)`  
**Returns:** None

POSE pauses the drivers of the loaded driven attributes so they can be posed; PREVIEW turns them on.

| Parameter | Type | Description |
|---|---|---|
| `mode` | str | POSE or PREVIEW. |

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.object.empty_add(location=(0, 0, 0)); ctrl = bpy.context.object; ctrl.name = "Ctrl"
bpy.ops.mesh.primitive_cube_add(location=(3, 0, 0)); door = bpy.context.object; door.name = "Door"
sdk = qt_shell.api.set_driven_key()
sdk.load_driver("Ctrl"); sdk.set_driver_attribute("Translate Z")
sdk.load_driven(["Door"]); sdk.set_driven_attributes(["Rotate Z"])
sdk.key()                                       # Ctrl Z 0 → Door rotation 0
ctrl.location.z = 1; door.rotation_euler.z = 1.57
sdk.key()                                       # Ctrl Z 1 → Door rotation 90°
sdk.set_mode("PREVIEW")
ctrl.location.z = 0.5
sdk.set_mode("POSE")
```

#### SetDrivenKey.set_tangents

**Synopsis:** `SetDrivenKey.set_tangents(tangent)`  
**Returns:** None

Tangents of new keys.

| Parameter | Type | Description |
|---|---|---|
| `tangent` | str | SPLINE, LINEAR, FLAT or STEPPED. |

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.object.empty_add(location=(0, 0, 0)); ctrl = bpy.context.object; ctrl.name = "Ctrl"
bpy.ops.mesh.primitive_cube_add(location=(3, 0, 0)); door = bpy.context.object; door.name = "Door"
sdk = qt_shell.api.set_driven_key()
sdk.load_driver("Ctrl"); sdk.set_driver_attribute("Translate Z")
sdk.load_driven(["Door"]); sdk.set_driven_attributes(["Rotate Z"])
sdk.key()                                       # Ctrl Z 0 → Door rotation 0
ctrl.location.z = 1; door.rotation_euler.z = 1.57
sdk.key()                                       # Ctrl Z 1 → Door rotation 90°
sdk.set_tangents("LINEAR")
```

#### SetDrivenKey.set_infinity

**Synopsis:** `SetDrivenKey.set_infinity(mode)`  
**Returns:** None

Before the first / after the last key (Maya's Pre / Post Infinity) – for new keys and the picked attributes.

| Parameter | Type | Description |
|---|---|---|
| `mode` | str | CONSTANT or LINEAR. |

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.object.empty_add(location=(0, 0, 0)); ctrl = bpy.context.object; ctrl.name = "Ctrl"
bpy.ops.mesh.primitive_cube_add(location=(3, 0, 0)); door = bpy.context.object; door.name = "Door"
sdk = qt_shell.api.set_driven_key()
sdk.load_driver("Ctrl"); sdk.set_driver_attribute("Translate Z")
sdk.load_driven(["Door"]); sdk.set_driven_attributes(["Rotate Z"])
sdk.key()                                       # Ctrl Z 0 → Door rotation 0
ctrl.location.z = 1; door.rotation_euler.z = 1.57
sdk.key()                                       # Ctrl Z 1 → Door rotation 90°
sdk.set_infinity("LINEAR")
```

#### SetDrivenKey.go_to_key

**Synopsis:** `SetDrivenKey.go_to_key(index)`  
**Returns:** bool

Moves the driver to a key's driver value (in Pose mode the driven too).

| Parameter | Type | Description |
|---|---|---|
| `index` | int | Key index. |

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.object.empty_add(location=(0, 0, 0)); ctrl = bpy.context.object; ctrl.name = "Ctrl"
bpy.ops.mesh.primitive_cube_add(location=(3, 0, 0)); door = bpy.context.object; door.name = "Door"
sdk = qt_shell.api.set_driven_key()
sdk.load_driver("Ctrl"); sdk.set_driver_attribute("Translate Z")
sdk.load_driven(["Door"]); sdk.set_driven_attributes(["Rotate Z"])
sdk.key()                                       # Ctrl Z 0 → Door rotation 0
ctrl.location.z = 1; door.rotation_euler.z = 1.57
sdk.key()                                       # Ctrl Z 1 → Door rotation 90°
sdk.go_to_key(0)
```

#### SetDrivenKey.delete_key

**Synopsis:** `SetDrivenKey.delete_key(index=None)`  
**Returns:** bool

Deletes a key of the first picked driven attribute's curve (default: the key selected in the table).

| Parameter | Type | Description |
|---|---|---|
| `index` | int or None | Key index. |

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.object.empty_add(location=(0, 0, 0)); ctrl = bpy.context.object; ctrl.name = "Ctrl"
bpy.ops.mesh.primitive_cube_add(location=(3, 0, 0)); door = bpy.context.object; door.name = "Door"
sdk = qt_shell.api.set_driven_key()
sdk.load_driver("Ctrl"); sdk.set_driver_attribute("Translate Z")
sdk.load_driven(["Door"]); sdk.set_driven_attributes(["Rotate Z"])
sdk.key()                                       # Ctrl Z 0 → Door rotation 0
ctrl.location.z = 1; door.rotation_euler.z = 1.57
sdk.key()                                       # Ctrl Z 1 → Door rotation 90°
sdk.delete_key(1)
```

#### SetDrivenKey.remove_drivers

**Synopsis:** `SetDrivenKey.remove_drivers()`  
**Returns:** int

Removes the drivers of the picked driven attributes; they keep their current value.

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.object.empty_add(location=(0, 0, 0)); ctrl = bpy.context.object; ctrl.name = "Ctrl"
bpy.ops.mesh.primitive_cube_add(location=(3, 0, 0)); door = bpy.context.object; door.name = "Door"
sdk = qt_shell.api.set_driven_key()
sdk.load_driver("Ctrl"); sdk.set_driver_attribute("Translate Z")
sdk.load_driven(["Door"]); sdk.set_driven_attributes(["Rotate Z"])
sdk.key()                                       # Ctrl Z 0 → Door rotation 0
ctrl.location.z = 1; door.rotation_euler.z = 1.57
sdk.key()                                       # Ctrl Z 1 → Door rotation 90°
sdk.remove_drivers()
```

#### SetDrivenKey.select_in_scene

**Synopsis:** `SetDrivenKey.select_in_scene(which="driver")`  
**Returns:** None

Selects the driver or the driven objects / bones.

| Parameter | Type | Description |
|---|---|---|
| `which` | str | driver or driven. |

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.object.empty_add(location=(0, 0, 0)); ctrl = bpy.context.object; ctrl.name = "Ctrl"
bpy.ops.mesh.primitive_cube_add(location=(3, 0, 0)); door = bpy.context.object; door.name = "Door"
sdk = qt_shell.api.set_driven_key()
sdk.load_driver("Ctrl"); sdk.set_driver_attribute("Translate Z")
sdk.load_driven(["Door"]); sdk.set_driven_attributes(["Rotate Z"])
sdk.key()                                       # Ctrl Z 0 → Door rotation 0
ctrl.location.z = 1; door.rotation_euler.z = 1.57
sdk.key()                                       # Ctrl Z 1 → Door rotation 90°
sdk.select_in_scene("driven")
```

### 15 Drivers

The methods below belong to the object you get with `drv = qt_shell.api.drivers()`.

| Command | Description |
|---|---|
| [`drivers`](#drivers) | The Drivers editor: every driver / driven key of the scene – what drives what, its keys and curve (Window → Drivers, Timeline → Keying → Drivers…). |
| [`DriversEditor.refresh`](#driverseditorrefresh) | Reads the drivers again. |
| [`DriversEditor.set_only_selected`](#driverseditorset_only_selected) | Only the drivers of the selected objects (their data, shape keys, materials) or of every object of the scene. |
| [`DriversEditor.set_filter`](#driverseditorset_filter) | Shows only drivers whose driven attribute, owner or driver contains text. |
| [`DriversEditor.entries_info`](#driverseditorentries_info) | The listed drivers: owner, attribute, path, index, driver (what drives it), keys (driven keys), state (OK / invalid / muted). |
| [`DriversEditor.pick`](#driverseditorpick) | Picks a driver by its labels as listed. |
| [`DriversEditor.insert_key`](#driverseditorinsert_key) | Adds a driven key at driver value x; y = driven value (default: the curve's value there). |
| [`DriversEditor.move_key`](#driverseditormove_key) | Sets a key's driver value and / or driven value (display units). |
| [`DriversEditor.delete_key`](#driverseditordelete_key) | Deletes a driven key (default: the selected one). |
| [`DriversEditor.keys`](#driverseditorkeys) | The picked driver's keys (Blender units – radians). |
| [`DriversEditor.set_tangents`](#driverseditorset_tangents) | Tangents of a key (default: the selected one, all when none is selected). |
| [`DriversEditor.set_infinity`](#driverseditorset_infinity) | Before the first / after the last key (Maya's Pre / Post Infinity). |
| [`DriversEditor.set_type`](#driverseditorset_type) | The driver type. |
| [`DriversEditor.set_expression`](#driverseditorset_expression) | The expression of a Scripted Expression driver. |
| [`DriversEditor.add_variable`](#driverseditoradd_variable) | Adds a variable reading the active object. |
| [`DriversEditor.remove_variable`](#driverseditorremove_variable) | Removes a variable (default: the selected one, else the last). |
| [`DriversEditor.set_variable`](#driverseditorset_variable) | Changes a variable: name, type, target object, bone, channel (LOC_X … SCALE_AVG), space (TRANSFORM_SPACE / LOCAL_SPACE / WORLD_SPACE) or data path (Single Property). |
| [`DriversEditor.set_mute`](#driverseditorset_mute) | Mutes / unmutes the picked driver (None toggles). |
| [`DriversEditor.remove_driver`](#driverseditorremove_driver) | Removes the picked driver; the attribute keeps its value. |
| [`DriversEditor.select_in_scene`](#driverseditorselect_in_scene) | Selects the driver's object / bone (driver) or the driven one (driven). |
| [`DriversEditor.edit_in_set_driven_key`](#driverseditoredit_in_set_driven_key) | Opens Set Driven Key with this driver's source and driven attribute loaded. |
| [`DriversEditor.frame`](#driverseditorframe) | Frames the curve. |

#### drivers

**Synopsis:** `qt_shell.api.drivers(show=False)`  
**Returns:** DriversEditor or None

The Drivers editor: every driver / driven key of the scene – what drives what, its keys and curve (Window → Drivers, Timeline → Keying → Drivers…). show=True opens its dock.

| Parameter | Type | Description |
|---|---|---|
| `show` | bool | Open (raise) the dock. |

**Example** (✔ tested)

```python
import qt_shell

drv = qt_shell.api.drivers(show=True)
drv.refresh()
```

#### DriversEditor.refresh

**Synopsis:** `DriversEditor.refresh(force=False)`  
**Returns:** None

Reads the drivers again.

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.object.empty_add(location=(0, 0, 0)); ctrl = bpy.context.object; ctrl.name = "Ctrl"
bpy.ops.mesh.primitive_cube_add(location=(3, 0, 0)); door = bpy.context.object; door.name = "Door"
fc = door.driver_add("rotation_euler", 2)
v = fc.driver.variables.new(); v.type = "TRANSFORMS"
v.targets[0].id = ctrl; v.targets[0].transform_type = "LOC_Z"; v.targets[0].transform_space = "TRANSFORM_SPACE"
drv = qt_shell.api.drivers(show=True)
drv.set_only_selected(False)
drv.pick("Door", "Rotate Z")
drv.refresh(force=True)
```

#### DriversEditor.set_only_selected

**Synopsis:** `DriversEditor.set_only_selected(on=True)`  
**Returns:** None

Only the drivers of the selected objects (their data, shape keys, materials) or of every object of the scene.

| Parameter | Type | Description |
|---|---|---|
| `on` | bool | Only Selected on / off. |

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.object.empty_add(location=(0, 0, 0)); ctrl = bpy.context.object; ctrl.name = "Ctrl"
bpy.ops.mesh.primitive_cube_add(location=(3, 0, 0)); door = bpy.context.object; door.name = "Door"
fc = door.driver_add("rotation_euler", 2)
v = fc.driver.variables.new(); v.type = "TRANSFORMS"
v.targets[0].id = ctrl; v.targets[0].transform_type = "LOC_Z"; v.targets[0].transform_space = "TRANSFORM_SPACE"
drv = qt_shell.api.drivers(show=True)
drv.set_only_selected(False)
drv.pick("Door", "Rotate Z")
drv.set_only_selected(True)
```

#### DriversEditor.set_filter

**Synopsis:** `DriversEditor.set_filter(text="")`  
**Returns:** None

Shows only drivers whose driven attribute, owner or driver contains text.

| Parameter | Type | Description |
|---|---|---|
| `text` | str | Part of a name, e.g. "Rotate" or an object name. |

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.object.empty_add(location=(0, 0, 0)); ctrl = bpy.context.object; ctrl.name = "Ctrl"
bpy.ops.mesh.primitive_cube_add(location=(3, 0, 0)); door = bpy.context.object; door.name = "Door"
fc = door.driver_add("rotation_euler", 2)
v = fc.driver.variables.new(); v.type = "TRANSFORMS"
v.targets[0].id = ctrl; v.targets[0].transform_type = "LOC_Z"; v.targets[0].transform_space = "TRANSFORM_SPACE"
drv = qt_shell.api.drivers(show=True)
drv.set_only_selected(False)
drv.pick("Door", "Rotate Z")
drv.set_filter("Door")
```

#### DriversEditor.entries_info

**Synopsis:** `DriversEditor.entries_info()`  
**Returns:** list of dict

The listed drivers: owner, attribute, path, index, driver (what drives it), keys (driven keys), state (OK / invalid / muted).

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.object.empty_add(location=(0, 0, 0)); ctrl = bpy.context.object; ctrl.name = "Ctrl"
bpy.ops.mesh.primitive_cube_add(location=(3, 0, 0)); door = bpy.context.object; door.name = "Door"
fc = door.driver_add("rotation_euler", 2)
v = fc.driver.variables.new(); v.type = "TRANSFORMS"
v.targets[0].id = ctrl; v.targets[0].transform_type = "LOC_Z"; v.targets[0].transform_space = "TRANSFORM_SPACE"
drv = qt_shell.api.drivers(show=True)
drv.set_only_selected(False)
drv.pick("Door", "Rotate Z")
for d in drv.entries_info():
    print(d["owner"], d["attribute"], "<-", d["driver"], d["state"])
```

#### DriversEditor.pick

**Synopsis:** `DriversEditor.pick(owner, attribute)`  
**Returns:** bool

Picks a driver by its labels as listed.

| Parameter | Type | Description |
|---|---|---|
| `owner` | str | e.g. "Door", "Rig : hand.L", "Face · Shape Keys". |
| `attribute` | str | e.g. "Rotate Z", "Shape: Smile". |

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.object.empty_add(location=(0, 0, 0)); ctrl = bpy.context.object; ctrl.name = "Ctrl"
bpy.ops.mesh.primitive_cube_add(location=(3, 0, 0)); door = bpy.context.object; door.name = "Door"
fc = door.driver_add("rotation_euler", 2)
v = fc.driver.variables.new(); v.type = "TRANSFORMS"
v.targets[0].id = ctrl; v.targets[0].transform_type = "LOC_Z"; v.targets[0].transform_space = "TRANSFORM_SPACE"
drv = qt_shell.api.drivers(show=True)
drv.set_only_selected(False)
drv.pick("Door", "Rotate Z")
drv.pick("Door", "Rotate Z")
```

#### DriversEditor.insert_key

**Synopsis:** `DriversEditor.insert_key(x, y=None)`  
**Returns:** int or None

Adds a driven key at driver value x; y = driven value (default: the curve's value there). Display units: degrees for rotations. Returns the key's index.

| Parameter | Type | Description |
|---|---|---|
| `x` | float | Driver value. |
| `y` | float or None | Driven value. |

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.object.empty_add(location=(0, 0, 0)); ctrl = bpy.context.object; ctrl.name = "Ctrl"
bpy.ops.mesh.primitive_cube_add(location=(3, 0, 0)); door = bpy.context.object; door.name = "Door"
fc = door.driver_add("rotation_euler", 2)
v = fc.driver.variables.new(); v.type = "TRANSFORMS"
v.targets[0].id = ctrl; v.targets[0].transform_type = "LOC_Z"; v.targets[0].transform_space = "TRANSFORM_SPACE"
drv = qt_shell.api.drivers(show=True)
drv.set_only_selected(False)
drv.pick("Door", "Rotate Z")
drv.insert_key(0, 0)
drv.insert_key(1, 90)
print(drv.keys())
```

#### DriversEditor.move_key

**Synopsis:** `DriversEditor.move_key(index, x=None, y=None)`  
**Returns:** bool

Sets a key's driver value and / or driven value (display units).

| Parameter | Type | Description |
|---|---|---|
| `index` | int | Key index. |
| `x` | float or None | Driver value. |
| `y` | float or None | Driven value. |

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.object.empty_add(location=(0, 0, 0)); ctrl = bpy.context.object; ctrl.name = "Ctrl"
bpy.ops.mesh.primitive_cube_add(location=(3, 0, 0)); door = bpy.context.object; door.name = "Door"
fc = door.driver_add("rotation_euler", 2)
v = fc.driver.variables.new(); v.type = "TRANSFORMS"
v.targets[0].id = ctrl; v.targets[0].transform_type = "LOC_Z"; v.targets[0].transform_space = "TRANSFORM_SPACE"
drv = qt_shell.api.drivers(show=True)
drv.set_only_selected(False)
drv.pick("Door", "Rotate Z")
drv.insert_key(1, 90)
drv.move_key(0, y=45)
```

#### DriversEditor.delete_key

**Synopsis:** `DriversEditor.delete_key(index=None)`  
**Returns:** bool

Deletes a driven key (default: the selected one).

| Parameter | Type | Description |
|---|---|---|
| `index` | int or None | Key index. |

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.object.empty_add(location=(0, 0, 0)); ctrl = bpy.context.object; ctrl.name = "Ctrl"
bpy.ops.mesh.primitive_cube_add(location=(3, 0, 0)); door = bpy.context.object; door.name = "Door"
fc = door.driver_add("rotation_euler", 2)
v = fc.driver.variables.new(); v.type = "TRANSFORMS"
v.targets[0].id = ctrl; v.targets[0].transform_type = "LOC_Z"; v.targets[0].transform_space = "TRANSFORM_SPACE"
drv = qt_shell.api.drivers(show=True)
drv.set_only_selected(False)
drv.pick("Door", "Rotate Z")
drv.insert_key(1, 90)
drv.delete_key(0)
```

#### DriversEditor.keys

**Synopsis:** `DriversEditor.keys()`  
**Returns:** list of (float, float)

The picked driver's keys (Blender units – radians).

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.object.empty_add(location=(0, 0, 0)); ctrl = bpy.context.object; ctrl.name = "Ctrl"
bpy.ops.mesh.primitive_cube_add(location=(3, 0, 0)); door = bpy.context.object; door.name = "Door"
fc = door.driver_add("rotation_euler", 2)
v = fc.driver.variables.new(); v.type = "TRANSFORMS"
v.targets[0].id = ctrl; v.targets[0].transform_type = "LOC_Z"; v.targets[0].transform_space = "TRANSFORM_SPACE"
drv = qt_shell.api.drivers(show=True)
drv.set_only_selected(False)
drv.pick("Door", "Rotate Z")
print(drv.keys())
```

#### DriversEditor.set_tangents

**Synopsis:** `DriversEditor.set_tangents(tangent, index=None)`  
**Returns:** bool

Tangents of a key (default: the selected one, all when none is selected).

| Parameter | Type | Description |
|---|---|---|
| `tangent` | str | SPLINE, LINEAR, FLAT or STEPPED. |
| `index` | int or None | Key index. |

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.object.empty_add(location=(0, 0, 0)); ctrl = bpy.context.object; ctrl.name = "Ctrl"
bpy.ops.mesh.primitive_cube_add(location=(3, 0, 0)); door = bpy.context.object; door.name = "Door"
fc = door.driver_add("rotation_euler", 2)
v = fc.driver.variables.new(); v.type = "TRANSFORMS"
v.targets[0].id = ctrl; v.targets[0].transform_type = "LOC_Z"; v.targets[0].transform_space = "TRANSFORM_SPACE"
drv = qt_shell.api.drivers(show=True)
drv.set_only_selected(False)
drv.pick("Door", "Rotate Z")
drv.insert_key(0, 0); drv.insert_key(1, 90)
drv.set_tangents("LINEAR", index=0)
```

#### DriversEditor.set_infinity

**Synopsis:** `DriversEditor.set_infinity(mode)`  
**Returns:** bool

Before the first / after the last key (Maya's Pre / Post Infinity).

| Parameter | Type | Description |
|---|---|---|
| `mode` | str | CONSTANT or LINEAR. |

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.object.empty_add(location=(0, 0, 0)); ctrl = bpy.context.object; ctrl.name = "Ctrl"
bpy.ops.mesh.primitive_cube_add(location=(3, 0, 0)); door = bpy.context.object; door.name = "Door"
fc = door.driver_add("rotation_euler", 2)
v = fc.driver.variables.new(); v.type = "TRANSFORMS"
v.targets[0].id = ctrl; v.targets[0].transform_type = "LOC_Z"; v.targets[0].transform_space = "TRANSFORM_SPACE"
drv = qt_shell.api.drivers(show=True)
drv.set_only_selected(False)
drv.pick("Door", "Rotate Z")
drv.set_infinity("LINEAR")
```

#### DriversEditor.set_type

**Synopsis:** `DriversEditor.set_type(kind)`  
**Returns:** bool

The driver type.

| Parameter | Type | Description |
|---|---|---|
| `kind` | str | SUM, AVERAGE, MIN, MAX or SCRIPTED. |

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.object.empty_add(location=(0, 0, 0)); ctrl = bpy.context.object; ctrl.name = "Ctrl"
bpy.ops.mesh.primitive_cube_add(location=(3, 0, 0)); door = bpy.context.object; door.name = "Door"
fc = door.driver_add("rotation_euler", 2)
v = fc.driver.variables.new(); v.type = "TRANSFORMS"
v.targets[0].id = ctrl; v.targets[0].transform_type = "LOC_Z"; v.targets[0].transform_space = "TRANSFORM_SPACE"
drv = qt_shell.api.drivers(show=True)
drv.set_only_selected(False)
drv.pick("Door", "Rotate Z")
drv.set_type("SCRIPTED")
drv.set_expression("var * 2")
```

#### DriversEditor.set_expression

**Synopsis:** `DriversEditor.set_expression(text)`  
**Returns:** bool

The expression of a Scripted Expression driver.

| Parameter | Type | Description |
|---|---|---|
| `text` | str | Python expression with the variable names. |

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.object.empty_add(location=(0, 0, 0)); ctrl = bpy.context.object; ctrl.name = "Ctrl"
bpy.ops.mesh.primitive_cube_add(location=(3, 0, 0)); door = bpy.context.object; door.name = "Door"
fc = door.driver_add("rotation_euler", 2)
v = fc.driver.variables.new(); v.type = "TRANSFORMS"
v.targets[0].id = ctrl; v.targets[0].transform_type = "LOC_Z"; v.targets[0].transform_space = "TRANSFORM_SPACE"
drv = qt_shell.api.drivers(show=True)
drv.set_only_selected(False)
drv.pick("Door", "Rotate Z")
drv.set_type("SCRIPTED")
drv.set_expression("var * 0.5")
```

#### DriversEditor.add_variable

**Synopsis:** `DriversEditor.add_variable(kind="TRANSFORMS")`  
**Returns:** bool

Adds a variable reading the active object.

| Parameter | Type | Description |
|---|---|---|
| `kind` | str | TRANSFORMS, SINGLE_PROP, ROTATION_DIFF, LOC_DIFF. |

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.object.empty_add(location=(0, 0, 0)); ctrl = bpy.context.object; ctrl.name = "Ctrl"
bpy.ops.mesh.primitive_cube_add(location=(3, 0, 0)); door = bpy.context.object; door.name = "Door"
fc = door.driver_add("rotation_euler", 2)
v = fc.driver.variables.new(); v.type = "TRANSFORMS"
v.targets[0].id = ctrl; v.targets[0].transform_type = "LOC_Z"; v.targets[0].transform_space = "TRANSFORM_SPACE"
drv = qt_shell.api.drivers(show=True)
drv.set_only_selected(False)
drv.pick("Door", "Rotate Z")
drv.add_variable("TRANSFORMS")
```

#### DriversEditor.remove_variable

**Synopsis:** `DriversEditor.remove_variable(index=None)`  
**Returns:** bool

Removes a variable (default: the selected one, else the last).

| Parameter | Type | Description |
|---|---|---|
| `index` | int or None | Variable index. |

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.object.empty_add(location=(0, 0, 0)); ctrl = bpy.context.object; ctrl.name = "Ctrl"
bpy.ops.mesh.primitive_cube_add(location=(3, 0, 0)); door = bpy.context.object; door.name = "Door"
fc = door.driver_add("rotation_euler", 2)
v = fc.driver.variables.new(); v.type = "TRANSFORMS"
v.targets[0].id = ctrl; v.targets[0].transform_type = "LOC_Z"; v.targets[0].transform_space = "TRANSFORM_SPACE"
drv = qt_shell.api.drivers(show=True)
drv.set_only_selected(False)
drv.pick("Door", "Rotate Z")
drv.add_variable()
drv.remove_variable(1)
```

#### DriversEditor.set_variable

**Synopsis:** `DriversEditor.set_variable(index, name=None, type=None, target=None, bone=None, channel=None, space=None, path=None)`  
**Returns:** bool

Changes a variable: name, type, target object, bone, channel (LOC_X … SCALE_AVG), space (TRANSFORM_SPACE / LOCAL_SPACE / WORLD_SPACE) or data path (Single Property).

| Parameter | Type | Description |
|---|---|---|
| `index` | int | Variable index. |
| `channel` | str or None | e.g. ROT_X. |
| `space` | str or None | e.g. WORLD_SPACE. |

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.object.empty_add(location=(0, 0, 0)); ctrl = bpy.context.object; ctrl.name = "Ctrl"
bpy.ops.mesh.primitive_cube_add(location=(3, 0, 0)); door = bpy.context.object; door.name = "Door"
fc = door.driver_add("rotation_euler", 2)
v = fc.driver.variables.new(); v.type = "TRANSFORMS"
v.targets[0].id = ctrl; v.targets[0].transform_type = "LOC_Z"; v.targets[0].transform_space = "TRANSFORM_SPACE"
drv = qt_shell.api.drivers(show=True)
drv.set_only_selected(False)
drv.pick("Door", "Rotate Z")
drv.set_variable(0, channel="LOC_X")
```

#### DriversEditor.set_mute

**Synopsis:** `DriversEditor.set_mute(on=None)`  
**Returns:** bool

Mutes / unmutes the picked driver (None toggles).

| Parameter | Type | Description |
|---|---|---|
| `on` | bool or None | Mute. |

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.object.empty_add(location=(0, 0, 0)); ctrl = bpy.context.object; ctrl.name = "Ctrl"
bpy.ops.mesh.primitive_cube_add(location=(3, 0, 0)); door = bpy.context.object; door.name = "Door"
fc = door.driver_add("rotation_euler", 2)
v = fc.driver.variables.new(); v.type = "TRANSFORMS"
v.targets[0].id = ctrl; v.targets[0].transform_type = "LOC_Z"; v.targets[0].transform_space = "TRANSFORM_SPACE"
drv = qt_shell.api.drivers(show=True)
drv.set_only_selected(False)
drv.pick("Door", "Rotate Z")
drv.set_mute(True)
drv.set_mute(False)
```

#### DriversEditor.remove_driver

**Synopsis:** `DriversEditor.remove_driver()`  
**Returns:** bool

Removes the picked driver; the attribute keeps its value.

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.object.empty_add(location=(0, 0, 0)); ctrl = bpy.context.object; ctrl.name = "Ctrl"
bpy.ops.mesh.primitive_cube_add(location=(3, 0, 0)); door = bpy.context.object; door.name = "Door"
fc = door.driver_add("rotation_euler", 2)
v = fc.driver.variables.new(); v.type = "TRANSFORMS"
v.targets[0].id = ctrl; v.targets[0].transform_type = "LOC_Z"; v.targets[0].transform_space = "TRANSFORM_SPACE"
drv = qt_shell.api.drivers(show=True)
drv.set_only_selected(False)
drv.pick("Door", "Rotate Z")
drv.remove_driver()
```

#### DriversEditor.select_in_scene

**Synopsis:** `DriversEditor.select_in_scene(which="driver")`  
**Returns:** int

Selects the driver's object / bone (driver) or the driven one (driven).

| Parameter | Type | Description |
|---|---|---|
| `which` | str | driver or driven. |

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.object.empty_add(location=(0, 0, 0)); ctrl = bpy.context.object; ctrl.name = "Ctrl"
bpy.ops.mesh.primitive_cube_add(location=(3, 0, 0)); door = bpy.context.object; door.name = "Door"
fc = door.driver_add("rotation_euler", 2)
v = fc.driver.variables.new(); v.type = "TRANSFORMS"
v.targets[0].id = ctrl; v.targets[0].transform_type = "LOC_Z"; v.targets[0].transform_space = "TRANSFORM_SPACE"
drv = qt_shell.api.drivers(show=True)
drv.set_only_selected(False)
drv.pick("Door", "Rotate Z")
drv.select_in_scene("driver")
```

#### DriversEditor.edit_in_set_driven_key

**Synopsis:** `DriversEditor.edit_in_set_driven_key()`  
**Returns:** SetDrivenKey or None

Opens Set Driven Key with this driver's source and driven attribute loaded.

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.object.empty_add(location=(0, 0, 0)); ctrl = bpy.context.object; ctrl.name = "Ctrl"
bpy.ops.mesh.primitive_cube_add(location=(3, 0, 0)); door = bpy.context.object; door.name = "Door"
fc = door.driver_add("rotation_euler", 2)
v = fc.driver.variables.new(); v.type = "TRANSFORMS"
v.targets[0].id = ctrl; v.targets[0].transform_type = "LOC_Z"; v.targets[0].transform_space = "TRANSFORM_SPACE"
drv = qt_shell.api.drivers(show=True)
drv.set_only_selected(False)
drv.pick("Door", "Rotate Z")
sdk = drv.edit_in_set_driven_key()
sdk.close()
```

#### DriversEditor.frame

**Synopsis:** `DriversEditor.frame()`  
**Returns:** None

Frames the curve.

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.object.empty_add(location=(0, 0, 0)); ctrl = bpy.context.object; ctrl.name = "Ctrl"
bpy.ops.mesh.primitive_cube_add(location=(3, 0, 0)); door = bpy.context.object; door.name = "Door"
fc = door.driver_add("rotation_euler", 2)
v = fc.driver.variables.new(); v.type = "TRANSFORMS"
v.targets[0].id = ctrl; v.targets[0].transform_type = "LOC_Z"; v.targets[0].transform_space = "TRANSFORM_SPACE"
drv = qt_shell.api.drivers(show=True)
drv.set_only_selected(False)
drv.pick("Door", "Rotate Z")
drv.frame()
```

### 15 Nonlinear Animation

The methods below belong to the object you get with `nla = qt_shell.api.nla()`.

| Command | Description |
|---|---|
| [`nla`](#nla) | The Nonlinear Animation editor – Blender's NLA with Maya's Time Editor feel: actions as clips on tracks, blending, looping, animation layers (Window → Nonlinear Animation, Timeline → Keying). |
| [`NlaEditor.refresh`](#nlaeditorrefresh) | Reads the tracks and clips again. |
| [`NlaEditor.set_only_selected`](#nlaeditorset_only_selected) | Selected objects only, or every animated object of the scene. |
| [`NlaEditor.owners_info`](#nlaeditorowners_info) | The listed objects with their active action, tweak state and tracks with their clips (name, action, start, end, action range, scale, repeat, blend in / out, blend type, extrapolation, mute, select, type). |
| [`NlaEditor.push_down`](#nlaeditorpush_down) | Makes the active action a clip on a new top track (Blender's Push Down); owner = object name, default: every listed object with an action. |
| [`NlaEditor.add_track`](#nlaeditoradd_track) | Adds a track above the picked one (or on top). |
| [`NlaEditor.add_clip`](#nlaeditoradd_clip) | Adds an action as a clip at frame (default: the current frame) on track (default: the picked one if there is room, else a new track). |
| [`NlaEditor.add_layer`](#nlaeditoradd_layer) | Maya's Animation Layer: a new top track with an empty action over the scene range (blend Add), opened in tweak mode so new keys go into it. |
| [`NlaEditor.select`](#nlaeditorselect) | Selects a clip (the picked one in the panel). |
| [`NlaEditor.pick_track`](#nlaeditorpick_track) | Selects a track and makes it the active one (what a click on the track's row does); add = Shift: toggles it and keeps the other tracks. |
| [`NlaEditor.selected_tracks`](#nlaeditorselected_tracks) | (owner, track) of the selected tracks. |
| [`NlaEditor.selected`](#nlaeditorselected) | (owner, track, clip) of the selected clips. |
| [`NlaEditor.set_strip`](#nlaeditorset_strip) | Sets clip properties: name, action, frame_start (moves it), frame_end, action_frame_start, action_frame_end, scale, repeat, blend_in, blend_out, use_auto_blend, blend_type, extrapolation, influence, use_reverse, use_sync_length, mute. |
| [`NlaEditor.set_selected`](#nlaeditorset_selected) | Sets properties (see set_strip) on every selected clip. |
| [`NlaEditor.move_selected`](#nlaeditormove_selected) | Moves the selected clips by frames, and by tracks down (+) / up (−) on screen within their object. |
| [`NlaEditor.edge_edit`](#nlaeditoredge_edit) | What dragging a clip edge does: how = trim (the played part of the action), scale or repeat (loop); side = left / right. |
| [`NlaEditor.set_track`](#nlaeditorset_track) | Renames / mutes / solos / locks a track (default: the picked track). |
| [`NlaEditor.set_action`](#nlaeditorset_action) | Sets the active action of owner ('' = none). |
| [`NlaEditor.set_action_props`](#nlaeditorset_action_props) | The active action's blend mode / influence, and whether the tracks are evaluated (use_nla) – of owner (default: the picked object). |
| [`NlaEditor.tweak`](#nlaeditortweak) | True: edit the picked clip's action (Blender's tweak mode – keys go into it); False: stop. |
| [`NlaEditor.split_selected`](#nlaeditorsplit_selected) | Splits the selected clips at the current frame. |
| [`NlaEditor.duplicate_selected`](#nlaeditorduplicate_selected) | Duplicates the selected clips. |
| [`NlaEditor.mute_selected`](#nlaeditormute_selected) | Mutes (True) / unmutes (False) the selected clips; None toggles. |
| [`NlaEditor.sync_length`](#nlaeditorsync_length) | Updates the selected clips' action range to their action's keys. |
| [`NlaEditor.only_own_range`](#nlaeditoronly_own_range) | Every clip above the bottom track plays only in its own frames (Extrapolation Nothing), like Maya's Time Editor. |
| [`NlaEditor.nla_op`](#nlaeditornla_op) | Runs Blender's bpy.ops.nla.<name> on the selected clips (apply_scale, clear_scale, snap, transition_add, meta_add, swap …), then an undo step. |
| [`NlaEditor.delete_selected`](#nlaeditordelete_selected) | Deletes the selected clips (or the picked empty track). |
| [`NlaEditor.frame_all`](#nlaeditorframe_all) | Frames every clip. |

#### nla

**Synopsis:** `qt_shell.api.nla(show=False)`  
**Returns:** NlaEditor or None

The Nonlinear Animation editor – Blender's NLA with Maya's Time Editor feel: actions as clips on tracks, blending, looping, animation layers (Window → Nonlinear Animation, Timeline → Keying). show=True opens it.

| Parameter | Type | Description |
|---|---|---|
| `show` | bool | Open (raise) the dock. |

**Example** (✔ tested)

```python
import qt_shell

nla = qt_shell.api.nla(show=True)
nla.refresh()
```

#### NlaEditor.refresh

**Synopsis:** `NlaEditor.refresh(force=False)`  
**Returns:** None

Reads the tracks and clips again.

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.mesh.primitive_cube_add(); ob = bpy.context.object; box = ob.name
ob.location.x = 0; ob.keyframe_insert("location", frame=1)
ob.location.x = 5; ob.keyframe_insert("location", frame=24)
act = ob.animation_data.action.name
nla = qt_shell.api.nla(show=True)
nla.refresh()
nla.refresh(force=True)
```

#### NlaEditor.set_only_selected

**Synopsis:** `NlaEditor.set_only_selected(on=True)`  
**Returns:** None

Selected objects only, or every animated object of the scene.

| Parameter | Type | Description |
|---|---|---|
| `on` | bool | Only Selected. |

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.mesh.primitive_cube_add(); ob = bpy.context.object; box = ob.name
ob.location.x = 0; ob.keyframe_insert("location", frame=1)
ob.location.x = 5; ob.keyframe_insert("location", frame=24)
act = ob.animation_data.action.name
nla = qt_shell.api.nla(show=True)
nla.refresh()
nla.set_only_selected(True)
```

#### NlaEditor.owners_info

**Synopsis:** `NlaEditor.owners_info()`  
**Returns:** list of dict

The listed objects with their active action, tweak state and tracks with their clips (name, action, start, end, action range, scale, repeat, blend in / out, blend type, extrapolation, mute, select, type).

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.mesh.primitive_cube_add(); ob = bpy.context.object; box = ob.name
ob.location.x = 0; ob.keyframe_insert("location", frame=1)
ob.location.x = 5; ob.keyframe_insert("location", frame=24)
act = ob.animation_data.action.name
nla = qt_shell.api.nla(show=True)
nla.refresh()
for o in nla.owners_info():
    print(o['owner'], o['action'], [t['name'] for t in o['tracks']])
```

#### NlaEditor.push_down

**Synopsis:** `NlaEditor.push_down(owner=None)`  
**Returns:** int

Makes the active action a clip on a new top track (Blender's Push Down); owner = object name, default: every listed object with an action. Returns how many.

| Parameter | Type | Description |
|---|---|---|
| `owner` | str or None | Object name / owner label. |

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.mesh.primitive_cube_add(); ob = bpy.context.object; box = ob.name
ob.location.x = 0; ob.keyframe_insert("location", frame=1)
ob.location.x = 5; ob.keyframe_insert("location", frame=24)
act = ob.animation_data.action.name
nla = qt_shell.api.nla(show=True)
nla.refresh()
nla.push_down(box)
```

#### NlaEditor.add_track

**Synopsis:** `NlaEditor.add_track(owner=None, name=None)`  
**Returns:** str

Adds a track above the picked one (or on top). Returns its name.

| Parameter | Type | Description |
|---|---|---|
| `owner` | str or None | Object name. |
| `name` | str or None | Track name. |

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.mesh.primitive_cube_add(); ob = bpy.context.object; box = ob.name
ob.location.x = 0; ob.keyframe_insert("location", frame=1)
ob.location.x = 5; ob.keyframe_insert("location", frame=24)
act = ob.animation_data.action.name
nla = qt_shell.api.nla(show=True)
nla.refresh()
nla.add_track(box, 'Extra')
```

#### NlaEditor.add_clip

**Synopsis:** `NlaEditor.add_clip(owner=None, action=None, frame=None, track=None)`  
**Returns:** str

Adds an action as a clip at frame (default: the current frame) on track (default: the picked one if there is room, else a new track). Returns the clip name.

| Parameter | Type | Description |
|---|---|---|
| `owner` | str | Object name. |
| `action` | str | Action name. |
| `frame` | float or None | Start frame. |
| `track` | str or None | Track name. |

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.mesh.primitive_cube_add(); ob = bpy.context.object; box = ob.name
ob.location.x = 0; ob.keyframe_insert("location", frame=1)
ob.location.x = 5; ob.keyframe_insert("location", frame=24)
act = ob.animation_data.action.name
nla = qt_shell.api.nla(show=True)
nla.refresh()
nla.push_down(box)
nla.add_clip(box, act, frame=40)
```

#### NlaEditor.add_layer

**Synopsis:** `NlaEditor.add_layer(owner=None, blend='ADD')`  
**Returns:** str

Maya's Animation Layer: a new top track with an empty action over the scene range (blend Add), opened in tweak mode so new keys go into it. The active action is pushed down first. Returns the clip name.

| Parameter | Type | Description |
|---|---|---|
| `owner` | str or None | Object name. |
| `blend` | str | ADD, COMBINE, REPLACE, SUBTRACT, MULTIPLY. |

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.mesh.primitive_cube_add(); ob = bpy.context.object; box = ob.name
ob.location.x = 0; ob.keyframe_insert("location", frame=1)
ob.location.x = 5; ob.keyframe_insert("location", frame=24)
act = ob.animation_data.action.name
nla = qt_shell.api.nla(show=True)
nla.refresh()
nla.add_layer(box)
nla.tweak(False)
```

#### NlaEditor.select

**Synopsis:** `NlaEditor.select(owner, track, strip, add=False, toggle=False)`  
**Returns:** bool

Selects a clip (the picked one in the panel).

| Parameter | Type | Description |
|---|---|---|
| `owner` | str | Owner label as listed. |
| `track` | str | Track name. |
| `strip` | str | Clip name. |
| `add` | bool | Keep the other selected clips. |

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.mesh.primitive_cube_add(); ob = bpy.context.object; box = ob.name
ob.location.x = 0; ob.keyframe_insert("location", frame=1)
ob.location.x = 5; ob.keyframe_insert("location", frame=24)
act = ob.animation_data.action.name
nla = qt_shell.api.nla(show=True)
nla.refresh()
nla.push_down(box)
clip = nla.owners_info()[0]['tracks'][0]['clips'][0]['name']
track = nla.owners_info()[0]['tracks'][0]['name']
nla.select(box, track, clip)
print(nla.selected())
```

#### NlaEditor.pick_track

**Synopsis:** `NlaEditor.pick_track(owner, track, add=False)`  
**Returns:** bool

Selects a track and makes it the active one (what a click on the track's row does); add = Shift: toggles it and keeps the other tracks.

| Parameter | Type | Description |
|---|---|---|
| `owner` | str | Owner label. |
| `track` | str | Track name. |
| `add` | bool | Keep the other selected tracks. |

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.mesh.primitive_cube_add(); ob = bpy.context.object; box = ob.name
ob.location.x = 0; ob.keyframe_insert("location", frame=1)
ob.location.x = 5; ob.keyframe_insert("location", frame=24)
act = ob.animation_data.action.name
nla = qt_shell.api.nla(show=True)
nla.refresh()
nla.push_down(box)
nla.pick_track(box, nla.owners_info()[0]['tracks'][0]['name'])
print(nla.selected_tracks())
```

#### NlaEditor.selected_tracks

**Synopsis:** `NlaEditor.selected_tracks()`  
**Returns:** list of (str, str)

(owner, track) of the selected tracks.

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.mesh.primitive_cube_add(); ob = bpy.context.object; box = ob.name
ob.location.x = 0; ob.keyframe_insert("location", frame=1)
ob.location.x = 5; ob.keyframe_insert("location", frame=24)
act = ob.animation_data.action.name
nla = qt_shell.api.nla(show=True)
nla.refresh()
nla.push_down(box)
print(nla.selected_tracks())
```

#### NlaEditor.selected

**Synopsis:** `NlaEditor.selected()`  
**Returns:** list of (str, str, str)

(owner, track, clip) of the selected clips.

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.mesh.primitive_cube_add(); ob = bpy.context.object; box = ob.name
ob.location.x = 0; ob.keyframe_insert("location", frame=1)
ob.location.x = 5; ob.keyframe_insert("location", frame=24)
act = ob.animation_data.action.name
nla = qt_shell.api.nla(show=True)
nla.refresh()
nla.push_down(box)
clip = nla.owners_info()[0]['tracks'][0]['clips'][0]['name']
track = nla.owners_info()[0]['tracks'][0]['name']
nla.select(box, track, clip)
print(nla.selected())
```

#### NlaEditor.set_strip

**Synopsis:** `NlaEditor.set_strip(owner=None, track=None, strip=None, **props)`  
**Returns:** bool

Sets clip properties: name, action, frame_start (moves it), frame_end, action_frame_start, action_frame_end, scale, repeat, blend_in, blend_out, use_auto_blend, blend_type, extrapolation, influence, use_reverse, use_sync_length, mute.

| Parameter | Type | Description |
|---|---|---|
| `props` | keywords | Clip properties. |

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.mesh.primitive_cube_add(); ob = bpy.context.object; box = ob.name
ob.location.x = 0; ob.keyframe_insert("location", frame=1)
ob.location.x = 5; ob.keyframe_insert("location", frame=24)
act = ob.animation_data.action.name
nla = qt_shell.api.nla(show=True)
nla.refresh()
nla.push_down(box)
clip = nla.owners_info()[0]['tracks'][0]['clips'][0]['name']
track = nla.owners_info()[0]['tracks'][0]['name']
nla.select(box, track, clip)
nla.set_strip(box, track, clip, repeat=2, blend_in=4)
```

#### NlaEditor.set_selected

**Synopsis:** `NlaEditor.set_selected(**props)`  
**Returns:** int

Sets properties (see set_strip) on every selected clip.

| Parameter | Type | Description |
|---|---|---|
| `props` | keywords | Clip properties. |

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.mesh.primitive_cube_add(); ob = bpy.context.object; box = ob.name
ob.location.x = 0; ob.keyframe_insert("location", frame=1)
ob.location.x = 5; ob.keyframe_insert("location", frame=24)
act = ob.animation_data.action.name
nla = qt_shell.api.nla(show=True)
nla.refresh()
nla.push_down(box)
clip = nla.owners_info()[0]['tracks'][0]['clips'][0]['name']
track = nla.owners_info()[0]['tracks'][0]['name']
nla.select(box, track, clip)
nla.set_selected(blend_type='ADD', scale=2.0)
```

#### NlaEditor.move_selected

**Synopsis:** `NlaEditor.move_selected(frames, tracks=0)`  
**Returns:** int

Moves the selected clips by frames, and by tracks down (+) / up (−) on screen within their object.

| Parameter | Type | Description |
|---|---|---|
| `frames` | float | Frames. |
| `tracks` | int | Tracks. |

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.mesh.primitive_cube_add(); ob = bpy.context.object; box = ob.name
ob.location.x = 0; ob.keyframe_insert("location", frame=1)
ob.location.x = 5; ob.keyframe_insert("location", frame=24)
act = ob.animation_data.action.name
nla = qt_shell.api.nla(show=True)
nla.refresh()
nla.push_down(box)
clip = nla.owners_info()[0]['tracks'][0]['clips'][0]['name']
track = nla.owners_info()[0]['tracks'][0]['name']
nla.select(box, track, clip)
nla.move_selected(10)
```

#### NlaEditor.edge_edit

**Synopsis:** `NlaEditor.edge_edit(owner, track, strip, side, how, frames)`  
**Returns:** bool

What dragging a clip edge does: how = trim (the played part of the action), scale or repeat (loop); side = left / right.

| Parameter | Type | Description |
|---|---|---|
| `side` | str | left or right. |
| `how` | str | trim, scale or repeat. |
| `frames` | float | Frames the edge moves. |

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.mesh.primitive_cube_add(); ob = bpy.context.object; box = ob.name
ob.location.x = 0; ob.keyframe_insert("location", frame=1)
ob.location.x = 5; ob.keyframe_insert("location", frame=24)
act = ob.animation_data.action.name
nla = qt_shell.api.nla(show=True)
nla.refresh()
nla.push_down(box)
clip = nla.owners_info()[0]['tracks'][0]['clips'][0]['name']
track = nla.owners_info()[0]['tracks'][0]['name']
nla.select(box, track, clip)
nla.edge_edit(box, track, clip, 'right', 'repeat', 23)
```

#### NlaEditor.set_track

**Synopsis:** `NlaEditor.set_track(owner=None, track=None, name=None, mute=None, solo=None, lock=None)`  
**Returns:** bool

Renames / mutes / solos / locks a track (default: the picked track). Unknown names raise LookupError with the names that exist.

| Parameter | Type | Description |
|---|---|---|
| `track` | str | Track name. |

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.mesh.primitive_cube_add(); ob = bpy.context.object; box = ob.name
ob.location.x = 0; ob.keyframe_insert("location", frame=1)
ob.location.x = 5; ob.keyframe_insert("location", frame=24)
act = ob.animation_data.action.name
nla = qt_shell.api.nla(show=True)
nla.refresh()
nla.push_down(box)
clip = nla.owners_info()[0]['tracks'][0]['clips'][0]['name']
track = nla.owners_info()[0]['tracks'][0]['name']
nla.select(box, track, clip)
nla.set_track(box, track, name='Base', solo=False)
```

#### NlaEditor.set_action

**Synopsis:** `NlaEditor.set_action(owner=None, action='')`  
**Returns:** bool

Sets the active action of owner ('' = none).

| Parameter | Type | Description |
|---|---|---|
| `action` | str | Action name or ''. |

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.mesh.primitive_cube_add(); ob = bpy.context.object; box = ob.name
ob.location.x = 0; ob.keyframe_insert("location", frame=1)
ob.location.x = 5; ob.keyframe_insert("location", frame=24)
act = ob.animation_data.action.name
nla = qt_shell.api.nla(show=True)
nla.refresh()
nla.set_action(box, '')
nla.set_action(box, act)
```

#### NlaEditor.set_action_props

**Synopsis:** `NlaEditor.set_action_props(owner=None, action_blend_type=None, action_influence=None, use_nla=None)`  
**Returns:** bool

The active action's blend mode / influence, and whether the tracks are evaluated (use_nla) – of owner (default: the picked object).

| Parameter | Type | Description |
|---|---|---|
| `action_blend_type` | str or None | REPLACE, COMBINE, ADD, SUBTRACT, MULTIPLY. |
| `action_influence` | float or None | 0 … 1. |
| `use_nla` | bool or None | NLA on. |

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.mesh.primitive_cube_add(); ob = bpy.context.object; box = ob.name
ob.location.x = 0; ob.keyframe_insert("location", frame=1)
ob.location.x = 5; ob.keyframe_insert("location", frame=24)
act = ob.animation_data.action.name
nla = qt_shell.api.nla(show=True)
nla.refresh()
nla.set_action_props(box, action_blend_type='ADD', action_influence=0.5)
```

#### NlaEditor.tweak

**Synopsis:** `NlaEditor.tweak(on=True)`  
**Returns:** bool

True: edit the picked clip's action (Blender's tweak mode – keys go into it); False: stop.

| Parameter | Type | Description |
|---|---|---|
| `on` | bool | Tweak on / off. |

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.mesh.primitive_cube_add(); ob = bpy.context.object; box = ob.name
ob.location.x = 0; ob.keyframe_insert("location", frame=1)
ob.location.x = 5; ob.keyframe_insert("location", frame=24)
act = ob.animation_data.action.name
nla = qt_shell.api.nla(show=True)
nla.refresh()
nla.push_down(box)
clip = nla.owners_info()[0]['tracks'][0]['clips'][0]['name']
track = nla.owners_info()[0]['tracks'][0]['name']
nla.select(box, track, clip)
nla.tweak(True)
nla.tweak(False)
```

#### NlaEditor.split_selected

**Synopsis:** `NlaEditor.split_selected()`  
**Returns:** bool

Splits the selected clips at the current frame.

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.mesh.primitive_cube_add(); ob = bpy.context.object; box = ob.name
ob.location.x = 0; ob.keyframe_insert("location", frame=1)
ob.location.x = 5; ob.keyframe_insert("location", frame=24)
act = ob.animation_data.action.name
nla = qt_shell.api.nla(show=True)
nla.refresh()
nla.push_down(box)
clip = nla.owners_info()[0]['tracks'][0]['clips'][0]['name']
track = nla.owners_info()[0]['tracks'][0]['name']
nla.select(box, track, clip)
bpy.context.scene.frame_set(12)
nla.split_selected()
```

#### NlaEditor.duplicate_selected

**Synopsis:** `NlaEditor.duplicate_selected()`  
**Returns:** bool

Duplicates the selected clips.

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.mesh.primitive_cube_add(); ob = bpy.context.object; box = ob.name
ob.location.x = 0; ob.keyframe_insert("location", frame=1)
ob.location.x = 5; ob.keyframe_insert("location", frame=24)
act = ob.animation_data.action.name
nla = qt_shell.api.nla(show=True)
nla.refresh()
nla.push_down(box)
clip = nla.owners_info()[0]['tracks'][0]['clips'][0]['name']
track = nla.owners_info()[0]['tracks'][0]['name']
nla.select(box, track, clip)
nla.duplicate_selected()
```

#### NlaEditor.mute_selected

**Synopsis:** `NlaEditor.mute_selected(on=None)`  
**Returns:** int

Mutes (True) / unmutes (False) the selected clips; None toggles.

| Parameter | Type | Description |
|---|---|---|
| `on` | bool or None | Mute. |

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.mesh.primitive_cube_add(); ob = bpy.context.object; box = ob.name
ob.location.x = 0; ob.keyframe_insert("location", frame=1)
ob.location.x = 5; ob.keyframe_insert("location", frame=24)
act = ob.animation_data.action.name
nla = qt_shell.api.nla(show=True)
nla.refresh()
nla.push_down(box)
clip = nla.owners_info()[0]['tracks'][0]['clips'][0]['name']
track = nla.owners_info()[0]['tracks'][0]['name']
nla.select(box, track, clip)
nla.mute_selected(True)
nla.mute_selected(False)
```

#### NlaEditor.sync_length

**Synopsis:** `NlaEditor.sync_length()`  
**Returns:** bool

Updates the selected clips' action range to their action's keys.

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.mesh.primitive_cube_add(); ob = bpy.context.object; box = ob.name
ob.location.x = 0; ob.keyframe_insert("location", frame=1)
ob.location.x = 5; ob.keyframe_insert("location", frame=24)
act = ob.animation_data.action.name
nla = qt_shell.api.nla(show=True)
nla.refresh()
nla.push_down(box)
clip = nla.owners_info()[0]['tracks'][0]['clips'][0]['name']
track = nla.owners_info()[0]['tracks'][0]['name']
nla.select(box, track, clip)
nla.sync_length()
```

#### NlaEditor.only_own_range

**Synopsis:** `NlaEditor.only_own_range(owner=None)`  
**Returns:** int

Every clip above the bottom track plays only in its own frames (Extrapolation Nothing), like Maya's Time Editor. Blender's Hold keeps the first clip of every track holding its pose over the whole timeline, so an upper track covers every track below it. Returns how many clips changed.

| Parameter | Type | Description |
|---|---|---|
| `owner` | str or None | Object (default: all listed). |

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.mesh.primitive_cube_add(); ob = bpy.context.object; box = ob.name
ob.location.x = 0; ob.keyframe_insert("location", frame=1)
ob.location.x = 5; ob.keyframe_insert("location", frame=24)
act = ob.animation_data.action.name
nla = qt_shell.api.nla(show=True)
nla.refresh()
nla.push_down(box)
clip = nla.owners_info()[0]['tracks'][0]['clips'][0]['name']
track = nla.owners_info()[0]['tracks'][0]['name']
nla.select(box, track, clip)
nla.duplicate_selected()
nla.only_own_range()
```

#### NlaEditor.nla_op

**Synopsis:** `NlaEditor.nla_op(name, message, **props)`  
**Returns:** set

Runs Blender's bpy.ops.nla.<name> on the selected clips (apply_scale, clear_scale, snap, transition_add, meta_add, swap …), then an undo step.

| Parameter | Type | Description |
|---|---|---|
| `name` | str | Operator name. |
| `message` | str | Undo name. |

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.mesh.primitive_cube_add(); ob = bpy.context.object; box = ob.name
ob.location.x = 0; ob.keyframe_insert("location", frame=1)
ob.location.x = 5; ob.keyframe_insert("location", frame=24)
act = ob.animation_data.action.name
nla = qt_shell.api.nla(show=True)
nla.refresh()
nla.push_down(box)
clip = nla.owners_info()[0]['tracks'][0]['clips'][0]['name']
track = nla.owners_info()[0]['tracks'][0]['name']
nla.select(box, track, clip)
nla.nla_op('snap', 'Snap Clips', type='NEAREST_FRAME')
```

#### NlaEditor.delete_selected

**Synopsis:** `NlaEditor.delete_selected()`  
**Returns:** int

Deletes the selected clips (or the picked empty track).

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.mesh.primitive_cube_add(); ob = bpy.context.object; box = ob.name
ob.location.x = 0; ob.keyframe_insert("location", frame=1)
ob.location.x = 5; ob.keyframe_insert("location", frame=24)
act = ob.animation_data.action.name
nla = qt_shell.api.nla(show=True)
nla.refresh()
nla.push_down(box)
clip = nla.owners_info()[0]['tracks'][0]['clips'][0]['name']
track = nla.owners_info()[0]['tracks'][0]['name']
nla.select(box, track, clip)
nla.delete_selected()
```

#### NlaEditor.frame_all

**Synopsis:** `NlaEditor.frame_all()`  
**Returns:** None

Frames every clip.

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.mesh.primitive_cube_add(); ob = bpy.context.object; box = ob.name
ob.location.x = 0; ob.keyframe_insert("location", frame=1)
ob.location.x = 5; ob.keyframe_insert("location", frame=24)
act = ob.animation_data.action.name
nla = qt_shell.api.nla(show=True)
nla.refresh()
nla.frame_all()
```

### 15 Track Editor (motion tracking)

The methods below belong to the object you get with `te = qt_shell.api.track_editor()`.

| Command | Description |
|---|---|
| [`track_editor`](#track_editor) | The Track Editor – motion tracking like Blender's Movie Clip Editor, made simpler: a guided workflow (clip → points → track → clean → solve → scene), a frame bar that shows where fewer than 8 points are tracked, double click adds a point (Window → Track Editor…). |
| [`TrackEditor.open_clip`](#trackeditoropen_clip) | Opens a movie or an image sequence (its first file) as a Movie Clip and shows it. |
| [`TrackEditor.open_dialog`](#trackeditoropen_dialog) | A file dialog – opens the chosen movie / image sequence (as open_clip). |
| [`TrackEditor.clips`](#trackeditorclips) | Names of the Movie Clips of the file. |
| [`TrackEditor.set_clip`](#trackeditorset_clip) | Shows the Movie Clip `name` (LookupError lists the clips when there is none of that name). |
| [`TrackEditor.clip_info`](#trackeditorclip_info) | name, filepath, size, frames, frame_start, fps, solved, error of the shown clip. |
| [`TrackEditor.use_clip_frames`](#trackeditoruse_clip_frames) | The scene's frame range and fps follow the clip. |
| [`TrackEditor.set_frame`](#trackeditorset_frame) | Goes to a scene frame (kept inside the clip). |
| [`TrackEditor.step_frame`](#trackeditorstep_frame) | Moves d frames forwards / backwards. |
| [`TrackEditor.add_point`](#trackeditoradd_point) | A new point at pixel (x, y) of the clip (from the bottom left) on the current frame – selected. |
| [`TrackEditor.find_points`](#trackeditorfind_points) | Finds good points on the current frame (Blender's Detect Features); they are selected. |
| [`TrackEditor.set_quality`](#trackeditorset_quality) | Pattern / search size, motion model and match of new points and the selected ones. |
| [`TrackEditor.track`](#trackeditortrack) | Tracks the selected points from the current frame. |
| [`TrackEditor.track_both`](#trackeditortrack_both) | Tracks the selected points forwards and backwards from the current frame and comes back to it. |
| [`TrackEditor.auto_track`](#trackeditorauto_track) | Find Points + track them both ways. |
| [`TrackEditor.tracks_info`](#trackeditortracks_info) | name, frames, first, last, error, select, hide, lock, position (pixels on the current frame) of every point. |
| [`TrackEditor.track_info`](#trackeditortrack_info) | The info of one point. |
| [`TrackEditor.select`](#trackeditorselect) | Selects points by name. |
| [`TrackEditor.select_all`](#trackeditorselect_all) | Selects / deselects every visible point. |
| [`TrackEditor.selected`](#trackeditorselected) | Names of the selected points. |
| [`TrackEditor.move_selected`](#trackeditormove_selected) | Moves the selected points on the current frame (normalized clip units – a keyframe). |
| [`TrackEditor.set_track`](#trackeditorset_track) | Changes one point: name, hide, lock, pattern_size, search_size (pixels), motion_model, pattern_match, correlation_min, color=(r, g, b). |
| [`TrackEditor.set_selected`](#trackeditorset_selected) | Changes every selected point (as set_track; lock=None flips the lock). |
| [`TrackEditor.show_all`](#trackeditorshow_all) | Shows the hidden points. |
| [`TrackEditor.clear_path`](#trackeditorclear_path) | Clears the selected points' path: 'UPTO' (before the frame), 'REMAINED' (after), 'ALL'. |
| [`TrackEditor.delete_selected`](#trackeditordelete_selected) | Deletes the selected points. |
| [`TrackEditor.clean`](#trackeditorclean) | Removes points tracked on fewer frames / (after solving) with a bigger error. |
| [`TrackEditor.coverage`](#trackeditorcoverage) | {scene frame: points tracked on it} over the whole clip. |
| [`TrackEditor.weak_frames`](#trackeditorweak_frames) | Scene frames with fewer than 8 tracked points – the camera can't be solved there. |
| [`TrackEditor.set_camera`](#trackeditorset_camera) | Focal length / sensor width (mm) of the camera that shot the clip. |
| [`TrackEditor.solve`](#trackeditorsolve) | Solves the camera motion. |
| [`TrackEditor.apply_to_camera`](#trackeditorapply_to_camera) | The scene camera follows the solve (Camera Solver constraint), shows the clip as its background and gets the clip's lens, frame range and resolution. |
| [`TrackEditor.orient`](#trackeditororient) | Orients the solved scene by the selected points: 'FLOOR' / 'WALL' (3 points), 'ORIGIN' (1), 'X' / 'Y' (1). |
| [`TrackEditor.set_scale`](#trackeditorset_scale) | The two selected (solved) points are `distance` apart. |
| [`TrackEditor.to_empties`](#trackeditorto_empties) | An empty follows each selected (solved) point. |
| [`TrackEditor.play`](#trackeditorplay) | Plays the clip in the editor (stop() stops). |
| [`TrackEditor.stop`](#trackeditorstop) | Stops playing. |
| [`TrackEditor.frame_all`](#trackeditorframe_all) | Fits the whole picture into the view. |
| [`TrackEditor.set_docked`](#trackeditorset_docked) | True: a dock of the Qt Shell window; False: a separate window. |
| [`TrackEditor.refresh`](#trackeditorrefresh) | Reads the clip's points again. |

#### track_editor

**Synopsis:** `qt_shell.api.track_editor(show=False)`  
**Returns:** TrackEditor or None

The Track Editor – motion tracking like Blender's Movie Clip Editor, made simpler: a guided workflow (clip → points → track → clean → solve → scene), a frame bar that shows where fewer than 8 points are tracked, double click adds a point (Window → Track Editor…). show=True opens it.

| Parameter | Type | Description |
|---|---|---|
| `show` | bool | Open (raise) the window / dock. |

**Example** (✔ tested)

```python
import qt_shell

te = qt_shell.api.track_editor(show=True)
print(te.clips())
```

#### TrackEditor.open_clip

**Synopsis:** `TrackEditor.open_clip(filepath)`  
**Returns:** str

Opens a movie or an image sequence (its first file) as a Movie Clip and shows it. Returns the clip's name.

| Parameter | Type | Description |
|---|---|---|
| `filepath` | str | Movie (mp4, mov …) or the first file of an image sequence. |

**Example** (✔ tested)

```python
import os, tempfile, qt_shell
te = qt_shell.api.track_editor(show=True)
te.open_clip(os.path.join(tempfile.gettempdir(), "qtshell_track_test.mp4"))   # any movie / image sequence
```

#### TrackEditor.open_dialog

**Synopsis:** `TrackEditor.open_dialog()`  
**Returns:** None

A file dialog – opens the chosen movie / image sequence (as open_clip).

**Example** (not run by the test – opens a file dialog)

```python
import qt_shell

qt_shell.api.track_editor(show=True).open_dialog()
```

#### TrackEditor.clips

**Synopsis:** `TrackEditor.clips()`  
**Returns:** list of str

Names of the Movie Clips of the file.

**Example** (✔ tested)

```python
import os, tempfile, qt_shell
te = qt_shell.api.track_editor(show=True)
te.open_clip(os.path.join(tempfile.gettempdir(), "qtshell_track_test.mp4"))   # any movie / image sequence
print(te.clips())
```

#### TrackEditor.set_clip

**Synopsis:** `TrackEditor.set_clip(name)`  
**Returns:** str

Shows the Movie Clip `name` (LookupError lists the clips when there is none of that name).

| Parameter | Type | Description |
|---|---|---|
| `name` | str | Name of a Movie Clip. |

**Example** (✔ tested)

```python
import os, tempfile, qt_shell
te = qt_shell.api.track_editor(show=True)
te.open_clip(os.path.join(tempfile.gettempdir(), "qtshell_track_test.mp4"))   # any movie / image sequence
te.set_clip(te.clips()[0])
```

#### TrackEditor.clip_info

**Synopsis:** `TrackEditor.clip_info()`  
**Returns:** dict

name, filepath, size, frames, frame_start, fps, solved, error of the shown clip.

**Example** (✔ tested)

```python
import os, tempfile, qt_shell
te = qt_shell.api.track_editor(show=True)
te.open_clip(os.path.join(tempfile.gettempdir(), "qtshell_track_test.mp4"))   # any movie / image sequence
print(te.clip_info())
```

#### TrackEditor.use_clip_frames

**Synopsis:** `TrackEditor.use_clip_frames()`  
**Returns:** (int, int)

The scene's frame range and fps follow the clip. Returns (start, end).

**Example** (✔ tested)

```python
import os, tempfile, qt_shell
te = qt_shell.api.track_editor(show=True)
te.open_clip(os.path.join(tempfile.gettempdir(), "qtshell_track_test.mp4"))   # any movie / image sequence
te.use_clip_frames()
```

#### TrackEditor.set_frame

**Synopsis:** `TrackEditor.set_frame(frame)`  
**Returns:** int

Goes to a scene frame (kept inside the clip). Returns the frame.

| Parameter | Type | Description |
|---|---|---|
| `frame` | int | Scene frame. |

**Example** (✔ tested)

```python
import os, tempfile, qt_shell
te = qt_shell.api.track_editor(show=True)
te.open_clip(os.path.join(tempfile.gettempdir(), "qtshell_track_test.mp4"))   # any movie / image sequence
te.set_frame(10)
```

#### TrackEditor.step_frame

**Synopsis:** `TrackEditor.step_frame(d)`  
**Returns:** int

Moves d frames forwards / backwards.

| Parameter | Type | Description |
|---|---|---|
| `d` | int | Frames, negative = back. |

**Example** (✔ tested)

```python
import os, tempfile, qt_shell
te = qt_shell.api.track_editor(show=True)
te.open_clip(os.path.join(tempfile.gettempdir(), "qtshell_track_test.mp4"))   # any movie / image sequence
te.step_frame(1)
```

#### TrackEditor.add_point

**Synopsis:** `TrackEditor.add_point(x, y, name='')`  
**Returns:** str

A new point at pixel (x, y) of the clip (from the bottom left) on the current frame – selected. Returns its name.

| Parameter | Type | Description |
|---|---|---|
| `x, y` | float | Pixels from the bottom left. |
| `name` | str | Name (empty = Blender's Track, Track.001 …). |

**Example** (✔ tested)

```python
import os, tempfile, qt_shell
te = qt_shell.api.track_editor(show=True)
te.open_clip(os.path.join(tempfile.gettempdir(), "qtshell_track_test.mp4"))   # any movie / image sequence
name = te.add_point(480, 270)
print(te.track_info(name))
```

#### TrackEditor.find_points

**Synopsis:** `TrackEditor.find_points(amount='NORMAL')`  
**Returns:** int

Finds good points on the current frame (Blender's Detect Features); they are selected. Returns how many.

| Parameter | Type | Description |
|---|---|---|
| `amount` | str | 'FEW' / 'NORMAL' / 'MANY'. |

**Example** (✔ tested)

```python
import os, tempfile, qt_shell
te = qt_shell.api.track_editor(show=True)
te.open_clip(os.path.join(tempfile.gettempdir(), "qtshell_track_test.mp4"))   # any movie / image sequence
print(te.find_points('NORMAL'))
```

#### TrackEditor.set_quality

**Synopsis:** `TrackEditor.set_quality(preset='BALANCED')`  
**Returns:** str

Pattern / search size, motion model and match of new points and the selected ones.

| Parameter | Type | Description |
|---|---|---|
| `preset` | str | 'FAST' / 'BALANCED' / 'PRECISE'. |

**Example** (✔ tested)

```python
import os, tempfile, qt_shell
te = qt_shell.api.track_editor(show=True)
te.open_clip(os.path.join(tempfile.gettempdir(), "qtshell_track_test.mp4"))   # any movie / image sequence
te.set_quality('PRECISE')
```

#### TrackEditor.track

**Synopsis:** `TrackEditor.track(direction='FORWARD', whole=True)`  
**Returns:** int

Tracks the selected points from the current frame. Returns how many are still tracked where it stopped.

| Parameter | Type | Description |
|---|---|---|
| `direction` | str | 'FORWARD' / 'BACKWARD'. |
| `whole` | bool | False = one frame only. |

**Example** (✔ tested)

```python
import os, tempfile, qt_shell
te = qt_shell.api.track_editor(show=True)
te.open_clip(os.path.join(tempfile.gettempdir(), "qtshell_track_test.mp4"))   # any movie / image sequence
te.find_points('NORMAL')
te.track('FORWARD')
```

#### TrackEditor.track_both

**Synopsis:** `TrackEditor.track_both()`  
**Returns:** (int, int)

Tracks the selected points forwards and backwards from the current frame and comes back to it.

**Example** (✔ tested)

```python
import os, tempfile, qt_shell
te = qt_shell.api.track_editor(show=True)
te.open_clip(os.path.join(tempfile.gettempdir(), "qtshell_track_test.mp4"))   # any movie / image sequence
te.find_points('NORMAL')
te.set_frame(40)
te.track_both()
```

#### TrackEditor.auto_track

**Synopsis:** `TrackEditor.auto_track(amount=None)`  
**Returns:** int

Find Points + track them both ways. Returns the number of points.

| Parameter | Type | Description |
|---|---|---|
| `amount` | str | As find_points. |

**Example** (✔ tested)

```python
import os, tempfile, qt_shell
te = qt_shell.api.track_editor(show=True)
te.open_clip(os.path.join(tempfile.gettempdir(), "qtshell_track_test.mp4"))   # any movie / image sequence
print(te.auto_track('NORMAL'))
```

#### TrackEditor.tracks_info

**Synopsis:** `TrackEditor.tracks_info()`  
**Returns:** list of dict

name, frames, first, last, error, select, hide, lock, position (pixels on the current frame) of every point.

**Example** (✔ tested)

```python
import os, tempfile, qt_shell
te = qt_shell.api.track_editor(show=True)
te.open_clip(os.path.join(tempfile.gettempdir(), "qtshell_track_test.mp4"))   # any movie / image sequence
te.find_points('NORMAL')
for t in te.tracks_info():
    print(t['name'], t['frames'], t['position'])
```

#### TrackEditor.track_info

**Synopsis:** `TrackEditor.track_info(name)`  
**Returns:** dict

The info of one point.

| Parameter | Type | Description |
|---|---|---|
| `name` | str | Point name. |

**Example** (✔ tested)

```python
import os, tempfile, qt_shell
te = qt_shell.api.track_editor(show=True)
te.open_clip(os.path.join(tempfile.gettempdir(), "qtshell_track_test.mp4"))   # any movie / image sequence
print(te.track_info(te.add_point(100, 100)))
```

#### TrackEditor.select

**Synopsis:** `TrackEditor.select(names, add=False, toggle=False)`  
**Returns:** list of str

Selects points by name. Returns the selected names.

| Parameter | Type | Description |
|---|---|---|
| `names` | list of str | Point names. |
| `add` | bool | Keep the others. |
| `toggle` | bool | Flip them. |

**Example** (✔ tested)

```python
import os, tempfile, qt_shell
te = qt_shell.api.track_editor(show=True)
te.open_clip(os.path.join(tempfile.gettempdir(), "qtshell_track_test.mp4"))   # any movie / image sequence
te.find_points('NORMAL')
te.select([t['name'] for t in te.tracks_info()][:3])
```

#### TrackEditor.select_all

**Synopsis:** `TrackEditor.select_all(on=True)`  
**Returns:** list of str

Selects / deselects every visible point.

| Parameter | Type | Description |
|---|---|---|
| `on` | bool | Select or deselect. |

**Example** (✔ tested)

```python
import os, tempfile, qt_shell
te = qt_shell.api.track_editor(show=True)
te.open_clip(os.path.join(tempfile.gettempdir(), "qtshell_track_test.mp4"))   # any movie / image sequence
te.find_points('NORMAL')
te.select_all(False)
```

#### TrackEditor.selected

**Synopsis:** `TrackEditor.selected()`  
**Returns:** list of str

Names of the selected points.

**Example** (✔ tested)

```python
import os, tempfile, qt_shell
te = qt_shell.api.track_editor(show=True)
te.open_clip(os.path.join(tempfile.gettempdir(), "qtshell_track_test.mp4"))   # any movie / image sequence
te.find_points('NORMAL')
print(te.selected())
```

#### TrackEditor.move_selected

**Synopsis:** `TrackEditor.move_selected(du, dv)`  
**Returns:** int

Moves the selected points on the current frame (normalized clip units – a keyframe). Returns how many.

| Parameter | Type | Description |
|---|---|---|
| `du, dv` | float | Offset, 1.0 = clip width / height. |

**Example** (✔ tested)

```python
import os, tempfile, qt_shell
te = qt_shell.api.track_editor(show=True)
te.open_clip(os.path.join(tempfile.gettempdir(), "qtshell_track_test.mp4"))   # any movie / image sequence
te.add_point(200, 200)
te.move_selected(0.01, 0.0)
```

#### TrackEditor.set_track

**Synopsis:** `TrackEditor.set_track(track, **props)`  
**Returns:** str

Changes one point: name, hide, lock, pattern_size, search_size (pixels), motion_model, pattern_match, correlation_min, color=(r, g, b).

| Parameter | Type | Description |
|---|---|---|
| `track` | str | Point name. |
| `props` | keywords | The settings. |

**Example** (✔ tested)

```python
import os, tempfile, qt_shell
te = qt_shell.api.track_editor(show=True)
te.open_clip(os.path.join(tempfile.gettempdir(), "qtshell_track_test.mp4"))   # any movie / image sequence
n = te.add_point(300, 300)
te.set_track(n, name='Corner', pattern_size=31)
```

#### TrackEditor.set_selected

**Synopsis:** `TrackEditor.set_selected(**props)`  
**Returns:** int

Changes every selected point (as set_track; lock=None flips the lock). Returns how many.

**Example** (✔ tested)

```python
import os, tempfile, qt_shell
te = qt_shell.api.track_editor(show=True)
te.open_clip(os.path.join(tempfile.gettempdir(), "qtshell_track_test.mp4"))   # any movie / image sequence
te.find_points('NORMAL')
te.set_selected(search_size=121, motion_model='LocScale')
```

#### TrackEditor.show_all

**Synopsis:** `TrackEditor.show_all()`  
**Returns:** int

Shows the hidden points.

**Example** (✔ tested)

```python
import os, tempfile, qt_shell
te = qt_shell.api.track_editor(show=True)
te.open_clip(os.path.join(tempfile.gettempdir(), "qtshell_track_test.mp4"))   # any movie / image sequence
te.find_points('NORMAL')
te.set_selected(hide=True)
te.show_all()
```

#### TrackEditor.clear_path

**Synopsis:** `TrackEditor.clear_path(action='REMAINED')`  
**Returns:** bool

Clears the selected points' path: 'UPTO' (before the frame), 'REMAINED' (after), 'ALL'.

| Parameter | Type | Description |
|---|---|---|
| `action` | str | 'UPTO' / 'REMAINED' / 'ALL'. |

**Example** (✔ tested)

```python
import os, tempfile, qt_shell
te = qt_shell.api.track_editor(show=True)
te.open_clip(os.path.join(tempfile.gettempdir(), "qtshell_track_test.mp4"))   # any movie / image sequence
te.find_points('NORMAL')
te.track('FORWARD')
te.set_frame(30)
te.clear_path('REMAINED')
```

#### TrackEditor.delete_selected

**Synopsis:** `TrackEditor.delete_selected()`  
**Returns:** int

Deletes the selected points.

**Example** (✔ tested)

```python
import os, tempfile, qt_shell
te = qt_shell.api.track_editor(show=True)
te.open_clip(os.path.join(tempfile.gettempdir(), "qtshell_track_test.mp4"))   # any movie / image sequence
te.add_point(50, 50)
te.delete_selected()
```

#### TrackEditor.clean

**Synopsis:** `TrackEditor.clean(frames=10, error=0.0)`  
**Returns:** int

Removes points tracked on fewer frames / (after solving) with a bigger error. Returns how many.

| Parameter | Type | Description |
|---|---|---|
| `frames` | int | Minimum tracked frames. |
| `error` | float | Maximum error in pixels, 0 = off. |

**Example** (✔ tested)

```python
import os, tempfile, qt_shell
te = qt_shell.api.track_editor(show=True)
te.open_clip(os.path.join(tempfile.gettempdir(), "qtshell_track_test.mp4"))   # any movie / image sequence
te.find_points('NORMAL')
te.track_both()
print(te.clean(frames=10))
```

#### TrackEditor.coverage

**Synopsis:** `TrackEditor.coverage()`  
**Returns:** dict

{scene frame: points tracked on it} over the whole clip.

**Example** (✔ tested)

```python
import os, tempfile, qt_shell
te = qt_shell.api.track_editor(show=True)
te.open_clip(os.path.join(tempfile.gettempdir(), "qtshell_track_test.mp4"))   # any movie / image sequence
te.find_points('NORMAL')
te.track_both()
print(te.coverage())
```

#### TrackEditor.weak_frames

**Synopsis:** `TrackEditor.weak_frames()`  
**Returns:** list of int

Scene frames with fewer than 8 tracked points – the camera can't be solved there.

**Example** (✔ tested)

```python
import os, tempfile, qt_shell
te = qt_shell.api.track_editor(show=True)
te.open_clip(os.path.join(tempfile.gettempdir(), "qtshell_track_test.mp4"))   # any movie / image sequence
te.find_points('NORMAL')
te.track_both()
print(te.weak_frames())
```

#### TrackEditor.set_camera

**Synopsis:** `TrackEditor.set_camera(focal=None, sensor=None)`  
**Returns:** (float, float)

Focal length / sensor width (mm) of the camera that shot the clip.

| Parameter | Type | Description |
|---|---|---|
| `focal` | float | Focal length in mm. |
| `sensor` | float | Sensor width in mm. |

**Example** (✔ tested)

```python
import os, tempfile, qt_shell
te = qt_shell.api.track_editor(show=True)
te.open_clip(os.path.join(tempfile.gettempdir(), "qtshell_track_test.mp4"))   # any movie / image sequence
te.set_camera(focal=35, sensor=36)
```

#### TrackEditor.solve

**Synopsis:** `TrackEditor.solve(refine_focal=False, tripod=False)`  
**Returns:** float or None

Solves the camera motion. Returns the average error in pixels (None when it failed).

| Parameter | Type | Description |
|---|---|---|
| `refine_focal` | bool | Find the focal length too. |
| `tripod` | bool | The camera only rotated. |

**Example** (✔ tested)

```python
import os, tempfile, qt_shell
te = qt_shell.api.track_editor(show=True)
te.open_clip(os.path.join(tempfile.gettempdir(), "qtshell_track_test.mp4"))   # any movie / image sequence
te.find_points('NORMAL')
te.track_both()
print(te.solve(refine_focal=True))
```

#### TrackEditor.apply_to_camera

**Synopsis:** `TrackEditor.apply_to_camera()`  
**Returns:** str

The scene camera follows the solve (Camera Solver constraint), shows the clip as its background and gets the clip's lens, frame range and resolution. Returns the camera's name.

**Example** (✔ tested)

```python
import os, tempfile, qt_shell
te = qt_shell.api.track_editor(show=True)
te.open_clip(os.path.join(tempfile.gettempdir(), "qtshell_track_test.mp4"))   # any movie / image sequence
te.find_points('NORMAL')
te.track_both()
te.solve()
print(te.apply_to_camera())
```

#### TrackEditor.orient

**Synopsis:** `TrackEditor.orient(what='FLOOR')`  
**Returns:** bool

Orients the solved scene by the selected points: 'FLOOR' / 'WALL' (3 points), 'ORIGIN' (1), 'X' / 'Y' (1).

| Parameter | Type | Description |
|---|---|---|
| `what` | str | 'FLOOR' / 'WALL' / 'ORIGIN' / 'X' / 'Y'. |

**Example** (✔ tested)

```python
import os, tempfile, qt_shell
te = qt_shell.api.track_editor(show=True)
te.open_clip(os.path.join(tempfile.gettempdir(), "qtshell_track_test.mp4"))   # any movie / image sequence
te.find_points('NORMAL')
te.track_both()
te.solve()
te.apply_to_camera()
te.select(te.selected()[:1])
te.orient('ORIGIN')
```

#### TrackEditor.set_scale

**Synopsis:** `TrackEditor.set_scale(distance=1.0)`  
**Returns:** bool

The two selected (solved) points are `distance` apart.

| Parameter | Type | Description |
|---|---|---|
| `distance` | float | Scene units. |

**Example** (✔ tested)

```python
import os, tempfile, qt_shell
te = qt_shell.api.track_editor(show=True)
te.open_clip(os.path.join(tempfile.gettempdir(), "qtshell_track_test.mp4"))   # any movie / image sequence
te.find_points('NORMAL')
te.track_both()
te.solve()
te.apply_to_camera()
te.select(te.selected()[:2])
te.set_scale(2.0)
```

#### TrackEditor.to_empties

**Synopsis:** `TrackEditor.to_empties()`  
**Returns:** int

An empty follows each selected (solved) point. Returns how many.

**Example** (✔ tested)

```python
import os, tempfile, qt_shell
te = qt_shell.api.track_editor(show=True)
te.open_clip(os.path.join(tempfile.gettempdir(), "qtshell_track_test.mp4"))   # any movie / image sequence
te.find_points('NORMAL')
te.track_both()
te.solve()
te.apply_to_camera()
te.select(te.selected()[:2])
te.to_empties()
```

#### TrackEditor.play

**Synopsis:** `TrackEditor.play()`  
**Returns:** bool

Plays the clip in the editor (stop() stops).

**Example** (✔ tested)

```python
import os, tempfile, qt_shell
te = qt_shell.api.track_editor(show=True)
te.open_clip(os.path.join(tempfile.gettempdir(), "qtshell_track_test.mp4"))   # any movie / image sequence
te.play()
te.stop()
```

#### TrackEditor.stop

**Synopsis:** `TrackEditor.stop()`  
**Returns:** None

Stops playing.

**Example** (✔ tested)

```python
import os, tempfile, qt_shell
te = qt_shell.api.track_editor(show=True)
te.open_clip(os.path.join(tempfile.gettempdir(), "qtshell_track_test.mp4"))   # any movie / image sequence
te.stop()
```

#### TrackEditor.frame_all

**Synopsis:** `TrackEditor.frame_all()`  
**Returns:** None

Fits the whole picture into the view.

**Example** (✔ tested)

```python
import os, tempfile, qt_shell
te = qt_shell.api.track_editor(show=True)
te.open_clip(os.path.join(tempfile.gettempdir(), "qtshell_track_test.mp4"))   # any movie / image sequence
te.frame_all()
```

#### TrackEditor.set_docked

**Synopsis:** `TrackEditor.set_docked(on)`  
**Returns:** None

True: a dock of the Qt Shell window; False: a separate window.

| Parameter | Type | Description |
|---|---|---|
| `on` | bool | Dock it. |

**Example** (✔ tested)

```python
import os, tempfile, qt_shell
te = qt_shell.api.track_editor(show=True)
te.open_clip(os.path.join(tempfile.gettempdir(), "qtshell_track_test.mp4"))   # any movie / image sequence
te.set_docked(False)
```

#### TrackEditor.refresh

**Synopsis:** `TrackEditor.refresh(force=False)`  
**Returns:** None

Reads the clip's points again.

**Example** (✔ tested)

```python
import os, tempfile, qt_shell
te = qt_shell.api.track_editor(show=True)
te.open_clip(os.path.join(tempfile.gettempdir(), "qtshell_track_test.mp4"))   # any movie / image sequence
te.refresh(force=True)
```

### 15 UV editor

The methods below belong to the object you get with `uv = qt_shell.api.uv_editor()  (UVCanvas: uv.canvas)`.

| Command | Description |
|---|---|
| [`uv_editor`](#uv_editor) | The UV editor of the Qt Shell window; it works on the active mesh in Edit Mode. |
| [`UVEditor.set_mode`](#uveditorset_mode) | Component mode of the UV editor. |
| [`UVEditor.tool`](#uveditortool) | Runs any bpy.ops.uv operator on the current UV selection, in a UV editor context. |
| [`UVEditor.mesh_tool`](#uveditormesh_tool) | A projection (3D view operator) on the selected faces – all faces when none is selected. |
| [`UVEditor.unwrap`](#uveditorunwrap) | Unwraps the selected faces (all when none is selected). |
| [`UVEditor.layout_shells`](#uveditorlayout_shells) | Packs the shells into the 0–1 square (Maya: Layout). |
| [`UVEditor.move_by`](#uveditormove_by) | Moves the selected UVs. |
| [`UVEditor.rotate_by`](#uveditorrotate_by) | Rotates the selected UVs around their centre. |
| [`UVEditor.flip`](#uveditorflip) | Flips the selected UVs. |
| [`UVEditor.align`](#uveditoralign) | Aligns the selected UVs. |
| [`UVEditor.normalize`](#uveditornormalize) | Scales the selected UVs into the 0–1 square, keeping the proportions. |
| [`UVEditor.texel_get`](#uveditortexel_get) | Measures the texel density of the selected faces (px per metre) into the Texel Density field and the status bar. |
| [`UVEditor.set_texel_density`](#uveditorset_texel_density) | Scales every selected shell to value pixels per metre. |
| [`UVEditor.set_display`](#uveditorset_display) | Display options of the UV editor; checker is also drawn on the mesh in the 3D view. |
| [`UVEditor.set_image`](#uveditorset_image) | The image shown behind the UVs; None = the active material's texture. |
| [`UVCanvas.select_all`](#uvcanvasselect_all) | Selects / deselects all UVs (uv.canvas). |
| [`UVCanvas.frame_selected`](#uvcanvasframe_selected) | Fits the selected UVs into the view (uv.canvas). |

#### uv_editor

**Synopsis:** `qt_shell.api.uv_editor()`  
**Returns:** UVEditor or None

The UV editor of the Qt Shell window; it works on the active mesh in Edit Mode. Every button shows its Python line in the tooltip.

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.mesh.primitive_cube_add()
bpy.ops.object.mode_set(mode="EDIT")            # the UV editor works on the mesh in Edit Mode
uv = qt_shell.api.uv_editor()
uv.set_mode("FACE")
bpy.ops.object.mode_set(mode="OBJECT")
```

#### UVEditor.set_mode

**Synopsis:** `UVEditor.set_mode(mode)`  
**Returns:** None

Component mode of the UV editor.

| Parameter | Type | Description |
|---|---|---|
| `mode` | str | "VERT", "EDGE", "FACE" or "ISLAND" (shell). |

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.mesh.primitive_cube_add()
bpy.ops.object.mode_set(mode="EDIT")            # the UV editor works on the mesh in Edit Mode
uv = qt_shell.api.uv_editor()
uv.set_mode("ISLAND")
bpy.ops.object.mode_set(mode="OBJECT")
```

#### UVEditor.tool

**Synopsis:** `UVEditor.tool(idname, props=None)`  
**Returns:** None

Runs any bpy.ops.uv operator on the current UV selection, in a UV editor context.

| Parameter | Type | Description |
|---|---|---|
| `idname` | str | e.g. "uv.pack_islands". |
| `props` | dict | Operator properties. |

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.mesh.primitive_cube_add()
bpy.ops.object.mode_set(mode="EDIT")            # the UV editor works on the mesh in Edit Mode
uv = qt_shell.api.uv_editor()
uv.tool("uv.pack_islands", {"margin": 0.01})
bpy.ops.object.mode_set(mode="OBJECT")
```

#### UVEditor.mesh_tool

**Synopsis:** `UVEditor.mesh_tool(idname, props=None)`  
**Returns:** None

A projection (3D view operator) on the selected faces – all faces when none is selected.

| Parameter | Type | Description |
|---|---|---|
| `idname` | str | e.g. "uv.smart_project", "uv.cube_project". |
| `props` | dict | Operator properties. |

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.mesh.primitive_cube_add()
bpy.ops.object.mode_set(mode="EDIT")            # the UV editor works on the mesh in Edit Mode
uv = qt_shell.api.uv_editor()
uv.mesh_tool("uv.smart_project", {"island_margin": 0.02})
bpy.ops.object.mode_set(mode="OBJECT")
```

#### UVEditor.unwrap

**Synopsis:** `UVEditor.unwrap()`  
**Returns:** None

Unwraps the selected faces (all when none is selected).

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.mesh.primitive_cube_add()
bpy.ops.object.mode_set(mode="EDIT")            # the UV editor works on the mesh in Edit Mode
uv = qt_shell.api.uv_editor()
uv.unwrap()
bpy.ops.object.mode_set(mode="OBJECT")
```

#### UVEditor.layout_shells

**Synopsis:** `UVEditor.layout_shells()`  
**Returns:** None

Packs the shells into the 0–1 square (Maya: Layout).

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.mesh.primitive_cube_add()
bpy.ops.object.mode_set(mode="EDIT")            # the UV editor works on the mesh in Edit Mode
uv = qt_shell.api.uv_editor()
uv.layout_shells()
bpy.ops.object.mode_set(mode="OBJECT")
```

#### UVEditor.move_by

**Synopsis:** `UVEditor.move_by(du, dv)`  
**Returns:** None

Moves the selected UVs.

| Parameter | Type | Description |
|---|---|---|
| `du` | float | U offset. |
| `dv` | float | V offset. |

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.mesh.primitive_cube_add()
bpy.ops.object.mode_set(mode="EDIT")            # the UV editor works on the mesh in Edit Mode
uv = qt_shell.api.uv_editor()
uv.move_by(0.1, 0)
bpy.ops.object.mode_set(mode="OBJECT")
```

#### UVEditor.rotate_by

**Synopsis:** `UVEditor.rotate_by(deg)`  
**Returns:** None

Rotates the selected UVs around their centre.

| Parameter | Type | Description |
|---|---|---|
| `deg` | float | Degrees, counter-clockwise. |

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.mesh.primitive_cube_add()
bpy.ops.object.mode_set(mode="EDIT")            # the UV editor works on the mesh in Edit Mode
uv = qt_shell.api.uv_editor()
uv.rotate_by(90)
bpy.ops.object.mode_set(mode="OBJECT")
```

#### UVEditor.flip

**Synopsis:** `UVEditor.flip(horizontal)`  
**Returns:** None

Flips the selected UVs.

| Parameter | Type | Description |
|---|---|---|
| `horizontal` | bool | True = in U (horizontally), False = in V. |

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.mesh.primitive_cube_add()
bpy.ops.object.mode_set(mode="EDIT")            # the UV editor works on the mesh in Edit Mode
uv = qt_shell.api.uv_editor()
uv.flip(True)
bpy.ops.object.mode_set(mode="OBJECT")
```

#### UVEditor.align

**Synopsis:** `UVEditor.align(how)`  
**Returns:** None

Aligns the selected UVs.

| Parameter | Type | Description |
|---|---|---|
| `how` | str | "UMIN", "UMID", "UMAX", "VMIN", "VMID" or "VMAX". |

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.mesh.primitive_cube_add()
bpy.ops.object.mode_set(mode="EDIT")            # the UV editor works on the mesh in Edit Mode
uv = qt_shell.api.uv_editor()
uv.align("UMIN")
bpy.ops.object.mode_set(mode="OBJECT")
```

#### UVEditor.normalize

**Synopsis:** `UVEditor.normalize()`  
**Returns:** None

Scales the selected UVs into the 0–1 square, keeping the proportions.

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.mesh.primitive_cube_add()
bpy.ops.object.mode_set(mode="EDIT")            # the UV editor works on the mesh in Edit Mode
uv = qt_shell.api.uv_editor()
uv.normalize()
bpy.ops.object.mode_set(mode="OBJECT")
```

#### UVEditor.texel_get

**Synopsis:** `UVEditor.texel_get()`  
**Returns:** None

Measures the texel density of the selected faces (px per metre) into the Texel Density field and the status bar.

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.mesh.primitive_cube_add()
bpy.ops.object.mode_set(mode="EDIT")            # the UV editor works on the mesh in Edit Mode
uv = qt_shell.api.uv_editor()
uv.texel_get()
print(uv.td.value())
bpy.ops.object.mode_set(mode="OBJECT")
```

#### UVEditor.set_texel_density

**Synopsis:** `UVEditor.set_texel_density(value)`  
**Returns:** None

Scales every selected shell to value pixels per metre.

| Parameter | Type | Description |
|---|---|---|
| `value` | float | px / m (of the texture size set in the UV editor). |

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.mesh.primitive_cube_add()
bpy.ops.object.mode_set(mode="EDIT")            # the UV editor works on the mesh in Edit Mode
uv = qt_shell.api.uv_editor()
uv.set_texel_density(512)
bpy.ops.object.mode_set(mode="OBJECT")
```

#### UVEditor.set_display

**Synopsis:** `UVEditor.set_display(key, on=True)`  
**Returns:** None

Display options of the UV editor; checker is also drawn on the mesh in the 3D view.

| Parameter | Type | Description |
|---|---|---|
| `key` | str | image, dim, checker, shaded, distortion, borders or grid. |
| `on` | bool | On / off. |

**Example** (✔ tested)

```python
import qt_shell

uv = qt_shell.api.uv_editor()
uv.set_display("checker", True)
uv.set_display("checker", False)
```

#### UVEditor.set_image

**Synopsis:** `UVEditor.set_image(name=None)`  
**Returns:** None

The image shown behind the UVs; None = the active material's texture.

| Parameter | Type | Description |
|---|---|---|
| `name` | str | Image name in bpy.data.images. |

**Example** (✔ tested)

```python
import bpy, qt_shell

img = bpy.data.images.new("Grid", 1024, 1024)
img.generated_type = "UV_GRID"
uv = qt_shell.api.uv_editor()
uv.set_image("Grid")
```

#### UVCanvas.select_all

**Synopsis:** `UVCanvas.select_all(action="SELECT")`  
**Returns:** None

Selects / deselects all UVs (uv.canvas).

| Parameter | Type | Description |
|---|---|---|
| `action` | str | "SELECT", "DESELECT", "INVERT" or "TOGGLE". |

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.mesh.primitive_cube_add()
bpy.ops.object.mode_set(mode="EDIT")            # the UV editor works on the mesh in Edit Mode
uv = qt_shell.api.uv_editor()
uv.canvas.select_all("SELECT")
bpy.ops.object.mode_set(mode="OBJECT")
```

#### UVCanvas.frame_selected

**Synopsis:** `UVCanvas.frame_selected()`  
**Returns:** None

Fits the selected UVs into the view (uv.canvas).

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.mesh.primitive_cube_add()
bpy.ops.object.mode_set(mode="EDIT")            # the UV editor works on the mesh in Edit Mode
uv = qt_shell.api.uv_editor()
uv.canvas.select_all("SELECT")
uv.canvas.frame_selected()
bpy.ops.object.mode_set(mode="OBJECT")
```

### 15 Render View

The methods below belong to the object you get with `rv = qt_shell.api.render_view()`.

| Command | Description |
|---|---|
| [`render_view`](#render_view) | Qt Shell's render window (Blender's Image Editor with the Render Result). |
| [`RenderView.present`](#renderviewpresent) | Shows the Render View (F11). |
| [`RenderView.set_slot`](#renderviewset_slot) | Shows a render slot; the next render goes there (J / Alt+J cycle the slots). |
| [`RenderView.set_channel`](#renderviewset_channel) | Which channels are shown. |
| [`RenderView.passes`](#renderviewpasses) | The view layers and passes of the shown result (enabled in View Layer Properties → Passes). |
| [`RenderView.set_pass`](#renderviewset_pass) | Shows a render pass of the current view layer. |
| [`RenderView.set_layer`](#renderviewset_layer) | Shows a view layer of the result. |
| [`RenderView.zoom`](#renderviewzoom) | Zoom like View → Fractional Zoom. |
| [`RenderView.fit`](#renderviewfit) | Frame All (Home): the whole image in the view. |
| [`RenderView.save_as`](#renderviewsave_as) | Saves the render of the active slot; the format follows the extension (.png .jpg .exr .tif .webp .bmp). |
| [`RenderView.copy_to_clipboard`](#renderviewcopy_to_clipboard) | Copies the picture as shown to the clipboard. |
| [`RenderView.set_tool`](#renderviewset_tool) | Toolbar tool of the Render View (T). |
| [`RenderView.picture`](#renderviewpicture) | The picture as shown: the render plus Blue Pencil and the annotations of the active slot. |
| [`RenderView.has_drawings`](#renderviewhas_drawings) | True when Save writes the picture with drawings (burnt-in or Render View annotations). |
| [`RenderView.add_annotation`](#renderviewadd_annotation) | Adds an annotation stroke to the active slot (kept per slot for the session). |
| [`RenderView.annotations`](#renderviewannotations) | Annotation strokes of a render slot: [{"pts": [(x, y), …], "color": "#rrggbb", "width": px}, …]. |
| [`RenderView.undo_annotation`](#renderviewundo_annotation) | Removes the last annotation stroke of the active slot. |
| [`RenderView.clear_annotations`](#renderviewclear_annotations) | Removes all annotations of the active slot. |
| [`RenderView.set_annotation_style`](#renderviewset_annotation_style) | Colour and thickness of new annotation strokes. |
| [`RenderView.set_overlays`](#renderviewset_overlays) | Overlays: annotations and the render info text on the image. |
| [`RenderView.set_gizmos`](#renderviewset_gizmos) | The navigation gizmo (zoom / pan buttons) at the top right of the image. |
| [`RenderView.set_toolbar`](#renderviewset_toolbar) | The toolbar at the left (T). |

#### render_view

**Synopsis:** `qt_shell.api.render_view()`  
**Returns:** RenderView or None

Qt Shell's render window (Blender's Image Editor with the Render Result).

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.render.render()                          # a render to look at (F12 renders in the background)
rv = qt_shell.api.render_view()
rv.present()
```

#### RenderView.present

**Synopsis:** `RenderView.present()`  
**Returns:** None

Shows the Render View (F11).

**Example** (✔ tested)

```python
import qt_shell

rv = qt_shell.api.render_view()     # after a render (F12)
rv.present()
```

#### RenderView.set_slot

**Synopsis:** `RenderView.set_slot(index)`  
**Returns:** None

Shows a render slot; the next render goes there (J / Alt+J cycle the slots).

| Parameter | Type | Description |
|---|---|---|
| `index` | int | 0 = Slot 1. |

**Example** (✔ tested)

```python
import qt_shell

rv = qt_shell.api.render_view()     # after a render (F12)
rv.set_slot(1)          # Slot 2
rv.set_slot(0)
```

#### RenderView.set_channel

**Synopsis:** `RenderView.set_channel(channel)`  
**Returns:** None

Which channels are shown.

| Parameter | Type | Description |
|---|---|---|
| `channel` | str | "COLOR_ALPHA", "COLOR", "ALPHA", "RED", "GREEN" or "BLUE". |

**Example** (✔ tested)

```python
import qt_shell

rv = qt_shell.api.render_view()     # after a render (F12)
rv.set_channel("ALPHA")
rv.set_channel("COLOR_ALPHA")
```

#### RenderView.passes

**Synopsis:** `RenderView.passes()`  
**Returns:** dict {view layer: [passes]}

The view layers and passes of the shown result (enabled in View Layer Properties → Passes).

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.render.render()                          # a render to look at (F12 renders in the background)
rv = qt_shell.api.render_view()
print(rv.passes())        # {"ViewLayer": ["Combined", "Depth", …]}
```

#### RenderView.set_pass

**Synopsis:** `RenderView.set_pass(pas)`  
**Returns:** None

Shows a render pass of the current view layer.

| Parameter | Type | Description |
|---|---|---|
| `pas` | str | Pass name, e.g. "Depth". |

**Example** (✔ tested)

```python
import qt_shell

rv = qt_shell.api.render_view()     # after a render (F12)
rv.set_pass("Combined")
```

#### RenderView.set_layer

**Synopsis:** `RenderView.set_layer(layer)`  
**Returns:** None

Shows a view layer of the result.

| Parameter | Type | Description |
|---|---|---|
| `layer` | str | View layer name. |

**Example** (✔ tested)

```python
import bpy, qt_shell

rv = qt_shell.api.render_view()     # after a render (F12)
rv.set_layer(bpy.context.view_layer.name)
```

#### RenderView.zoom

**Synopsis:** `RenderView.zoom(ratio)`  
**Returns:** None

Zoom like View → Fractional Zoom.

| Parameter | Type | Description |
|---|---|---|
| `ratio` | float | 1 = 1:1, 2 = 2:1, 0.5 = 1:2 … |

**Example** (✔ tested)

```python
import qt_shell

rv = qt_shell.api.render_view()     # after a render (F12)
rv.zoom(1)
```

#### RenderView.fit

**Synopsis:** `RenderView.fit()`  
**Returns:** None

Frame All (Home): the whole image in the view.

**Example** (✔ tested)

```python
import qt_shell

rv = qt_shell.api.render_view()     # after a render (F12)
rv.fit()
```

#### RenderView.save_as

**Synopsis:** `RenderView.save_as(path=None, copy=False)`  
**Returns:** bool

Saves the render of the active slot; the format follows the extension (.png .jpg .exr .tif .webp .bmp). A picture with drawings is saved as shown. Without a path a file dialog asks.

| Parameter | Type | Description |
|---|---|---|
| `path` | str | The file. |
| `copy` | bool | Save a copy (keep the image's own path). |

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.render.render()                          # a render to look at (F12 renders in the background)
rv = qt_shell.api.render_view()
rv.save_as("C:/out/frame.png")
```

#### RenderView.copy_to_clipboard

**Synopsis:** `RenderView.copy_to_clipboard()`  
**Returns:** None

Copies the picture as shown to the clipboard.

**Example** (✔ tested)

```python
import qt_shell

rv = qt_shell.api.render_view()     # after a render (F12)
rv.copy_to_clipboard()
```

#### RenderView.set_tool

**Synopsis:** `RenderView.set_tool(tool, variant=None)`  
**Returns:** None

Toolbar tool of the Render View (T).

| Parameter | Type | Description |
|---|---|---|
| `tool` | str | "SAMPLE", "ANNOTATE" or "BLUE_PENCIL". |
| `variant` | str | ANNOTATE: FREEHAND, LINE, POLYGON, ERASER · BLUE_PENCIL: PENCIL, BRUSH, ERASER, TEXT, LINE, ARROW, ELLIPSE, RECT, TRANSFORM. |

**Example** (✔ tested)

```python
import qt_shell

rv = qt_shell.api.render_view()     # after a render (F12)
rv.set_tool("ANNOTATE", "LINE")
rv.set_tool("SAMPLE")
```

#### RenderView.picture

**Synopsis:** `RenderView.picture()`  
**Returns:** QImage or None

The picture as shown: the render plus Blue Pencil and the annotations of the active slot.

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.render.render()                          # a render to look at (F12 renders in the background)
rv = qt_shell.api.render_view()
img = rv.picture()
print(img.width(), img.height())
```

#### RenderView.has_drawings

**Synopsis:** `RenderView.has_drawings()`  
**Returns:** bool

True when Save writes the picture with drawings (burnt-in or Render View annotations).

**Example** (✔ tested)

```python
import qt_shell

rv = qt_shell.api.render_view()     # after a render (F12)
print(rv.has_drawings())
```

#### RenderView.add_annotation

**Synopsis:** `RenderView.add_annotation(points, color=None, width=None)`  
**Returns:** None

Adds an annotation stroke to the active slot (kept per slot for the session).

| Parameter | Type | Description |
|---|---|---|
| `points` | list of (x, y) | Image pixels from the top-left corner. |
| `color` | str | "#rrggbb"; default the current style. |
| `width` | int | Thickness in px. |

**Example** (✔ tested)

```python
import bpy, qt_shell

bpy.ops.render.render()                          # a render to look at (F12 renders in the background)
rv = qt_shell.api.render_view()
rv.add_annotation([(10, 10), (200, 120)], color="#ff4040", width=4)
```

#### RenderView.annotations

**Synopsis:** `RenderView.annotations(slot=None)`  
**Returns:** list of dict

Annotation strokes of a render slot: [{"pts": [(x, y), …], "color": "#rrggbb", "width": px}, …].

| Parameter | Type | Description |
|---|---|---|
| `slot` | int | Default: the active slot. |

**Example** (✔ tested)

```python
import qt_shell

rv = qt_shell.api.render_view()     # after a render (F12)
for st in rv.annotations():
    print(st["color"], len(st["pts"]))
```

#### RenderView.undo_annotation

**Synopsis:** `RenderView.undo_annotation()`  
**Returns:** bool

Removes the last annotation stroke of the active slot. False when there is none.

**Example** (✔ tested)

```python
import qt_shell

rv = qt_shell.api.render_view()     # after a render (F12)
rv.undo_annotation()
```

#### RenderView.clear_annotations

**Synopsis:** `RenderView.clear_annotations()`  
**Returns:** None

Removes all annotations of the active slot.

**Example** (✔ tested)

```python
import qt_shell

rv = qt_shell.api.render_view()     # after a render (F12)
rv.clear_annotations()
```

#### RenderView.set_annotation_style

**Synopsis:** `RenderView.set_annotation_style(color=None, width=None)`  
**Returns:** None

Colour and thickness of new annotation strokes.

| Parameter | Type | Description |
|---|---|---|
| `color` | str | "#rrggbb". |
| `width` | int | px. |

**Example** (✔ tested)

```python
import qt_shell

rv = qt_shell.api.render_view()     # after a render (F12)
rv.set_annotation_style(color="#619bc7", width=3)
```

#### RenderView.set_overlays

**Synopsis:** `RenderView.set_overlays(on)`  
**Returns:** None

Overlays: annotations and the render info text on the image.

| Parameter | Type | Description |
|---|---|---|
| `on` | bool | Shown. |

**Example** (✔ tested)

```python
import qt_shell

rv = qt_shell.api.render_view()     # after a render (F12)
rv.set_overlays(False)
rv.set_overlays(True)
```

#### RenderView.set_gizmos

**Synopsis:** `RenderView.set_gizmos(on)`  
**Returns:** None

The navigation gizmo (zoom / pan buttons) at the top right of the image.

| Parameter | Type | Description |
|---|---|---|
| `on` | bool | Shown. |

**Example** (✔ tested)

```python
import qt_shell

rv = qt_shell.api.render_view()     # after a render (F12)
rv.set_gizmos(True)
```

#### RenderView.set_toolbar

**Synopsis:** `RenderView.set_toolbar(on)`  
**Returns:** None

The toolbar at the left (T).

| Parameter | Type | Description |
|---|---|---|
| `on` | bool | Shown. |

**Example** (✔ tested)

```python
import qt_shell

rv = qt_shell.api.render_view()     # after a render (F12)
rv.set_toolbar(True)
```

### 15 Animation Player

The methods below belong to the object you get with `player = qt_shell.api.main_window().anim_player`.

| Command | Description |
|---|---|
| [`AnimPlayer.set_blue_pencil`](#animplayerset_blue_pencil) | Blue Pencil on the frame shown in the Animation Player (Render → View Animation, Ctrl+F11); strokes go to the player's own layers (space ANIM). |
| [`AnimPlayer.export_animation`](#animplayerexport_animation) | Saves the frames played. |

#### AnimPlayer.set_blue_pencil

**Synopsis:** `AnimPlayer.set_blue_pencil(on)`  
**Returns:** None

Blue Pencil on the frame shown in the Animation Player (Render → View Animation, Ctrl+F11); strokes go to the player's own layers (space ANIM).

| Parameter | Type | Description |
|---|---|---|
| `on` | bool | Drawing on / off. |

**Example** (not run by the test – needs rendered frames in the Animation Player)

```python
import qt_shell.api as qs

player = qs.main_window().anim_player          # open it with Render → View Animation first
player.set_blue_pencil(True)
```

#### AnimPlayer.export_animation

**Synopsis:** `AnimPlayer.export_animation(path=None, kind=None, start=None, end=None, blue_pencil=None)`  
**Returns:** int – frames saved

Saves the frames played. Without a path a dialog asks.

| Parameter | Type | Description |
|---|---|---|
| `path` | str | The file (MP4) or the first file of a sequence. |
| `kind` | str | "MP4", "PNG", "JPEG", "TIFF" or "COPY" (the rendered files). |
| `start` | int | First frame. |
| `end` | int | Last frame. |
| `blue_pencil` | bool | Burn in the player's Blue Pencil layers (COPY then becomes PNG). |

**Example** (not run by the test – needs rendered frames in the Animation Player)

```python
import qt_shell.api as qs

player = qs.main_window().anim_player
player.export_animation("C:/out/review.mp4", "MP4", 1, 48, blue_pencil=True)
```

### 15 Image editor

The methods below belong to the object you get with `ie = qt_shell.api.image_editor()`.

| Command | Description |
|---|---|
| [`image_editor`](#image_editor) | The Image editor: compositor result, Viewer node, Render Result, rendered animation or an image. |
| [`ImageEditor.set_source`](#imageeditorset_source) | What the Image editor shows. |
| [`ImageEditor.set_live`](#imageeditorset_live) | Live on: the picture follows every change of the compositor nodes. |
| [`ImageEditor.refresh`](#imageeditorrefresh) | The Reload button: the compositor's current result (the Viewer is re-linked to the output first). |
| [`ImageEditor.set_auto_reload`](#imageeditorset_auto_reload) | Auto: an image shown is read again when it changes (follows Texture Paint live). |
| [`ImageEditor.reload`](#imageeditorreload) | Reads the picture of the current source again. |
| [`ImageEditor.fit`](#imageeditorfit) | Frame All: the whole picture in the view. |
| [`ImageEditor.zoom`](#imageeditorzoom) | Zoom ratio, 1 = 1:1. |
| [`ImageEditor.set_channel`](#imageeditorset_channel) | Which channels are shown. |
| [`ImageEditor.export_image`](#imageeditorexport_image) | Saves the picture shown; the format follows the extension (.png .jpg .exr .tif .webp .bmp). |
| [`ImageEditor.set_frame`](#imageeditorset_frame) | Rendered animation: shows frame f (the nearest rendered one). |
| [`ImageEditor.play`](#imageeditorplay) | Plays the rendered animation. |
| [`ImageEditor.pause`](#imageeditorpause) | Pauses the rendered animation. |
| [`ImageEditor.set_cache_range`](#imageeditorset_cache_range) | From / To of the compositor cache; None, None = the scene's frame range. |
| [`ImageEditor.render_raw`](#imageeditorrender_raw) | Renders the animation once without compositing (OpenEXR, temporary folder) – the input Live composites with the current nodes. |
| [`ImageEditor.use_frames`](#imageeditoruse_frames) | The compositor works on frames rendered before (any image sequence); None = this file's own frames. |
| [`ImageEditor.export_animation`](#imageeditorexport_animation) | Exports the rendered animation. |
| [`ensure_compositor`](#ensure_compositor) | Creates the compositor nodes when the scene has none (Render Layers → Group Output) and a Viewer node fed by what goes to the output. |

#### image_editor

**Synopsis:** `qt_shell.api.image_editor()`  
**Returns:** ImageEditor or None

The Image editor: compositor result, Viewer node, Render Result, rendered animation or an image.

**Example** (✔ tested)

```python
import qt_shell

ie = qt_shell.api.image_editor()
ie.set_source("RENDER")
```

#### ImageEditor.set_source

**Synopsis:** `ImageEditor.set_source(src)`  
**Returns:** None

What the Image editor shows.

| Parameter | Type | Description |
|---|---|---|
| `src` | str | "COMPOSITOR" (the result), "VIEWER" (the Viewer node), "RENDER", "ANIMATION" or an image name ("IMAGE:<name>" or just the name). |

**Example** (✔ tested)

```python
import bpy, qt_shell

img = bpy.data.images.new("Grid", 512, 512)
img.generated_type = "COLOR_GRID"
ie = qt_shell.api.image_editor()
ie.set_source("Grid")
```

#### ImageEditor.set_live

**Synopsis:** `ImageEditor.set_live(on)`  
**Returns:** None

Live on: the picture follows every change of the compositor nodes. Off: it stays as it is (compare before / after) until Reload or a new render.

| Parameter | Type | Description |
|---|---|---|
| `on` | bool | Live on / off. |

**Example** (✔ tested)

```python
import qt_shell

ie = qt_shell.api.image_editor()
ie.set_live(False)
ie.set_live(True)
```

#### ImageEditor.refresh

**Synopsis:** `ImageEditor.refresh()`  
**Returns:** None

The Reload button: the compositor's current result (the Viewer is re-linked to the output first).

**Example** (✔ tested)

```python
import bpy, qt_shell
from qt_shell import image_editor

bpy.ops.render.render()
image_editor.ensure_compositor()
ie = qt_shell.api.image_editor()
ie.set_source("COMPOSITOR")
ie.refresh()
```

#### ImageEditor.set_auto_reload

**Synopsis:** `ImageEditor.set_auto_reload(on=True)`  
**Returns:** None

Auto: an image shown is read again when it changes (follows Texture Paint live). Default on.

| Parameter | Type | Description |
|---|---|---|
| `on` | bool | On / off. |

**Example** (✔ tested)

```python
import qt_shell

ie = qt_shell.api.image_editor()
ie.set_auto_reload(True)
```

#### ImageEditor.reload

**Synopsis:** `ImageEditor.reload(keep_view=True)`  
**Returns:** None

Reads the picture of the current source again.

| Parameter | Type | Description |
|---|---|---|
| `keep_view` | bool | Keep the zoom / pan. |

**Example** (✔ tested)

```python
import qt_shell

ie = qt_shell.api.image_editor()
ie.reload()
```

#### ImageEditor.fit

**Synopsis:** `ImageEditor.fit()`  
**Returns:** None

Frame All: the whole picture in the view.

**Example** (✔ tested)

```python
import qt_shell

ie = qt_shell.api.image_editor()
ie.fit()
```

#### ImageEditor.zoom

**Synopsis:** `ImageEditor.zoom(ratio)`  
**Returns:** None

Zoom ratio, 1 = 1:1.

| Parameter | Type | Description |
|---|---|---|
| `ratio` | float | Zoom. |

**Example** (✔ tested)

```python
import qt_shell

ie = qt_shell.api.image_editor()
ie.zoom(1)
ie.zoom(0.5)
```

#### ImageEditor.set_channel

**Synopsis:** `ImageEditor.set_channel(ch)`  
**Returns:** None

Which channels are shown.

| Parameter | Type | Description |
|---|---|---|
| `ch` | str | "COLOR_ALPHA", "COLOR", "ALPHA", "RED", "GREEN" or "BLUE". |

**Example** (✔ tested)

```python
import qt_shell

ie = qt_shell.api.image_editor()
ie.set_channel("ALPHA")
ie.set_channel("COLOR_ALPHA")
```

#### ImageEditor.export_image

**Synopsis:** `ImageEditor.export_image(path=None)`  
**Returns:** bool

Saves the picture shown; the format follows the extension (.png .jpg .exr .tif .webp .bmp). Without a path a file dialog asks.

| Parameter | Type | Description |
|---|---|---|
| `path` | str | The file. |

**Example** (✔ tested)

```python
import bpy, qt_shell

img = bpy.data.images.new("Grid", 256, 256)
img.generated_type = "UV_GRID"
ie = qt_shell.api.image_editor()
ie.set_source("Grid")
ie.export_image("C:/out/grid.png")
```

#### ImageEditor.set_frame

**Synopsis:** `ImageEditor.set_frame(f, from_ui=False, keep_view=True)`  
**Returns:** bool

Rendered animation: shows frame f (the nearest rendered one).

| Parameter | Type | Description |
|---|---|---|
| `f` | int | Frame. |
| `from_ui` | bool | Internal. |
| `keep_view` | bool | Keep the zoom / pan. |

**Example** (not run by the test – needs a rendered animation)

```python
import qt_shell

ie = qt_shell.api.image_editor()
ie.set_source("ANIMATION")
ie.set_frame(12)
```

#### ImageEditor.play

**Synopsis:** `ImageEditor.play()`  
**Returns:** bool

Plays the rendered animation.

**Example** (not run by the test – needs a rendered animation)

```python
import qt_shell

ie = qt_shell.api.image_editor()
ie.set_source("ANIMATION")
ie.play()
ie.pause()
```

#### ImageEditor.pause

**Synopsis:** `ImageEditor.pause()`  
**Returns:** None

Pauses the rendered animation.

**Example** (✔ tested)

```python
import qt_shell

ie = qt_shell.api.image_editor()
ie.pause()
```

#### ImageEditor.set_cache_range

**Synopsis:** `ImageEditor.set_cache_range(start=None, end=None)`  
**Returns:** None

From / To of the compositor cache; None, None = the scene's frame range.

| Parameter | Type | Description |
|---|---|---|
| `start` | int | First frame. |
| `end` | int | Last frame. |

**Example** (✔ tested)

```python
import qt_shell

ie = qt_shell.api.image_editor()
ie.set_cache_range(10, 40)
ie.set_cache_range(None, None)
```

#### ImageEditor.render_raw

**Synopsis:** `ImageEditor.render_raw()`  
**Returns:** bool

Renders the animation once without compositing (OpenEXR, temporary folder) – the input Live composites with the current nodes.

**Example** (not run by the test – renders the whole animation)

```python
import qt_shell

ie = qt_shell.api.image_editor()
ie.render_raw()
```

#### ImageEditor.use_frames

**Synopsis:** `ImageEditor.use_frames(folder=None)`  
**Returns:** None

The compositor works on frames rendered before (any image sequence); None = this file's own frames.

| Parameter | Type | Description |
|---|---|---|
| `folder` | str | Folder with the frames. |

**Example** (not run by the test – needs rendered frames)

```python
import qt_shell

ie = qt_shell.api.image_editor()
ie.use_frames("C:/frames")
ie.use_frames(None)
```

#### ImageEditor.export_animation

**Synopsis:** `ImageEditor.export_animation(path=None, kind=None, start=None, end=None)`  
**Returns:** bool

Exports the rendered animation. Without a path a dialog asks.

| Parameter | Type | Description |
|---|---|---|
| `path` | str | The file (MP4) or the first file of a sequence. |
| `kind` | str | "MP4", "PNG", "JPEG", "TIFF" or "COPY" (the rendered files). |
| `start` | int | First frame. |
| `end` | int | Last frame. |

**Example** (not run by the test – needs a rendered animation)

```python
import qt_shell

ie = qt_shell.api.image_editor()
ie.export_animation("C:/out/anim.mp4", "MP4", 1, 120)
```

#### ensure_compositor

**Synopsis:** `qt_shell.image_editor.ensure_compositor(viewer=True)`  
**Returns:** NodeTree

Creates the compositor nodes when the scene has none (Render Layers → Group Output) and a Viewer node fed by what goes to the output.

| Parameter | Type | Description |
|---|---|---|
| `viewer` | bool | Also add / link the Viewer node. |

**Example** (✔ tested)

```python
from qt_shell import image_editor

tree = image_editor.ensure_compositor()
print([n.name for n in tree.nodes])
```

### 15 Video Sequencer

The methods below belong to the object you get with `vs = qt_shell.api.video_sequencer()`.

| Command | Description |
|---|---|
| [`video_sequencer`](#video_sequencer) | The Video Sequencer. |
| [`VideoSequencer.add_files`](#videosequenceradd_files) | Adds movies (with their sound), sounds and images one after another; several images of a folder become one image sequence. |
| [`VideoSequencer.add_movie`](#videosequenceradd_movie) | Adds a movie (and its sound strip). |
| [`VideoSequencer.add_sound`](#videosequenceradd_sound) | Adds a sound strip. |
| [`VideoSequencer.add_images`](#videosequenceradd_images) | Adds images of one folder as an image strip (several = a sequence). |
| [`VideoSequencer.add_scene`](#videosequenceradd_scene) | Adds a scene strip. |
| [`VideoSequencer.add_camera_shot`](#videosequenceradd_camera_shot) | A shot like Maya's Camera Sequencer: this scene through cam for a range of the scene, placed after the last shot. |
| [`VideoSequencer.add_text`](#videosequenceradd_text) | Adds a text strip at the current frame. |
| [`VideoSequencer.add_color`](#videosequenceradd_color) | Adds a colour strip at the current frame (the size of the render). |
| [`VideoSequencer.add_adjustment`](#videosequenceradd_adjustment) | Adds an adjustment layer at the current frame. |
| [`VideoSequencer.add_transition`](#videosequenceradd_transition) | A transition between the two selected strips (on the channel above them). |
| [`VideoSequencer.select`](#videosequencerselect) | Selects strips (the last one becomes active). |
| [`VideoSequencer.selected`](#videosequencerselected) | The selected strips of the shown level (top level or the open meta strip). |
| [`VideoSequencer.cut`](#videosequencercut) | Splits the selected strips (none selected: all unlocked strips) at the frame – K. |
| [`VideoSequencer.delete`](#videosequencerdelete) | Deletes the selected strips; ripple=True closes the gap on their channel. |
| [`VideoSequencer.duplicate`](#videosequencerduplicate) | Duplicates the selected strips (Shift+D). |
| [`VideoSequencer.move_strips`](#videosequencermove_strips) | Moves strips by df frames and dch channels. |
| [`VideoSequencer.trim`](#videosequencertrim) | Moves the start ('l') or end ('r') of a strip to a frame. |
| [`VideoSequencer.set_flag`](#videosequencerset_flag) | Sets mute or lock on the selected strips. |
| [`VideoSequencer.toggle`](#videosequencertoggle) | Toggles mute or lock on the selected strips (on when not all of them have it). |
| [`VideoSequencer.set_tag`](#videosequencerset_tag) | Colour tag of the selected strips. |
| [`VideoSequencer.make_meta`](#videosequencermake_meta) | Makes a meta strip of the selected (unlocked) strips. |
| [`VideoSequencer.separate_meta`](#videosequencerseparate_meta) | Breaks the selected meta strips up into their strips. |
| [`VideoSequencer.enter_meta`](#videosequencerenter_meta) | Opens a meta strip – the view then shows its strips. |
| [`VideoSequencer.exit_meta`](#videosequencerexit_meta) | Closes the open meta strip and goes back up. |
| [`VideoSequencer.range_to_strips`](#videosequencerrange_to_strips) | Sets the scene range to all strips. |
| [`VideoSequencer.preview_range_to_selection`](#videosequencerpreview_range_to_selection) | Sets the preview range to the selected strips. |
| [`VideoSequencer.view_frame_all`](#videosequencerview_frame_all) | Fits all strips into the strips view. |
| [`VideoSequencer.play_sound`](#videosequencerplay_sound) | Play / stop: from the preview cache in real time when it is filled, else Blender's own playback with sound. |
| [`VideoSequencer.set_follow`](#videosequencerset_follow) | Timeline + 3D On / Off (the two toolbar buttons): True – the Timeline's playhead and the 3D views follow the sequencer's playback; False – only the sequencer plays, the Timeline and the 3D views stay frozen until it stops. |
| [`VideoSequencer.follow_on`](#videosequencerfollow_on) | True when Timeline + 3D On is chosen (the Timeline and the 3D views play along with the sequencer). |
| [`VideoSequencer.set_blue_pencil`](#videosequencerset_blue_pencil) | Blue Pencil on the Qt Shell preview (switches the preview to Qt Shell's); drawings go to Video Editing layers. |
| [`VideoSequencer.set_annotate`](#videosequencerset_annotate) | Annotate in Blender's preview (the Annotate button): on – Blender's Annotate tool is active in the preview, you draw with the mouse on the active annotation layer (a layer 'Notes' is made when there is none); off – Select Box. |
| [`VideoSequencer.annotate_on`](#videosequencerannotate_on) | True while the Annotate button is on. |
| [`VideoSequencer.annotate_tool`](#videosequencerannotate_tool) | The Annotate tool the button turns on (the last one chosen). |
| [`VideoSequencer.annotation_layers`](#videosequencerannotation_layers) | Names of the annotation layers of Blender's preview, bottom first (the scene's 'Video Annotations' data). |
| [`VideoSequencer.add_annotation_layer`](#videosequenceradd_annotation_layer) | A new annotation layer for Blender's preview, made the active one (new strokes go there). |
| [`VideoSequencer.set_annotation_layer`](#videosequencerset_annotation_layer) | Makes a layer the active one. |
| [`VideoSequencer.set_annotation_layer_hidden`](#videosequencerset_annotation_layer_hidden) | Hides / shows a layer (default the active one). |
| [`VideoSequencer.set_annotation_color`](#videosequencerset_annotation_color) | Colour of a layer (default the active one). |
| [`VideoSequencer.set_annotation_thickness`](#videosequencerset_annotation_thickness) | Stroke thickness of a layer in pixels (default the active one). |
| [`VideoSequencer.annotation_layer_hidden`](#videosequencerannotation_layer_hidden) | True when a layer is hidden (its track muted). |
| [`VideoSequencer.ann_track`](#videosequencerann_track) | The track of an annotation layer: an orange strip '✎ name' in its own channel – the layer's notes show from its start to its end; move it to move them, trim it to change where they show, mute it to hide them, delete it to delete the layer. |
| [`VideoSequencer.sync_ann_tracks`](#videosequencersync_ann_tracks) | Brings the annotation tracks and layers in step at once (Qt Shell also does it a few times a second): new layers get a track, moved / trimmed / muted / deleted tracks change their layers. |
| [`VideoSequencer.remove_annotation_layer`](#videosequencerremove_annotation_layer) | Deletes a layer with its drawings (default the active one). |
| [`VideoSequencer.clear_annotation_frame`](#videosequencerclear_annotation_frame) | Deletes the drawing of a layer shown on the current frame (its key at or before the frame). |
| [`VideoSequencer.cache_all`](#videosequencercache_all) | Cache All Frames: renders the play range into the Qt Shell preview's cache (Esc stops). |
| [`VideoSequencer.export_video`](#videosequencerexport_video) | Exports the edit – rendered by Blender like Render Animation (progress, cancel); the scene's output settings are put back afterwards. |
| [`formats`](#formats) | The export format ids this Blender can write (its FFmpeg containers / codecs differ between builds). |

#### video_sequencer

**Synopsis:** `qt_shell.api.video_sequencer()`  
**Returns:** VideoSequencer or None

The Video Sequencer. It edits Blender's own strips (scene.sequence_editor), so plain bpy works alongside it; each method makes one undo step.

**Example** (✔ tested)

```python
import bpy, qt_shell

vs = qt_shell.api.video_sequencer()
print([s.name for s in vs.selected()])
```

#### VideoSequencer.add_files

**Synopsis:** `VideoSequencer.add_files(paths, frame=None, channel=1)`  
**Returns:** list of strips

Adds movies (with their sound), sounds and images one after another; several images of a folder become one image sequence.

| Parameter | Type | Description |
|---|---|---|
| `paths` | list of str | Files. |
| `frame` | int | Start frame; default the current frame. |
| `channel` | int | Channel (a free one above is used when it is taken). |

**Example** (✔ tested)

```python
import bpy, qt_shell

vs = qt_shell.api.video_sequencer()
vs.add_files(["C:/clips/shot010.mp4", "C:/music/song.wav"], frame=1)
```

#### VideoSequencer.add_movie

**Synopsis:** `VideoSequencer.add_movie(path, frame=None, channel=1, with_sound=True)`  
**Returns:** list of strips

Adds a movie (and its sound strip).

| Parameter | Type | Description |
|---|---|---|
| `path` | str | Movie file. |
| `frame` | int | Start frame. |
| `channel` | int | Channel. |
| `with_sound` | bool | Also add the sound. |

**Example** (✔ tested)

```python
import bpy, qt_shell

vs = qt_shell.api.video_sequencer()
movie, sound = vs.add_movie("C:/clips/shot010.mp4", frame=1, channel=2)
```

#### VideoSequencer.add_sound

**Synopsis:** `VideoSequencer.add_sound(path, frame=None, channel=1)`  
**Returns:** strip

Adds a sound strip.

| Parameter | Type | Description |
|---|---|---|
| `path` | str | Sound file. |
| `frame` | int | Start frame. |
| `channel` | int | Channel. |

**Example** (✔ tested)

```python
import bpy, qt_shell

vs = qt_shell.api.video_sequencer()
s = vs.add_sound("C:/music/song.wav", frame=1, channel=4)
s.volume = 0.5
```

#### VideoSequencer.add_images

**Synopsis:** `VideoSequencer.add_images(paths, frame=None, channel=1)`  
**Returns:** strip or None

Adds images of one folder as an image strip (several = a sequence).

| Parameter | Type | Description |
|---|---|---|
| `paths` | list of str | Image files of one folder. |
| `frame` | int | Start frame. |
| `channel` | int | Channel. |

**Example** (✔ tested)

```python
import bpy, qt_shell

vs = qt_shell.api.video_sequencer()
vs.add_images(["C:/frames/shot_0001.png", "C:/frames/shot_0002.png"], frame=1, channel=3)
```

#### VideoSequencer.add_scene

**Synopsis:** `VideoSequencer.add_scene(scn, frame=None, channel=1)`  
**Returns:** strip

Adds a scene strip.

| Parameter | Type | Description |
|---|---|---|
| `scn` | Scene | The scene. |
| `frame` | int | Start frame. |
| `channel` | int | Channel. |

**Example** (✔ tested)

```python
import bpy, qt_shell

vs = qt_shell.api.video_sequencer()
vs.add_scene(bpy.context.scene, frame=1, channel=5)
```

#### VideoSequencer.add_camera_shot

**Synopsis:** `VideoSequencer.add_camera_shot(cam, start=None, end=None)`  
**Returns:** strip

A shot like Maya's Camera Sequencer: this scene through cam for a range of the scene, placed after the last shot. Range: the preview range when it is on, else the scene range.

| Parameter | Type | Description |
|---|---|---|
| `cam` | Object | A camera. |
| `start` | int | First scene frame. |
| `end` | int | Last scene frame. |

**Example** (✔ tested)

```python
import bpy, qt_shell

vs = qt_shell.api.video_sequencer()
cam_data = bpy.data.cameras.new("ShotCam")
cam = bpy.data.objects.new("ShotCam", cam_data)
bpy.context.scene.collection.objects.link(cam)
vs.add_camera_shot(cam, 1, 48)
```

#### VideoSequencer.add_text

**Synopsis:** `VideoSequencer.add_text()`  
**Returns:** strip

Adds a text strip at the current frame.

**Example** (✔ tested)

```python
import bpy, qt_shell

vs = qt_shell.api.video_sequencer()
s = vs.add_text()
s.text = "Scene 1"
```

#### VideoSequencer.add_color

**Synopsis:** `VideoSequencer.add_color()`  
**Returns:** strip

Adds a colour strip at the current frame (the size of the render).

**Example** (✔ tested)

```python
import bpy, qt_shell

vs = qt_shell.api.video_sequencer()
s = vs.add_color()
s.color = (0.1, 0.1, 0.12)
```

#### VideoSequencer.add_adjustment

**Synopsis:** `VideoSequencer.add_adjustment()`  
**Returns:** strip

Adds an adjustment layer at the current frame.

**Example** (✔ tested)

```python
import bpy, qt_shell

vs = qt_shell.api.video_sequencer()
vs.add_adjustment()
```

#### VideoSequencer.add_transition

**Synopsis:** `VideoSequencer.add_transition(etype)`  
**Returns:** strip or None

A transition between the two selected strips (on the channel above them). None when not exactly two are selected.

| Parameter | Type | Description |
|---|---|---|
| `etype` | str | "CROSS", "GAMMA_CROSS" or "WIPE". |

**Example** (✔ tested)

```python
import bpy, qt_shell

vs = qt_shell.api.video_sequencer()
a = vs.add_color()
bpy.context.scene.frame_set(a.frame_final_end - 10)
b = vs.add_color()
vs.select([a, b])
vs.add_transition("CROSS")
```

#### VideoSequencer.select

**Synopsis:** `VideoSequencer.select(strips, extend=False, toggle=False, deselect=False)`  
**Returns:** None

Selects strips (the last one becomes active).

| Parameter | Type | Description |
|---|---|---|
| `strips` | list | Strips. |
| `extend` | bool | Keep the current selection. |
| `toggle` | bool | Toggle each strip. |
| `deselect` | bool | Deselect them. |

**Example** (✔ tested)

```python
import bpy, qt_shell

vs = qt_shell.api.video_sequencer()
s = vs.add_text()
vs.select([s])
vs.select([s], deselect=True)
```

#### VideoSequencer.selected

**Synopsis:** `VideoSequencer.selected()`  
**Returns:** list of strips

The selected strips of the shown level (top level or the open meta strip).

**Example** (✔ tested)

```python
import bpy, qt_shell

vs = qt_shell.api.video_sequencer()
for s in vs.selected():
    print(s.name, s.channel, s.frame_final_start)
```

#### VideoSequencer.cut

**Synopsis:** `VideoSequencer.cut(frame=None)`  
**Returns:** int – strips cut

Splits the selected strips (none selected: all unlocked strips) at the frame – K.

| Parameter | Type | Description |
|---|---|---|
| `frame` | int | Default: the current frame. |

**Example** (✔ tested)

```python
import bpy, qt_shell

vs = qt_shell.api.video_sequencer()
s = vs.add_color()
vs.select([s])
vs.cut(s.frame_final_start + 10)
```

#### VideoSequencer.delete

**Synopsis:** `VideoSequencer.delete(ripple=False)`  
**Returns:** int – strips deleted

Deletes the selected strips; ripple=True closes the gap on their channel.

| Parameter | Type | Description |
|---|---|---|
| `ripple` | bool | Ripple delete. |

**Example** (✔ tested)

```python
import bpy, qt_shell

vs = qt_shell.api.video_sequencer()
s = vs.add_color()
vs.select([s])
vs.delete(ripple=True)
```

#### VideoSequencer.duplicate

**Synopsis:** `VideoSequencer.duplicate()`  
**Returns:** int – strips added

Duplicates the selected strips (Shift+D).

**Example** (✔ tested)

```python
import bpy, qt_shell

vs = qt_shell.api.video_sequencer()
vs.select([vs.add_text()])
vs.duplicate()
```

#### VideoSequencer.move_strips

**Synopsis:** `VideoSequencer.move_strips(strips, df, dch)`  
**Returns:** None

Moves strips by df frames and dch channels.

| Parameter | Type | Description |
|---|---|---|
| `strips` | list | Strips. |
| `df` | int | Frames. |
| `dch` | int | Channels. |

**Example** (✔ tested)

```python
import bpy, qt_shell

vs = qt_shell.api.video_sequencer()
s = vs.add_color()
vs.move_strips([s], 10, 1)      # +10 frames, one channel up
```

#### VideoSequencer.trim

**Synopsis:** `VideoSequencer.trim(s, side, frame)`  
**Returns:** None

Moves the start ('l') or end ('r') of a strip to a frame.

| Parameter | Type | Description |
|---|---|---|
| `s` | strip | The strip. |
| `side` | str | "l" = start, "r" = end. |
| `frame` | int | The new frame. |

**Example** (✔ tested)

```python
import bpy, qt_shell

vs = qt_shell.api.video_sequencer()
s = vs.add_color()
vs.trim(s, "r", s.frame_final_start + 24)
```

#### VideoSequencer.set_flag

**Synopsis:** `VideoSequencer.set_flag(attr, on)`  
**Returns:** None

Sets mute or lock on the selected strips.

| Parameter | Type | Description |
|---|---|---|
| `attr` | str | "mute" or "lock". |
| `on` | bool | On / off. |

**Example** (✔ tested)

```python
import bpy, qt_shell

vs = qt_shell.api.video_sequencer()
vs.select([vs.add_text()])
vs.set_flag("mute", True)
vs.set_flag("mute", False)
```

#### VideoSequencer.toggle

**Synopsis:** `VideoSequencer.toggle(attr)`  
**Returns:** None

Toggles mute or lock on the selected strips (on when not all of them have it).

| Parameter | Type | Description |
|---|---|---|
| `attr` | str | "mute" or "lock". |

**Example** (✔ tested)

```python
import bpy, qt_shell

vs = qt_shell.api.video_sequencer()
vs.select([vs.add_text()])
vs.toggle("lock")
```

#### VideoSequencer.set_tag

**Synopsis:** `VideoSequencer.set_tag(key)`  
**Returns:** None

Colour tag of the selected strips.

| Parameter | Type | Description |
|---|---|---|
| `key` | str | "NONE" or "COLOR_01" … "COLOR_09". |

**Example** (✔ tested)

```python
import bpy, qt_shell

vs = qt_shell.api.video_sequencer()
vs.select([vs.add_text()])
vs.set_tag("COLOR_03")
```

#### VideoSequencer.make_meta

**Synopsis:** `VideoSequencer.make_meta()`  
**Returns:** meta strip or None

Makes a meta strip of the selected (unlocked) strips.

**Example** (✔ tested)

```python
import bpy, qt_shell

vs = qt_shell.api.video_sequencer()
vs.select([vs.add_color(), vs.add_text()])
meta = vs.make_meta()
print(meta.name)
```

#### VideoSequencer.separate_meta

**Synopsis:** `VideoSequencer.separate_meta()`  
**Returns:** None

Breaks the selected meta strips up into their strips.

**Example** (✔ tested)

```python
import bpy, qt_shell

vs = qt_shell.api.video_sequencer()
vs.select([vs.add_color(), vs.add_text()])
vs.make_meta()
vs.separate_meta()
```

#### VideoSequencer.enter_meta

**Synopsis:** `VideoSequencer.enter_meta(s)`  
**Returns:** None

Opens a meta strip – the view then shows its strips.

| Parameter | Type | Description |
|---|---|---|
| `s` | meta strip | The meta strip. |

**Example** (✔ tested)

```python
import bpy, qt_shell

vs = qt_shell.api.video_sequencer()
vs.select([vs.add_color(), vs.add_text()])
meta = vs.make_meta()
vs.enter_meta(meta)
vs.exit_meta()
```

#### VideoSequencer.exit_meta

**Synopsis:** `VideoSequencer.exit_meta()`  
**Returns:** None

Closes the open meta strip and goes back up.

**Example** (✔ tested)

```python
import bpy, qt_shell

vs = qt_shell.api.video_sequencer()
vs.exit_meta()
```

#### VideoSequencer.range_to_strips

**Synopsis:** `VideoSequencer.range_to_strips()`  
**Returns:** None

Sets the scene range to all strips.

**Example** (✔ tested)

```python
import bpy, qt_shell

vs = qt_shell.api.video_sequencer()
vs.add_color()
vs.range_to_strips()
```

#### VideoSequencer.preview_range_to_selection

**Synopsis:** `VideoSequencer.preview_range_to_selection()`  
**Returns:** None

Sets the preview range to the selected strips.

**Example** (✔ tested)

```python
import bpy, qt_shell

vs = qt_shell.api.video_sequencer()
vs.select([vs.add_text()])
vs.preview_range_to_selection()
bpy.context.scene.use_preview_range = False
```

#### VideoSequencer.view_frame_all

**Synopsis:** `VideoSequencer.view_frame_all()`  
**Returns:** None

Fits all strips into the strips view.

**Example** (✔ tested)

```python
import bpy, qt_shell

vs = qt_shell.api.video_sequencer()
vs.view_frame_all()
```

#### VideoSequencer.play_sound

**Synopsis:** `VideoSequencer.play_sound()`  
**Returns:** None

Play / stop: from the preview cache in real time when it is filled, else Blender's own playback with sound.

**Example** (✔ tested)

```python
import bpy, qt_shell

vs = qt_shell.api.video_sequencer()
vs.play_sound()          # play
vs.play_sound()          # stop
```

#### VideoSequencer.set_follow

**Synopsis:** `VideoSequencer.set_follow(on=True)`  
**Returns:** None

Timeline + 3D On / Off (the two toolbar buttons): True – the Timeline's playhead and the 3D views follow the sequencer's playback; False – only the sequencer plays, the Timeline and the 3D views stay frozen until it stops.

| Parameter | Type | Description |
|---|---|---|
| `on` | bool | True = Timeline + 3D On, False = Timeline + 3D - Off. |

**Example** (✔ tested)

```python
import bpy, qt_shell

vs = qt_shell.api.video_sequencer()
old = vs.follow_on()
vs.set_follow(False)          # faster playback: Timeline and 3D views frozen
print(vs.follow_on())         # False
vs.set_follow(old)
```

#### VideoSequencer.follow_on

**Synopsis:** `VideoSequencer.follow_on()`  
**Returns:** bool

True when Timeline + 3D On is chosen (the Timeline and the 3D views play along with the sequencer).

**Example** (✔ tested)

```python
import bpy, qt_shell

vs = qt_shell.api.video_sequencer()
print(vs.follow_on())
```

#### VideoSequencer.set_blue_pencil

**Synopsis:** `VideoSequencer.set_blue_pencil(on)`  
**Returns:** None

Blue Pencil on the Qt Shell preview (switches the preview to Qt Shell's); drawings go to Video Editing layers.

| Parameter | Type | Description |
|---|---|---|
| `on` | bool | On / off. |

**Example** (✔ tested)

```python
import bpy, qt_shell

vs = qt_shell.api.video_sequencer()
vs.set_blue_pencil(True)
vs.set_blue_pencil(False)
```

#### VideoSequencer.set_annotate

**Synopsis:** `VideoSequencer.set_annotate(on=True, tool=None)`  
**Returns:** bool

Annotate in Blender's preview (the Annotate button): on – Blender's Annotate tool is active in the preview, you draw with the mouse on the active annotation layer (a layer 'Notes' is made when there is none); off – Select Box. Switches the preview to Blender's.

| Parameter | Type | Description |
|---|---|---|
| `on` | bool | Annotate on / off. |
| `tool` | str | 'builtin.annotate', 'builtin.annotate_line', 'builtin.annotate_polygon' or 'builtin.annotate_eraser' (remembered). |

**Example** (✔ tested)

```python
import bpy, qt_shell

vs = qt_shell.api.video_sequencer()
vs.set_annotate(True, "builtin.annotate_line")   # straight lines
print(vs.annotate_on(), vs.annotate_tool())
vs.set_annotate(False)
```

#### VideoSequencer.annotate_on

**Synopsis:** `VideoSequencer.annotate_on()`  
**Returns:** bool

True while the Annotate button is on.

**Example** (✔ tested)

```python
import bpy, qt_shell

vs = qt_shell.api.video_sequencer()
print(vs.annotate_on())
```

#### VideoSequencer.annotate_tool

**Synopsis:** `VideoSequencer.annotate_tool()`  
**Returns:** str

The Annotate tool the button turns on (the last one chosen).

**Example** (✔ tested)

```python
import bpy, qt_shell

vs = qt_shell.api.video_sequencer()
print(vs.annotate_tool())
```

#### VideoSequencer.annotation_layers

**Synopsis:** `VideoSequencer.annotation_layers()`  
**Returns:** list of str

Names of the annotation layers of Blender's preview, bottom first (the scene's 'Video Annotations' data).

**Example** (✔ tested)

```python
import bpy, qt_shell

vs = qt_shell.api.video_sequencer()
print(vs.annotation_layers())
```

#### VideoSequencer.add_annotation_layer

**Synopsis:** `VideoSequencer.add_annotation_layer(name=None)`  
**Returns:** str

A new annotation layer for Blender's preview, made the active one (new strokes go there). Returns its name.

| Parameter | Type | Description |
|---|---|---|
| `name` | str | Layer name; default 'Notes N'. |

**Example** (✔ tested)

```python
import bpy, qt_shell

vs = qt_shell.api.video_sequencer()
name = vs.add_annotation_layer("Director notes")
vs.set_annotation_color((1.0, 0.3, 0.2))     # the active layer
vs.set_annotation_thickness(5)
vs.remove_annotation_layer(name)
```

#### VideoSequencer.set_annotation_layer

**Synopsis:** `VideoSequencer.set_annotation_layer(name)`  
**Returns:** None

Makes a layer the active one.

| Parameter | Type | Description |
|---|---|---|
| `name` | str | Layer name. |

**Example** (✔ tested)

```python
import bpy, qt_shell

vs = qt_shell.api.video_sequencer()
vs.add_annotation_layer("A")
vs.add_annotation_layer("B")
vs.set_annotation_layer("A")
vs.remove_annotation_layer("A"); vs.remove_annotation_layer("B")
```

#### VideoSequencer.set_annotation_layer_hidden

**Synopsis:** `VideoSequencer.set_annotation_layer_hidden(hidden=True, name=None)`  
**Returns:** None

Hides / shows a layer (default the active one).

| Parameter | Type | Description |
|---|---|---|
| `hidden` | bool | True hides. |
| `name` | str | Layer name; default the active layer. |

**Example** (✔ tested)

```python
import bpy, qt_shell

vs = qt_shell.api.video_sequencer()
n = vs.add_annotation_layer("Temp")
vs.set_annotation_layer_hidden(True, n)
vs.remove_annotation_layer(n)
```

#### VideoSequencer.set_annotation_color

**Synopsis:** `VideoSequencer.set_annotation_color(rgb, name=None)`  
**Returns:** None

Colour of a layer (default the active one).

| Parameter | Type | Description |
|---|---|---|
| `rgb` | tuple | (r, g, b) 0–1. |
| `name` | str | Layer name; default the active layer. |

**Example** (✔ tested)

```python
import bpy, qt_shell

vs = qt_shell.api.video_sequencer()
n = vs.add_annotation_layer("Red")
vs.set_annotation_color((1, 0, 0), n)
vs.remove_annotation_layer(n)
```

#### VideoSequencer.set_annotation_thickness

**Synopsis:** `VideoSequencer.set_annotation_thickness(px, name=None)`  
**Returns:** None

Stroke thickness of a layer in pixels (default the active one).

| Parameter | Type | Description |
|---|---|---|
| `px` | int | Thickness. |
| `name` | str | Layer name; default the active layer. |

**Example** (✔ tested)

```python
import bpy, qt_shell

vs = qt_shell.api.video_sequencer()
n = vs.add_annotation_layer("Thick")
vs.set_annotation_thickness(8, n)
vs.remove_annotation_layer(n)
```

#### VideoSequencer.annotation_layer_hidden

**Synopsis:** `VideoSequencer.annotation_layer_hidden(name=None)`  
**Returns:** bool

True when a layer is hidden (its track muted).

| Parameter | Type | Description |
|---|---|---|
| `name` | str | Layer name; default the active layer. |

**Example** (✔ tested)

```python
import bpy, qt_shell

vs = qt_shell.api.video_sequencer()
print(vs.annotation_layer_hidden())
```

#### VideoSequencer.ann_track

**Synopsis:** `VideoSequencer.ann_track(name=None)`  
**Returns:** strip or None

The track of an annotation layer: an orange strip '✎ name' in its own channel – the layer's notes show from its start to its end; move it to move them, trim it to change where they show, mute it to hide them, delete it to delete the layer.

| Parameter | Type | Description |
|---|---|---|
| `name` | str | Layer name; default the active layer. |

**Example** (✔ tested)

```python
import bpy, qt_shell

vs = qt_shell.api.video_sequencer()
n = vs.add_annotation_layer("Shot notes")
s = vs.ann_track(n)
print(s.channel, s.frame_final_start, s.frame_final_end)
vs.remove_annotation_layer(n)
```

#### VideoSequencer.sync_ann_tracks

**Synopsis:** `VideoSequencer.sync_ann_tracks()`  
**Returns:** None

Brings the annotation tracks and layers in step at once (Qt Shell also does it a few times a second): new layers get a track, moved / trimmed / muted / deleted tracks change their layers.

**Example** (✔ tested)

```python
import bpy, qt_shell

vs = qt_shell.api.video_sequencer()
vs.sync_ann_tracks()
```

#### VideoSequencer.remove_annotation_layer

**Synopsis:** `VideoSequencer.remove_annotation_layer(name=None)`  
**Returns:** None

Deletes a layer with its drawings (default the active one).

| Parameter | Type | Description |
|---|---|---|
| `name` | str | Layer name. |

**Example** (✔ tested)

```python
import bpy, qt_shell

vs = qt_shell.api.video_sequencer()
n = vs.add_annotation_layer("Scratch")
vs.remove_annotation_layer(n)
```

#### VideoSequencer.clear_annotation_frame

**Synopsis:** `VideoSequencer.clear_annotation_frame(name=None)`  
**Returns:** bool

Deletes the drawing of a layer shown on the current frame (its key at or before the frame). False when there is none.

| Parameter | Type | Description |
|---|---|---|
| `name` | str | Layer name; default the active layer. |

**Example** (✔ tested)

```python
import bpy, qt_shell

vs = qt_shell.api.video_sequencer()
print(vs.clear_annotation_frame())
```

#### VideoSequencer.cache_all

**Synopsis:** `VideoSequencer.cache_all()`  
**Returns:** int – frames cached

Cache All Frames: renders the play range into the Qt Shell preview's cache (Esc stops).

**Example** (✔ tested)

```python
import bpy, qt_shell

vs = qt_shell.api.video_sequencer()
vs.pane.set_mode("qt")
vs.add_color()
vs.cache_all()
vs.pane.set_mode("blender")
```

#### VideoSequencer.export_video

**Synopsis:** `VideoSequencer.export_video(path=None, fmt=None, start=None, end=None, quality="HIGH", scale=100, audio=True, annotations=False, blue_pencil=False)`  
**Returns:** bool

Exports the edit – rendered by Blender like Render Animation (progress, cancel); the scene's output settings are put back afterwards. Without a path the Export dialog opens. last_export["state"] goes from "running" to "done", "cancelled" or "failed" (with "files").

| Parameter | Type | Description |
|---|---|---|
| `path` | str | The file (an image sequence: its first file name, numbers are added). |
| `fmt` | str | MP4_H264, MP4_H265, MP4_AV1, MOV_H264, MOV_PRORES, MKV_H264, MKV_FFV1, WEBM_VP9, AVI_H264, OGG_THEORA · SEQ_PNG, SEQ_JPEG, SEQ_TIFF, SEQ_EXR, SEQ_WEBP · AUDIO_WAV, AUDIO_MP3, AUDIO_FLAC, AUDIO_OGG (qt_shell.seq_export.formats() = what this Blender can write). |
| `start` | int | First frame; default the scene start. |
| `end` | int | Last frame; default the scene end. |
| `quality` | str | "LOSSLESS", "HIGH", "MEDIUM" or "LOW". |
| `scale` | int | Per cent of the scene resolution. |
| `audio` | bool | Include the sound (video formats). |
| `annotations` | bool | Burn in the annotation layers of Blender's preview (each only where its track is, muted layers left out) – rendered like Blender's preview (Viewport Render), progress window with Cancel. |
| `blue_pencil` | bool | Burn in the Video Editing Blue Pencil layers of the Qt Shell preview (each only where its track is, hidden layers left out) – the frames are rendered to PNG, drawn on, then encoded by Blender with the sound. |

**Example** (✔ tested)

```python
import bpy, qt_shell

vs = qt_shell.api.video_sequencer()
vs.add_color()
vs.export_video("C:/out/edit.mp4", "MP4_H264", start=1, end=24, quality="MEDIUM", scale=50)
print(vs.last_export["state"])          # running … then done
```

#### formats

**Synopsis:** `qt_shell.seq_export.formats()`  
**Returns:** list of str

The export format ids this Blender can write (its FFmpeg containers / codecs differ between builds).

**Example** (✔ tested)

```python
import qt_shell.seq_export as sx

print(sx.formats())
print([f for f in sx.formats() if f.startswith("AUDIO_")])
```

### 15 Spreadsheet

| Command | Description |
|---|---|
| [`spreadsheet`](#spreadsheet) | The Spreadsheet dock (Window → Spreadsheet, Geometry Nodes workspace): Blender's Spreadsheet (attributes of the active object's geometry per domain) and Maya's Attribute Spread Sheet (attributes of the selected objects / bones) in one panel. |
| [`Spreadsheet.set_mode`](#spreadsheetset_mode) | GEOMETRY – the active object's geometry (Blender's Spreadsheet, Maya's Component Editor); OBJECTS – the selected objects / bones as rows (Maya's Attribute Spread Sheet). |
| [`Spreadsheet.set_domain`](#spreadsheetset_domain) | Shows one domain of the geometry (switches to GEOMETRY). |
| [`Spreadsheet.set_evaluated`](#spreadsheetset_evaluated) | True – the evaluated geometry (modifiers, Geometry Nodes; read-only); False – the original data, editable (also in Edit Mode). |
| [`Spreadsheet.set_selected_only`](#spreadsheetset_selected_only) | Geometry: only the selected elements (Edit Mode). |
| [`Spreadsheet.set_tab`](#spreadsheetset_tab) | Attribute tab of the OBJECTS mode (switches to it), like the tabs of Maya's Attribute Spread Sheet. |
| [`Spreadsheet.pin`](#spreadsheetpin) | Geometry mode: keep showing this object when another one becomes active. |
| [`Spreadsheet.set_column_filter`](#spreadsheetset_column_filter) | Shows only the columns whose name contains the text (case-insensitive) – the field in the toolbar. |
| [`Spreadsheet.set_decimals`](#spreadsheetset_decimals) | Decimals shown for float values (0–6). |
| [`Spreadsheet.set_option`](#spreadsheetset_option) | 'internal' – also internal attributes (names starting with a dot); 'extras' – computed columns (normals, face area, corners). |
| [`Spreadsheet.sort_by`](#spreadsheetsort_by) | Sorts the rows by a column (like clicking its header); None = element order. |
| [`Spreadsheet.add_row_filter`](#spreadsheetadd_row_filter) | Keeps only the rows whose value matches (Blender's row filters). |
| [`Spreadsheet.clear_row_filters`](#spreadsheetclear_row_filters) | Removes every row filter. |
| [`Spreadsheet.columns`](#spreadsheetcolumns) | Names of the shown columns (vectors are split: 'position X', 'position Y' …). |
| [`Spreadsheet.rows`](#spreadsheetrows) | The shown rows in the shown order – element indices (Geometry) or object / bone names (Objects). |
| [`Spreadsheet.value`](#spreadsheetvalue) | Value of a cell. |
| [`Spreadsheet.set_value`](#spreadsheetset_value) | Writes a value into cells (one undo step). |
| [`Spreadsheet.select_cells`](#spreadsheetselect_cells) | Selects cells in the table (for copy / set_selected). |
| [`Spreadsheet.set_selected`](#spreadsheetset_selected) | Writes a value (or +=, -=, *=, /=) into every selected editable cell – like typing with several cells selected in Maya. |
| [`Spreadsheet.clear_selected_cells`](#spreadsheetclear_selected_cells) | Selected number cells → 0, check boxes off, text empty (enums are left alone). |
| [`Spreadsheet.copy`](#spreadsheetcopy) | Copies the selected cells to the clipboard as tab-separated rows (pastes into Excel / LibreOffice). |
| [`Spreadsheet.paste`](#spreadsheetpaste) | Pastes tab-separated text (default: the clipboard) from the current cell on; a single value goes into every selected cell. |
| [`Spreadsheet.export_csv`](#spreadsheetexport_csv) | Saves the shown rows and columns as CSV (comma separated, UTF-8, full precision). |
| [`Spreadsheet.select_in_view`](#spreadsheetselect_in_view) | Selects the objects / bones of the selected rows (Objects mode) or the vertices / edges / faces of the selected rows (Geometry, Edit Mode) in the 3D view. |
| [`Spreadsheet.refresh`](#spreadsheetrefresh) | Reads the data again (happens by itself after changes while the Spreadsheet is visible). |

#### spreadsheet

**Synopsis:** `qt_shell.api.spreadsheet()`  
**Returns:** Spreadsheet or None

The Spreadsheet dock (Window → Spreadsheet, Geometry Nodes workspace): Blender's Spreadsheet (attributes of the active object's geometry per domain) and Maya's Attribute Spread Sheet (attributes of the selected objects / bones) in one panel. None when Qt Shell is not open.

**Example** (✔ tested)

```python
import bpy, qt_shell

ss = qt_shell.api.spreadsheet()
print(ss.mode, ss.columns()[:4])
```

#### Spreadsheet.set_mode

**Synopsis:** `Spreadsheet.set_mode(mode)`  
**Returns:** None

GEOMETRY – the active object's geometry (Blender's Spreadsheet, Maya's Component Editor); OBJECTS – the selected objects / bones as rows (Maya's Attribute Spread Sheet).

| Parameter | Type | Description |
|---|---|---|
| `mode` | str | GEOMETRY or OBJECTS. |

**Example** (✔ tested)

```python
import bpy, qt_shell

ss = qt_shell.api.spreadsheet()
ss.set_mode("OBJECTS")
ss.set_mode("GEOMETRY")
```

#### Spreadsheet.set_domain

**Synopsis:** `Spreadsheet.set_domain(domain, component=None)`  
**Returns:** None

Shows one domain of the geometry (switches to GEOMETRY). The data set list on the left does the same.

| Parameter | Type | Description |
|---|---|---|
| `domain` | str | POINT, EDGE, FACE, CORNER, CURVE or INSTANCE. |
| `component` | str | MESH, CURVES, POINTCLOUD or INSTANCES – None: the first one that has the domain. |

**Example** (✔ tested)

```python
import bpy, qt_shell

ss = qt_shell.api.spreadsheet()
cube = bpy.data.objects.get("Cube")
if cube is None:
    bpy.ops.mesh.primitive_cube_add()
    cube = bpy.context.active_object
bpy.context.view_layer.objects.active = cube
ss.set_mode("GEOMETRY")
ss.set_evaluated(False)
ss.set_domain("POINT")
ss.set_domain("FACE")
print(len(ss.rows()), "faces")
```

#### Spreadsheet.set_evaluated

**Synopsis:** `Spreadsheet.set_evaluated(on=True)`  
**Returns:** None

True – the evaluated geometry (modifiers, Geometry Nodes; read-only); False – the original data, editable (also in Edit Mode).

| Parameter | Type | Description |
|---|---|---|
| `on` | bool | Evaluated (True) or Original (False). |

**Example** (✔ tested)

```python
import bpy, qt_shell

ss = qt_shell.api.spreadsheet()
cube = bpy.data.objects.get("Cube")
if cube is None:
    bpy.ops.mesh.primitive_cube_add()
    cube = bpy.context.active_object
bpy.context.view_layer.objects.active = cube
ss.set_mode("GEOMETRY")
ss.set_evaluated(False)
ss.set_domain("POINT")
ss.set_evaluated(True)
ss.set_evaluated(False)
```

#### Spreadsheet.set_selected_only

**Synopsis:** `Spreadsheet.set_selected_only(on=True)`  
**Returns:** None

Geometry: only the selected elements (Edit Mode). Objects: only the selected objects / bones – False lists every object of the view layer.

| Parameter | Type | Description |
|---|---|---|
| `on` | bool | Only the selection. |

**Example** (✔ tested)

```python
import bpy, qt_shell

ss = qt_shell.api.spreadsheet()
for ob in bpy.context.view_layer.objects:
    ob.select_set(ob.type in {"MESH", "CAMERA"})
ss.set_mode("OBJECTS")
ss.set_selected_only(False)
print(len(ss.rows()), 'objects')
ss.set_selected_only(True)
```

#### Spreadsheet.set_tab

**Synopsis:** `Spreadsheet.set_tab(tab)`  
**Returns:** None

Attribute tab of the OBJECTS mode (switches to it), like the tabs of Maya's Attribute Spread Sheet.

| Parameter | Type | Description |
|---|---|---|
| `tab` | str | Keyable, Translate, Rotate, Scale, Transform, Render, Display, Custom or All. |

**Example** (✔ tested)

```python
import bpy, qt_shell

ss = qt_shell.api.spreadsheet()
for ob in bpy.context.view_layer.objects:
    ob.select_set(ob.type in {"MESH", "CAMERA"})
ss.set_mode("OBJECTS")
ss.set_tab("Translate")
print(ss.columns())
```

#### Spreadsheet.pin

**Synopsis:** `Spreadsheet.pin(on=True, name=None)`  
**Returns:** None

Geometry mode: keep showing this object when another one becomes active.

| Parameter | Type | Description |
|---|---|---|
| `on` | bool | Pin (True) or follow the active object (False). |
| `name` | str | Object name – None: the active object. |

**Example** (✔ tested)

```python
import bpy, qt_shell

ss = qt_shell.api.spreadsheet()
cube = bpy.data.objects.get("Cube")
if cube is None:
    bpy.ops.mesh.primitive_cube_add()
    cube = bpy.context.active_object
bpy.context.view_layer.objects.active = cube
ss.set_mode("GEOMETRY")
ss.set_evaluated(False)
ss.set_domain("POINT")
ss.pin(True)
ss.pin(False)
```

#### Spreadsheet.set_column_filter

**Synopsis:** `Spreadsheet.set_column_filter(text="")`  
**Returns:** None

Shows only the columns whose name contains the text (case-insensitive) – the field in the toolbar.

| Parameter | Type | Description |
|---|---|---|
| `text` | str | Part of the column names; empty = all columns. |

**Example** (✔ tested)

```python
import bpy, qt_shell

ss = qt_shell.api.spreadsheet()
cube = bpy.data.objects.get("Cube")
if cube is None:
    bpy.ops.mesh.primitive_cube_add()
    cube = bpy.context.active_object
bpy.context.view_layer.objects.active = cube
ss.set_mode("GEOMETRY")
ss.set_evaluated(False)
ss.set_domain("POINT")
ss.set_column_filter("position")
print(ss.columns())
ss.set_column_filter("")
```

#### Spreadsheet.set_decimals

**Synopsis:** `Spreadsheet.set_decimals(n=3)`  
**Returns:** None

Decimals shown for float values (0–6). Copy and export always use full precision.

| Parameter | Type | Description |
|---|---|---|
| `n` | int | Number of decimals. |

**Example** (✔ tested)

```python
import bpy, qt_shell

ss = qt_shell.api.spreadsheet()
ss.set_decimals(4)
ss.set_decimals(3)
```

#### Spreadsheet.set_option

**Synopsis:** `Spreadsheet.set_option(name, on)`  
**Returns:** None

'internal' – also internal attributes (names starting with a dot); 'extras' – computed columns (normals, face area, corners).

| Parameter | Type | Description |
|---|---|---|
| `name` | str | internal or extras. |
| `on` | bool | Show them. |

**Example** (✔ tested)

```python
import bpy, qt_shell

ss = qt_shell.api.spreadsheet()
cube = bpy.data.objects.get("Cube")
if cube is None:
    bpy.ops.mesh.primitive_cube_add()
    cube = bpy.context.active_object
bpy.context.view_layer.objects.active = cube
ss.set_mode("GEOMETRY")
ss.set_evaluated(False)
ss.set_domain("POINT")
ss.set_option("internal", True)
ss.set_option("internal", False)
```

#### Spreadsheet.sort_by

**Synopsis:** `Spreadsheet.sort_by(column=None, descending=False)`  
**Returns:** None

Sorts the rows by a column (like clicking its header); None = element order.

| Parameter | Type | Description |
|---|---|---|
| `column` | str | Column name or None. |
| `descending` | bool | Largest first. |

**Example** (✔ tested)

```python
import bpy, qt_shell

ss = qt_shell.api.spreadsheet()
cube = bpy.data.objects.get("Cube")
if cube is None:
    bpy.ops.mesh.primitive_cube_add()
    cube = bpy.context.active_object
bpy.context.view_layer.objects.active = cube
ss.set_mode("GEOMETRY")
ss.set_evaluated(False)
ss.set_domain("POINT")
ss.sort_by("position Z", descending=True)
print(ss.rows())
ss.sort_by(None)
```

#### Spreadsheet.add_row_filter

**Synopsis:** `Spreadsheet.add_row_filter(column, op="=", value=0.0)`  
**Returns:** int – index of the filter

Keeps only the rows whose value matches (Blender's row filters). '=' on floats allows 0.0001 difference.

| Parameter | Type | Description |
|---|---|---|
| `column` | str | Column name. |
| `op` | str | =, ≠ (!=), >, <, ≥ (>=), ≤ (<=) or contains. |
| `value` |  | Number, text or expression. |

**Example** (✔ tested)

```python
import bpy, qt_shell

ss = qt_shell.api.spreadsheet()
cube = bpy.data.objects.get("Cube")
if cube is None:
    bpy.ops.mesh.primitive_cube_add()
    cube = bpy.context.active_object
bpy.context.view_layer.objects.active = cube
ss.set_mode("GEOMETRY")
ss.set_evaluated(False)
ss.set_domain("POINT")
ss.add_row_filter("position Z", ">", 0)
print(ss.rows())      # the top vertices
ss.clear_row_filters()
```

#### Spreadsheet.clear_row_filters

**Synopsis:** `Spreadsheet.clear_row_filters()`  
**Returns:** None

Removes every row filter.

**Example** (✔ tested)

```python
import bpy, qt_shell

ss = qt_shell.api.spreadsheet()
ss.clear_row_filters()
```

#### Spreadsheet.columns

**Synopsis:** `Spreadsheet.columns()`  
**Returns:** list of str

Names of the shown columns (vectors are split: 'position X', 'position Y' …).

**Example** (✔ tested)

```python
import bpy, qt_shell

ss = qt_shell.api.spreadsheet()
cube = bpy.data.objects.get("Cube")
if cube is None:
    bpy.ops.mesh.primitive_cube_add()
    cube = bpy.context.active_object
bpy.context.view_layer.objects.active = cube
ss.set_mode("GEOMETRY")
ss.set_evaluated(False)
ss.set_domain("POINT")
print(ss.columns())
```

#### Spreadsheet.rows

**Synopsis:** `Spreadsheet.rows()`  
**Returns:** list

The shown rows in the shown order – element indices (Geometry) or object / bone names (Objects).

**Example** (✔ tested)

```python
import bpy, qt_shell

ss = qt_shell.api.spreadsheet()
for ob in bpy.context.view_layer.objects:
    ob.select_set(ob.type in {"MESH", "CAMERA"})
ss.set_mode("OBJECTS")
print(ss.rows())
```

#### Spreadsheet.value

**Synopsis:** `Spreadsheet.value(row, column)`  
**Returns:** value

Value of a cell.

| Parameter | Type | Description |
|---|---|---|
| `row` | int / str | Element index (Geometry) or object / bone name (Objects). |
| `column` | str | Column name. |

**Example** (✔ tested)

```python
import bpy, qt_shell

ss = qt_shell.api.spreadsheet()
cube = bpy.data.objects.get("Cube")
if cube is None:
    bpy.ops.mesh.primitive_cube_add()
    cube = bpy.context.active_object
bpy.context.view_layer.objects.active = cube
ss.set_mode("GEOMETRY")
ss.set_evaluated(False)
ss.set_domain("POINT")
print(ss.value(0, "position X"))
```

#### Spreadsheet.set_value

**Synopsis:** `Spreadsheet.set_value(rows, column, value)`  
**Returns:** bool

Writes a value into cells (one undo step). Relative: '+=1', '-=0.5', '*=2', '/=2'; expressions like '2*pi' work too. Only Original geometry and Objects mode cells are editable.

| Parameter | Type | Description |
|---|---|---|
| `rows` | int / str / list | Row(s) – element indices or object names. |
| `column` | str | Column name. |
| `value` |  | Number, text, bool or an expression. |

**Example** (✔ tested)

```python
import bpy, qt_shell

ss = qt_shell.api.spreadsheet()
cube = bpy.data.objects.get("Cube")
if cube is None:
    bpy.ops.mesh.primitive_cube_add()
    cube = bpy.context.active_object
bpy.context.view_layer.objects.active = cube
ss.set_mode("GEOMETRY")
ss.set_evaluated(False)
ss.set_domain("POINT")
ss.set_value([0, 1], "position Z", "+=0.5")
ss.set_value([0, 1], "position Z", "-=0.5")
```

#### Spreadsheet.select_cells

**Synopsis:** `Spreadsheet.select_cells(rows=None, columns=None)`  
**Returns:** None

Selects cells in the table (for copy / set_selected).

| Parameter | Type | Description |
|---|---|---|
| `rows` | list | Rows (indices / names), None = all. |
| `columns` | list | Column names, None = all. |

**Example** (✔ tested)

```python
import bpy, qt_shell

ss = qt_shell.api.spreadsheet()
cube = bpy.data.objects.get("Cube")
if cube is None:
    bpy.ops.mesh.primitive_cube_add()
    cube = bpy.context.active_object
bpy.context.view_layer.objects.active = cube
ss.set_mode("GEOMETRY")
ss.set_evaluated(False)
ss.set_domain("POINT")
ss.select_cells([0, 1, 2], ["position X", "position Y"])
```

#### Spreadsheet.set_selected

**Synopsis:** `Spreadsheet.set_selected(value)`  
**Returns:** bool

Writes a value (or +=, -=, *=, /=) into every selected editable cell – like typing with several cells selected in Maya.

| Parameter | Type | Description |
|---|---|---|
| `value` |  | Value or expression. |

**Example** (✔ tested)

```python
import bpy, qt_shell

ss = qt_shell.api.spreadsheet()
cube = bpy.data.objects.get("Cube")
if cube is None:
    bpy.ops.mesh.primitive_cube_add()
    cube = bpy.context.active_object
bpy.context.view_layer.objects.active = cube
ss.set_mode("GEOMETRY")
ss.set_evaluated(False)
ss.set_domain("POINT")
ss.select_cells([0], ["position X"])
ss.set_selected("*=1")
```

#### Spreadsheet.clear_selected_cells

**Synopsis:** `Spreadsheet.clear_selected_cells()`  
**Returns:** bool

Selected number cells → 0, check boxes off, text empty (enums are left alone).

**Example** (✔ tested)

```python
import bpy, qt_shell

ss = qt_shell.api.spreadsheet()
for ob in bpy.context.view_layer.objects:
    ob.select_set(ob.type in {"MESH", "CAMERA"})
ss.set_mode("OBJECTS")
ss.set_tab("Custom")
ss.clear_selected_cells()
```

#### Spreadsheet.copy

**Synopsis:** `Spreadsheet.copy()`  
**Returns:** str – the copied text

Copies the selected cells to the clipboard as tab-separated rows (pastes into Excel / LibreOffice).

**Example** (✔ tested)

```python
import bpy, qt_shell

ss = qt_shell.api.spreadsheet()
cube = bpy.data.objects.get("Cube")
if cube is None:
    bpy.ops.mesh.primitive_cube_add()
    cube = bpy.context.active_object
bpy.context.view_layer.objects.active = cube
ss.set_mode("GEOMETRY")
ss.set_evaluated(False)
ss.set_domain("POINT")
ss.select_cells([0, 1], ["position X", "position Y", "position Z"])
print(ss.copy())
```

#### Spreadsheet.paste

**Synopsis:** `Spreadsheet.paste(text=None)`  
**Returns:** bool

Pastes tab-separated text (default: the clipboard) from the current cell on; a single value goes into every selected cell.

| Parameter | Type | Description |
|---|---|---|
| `text` | str | Text to paste – None: the clipboard. |

**Example** (✔ tested)

```python
import bpy, qt_shell

ss = qt_shell.api.spreadsheet()
cube = bpy.data.objects.get("Cube")
if cube is None:
    bpy.ops.mesh.primitive_cube_add()
    cube = bpy.context.active_object
bpy.context.view_layer.objects.active = cube
ss.set_mode("GEOMETRY")
ss.set_evaluated(False)
ss.set_domain("POINT")
x = ss.value(0, "position X")
ss.select_cells([0], ["position X"])
ss.paste(str(x))
```

#### Spreadsheet.export_csv

**Synopsis:** `Spreadsheet.export_csv(path)`  
**Returns:** str – the path

Saves the shown rows and columns as CSV (comma separated, UTF-8, full precision).

| Parameter | Type | Description |
|---|---|---|
| `path` | str | File path. |

**Example** (✔ tested)

```python
import bpy, qt_shell

ss = qt_shell.api.spreadsheet()
cube = bpy.data.objects.get("Cube")
if cube is None:
    bpy.ops.mesh.primitive_cube_add()
    cube = bpy.context.active_object
bpy.context.view_layer.objects.active = cube
ss.set_mode("GEOMETRY")
ss.set_evaluated(False)
ss.set_domain("POINT")
ss.export_csv("C:/out/vertices.csv")
```

#### Spreadsheet.select_in_view

**Synopsis:** `Spreadsheet.select_in_view()`  
**Returns:** int – rows selected

Selects the objects / bones of the selected rows (Objects mode) or the vertices / edges / faces of the selected rows (Geometry, Edit Mode) in the 3D view.

**Example** (✔ tested)

```python
import bpy, qt_shell

ss = qt_shell.api.spreadsheet()
for ob in bpy.context.view_layer.objects:
    ob.select_set(ob.type in {"MESH", "CAMERA"})
ss.set_mode("OBJECTS")
ss.select_cells([ss.rows()[0]])
ss.select_in_view()
```

#### Spreadsheet.refresh

**Synopsis:** `Spreadsheet.refresh(force=False)`  
**Returns:** None

Reads the data again (happens by itself after changes while the Spreadsheet is visible).

| Parameter | Type | Description |
|---|---|---|
| `force` | bool | Also when the panel is hidden. |

**Example** (✔ tested)

```python
import bpy, qt_shell

ss = qt_shell.api.spreadsheet()
ss.refresh(force=True)
```

### 15 Blue Pencil, burn-in and annotations

| Command | Description |
|---|---|
| [`data`](#data) | The scene's Blue Pencil data: {"layers": [{"name", "camera", "space", "frames": {frame: [strokes]}}, …]} (JSON in scene["qtshell_bluepencil"]). |
| [`commit`](#commit) | Writes the edited data back to the scene: saved with the file, one undo step. |
| [`new_layer`](#new_layer) | A new layer on top of the list (active). |
| [`insert_frame`](#insert_frame) | An empty drawing at frame f on the active layer. |
| [`duplicate_frame`](#duplicate_frame) | Copies the drawing shown before f to a new frame at f. |
| [`delete_frame`](#delete_frame) | Deletes the drawing at frame f of the active layer. |
| [`copy_frame`](#copy_frame) | Copies (or cuts) the drawing at frame f. |
| [`paste_frame`](#paste_frame) | Pastes the copied drawing at frame f. |
| [`step`](#step) | Goes to the previous / next drawing of the active layer. |
| [`retime`](#retime) | Retiming: "ABS" = exactly n frames between the drawings (1–6), "REL" = ±n frames after the drawing. |
| [`set_variant`](#set_variant) | The Blue Pencil drawing tool without switching the 3D view to Blue Pencil (shared by the Render View, the Animation Player and the Video Sequencer). |
| [`has_drawings`](#has_drawings) | True when a visible layer of the camera / window has strokes. |
| [`set_panel_space`](#set_panel_space) | The Blue Pencil panel's window tab (also where New Layer goes). |
| [`panel_space`](#panel_space) | The Blue Pencil panel's window tab. |
| [`new_space_layer`](#new_space_layer) | A new layer for a window (default: the panel's tab) with that window's camera (space_camera()). |
| [`space_camera`](#space_camera) | The camera a new layer of a window gets: the 3D view's camera when looking through it (else "" = the View), the render camera, the scene camera for the Animation Player, "" for the Video Sequencer. |
| [`set_enabled`](#set_enabled) | Burn In: Blue Pencil / annotations burnt into renders (Render → Burn In Drawings). |
| [`viewport_render`](#viewport_render) | The scene drawn like the 3D view at the render size (Viewport Render), with the drawings when overlays. |
| [`playblast`](#playblast) | Viewport Render Animation: PNG frames in the folder `playblast` next to the output frames. |
| [`burn_animation`](#burn_animation) | Copies the rendered frames with the drawings into the folder `overlay`. |
| [`add_stroke`](#add_stroke) | Adds a stroke to the active note layer of the 3D view's annotations (Blender data: scene.annotation). |

#### data

**Synopsis:** `qt_shell.bluepencil.data(scene=None)`  
**Returns:** dict

The scene's Blue Pencil data: {"layers": [{"name", "camera", "space", "frames": {frame: [strokes]}}, …]} (JSON in scene["qtshell_bluepencil"]). After editing it call commit().

| Parameter | Type | Description |
|---|---|---|
| `scene` | Scene | Default: the current scene. |

**Example** (✔ tested)

```python
import qt_shell.bluepencil as bp

for lay in bp.data()["layers"]:
    print(lay["name"], lay.get("space"), sorted(lay["frames"]))
```

#### commit

**Synopsis:** `qt_shell.bluepencil.commit(message, scene=None)`  
**Returns:** None

Writes the edited data back to the scene: saved with the file, one undo step.

| Parameter | Type | Description |
|---|---|---|
| `message` | str | Undo step name. |
| `scene` | Scene | Default: the current scene. |

**Example** (✔ tested)

```python
import qt_shell.bluepencil as bp

d = bp.data()
if d["layers"]:
    d["layers"][0]["name"] = "Notes"
bp.commit("Rename Layer")
```

#### new_layer

**Synopsis:** `qt_shell.bluepencil.new_layer(name=None, camera=None, state="ANIMATION", do_commit=True, space="VIEWPORT")`  
**Returns:** dict – the layer

A new layer on top of the list (active).

| Parameter | Type | Description |
|---|---|---|
| `name` | str | Layer name. |
| `camera` | str | Camera object name, "" = the View. |
| `state` | str | "ANIMATION" (keyed on frames) or "STATIC". |
| `do_commit` | bool | Save it at once. |
| `space` | str | "VIEWPORT", "RENDER", "ANIM" or "VIDEO" – the window it is drawn in. |

**Example** (✔ tested)

```python
import qt_shell.bluepencil as bp

lay = bp.new_layer("Notes", camera="")
print(lay["name"])
```

#### insert_frame

**Synopsis:** `qt_shell.bluepencil.insert_frame(f=None)`  
**Returns:** None

An empty drawing at frame f on the active layer.

| Parameter | Type | Description |
|---|---|---|
| `f` | int | Default: the current frame. |

**Example** (✔ tested)

```python
import qt_shell.bluepencil as bp

bp.new_layer("Keys", camera="")
bp.insert_frame(1)
bp.insert_frame(12)
```

#### duplicate_frame

**Synopsis:** `qt_shell.bluepencil.duplicate_frame(f=None)`  
**Returns:** None

Copies the drawing shown before f to a new frame at f.

| Parameter | Type | Description |
|---|---|---|
| `f` | int | Default: the current frame. |

**Example** (✔ tested)

```python
import qt_shell.bluepencil as bp

bp.new_layer("Keys", camera="")
bp.insert_frame(1)
bp.duplicate_frame(5)
```

#### delete_frame

**Synopsis:** `qt_shell.bluepencil.delete_frame(f=None)`  
**Returns:** None

Deletes the drawing at frame f of the active layer.

| Parameter | Type | Description |
|---|---|---|
| `f` | int | Default: the current frame. |

**Example** (✔ tested)

```python
import qt_shell.bluepencil as bp

bp.new_layer("Keys", camera="")
bp.insert_frame(3)
bp.delete_frame(3)
```

#### copy_frame

**Synopsis:** `qt_shell.bluepencil.copy_frame(f=None, cut=False)`  
**Returns:** None

Copies (or cuts) the drawing at frame f.

| Parameter | Type | Description |
|---|---|---|
| `f` | int | Default: the current frame. |
| `cut` | bool | Cut instead of copy. |

**Example** (✔ tested)

```python
import qt_shell.bluepencil as bp

bp.new_layer("Keys", camera="")
bp.insert_frame(1)
bp.copy_frame(1)
bp.paste_frame(10)
```

#### paste_frame

**Synopsis:** `qt_shell.bluepencil.paste_frame(f=None)`  
**Returns:** None

Pastes the copied drawing at frame f.

| Parameter | Type | Description |
|---|---|---|
| `f` | int | Default: the current frame. |

**Example** (✔ tested)

```python
import qt_shell.bluepencil as bp

bp.new_layer("Keys", camera="")
bp.insert_frame(1)
bp.copy_frame(1)
bp.paste_frame(20)
```

#### step

**Synopsis:** `qt_shell.bluepencil.step(direction)`  
**Returns:** None

Goes to the previous / next drawing of the active layer.

| Parameter | Type | Description |
|---|---|---|
| `direction` | int | 1 = next, -1 = previous. |

**Example** (✔ tested)

```python
import qt_shell.bluepencil as bp

bp.new_layer("Keys", camera="")
bp.insert_frame(1)
bp.insert_frame(8)
bp.step(-1)
```

#### retime

**Synopsis:** `qt_shell.bluepencil.retime(mode, n, selection=None)`  
**Returns:** None

Retiming: "ABS" = exactly n frames between the drawings (1–6), "REL" = ±n frames after the drawing.

| Parameter | Type | Description |
|---|---|---|
| `mode` | str | "ABS" or "REL". |
| `n` | int | Frames. |
| `selection` | list | Selected keys (Timeline); None = the drawing at the current frame. |

**Example** (✔ tested)

```python
import qt_shell.bluepencil as bp

bp.new_layer("Keys", camera="")
for f in (1, 3, 5):
    bp.insert_frame(f)
bp.retime("ABS", 2)
```

#### set_variant

**Synopsis:** `qt_shell.bluepencil.set_variant(tool)`  
**Returns:** None

The Blue Pencil drawing tool without switching the 3D view to Blue Pencil (shared by the Render View, the Animation Player and the Video Sequencer).

| Parameter | Type | Description |
|---|---|---|
| `tool` | str | PENCIL, BRUSH, ERASER, TEXT, LINE, ARROW, ELLIPSE, RECT or TRANSFORM. |

**Example** (✔ tested)

```python
import qt_shell.bluepencil as bp

bp.set_variant("BRUSH")
```

#### has_drawings

**Synopsis:** `qt_shell.bluepencil.has_drawings(cam, space="VIEWPORT")`  
**Returns:** bool

True when a visible layer of the camera / window has strokes.

| Parameter | Type | Description |
|---|---|---|
| `cam` | str | Camera object name, "" = the View. |
| `space` | str | VIEWPORT, RENDER, ANIM or VIDEO. |

**Example** (✔ tested)

```python
import qt_shell.bluepencil as bp

print(bp.has_drawings("", "VIEWPORT"))
```

#### set_panel_space

**Synopsis:** `qt_shell.bluepencil.set_panel_space(space)`  
**Returns:** None

The Blue Pencil panel's window tab (also where New Layer goes).

| Parameter | Type | Description |
|---|---|---|
| `space` | str | VIEWPORT, RENDER, ANIM or VIDEO. |

**Example** (✔ tested)

```python
import qt_shell.bluepencil as bp

bp.set_panel_space("RENDER")
print(bp.panel_space())
bp.set_panel_space("VIEWPORT")
```

#### panel_space

**Synopsis:** `qt_shell.bluepencil.panel_space()`  
**Returns:** str

The Blue Pencil panel's window tab.

**Example** (✔ tested)

```python
import qt_shell.bluepencil as bp

print(bp.panel_space())
```

#### new_space_layer

**Synopsis:** `qt_shell.bluepencil.new_space_layer(space=None)`  
**Returns:** dict – the layer

A new layer for a window (default: the panel's tab) with that window's camera (space_camera()).

| Parameter | Type | Description |
|---|---|---|
| `space` | str | VIEWPORT, RENDER, ANIM or VIDEO. |

**Example** (✔ tested)

```python
import qt_shell.bluepencil as bp

lay = bp.new_space_layer("ANIM")
print(lay["name"], lay["space"])
```

#### space_camera

**Synopsis:** `qt_shell.bluepencil.space_camera(space)`  
**Returns:** str

The camera a new layer of a window gets: the 3D view's camera when looking through it (else "" = the View), the render camera, the scene camera for the Animation Player, "" for the Video Sequencer.

| Parameter | Type | Description |
|---|---|---|
| `space` | str | VIEWPORT, RENDER, ANIM or VIDEO. |

**Example** (✔ tested)

```python
import qt_shell.bluepencil as bp

print(repr(bp.space_camera("VIEWPORT")))
```

#### set_enabled

**Synopsis:** `qt_shell.burnin.set_enabled(on)`  
**Returns:** None

Burn In: Blue Pencil / annotations burnt into renders (Render → Burn In Drawings).

| Parameter | Type | Description |
|---|---|---|
| `on` | bool | On / off. |

**Example** (✔ tested)

```python
import qt_shell.burnin as burnin

burnin.set_enabled(True)
burnin.set_enabled(False)
```

#### viewport_render

**Synopsis:** `qt_shell.burnin.viewport_render(scene=None, frame=None, overlays=True, vp=None)`  
**Returns:** QImage

The scene drawn like the 3D view at the render size (Viewport Render), with the drawings when overlays.

| Parameter | Type | Description |
|---|---|---|
| `scene` | Scene | Default: the current scene. |
| `frame` | int | Default: the current frame. |
| `overlays` | bool | Draw Blue Pencil / annotations. |
| `vp` | QWidget | The view; default the active one. |

**Example** (✔ tested)

```python
import qt_shell.burnin as burnin

img = burnin.viewport_render()
img.save("C:/out/viewport.png")
```

#### playblast

**Synopsis:** `qt_shell.burnin.playblast(scene=None, start=None, end=None, overlays=True, vp=None)`  
**Returns:** (frames written, folder or message)

Viewport Render Animation: PNG frames in the folder `playblast` next to the output frames.

| Parameter | Type | Description |
|---|---|---|
| `scene` | Scene | Default: the current scene. |
| `start` | int | First frame. |
| `end` | int | Last frame. |
| `overlays` | bool | Draw the drawings. |
| `vp` | QWidget | The view. |

**Example** (✔ tested)

```python
import bpy
import qt_shell.burnin as burnin

bpy.context.scene.render.filepath = "C:/out/shot_"
print(burnin.playblast(start=1, end=3))
```

#### burn_animation

**Synopsis:** `qt_shell.burnin.burn_animation(scene=None, start=None, end=None)`  
**Returns:** (frames written, message)

Copies the rendered frames with the drawings into the folder `overlay`.

| Parameter | Type | Description |
|---|---|---|
| `scene` | Scene | Default: the current scene. |
| `start` | int | First frame. |
| `end` | int | Last frame. |

**Example** (not run by the test – needs rendered frames)

```python
import qt_shell.burnin as burnin

print(burnin.burn_animation())         # after Render Animation
```

#### add_stroke

**Synopsis:** `qt_shell.annotate.add_stroke(coords, mode="3DSPACE")`  
**Returns:** None

Adds a stroke to the active note layer of the 3D view's annotations (Blender data: scene.annotation).

| Parameter | Type | Description |
|---|---|---|
| `coords` | list of (x, y, z) | Points. |
| `mode` | str | "3DSPACE" (world) – Blender's stroke placement. |

**Example** (✔ tested)

```python
import qt_shell.annotate as annotate

annotate.add_stroke([(0, 0, 0), (1, 0, 1), (2, 0, 0)])
```

### 15 Updates

| Command | Description |
|---|---|
| [`check_for_updates`](#check_for_updates) | Help → Check for Qt Shell Updates…: the dialog with newer GitHub releases, their notes and Install. |
| [`latest_release`](#latest_release) | {"version": (0, 72, 0), "tag", "name", "notes", "url", "zip", "date"} of the newest release on GitHub. |

#### check_for_updates

**Synopsis:** `qt_shell.api.check_for_updates()`  
**Returns:** dialog or None

Help → Check for Qt Shell Updates…: the dialog with newer GitHub releases, their notes and Install. The dialog has select_version("0.65.0"), selected() and install().

**Example** (✔ tested)

```python
import qt_shell.api as qs

dlg = qs.check_for_updates()
dlg.close()
```

#### latest_release

**Synopsis:** `qt_shell.api.latest_release()`  
**Returns:** dict or None

{"version": (0, 72, 0), "tag", "name", "notes", "url", "zip", "date"} of the newest release on GitHub. Blocks while it downloads; raises RuntimeError when Blender's online access is off.

**Example** (not run by the test – needs Blender's online access)

```python
import qt_shell.api as qs

rel = qs.latest_release()
print(rel["tag"], rel["date"])
```

### 15 Awesome Blender (Help menu)

The methods below belong to the object you get with `aw = qt_shell.api.awesome_blender(show=True)`.

| Command | Description |
|---|---|
| [`awesome_blender`](#awesome_blender) | Help → Awesome Blender: the community list github.com/agmmnn/awesome-blender (add-ons, AI / MCP tools, free models / textures / HDRIs, standalone programs, tutorials, communities) with search, filters and buttons that open the web page or the download page in the browser. |
| [`AwesomeWindow.search`](#awesomewindowsearch) | Types `text` into the search field (every word must match the name, description, tags or category) and returns the ids of the entries shown. |
| [`AwesomeWindow.entries`](#awesomewindowentries) | Every entry of the list (dicts: id, title, url, desc, tags, section, category, subgroup, repo, ext, install, bmin / bmax, stars, paid, licenses, links …), or only the ones shown now. |
| [`AwesomeWindow.entry`](#awesomewindowentry) | One entry – the selected one when id is None. |
| [`AwesomeWindow.categories`](#awesomewindowcategories) | (id, title) of the sections and their categories; '' = All. |
| [`AwesomeWindow.set_category`](#awesomewindowset_category) | Shows one section or category ('' = all). |
| [`AwesomeWindow.set_filters`](#awesomewindowset_filters) | The filters above the list (None = unchanged) and the order of the results. |
| [`AwesomeWindow.column_order`](#awesomewindowcolumn_order) | The result columns from left to right ('name', 'category', 'stars', 'licence'); drag a column title to change it. |
| [`AwesomeWindow.set_column_order`](#awesomewindowset_column_order) | Moves the result columns into this order (left to right) – like dragging their titles; columns not listed follow in their order. |
| [`AwesomeWindow.reset_column_order`](#awesomewindowreset_column_order) | Name, Category, ★, Licence again (also the header's right-click menu → Reset Column Order). |
| [`AwesomeWindow.column_widths`](#awesomewindowcolumn_widths) | Widths of the result columns in screen pixels: {'name', 'category', 'stars', 'licence'} – drag the divider between two titles to change one; the right-most column fills the rest. |
| [`AwesomeWindow.set_column_widths`](#awesomewindowset_column_widths) | Sets column widths in screen pixels, like dragging the dividers between the titles; kept for the next time (save=False: only now). |
| [`AwesomeWindow.fit_column`](#awesomewindowfit_column) | Makes a column as wide as its text – like a double click on the divider at its right edge. |
| [`AwesomeWindow.reset_column_widths`](#awesomewindowreset_column_widths) | The default column widths again (also the header's right-click menu → Reset Column Widths). |
| [`AwesomeWindow.sort_by`](#awesomewindowsort_by) | Sorts the results by a column, like a click on its title (the same column again reverses the order; ★ starts with the most stars). |
| [`AwesomeWindow.select`](#awesomewindowselect) | Selects an entry (clears the search / category / filters when they would hide it). |
| [`AwesomeWindow.selected`](#awesomewindowselected) | Id of the selected entry. |
| [`AwesomeWindow.website_url`](#awesomewindowwebsite_url) | The entry's web page (a collection without one: its first link). |
| [`AwesomeWindow.download_url`](#awesomewindowdownload_url) | Where to download it: the Blender Extensions page, the latest GitHub release, the repository ZIP or the shop page; None for web-only entries (tutorials, communities). |
| [`AwesomeWindow.open_website`](#awesomewindowopen_website) | Opens the web page in the default browser; returns the address. |
| [`AwesomeWindow.download`](#awesomewindowdownload) | Opens the download page in the default browser (the browser downloads – Qt Shell installs nothing). |
| [`AwesomeWindow.open_repository`](#awesomewindowopen_repository) | Opens the GitHub repository (None when the entry has none). |
| [`AwesomeWindow.copy_link`](#awesomewindowcopy_link) | Copies the web page's address to the clipboard. |
| [`AwesomeWindow.source_info`](#awesomewindowsource_info) | entries, fetched (date of the list), file, source of the list shown; recommended = tools, updated, file, source of the Recommended by Creators list. |
| [`AwesomeWindow.recommended`](#awesomewindowrecommended) | The Recommended by Creators tools (the window's first section, from readme_recommended_tools.md of the Qt Shell repository) – like entries(), plus author and price. |
| [`AwesomeWindow.update_recommended`](#awesomewindowupdate_recommended) | Downloads only the Recommended by Creators list from GitHub (readme_recommended_tools.md) and keeps it in the Qt Shell config folder; the window does it by itself when it opens if Blender's Allow Online Access is on. |
| [`AwesomeWindow.update`](#awesomewindowupdate) | Downloads the current list from GitHub (about 1.6 MB) and keeps it in the Qt Shell config folder. |

#### awesome_blender

**Synopsis:** `qt_shell.api.awesome_blender(show=False)`  
**Returns:** AwesomeWindow or None

Help → Awesome Blender: the community list github.com/agmmnn/awesome-blender (add-ons, AI / MCP tools, free models / textures / HDRIs, standalone programs, tutorials, communities) with search, filters and buttons that open the web page or the download page in the browser. show=True opens the window.

| Parameter | Type | Description |
|---|---|---|
| `show` | bool | Open (raise) the window. |

**Example** (✔ tested)

```python
import qt_shell
aw = qt_shell.api.awesome_blender(show=True)
print(aw.source_info())
```

#### AwesomeWindow.search

**Synopsis:** `AwesomeWindow.search(text='')`  
**Returns:** list of str

Types `text` into the search field (every word must match the name, description, tags or category) and returns the ids of the entries shown.

| Parameter | Type | Description |
|---|---|---|
| `text` | str | Words to look for; '' shows everything. |

**Example** (✔ tested)

```python
import qt_shell
aw = qt_shell.api.awesome_blender(show=True)
print(aw.search('retopology'))
```

#### AwesomeWindow.entries

**Synopsis:** `AwesomeWindow.entries(shown=False)`  
**Returns:** list of dict

Every entry of the list (dicts: id, title, url, desc, tags, section, category, subgroup, repo, ext, install, bmin / bmax, stars, paid, licenses, links …), or only the ones shown now.

| Parameter | Type | Description |
|---|---|---|
| `shown` | bool | Only the entries the window shows (search, category, filters). |

**Example** (✔ tested)

```python
import qt_shell
aw = qt_shell.api.awesome_blender(show=True)
addons = [e for e in aw.entries() if e['section'] == 'add-ons']
print(len(addons))
```

#### AwesomeWindow.entry

**Synopsis:** `AwesomeWindow.entry(id=None)`  
**Returns:** dict or None

One entry – the selected one when id is None. An unknown id raises LookupError with similar ids.

| Parameter | Type | Description |
|---|---|---|
| `id` | str | Entry id (see search / entries). |

**Example** (✔ tested)

```python
import qt_shell
aw = qt_shell.api.awesome_blender(show=True)
print(aw.entry(aw.search('looptools')[0]))
```

#### AwesomeWindow.categories

**Synopsis:** `AwesomeWindow.categories()`  
**Returns:** list of (str, str)

(id, title) of the sections and their categories; '' = All.

**Example** (✔ tested)

```python
import qt_shell
aw = qt_shell.api.awesome_blender(show=True)
print(aw.categories())
```

#### AwesomeWindow.set_category

**Synopsis:** `AwesomeWindow.set_category(id='')`  
**Returns:** None

Shows one section or category ('' = all). Unknown ids raise LookupError with the existing ones.

| Parameter | Type | Description |
|---|---|---|
| `id` | str | Section ('add-ons') or category ('add-ons/modeling') id. |

**Example** (✔ tested)

```python
import qt_shell
aw = qt_shell.api.awesome_blender(show=True)
aw.set_category('add-ons/modeling')
print(len(aw.entries(shown=True)))
aw.set_category('')
```

#### AwesomeWindow.set_filters

**Synopsis:** `AwesomeWindow.set_filters(free=None, open_source=None, fits_blender=None, sort=None)`  
**Returns:** None

The filters above the list (None = unchanged) and the order of the results.

| Parameter | Type | Description |
|---|---|---|
| `free` | bool | Hide paid products. |
| `open_source` | bool | Only entries with a repository or a GPL / MIT / CC0 licence. |
| `fits_blender` | bool | Hide add-ons that need a newer / older Blender. |
| `sort` | str | 'list', 'stars', 'stars_asc', 'new', 'name', 'name_desc', 'category', 'category_desc', 'licence' or 'licence_desc'. |

**Example** (✔ tested)

```python
import qt_shell
aw = qt_shell.api.awesome_blender(show=True)
aw.set_filters(free=True, sort='stars')
print(aw.entries(shown=True)[0]['title'])
aw.set_filters(free=False, sort='list')
```

#### AwesomeWindow.column_order

**Synopsis:** `AwesomeWindow.column_order()`  
**Returns:** list of str

The result columns from left to right ('name', 'category', 'stars', 'licence'); drag a column title to change it.

**Example** (✔ tested)

```python
import qt_shell
aw = qt_shell.api.awesome_blender(show=True)
print(aw.column_order())
```

#### AwesomeWindow.set_column_order

**Synopsis:** `AwesomeWindow.set_column_order(order, save=True)`  
**Returns:** list of str

Moves the result columns into this order (left to right) – like dragging their titles; columns not listed follow in their order. Kept for the next time (save=False: only now). Returns the new order.

| Parameter | Type | Description |
|---|---|---|
| `order` | list of str | Column names: 'name', 'category', 'stars', 'licence'. |
| `save` | bool | Keep the order in the Qt Shell settings. |

**Example** (✔ tested)

```python
import qt_shell
aw = qt_shell.api.awesome_blender(show=True)
old = aw.column_order()
print(aw.set_column_order(['name', 'stars']))
aw.set_column_order(old)
```

#### AwesomeWindow.reset_column_order

**Synopsis:** `AwesomeWindow.reset_column_order()`  
**Returns:** list of str

Name, Category, ★, Licence again (also the header's right-click menu → Reset Column Order).

**Example** (✔ tested)

```python
import qt_shell
aw = qt_shell.api.awesome_blender(show=True)
old = aw.column_order()
print(aw.reset_column_order())
aw.set_column_order(old)
```

#### AwesomeWindow.column_widths

**Synopsis:** `AwesomeWindow.column_widths()`  
**Returns:** dict

Widths of the result columns in screen pixels: {'name', 'category', 'stars', 'licence'} – drag the divider between two titles to change one; the right-most column fills the rest.

**Example** (✔ tested)

```python
import qt_shell
aw = qt_shell.api.awesome_blender(show=True)
print(aw.column_widths())
```

#### AwesomeWindow.set_column_widths

**Synopsis:** `AwesomeWindow.set_column_widths(save=True, **widths)`  
**Returns:** dict

Sets column widths in screen pixels, like dragging the dividers between the titles; kept for the next time (save=False: only now). Returns column_widths().

| Parameter | Type | Description |
|---|---|---|
| `widths` | int | name= / category= / stars= / licence= in pixels. |
| `save` | bool | Keep the widths in the Qt Shell settings. |

**Example** (✔ tested)

```python
import qt_shell
aw = qt_shell.api.awesome_blender(show=True)
old = aw.column_widths()
print(aw.set_column_widths(name=320, stars=70))
aw.set_column_widths(**old)
```

#### AwesomeWindow.fit_column

**Synopsis:** `AwesomeWindow.fit_column(column)`  
**Returns:** int

Makes a column as wide as its text – like a double click on the divider at its right edge. Returns the width.

| Parameter | Type | Description |
|---|---|---|
| `column` | str | 'name', 'category', 'stars' or 'licence'. |

**Example** (✔ tested)

```python
import qt_shell
aw = qt_shell.api.awesome_blender(show=True)
old = aw.column_widths()
print(aw.fit_column('category'))
aw.set_column_widths(**old)
```

#### AwesomeWindow.reset_column_widths

**Synopsis:** `AwesomeWindow.reset_column_widths()`  
**Returns:** dict

The default column widths again (also the header's right-click menu → Reset Column Widths).

**Example** (✔ tested)

```python
import qt_shell
aw = qt_shell.api.awesome_blender(show=True)
old = aw.column_widths()
print(aw.reset_column_widths())
aw.set_column_widths(**old)
```

#### AwesomeWindow.sort_by

**Synopsis:** `AwesomeWindow.sort_by(column, descending=None)`  
**Returns:** str

Sorts the results by a column, like a click on its title (the same column again reverses the order; ★ starts with the most stars). Returns the sort key now used (see set_filters).

| Parameter | Type | Description |
|---|---|---|
| `column` | str | 'name', 'category', 'stars' or 'licence'. |
| `descending` | bool | Z–A / most stars first; None = like a click. |

**Example** (✔ tested)

```python
import qt_shell
aw = qt_shell.api.awesome_blender(show=True)
aw.sort_by('licence')
print(aw.sort_by('licence'))   # licence_desc
print([e['title'] for e in aw.entries(shown=True)[:3]])
aw.set_filters(sort='list')
```

#### AwesomeWindow.select

**Synopsis:** `AwesomeWindow.select(id)`  
**Returns:** str

Selects an entry (clears the search / category / filters when they would hide it). Returns its id.

| Parameter | Type | Description |
|---|---|---|
| `id` | str | Entry id. |

**Example** (✔ tested)

```python
import qt_shell
aw = qt_shell.api.awesome_blender(show=True)
aw.select(aw.search('looptools')[0])
print(aw.selected())
```

#### AwesomeWindow.selected

**Synopsis:** `AwesomeWindow.selected()`  
**Returns:** str or None

Id of the selected entry.

**Example** (✔ tested)

```python
import qt_shell
aw = qt_shell.api.awesome_blender(show=True)
print(aw.selected())
```

#### AwesomeWindow.website_url

**Synopsis:** `AwesomeWindow.website_url(id=None)`  
**Returns:** str

The entry's web page (a collection without one: its first link).

| Parameter | Type | Description |
|---|---|---|
| `id` | str | Entry id (default: the selected one). |

**Example** (✔ tested)

```python
import qt_shell
aw = qt_shell.api.awesome_blender(show=True)
print(aw.website_url(aw.search('looptools')[0]))
```

#### AwesomeWindow.download_url

**Synopsis:** `AwesomeWindow.download_url(id=None)`  
**Returns:** str or None

Where to download it: the Blender Extensions page, the latest GitHub release, the repository ZIP or the shop page; None for web-only entries (tutorials, communities).

| Parameter | Type | Description |
|---|---|---|
| `id` | str | Entry id (default: the selected one). |

**Example** (✔ tested)

```python
import qt_shell
aw = qt_shell.api.awesome_blender(show=True)
print(aw.download_url(aw.search('looptools')[0]))
```

#### AwesomeWindow.open_website

**Synopsis:** `AwesomeWindow.open_website(id=None)`  
**Returns:** str

Opens the web page in the default browser; returns the address.

| Parameter | Type | Description |
|---|---|---|
| `id` | str | Entry id (default: the selected one). |

**Example** (not run by the test – opens the browser)

```python
import qt_shell
aw = qt_shell.api.awesome_blender(show=True)
aw.open_website(aw.search('looptools')[0])
```

#### AwesomeWindow.download

**Synopsis:** `AwesomeWindow.download(id=None)`  
**Returns:** str or None

Opens the download page in the default browser (the browser downloads – Qt Shell installs nothing).

| Parameter | Type | Description |
|---|---|---|
| `id` | str | Entry id (default: the selected one). |

**Example** (not run by the test – opens the browser)

```python
import qt_shell
aw = qt_shell.api.awesome_blender(show=True)
aw.download(aw.search('looptools')[0])
```

#### AwesomeWindow.open_repository

**Synopsis:** `AwesomeWindow.open_repository(id=None)`  
**Returns:** str or None

Opens the GitHub repository (None when the entry has none).

| Parameter | Type | Description |
|---|---|---|
| `id` | str | Entry id (default: the selected one). |

**Example** (not run by the test – opens the browser)

```python
import qt_shell
aw = qt_shell.api.awesome_blender(show=True)
aw.open_repository(aw.search('looptools')[0])
```

#### AwesomeWindow.copy_link

**Synopsis:** `AwesomeWindow.copy_link(id=None)`  
**Returns:** str

Copies the web page's address to the clipboard.

| Parameter | Type | Description |
|---|---|---|
| `id` | str | Entry id (default: the selected one). |

**Example** (✔ tested)

```python
import qt_shell
aw = qt_shell.api.awesome_blender(show=True)
print(aw.copy_link(aw.search('looptools')[0]))
```

#### AwesomeWindow.source_info

**Synopsis:** `AwesomeWindow.source_info()`  
**Returns:** dict

entries, fetched (date of the list), file, source of the list shown; recommended = tools, updated, file, source of the Recommended by Creators list.

**Example** (✔ tested)

```python
import qt_shell
aw = qt_shell.api.awesome_blender(show=True)
print(aw.source_info())
```

#### AwesomeWindow.recommended

**Synopsis:** `AwesomeWindow.recommended()`  
**Returns:** list of dict

The Recommended by Creators tools (the window's first section, from readme_recommended_tools.md of the Qt Shell repository) – like entries(), plus author and price.

**Example** (✔ tested)

```python
import qt_shell
aw = qt_shell.api.awesome_blender(show=True)
for e in aw.recommended():
    print(e['title'], '–', e['author'], '–', e['price'], e['url'])
aw.set_category('recommended')
```

#### AwesomeWindow.update_recommended

**Synopsis:** `AwesomeWindow.update_recommended(wait=False)`  
**Returns:** int or None

Downloads only the Recommended by Creators list from GitHub (readme_recommended_tools.md) and keeps it in the Qt Shell config folder; the window does it by itself when it opens if Blender's Allow Online Access is on.

| Parameter | Type | Description |
|---|---|---|
| `wait` | bool | Block and return the number of tools (else it runs in a thread and returns None). |

**Example** (not run by the test – )

```python
import qt_shell
aw = qt_shell.api.awesome_blender(show=True)
print(aw.update_recommended(wait=True))
```

#### AwesomeWindow.update

**Synopsis:** `AwesomeWindow.update(wait=False)`  
**Returns:** int or None

Downloads the current list from GitHub (about 1.6 MB) and keeps it in the Qt Shell config folder. In a thread; wait=True blocks and returns the number of entries.

| Parameter | Type | Description |
|---|---|---|
| `wait` | bool | Block until it is downloaded. |

**Example** (not run by the test – downloads from GitHub)

```python
import qt_shell
aw = qt_shell.api.awesome_blender(show=True)
print(aw.update(wait=True))
```

<!-- END COMMAND REFERENCE -->
