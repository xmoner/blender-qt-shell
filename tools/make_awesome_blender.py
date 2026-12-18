"""Makes qt_shell/awesome_blender.json – the copy of github.com/agmmnn/awesome-blender shipped with Qt Shell.

    python3 tools/make_awesome_blender.py [path/to/awesome-blender checkout]

Without a path it downloads web/public/catalog.json + web/src/data/github_meta.json from GitHub.
Runs outside Blender (awesome.compact needs no bpy).
"""
import importlib.util, json, os, subprocess, sys, time, types, urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.modules.setdefault("bpy", types.ModuleType("bpy"))
pyside = types.ModuleType("PySide6")
for n in ("QtCore", "QtGui", "QtWidgets"):
    setattr(pyside, n, types.SimpleNamespace(QObject=object, Signal=lambda *a: None, QWidget=object))
sys.modules.setdefault("PySide6", pyside)
pkg = types.ModuleType("qt_shell")
pkg.__path__ = [os.path.join(ROOT, "qt_shell")]
sys.modules["qt_shell"] = pkg
for n in ("bridge", "theme", "pytips", "keymap"):
    sys.modules[f"qt_shell.{n}"] = types.ModuleType(n)
spec = importlib.util.spec_from_file_location("qt_shell.awesome", os.path.join(ROOT, "qt_shell", "awesome.py"))
aw = importlib.util.module_from_spec(spec)
spec.loader.exec_module(aw)

if len(sys.argv) > 1:
    src = sys.argv[1]
    catalog = json.load(open(os.path.join(src, "web/public/catalog.json"), encoding="utf-8"))
    meta = json.load(open(os.path.join(src, "web/src/data/github_meta.json"), encoding="utf-8"))
    try:
        when = subprocess.check_output(["git", "-C", src, "log", "-1", "--format=%cd",
                                        "--date=format:%Y-%m-%d %H:%M"], text=True).strip()
    except Exception:
        when = time.strftime("%Y-%m-%d %H:%M")
else:
    get = lambda u: json.loads(urllib.request.urlopen(u, timeout=60).read().decode("utf-8"))
    catalog, meta, when = get(aw.CATALOG_URL), get(aw.META_URL), time.strftime("%Y-%m-%d %H:%M")
d = aw.compact(catalog, meta, when)
out = os.path.join(ROOT, "qt_shell", aw.FILE)
with open(out, "w", encoding="utf-8") as f:
    json.dump(d, f, ensure_ascii=False, separators=(",", ":"))
print(out, len(d["entries"]), "entries,", os.path.getsize(out) // 1024, "KB, list from", when)
