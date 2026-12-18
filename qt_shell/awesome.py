"""Help → Awesome Blender… – the community list github.com/agmmnn/awesome-blender inside Qt Shell.

About 600 add-ons, AI / MCP tools, free resources (models, textures, HDRIs …), standalone programs,
tutorials and communities, with search, filters (free, open source, fits this Blender), sorting and buttons
that open the web page or the download page (Blender Extensions, the latest GitHub release, the repository
ZIP or the shop page) in the default browser. Qt Shell never downloads or installs anything itself.

Data: the list's own catalog (`web/public/catalog.json` + GitHub stars from `web/src/data/github_meta.json`,
CC0) reduced to English (`compact`). A copy ships with the add-on (`awesome_blender.json`, made by
`tools/make_awesome_blender.py`); *Update from GitHub* fetches the current list in a thread and keeps it in
the Qt Shell config folder (only on that click – Blender's "Allow Online Access" may be off).
Recommended by Creators: Qt Shell's own list – `readme_recommended_tools.md` in the Qt Shell repository
(`parse_recommended`: '## Category', '### Tool', '- Field: value', description), shown as the first section.
A copy ships with the add-on; the window reads the current one from GitHub when it opens (only with Blender's
Allow Online Access on) and on *Update from GitHub*; the newer one by its 'Updated:' date wins.
Python: qt_shell.api.awesome_blender().
"""
import json
import os
import re
import threading
import time
import urllib.request

import bpy
from PySide6 import QtCore, QtGui, QtWidgets

from . import bridge, theme, pytips, keymap

REPO = "agmmnn/awesome-blender"
PAGE = f"https://github.com/{REPO}"
RAW = f"https://raw.githubusercontent.com/{REPO}/HEAD/"     # the default branch (master)
CATALOG_URL = RAW + "web/public/catalog.json"
META_URL = RAW + "web/src/data/github_meta.json"
FILE = "awesome_blender.json"
# "Recommended by Creators" – Qt Shell's own list (readme_recommended_tools.md in the Qt Shell repository)
REC_REPO = "xmoner/blender-qt-shell"
REC_FILE = "readme_recommended_tools.md"
REC_URL = f"https://raw.githubusercontent.com/{REC_REPO}/HEAD/{REC_FILE}"
REC_PAGE = f"https://github.com/{REC_REPO}/blob/main/{REC_FILE}"
REC_BUNDLED = os.path.join(os.path.dirname(__file__), REC_FILE)
REC_SECTION = "recommended"
REC_TITLE = "Recommended by Creators"
REC_EMOJI = "⭐"
REC_COLOR = "#f2c14e"
BUNDLED = os.path.join(os.path.dirname(__file__), FILE)
PY = "import qt_shell\naw = qt_shell.api.awesome_blender(show=True)\n"

LICENSES = {"gpl": "GPL", "mit": "MIT", "zero": "CC0", "cc": "CC", "by": "CC BY", "nc": "CC NC"}
OPEN_LICENSES = {"gpl", "mit", "zero"}
KIND_SYMBOL = {"video": "▷", "playlist": "☰", "channel": "☷", "doc": "🧾", "course": "📦"}
SORTS = [("list", "List order"), ("stars", "Most GitHub stars"), ("stars_asc", "Fewest GitHub stars"),
         ("new", "Newest first"), ("name", "Name A–Z"), ("name_desc", "Name Z–A"),
         ("category", "Category A–Z"), ("category_desc", "Category Z–A"),
         ("licence", "Licence A–Z"), ("licence_desc", "Licence Z–A")]
COL_KEY = "awesome/columns"         # QSettings: column order, e.g. "name,stars,category,licence"
WIDTH_KEY = "awesome/column_widths"  # QSettings: column widths, e.g. "name=260,category=170,stars=55,licence=80"
COL_WIDTHS = {"name": 260, "category": 170, "stars": 55, "licence": 80}     # defaults (before theme.px)
# result columns: (name, ascending sort key, descending sort key, the first click sorts descending)
COLUMNS = [("name", "name", "name_desc", False), ("category", "category", "category_desc", False),
           ("stars", "stars_asc", "stars", True), ("licence", "licence", "licence_desc", False)]


def sort_entries(res, key, cat_title=lambda e: ""):
    """Sorts entries in place by a SORTS key; empty categories / licences stay at the end either way."""
    title = lambda e: e["title"].lower()
    lic = lambda e: ", ".join(LICENSES.get(l, l) for l in e["licenses"]).lower()
    desc = key.endswith("_desc")
    base = key[:-5] if desc else key
    if base == "stars":
        res.sort(key=lambda e: (-e["stars"], title(e)))
    elif key == "stars_asc":
        res.sort(key=lambda e: (e["stars"], title(e)))
    elif base == "new":
        res.sort(key=lambda e: e.get("added") or "", reverse=True)
    elif base in ("name", "category", "licence"):
        get = {"name": title, "category": lambda e: cat_title(e).lower(), "licence": lic}[base]
        full = sorted((e for e in res if get(e)), key=title)       # ties stay A–Z by name (stable sort)
        full.sort(key=get, reverse=desc)
        res[:] = full + sorted((e for e in res if not get(e)), key=title)
    return res

# ------------------------------------------------------------------ data
def _en(v):
    if isinstance(v, dict):
        return v.get("en") or next(iter(v.values()), "")
    return v or ""


def compact(catalog, meta=None, fetched=""):
    """The list's catalog.json (+ github_meta.json) → a small English-only dict: sections + flat entries."""
    meta = meta or {}
    sections, entries = [], []
    for s in catalog.get("sections", []):
        cats = []
        for c in s.get("categories", []):
            cats.append({"id": c["id"], "emoji": c.get("emoji") or "", "title": _en(c.get("title"))})
            stack = list(c.get("entries") or [])
            while stack:
                e = stack.pop(0)
                stack[0:0] = list(e.get("entries") or [])       # collections: their items follow them
                if not e.get("url") and not e.get("secondaryLinks"):
                    continue
                repo = e.get("githubRepo")
                m = meta.get(repo) or {} if repo else {}
                bl = e.get("blender") or {}
                entries.append({
                    "id": e["id"], "kind": e.get("kind") or "item", "section": s["id"], "category": c["id"],
                    "subgroup": _en(e.get("subgroup")), "title": _en(e.get("title")),
                    "url": e.get("url") or "", "desc": _en(e.get("description")),
                    "tags": list(e.get("tags") or []), "paid": bool(e.get("isPaid")),
                    "licenses": list(e.get("licenses") or []), "repo": repo or "",
                    "ext": e.get("blenderExtensionId") or "", "install": e.get("install") or "",
                    "bmin": str(bl.get("min") or ""), "bmax": str(bl.get("max") or ""),
                    "links": [[_en(l.get("label")), l.get("url", ""), l.get("type", "")]
                              for l in e.get("secondaryLinks") or [] if l.get("url")],
                    "media": e.get("mediaType") or "", "added": e.get("addedAt") or "",
                    "stars": int(m.get("stars") or 0), "archived": bool(m.get("isArchived")),
                })
        sections.append({"id": s["id"], "emoji": s.get("emoji") or "", "title": _en(s.get("title")),
                         "categories": cats})
    seen, uniq = set(), []
    for e in entries:                       # ids are unique per list – keep the first if not
        key = e["id"]
        n = 2
        while key in seen:
            key = f"{e['id']}-{n}"
            n += 1
        e["id"] = key
        seen.add(key)
        uniq.append(e)
    return {"source": PAGE, "version": catalog.get("version", ""), "fetched": fetched,
            "sections": sections, "entries": uniq}


