#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 MapForge contributors
# SPDX-License-Identifier: AGPL-3.0-or-later
"""MapForge: lets an AI (or anyone with a text editor) draw Space Station 14 maps, look at them and check them.

  python mapforge.py go plans/x.yml       build + check + pictures, the command you want most of the time
  python mapforge.py find "shuttle console"    what is that thing called
  python mapforge.py sheet "chair" -o s.png    what does it look like
  python mapforge.py style DSM            what do existing maps of that kind use
  python mapforge.py habits APCBasic      how is it normally placed
  python mapforge.py import Map.yml       real map -> readable plan (lossless when built again)
  python mapforge.py cut Map.yml 3,4 9,10 -o rooms/x.yml     take one room out of a real map
  python mapforge.py check|render|build|show|register plan.yml
  python mapforge.py note bad "what went wrong and what to do instead"      also: note good, note tool

Needs: pip install pyyaml pillow. The game does not have to run. Read AI_GUIDE.md for the plan format.
"""
import argparse, base64, bisect, collections, difflib, functools, glob, hashlib, heapq, json, math, os, pickle, random, re, struct, sys, time

try:
    import yaml
    from PIL import Image, ImageColor, ImageDraw, ImageFont, ImageChops, ImageEnhance
except ImportError:
    sys.exit("Missing packages, run: pip install pyyaml pillow")

HERE = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(HERE, "cache")
CACHE_VERSION = 5
VOID = "."                      # nothing here, in every layer
FACES = {"S": 0, "E": 1, "N": 2, "W": 3}
FACE_NAMES = "SENW"
STEP = {0: (0, 1), 1: (1, 0), 2: (0, -1), 3: (-1, 0)}   # plan space, rows grow downwards
CABLES = {"hv": ("CableHV", "HVPower"), "mv": ("CableMV", "MVPower"), "lv": ("CableApcExtension", "Apc")}
PIPES = {"supply": "#0055CCFF", "waste": "#990000FF", "pipes": None}
LV_RANGE = 2.9
AIR = [21.824879, 82.10312] + [0] * 10


def find_root(given=None):
    """the game's source folder: --root (remembered from then on), or a folder above this file or the one you are in"""
    note = os.path.join(HERE, "root.txt")
    good = lambda p: os.path.isdir(os.path.join(p, "Resources", "Prototypes"))
    if given:
        given = os.path.abspath(given)
        if not good(given):
            sys.exit(f"{given} has no Resources/Prototypes in it, that is not a Space Station 14 source folder")
        open(note, "w", encoding="utf-8").write(given)
        return given
    if os.path.isfile(note):
        p = open(note, encoding="utf-8-sig").read().strip()
        if good(p):
            return p
    for p in (HERE, os.getcwd()):
        while True:
            if good(p):
                return p
            up = os.path.dirname(p)
            if up == p:
                break
            p = up
    sys.exit("Could not find the game's source folder (the one with Resources/Prototypes in it).\n"
             'Say where it is once, it is remembered:  python mapforge.py find thruster --root "C:\\path\\to\\repo"')


# ---------------------------------------------------------------- yaml

Base = getattr(yaml, "CSafeLoader", yaml.SafeLoader)


class Loader(Base):
    pass


def _tagged(loader, suffix, node):
    if isinstance(node, yaml.MappingNode):
        d = loader.construct_mapping(node, deep=True)
        d["!"] = suffix.replace("type:", "")
        return d
    if isinstance(node, yaml.SequenceNode):
        return loader.construct_sequence(node, deep=True)
    return loader.construct_scalar(node)


Loader.add_multi_constructor("!", _tagged)


def load_yaml(text):
    return yaml.load(text, Loader)


def aslist(v):
    return [] if v is None else v if isinstance(v, list) else [v]


# ---------------------------------------------------------------- catalogue of prototypes

class Catalog:
    """Everything the tool knows about tiles, entities and decals. Cached, only files that changed are read again."""

    def __init__(self, root):
        self.root = root
        os.makedirs(CACHE, exist_ok=True)
        path = os.path.join(CACHE, "prototypes.pkl")
        old = {}
        try:
            with open(path, "rb") as f:
                v, r, old = pickle.load(f)
            if v != CACHE_VERSION or r != root:
                old = {}
        except Exception:
            pass
        files, fresh = {}, 0
        base = os.path.join(root, "Resources", "Prototypes")
        for d, _, names in os.walk(base):
            for n in names:
                if not n.endswith(".yml"):
                    continue
                p = os.path.join(d, n)
                st = os.stat(p)
                key = (st.st_mtime_ns, st.st_size)
                if p in old and old[p][0] == key:
                    files[p] = old[p]
                    continue
                fresh += 1
                files[p] = (key, self._read(p))
        if fresh or len(files) != len(old):
            if fresh > 200:
                print(f"(reading {fresh} prototype files, only the first time)", file=sys.stderr)
            with open(path, "wb") as f:
                pickle.dump((CACHE_VERSION, root, files), f, protocol=4)
        self.tiles, self.raw, self.decals, alias = {}, {}, {}, {}
        for p, (_, protos) in files.items():
            for t, i, x in protos:
                if t == "tileAlias":
                    alias[i] = str(x.get("target"))
                    continue
                (self.raw if t == "entity" else self.tiles if t == "tile" else self.decals)[i] = x
        for old_name, new_name in alias.items():
            if new_name in self.tiles:
                self.tiles.setdefault(old_name, self.tiles[new_name])
        self._done = {}

    @staticmethod
    def _read(p):
        try:
            docs = load_yaml(open(p, encoding="utf-8-sig").read()) or []
        except Exception as e:
            print(f"warning: {p}: {str(e)[:120]}", file=sys.stderr)
            return []
        return [(x["type"], str(x["id"]), x) for x in docs
                if isinstance(x, dict) and x.get("type") in ("entity", "tile", "decal", "tileAlias") and "id" in x]

    def entity(self, i):
        """id -> dict(name, suffix, desc, abstract, comps) with parents merged in, or None"""
        if i in self._done:
            return self._done[i]
        x = self.raw.get(i)
        if x is None:
            return None
        out = {"id": i, "name": None, "suffix": None, "desc": None, "comps": {}, "cats": []}
        self._done[i] = out
        for c in x.get("components") or []:
            if isinstance(c, dict) and "type" in c:
                out["comps"][c["type"]] = dict(c)
        out["name"], out["suffix"], out["desc"] = x.get("name"), x.get("suffix"), x.get("description")
        for p in aslist(x.get("parent")):
            b = self.entity(str(p))
            if not b:
                continue
            for k in ("name", "suffix", "desc"):
                if out[k] is None:
                    out[k] = b[k]
            for t, c in b["comps"].items():
                mine = out["comps"].setdefault(t, {})
                for k, v in c.items():
                    mine.setdefault(k, v)
        out["abstract"] = bool(x.get("abstract"))
        out["cats"] = [str(c) for c in aslist(x.get("categories"))]
        return out

    def comps(self, i):
        e = self.entity(i)
        return e["comps"] if e else {}

    def has(self, i, *names):
        c = self.comps(i)
        return any(n in c for n in names)

    def nodes(self, i):
        n = self.comps(i).get("NodeContainer", {}).get("nodes") or {}
        return [v for v in n.values() if isinstance(v, dict)]

    @functools.lru_cache(None)
    def is_wall(self, i):
        c = self.comps(i)
        return "Airtight" in c and "Occluder" in c and "Door" not in c

    @functools.lru_cache(None)
    def is_door(self, i):
        return self.has(i, "Door")

    @functools.lru_cache(None)
    def is_structure(self, i):
        return self.has(i, "Airtight", "Door") or i.startswith("Grille")

    def suggest(self, i, pool):
        low = {k.lower(): k for k in pool}
        hits = difflib.get_close_matches(i.lower(), low, 4, 0.55)
        return ", ".join(low[h] for h in hits) or "nothing similar"

    def search(self, words):
        words = words.lower().split()
        out = []
        for i in self.raw:
            e = self.entity(i)
            if e["abstract"]:
                continue
            name = f"{i} {e['name'] or ''} {e['suffix'] or ''}".lower()
            full = f"{name} {e['desc'] or ''}".lower()
            if all(w in full for w in words):
                out.append((not all(w in name for w in words), len(i), i))
        return [i for _, _, i in sorted(out)]


# ---------------------------------------------------------------- game map files

class Ent:
    __slots__ = ("proto", "uid", "x", "y", "rot", "parent", "raw", "extra")

    def __init__(self, proto, uid, x, y, rot, parent, raw=None, extra=None):
        self.proto, self.uid, self.x, self.y, self.rot, self.parent, self.raw, self.extra = \
            proto, uid, x, y, rot, parent, raw, extra


def num(s):
    return float(str(s).split()[0])