def _slug(t):
    return re.sub(r"[^a-z0-9]+", "-", (t or "").lower()).strip("-") or "item"


REC_FIELDS = {"link": "url", "url": "url", "website": "url", "author": "author", "price": "price",
              "tags": "tags", "repo": "repo", "repository": "repo", "licence": "licenses", "license": "licenses",
              "blender": "bmin", "download": "dl", "extension": "ext"}
_LIC = {"gpl": "gpl", "gplv2": "gpl", "gplv3": "gpl", "mit": "mit", "cc0": "zero", "zero": "zero", "cc": "cc",
        "cc-by": "by", "cc by": "by"}


def parse_recommended(text):
    """readme_recommended_tools.md → {'updated', 'categories': [{'id','title'}], 'entries': [...]} in the entry
    format of compact() (section 'recommended'). '## Category', '### Tool', '- Field: value' lines, then the
    description; HTML comments are skipped."""
    text = re.sub(r"<!--.*?-->", "", text or "", flags=re.S)
    m = re.search(r"^\s*Updated:\s*(\S+)", text, re.M | re.I)
    out = {"updated": m.group(1) if m else "", "categories": [], "entries": []}
    cat = None
    cur = None
    seen = set()

    def finish():
        if cur and cur.get("url"):
            cur["desc"] = " ".join(" ".join(cur.pop("_desc")).split())
            out["entries"].append(cur)

    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("### "):
            finish()
            title = line[4:].strip()
            if cat is None:
                cat = {"id": f"{REC_SECTION}/tools", "emoji": "", "title": "Tools"}
                out["categories"].append(cat)
            key = f"{REC_SECTION}/{_slug(title)}"
            n = 2
            while key in seen:
                key = f"{REC_SECTION}/{_slug(title)}-{n}"
                n += 1
            seen.add(key)
            cur = {"id": key, "kind": "item", "section": REC_SECTION, "category": cat["id"], "subgroup": "",
                   "title": title, "url": "", "desc": "", "tags": [], "paid": False, "licenses": [], "repo": "",
                   "ext": "", "install": "", "bmin": "", "bmax": "", "links": [], "media": "", "added": "",
                   "stars": 0, "archived": False, "author": "", "price": "", "dl": "", "recommended": True,
                   "_desc": []}
        elif line.startswith("## "):
            finish()
            cur = None
            title = line[3:].strip()
            cat = {"id": f"{REC_SECTION}/{_slug(title)}", "emoji": "", "title": title}
            if all(c["id"] != cat["id"] for c in out["categories"]):
                out["categories"].append(cat)
        elif line.startswith("# "):
            continue
        elif cur is not None:
            fm = re.match(r"^[-*]\s*([A-Za-z ]+?)\s*:\s*(.+)$", line)
            field = REC_FIELDS.get(fm.group(1).strip().lower()) if fm else None
            if field:
                val = fm.group(2).strip()
                lm = re.match(r"^\[[^\]]*\]\((.+)\)$", val)       # [text](url) → url
                if lm:
                    val = lm.group(1)
                if field == "tags":
                    cur["tags"] = [t.strip() for t in val.split(",") if t.strip()]
                elif field == "licenses":
                    cur["licenses"] = [_LIC.get(l.strip().lower(), l.strip()) for l in val.split(",") if l.strip()]
                elif field == "price":
                    cur["price"] = val
                    cur["paid"] = val.lower() not in ("free", "0", "$0", "0 €", "pay what you want", "name a fair price")
                else:
                    cur[field] = val
            elif line:
                cur["_desc"].append(line)
    finish()
    for e in out["entries"]:
        if e["dl"]:
            e["links"].append(["Download", e["dl"], "download"])
    return out


def rec_cache_path():
    return os.path.join(os.path.dirname(cache_path()), REC_FILE)


def load_recommended():
    """The newest Recommended by Creators list (by its 'Updated:' date): the copy fetched from GitHub or the one
    shipped with Qt Shell. Adds '_path'."""
    best = None
    for p in (rec_cache_path(), REC_BUNDLED):
        try:
            with open(p, encoding="utf-8") as f:
                d = parse_recommended(f.read())
            d["_path"] = p
            if best is None or d["updated"] > best["updated"]:
                best = d
        except Exception:
            pass
    return best or {"updated": "", "categories": [], "entries": [], "_path": ""}


def fetch_recommended(path=None):
    """Downloads readme_recommended_tools.md from the Qt Shell repository, saves it and returns it parsed."""
    text = _get(REC_URL, timeout=20).decode("utf-8")
    d = parse_recommended(text)
    if not d["entries"]:
        raise ValueError(f"{REC_FILE} on GitHub has no tools")
    path = path or rec_cache_path()
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)
    d["_path"] = path
    return d


def merge_recommended(data, rec):
    """The awesome-blender list with Recommended by Creators as its first section."""
    d = dict(data)
    d["sections"] = ([{"id": REC_SECTION, "emoji": REC_EMOJI, "title": REC_TITLE, "categories": rec["categories"]}]
                     + [s for s in data.get("sections", []) if s["id"] != REC_SECTION])
    d["entries"] = list(rec["entries"]) + [e for e in data.get("entries", []) if e.get("section") != REC_SECTION]
    return d


def cache_path():
    try:
        d = bpy.utils.user_resource("CONFIG", path="qt_shell", create=True)
    except Exception:
        d = os.path.join(os.path.expanduser("~"), ".qt_shell")
        os.makedirs(d, exist_ok=True)
    return os.path.join(d, FILE)


def load():
    """The newest list: the one fetched with Update from GitHub, else the copy shipped with Qt Shell."""
    best = None
    for p in (cache_path(), BUNDLED):
        try:
            with open(p, encoding="utf-8") as f:
                d = json.load(f)
            d["_path"] = p
            if best is None or (d.get("fetched") or "") > (best.get("fetched") or ""):
                best = d
        except Exception:
            pass
    return best or {"source": PAGE, "fetched": "", "sections": [], "entries": []}