class GameMap:
    """Text level reader: keeps every entity's own text so nothing is lost when the map is written again."""

    def __init__(self, path):
        t = open(path, encoding="utf-8-sig").read().replace("\r\n", "\n")
        i = t.index("\nentities:")
        self.head = t[:i]
        self.tilemap = {int(k): str(v) for k, v in (load_yaml(self.head).get("tilemap") or {}).items()}
        self.ents, proto, cur = [], None, None
        blocks = []
        for line in t[i + 1:].split("\n")[1:]:
            if line.startswith("- proto:"):
                proto, cur = line[8:].strip().strip("\"'"), None
            elif line.startswith("  - uid:"):
                cur = (proto, int(line[8:]), [line])
                blocks.append(cur)
            elif line.startswith("..."):
                break
            elif cur is not None:
                cur[2].append(line)
        self.grids = {}
        for proto, uid, lines in blocks:
            raw = "\n".join(lines).rstrip("\n")
            i = max(raw.find("- type: Transform"), 0)
            j = raw.find("- type: ", i + 5)
            tr = raw[i:] if j < 0 else raw[i:j]
            pos = re.search(r"\n\s+pos: (\S+?),(\S+)", tr)
            rot = re.search(r"\n\s+rot: (\S+)", tr)
            par = re.search(r"\n\s+parent: (\S+)", tr)
            e = Ent(proto, uid, float(pos[1]) if pos else 0., float(pos[2]) if pos else 0.,
                    float(rot[1]) if rot else 0., int(par[1]) if par and par[1].isdigit() else None, raw)
            self.ents.append(e)
            if "- type: MapGrid" in raw:
                self.grids[uid] = e
        if not self.grids:
            raise ValueError(f"{path} has no grid in it")
        count = collections.Counter(e.parent for e in self.ents)
        self.grid = max(self.grids.values(), key=lambda g: count[g.uid])
        self.on_grid = [e for e in self.ents if e.parent == self.grid.uid]
        self.tiles = self._tiles(self.grid.raw)

    def _tiles(self, raw):
        out = {}
        for ind, data in re.findall(r"ind: (\S+)\n\s+tiles: (\S+)", raw):
            cx, cy = map(int, ind.split(","))
            b = base64.b64decode(data)
            size = len(b) // 256
            for n in range(256):
                p = n * size
                tid = struct.unpack_from("<H" if size == 4 else "<i", b, p)[0]
                name = self.tilemap.get(tid, "Space")
                if name == "Space":
                    continue
                o = p + (2 if size == 4 else 4)
                out[cx * 16 + n % 16, cy * 16 + n // 16] = (name, b[o + 1], b[o + 2] if size >= 7 else 0)
        return out

    def decals(self):
        """[(id, color, z, angle, cleanable, x, y)] without the exact doubles that pile up when a grid is saved often"""
        m = re.search(r"    - type: DecalGrid\n(.*?)(?=\n    - type: |\Z)", self.grid.raw, re.S)
        if not m:
            return []
        seen, out = set(), []
        c = (load_yaml(m[1]) or {}).get("chunkCollection") or {}
        for n in c.get("nodes") or []:
            d = n["node"]
            for pos in (n.get("decals") or {}).values():
                x, y = map(float, str(pos).split(","))
                k = (str(d["id"]), d.get("color"), int(d.get("zIndex") or 0), num(d.get("angle") or 0),
                     bool(d.get("cleanable")), x, y)
                if k not in seen:
                    seen.add(k)
                    out.append(k)
        return out


# ---------------------------------------------------------------- plan

class Problem(Exception):
    pass


def face_of(rot):
    q = rot / (math.pi / 2)
    return round(q) % 4 if abs(q - round(q)) < 0.02 else None


def rot_of(face):
    return [0.0, math.pi / 2, math.pi, -math.pi / 2][face]


def parse_face(s, where):
    if s.upper() in FACES:
        return rot_of(FACES[s.upper()])
    try:
        return math.radians(float(s))
    except ValueError:
        raise Problem(f"{where}: '@{s}' should be @N @E @S @W or degrees")


def parse_spots(text, where):
    out = []
    for s in str(" ".join(map(str, text)) if isinstance(text, list) else text).replace(";", " ").split():
        m = re.fullmatch(r"(-?[\d.]+),(-?[\d.]+)(?:@(\S+))?", s)
        if not m:
            raise Problem(f"{where}: can't read '{s}', write column,row or column,row@N")
        out.append((float(m[1]), float(m[2]), parse_face(m[3], where) if m[3] else None))
    return out


class Thing:
    __slots__ = ("proto", "x", "y", "rot", "auto", "color", "extra", "twin")

    def __init__(self, proto, x, y, rot=None, color=None):
        self.proto, self.x, self.y, self.rot, self.auto, self.color, self.extra = proto, x, y, rot, rot is None, color, None
        self.twin = None

    @property
    def cell(self):
        return math.floor(self.x + 0.5), math.floor(self.y + 0.5)


DIAGONAL_FLIP = {0: 3, 3: 0, 1: 2, 2: 1}


class Plan:
    """A plan file worked out into tiles, things and decals. Column 0 row 0 is the top left corner."""

    def __init__(self, cat, path, depth=0):
        self.cat, self.path = cat, path
        self.problems = []
        try:
            self.doc = d = load_yaml(open(path, encoding="utf-8-sig").read()) or {}
        except yaml.YAMLError as e:
            raise Problem(f"{path} is not valid yaml: {e}")
        self.id = str(d.get("id") or os.path.splitext(os.path.basename(path))[0])
        self.name = str(d.get("name") or self.id)
        self.legend = {}
        for ch, v in (d.get("legend") or {}).items():
            ch = str(ch)
            if len(ch) != 1 or ch in (VOID, "+", " "):
                raise Problem(f"legend: '{ch}' must be one character, and not '.', '+' or a space")
            self.legend[ch] = self._legend(ch, str(v))
        layers = {str(k): str(v).rstrip("\n").split("\n") for k, v in (d.get("layers") or {}).items()}
        size = d.get("size")
        self.h = int(size[1]) if size else max((len(r) for r in layers.values()), default=0)
        self.w = int(size[0]) if size else max((len(r) for rows in layers.values() for r in rows), default=0)
        if not self.w or not self.h:
            raise Problem("the plan is empty: give it layers, or size: [width, height] with draw:")
        if d.get("draw"):
            layers.setdefault("hull", [VOID * self.w] * self.h)
        self.layers = {}
        for n, rows in layers.items():
            if len(rows) != self.h:
                raise Problem(f"layer {n} has {len(rows)} rows, the plan has {self.h}")
            bad = [f"row {i} has {len(r)}" for i, r in enumerate(rows) if len(r) != self.w]
            if bad:
                raise Problem(f"layer {n}: every row must be {self.w} characters. " + ", ".join(bad[:8]))
            self.layers[n] = [list(r) for r in rows]
        for op in d.get("draw") or []:
            self._draw(str(op))
        self.tiles, self.things, self.decals = {}, [], []
        self.infra = {n: set() for n in (*CABLES, *PIPES)}
        for n, rows in self.layers.items():
            self._fill(n, rows)
        for proto, spots in (d.get("things") or {}).items():
            proto = str(proto)
            self._known(proto, "things")
            for x, y, r in parse_spots(spots, f"things {proto}"):
                self.things.append(Thing(proto, x, y, r))
        for key, spots in (d.get("decals") or {}).items():
            m = re.fullmatch(r"([^#!~]+)(#[0-9A-Fa-f]+)?(?:!(-?\d+))?(~)?", str(key))
            if not m or m[1] not in cat.decals:
                raise Problem(f"decals: no decal called '{key}', did you mean {cat.suggest(str(key).split('#')[0], cat.decals)}?")
            for x, y, r in parse_spots(spots, f"decals {key}"):
                self.decals.append((m[1], m[2], int(m[3] or 0), r or 0., bool(m[4]), x, y))
        self.rooms = {}
        for n, v in (d.get("rooms") or {}).items():
            s = parse_spots(v, f"rooms {n}")
            if len(s) != 2:
                raise Problem(f"rooms {n}: give two corners, like 3,4 9,8")
            self.rooms[str(n)] = tuple(int(q) for q in (min(s[0][0], s[1][0]), min(s[0][1], s[1][1]),
                                                        max(s[0][0], s[1][0]), max(s[0][1], s[1][1])))
        self._mirror(d.get("mirror"))
        for op in d.get("draw_once") or []:
            self._draw_over(str(op))
        for x, y, _ in parse_spots(d.get("clear") or "", "clear"):
            self.things = [t for t in self.things if t.cell != (x, y) or cat.is_structure(t.proto)]
        for proto, spots in (d.get("once") or {}).items():
            self._known(str(proto), "once")
            self.things += [Thing(str(proto), x, y, r) for x, y, r in parse_spots(spots, f"once {proto}")]
        for st in d.get("stamps") or []:
            if depth > 4:
                raise Problem("stamps inside stamps inside stamps, that is too deep")
            self._stamp(st, depth)
        o = d.get("origin") or [0, 0]
        self.ox, self.oy = int(o[0]), int(o[1])

    # -- reading

    def _known(self, i, where):
        e = self.cat.entity(i)
        if e is None:
            raise Problem(f"{where}: no entity called '{i}', did you mean {self.cat.suggest(i, self.cat.raw)}?")
        if e["abstract"]:
            raise Problem(f"{where}: '{i}' is abstract and can't be placed")

    def _legend(self, ch, text):
        tile, ents = None, []
        for part in (p.strip() for p in text.split("+")):
            if not part:
                continue
            i, _, f = part.partition("@")
            forced, i = (i[:i.index(":") + 1], i[i.index(":") + 1:]) if ":" in i else ("", i)
            if forced != "ent:" and i in self.cat.tiles and tile is None and not f:
                tile = i
                continue
            if i not in self.cat.raw:
                raise Problem(f"legend '{ch}': no tile or entity called '{i}', did you mean "
                              f"{self.cat.suggest(i, [*self.cat.raw, *self.cat.tiles])}?")
            self._known(i, f"legend '{ch}'")
            ents.append((i, parse_face(f, f"legend '{ch}'") if f else None))
        return tile, ents

    def _draw(self, op):
        layer = "hull"
        m = re.match(r"(\w+):\s*(.*)", op)
        if m:
            layer, op = m[1], m[2]
        a = op.split()
        kinds = {"rect": 1, "fill": 1, "line": 1, "put": 1, "room": 2}
        if not a or a[0] not in kinds:
            raise Problem(f"draw '{op}': use rect, fill, line, put or room")
        n = kinds[a[0]]
        chars, pts = a[1:1 + n], [(int(x), int(y)) for x, y, _ in parse_spots(" ".join(a[1 + n:]), f"draw '{op}'")]
        rows = self.layers.setdefault(layer, [[VOID] * self.w for _ in range(self.h)])

        def put(x, y, c):
            if not (0 <= x < self.w and 0 <= y < self.h):
                raise Problem(f"draw '{op}': {x},{y} is outside the {self.w}x{self.h} plan")
            rows[y][x] = c

        if a[0] == "put":
            for x, y in pts:
                put(x, y, chars[0])
            return
        if len(pts) < 2:
            raise Problem(f"draw '{op}': needs two corners")
        if a[0] == "line":
            for (x1, y1), (x2, y2) in zip(pts, pts[1:]):
                k = max(abs(x2 - x1), abs(y2 - y1)) or 1
                for q in range(k + 1):
                    put(round(x1 + (x2 - x1) * q / k), round(y1 + (y2 - y1) * q / k), chars[0])
            return
        (x1, y1), (x2, y2) = pts[:2]
        for y in range(min(y1, y2), max(y1, y2) + 1):
            for x in range(min(x1, x2), max(x1, x2) + 1):
                edge = x in (x1, x2) or y in (y1, y2)
                if a[0] == "fill" or a[0] == "room" and not edge:
                    put(x, y, chars[-1])
                elif edge:
                    put(x, y, chars[0])

    def _fill(self, name, rows):
        for y, row in enumerate(rows):
            for x, ch in enumerate(row):
                if ch == VOID:
                    continue
                if ch == "+" and name in self.infra:
                    self.infra[name].add((x, y))
                    continue
                if ch not in self.legend:
                    raise Problem(f"layer {name}, {x},{y}: '{ch}' is not in the legend")
                tile, ents = self.legend[ch]
                if tile:
                    self.tiles[x, y] = (tile, None, 0)
                for i, r in ents:
                    self.things.append(Thing(i, x, y, r))

    def _mirror(self, how):
        if not how:
            return
        if how not in ("odd", "even"):
            raise Problem("mirror: use odd (the last column is the middle line) or even (the last column is doubled)")
        last = 2 * self.w - (2 if how == "odd" else 1)
        keep = self.w - 1 if how == "odd" else self.w
        for (x, y), t in list(self.tiles.items()):
            if x < keep:
                self.tiles[last - x, y] = t
        for s in self.infra.values():
            s |= {(last - x, y) for x, y in s if x < keep}
        for t in list(self.things):
            if t.cell[0] < keep:
                n = Thing(t.proto, last - t.x, t.y, None if t.rot is None else self._flip(t))
                n.twin = t
                self.things.append(n)
        swap = {"E": "W", "W": "E", "e": "w", "w": "e"}
        for i, c, z, a, cl, x, y in list(self.decals):
            if x < keep:
                j = i[:-1] + swap[i[-1]] if i[-1] in swap else i
                j = j if j in self.cat.decals else i
                self.decals.append((j, c, z, -a, cl, last - x, y))
        named = list(self.rooms.values())
        for n, (x1, y1, x2, y2) in list(self.rooms.items()):
            if x2 < keep and not any(a <= last - x1 and c >= last - x2 and b <= y2 and d >= y1 for a, b, c, d in named):
                self.rooms[n + " (right)"] = (last - x2, y1, last - x1, y2)
        self.w = last + 1

    def _flip(self, t):
        f = face_of(t.rot)
        if f is not None and self.cat.comps(t.proto).get("IconSmooth", {}).get("mode") == "Diagonal":
            return rot_of(DIAGONAL_FLIP[f])
        return -t.rot

    def _draw_over(self, op):
        """a draw line on the whole ship after mirroring, whatever stood on those tiles is replaced"""
        keep, self.layers = self.layers, {}
        self._draw(op)
        (name, rows), self.layers = next(iter(self.layers.items())), keep
        if name not in self.infra:
            hit = {(x, y) for y, r in enumerate(rows) for x, ch in enumerate(r) if ch != VOID}
            self.things = [t for t in self.things if t.cell not in hit or not self.cat.is_structure(t.proto)]
        self._fill(name, rows)

    def _stamp(self, st, depth):
        if not isinstance(st, dict) or "file" not in st or "at" not in st:
            raise Problem("stamps: write - {file: rooms/x.yml, at: [column, row]}")
        p = next((q for b in (os.path.dirname(self.path), HERE) if os.path.exists(q := os.path.join(b, str(st["file"])))), None)
        if not p:
            raise Problem(f"stamps: no file {st['file']}")
        s, (ax, ay) = Plan(self.cat, p, depth + 1), map(int, st["at"])
        taken = {(x + ax, y + ay) for x, y in s.tiles}
        out = [c for c in taken if not (0 <= c[0] < self.w and 0 <= c[1] < self.h)]
        if out:
            raise Problem(f"stamp {st['file']} at {ax},{ay} sticks out of the plan at {out[0]}")
        self.things = [t for t in self.things if t.cell not in taken]
        self.decals = [d for d in self.decals if (math.floor(d[5] + .5), math.floor(d[6] + .5)) not in taken]
        for (x, y), t in s.tiles.items():
            self.tiles[x + ax, y + ay] = t
        for t in s.things:
            t.x, t.y = t.x + ax, t.y + ay
            self.things.append(t)
        self.decals += [(*d[:5], d[5] + ax, d[6] + ay) for d in s.decals]
        for n in self.infra:
            self.infra[n] = {c for c in self.infra[n] if c not in taken} | {(x + ax, y + ay) for x, y in s.infra[n]}
        name = str(st.get("name") or s.name)
        self.rooms.setdefault(name, (ax, ay, ax + s.w - 1, ay + s.h - 1))

    # -- working out what was left open

    def finish(self, habits):
        """turns things to the wall, lays the automatic cables, gives pipes their shape"""
        self.at = collections.defaultdict(list)
        for t in self.things:
            self.at[t.cell].append(t)
        for t in self.things:
            # the game refuses to turn these at all
            if str(self.cat.comps(t.proto).get("Transform", {}).get("noRot")).lower() == "true":
                # a real map can have one that was told otherwise, leave those as they are
                if t.rot and not self.doc.get("base"):
                    self.problems.append(("warning", t.cell, f"{t.proto} can't be turned, the @ is ignored"))
                    t.rot = 0.
                t.rot = t.rot or 0.
            if t.rot is None:
                # the other half of a mirrored ship looks the other way
                t.rot = self._flip(t.twin) if t.twin and t.twin.rot is not None else rot_of(self._best_face(t, habits))
        auto = [str(a) for a in aslist(self.doc.get("auto"))]
        for a in auto:
            if a not in CABLES:
                raise Problem(f"auto: '{a}' is not one of hv, mv, lv")
        for a in ("hv", "mv", "lv"):
            if a in auto:
                getattr(self, "_auto_" + a)()
        for n, (proto, _) in CABLES.items():
            for x, y in sorted(self.infra[n]):
                self._add(Thing(proto, x, y, 0.))
        for n, color in PIPES.items():
            for c in sorted(self.infra[n]):
                self._pipe(n, c, color)
        self._links()

    def _add(self, t):
        self.things.append(t)
        self.at[t.cell].append(t)

    def solid(self, c):
        return any(self.cat.is_wall(t.proto) for t in self.at.get(c, ()))

    def blocked(self, c):
        return any(self.cat.is_structure(t.proto) and not self.cat.is_door(t.proto) for t in self.at.get(c, ()))

    def _pipe_faces(self, t):
        out = set()
        for n in self.cat.nodes(t.proto):
            if n.get("!") == "PipeNode" or "pipeDirection" in n:
                out |= {(f + (face_of(t.rot) or 0)) % 4 for f in PIPE_DIRS.get(str(n.get("pipeDirection")), ())}
        return out

    def _best_face(self, t, habits):
        x, y = t.cell
        nodes = [n for n in self.cat.nodes(t.proto) if "pipeDirection" in n]
        if nodes and not self.cat.is_wall(t.proto):
            want = "waste" if "Scrubber" in t.proto else "supply"
            own = PIPE_DIRS.get(str(nodes[0]["pipeDirection"]), ())
            if len(own) == 1:
                for layer in (want, "pipes", "supply", "waste"):
                    for f, (dx, dy) in STEP.items():
                        if (x + dx, y + dy) in self.infra[layer]:
                            return (f - next(iter(own))) % 4
        if "CableTerminal" in t.proto:
            for f, (dx, dy) in STEP.items():
                if any(self.cat.has(o.proto, "Smes") for o in self.at.get((x + dx, y + dy), ())):
                    return f
        h = habits.get(t.proto)
        if h and h["n"] >= 8:
            on_wall = self.solid((x, y))
            rel = h["open"] if on_wall else h["wall"]
            if rel and rel[1] >= 0.6:
                faces = []
                for f, (dx, dy) in STEP.items():
                    c = (x + dx, y + dy)
                    ok = c in self.tiles and not self.blocked(c) if on_wall else self.blocked(c)
                    if ok:
                        faces.append(f)
                if faces:
                    return (faces[0] - rel[0]) % 4
        return 0

    def _pipe(self, layer, c, color):
        dirs = set()
        for f, (dx, dy) in STEP.items():
            q = (c[0] + dx, c[1] + dy)
            if q in self.infra[layer]:
                dirs.add(f)
            elif any((f + 2) % 4 in self._pipe_faces(t) for t in self.at.get(q, ()) if not t.proto.startswith("GasPipe") and
                     # where lines cross, a vent takes supply and a scrubber waste
                     not (c in self.infra[(own := "waste" if "Scrubber" in t.proto else "supply")] and own != layer)):
                dirs.add(f)
        shapes = {"GasPipeStraight": {0, 2}, "GasPipeBend": {0, 3}, "GasPipeTJunction": {0, 1, 3}, "GasPipeFourway": {0, 1, 2, 3}}
        if len(dirs) < 2:
            dirs |= {(f + 2) % 4 for f in dirs} or {0, 2}
        for proto, base in shapes.items():
            for r in range(4):
                if {(b + r) % 4 for b in base} == dirs:
                    self._add(Thing(proto, c[0], c[1], rot_of(r), color))
                    return

    # cables: grow a network from the source to whatever is nearest and not served yet
    def _grow(self, layer, sources, goals, done, avoid=frozenset()):
        net = self.infra[layer]
        new = {s for s in sources if s not in avoid}
        net |= new
        reach = set(new) | {c for c in net if c not in avoid}
        goals = [g for g in goals if not done(g, reach)]
        cuts = terminal_cuts(self)
        while goals:
            dist, prev = {c: 0 for c in reach}, {}
            heap = [(0, c) for c in reach]
            heapq.heapify(heap)
            hit = None
            while heap:
                d, c = heapq.heappop(heap)
                if d > dist[c]:
                    continue
                if any(done(g, (c,)) for g in goals):
                    hit = c
                    break
                for dx, dy in STEP.values():
                    q = (c[0] + dx, c[1] + dy)
                    if q not in self.tiles or q in avoid or (c, q) in cuts:
                        continue
                    nd = d + (4 if self.blocked(q) else 1)
                    if nd < dist.get(q, 1e9):
                        dist[q], prev[q] = nd, c
                        heapq.heappush(heap, (nd, q))
            if hit is None:
                for g in goals:
                    self.problems.append(("error", g, f"automatic {layer} cable can't get here"))
                return
            while hit in prev:
                net.add(hit)
                reach.add(hit)
                hit = prev[hit]
            goals = [g for g in goals if not done(g, reach)]

    def _where(self, test):
        return [t.cell for t in self.things if test(t)]

    def device(self, t, group):
        """does it plug into a cable of that group on its own tile"""
        c = self.cat.comps(t.proto)
        return ("PowerSupplier" in c or "PowerNetworkBattery" in c or "CableTerminal" in t.proto or
                "PowerConsumer" in c and "Electrified" not in c) and \
            any(n.get("!") == "CableDeviceNode" and n.get("nodeGroupID") == group for n in self.cat.nodes(t.proto))

    def _auto_hv(self):
        on = lambda g, net: g in net
        smes = self._where(lambda t: self.cat.has(t.proto, "Smes"))
        ins = self._where(lambda t: "CableTerminal" in t.proto or self.cat.has(t.proto, "PowerSupplier") and self.device(t, "HVPower"))
        outs = self._where(lambda t: self.device(t, "HVPower") and "CableTerminal" not in t.proto and not self.cat.has(t.proto, "PowerSupplier"))
        if smes and any("CableTerminal" in t.proto for t in self.things):
            if ins:
                self._grow("hv", ins[:1], ins[1:], on, frozenset(smes))
            side = set(self.infra["hv"])
            shut = frozenset(side | {(x + dx, y + dy) for x, y in side for dx, dy in STEP.values()} - set(smes))
            self._grow("hv", smes[:1], [o for o in outs if o != smes[0]], on, shut)
        elif ins or outs:
            both = ins + outs
            self._grow("hv", both[:1], both[1:], on)

    def _auto_mv(self):
        # a generator has a plug for both, that doesn't make it a substation
        subs = self._where(lambda t: self.device(t, "MVPower") and self.device(t, "HVPower") and not self.cat.has(t.proto, "PowerSupplier"))
        apcs = self._where(lambda t: self.device(t, "MVPower") and not self.device(t, "HVPower"))
        if subs or apcs:
            self._grow("mv", subs or apcs[:1], apcs, lambda g, net: g in net)

    def powered(self, t):
        c = self.cat.comps(t.proto)
        r = c.get("ApcPowerReceiver")
        return r is not None and "ExtensionCableReceiver" in c and str(r.get("needsPower", True)).lower() != "false"

    def _auto_lv(self):
        apcs = self._where(lambda t: self.cat.has(t.proto, "Apc"))
        need = self._where(self.powered)
        if apcs:
            self._grow("lv", apcs, need, lambda g, net: any(math.dist(g, c) <= LV_RANGE for c in net))

    def _links(self):
        for l in self.doc.get("links") or []:
            m = re.fullmatch(r"\s*(\S+)\s*->\s*(.+?)\s*:\s*(\w+)\s*>\s*(\w+)\s*", str(l))
            if not m:
                raise Problem(f"links '{l}': write 3,4 -> 5,6 7,6: Pressed>Toggle")
            sx, sy, _ = parse_spots(m[1], "links")[0]
            src = next((t for t in self.at.get((int(sx), int(sy)), ()) if self.cat.has(t.proto, "DeviceLinkSource")), None)
            if not src:
                raise Problem(f"links '{l}': nothing at {m[1]} can send signals")
            for x, y, _ in parse_spots(m[2], "links"):
                dst = next((t for t in self.at.get((int(x), int(y)), ()) if self.cat.has(t.proto, "DeviceLinkSink")), None)
                if not dst:
                    raise Problem(f"links '{l}': nothing at {x:g},{y:g} listens to signals")
                src.extra = src.extra or []
                src.extra.append((dst, m[3], m[4]))


def _dirs(name):
    letters = {"South": "S", "North": "N", "East": "E", "West": "W", "Longitudinal": "NS", "Lateral": "WE", "Fourway": "NSWE",
               "TNorth": "NWE", "TSouth": "SWE", "TWest": "WNS", "TEast": "ENS"}
    return frozenset(FACES[c] for c in letters.get(name, name[:2] if name.endswith("Bend") else ""))


PIPE_DIRS = {n: _dirs(n) for n in ("North South East West Longitudinal Lateral Fourway TNorth TSouth TWest TEast "
                                   "NWBend NEBend SWBend SEBend").split()}


# ---------------------------------------------------------------- air

SIDE = {"South": 0, "East": 1, "North": 2, "West": 3}


def seals(cat, t):
    """which sides of its tile an entity keeps air from crossing"""
    a = cat.comps(t.proto).get("Airtight")
    if a is None or str(a.get("airBlocked", True)).lower() == "false":
        return frozenset()
    d = a.get("airBlockedDirection")
    if not d or "All" in aslist(d):
        return frozenset(range(4))
    return frozenset((SIDE[x] + (face_of(t.rot) or 0)) % 4 for x in aslist(d) if x in SIDE)


def outside(cat, plan):
    """tiles the vacuum gets to"""
    shut = {c: frozenset().union(*(seals(cat, t) for t in ts)) for c, ts in plan.at.items()}
    airless = {n for n, t in cat.tiles.items() if n in ("Space", "Lattice") or t.get("isSpace") or t.get("mapAtmosphere")}
    start = [(x, y) for x in range(-1, plan.w + 1) for y in range(-1, plan.h + 1)
             if (x, y) not in plan.tiles or plan.tiles[x, y][0] in airless]
    seen, todo = set(start), list(start)
    came = {}
    while todo:
        x, y = todo.pop()
        for f, (dx, dy) in STEP.items():
            q = (x + dx, y + dy)
            if q in seen or not (0 <= q[0] < plan.w and 0 <= q[1] < plan.h):
                continue
            if f in shut.get((x, y), ()) or (f + 2) % 4 in shut.get(q, ()):
                continue
            seen.add(q)
            came[q] = (x, y)
            todo.append(q)
    return seen, came


# ---------------------------------------------------------------- checks

def terminal_cuts(plan):
    """no cable of any kind joins the next one across the side a terminal faces, not even lv"""
    out = set()
    for t in plan.things:
        f = face_of(t.rot or 0) if "CableTerminal" in t.proto else None
        if f is not None:
            q = (t.cell[0] + STEP[f][0], t.cell[1] + STEP[f][1])
            out |= {(t.cell, q), (q, t.cell)}
    return out


def nets_of(cells, cuts=frozenset()):
    ids, n = {}, 0
    for c in cells:
        if c in ids:
            continue
        ids[c] = n
        todo = [c]
        while todo:
            x, y = todo.pop()
            for dx, dy in STEP.values():
                q = (x + dx, y + dy)
                if q in cells and q not in ids and ((x, y), q) not in cuts:
                    ids[q] = n
                    todo.append(q)
        n += 1
    return ids


def pipe_line(t):
    return t.color or ("waste" if "Scrubber" in t.proto else None)


def ship_like(cat, things):
    return any(cat.has(t.proto, "ShuttleConsole", "Thruster") for t in things)


def check(cat, plan, habits):
    out = list(plan.problems)

    def say(level, cell, text):
        out.append((level, cell, text))

    things = plan.things
    seen = set()
    for t in things:
        c = t.cell
        k = (t.proto, round(t.x, 2), round(t.y, 2), round(t.rot or 0, 2))
        if k in seen and not cat.has(t.proto, "Item"):
            say("error", c, f"two {t.proto} on top of each other")
        seen.add(k)
        if c not in plan.tiles and not cat.is_structure(t.proto):
            say("error", c, f"{t.proto} is floating in space, there is no tile under it")
    for c, ts in plan.at.items():
        solid = [t for t in ts if cat.is_wall(t.proto) and len(seals(cat, t)) == 4]
        if len(solid) > 1:
            say("error", c, f"walls inside each other: {', '.join(t.proto for t in solid)}")
        if solid:
            for t in ts:
                k = cat.comps(t.proto)
                h = habits.get(t.proto)
                if t in solid or "SubFloorHide" in k or "WallMount" in k or "Physics" not in k or cat.is_structure(t.proto):
                    continue
                if not h or h["on_wall"] < 0.3:
                    say("error", c, f"{t.proto} is stuck inside {solid[0].proto}")

    # air
    vac, came = outside(cat, plan)
    for n, (x1, y1, x2, y2) in plan.rooms.items():
        bad = [(x, y) for y in range(y1, y2 + 1) for x in range(x1, x2 + 1)
               if (x, y) in vac and (x, y) in plan.tiles and (x, y) in came]
        if bad:
            c = bad[0]
            while c in came and came[c] in plan.tiles and came[c] in came:
                c = came[c]
            say("error", c, f"room {n} is open to space, the air gets out around here")
    inside = {c for c in plan.tiles if c not in vac}
    for t in things:
        if cat.has(t.proto, "GasVentPump", "GasVentScrubber") and t.cell in vac:
            say("error", t.cell, f"{t.proto} is in vacuum")
    if not inside:
        say("error", None, "nothing in here holds air")

    # power
    lines = {n: {t.cell for t in things if t.proto == p} for n, (p, _) in CABLES.items()}
    cuts = terminal_cuts(plan)
    ids = {n: nets_of(c, cuts) for n, c in lines.items()}
    load = supply = 0.
    fed_hv, fed_mv, fed_lv = set(), set(), set()
    for t in things:
        k = cat.comps(t.proto)
        if "PowerSupplier" in k:
            supply += num(k["PowerSupplier"].get("supplyRate") or k["PowerSupplier"].get("maxSupply") or 0)
        for lvl, (_, grp) in CABLES.items():
            if lvl != "lv" and plan.device(t, grp) and t.cell not in lines[lvl] and \
                    not ("PowerSupplier" in k and any(t.cell in c for c in lines.values())):
                say("error", t.cell, f"{t.proto} needs a {lvl} cable under it")
        if "PowerSupplier" in k and plan.device(t, "HVPower") and t.cell in ids["hv"]:
            fed_hv.add(ids["hv"][t.cell])
        if "PowerSupplier" in k and plan.device(t, "MVPower") and t.cell in ids["mv"]:
            fed_mv.add(ids["mv"][t.cell])
        if "Smes" in k:
            if t.cell in ids["hv"]:
                fed_hv.add(ids["hv"][t.cell])
            if not any("CableTerminal" in q.proto for dx, dy in STEP.values() for q in plan.at.get((t.cell[0] + dx, t.cell[1] + dy), ())):
                say("warning", t.cell, f"{t.proto} has no CableTerminal next to it, nothing charges it")
    for t in things:
        if plan.device(t, "HVPower") and plan.device(t, "MVPower") and not cat.has(t.proto, "PowerSupplier"):
            if t.cell in ids["hv"] and ids["hv"][t.cell] not in fed_hv:
                say("error", t.cell, f"{t.proto} is on an hv line without a generator or SMES")
            elif t.cell in ids["mv"]:
                fed_mv.add(ids["mv"][t.cell])
    makers = {ids["hv"].get(t.cell) for t in things if cat.has(t.proto, "PowerSupplier")} - {None}
    for t in things:
        if "CableTerminal" in t.proto:
            f = face_of(t.rot or 0)
            q = (t.cell[0] + STEP[f][0], t.cell[1] + STEP[f][1]) if f is not None else None
            if not any(any(n.get("!") == "CableTerminalPortNode" for n in cat.nodes(o.proto)) for o in plan.at.get(q, ())):
                say("error", t.cell, f"{t.proto} has to face the SMES or substation it charges")
            if t.cell not in lines["hv"] | lines["mv"]:
                say("error", t.cell, f"{t.proto} needs an hv cable under it")
            elif t.cell in ids["hv"] and ids["hv"][t.cell] not in makers:
                say("warning", t.cell, f"{t.proto} charges from a line no generator feeds")
    has_power = any(cat.has(t.proto, "PowerSupplier", "Smes", "Apc") for t in things)
    for t in things:
        if cat.has(t.proto, "Apc"):
            if t.cell in ids["mv"] and ids["mv"][t.cell] not in fed_mv:
                say("error", t.cell, f"{t.proto} is on an mv line without a working substation")
            if t.cell in ids["lv"]:
                fed_lv.add(ids["lv"][t.cell])
            else:
                say("error", t.cell, f"{t.proto} needs an lv cable under it")
    live = [c for c, n in ids["lv"].items() if n in fed_lv]
    for t in things:
        if plan.powered(t):
            load += num(cat.comps(t.proto)["ApcPowerReceiver"].get("powerLoad") or 5)
            near = min((*ids["lv"], *(o.cell for o in things if cat.has(o.proto, "Apc"))), key=lambda c: math.dist(t.cell, c), default=None)
            if has_power and any(math.dist(t.cell, c) <= 3 for c in live) and near not in live:
                say("error", t.cell, f"{t.proto} hangs on the dead lv cable at {near[0]},{near[1]}, the nearest one counts")
            if has_power and not any(math.dist(t.cell, c) <= 3 for c in live):
                say("error", t.cell, f"{t.proto} gets no power, there is no live lv cable within 3 tiles")
    if ship_like(cat, things) and not supply:
        say("error", None, "there is no generator anywhere")
    # everything at full tilt at once hardly happens, ships in use make a tenth to a fifth of it
    if has_power and supply and load > supply * 8:
        say("warning", None, f"everything together wants {load / 1000:.1f} kW, the generators make {supply / 1000:.1f} kW")

    # pipes
    open_ends = collections.defaultdict(list)
    for t in things:
        f = plan._pipe_faces(t)
        for d in f:
            open_ends[t.cell, d].append(t)
    for (c, d), ts in open_ends.items():
        dx, dy = STEP[d]
        if len(ts) > 1 and len({pipe_line(t) for t in ts} - {None}) > 1:
            say("error", c, "two pipes leave this tile on the same side, they will mix: " + ", ".join(t.proto for t in ts))
        if ((c[0] + dx, c[1] + dy), (d + 2) % 4) not in open_ends and not cat.has(ts[0].proto, "GasPort"):
            say("warning", c, f"{ts[0].proto} has a loose end to the {dict(zip(range(4), ('south', 'east', 'north', 'west')))[d]}")

    up = {}

    def top(i):
        while up.setdefault(i, i) != i:
            i = up[i]
        return i

    for (c, d), ts in open_ends.items():
        for o in open_ends.get(((c[0] + STEP[d][0], c[1] + STEP[d][1]), (d + 2) % 4), ()):
            for t in ts:
                # a pump or valve lets it through as well, near enough
                up[top(id(t))] = top(id(o))
    sources = {top(id(t)) for t in things if cat.has(t.proto, "GasPort", "GasMiner", "GasCanister", "AtmosPipeSource")}
    for t in things:
        if cat.has(t.proto, "GasVentPump") and plan._pipe_faces(t) and top(id(t)) not in sources:
            say("warning", t.cell, f"{t.proto} gets no gas, its pipes don't lead to a GasPort (with an AirCanister on it)")

    # getting around
    walk = {c for c in inside if not plan.blocked(c)}
    if walk:
        ids_w = nets_of(walk)
        size = collections.Counter(ids_w.values())
        main = size.most_common(1)[0][0]
        for n, k in size.items():
            if n != main:
                c = min((q for q, m in ids_w.items() if m == n), key=lambda q: (q[1], q[0]))
                say("warning", c, f"{k} tiles here can't be reached from the rest of the inside, no door")

    # ships
    ship = any(cat.has(t.proto, "ShuttleConsole") for t in things)
    if ship:
        faces = collections.Counter()
        for t in things:
            if cat.has(t.proto, "Thruster") and not cat.comps(t.proto)["Thruster"].get("thrusterType") == "Angular" and "Gyro" not in t.proto:
                f = face_of(t.rot)
                if f is None:
                    continue
                faces[f] += 1
                n = STEP[(f + 2) % 4]
                q = (t.cell[0] + n[0], t.cell[1] + n[1])
                if q in plan.tiles and plan.tiles[q][0] != "Lattice":
                    say("error", t.cell, f"{t.proto} blows into the ship, the tile {q[0]},{q[1]} behind it must be space")
        for f in range(4):
            if not faces[f]:
                say("warning", None, f"no thruster pushes {('down', 'right', 'up', 'left')[f]} (needs one facing @{FACE_NAMES[f]})")
        for t in things:
            f = face_of(t.rot or 0)
            if "Gyro" in t.proto or not cat.has(t.proto, "Thruster") or f is None:
                continue
            bare = [d for d in ((f + 1) % 4, (f + 3) % 4) if not any(
                cat.is_structure(o.proto) or cat.has(o.proto, "Thruster")
                for o in plan.at.get((t.cell[0] + STEP[d][0], t.cell[1] + STEP[d][1]), ()))]
            if bare:
                say("warning", t.cell, f"{t.proto} sticks out of the armour, sink it into a notch with hull on both sides")
        # counted from the ships in use: 11 at the back is a battlecruiser of 800 tiles
        limit = 3 if len(plan.tiles) < 100 else 4 if len(plan.tiles) < 220 else 6 if len(plan.tiles) < 480 else 10 if len(plan.tiles) < 700 else 14
        if faces[2] > limit:
            say("warning", None, f"{faces[2]} thrusters at the back is a lot for {len(plan.tiles)} tiles, ships of that size have {limit} at most")
        if not any("Gyro" in t.proto for t in things):
            say("warning", None, "no gyroscope, the ship can't turn")
        if not any(cat.has(t.proto, "Docking") for t in things):
            say("warning", None, "no docking airlock (AirlockShuttle and the like)")
        if not any(cat.has(t.proto, "GravityGenerator") for t in things):
            say("warning", None, "no gravity generator")
    if inside and not any(cat.has(t.proto, "PoweredLight") for t in things):
        say("warning", None, "it is dark in there, no lights")

    # armour is one tile thick
    skin = {c for c in plan.at if plan.solid(c)}
    deep = [c for c in skin if all((c[0] + i, c[1] + j) in skin or (c[0] + i, c[1] + j) not in plan.tiles
                                   for i in (-1, 0, 1) for j in (-1, 0, 1))]
    if len(deep) > max(4, len(skin) * .06):
        say("warning", min(deep), f"{len(deep)} walls only touch other walls or space, the armour is two thick there (first one here)")

    # empty halls and empty floor
    if len(plan.tiles) < 1000:
        def filled(c):
            return any(not cat.has(t.proto, "SubFloorHide", "Door", "PoweredLight", "WallMount", "Item", "WarpPoint") and
                       not cat.is_structure(t.proto) and not t.proto.startswith(("Catwalk", "Atmos", "Carpet", "SurveillanceCamera", "GasVent"))
                       for t in plan.at.get(c, ()))
        shut = lambda c: c not in plan.tiles or plan.blocked(c)
        doors = {c for c in walk if any(cat.is_door(t.proto) for t in plan.at[c]) and not all("Firelock" in t.proto for t in plan.at[c] if cat.is_door(t.proto))}
        for (dx, dy), (sx, sy) in (((1, 0), (0, 1)), ((0, 1), (1, 0))):
            hall = {c for c in walk if c not in doors and not filled(c) and
                    all(shut(n) or n in doors for n in ((c[0] + sx, c[1] + sy), (c[0] - sx, c[1] - sy)))}
            for c in sorted(hall):
                if (c[0] - dx, c[1] - dy) in hall:
                    continue
                n = 1
                while (c[0] + dx * n, c[1] + dy * n) in hall:
                    n += 1
                if n > 8:
                    say("warning", c, f"{n} tiles of hallway where nothing happens, let people walk through rooms and niches instead")
        bare = {c for c in walk if not filled(c)}
        done = set()
        for x, y in sorted(bare, key=lambda c: (c[1], c[0])):
            if all((x + i, y + j) in bare and (x + i, y + j) not in done for i in range(3) for j in range(3)):
                done |= {(x + i, y + j) for i in range(3) for j in range(3)}
                say("warning", (x + 1, y + 1), "3x3 of empty floor around here, the room is too big or not furnished")

    # placed unlike anybody else places it
    for t in things:
        h = habits.get(t.proto)
        if not h or h["n"] < 40 or cat.is_structure(t.proto) or cat.has(t.proto, "Thruster"):
            continue
        on = plan.solid(t.cell)
        if h["on_wall"] > 0.9 and not on:
            say("warning", t.cell, f"{t.proto} is normally put on the wall tile itself ({h['on_wall']:.0%} of {h['n']})")
        rel = h["open"] if on else h["wall"]
        f = face_of(t.rot)
        if rel and rel[1] > 0.9 and f is not None and (not on) == (h["on_wall"] < 0.5):
            d = (rel[0] + f) % 4
            q = (t.cell[0] + STEP[d][0], t.cell[1] + STEP[d][1])
            if (q not in plan.tiles or plan.blocked(q)) if on else not plan.blocked(q):
                good = plan._best_face(t, habits)
                say("warning", t.cell, f"{t.proto} faces the wrong way, try @{FACE_NAMES[good]}" if good != f else
                    f"{t.proto} is normally put next to a wall")
    order = {"error": 0, "warning": 1}
    uniq = list(dict.fromkeys(out))
    return sorted(uniq, key=lambda p: (order[p[0]], p[2], p[1] or (-1, -1))), {"load": load, "supply": supply, "inside": len(inside)}


# ---------------------------------------------------------------- writing a real map

GRID = """  - uid: 1
    components:
    - type: MetaData
      name: {name}
    - type: Transform
      pos: 0,0
      parent: invalid
    - type: MapGrid
      chunks:
{chunks}
    - type: Broadphase
    - type: Physics
      bodyStatus: InAir
      angularDamping: 0.05
      linearDamping: 0.05
      fixedRotation: False
      bodyType: Dynamic
    - type: Fixtures
      fixtures: {{}}
    - type: OccluderTree
    - type: SpreaderGrid
    - type: Shuttle
    - type: GridPathfinding
    - type: Gravity
      gravityShakeSound: !type:SoundPathSpecifier
        path: /Audio/Effects/alert.ogg
{decals}
{air}
    - type: GasTileOverlay
    - type: RadiationGridResistance
    - type: BecomesStation
      id: {id}"""


def fnum(v):
    s = f"{v:.6f}".rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


def q(s):
    return s if re.fullmatch(r"[A-Za-z_][\w ]*", s) else "'" + s.replace("'", "''") + "'"


def write_map(cat, plan, out, base_path=None):
    def game(x, y):
        return plan.ox + x + 0.5, plan.oy + (plan.h - 1 - y) + 0.5

    base = GameMap(base_path) if base_path else None
    rnd = random.Random(int(hashlib.md5(plan.id.encode()).hexdigest()[:8], 16))
    tilemap = dict(base.tilemap) if base else {0: "Space"}
    ids = {}
    for k, v in tilemap.items():
        ids.setdefault(v, k)
    if "Space" not in ids:
        ids["Space"] = max(tilemap) + 1
        tilemap[ids["Space"]] = "Space"
    chunks = {}
    for (x, y), (name, variant, turn) in plan.tiles.items():
        if name not in ids:
            ids[name] = max(tilemap) + 1
            tilemap[ids[name]] = name
        gx, gy = plan.ox + x, plan.oy + plan.h - 1 - y
        old = base.tiles.get((gx, gy)) if base else None
        if old and old[0] == name:
            variant, turn = old[1], old[2]
        elif variant is None:
            t = cat.tiles[name]
            n = int(t.get("variants") or 1)
            weights = [float(w) for w in t.get("placementVariants") or [1] * n]
            variant = rnd.choices(range(len(weights)), weights)[0] if n > 1 else 0
        b = chunks.setdefault((gx // 16, gy // 16), bytearray(struct.pack("<iBBB", ids["Space"], 0, 0, 0) * 256))
        struct.pack_into("<iBBB", b, ((gy % 16) * 16 + gx % 16) * 7, ids[name], 0, variant, turn)
    chunk_text = "\n".join(f"        {cx},{cy}:\n          ind: {cx},{cy}\n          tiles: {base64.b64encode(bytes(b)).decode()}\n          version: 7"
                           for (cx, cy), b in sorted(chunks.items()))

    groups = collections.defaultdict(list)
    for i, color, z, a, clean, x, y in plan.decals:
        groups[i, color, z, round(a, 6), clean].append((plan.ox + x, plan.oy + plan.h - 1 - y))
    lines, n = ["    - type: DecalGrid", "      chunkCollection:", "        version: 2"], 0
    lines.append("        nodes:" if groups else "        nodes: []")
    for (i, color, z, a, clean), spots in sorted(groups.items(), key=str):
        lines.append("        - node:")
        if clean:
            lines.append("            cleanable: True")
        if z:
            lines.append(f"            zIndex: {z}")
        if a:
            lines.append(f"            angle: {a} rad")
        if color:
            lines.append(f"            color: '{color}'")
        lines += [f"            id: {i}", "          decals:"]
        for x, y in spots:
            lines.append(f"            {n}: {fnum(x)},{fnum(y)}")
            n += 1
    decal_text = "\n".join(lines)

    vac, _ = outside(cat, plan)
    air = collections.defaultdict(lambda: [0, 0])
    for (x, y) in plan.tiles:
        if any(len(seals(cat, t)) == 4 for t in plan.at.get((x, y), ())) and not any(cat.is_door(t.proto) for t in plan.at[x, y]):
            continue
        gx, gy = plan.ox + x, plan.oy + plan.h - 1 - y
        air[gx // 4, gy // 4][0 if (x, y) in vac else 1] |= 1 << (gx % 4 + gy % 4 * 4)
    a = ["    - type: GridAtmosphere", "      version: 2", "      data:", "        tiles:" if air else "        tiles: {}"]
    for (cx, cy), masks in sorted(air.items()):
        a.append(f"          {cx},{cy}:")
        a += [f"            {i}: {m}" for i, m in enumerate(masks) if m]
    a.append("        uniqueMixes:")
    for temp, moles, extra in ((None, [0] * 12, "          immutable: True"), (293.15, AIR, None)):
        a += ["        - volume: 2500"] + ([extra] if extra else []) + ([f"          temperature: {temp}"] if temp else [])
        a += ["          moles:"] + [f"          - {m}" for m in moles]
    a.append("        chunkSize: 4")
    air_text = "\n".join(a)

    entities = collections.defaultdict(list)
    uid_of, notes = {}, []
    if base:
        old = collections.defaultdict(list)
        cables = {p for p, _ in CABLES.values()}
        for e in base.on_grid:
            old[e.proto].append(e)
        for l in old.values():
            l.sort(key=lambda e: e.x)
        xs = {p: [e.x for e in l] for p, l in old.items()}
        turned = lambda a, b: abs((a - b + math.pi) % (2 * math.pi) - math.pi)
        kept, fresh = set(), []
        for t in plan.things:
            x, y = game(t.x, t.y)
            l = xs.get(t.proto, ())
            m = [e for e in old.get(t.proto, ())[bisect.bisect_left(l, x - .01):bisect.bisect_right(l, x + .01)]
                 if e.uid not in kept and abs(e.y - y) < .01 and (t.proto in cables or turned(e.rot, t.rot or 0) < .04)]
            if m:
                e = min(m, key=lambda e: (abs(e.x - x) + abs(e.y - y) + turned(e.rot, t.rot or 0), e.uid))
                kept.add(e.uid)
                uid_of[id(t)] = e.uid
            else:
                fresh.append(t)
        # what the plan could not show was not taken out by anybody either
        kept |= {e.uid for e in base.on_grid if cat.entity(e.proto) is None or
                 not (plan.ox <= e.x <= plan.ox + plan.w and plan.oy <= e.y <= plan.oy + plan.h)}
        gone = {e.uid for e in base.on_grid} - kept
        by_parent = collections.defaultdict(list)
        for e in base.ents:
            by_parent[e.parent].append(e)
        todo = list(gone)
        while todo:
            for e in by_parent[todo.pop()]:
                gone.add(e.uid)
                todo.append(e.uid)
        g = base.grid
        raw = g.raw
        raw = re.sub(r"(    - type: MapGrid\n      chunks:\n).*?(?=\n    - type: |\Z)", lambda m: m[1] + chunk_text, raw, count=1, flags=re.S)
        if plan.doc.get("decals") or "- type: DecalGrid" in raw:
            raw = re.sub(r"    - type: DecalGrid\n.*?(?=\n    - type: |\Z)", lambda m: decal_text, raw, count=1, flags=re.S)
        m = re.search(r"    - type: GridAtmosphere\n.*?(?=\n    - type: |\Z)", raw, re.S)
        if m:
            temps = set(re.findall(r"temperature: (\S+)", m[0]))
            changed = {(plan.ox + x, plan.oy + plan.h - 1 - y) for x, y in plan.tiles} != set(base.tiles) or \
                any(cat.is_structure(t.proto) for t in fresh) or \
                any(cat.is_structure(e.proto) for e in base.on_grid if e.uid in gone)
            if changed and temps <= {"293.15"} and m[0].count("- volume:") <= 4:
                raw = raw.replace(m[0], air_text)
            elif changed:
                notes.append("the hull changed but this map has special gas in it, so the old air was kept. "
                             "Run fixgridatmos in game if new rooms are empty")
        g_uid = g.uid
        dangling = 0
        for e in base.ents:
            if e.uid in gone:
                continue
            r = raw if e is g else e.raw
            entities[e.proto].append((e.uid, r))
            if gone and e is not g and "DeviceL" in r:
                dangling += any(int(x) in gone for x in re.findall(r"^\s+(?:- )?(\d+):?\s*$", r, re.M))
        if dangling:
            notes.append(f"{dangling} devices are still linked to things that were removed")
        head = base.head
        uid = max(e.uid for e in base.ents) + 1
    else:
        fresh, g_uid, uid = plan.things, 1, 2
        entities[""].append((1, GRID.format(name=q(plan.name), id=plan.doc.get("station") or plan.id, chunks=chunk_text,
                                            decals=decal_text, air=air_text)))
        head = "meta:\n  format: 7\n  category: Grid\n  engineVersion: 0.0.0\n  forkId: \"\"\n  forkVersion: \"\"\n" \
               "  time: 01/01/2026 00:00:00\n  entityCount: 0\nmaps: []\ngrids:\n- 1\norphans:\n- 1\nnullspace: []\ntilemap:\n"
    for t in fresh:
        uid_of[id(t)] = uid
        uid += 1
    for t in fresh:
        x, y = game(t.x, t.y)
        r = [f"  - uid: {uid_of[id(t)]}", "    components:", "    - type: Transform"]
        if t.rot and abs(t.rot) > 1e-6:
            r.append(f"      rot: {t.rot} rad")
        r += [f"      pos: {fnum(x)},{fnum(y)}", f"      parent: {g_uid}"]
        if t.color:
            r += ["    - type: AtmosPipeColor", f"      color: '{t.color}'"]
        if t.extra:
            r += ["    - type: DeviceLinkSource", "      linkedPorts:"]
            links = collections.defaultdict(list)
            for dst, a_, b_ in t.extra:
                links[uid_of[id(dst)]].append((a_, b_))
            for d, ports in links.items():
                r.append(f"        {d}:")
                r += [f"        - - {a_}\n          - {b_}" for a_, b_ in ports]
        entities[t.proto].append((uid_of[id(t)], "\n".join(r)))

    count = sum(map(len, entities.values()))
    head = re.sub(r"entityCount: \d+", f"entityCount: {count}", head)
    head = head[:head.index("tilemap:")] + "tilemap:\n" + "\n".join(f"  {k}: {v}" for k, v in sorted(tilemap.items(), key=lambda p: p[0]))
    body = []
    for proto in sorted(entities, key=lambda s: (s != "", s)):
        body.append(f"- proto: {proto or chr(34) * 2}\n  entities:")
        body += [r for _, r in sorted(entities[proto])]
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    with open(out, "w", encoding="utf-8", newline="\n") as f:
        f.write(head + "\nentities:\n" + "\n".join(body) + "\n...\n")
    return count, notes


# ---------------------------------------------------------------- pictures

DEPTH = dict(LowFloors=-14, ThickPipe=-13, ThickWire=-12, ThinPipe=-11, ThinWire=-10, BelowFloor=-9, FloorTiles=-8, FloorObjects=-7,
             Puddles=-6, HighFloorObjects=-5, BlobTiles=-4, DeadMobs=-4, SmallMobs=-3, Walls=-2, WallTops=-1, Objects=0, SmallObjects=1,
             WallMountedItems=2, Items=3, BelowMobs=4, Mobs=4, OverMobs=5, Doors=6, BlastDoors=7, Overdoors=8, Effects=9, Ghosts=10, Overlays=11)
# layers that only show while something is broken, open or bolted
HIDDEN = re.compile(r"Welded|Bolted|Emergency|MaintenancePanel|Electrified|ThrustOn|Thrusting|Damage|Broken|Unlit\b(?<!BaseUnlit)|Sparks|Lock$", re.I)
RSI_DIR = {0: 0, 2: 1, 1: 2, 3: 3}      # our face -> column order in an rsi: south north east west


class Painter:
    def __init__(self, cat):
        self.cat = cat
        self.tex = os.path.join(cat.root, "Resources", "Textures")

    @functools.lru_cache(None)
    def rsi(self, path):
        p = str(path).lstrip("/")
        p = p[9:] if p.startswith("Textures/") else p
        d = os.path.join(self.tex, *p.split("/"))
        try:
            m = json.loads(re.sub(r",(\s*[}\]])", r"\1", open(os.path.join(d, "meta.json"), encoding="utf-8-sig").read()))
        except Exception:
            return None
        return d, m["size"]["x"], m["size"]["y"], {s["name"]: s for s in m["states"]}

    @functools.lru_cache(None)
    def frame(self, path, state, face):
        r = self.rsi(path)
        if isinstance(state, bool):      # yaml reads a state called on or off as yes or no
            state = next((n for n in (("on", "yes", "true") if state else ("off", "no", "false")) if r and n in r[3]), state)
        if not r or str(state) not in r[3]:
            return None
        d, w, h, states = r
        s = states[str(state)]
        dirs = int(s.get("directions") or 1)
        delays = s.get("delays") or [[1]] * dirs
        k = RSI_DIR[face or 0] if dirs >= 4 else 0
        i = sum(len(x) for x in delays[:k])
        try:
            im = Image.open(os.path.join(d, f"{state}.png")).convert("RGBA")
        except Exception:
            return None
        cols = max(im.width // w, 1)
        x, y = i % cols * w, i // cols * h
        return im.crop((x, y, x + w, y + h)), dirs

    @staticmethod
    def tint(im, color):
        if not color:
            return im
        try:
            c = str(color)
            c = ImageColor.getrgb(c)
        except ValueError:
            return im
        c = c if len(c) == 4 else (*c, 255)
        return im if c == (255, 255, 255, 255) else ImageChops.multiply(im, Image.new("RGBA", im.size, c))

    @functools.lru_cache(None)
    def tile(self, name, variant):
        t = self.cat.tiles.get(name) or {}
        s = t.get("sprite")
        if not s:
            return None
        p = str(s).lstrip("/")
        p = p[9:] if p.startswith("Textures/") else p
        try:
            im = Image.open(os.path.join(self.tex, *p.split("/"))).convert("RGBA")
        except Exception:
            return None
        v = variant if (variant + 1) * 32 <= im.width else 0
        return im.crop((v * 32, 0, v * 32 + 32, 32))

    def sprite(self, proto, rot, smooth=None):
        """picture of one entity, with the tile centre in the middle of it"""
        f = face_of(rot)
        return self._sprite(proto, f, None if f is not None else round(rot, 3), smooth)

    @functools.lru_cache(20000)
    def _sprite(self, proto, face, odd, smooth):
        c = self.cat.comps(proto)
        s = c.get("Sprite")
        if s is None:
            return None
        canvas = Image.new("RGBA", (224, 224))

        def paste(im, off=(0, 0)):
            canvas.alpha_composite(im, (max(0, 112 - im.width // 2 + round(off[0] * 32)), max(0, 112 - im.height // 2 - round(off[1] * 32))))

        def vec(v):
            try:
                a, b = str(v).split(",")
                return float(a), float(b)
            except ValueError:
                return 0., 0.

        base, drawn = s.get("sprite"), False
        up = str(s.get("noRot")).lower() == "true" or str(s.get("snapCardinals")).lower() == "true"
        angle = math.degrees(rot_of(face) if face is not None else odd)
        near = face if face is not None else round(odd / (math.pi / 2)) % 4
        layers = s.get("layers") or ([{"state": s["state"]}] if "state" in s else [])
        for l in layers:
            if not isinstance(l, dict) or str(l.get("visible")).lower() == "false" or any(HIDDEN.search(str(m)) for m in aslist(l.get("map"))):
                continue
            got = self.frame(l.get("sprite") or base, l.get("state"), near) if "state" in l else None
            if not got and l.get("texture"):
                p = os.path.join(self.tex, *str(l["texture"]).lstrip("/").replace("Textures/", "").split("/"))
                got = (Image.open(p).convert("RGBA"), 1) if os.path.exists(p) else None
            if not got:
                continue
            im, dirs = got
            if "Firelock" in c and str(l.get("state")).startswith("closed"):
                im = (self.frame(l.get("sprite") or base, "open", near) or got)[0] if l["state"] == "closed" else Image.new("RGBA", im.size)
            im = self.tint(im, l.get("color"))
            if "scale" in l:
                k = vec(l["scale"])
                im = im.resize((max(1, round(im.width * abs(k[0]))), max(1, round(im.height * abs(k[1])))), Image.NEAREST)
            if dirs == 1 and not up and angle:
                im = im.rotate(angle, resample=Image.NEAREST if angle % 90 == 0 else Image.BICUBIC, expand=True)
            paste(im, vec(l.get("offset", "0,0")))
            drawn = True
        sm = c.get("IconSmooth")
        if smooth is not None and sm:
            b, mode = sm.get("base", ""), sm.get("mode", "Corners")
            if mode == "Corners":
                for corner in range(4):
                    got = self.frame(base, f"{b}{smooth[corner]}", corner)
                    if got:
                        paste(got[0])
                        drawn = True
            elif mode in ("CardinalFlags", "Diagonal"):
                got = self.frame(base, f"{b}{smooth[0]}", near)
                if got:
                    im = got[0].rotate(angle, expand=True) if got[1] == 1 and mode == "Diagonal" and not up else got[0]
                    paste(im)
                    drawn = True
        if not drawn:
            i = c.get("Icon") or {}
            got = self.frame(i.get("sprite") or base, i.get("state"), near) if i.get("state") else None
            if not got:
                return None
            paste(got[0])
        im = self.tint(canvas, s.get("color"))
        if "scale" in s:
            k = vec(s["scale"])
            if k != (1, 1) and min(k) > 0:
                n = im.resize((round(224 * k[0]), round(224 * k[1])), Image.NEAREST)
                canvas = Image.new("RGBA", (224, 224))
                if n.width <= 224:
                    canvas.paste(n, ((224 - n.width) // 2, (224 - n.height) // 2))
                else:
                    canvas = n.crop(((n.width - 224) // 2, (n.height - 224) // 2, (n.width + 224) // 2, (n.height + 224) // 2))
                im = canvas
        off = vec(s.get("offset", "0,0"))
        if off != (0, 0):
            im = ImageChops.offset(im, round(off[0] * 32), -round(off[1] * 32))
        box = im.getbbox()
        return (im.crop(box), box[0] - 112, box[1] - 112) if box else None

    def smooth(self, plan, t):
        sm = self.cat.comps(t.proto).get("IconSmooth")
        if not sm or sm.get("mode") == "NoSprite" or str(sm.get("enabled")).lower() == "false":
            return None
        x, y = t.cell
        near = {}
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                near[dx, dy] = any(self.cat.comps(o.proto).get("IconSmooth", {}).get("key") == sm.get("key") and
                                   "IconSmooth" in self.cat.comps(o.proto) for o in plan.at.get((x + dx, y + dy), ()))
        if sm.get("mode", "Corners") == "Corners":
            order = [(0, 1), (1, 1), (1, 0), (1, -1), (0, -1), (-1, -1), (-1, 0), (-1, 1)]   # counter clockwise from south
            out = []
            for corner in range(4):       # se ne nw sw
                cw, dg, ccw = (near[order[(corner * 2 + k) % 8]] for k in range(3))
                out.append(ccw * 1 + dg * 2 + cw * 4)
            return tuple(out)
        if sm["mode"] == "CardinalFlags":
            return (near[0, -1] * 1 + near[0, 1] * 2 + near[1, 0] * 4 + near[-1, 0] * 8,)
        f = face_of(t.rot) or 0
        a, b = STEP[(0 + f) % 4], STEP[(1 + f) % 4]
        return (int(near[a] and near[b] and near[a[0] + b[0], a[1] + b[1]]),)

    def draw(self, plan, view="main", crop=None, px=None, marks=(), grid=True):
        x1, y1, x2, y2 = crop or (0, 0, plan.w - 1, plan.h - 1)
        w, h = x2 - x1 + 1, y2 - y1 + 1
        img = Image.new("RGBA", (w * 32, h * 32), (13, 14, 20, 255))

        def paste(im, x, y):
            if x >= img.width or y >= img.height or x + im.width <= 0 or y + im.height <= 0:
                return
            sx, sy = max(0, -x), max(0, -y)
            img.alpha_composite(im, (max(x, 0), max(y, 0)), (sx, sy))

        rnd = random.Random(1)
        for (x, y), (name, v, turn) in sorted(plan.tiles.items()):
            if x1 <= x <= x2 and y1 <= y <= y2:
                n = int((self.cat.tiles.get(name) or {}).get("variants") or 1)
                im = self.tile(name, rnd.randrange(n) if v is None else v)
                if im:
                    paste(im, (x - x1) * 32, (y - y1) * 32)
                elif name != "Space":
                    paste(Image.new("RGBA", (32, 32), (70, 60, 80, 255)), (x - x1) * 32, (y - y1) * 32)
        for i, color, z, a, _, x, y in sorted(plan.decals, key=lambda d: d[2]):
            s = self.cat.decals.get(i, {}).get("sprite")
            if isinstance(s, dict):
                got = self.frame(s.get("sprite"), s.get("state"), 0)
                if got:
                    im = self.tint(got[0], color)
                    paste(im.rotate(math.degrees(a)) if a else im, round((x - x1) * 32), round((y - y1) * 32))

        def depth(t):
            d = str(self.cat.comps(t.proto).get("Sprite", {}).get("drawdepth", "Objects"))
            return DEPTH.get(d, int(d) if re.fullmatch(r"-?\d+", d) else 0)

        for t in sorted(plan.things, key=lambda t: (depth(t), t.y)):
            c = self.cat.comps(t.proto)
            if not (x1 - 4 <= t.x <= x2 + 4 and y1 - 4 <= t.y <= y2 + 4) or t.proto in {p for p, _ in CABLES.values()} or t.proto.startswith(("GasPipe", "AtmosFix")):
                continue
            got = self.sprite(t.proto, t.rot or 0., self.smooth(plan, t))
            if got:
                im, dx, dy = got
                paste(im, round((t.x - x1 + .5) * 32) + dx, round((t.y - y1 + .5) * 32) + dy)
        if view == "wires":
            img = ImageEnhance.Brightness(ImageEnhance.Color(img).enhance(0.25)).enhance(0.55)
            self.lines(img, plan, x1, y1)
        px = px or max(12, min(48, 1500 // max(w, h)))
        if px != 32:
            img = img.resize((w * px, h * px), Image.NEAREST if px > 32 and px % 32 == 0 else Image.LANCZOS)
        m = 26
        out = Image.new("RGB", (w * px + m, h * px + m), (24, 25, 32))
        out.paste(img, (m, m), img)
        d = ImageDraw.Draw(out, "RGBA")
        font = load_font(max(9, min(13, px // 2 + 1)))
        step = 1 if px >= 20 else 5
        for i in range(w + 1):
            if grid:
                d.line([(m + i * px, m), (m + i * px, m + h * px)], (255, 255, 255, 60 if (i + x1) % 5 == 0 else 18))
            if i < w and (i + x1) % step == 0:
                d.text((m + i * px + px // 2, m // 2), str(i + x1), (210, 215, 230), font, "mm")
        for i in range(h + 1):
            if grid:
                d.line([(m, m + i * px), (m + w * px, m + i * px)], (255, 255, 255, 60 if (i + y1) % 5 == 0 else 18))
            if i < h and (i + y1) % step == 0:
                d.text((m // 2, m + i * px + px // 2), str(i + y1), (210, 215, 230), font, "mm")
        for n, (a, b, c, e) in plan.rooms.items():
            if view == "main" and grid:
                p = (m + (a - x1) * px + 4, m + (b - y1) * px + 3)
                box = d.textbbox(p, n, font)
                d.rectangle((box[0] - 2, box[1] - 1, box[2] + 2, box[3] + 1), (0, 0, 0, 150))
                d.text(p, n, (255, 225, 140), font)
        for level, cell, _ in marks:
            if cell and x1 <= cell[0] <= x2 and y1 <= cell[1] <= y2:
                p = (m + (cell[0] - x1) * px, m + (cell[1] - y1) * px)
                d.rectangle((*p, p[0] + px - 1, p[1] + px - 1), outline=(255, 50, 50, 255) if level == "error" else (255, 190, 0, 255), width=2)
        return out

    def lines(self, img, plan, x1, y1):
        d = ImageDraw.Draw(img, "RGBA")
        for t in plan.things:
            faces = plan._pipe_faces(t)
            if faces:
                c = t.color or ("#990000" if "Scrubber" in t.proto else "#0055CC" if "Vent" in t.proto else "#AAAAAA")
                r = ImageColor.getrgb(c)[:3]
                r = tuple(min(255, v + 70) for v in r)
                cx, cy = (t.x - x1) * 32 + 16, (t.y - y1) * 32 + 16
                for f in faces:
                    d.line((cx, cy, cx + STEP[f][0] * 16, cy + STEP[f][1] * 16), r, 5)
                if not t.proto.startswith("GasPipe"):
                    d.rectangle((cx - 6, cy - 6, cx + 6, cy + 6), outline=r, width=2)
        look = {"CableHV": ((255, 140, 30), -7), "CableMV": ((255, 240, 70), 0), "CableApcExtension": ((80, 230, 90), 7)}
        for proto, (col, off) in look.items():
            cells = {t.cell for t in plan.things if t.proto == proto}
            for x, y in cells:
                cx, cy = (x - x1) * 32 + 16 + off, (y - y1) * 32 + 16 + off
                d.ellipse((cx - 3, cy - 3, cx + 3, cy + 3), col)
                for dx, dy in ((1, 0), (0, 1)):
                    if (x + dx, y + dy) in cells:
                        d.line((cx, cy, cx + dx * 32, cy + dy * 32), col, 3)

    def sheet(self, ids, cols=8):
        font = load_font(11)
        cw, ch = 150, 122
        out = Image.new("RGB", (cols * cw, -(-len(ids) // cols) * ch), (40, 42, 52))
        d = ImageDraw.Draw(out)
        for n, i in enumerate(ids):
            x, y = n % cols * cw, n // cols * ch
            got = self.sprite(i, 0., (0, 0, 0, 0))
            if got:
                im = got[0]
                k = min(80 / im.width, 80 / im.height, 2.5)
                im = im.resize((max(1, round(im.width * k)), max(1, round(im.height * k))), Image.NEAREST)
                out.paste(im, (x + (cw - im.width) // 2, y + 4 + (80 - im.height) // 2), im)
            for k in range(0, min(len(i), 48), 24):
                d.text((x + cw // 2, y + 94 + k // 24 * 13), i[k:k + 24], (225, 228, 240), font, "mm")
        return out


@functools.lru_cache(None)
def load_font(size):
    for n in ("arial.ttf", "DejaVuSans.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"):
        try:
            return ImageFont.truetype(n, size)
        except OSError:
            pass
    try:
        return ImageFont.load_default(size)
    except TypeError:
        return ImageFont.load_default()


# ---------------------------------------------------------------- real map -> plan

SYMBOLS = {"wall": "#%&$XHB", "door": "DdEeGA", "window": "WwVvO0Q", "floor": "_,:;-=~'`\"^*|/\\()[]{}<>!?"}
SPARE = "abcfghijklmnopqrstuxyzCFIJKLMNPRSTUYZ123456789" + "".join(chr(c) for c in (*range(0xC0, 0x17F), *range(0x391, 0x3A9), *range(0x3B1, 0x3C9), *range(0x410, 0x44F), *range(0x3041, 0x3094), *range(0x30A1, 0x30F7), *range(0x4E00, 0x5E00)) if chr(c).isalpha())


class Seen:
    """a real map looked at with the same eyes as a plan"""

    def __init__(self, cat, gm):
        self.cat, self.rooms, self.problems, self.doc, self.infra = cat, {}, [], {}, {n: set() for n in (*CABLES, *PIPES)}
        xs = [x for x, _ in gm.tiles] or [0]
        ys = [y for _, y in gm.tiles] or [0]
        near = [e for e in gm.on_grid if min(xs) - 3 <= e.x <= max(xs) + 4 and min(ys) - 3 <= e.y <= max(ys) + 4]
        ex, ey = [math.floor(e.x) for e in near], [math.floor(e.y) for e in near]
        self.ox, self.oy = min(xs + ex), min(ys + ey)
        self.w, self.h = max(xs + ex) - self.ox + 1, max(ys + ey) - self.oy + 1
        self.far = [e for e in gm.on_grid if e not in near] if len(near) != len(gm.on_grid) else []
        self.tiles = {(x - self.ox, self.h - 1 - (y - self.oy)): t for (x, y), t in gm.tiles.items()}
        self.things = []
        for e in near:
            t = Thing(e.proto, round(e.x - self.ox - .5, 4), round(self.h - 1 - (e.y - self.oy - .5), 4), e.rot)
            m = re.search(r"- type: AtmosPipeColor\n\s+color: '?(#\w+)", e.raw or "")
            t.color = m[1] if m else None
            self.things.append(t)
        self.decals = [(i, c, z, a, cl, x - self.ox, self.h - 1 - (y - self.oy)) for i, c, z, a, cl, x, y in gm.decals() if i in cat.decals]
        self.at = collections.defaultdict(list)
        for t in self.things:
            self.at[t.cell].append(t)
        self.name = gm.name = re.sub(r"\W+", "", os.path.basename(getattr(gm, "path", "map")).split(".")[0])

    solid, blocked, device, powered = Plan.solid, Plan.blocked, Plan.device, Plan.powered
    _pipe_faces, _best_face = Plan._pipe_faces, Plan._best_face


def spot(t):
    f = face_of(t.rot or 0)
    s = f"{fnum(t.x)},{fnum(t.y)}"
    return s + ("" if f is None else "@" + FACE_NAMES[f]) if f is not None else f"{s}@{fnum(math.degrees(t.rot))}"


def to_plan(cat, seen, name, base=None, crop=None):
    x1, y1, x2, y2 = crop or (0, 0, seen.w - 1, seen.h - 1)
    inside = lambda x, y: x1 <= x <= x2 and y1 <= y <= y2
    cells, rest = {}, collections.defaultdict(list)
    infra = {n: set() for n in CABLES}
    cable = {p: n for n, (p, _) in CABLES.items()}
    for (x, y), t in seen.tiles.items():
        if inside(x, y):
            cells[x, y] = [t[0], []]
    skipped = collections.Counter()
    for t in seen.things:
        c = t.cell
        if not inside(*c):
            continue
        if cat.entity(t.proto) is None:
            skipped[t.proto] += 1
            continue
        whole = abs(t.x - c[0]) < .01 and abs(t.y - c[1]) < .01
        if whole and t.proto in cable and c not in infra[cable[t.proto]]:
            infra[cable[t.proto]].add(c)
        elif whole and cat.is_structure(t.proto) and c in cells and face_of(t.rot) is not None:
            cells[c][1].append(f"{t.proto}@{FACE_NAMES[face_of(t.rot)]}")
        else:
            rest[t.proto].append((t.x - x1, t.y - y1, spot_shift(t, x1, y1)))
    combos = collections.Counter(" + ".join([t, *sorted(e)]) for t, e in cells.values())
    pools = {k: iter(v) for k, v in SYMBOLS.items()}
    spare, chars = iter(SPARE), {}
    for combo, _ in combos.most_common():
        ids = [p.split("@")[0] for p in combo.split(" + ")[1:]]
        kind = "floor" if not ids else "door" if any(map(cat.is_door, ids)) else "wall" if any(map(cat.is_wall, ids)) else "window"
        chars[combo] = next(pools[kind], None) or next(spare)
    Q = lambda s: json.dumps(s, ensure_ascii=False)
    out = [f"id: {re.sub(r'[^A-Za-z0-9_]', '', name) or 'Map'}", f"name: {Q(name)}"]
    if base:
        out += [f"base: {Q(base)}   # everything that is not changed keeps its links, contents and settings"]
    if not crop:
        out += [f"origin: [{seen.ox}, {seen.oy}]"]
    out += ["", "legend:"] + [f"  {Q(ch)}: {Q(combo)}" for combo, ch in chars.items()] + ["", "layers:"]

    def rows(name, get):
        out.append(f"  {name}: |-")
        out.extend("    " + "".join(get(x, y) for x in range(x1, x2 + 1)) for y in range(y1, y2 + 1))

    rows("hull", lambda x, y: chars[" + ".join([cells[x, y][0], *sorted(cells[x, y][1])])] if (x, y) in cells else VOID)
    for n, s in infra.items():
        if s:
            rows(n, lambda x, y: "+" if (x, y) in s else VOID)

    def block(title, d):
        if not d:
            return
        out.extend(["", title + ":"])
        for k in sorted(d):
            spots, line = d[k], f"  {Q(k)}:"
            text = " ".join(s for *_, s in sorted(spots, key=lambda s: (s[1], s[0])))
            out.append(f"{line} {Q(text)}")

    block("things", rest)
    dec = collections.defaultdict(list)
    for i, c, z, a, cl, x, y in seen.decals:
        if inside(math.floor(x + .5), math.floor(y + .5)):
            f = face_of(a)
            r = "" if not a else "@" + (FACE_NAMES[f] if f is not None else fnum(math.degrees(a)))
            dec[f"{i}{c or ''}{f'!{z}' if z else ''}{'~' if cl else ''}"].append((x, y, f"{fnum(x - x1)},{fnum(y - y1)}{r}"))
    block("decals", dec)
    return "\n".join(out) + "\n", skipped


def spot_shift(t, dx, dy):
    t2 = Thing(t.proto, t.x - dx, t.y - dy, t.rot)
    return spot(t2)


# ---------------------------------------------------------------- learning from the maps that exist

def corpus(cat):
    base = os.path.join(cat.root, "Resources", "Maps")
    if os.path.isdir(os.path.join(base, "_Crescent")):      # this fork's own maps are the ones to learn from
        base = os.path.join(base, "_Crescent")
    return sorted(f for f in glob.glob(os.path.join(base, "**", "*.yml"), recursive=True) if os.path.basename(os.path.dirname(f)) != "Test")


def learn(cat, force=False):
    path = os.path.join(CACHE, "habits.pkl")
    files = corpus(cat)
    key = (CACHE_VERSION, cat.root, len(files), max((os.path.getmtime(f) for f in files), default=0))
    if not force:
        try:
            with open(path, "rb") as f:
                k, data = pickle.load(f)
            if k == key:
                return data
        except Exception:
            pass
    print(f"(looking at {len(files)} existing maps to learn how things are placed, only when maps change)", file=sys.stderr)
    n, wall_n = collections.Counter(), collections.Counter()
    rel = {"open": collections.defaultdict(collections.Counter), "wall": collections.defaultdict(collections.Counter)}
    style = {}
    for f in files:
        try:
            gm = GameMap(f)
            s = Seen(cat, gm)
        except Exception as e:
            print(f"  skipped {os.path.basename(f)}: {str(e)[:80]}", file=sys.stderr)
            continue
        style[os.path.relpath(f, cat.root).replace("\\", "/")] = dict(
            w=s.w, h=s.h, tiles=collections.Counter(t[0] for t in s.tiles.values()),
            ents=collections.Counter(t.proto for t in s.things), decals=collections.Counter(d[0] + (d[1] or "") for d in s.decals))
        solid = {c for c, ts in s.at.items() if any(cat.is_wall(t.proto) for t in ts)}
        block = {c for c in s.at if s.blocked(c)}
        for t in s.things:
            if cat.is_structure(t.proto) or not cat.raw.get(t.proto):
                continue
            face, (x, y) = face_of(t.rot), t.cell
            n[t.proto] += 1
            on = (x, y) in solid
            wall_n[t.proto] += on
            if face is None:
                continue
            for d, (dx, dy) in STEP.items():
                c = (x + dx, y + dy)
                if on and c in s.tiles and c not in block:
                    rel["open"][t.proto][(d - face) % 4] += 1
                elif not on and c in block:
                    rel["wall"][t.proto][(d - face) % 4] += 1

    def best(p, which, total):
        c = rel[which][p]
        if not c or not total:
            return None
        k, v = c.most_common(1)[0]
        return k, v / total

    habits = {p: dict(n=k, on_wall=wall_n[p] / k, open=best(p, "open", wall_n[p]), wall=best(p, "wall", k - wall_n[p])) for p, k in n.items()}
    data = (habits, style)
    with open(path, "wb") as f:
        pickle.dump((key, data), f, protocol=4)
    write_styles(cat, *data)
    return data


# ---------------------------------------------------------------- what is handed on to the next AI

def leave_note(args):
    """notes go under their heading in LESSONS.md, the same note twice only counts up"""
    heads = {"bad": "## Don't", "good": "## Do", "tool": "## Tool"}
    if len(args) < 2 or args[0] not in heads:
        sys.exit('note bad|good|tool "one sentence"')
    path = os.path.join(HERE, "LESSONS.md")
    lines = open(path, encoding="utf-8").read().split("\n")
    text = " ".join(" ".join(args[1:]).split())
    plain = lambda t: re.sub(r"\W+", " ", re.sub(r" \(x\d+\)$", "", t)).strip().lower()
    for i, l in enumerate(lines):
        if l.startswith("- ") and difflib.SequenceMatcher(None, plain(l), plain(text)).ratio() > 0.8:
            m = re.search(r" \(x(\d+)\)$", l)
            lines[i] = re.sub(r" \(x\d+\)$", "", l) + f" (x{int(m[1]) + 1 if m else 2})"
            print("already known, counted: " + lines[i])
            break
    else:
        i = lines.index(heads[args[0]]) + 1
        while i < len(lines) and not lines[i].startswith("## "):
            i += 1
        while not lines[i - 1].strip():
            i -= 1
        lines.insert(i, "- " + text)
        print("noted")
    open(path, "w", encoding="utf-8", newline="\n").write("\n".join(lines))


FACTIONS = [("DSM ships", "Shuttles/DSM"), ("NCWL ships", "Shuttles/NCWL"), ("SHI ships", "Shuttles/SHI"), ("SRM ships", "Shuttles/SRM"),
            ("TAP ships", "Shuttles/TAP"), ("CMM ships", "Shuttles/CMM"), ("TFSC ships", "Shuttles/TFSC"), ("Civilian ships", "Shuttles/Civilian"),
            ("Stations", "_Crescent/Stations"), ("Points of interest", "_Crescent/POI"), ("Capturable outposts", "_Crescent/CapturablePois"),
            ("Derelicts", "_Crescent/Derelicts"), ("Shelters", "_Crescent/Shelters")]


def kind_of(cat, k):
    c = cat.comps(k)
    return "doors" if "Door" in c else "windows" if "Window" in k or k.startswith("Grille") else "walls" if cat.is_structure(k) else \
        "lights" if "PoweredLight" in c else "engines" if "Thruster" in c else \
        "guns" if "Gun" in c and "Item" not in c or "Hardpoint" in k else "computers" if "Computer" in c else \
        "power" if cat.has(k, "PowerNetworkBattery", "PowerSupplier") or "CableTerminal" in k else \
        "air" if cat.has(k, "GasVentPump", "GasVentScrubber", "AtmosDevice", "AirAlarm", "FireAlarm") else \
        "markers" if "SpawnPoint" in c or "Marker" in k or "Spawner" in k or k.startswith("AtmosFix") else "seats and beds" if "Strap" in c else \
        "on walls" if "WallMount" in c or "sign" in k.lower() or "poster" in k.lower() else "loose items" if "Item" in c else "furniture and machines"


def style_card(cat, title, hits, most=9):
    """what maps of one kind are made of, counted, so nobody has to go and look"""
    T, E, D, M, C = (collections.Counter() for _ in range(5))
    for v in hits:
        T += v["tiles"]
        E += v["ents"]
        for k, n in v["decals"].items():
            if not k.startswith("LatticeCorner"):
                D[k.split("#")[0]] += n
                if "#" in k:
                    C["#" + k.split("#")[1]] += n
        M.update(set(v["ents"]))
    total = max(sum(T.values()), 1)
    dims = sorted((v["w"] * v["h"], f"{v['w']}x{v['h']}") for v in hits)
    out = [f"## {title}", f"{len(hits)} maps, from {dims[0][1]} to {dims[-1][1]}, the middle one is {dims[len(dims) // 2][1]}.", "",
           "- tiles: " + ", ".join(f"{k} {n / total:.0%}" for k, n in T.most_common(10))]
    kinds = collections.defaultdict(list)
    skip = {p for p, _ in CABLES.values()}
    for k, n in E.most_common():
        # used by at least a few of them, one odd ship is not a style
        if cat.entity(k) is None or k in skip or k.startswith("GasPipe") or M[k] < min(3, max(1, len(hits) // 4)):
            continue
        kinds[kind_of(cat, k)].append(f"{k} {n / total * 100:.1f}")
    for g in ("walls", "windows", "doors", "lights", "engines", "guns", "computers", "power", "air", "seats and beds", "furniture and machines", "on walls", "loose items", "markers"):
        if kinds[g]:
            out.append(f"- {g}: {', '.join(kinds[g][:most])}")
    if D:
        out.append("- decals: " + ", ".join(k for k, _ in D.most_common(14)) + f". Colours: {', '.join(k for k, _ in C.most_common(5))}. "
                   f"{sum(D.values()) / total:.1f} per tile")
    return "\n".join(out)


def write_styles(cat, habits, style):
    out = ["# Style cards", "", "Counted from the maps in Resources/Maps by `mapforge.py learn`, don't edit by hand.",
           "The number behind a thing is how many there are per 100 tiles. Only what several maps share is listed.", ""]
    groups = FACTIONS
    if not any("/_Crescent/" in k for k in style):          # another fork: one card per folder that has maps in it
        dirs = collections.Counter(os.path.dirname(k) for k in style)
        groups = [(d.split("Maps", 1)[-1].strip("/") or "Maps", d + "/") for d, _ in dirs.most_common(20)]
    for title, word in groups:
        hits = [v for k, v in style.items() if word.lower() in k.lower() and "nonused" not in k.lower() and sum(v["tiles"].values()) > 30]
        if hits:
            out += [style_card(cat, title, hits), ""]
    out += ["## How things are put down", "", "On the wall means on the same tile as the wall. MapForge turns these the right way by itself when no @ is given.", ""]
    groups = collections.defaultdict(list)
    for p, h in sorted(habits.items(), key=lambda q: -q[1]["n"]):
        if h["n"] < 60 or cat.is_structure(p) or cat.has(p, "SubFloorHide") and not cat.has(p, "GasVentPump"):
            continue
        rel = h["open"] if h["on_wall"] > .8 else h["wall"]
        if h["on_wall"] > .8:
            groups["on the wall tile, facing the room"].append(p)
        elif rel and rel[1] > .85 and rel[0] == 2:
            groups["on the floor with its back to a wall"].append(p)
        elif rel and rel[1] > .85 and rel[0] == 0:
            groups["facing the hull, blowing out the other way"].append(p)
    out += [f"- {g}: {', '.join(l[:45])}" for g, l in groups.items()]
    open(os.path.join(HERE, "STYLES.md"), "w", encoding="utf-8", newline="\n").write("\n".join(out) + "\n")


# ---------------------------------------------------------------- commands

def report(problems, stats):
    for level, cell, text in problems[:80]:
        print(f"  {level:7} {f'{cell[0]},{cell[1]}' if cell else '':>7}  {text}")
    if len(problems) > 80:
        print(f"  ... and {len(problems) - 80} more")
    e = sum(p[0] == "error" for p in problems)
    print(f"{e} errors, {len(problems) - e} warnings. {stats['inside']} tiles hold air, "
          f"power wanted {stats['load'] / 1000:.1f} kW, generated {stats['supply'] / 1000:.1f} kW")
    return e


def open_plan(cat, path, habits):
    if "\nentities:" in open(path, encoding="utf-8-sig").read().replace("\r\n", "\n"):
        gm = GameMap(path)
        gm.path = path
        return Seen(cat, gm)
    p = Plan(cat, path)
    p.finish(habits)
    return p


def base_of(cat, plan):
    b = plan.doc.get("base")
    if not b:
        return None
    for d in (cat.root, os.path.dirname(plan.path), HERE):
        p = os.path.join(d, str(b))
        if os.path.exists(p):
            return p
    raise Problem(f"base: no file {b}")


def main():
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8")
        except Exception:
            pass
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices="go build check render show import cut find sheet tiles style habits register learn note".split())
    ap.add_argument("args", nargs="*")
    ap.add_argument("-o", "--out")
    ap.add_argument("--root")
    ap.add_argument("--view", default="main", choices=("main", "wires"))
    ap.add_argument("--crop", help="column,row,column,row")
    ap.add_argument("--px", type=int, help="pixels per tile")
    ap.add_argument("--clean", action="store_true", help="no grid lines")
    ap.add_argument("--limit", type=int, default=40)
    a = ap.parse_args()
    if a.cmd == "note":
        leave_note(a.args)
        return
    root = find_root(a.root)
    cat = Catalog(root)
    need = lambda n, what: a.args[n] if len(a.args) > n else sys.exit(f"{a.cmd} needs {what}")
    crop = tuple(map(int, a.crop.split(","))) if a.crop else None
    if a.cmd == "find":
        hits = cat.search(need(0, "words to look for"))
        for i in hits[:a.limit]:
            e = cat.entity(i)
            print(f"{i:45} {e['name'] or ''}{' [' + str(e['suffix']) + ']' if e['suffix'] else ''}")
        print(f"{len(hits)} found")
        return
    if a.cmd == "tiles":
        hits = [i for i in sorted(cat.tiles) if not a.args or a.args[0].lower() in i.lower()]
        print("\n".join(hits[:a.limit * 5]), f"\n{len(hits)} found")
        if a.out:
            p = Painter(cat)
            font, cols = load_font(11), 8
            im = Image.new("RGB", (cols * 150, -(-len(hits) // cols) * 86), (40, 42, 52))
            for n, i in enumerate(hits):
                t = p.tile(i, 0)
                if t:
                    im.paste(t.resize((64, 64), Image.NEAREST), (n % cols * 150 + 43, n // cols * 86 + 2))
                ImageDraw.Draw(im).text((n % cols * 150 + 75, n // cols * 86 + 75), i[:25], (225, 228, 240), font, "mm")
            im.save(a.out)
        return
    if a.cmd == "sheet":
        ids = a.args if a.args and all(i in cat.raw for i in a.args) else cat.search(need(0, "words or ids"))
        out = a.out or os.path.join(HERE, "out", "sheet.png")
        os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
        if not ids:
            sys.exit("nothing found")
        Painter(cat).sheet(ids[:a.limit]).save(out)
        print(f"{min(len(ids), a.limit)} of {len(ids)} -> {out}")
        return
    if a.cmd == "learn":
        h, s = learn(cat, True)
        print(f"{len(s)} maps, {len(h)} kinds of things")
        return
    habits, style = learn(cat)
    if a.cmd == "habits":
        side = ("behind... it faces that side", "to its left", "at its back", "to its right")
        for i in a.args:
            h = habits.get(i)
            if not h:
                print(f"{i}: not on any map")
                continue
            print(f"{i}: {h['n']} placed, {h['on_wall']:.0%} of them on a wall tile")
            for k, text in (("open", "on a wall, open floor"), ("wall", "next to a wall, the wall")):
                if h[k] and h[k][1] > .3:
                    print(f"  {text} is {('where it faces', 'on its right hand side', 'behind it', 'on its left hand side')[h[k][0]]}: {h[k][1]:.0%}")
        return
    if a.cmd == "style":
        word = need(0, "part of a map path, like Shuttles/DSM").lower()
        hits = {k: v for k, v in style.items() if word in k.lower()}
        if not hits:
            sys.exit("no map path contains that")
        print(style_card(cat, a.args[0], list(hits.values()), 16))
        return
    path = need(0, "a file")
    if a.cmd in ("import", "cut"):
        gm = GameMap(path)
        gm.path = path
        seen = Seen(cat, gm)
        name = os.path.splitext(os.path.basename(a.out or path))[0]
        rel = None
        if a.cmd == "cut":
            p1, p2 = (tuple(map(int, need(n, "two corners").split(","))) for n in (1, 2))
            crop = (min(p1[0], p2[0]), min(p1[1], p2[1]), max(p1[0], p2[0]), max(p1[1], p2[1]))
        else:
            full = os.path.abspath(path)
            rel = os.path.relpath(full, root).replace("\\", "/") if full.startswith(root) else full
        text, skipped = to_plan(cat, seen, name, rel, crop)
        out = a.out or os.path.join(HERE, "plans" if a.cmd == "import" else "rooms", name + ".yml")
        os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
        open(out, "w", encoding="utf-8", newline="\n").write(text)
        print(f"{seen.w}x{seen.h}, {len(seen.things)} things -> {out}")
        if skipped or seen.far:
            print(f"left out: {dict(skipped)} (no such prototype any more), {len(seen.far)} things far away from the grid")
        return
    try:
        plan = open_plan(cat, path, habits)
        name = os.path.splitext(os.path.basename(path))[0]
        out = lambda s: a.out or os.path.join(HERE, "out", name + s)
        os.makedirs(os.path.join(HERE, "out"), exist_ok=True)
        real = isinstance(plan, Seen)
        if a.cmd == "show":
            grid = getattr(plan, "layers", {}).get("hull") or sys.exit("no hull layer to show")
            w = len(grid[0])
            print("    " + "".join(str(i // 10 % 10) if i % 10 == 0 else " " for i in range(w)) + "\n    " + "".join(str(i % 10) for i in range(w)))
            print("\n".join(f"{i:3} {''.join(r)}" for i, r in enumerate(grid)))
            return
        if a.cmd == "register":
            own = "_Crescent/" if os.path.isdir(os.path.join(root, "Resources", "Maps", "_Crescent")) else ""
            f = plan.doc.get("map_path") or f"/Maps/{own}Shuttles/{plan.id.lower()}.yml"
            print(REGISTER.format(id=plan.id, name=plan.name, path=f, price=plan.doc.get("price") or 50000))
            return
        problems, stats = check(cat, plan, habits)
        errors = 0
        if a.cmd in ("go", "check"):
            errors = report(problems, stats)
        if a.cmd in ("go", "build"):
            if real:
                sys.exit("this is a finished map already, import it first")
            count, notes = write_map(cat, plan, out(".map.yml") if a.cmd == "go" else out(".map.yml"), base_of(cat, plan))
            print(f"map: {out('.map.yml')} ({count} entities, {plan.w}x{plan.h})")
            for n in notes:
                print("  note: " + n)
        if a.cmd in ("go", "render"):
            p = Painter(cat)
            for v in (("main", "wires") if a.cmd == "go" else (a.view,)):
                o = os.path.join(HERE, "out", f"{name}.{v}.png") if a.cmd == "go" else out(f".{v}.png")
                p.draw(plan, v, crop, a.px, problems if a.cmd == "go" and v == "wires" else (), not a.clean).save(o)
                print(f"picture: {o}")
        sys.exit(1 if errors else 0)
    except Problem as e:
        sys.exit(f"PROBLEM: {e}")


REGISTER = """- type: vessel
  id: {id}
  name: {name}
  description: |
    TODO
  price: {price}
  category: Small
  group: None
  path: {path}

- type: gameMap
  id: {id}
  mapName: '{name}'
  mapPath: {path}
  minPlayers: 0
  stations:
    {id}:
      stationProto: StandardCrescentVessel
      components:
        - type: StationNameSetup
          mapNameTemplate: '{name} {{1}}'
          nameGenerator:
            !type:NanotrasenNameGenerator
            prefixCreator: '14'"""


if __name__ == "__main__":
    main()