def _get(url, timeout=30):
    req = urllib.request.Request(url, headers={"User-Agent": "QtShell-awesome-blender"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def fetch(path=None):
    """Downloads the current list from GitHub, saves it (Qt Shell config folder) and returns it."""
    catalog = json.loads(_get(CATALOG_URL).decode("utf-8"))
    try:
        meta = json.loads(_get(META_URL).decode("utf-8"))
    except Exception:
        meta = {}
    d = compact(catalog, meta, time.strftime("%Y-%m-%d %H:%M"))
    if not d["entries"]:
        raise ValueError("the downloaded list has no entries")
    path = path or cache_path()
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, path)
    d["_path"] = path
    return d


def _ver(s):
    try:
        return tuple(int(x) for x in re.findall(r"\d+", s)[:2]) or None
    except Exception:
        return None


def fits_blender(e, version=None):
    """True unless the entry says it needs a newer / older Blender than this one."""
    v = tuple(version or bpy.app.version)[:2]
    lo, hi = _ver(e.get("bmin", "")), _ver(e.get("bmax", ""))
    return not ((lo and v < lo) or (hi and v > hi))


def is_open(e):
    return bool(e.get("repo")) or any(l in OPEN_LICENSES for l in e.get("licenses", []))


def download(e):
    """(label, url, explanation) of the best download place of an entry, or None (web pages only)."""
    repo, ext, inst = e.get("repo"), e.get("ext"), e.get("install")
    if e.get("recommended") and not ext and not repo:
        u = e.get("dl") or e.get("url")
        if not u:
            return None
        price = e.get("price") or ("paid" if e.get("paid") else "")
        why = (f"{price} – get it on its page" if price else "Get it on its page")
        if "gumroad.com" in u and not e.get("paid"):
            why += " (Gumroad: type 0 as the price, then click “I want this!”)"
        return ("Download Page", u, why)
    market = next((u for _l, u, t in e.get("links", []) if t == "market"), "")
    if ext:
        return ("Download (Blender Extensions)", f"https://extensions.blender.org/add-ons/{ext}/",
                "The extension's page on extensions.blender.org – Download there, then drag the .zip into Blender "
                "or Edit → Preferences → Get Extensions → Install from Disk")
    if repo and inst in ("github-release", "standalone", "zip", "other", ""):
        if inst == "github-release" or inst == "standalone":
            return ("Latest Release (GitHub)", f"https://github.com/{repo}/releases/latest",
                    "The latest release on GitHub – download the .zip / installer from its Assets")
        return ("Download ZIP (GitHub)", f"https://github.com/{repo}/archive/HEAD.zip",
                "The repository as a .zip (the default branch) – for add-ons: Edit → Preferences → Add-ons → "
                "Install from Disk")
    if repo and inst == "pip":
        return ("Repository (pip)", f"https://github.com/{repo}", "Installed with pip – see the repository")
    if e.get("paid") or inst == "marketplace":
        u = market or e.get("url")
        if not u:
            return None
        if e.get("paid"):
            why = "A paid product – buy / download it on its shop page"
        elif repo:
            why = "Its shop page (Superhive / Gumroad – often pay what you want); the GitHub button opens the free repository"
        else:
            why = "Its shop page (Superhive / Gumroad – often free or pay what you want)"
        return ("Shop Page", u, why)
    if inst in ("zip", "standalone", "extensions", "github-release") and e.get("url"):
        return ("Download Page", e["url"], "The download page")
    return None


def shiboken_ok(w):
    try:
        import shiboken6
        return shiboken6.isValid(w)
    except Exception:
        return True


def stars_text(n):
    if not n:
        return ""
    return f"{n / 1000:.1f}k".replace(".0k", "k") if n >= 1000 else str(n)


# ------------------------------------------------------------------ window
class _Bridge(QtCore.QObject):
    done = QtCore.Signal(object, object)


class AwesomeWindow(QtWidgets.QWidget):
    """Help → Awesome Blender: search the list, open web / download pages."""

    def __init__(self, win):
        super().__init__(win, QtCore.Qt.Window)
        self.win = win
        self.setObjectName("AwesomeBlender")
        self.setWindowTitle("Awesome Blender")
        self.data = {"entries": [], "sections": []}
        self.by_id = {}
        self.cat_titles = {}
        self.sec_titles = {}
        self._shown = []
        self._busy = False
        self._rec_busy = False
        self._last_error = ""
        self.awesome = None
        self.rec = None
        self._build()
        self.resize(theme.px(1180), theme.px(720))
        self.reload()
        if getattr(bpy.app, "online_access", False):    # Blender's "Allow Online Access"
            self.update_recommended()

    # ---------------- UI
    def _build(self):
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(8, 8, 8, 6)
        lay.setSpacing(6)

        top = QtWidgets.QHBoxLayout()
        self.search_edit = QtWidgets.QLineEdit(self)
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.setPlaceholderText("Search name, description, tags …")
        keymap.tip(self.search_edit, "Search the list – every word must match the name, description, tags or "
                                     "category ({awe.search})")
        self.search_edit.textChanged.connect(lambda _t: self._filter_soon())
        self.search_edit.returnPressed.connect(self._open_first)
        pytips.tag(self.search_edit, PY + "print(aw.search('retopology'))")
        top.addWidget(self.search_edit, 1)
        self.free_chk = QtWidgets.QCheckBox("Free only", self)
        self.free_chk.setToolTip("Hide paid products (💰)")
        self.open_chk = QtWidgets.QCheckBox("Open source", self)
        self.open_chk.setToolTip("Only entries with a repository or a GPL / MIT / CC0 licence")
        self.fits_chk = QtWidgets.QCheckBox(f"Fits Blender {bpy.app.version[0]}.{bpy.app.version[1]}", self)
        self.fits_chk.setToolTip("Hide add-ons that say they need a newer or older Blender than this one")
        for chk, name in ((self.free_chk, "free"), (self.open_chk, "open_source"), (self.fits_chk, "fits_blender")):
            chk.toggled.connect(lambda _c=False: self._filter())
            pytips.tag(chk, PY + f"aw.set_filters({name}=True)")
            top.addWidget(chk)
        self.sort_combo = QtWidgets.QComboBox(self)
        for key, label in SORTS:
            self.sort_combo.addItem(label, key)
        self.sort_combo.setToolTip("Order of the results")
        self.sort_combo.currentIndexChanged.connect(lambda _i: self._filter())
        pytips.tag(self.sort_combo, PY + "aw.set_filters(sort='stars')   # 'list', 'stars', 'stars_asc', 'new', 'name', "
                               "'name_desc', 'category', 'category_desc', 'licence', 'licence_desc'")
        top.addWidget(self.sort_combo)
        lay.addLayout(top)

        split = QtWidgets.QSplitter(QtCore.Qt.Horizontal, self)
        self.cat_tree = QtWidgets.QTreeWidget(split)
        self.cat_tree.setHeaderHidden(True)
        self.cat_tree.setMinimumWidth(theme.px(190))
        self.cat_tree.setToolTip("Sections and categories of the list")
        self.cat_tree.currentItemChanged.connect(lambda *_a: self._filter())
        pytips.tag(self.cat_tree, PY + "print(aw.categories())")    # rows: qtshell_python_at (real ids)

        self.list = QtWidgets.QTreeWidget(split)
        self.list.setRootIsDecorated(False)
        self.list.setUniformRowHeights(True)
        self.list.setHeaderLabels(["Name", "Category", "★", "Licence"])
        self.list.setSortingEnabled(False)
        self.list.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
        hdr = self.list.header()
        hdr.setStretchLastSection(True)          # the right-most column fills the rest
        hdr.setSectionResizeMode(QtWidgets.QHeaderView.Interactive)   # drag a divider to resize a column
        hdr.setMinimumSectionSize(theme.px(28))
        for i, n in enumerate(c[0] for c in COLUMNS):
            hdr.resizeSection(i, theme.px(COL_WIDTHS[n]))
        hdr.setSectionsClickable(True)
        hdr.setSortIndicatorShown(True)
        hdr.sectionClicked.connect(lambda col: self.sort_by(COLUMNS[col][0]))
        hdr.setSectionsMovable(True)
        hdr.setFirstSectionMovable(True)
        hdr.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
        hdr.customContextMenuRequested.connect(self._header_menu)
        hdr.setToolTip("Click a column title to sort by it – click again to reverse the order.\n"
                       "Drag the divider between two titles to make a column wider / narrower "
                       "(double click it: fit the text).\n"
                       "Drag a column title left / right to move the column (right-click: Reset Column Order / Widths)")
        pytips.tag(hdr, PY + "aw.sort_by('stars')   # 'name', 'category', 'stars', 'licence'\n"
                             "aw.sort_by('name', descending=True)\n"
                             "print(aw.column_order())\n"
                             "aw.set_column_order(['name', 'stars', 'category', 'licence'])\n"
                             "print(aw.column_widths())\n"
                             "aw.set_column_widths(name=300, category=180)")
        self._restore_columns()
        hdr.sectionMoved.connect(lambda *_a: self._save_columns())
        self._width_timer = QtCore.QTimer(self)
        self._width_timer.setSingleShot(True)
        self._width_timer.setInterval(400)
        self._width_timer.timeout.connect(self._save_widths)
        hdr.sectionResized.connect(lambda *_a: self._width_timer.start())
        self.list.currentItemChanged.connect(lambda *_a: self._show_current())
        self.list.itemDoubleClicked.connect(lambda *_a: self._ui(self.open_website))
        self.list.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
        self.list.customContextMenuRequested.connect(self._context_menu)
        keymap.tip(self.list, "Double click / {awe.open} opens the web page, {awe.download} the download page, "
                              "{awe.copy} copies the link")

        side = QtWidgets.QWidget(split)
        sl = QtWidgets.QVBoxLayout(side)
        sl.setContentsMargins(6, 0, 0, 0)
        self.detail = QtWidgets.QLabel(side)
        self.detail.setWordWrap(True)
        self.detail.setTextFormat(QtCore.Qt.RichText)
        self.detail.setAlignment(QtCore.Qt.AlignTop | QtCore.Qt.AlignLeft)
        self.detail.setTextInteractionFlags(QtCore.Qt.TextBrowserInteraction)
        self.detail.setOpenExternalLinks(False)
        self.detail.linkActivated.connect(self._open_link)
        scroll = QtWidgets.QScrollArea(side)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
        scroll.setWidget(self.detail)
        sl.addWidget(scroll, 1)
        btns = QtWidgets.QGridLayout()
        self.web_btn = QtWidgets.QPushButton("Open Website", side)
        self.dl_btn = QtWidgets.QPushButton("Download", side)
        self.gh_btn = QtWidgets.QPushButton("GitHub", side)
        self.copy_btn = QtWidgets.QPushButton("Copy Link", side)
        keymap.tip(self.web_btn, "Opens the web page in your browser ({awe.open})")
        keymap.tip(self.copy_btn, "Copies the web page's address ({awe.copy})")
        self.gh_btn.setToolTip("Opens the GitHub repository")
        self.web_btn.clicked.connect(lambda _=False: self._ui(self.open_website))
        self.dl_btn.clicked.connect(lambda _=False: self._ui(self.download))
        self.gh_btn.clicked.connect(lambda _=False: self._ui(self.open_repository))
        self.copy_btn.clicked.connect(lambda _=False: self._ui(self.copy_link))
        btns.addWidget(self.web_btn, 0, 0)
        btns.addWidget(self.dl_btn, 0, 1)
        btns.addWidget(self.gh_btn, 1, 0)
        btns.addWidget(self.copy_btn, 1, 1)
        sl.addLayout(btns)
        split.addWidget(self.cat_tree)
        split.addWidget(self.list)
        split.addWidget(side)
        split.setStretchFactor(0, 0)
        split.setStretchFactor(1, 3)
        split.setStretchFactor(2, 2)
        split.setSizes([theme.px(260), theme.px(530), theme.px(390)])
        lay.addWidget(split, 1)

        bottom = QtWidgets.QHBoxLayout()
        self.info = QtWidgets.QLabel(self)
        self.info.setTextFormat(QtCore.Qt.RichText)
        self.info.linkActivated.connect(self._open_link)
        bottom.addWidget(self.info, 1)
        self.update_btn = QtWidgets.QPushButton("Update from GitHub", self)
        self.update_btn.setToolTip("Downloads the current list from github.com/agmmnn/awesome-blender "
                                   f"(about 1.6 MB) and the {REC_TITLE} list ({REC_FILE} of the Qt Shell "
                                   "repository) and keeps them for the next time")
        self.update_btn.clicked.connect(lambda _=False: self.update())
        pytips.tag(self.update_btn, PY + "aw.update()")
        bottom.addWidget(self.update_btn)
        lay.addLayout(bottom)

        self._timer = QtCore.QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(120)
        self._timer.timeout.connect(self._filter)

    # ---------------- data → UI
    def reload(self, data=None, rec=None):
        """Shows the list (`data` / `rec` or the newest saved ones) again."""
        self.awesome = data or (self.awesome if self.awesome is not None and rec is not None else load())
        self.rec = rec or load_recommended()
        self.data = merge_recommended(self.awesome, self.rec)
        ents = self.data.get("entries", [])
        self.by_id = {e["id"]: e for e in ents}
        self.sec_titles = {s["id"]: f"{s['emoji']} {s['title']}".strip() for s in self.data.get("sections", [])}
        self.cat_titles = {c["id"]: f"{c['emoji']} {c['title']}".strip()
                           for s in self.data.get("sections", []) for c in s["categories"]}
        self.cat_names = {c["id"]: c["title"] for s in self.data.get("sections", []) for c in s["categories"]}
        for e in ents:
            e["_hay"] = " ".join([e["title"], e["desc"], e["subgroup"], " ".join(e["tags"]),
                                  self.cat_titles.get(e["category"], ""), e.get("repo", "")]).lower()
        cur = self.current_category()
        self.cat_tree.blockSignals(True)
        self.cat_tree.clear()
        count = {}
        for e in ents:
            count[e["category"]] = count.get(e["category"], 0) + 1
            count[e["section"]] = count.get(e["section"], 0) + 1
        root = QtWidgets.QTreeWidgetItem(self.cat_tree, [f"All  ({len(ents)})"])
        root.setData(0, QtCore.Qt.UserRole, "")
        for s in self.data.get("sections", []):
            si = QtWidgets.QTreeWidgetItem(self.cat_tree, [f"{self.sec_titles[s['id']]}  ({count.get(s['id'], 0)})"])
            si.setData(0, QtCore.Qt.UserRole, s["id"])
            if s["id"] == REC_SECTION:
                f = si.font(0)
                f.setBold(True)
                si.setFont(0, f)
                si.setForeground(0, QtGui.QBrush(QtGui.QColor(REC_COLOR)))
                si.setToolTip(0, "Tools the Qt Shell creators use and recommend – read from "
                                 f"{REC_FILE} on GitHub")
                si.setExpanded(True)
            for c in s["categories"]:
                ci = QtWidgets.QTreeWidgetItem(si, [f"{self.cat_titles[c['id']]}  ({count.get(c['id'], 0)})"])
                ci.setData(0, QtCore.Qt.UserRole, c["id"])
        self.cat_tree.blockSignals(False)
        self.set_category(cur or "")
        self._info()

    def _info(self, extra=""):
        d = self.data
        when = d.get("fetched") or "?"
        src = "shipped with Qt Shell" if d.get("_path") == BUNDLED else "downloaded"
        rec = self.rec or {}
        nrec = len(rec.get("entries", []))
        txt = (f"{len(d.get('entries', [])) - nrec} entries · list from {when} ({src}) · "
               f'<a style="color:#7fb8ff" href="{PAGE}">github.com/{REPO}</a> (CC0) · '
               f'<a style="color:{REC_COLOR}" href="{REC_PAGE}">{REC_EMOJI} {nrec} recommended</a>'
               + (f" ({rec['updated']})" if rec.get("updated") else ""))
        if extra:
            txt += f" · {extra}"
        self.info.setText(txt)

    def current_category(self):
        it = self.cat_tree.currentItem()
        return it.data(0, QtCore.Qt.UserRole) if it is not None else ""

    def _filter_soon(self):
        self._timer.start()

    def _matches(self, e, words, cat):
        if cat and e["category"] != cat and e["section"] != cat:
            return False
        if self.free_chk.isChecked() and e["paid"]:
            return False
        if self.open_chk.isChecked() and not is_open(e):
            return False
        if self.fits_chk.isChecked() and not fits_blender(e):
            return False
        return all(w in e["_hay"] for w in words)

    def _filter(self):
        words = self.search_edit.text().lower().split()
        cat = self.current_category()
        res = [e for e in self.data.get("entries", []) if self._matches(e, words, cat)]
        key = self.sort_combo.currentData()
        sort_entries(res, key, lambda e: self.cat_names.get(e["category"], ""))
        self._sort_indicator(key)
        cur = self.selected()
        self._shown = [e["id"] for e in res]
        self.list.blockSignals(True)
        self.list.clear()
        keep = None
        items = []
        for e in res:
            title = e["title"]
            sym = KIND_SYMBOL.get(e.get("media"), "")
            if sym:
                title = f"{sym} {title}"
            if e["paid"]:
                title += "  💰"
            if e.get("archived"):
                title += "  (archived)"
            if e.get("recommended"):
                title = f"{REC_EMOJI} {title}"
            lic = ", ".join(LICENSES.get(l, l) for l in e["licenses"])
            it = QtWidgets.QTreeWidgetItem([title, self.cat_titles.get(e["category"], ""), stars_text(e["stars"]), lic])
            it.setData(0, QtCore.Qt.UserRole, e["id"])
            it.setToolTip(0, e["desc"])
            it.setTextAlignment(2, QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)
            if e.get("recommended"):
                it.setForeground(0, QtGui.QBrush(QtGui.QColor(REC_COLOR)))
            items.append(it)
            if e["id"] == cur:
                keep = it
        self.list.addTopLevelItems(items)
        self.list.blockSignals(False)
        self.list.setCurrentItem(keep or (items[0] if items else None))
        self._show_current()
        self._info(f"{len(res)} shown")

    # ---------------- column order (drag a column title; kept in QSettings)
    def _restore_columns(self):
        try:
            v = QtCore.QSettings("QtShell", "QtShell").value(COL_KEY, "")
            order = [n for n in str(v or "").split(",") if n]
            if order:
                self.set_column_order(order, save=False)
        except Exception:
            pass
        self._restore_widths()

    def _restore_widths(self):
        try:
            v = str(QtCore.QSettings("QtShell", "QtShell").value(WIDTH_KEY, "") or "")
            w = {}
            for part in v.split(","):
                n, _, x = part.partition("=")
                if n in COL_WIDTHS and x.strip().isdigit():
                    w[n] = int(x)
            if w:
                self.set_column_widths(save=False, **w)
        except Exception:
            pass

    def _save_widths(self):
        if not shiboken_ok(self):
            return
        st = QtCore.QSettings("QtShell", "QtShell")
        old = {}
        for part in str(st.value(WIDTH_KEY, "") or "").split(","):
            n, _, x = part.partition("=")
            if x.strip().isdigit():
                old[n] = int(x)
        w = self.column_widths()
        last = self.column_order()[-1]           # it stretches – keep its own width, not the filled one
        w[last] = old.get(last, theme.px(COL_WIDTHS[last]))
        if w != {n: old.get(n) for n in w}:
            st.setValue(WIDTH_KEY, ",".join(f"{n}={v}" for n, v in w.items()))

    def column_widths(self):
        """{'name': px, 'category': px, 'stars': px, 'licence': px} – the widths now (screen pixels). The
        right-most column fills the rest of the list."""
        hdr = self.list.header()
        return {c[0]: hdr.sectionSize(i) for i, c in enumerate(COLUMNS)}

    def set_column_widths(self, save=True, **widths):
        """Sets column widths in screen pixels, e.g. set_column_widths(name=300, stars=60) – like dragging the
        dividers between the titles. Kept for the next time (save=False: only now). Returns column_widths()."""
        names = [c[0] for c in COLUMNS]
        bad = [n for n in widths if n not in names]
        if bad:
            raise ValueError(f"unknown column {bad[0]!r} – the columns are {names}")
        hdr = self.list.header()
        for n, w in widths.items():
            hdr.resizeSection(names.index(n), max(hdr.minimumSectionSize(), int(w)))
        if save:
            self._save_widths()
        return self.column_widths()

    def reset_column_widths(self):
        """The default widths again."""
        return self.set_column_widths(**{n: theme.px(w) for n, w in COL_WIDTHS.items()})

    def fit_column(self, column):
        """Makes a column as wide as its text (like a double click on the divider at its right). Returns its width."""
        names = [c[0] for c in COLUMNS]
        if column not in names:
            raise ValueError(f"unknown column {column!r} – the columns are {names}")
        self.list.resizeColumnToContents(names.index(column))
        self._save_widths()
        return self.column_widths()[column]

    def _save_columns(self):
        QtCore.QSettings("QtShell", "QtShell").setValue(COL_KEY, ",".join(self.column_order()))

    def _header_menu(self, pos):
        hdr = self.list.header()
        m = QtWidgets.QMenu(hdr)
        col = hdr.logicalIndexAt(pos)
        if col >= 0:
            name = COLUMNS[col][0]
            m.addAction(f"Sort by {self.list.headerItem().text(col)} (A–Z / ★ most)",
                        lambda: self.sort_by(name, descending=COLUMNS[col][3]))
            m.addAction(f"Sort by {self.list.headerItem().text(col)} (Z–A / ★ fewest)",
                        lambda: self.sort_by(name, descending=not COLUMNS[col][3]))
            m.addSeparator()
        if col >= 0:
            m.addAction(f"Fit {self.list.headerItem().text(col)} to Its Text", lambda: self.fit_column(name))
        m.addAction("Reset Column Order", self.reset_column_order)
        m.addAction("Reset Column Widths", self.reset_column_widths)
        m.exec(hdr.mapToGlobal(pos))

    def column_order(self):
        """The result columns from left to right: names of 'name', 'category', 'stars', 'licence'."""
        hdr = self.list.header()
        return [COLUMNS[hdr.logicalIndex(v)][0] for v in range(hdr.count())]

    def set_column_order(self, order, save=True):
        """Puts the result columns in this order (left to right); columns not listed keep their order after them.
        The order is kept for the next time."""
        names = [c[0] for c in COLUMNS]
        bad = [n for n in order if n not in names]
        if bad:
            raise ValueError(f"unknown column {bad[0]!r} – the columns are {names}")
        want = list(dict.fromkeys(order)) + [n for n in self.column_order() if n not in order]
        hdr = self.list.header()
        hdr.blockSignals(True)
        for v, n in enumerate(want):
            hdr.moveSection(hdr.visualIndex(names.index(n)), v)
        hdr.blockSignals(False)
        if save:
            self._save_columns()
        return self.column_order()

    def reset_column_order(self):
        """Name, Category, ★, Licence again."""
        return self.set_column_order([c[0] for c in COLUMNS])

    def _sort_indicator(self, key):
        hdr = self.list.header()
        hdr.blockSignals(True)
        for col, (_n, asc, desc, _first) in enumerate(COLUMNS):
            if key in (asc, desc):
                hdr.setSortIndicator(col, QtCore.Qt.DescendingOrder if key == desc else QtCore.Qt.AscendingOrder)
                break
        else:
            hdr.setSortIndicator(-1, QtCore.Qt.AscendingOrder)
        hdr.blockSignals(False)

    def _show_current(self):
        e = self.entry()
        for b in (self.web_btn, self.dl_btn, self.gh_btn, self.copy_btn):
            b.setEnabled(e is not None)
        if e is None:
            self.detail.setText("<p style='color:#888'>Nothing found – try fewer words or another category.</p>")
            return
        esc = lambda s: (s or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        parts = [f"<h2 style='margin:0'>{esc(e['title'])}</h2>",
                 f"<p style='color:#9aa6a1;margin-top:2px'>{esc(self.sec_titles.get(e['section'], ''))} › "
                 f"{esc(self.cat_titles.get(e['category'], ''))}"
                 + (f" › {esc(e['subgroup'])}" if e["subgroup"] else "") + "</p>"]
        if e["desc"]:
            parts.append(f"<p>{esc(e['desc'])}</p>")
        facts = []
        if e.get("recommended"):
            facts.append(f"<span style='color:{REC_COLOR}'>{REC_EMOJI} {REC_TITLE}</span>")
        if e.get("author"):
            facts.append("by " + esc(e["author"]))
        if e.get("price"):
            facts.append(("💰 " if e["paid"] else "") + esc(e["price"]))
        elif e["paid"]:
            facts.append("💰 paid")
        if e["licenses"]:
            facts.append("Licence: " + ", ".join(LICENSES.get(l, l) for l in e["licenses"]))
        if e["stars"]:
            facts.append(f"★ {e['stars']:,} on GitHub".replace(",", " "))
        if e.get("archived"):
            facts.append("<span style='color:#e0a050'>repository archived</span>")
        if e["bmin"] or e["bmax"]:
            ok = fits_blender(e)
            rng = (f"Blender {e['bmin']}+" if not e["bmax"] else f"Blender {e['bmin'] or '?'} – {e['bmax']}")
            facts.append(rng + ("" if ok else " <span style='color:#e06060'>(not this Blender)</span>"))
        if e.get("added"):
            facts.append(f"listed {e['added']}")
        if facts:
            parts.append("<p>" + " · ".join(facts) + "</p>")
        if e["tags"]:
            parts.append("<p style='color:#9be08f'>" + " ".join("#" + esc(t) for t in e["tags"]) + "</p>")
        links = []
        if e["url"]:
            links.append(f'<a style="color:#7fb8ff" href="{e["url"]}">{esc(e["url"])}</a>')
        for label, url, _t in e["links"]:
            links.append(f'{esc(label)}: <a style="color:#7fb8ff" href="{url}">{esc(url)}</a>')
        if links:
            parts.append("<p>" + "<br>".join(links) + "</p>")
        dl = download(e)
        if dl:
            parts.append(f"<p style='color:#9aa6a1'>{esc(dl[2])}.</p>")
        self.detail.setText("".join(parts))
        self.web_btn.setEnabled(bool(e["url"] or e["links"]))
        self.dl_btn.setEnabled(dl is not None)
        self.dl_btn.setText(dl[0] if dl else "Download")
        self.dl_btn.setToolTip((dl[2] + "\n" + dl[1]) if dl else "No download page – open the website")
        self.gh_btn.setEnabled(bool(e["repo"]))
        self._retag(e)

    def qtshell_python_at(self, w, pos):
        """Python tooltip of the category / entry under the mouse, with its real id (pytips hook)."""
        if w is self.cat_tree.viewport():
            it = self.cat_tree.itemAt(pos)
            if it is None:
                return None
            cid = it.data(0, QtCore.Qt.UserRole) or ""
            title = it.text(0)
            code = (PY + f"aw.set_category({cid!r})\n"
                    "print(len(aw.entries(shown=True)), 'entries')\n"
                    "for e in aw.entries(shown=True)[:5]:\n    print(e['title'], e['url'])")
            return f"{title}\nShows this {'section' if '/' not in cid and cid else 'category' if cid else 'list'}", code
        if w is self.list.viewport():
            it = self.list.itemAt(pos)
            if it is None:
                return None
            eid = it.data(0, QtCore.Qt.UserRole)
            e = self.by_id.get(eid)
            if e is None:
                return None
            code = PY + f"aw.select({eid!r})\nprint(aw.entry())\nprint(aw.website_url())"
            return (e["title"] + ("\n" + e["desc"] if e["desc"] else "")), code
        return None

    def _retag(self, e):
        """Python tooltips with the real id of the shown entry."""
        sel = f"aw.select({e['id']!r})\n"
        pytips.tag(self.web_btn, PY + sel + "aw.open_website()")
        pytips.tag(self.dl_btn, PY + sel + "print(aw.download_url())\naw.download()")
        pytips.tag(self.gh_btn, PY + sel + "aw.open_repository()")
        pytips.tag(self.copy_btn, PY + sel + "aw.copy_link()")
        pytips.tag(self.list, PY + sel + "print(aw.entry())")

    def _context_menu(self, pos):
        it = self.list.itemAt(pos)
        if it is None:
            return
        self.list.setCurrentItem(it)
        e = self.entry()
        m = QtWidgets.QMenu(self.list)
        a = m.addAction("Open Website", lambda: self._ui(self.open_website))
        a.setShortcut(QtGui.QKeySequence(keymap.text("awe.open")))
        a.setEnabled(bool(e["url"] or e["links"]))
        dl = download(e)
        a = m.addAction(dl[0] if dl else "Download", lambda: self._ui(self.download))
        a.setShortcut(QtGui.QKeySequence(keymap.text("awe.download")))
        a.setEnabled(dl is not None)
        a = m.addAction("Open GitHub Repository", lambda: self._ui(self.open_repository))
        a.setEnabled(bool(e["repo"]))
        m.addSeparator()
        a = m.addAction("Copy Link", lambda: self._ui(self.copy_link))
        a.setShortcut(QtGui.QKeySequence(keymap.text("awe.copy")))
        for a in m.actions():
            if not a.isSeparator():
                pytips.tag(a, PY + f"aw.select({e['id']!r})\n" + {
                    "Open Website": "aw.open_website()", "Copy Link": "aw.copy_link()",
                    "Open GitHub Repository": "aw.open_repository()"}.get(a.text(), "aw.download()"))
        m.exec(self.list.viewport().mapToGlobal(pos))

    def _status(self, text):
        try:
            self.win.statusBar().showMessage(text, 4000)
        except Exception:
            pass

    def _open_link(self, url):
        from .main_window import open_url
        open_url(url)

    def _open_first(self):
        if self.list.currentItem() is None and self.list.topLevelItemCount():
            self.list.setCurrentItem(self.list.topLevelItem(0))
        self.list.setFocus()

    # ---------------- keys
    KEYS = ("awe.search", "awe.open", "awe.download", "awe.copy", "awe.close")

    def event(self, ev):
        if ev.type() == QtCore.QEvent.ShortcutOverride:
            names = keymap.event_names(ev)
            if any(keymap.hit(a, ev, names) for a in ("awe.search", "awe.download")):
                ev.accept()
                return True
        return super().event(ev)

    def _ui(self, fn):
        """Buttons / keys / menu: act on the selected entry, do nothing when there is none (the API raises)."""
        if self.entry() is None:
            return None
        try:
            return fn()
        except Exception as ex:
            bridge.log(f"Awesome Blender: {ex}", "WARNING")
            return None

    def keyPressEvent(self, ev):
        names = keymap.event_names(ev)
        in_list = self.list.hasFocus()
        if keymap.hit("awe.search", ev, names):
            self.search_edit.setFocus()
            self.search_edit.selectAll()
        elif keymap.hit("awe.download", ev, names):
            self._ui(self.download)
        elif in_list and keymap.hit("awe.open", ev, names):
            self._ui(self.open_website)
        elif in_list and keymap.hit("awe.copy", ev, names):
            self._ui(self.copy_link)
        elif keymap.hit("awe.close", ev, names):
            self.close()
        else:
            return super().keyPressEvent(ev)
        ev.accept()

    # ---------------- Python API
    def present(self):
        if not self.isVisible():
            g = self.win.frameGeometry()
            self.move(g.center() - QtCore.QPoint(self.width() // 2, self.height() // 2))
        self.show()
        self.raise_()
        self.activateWindow()
        return self

    def _need(self, id):
        if id is None:
            e = self.entry()
            if e is None:
                raise LookupError("no entry is selected – aw.select(id) first")
            return e
        e = self.by_id.get(id)
        if e is None:
            low = str(id).lower()
            hits = [x["id"] for x in self.data.get("entries", []) if low in x["title"].lower() or low in x["id"]]
            raise LookupError(f"no entry {id!r}" + (f" – did you mean {hits[:8]}?" if hits else ""))
        return e

    def entries(self, shown=False):
        """All entries (dicts: id, title, url, desc, tags, category, repo, ext, stars, paid, licenses …),
        or only the ones the window shows now (shown=True)."""
        src = [self.by_id[i] for i in self._shown] if shown else self.data.get("entries", [])
        return [{k: v for k, v in e.items() if not k.startswith("_")} for e in src]

    def entry(self, id=None):
        """One entry (dict) – the selected one when id is None (None when nothing is selected)."""
        if id is None:
            it = self.list.currentItem()
            e = self.by_id.get(it.data(0, QtCore.Qt.UserRole)) if it is not None else None
        else:
            e = self._need(id)
        return {k: v for k, v in e.items() if not k.startswith("_")} if e else None

    def categories(self):
        """[(id, title)] of the sections and their categories ('' = All)."""
        out = [("", "All")]
        for s in self.data.get("sections", []):
            out.append((s["id"], self.sec_titles[s["id"]]))
            out += [(c["id"], self.cat_titles[c["id"]]) for c in s["categories"]]
        return out

    def set_category(self, id=""):
        """Shows one section / category ('' = all). Unknown ids raise LookupError with the existing ones."""
        it = self.cat_tree.topLevelItem(0)
        found = None
        stack = [self.cat_tree.topLevelItem(i) for i in range(self.cat_tree.topLevelItemCount())]
        while stack:
            x = stack.pop(0)
            if x.data(0, QtCore.Qt.UserRole) == (id or ""):
                found = x
                break
            stack += [x.child(i) for i in range(x.childCount())]
        if found is None:
            if id:
                raise LookupError(f"no category {id!r} – categories: {[c for c, _t in self.categories()]}")
            found = it
        if found is not None:
            p = found.parent()
            if p is not None:
                p.setExpanded(True)
            self.cat_tree.setCurrentItem(found)
        self._filter()

    def set_filters(self, free=None, open_source=None, fits_blender=None, sort=None):
        """Free only / Open source / Fits this Blender (bool, None = unchanged); sort = a SORTS key: 'list',
        'stars', 'stars_asc', 'new', 'name', 'name_desc', 'category', 'category_desc', 'licence', 'licence_desc'."""
        for chk, v in ((self.free_chk, free), (self.open_chk, open_source), (self.fits_chk, fits_blender)):
            if v is not None:
                chk.blockSignals(True)
                chk.setChecked(bool(v))
                chk.blockSignals(False)
        if sort is not None:
            i = self.sort_combo.findData(sort)
            if i < 0:
                raise ValueError(f"sort must be one of {[k for k, _l in SORTS]}")
            self.sort_combo.blockSignals(True)
            self.sort_combo.setCurrentIndex(i)
            self.sort_combo.blockSignals(False)
        self._filter()

    def sort_by(self, column, descending=None):
        """Sorts the results by a column like a click on its title: 'name' | 'category' | 'stars' | 'licence'.
        descending None = like a click (the same column again reverses the order; ★ starts with the most stars).
        Returns the sort key now used (see set_filters)."""
        names = [c[0] for c in COLUMNS]
        if column not in names:
            raise ValueError(f"column must be one of {names}")
        _n, asc, desc, first_desc = COLUMNS[names.index(column)]
        cur = self.sort_combo.currentData()
        if descending is None:
            descending = (cur == asc) if cur in (asc, desc) else first_desc
        key = desc if descending else asc
        self.set_filters(sort=key)
        return key

    def search(self, text=""):
        """Types `text` into the search field; returns the ids shown."""
        self.search_edit.blockSignals(True)
        self.search_edit.setText(text)
        self.search_edit.blockSignals(False)
        self._filter()
        return list(self._shown)

    def select(self, id):
        """Selects an entry (shows it even when the search / category would hide it)."""
        e = self._need(id)
        if id not in self._shown:
            self.search("")
            self.cat_tree.blockSignals(True)
            self.cat_tree.setCurrentItem(self.cat_tree.topLevelItem(0))
            self.cat_tree.blockSignals(False)
            for chk in (self.free_chk, self.open_chk, self.fits_chk):
                chk.blockSignals(True)
                chk.setChecked(False)
                chk.blockSignals(False)
            self._filter()
        for i in range(self.list.topLevelItemCount()):
            it = self.list.topLevelItem(i)
            if it.data(0, QtCore.Qt.UserRole) == e["id"]:
                self.list.setCurrentItem(it)
                self.list.scrollToItem(it)
                break
        return e["id"]

    def selected(self):
        """Id of the selected entry (or None)."""
        it = self.list.currentItem()
        return it.data(0, QtCore.Qt.UserRole) if it is not None else None

    def website_url(self, id=None):
        """The entry's web page (a collection without one: its first link)."""
        e = self._need(id)
        return e["url"] or (e["links"][0][1] if e["links"] else "")

    def download_url(self, id=None):
        """Address of the download page (Blender Extensions, latest GitHub release, repository ZIP, shop) or None."""
        dl = download(self._need(id))
        return dl[1] if dl else None

    def open_website(self, id=None):
        """Opens the entry's web page in the default browser."""
        u = self.website_url(id)
        if u:
            self._open_link(u)
        return u

    def download(self, id=None):
        """Opens the download page in the default browser (the browser downloads – Qt Shell installs nothing)."""
        u = self.download_url(id)
        if u:
            self._open_link(u)
            self._status(f"Awesome Blender: {u}")
        return u

    def open_repository(self, id=None):
        e = self._need(id)
        if not e["repo"]:
            return None
        u = f"https://github.com/{e['repo']}"
        self._open_link(u)
        return u

    def copy_link(self, id=None):
        """Copies the web page's address to the clipboard."""
        u = self.website_url(id)
        QtWidgets.QApplication.clipboard().setText(u)
        self._status(f"Copied: {u}")
        return u

    def source_info(self):
        """{'entries', 'fetched', 'file', 'source', 'recommended': {'tools', 'updated', 'file', 'source'}} of the
        lists shown."""
        d = self.data
        r = self.rec or {}
        return {"entries": len(d.get("entries", [])), "fetched": d.get("fetched", ""),
                "file": d.get("_path", ""), "source": d.get("source", PAGE),
                "recommended": {"tools": len(r.get("entries", [])), "updated": r.get("updated", ""),
                                "file": r.get("_path", ""), "source": REC_PAGE}}

    def update(self, wait=False):
        """Downloads the current list from GitHub (in a thread; wait=True blocks and returns the entry count)."""
        if wait:
            d = fetch()
            try:
                r = fetch_recommended()
            except Exception as ex:
                bridge.log(f"Recommended by Creators update: {ex}", "WARNING")
                r = None
            self.reload(d, r)
            return len(d["entries"])
        if self._busy:
            return None
        self._busy = True
        self.update_btn.setEnabled(False)
        self.update_btn.setText("Downloading …")
        br = _Bridge(self)
        br.done.connect(self._updated)

        def work():
            try:
                d = fetch()
            except Exception as ex:
                br.done.emit(None, str(ex))
                return
            try:
                r = fetch_recommended()
            except Exception as ex:
                r = {"_error": str(ex)}
            br.done.emit((d, r), None)
        threading.Thread(target=work, daemon=True, name="QtShell awesome-blender").start()
        return None

    def update_recommended(self, wait=False):
        """Downloads only the Recommended by Creators list (readme_recommended_tools.md of the Qt Shell repository)
        – in a thread; wait=True blocks and returns its tool count. The window does this by itself when it opens
        if Blender's Allow Online Access is on."""
        if wait:
            r = fetch_recommended()
            self.reload(rec=r)
            return len(r["entries"])
        if self._rec_busy:
            return None
        self._rec_busy = True
        br = _Bridge(self)
        br.done.connect(self._rec_updated)

        def work():
            try:
                br.done.emit(fetch_recommended(), None)
            except Exception as ex:
                br.done.emit(None, str(ex))
        threading.Thread(target=work, daemon=True, name="QtShell recommended tools").start()
        return None

    def _rec_updated(self, rec, err):
        self._rec_busy = False
        if err:
            bridge.log(f"Recommended by Creators update: {err}", "WARNING")
            return
        if rec.get("updated", "") >= (self.rec or {}).get("updated", ""):
            self.reload(rec=rec)

    def recommended(self):
        """The Recommended by Creators tools (dicts like entries(); also 'author', 'price')."""
        return [{k: v for k, v in e.items() if not k.startswith("_")} for e in (self.rec or {}).get("entries", [])]

    def _updated(self, data, err):
        self._busy = False
        self.update_btn.setEnabled(True)
        self.update_btn.setText("Update from GitHub")
        if err:
            self._last_error = err
            bridge.log(f"Awesome Blender update: {err}", "WARNING")
            self._info(f"<span style='color:#e06060'>update failed: {err}</span>")
            return
        self._last_error = ""
        data, rec = data
        rec_err = rec.pop("_error", None) if isinstance(rec, dict) else None
        self.reload(data, rec if rec and not rec_err else None)
        if rec_err:
            bridge.log(f"Recommended by Creators update: {rec_err}", "WARNING")
            self._info(f"<span style='color:#e0a050'>{REC_TITLE}: {rec_err}</span>")
        self._status(f"Awesome Blender: {len(data['entries'])} entries, list from {data['fetched']}")


def show(win):
    """Opens (raises) the Awesome Blender window of the main window."""
    w = getattr(win, "awesome_win", None)
    try:
        if w is not None:
            w.isVisible()
    except RuntimeError:
        w = None
    if w is None:
        w = AwesomeWindow(win)
        win.awesome_win = w
    return w.present()
