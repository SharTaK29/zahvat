"""ЗАХВАТ — викторина на захват территорий для компании.

Ноутбук запускает этот сервер и показывает поле на большом экране (/screen),
ведущий управляет с телефона (/host), игроки подключаются телефонами (/) по QR.
Все устройства должны быть в одной Wi-Fi сети.
"""
import functools, io, json, os, random, re, secrets, shutil, socket, sys, tempfile, threading, time, webbrowser, zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import segno
from PIL import Image, ImageOps

import make_pack

try:
    import pillow_lunasvg  # noqa: F401  registers SVG support in Pillow
except Exception:
    pass

Image.MAX_IMAGE_PIXELS = None  # big photos are ours, not a decompression-bomb attack

FROZEN = getattr(sys, "frozen", False)
APP_DIR = Path(sys.executable).parent if FROZEN else Path(__file__).parent  # packs live next to the exe
WEB = Path(getattr(sys, "_MEIPASS", Path(__file__).parent)) / "web"
PACKS = Path(os.environ.get("ZAHVAT_PACKS") or APP_DIR / "packs")  # the Android app points this at its data dir
HOST_KEY = secrets.token_urlsafe(6)
BASE_TIME, CORRECT_BONUS, WRONG_PENALTY = 60.0, 0.5, 3.0
MAX_SIDE = 12
COLORS = ["#4DEB9A", "#368DF5", "#FA4D54", "#FFC44F", "#B56BEB", "#22C6C8", "#F28C52", "#E77FAF",
          "#A8C85A", "#6F83E8", "#D1A36B", "#58B5A0", "#F5E663", "#9AD0F5", "#C9A0FF", "#FF9AA2"]
IMAGE_EXTS = {
    ext.lower() for ext, fmt in Image.registered_extensions().items()
    if Image.MIME.get(fmt, "").startswith("image/")
} | {".svg"}


class GameError(Exception):
    pass


def list_packs():
    PACKS.mkdir(exist_ok=True)
    return sorted((p.name for p in PACKS.iterdir() if p.is_dir() and not p.name.startswith(".")), key=str.casefold)


MAX_PACK_BYTES = 4 << 30  # unpacked size cap: a pack is pictures, not a zip bomb
PICK_PACK = None  # the Android app sets this to open the system file picker


def zip_name(info):
    """Member name as the author saw it: Windows Explorer writes Cyrillic names in cp866 without the UTF-8 flag."""
    if info.flag_bits & 0x800:
        return info.filename
    raw = info.filename.encode("cp437")
    for enc in ("utf-8", "cp866"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            pass
    return info.filename


def pack_name(filename):
    return make_pack.safe_name(Path(str(filename)).stem)[:60] or "Новый пак"


def import_pack(src, filename, in_play=None):
    """Unpack a pack .zip (theme folders with pictures, optionally inside one top folder) into PACKS.
    The pack is named after that top folder, else after the file. A pack with the same name is replaced,
    except `in_play`, the pack of a running game. -> pack name."""
    name = pack_name(filename)
    try:
        zf = zipfile.ZipFile(src)
    except zipfile.BadZipFile:
        raise GameError("Это не zip-архив. Пак — это .zip с папками тем, в них картинки")
    with zf:
        files = []
        for info in zf.infolist():
            parts = [x for x in zip_name(info).replace("\\", "/").split("/") if x]
            if (info.is_dir() or not parts or Path(parts[-1]).suffix.lower() not in IMAGE_EXTS
                    or any(x.startswith((".", "__MACOSX")) for x in parts)):
                continue
            files.append((parts, info))
        tops = {parts[0] for parts, _ in files}
        if len(tops) == 1 and all(len(parts) >= 3 for parts, _ in files):
            files = [(parts[1:], info) for parts, info in files]  # zipped together with the pack's own folder
            name = pack_name(tops.pop())  # its name survives renaming the file (download sites mangle names)
        if name == in_play:
            raise GameError(f"Пак «{name}» сейчас в игре — замените его после игры")
        files = [(parts, info) for parts, info in files if len(parts) >= 2]
        if not files:
            raise GameError("В архиве нет папок тем с картинками")
        if sum(info.file_size for _, info in files) > MAX_PACK_BYTES:
            raise GameError("Пак больше 4 ГБ — уменьшите картинки")
        PACKS.mkdir(exist_ok=True)
        tmp = Path(tempfile.mkdtemp(dir=PACKS, prefix=".import-"))
        try:
            for parts, info in files:  # names are rebuilt from safe parts, so nothing can escape the folder
                theme, file = make_pack.safe_name(parts[0]) or "Тема", make_pack.safe_name(parts[-1])
                (tmp / theme).mkdir(exist_ok=True)
                with zf.open(info) as f, open(tmp / theme / file, "wb") as out:
                    shutil.copyfileobj(f, out, 1 << 20)
            shutil.rmtree(PACKS / name, ignore_errors=True)
            tmp.rename(PACKS / name)
        except BaseException:
            shutil.rmtree(tmp, ignore_errors=True)
            raise
    return name


def add_pack(src, filename):
    """Import a pack outside the game lock (it can take seconds), then show it in the lobby."""
    with G.lock:
        if G.packjob:
            raise GameError("Пак уже добавляется")
        G.packjob, G.v = "Добавляю пак…", G.v + 1
        in_play = G.pack if G.phase != "lobby" else None
    try:
        name = import_pack(src, filename, in_play)
    finally:
        with G.lock:
            G.packjob, G.v = "", G.v + 1
    with G.lock:
        if G.phase == "lobby":
            G.load_pack(name)
            G.notice = "Добавлен " + G.notice[0].lower() + G.notice[1:]
        else:
            G.notice = f"Пак «{name}» добавлен — выберите его после игры"
        G.v += 1
    return name


def answer_from_filename(path):
    answer = re.sub(r"\s+", " ", path.stem.replace("_", " ")).strip()
    if not answer or answer.casefold() in {"без имени", "без названия", "image", "img", "photo", "picture"}:
        return "НАЗВАНИЕ НЕ ЗАДАНО — ПЕРЕИМЕНУЙТЕ ФАЙЛ"
    return answer


@functools.lru_cache(maxsize=48)
def render_image(path):
    """-> (jpeg bytes fitted to a TV, contrasting backdrop color)."""
    with Image.open(path) as src:
        src.seek(0)  # animated formats show their first frame
        src.draft("RGB", (1920, 1920))  # decode huge JPEGs at reduced size: much faster
        if src.width > 1920 or src.height > 1920:
            src.thumbnail((1920, 1920))
        img = src.convert("RGBA")
    sample = img.copy()
    sample.thumbnail((128, 128))
    lum = alpha = 0.0
    for r, g, b, a in sample.getdata():
        if a:
            w = a / 255
            lum += (0.2126 * r + 0.7152 * g + 0.0722 * b) * w
            alpha += w
    bg = "#FFFFFF" if alpha and lum / alpha < 127.5 else "#080808"  # dark picture -> white backdrop
    back = Image.new("RGBA", img.size, bg)
    back.alpha_composite(img)
    out = io.BytesIO()
    back.convert("RGB").save(out, "JPEG", quality=88)
    return out.getvalue(), bg


def deal(w, h, players):
    """Owner of every cell: the same number for each player, scattered so that, when possible,
    no two neighbouring cells start with the same owner."""
    n = w * h
    nbrs = [[j for j in (i - w, i + w) if 0 <= j < n] + [j for j in (i - 1, i + 1) if 0 <= j < n and j // w == i // w]
            for i in range(n)]
    if players == 2:  # a checkerboard is the only way; n is even here, so both colours get n/2
        flip = random.randrange(2)
        return [(i // w + i % w + flip) % 2 for i in range(n)]
    for _ in range(100):
        owner, left = [None] * n, [n // players] * players
        for _ in range(n):
            # Colour next the free cell with the most differently-owned neighbours (DSatur), ties at random.
            i = max((i for i in range(n) if owner[i] is None),
                    key=lambda i: (len({owner[j] for j in nbrs[i]} - {None}), random.random()))
            allowed = [p for p in range(players) if left[p] and p not in {owner[j] for j in nbrs[i]}]
            if not allowed:
                break
            owner[i] = max(allowed, key=lambda p: (left[p], random.random()))
            left[owner[i]] -= 1
        else:
            return owner
    owner = [i % players for i in range(n)]  # no clean layout found: still equal, just shuffled
    random.shuffle(owner)
    return owner


class Game:
    def __init__(self):
        self.lock = threading.RLock()
        self.v = 0
        self.players = []  # {id, name, color, time}
        self.phase = "lobby"  # lobby | board | duel | result | over
        self.w, self.h = self.want = (6, 6)  # want: the size the host asked for; w×h: what fits now
        self.picked = []  # themes the host chose by hand; empty = random from the whole pack
        self.bonus, self.penalty = CORRECT_BONUS, WRONG_PENALTY
        self.cells = []  # {o: owner index, t: territory id, c: category}
        self.turn = 0
        self.src = self.dst = None
        self.duel = None
        self.result = None
        self.sound = [0, ""]
        self.notice = ""
        self.packjob = ""
        self.pack, self.images, self.bank, self.decks = None, [], {}, {}
        packs = list_packs()
        if packs:
            self.load_pack(packs[0])

    # ---------- lobby ----------
    def load_pack(self, name):
        if name not in list_packs():
            raise GameError("Нет такого пака")
        images, bank = [], {}
        for cat_dir in sorted((p for p in (PACKS / name).iterdir() if p.is_dir()), key=lambda p: p.name.casefold()):
            files = sorted((p for p in cat_dir.rglob("*") if p.is_file() and p.suffix.lower() in IMAGE_EXTS),
                           key=lambda p: p.name.casefold())
            if files:
                bank[cat_dir.name] = list(range(len(images), len(images) + len(files)))
                images += [(str(p), answer_from_filename(p)) for p in files]
        if not bank:
            raise GameError(f"В паке «{name}» нет папок с картинками")
        self.pack, self.images, self.bank, self.picked = name, images, bank, []
        self.notice = f"Пак «{name}»: {len(bank)} тем, {len(images)} картинок"
        self.fit_board()

    def join(self, name):
        name = " ".join(str(name).split())[:20]
        if not name:
            raise GameError("Введите имя")
        for p in self.players:
            if p["name"].casefold() == name.casefold():
                return p["id"]  # same name again = the same person on a new phone
        if self.phase != "lobby":
            raise GameError("Игра уже идёт — дождитесь следующей")
        if len(self.players) >= len(COLORS):
            raise GameError(f"Максимум {len(COLORS)} игроков")
        used = {p["color"] for p in self.players}
        pid = secrets.token_urlsafe(8)
        self.players.append({"id": pid, "name": name, "color": next(c for c in COLORS if c not in used),
                             "time": BASE_TIME})
        self.fit_board()
        return pid

    def kick(self, idx):
        if self.phase != "lobby":
            raise GameError("Удалять игроков можно только до начала игры")
        if 0 <= idx < len(self.players):
            self.players.pop(idx)
            self.fit_board()

    def themes(self):
        return self.picked or list(self.bank)

    def board_problem(self, w, h):
        """Why a w×h board can't be played right now, or None."""
        n, p, t = w * h, len(self.players), len(self.themes())
        if p < 2:
            return "Нужно минимум 2 игрока"
        if n % p:
            return f"Поле {w}×{h} = {n} клеток не делится поровну на {p} игроков"
        if n > t:
            where = "выбрано вручную" if self.picked else "в паке"
            return f"Поле {w}×{h} = {n} клеток, а тем {where} только {t}: уменьшите поле или добавьте темы"
        return None

    def fit_board(self):
        """In the lobby, move to the nearest rectangle that splits evenly between the players and fits the themes."""
        if self.phase != "lobby":
            return
        w0, h0 = self.want
        sizes = [(w, h) for w in range(1, MAX_SIDE + 1) for h in range(1, MAX_SIDE + 1)
                 if not self.board_problem(w, h)]
        if sizes:  # closest cell count, then the squarest, landscape first
            self.w, self.h = min(sizes, key=lambda s: (abs(s[0] * s[1] - w0 * h0), abs(s[0] - w0) + abs(s[1] - h0), -s[0]))

    def settings(self, body):
        if self.phase != "lobby":
            raise GameError("Настройки меняются только в лобби")
        if "themes" in body:
            themes = body["themes"] or []
            if not isinstance(themes, list) or any(t not in self.bank for t in themes):
                raise GameError("Нет таких тем в паке")
            self.picked = list(dict.fromkeys(themes))
        for key, lo, hi in (("bonus", 0, 30), ("penalty", 0, 60)):
            if key in body:
                value = float(body[key])
                if not lo <= value <= hi:
                    raise GameError(f"Время — от {lo} до {hi} секунд")
                setattr(self, key, value)
        if "w" in body or "h" in body:
            w, h = int(body.get("w", self.w)), int(body.get("h", self.h))
            if not (1 <= w <= MAX_SIDE and 1 <= h <= MAX_SIDE):
                raise GameError(f"Стороны поля — от 1 до {MAX_SIDE}")
            self.w, self.h = self.want = (w, h)  # the host's exact choice; start() explains if it doesn't fit
        elif "themes" in body:
            self.fit_board()

    def start(self, w=None, h=None):
        if self.phase not in ("lobby", "over"):
            raise GameError("Игра уже идёт")
        if not self.bank:
            raise GameError("Сначала выберите пак")
        w, h = int(w or self.w), int(h or self.h)
        problem = self.board_problem(w, h)
        if problem:
            raise GameError(problem)
        self.w, self.h = w, h
        owners = deal(w, h, len(self.players))
        cats = random.sample(self.themes(), w * h)  # every cell gets its own theme
        self.cells = [{"o": o, "t": i, "c": c} for i, (o, c) in enumerate(zip(owners, cats))]
        self.decks = {c: random.sample(ix, len(ix)) for c, ix in self.bank.items()}
        for p in self.players:
            p["time"] = BASE_TIME
        self.src = self.dst = self.duel = self.result = None
        self.turn = -1
        self.advance_turn()
        self.phase = "board"
        self.notice = ""

    # ---------- board ----------
    def neighbors(self, i):
        r, c = divmod(i, self.w)
        if r > 0: yield i - self.w
        if r < self.h - 1: yield i + self.w
        if c > 0: yield i - 1
        if c < self.w - 1: yield i + 1

    def territory(self, i):
        o, t = self.cells[i]["o"], self.cells[i]["t"]
        found, stack = {i}, [i]
        while stack:
            for j in self.neighbors(stack.pop()):
                if j not in found and self.cells[j]["o"] == o and self.cells[j]["t"] == t:
                    found.add(j)
                    stack.append(j)
        return found

    def can_attack(self, p):
        return any(c["o"] == p and any(self.cells[j]["o"] != p for j in self.neighbors(i))
                   for i, c in enumerate(self.cells))

    def advance_turn(self):
        n = len(self.players)
        for k in range(1, n + 1):
            if self.can_attack((self.turn + k) % n):
                self.turn = (self.turn + k) % n
                return True
        return False  # one player owns everything

    def select(self, i, actor):
        if self.phase != "board":
            raise GameError("Сейчас нельзя выбирать клетки")
        if actor not in (None, self.turn):
            raise GameError("Сейчас не ваш ход")
        if not 0 <= int(i) < len(self.cells):
            raise GameError("Нет такой клетки")
        i = int(i)
        cell = self.cells[i]
        if cell["o"] == self.turn:
            if not any(self.cells[j]["o"] != self.turn for k in self.territory(i) for j in self.neighbors(k)):
                raise GameError("Эта территория не граничит с соперниками")
            self.src, self.dst = i, None
            return
        if self.src is None:
            raise GameError("Сначала выберите свою территорию")
        target = self.territory(i)
        if not any(j in target for k in self.territory(self.src) for j in self.neighbors(k)):
            raise GameError("Эта клетка не граничит с выбранной территорией")
        if not self.decks.get(cell["c"]):
            raise GameError(f"В теме «{cell['c']}» закончились картинки — выберите другую цель")
        self.dst = i

    # ---------- duel ----------
    def start_duel(self):
        if self.phase != "board" or self.src is None or self.dst is None:
            raise GameError("Сначала выберите атакующую и атакуемую территории")
        a, d = self.turn, self.cells[self.dst]["o"]
        st, tt = self.territory(self.src), self.territory(self.dst)
        # Fresh clock every duel: base time + 1 s for every extra cell of your own territory.
        self.players[a]["time"] = BASE_TIME + len(st) - 1
        self.players[d]["time"] = BASE_TIME + len(tt) - 1
        cat = self.cells[self.dst]["c"]
        self.duel = {"a": a, "d": d, "ans": a, "cat": cat, "area": sorted(st | tt),
                     "land": dict(self.cells[self.src]), "q": self.decks[cat].pop(),
                     "running": True, "last": time.monotonic(),
                     "bonus": [len(st) - 1, len(tt) - 1], "stats": {a: [0, 0], d: [0, 0]}}
        self.phase = "duel"

    def other(self, p):
        return self.duel["d"] if p == self.duel["a"] else self.duel["a"]

    def sync(self):
        """Run the clock of whoever is answering; called by every request and a ticker."""
        d = self.duel
        if self.phase != "duel" or not d["running"]:
            return
        now = time.monotonic()
        p = self.players[d["ans"]]
        p["time"] = max(0.0, p["time"] - (now - d["last"]))
        d["last"] = now
        if p["time"] <= 0:
            self.resolve(self.other(d["ans"]), "Время одного из игроков закончилось")
            self.v += 1

    def answer(self, correct):
        if self.phase != "duel" or not self.duel["running"]:
            raise GameError("Таймер на паузе")
        self.sync()
        if self.phase != "duel":
            return
        d = self.duel
        r = d["ans"]
        d["stats"][r][0] += 1
        self.sound = [self.sound[0] + 1, "ok" if correct else "bad"]
        if correct:
            d["stats"][r][1] += 1
            self.players[r]["time"] += self.bonus
            d["ans"] = self.other(r)
        else:
            self.players[r]["time"] = max(0.0, self.players[r]["time"] - self.penalty)
            if self.players[r]["time"] <= 0:
                return self.resolve(self.other(r), "Время одного из игроков закончилось")
        deck = self.decks[d["cat"]]
        if not deck:
            ta, td = self.players[d["a"]]["time"], self.players[d["d"]]["time"]
            return self.resolve(d["a"] if ta > td else d["d"],  # a tie keeps the territory with the defender
                                f"Картинки в теме «{d['cat']}» закончились — победил тот, у кого больше времени")
        d["q"] = deck.pop()

    def pause(self, on):
        if self.phase != "duel":
            return
        self.sync()
        if self.phase == "duel":
            self.duel["running"] = not on
            self.duel["last"] = time.monotonic()

    def resolve(self, winner, reason):
        d = self.duel
        for i in d["area"]:
            self.cells[i] = {"o": winner, "t": d["land"]["t"], "c": d["land"]["c"]}
        self.result = {
            "winner": winner, "reason": reason, "cat": d["cat"], "land": d["land"]["c"], "size": len(d["area"]),
            "rows": [{"p": p, "time": self.players[p]["time"], "answered": d["stats"][p][0],
                      "correct": d["stats"][p][1], "bonus": d["bonus"][k]} for k, p in enumerate((d["a"], d["d"]))],
        }
        self.duel = None
        self.src = self.dst = None
        self.result["over"] = not self.advance_turn()
        self.phase = "result"

    def next(self):
        if self.phase == "result":
            self.phase = "over" if self.result["over"] else "board"

    def new_game(self):
        self.phase, self.cells, self.duel, self.result = "lobby", [], None, None
        self.src = self.dst = None

    # ---------- packs ----------
    def make_pack(self, name, text):
        name = make_pack.safe_name(str(name))[:60]
        pack = make_pack.parse_list(str(text)[:100_000])
        if not name or not pack:
            raise GameError("Нужно имя пака и список: строка «# Категория», ниже ответы")
        if self.packjob:
            raise GameError("Пак уже создаётся")
        self.packjob = "Начинаю…"

        def work():
            def log(line):
                with self.lock:
                    self.packjob, self.v = line.strip(), self.v + 1
            missing = make_pack.build(pack, PACKS / name, log)
            with self.lock:
                self.packjob, self.v = "", self.v + 1
                self.notice = f"Пак «{name}» готов." + (
                    f" Не нашлось картинок ({len(missing)}): " + ", ".join(missing[:10]) if missing else "")
                if self.phase == "lobby":
                    try:
                        self.load_pack(name)
                    except GameError as e:
                        self.notice = str(e)
        threading.Thread(target=work, daemon=True).start()

    # ---------- view ----------
    def view(self, role, pid):
        self.sync()
        me = next((k for k, p in enumerate(self.players) if p["id"] == pid), None)
        counts = [sum(c["o"] == k for c in self.cells) for k in range(len(self.players))]
        s = {
            "v": self.v, "phase": self.phase, "w": self.w, "h": self.h, "cells": self.cells,
            "players": [{"name": p["name"], "color": p["color"], "time": round(p["time"], 2), "cells": counts[k]}
                        for k, p in enumerate(self.players)],
            "turn": self.turn, "me": me, "pack": self.pack, "result": self.result, "sound": self.sound,
            "bonus": self.bonus, "penalty": self.penalty,
            "src": sorted(self.territory(self.src)) if self.src is not None else [],
            "dst": sorted(self.territory(self.dst)) if self.dst is not None else [],
        }
        if self.duel:
            d = self.duel
            deck = self.decks[d["cat"]]
            s["duel"] = {"a": d["a"], "d": d["d"], "ans": d["ans"], "cat": d["cat"], "running": d["running"],
                         "img": d["q"], "next": deck[-1] if deck else None, "left": len(deck)}
        if role == "host":
            s.update(packs=list_packs(), picker=PICK_PACK is not None, player_url=URLS.get("player"), notice=self.notice, packjob=self.packjob, max_side=MAX_SIDE,
                     themes=list(self.bank), picked=self.picked, problem=self.board_problem(self.w, self.h))
            if self.duel:
                s["duel"]["answer"] = self.images[self.duel["q"]][1]
        return s


G = Game()
URLS = {}


def act(body):
    """Apply one POST action. Host actions need the host key; players act only for themselves."""
    a, host = body.get("action"), body.get("k") == HOST_KEY
    me = next((k for k, p in enumerate(G.players) if p["id"] == body.get("id")), None)
    if a == "join":
        return {"id": G.join(body.get("name", ""))}
    if a == "select":
        if me is None and not host:
            raise GameError("Сначала войдите в игру")
        G.select(body.get("cell", -1), None if host else me)
        return {}
    if not host:
        raise GameError("Только для ведущего")
    actions = {
        "pack": lambda: G.load_pack(body.get("name")), "add": lambda: G.join(body.get("name", "")),
        "kick": lambda: G.kick(int(body.get("idx", -1))), "start": G.start, "settings": lambda: G.settings(body),
        "duel": G.start_duel, "correct": lambda: G.answer(True), "wrong": lambda: G.answer(False),
        "pause": lambda: G.pause(True), "resume": lambda: G.pause(False), "next": G.next,
        "newgame": G.new_game, "makepack": lambda: G.make_pack(body.get("name", ""), body.get("text", "")),
        "pickpack": lambda: PICK_PACK and PICK_PACK(),
    }
    if a not in actions:
        raise GameError("Неизвестное действие")
    actions[a]()
    return {}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass  # keep the console readable

    def send(self, code, body, ctype="application/json", headers=()):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in headers:
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        url = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(url.query).items()}
        if url.path in ("/", "/host", "/screen"):
            return self.send(200, (WEB / "index.html").read_bytes(), "text/html; charset=utf-8")
        if url.path == "/api/state":
            role = q.get("role") if q.get("k") == HOST_KEY else "player"
            with G.lock:
                return self.send(200, G.view(role, q.get("id")))
        if url.path.startswith("/img/"):
            try:
                path = G.images[int(url.path[5:])][0]
                data, bg = render_image(path)
            except (ValueError, IndexError):
                return self.send(404, {"error": "нет картинки"})
            except Exception as e:
                return self.send(500, {"error": f"Не удалось открыть картинку: {e}"})
            return self.send(200, data, "image/jpeg", [("X-Bg", bg)])
        if url.path in ("/qr/player", "/qr/host"):
            if url.path == "/qr/host" and q.get("k") != HOST_KEY:
                return self.send(403, {"error": "нет доступа"})
            buf = io.BytesIO()
            segno.make(URLS[url.path[4:]], error="m").save(buf, kind="svg", scale=10, border=2)
            return self.send(200, buf.getvalue(), "image/svg+xml",)
        self.send(404, {"error": "не найдено"})

    def do_POST(self):
        url = urlparse(self.path)
        if url.path == "/api/upload":  # body is the raw .zip, streamed to disk
            q = {k: v[0] for k, v in parse_qs(url.query).items()}
            if q.get("k") != HOST_KEY:
                return self.send(403, {"error": "Только для ведущего"})
            try:
                left = int(self.headers.get("Content-Length", 0))
                with tempfile.TemporaryFile() as f:
                    while left > 0:
                        chunk = self.rfile.read(min(left, 1 << 20))
                        if not chunk:
                            raise GameError("Загрузка оборвалась")
                        f.write(chunk)
                        left -= len(chunk)
                    return self.send(200, {"name": add_pack(f, q.get("name", ""))})
            except GameError as e:
                return self.send(400, {"error": str(e)})
            except OSError as e:
                return self.send(500, {"error": f"Не удалось сохранить пак: {e}"})
        try:
            body = json.loads(self.rfile.read(min(int(self.headers.get("Content-Length", 0)), 200_000)) or b"{}")
            with G.lock:
                out = act(body)
                G.v += 1
            self.send(200, out)
        except GameError as e:
            self.send(400, {"error": str(e)})
        except (ValueError, TypeError, AttributeError):
            self.send(400, {"error": "Неверный запрос"})


def lan_ip():
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))  # no packet is sent; just picks the LAN interface
            return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"


def ticker():
    while True:
        time.sleep(0.1)
        with G.lock:
            G.sync()


def serve(ip=None):
    """Start the game server in background threads. Returns the URLs for the screen, host and players."""
    for port in range(8765, 8785):
        try:
            server = ThreadingHTTPServer(("0.0.0.0", port), Handler)
            break
        except OSError:
            continue
    else:
        raise RuntimeError("Не нашлось свободного порта 8765–8784")
    ip = ip or lan_ip()
    URLS.update(player=f"http://{ip}:{port}/", host=f"http://{ip}:{port}/host?k={HOST_KEY}",
                screen=f"http://localhost:{port}/screen?k={HOST_KEY}",
                local_host=f"http://localhost:{port}/host?k={HOST_KEY}")
    threading.Thread(target=ticker, daemon=True).start()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return URLS


def main():
    try:
        serve()
    except RuntimeError as e:
        sys.exit(str(e))
    print("ЗАХВАТ запущен. Не закрывайте это окно, пока идёт игра.\n")
    print(f"  Большой экран:  {URLS['screen']}")
    print(f"  Пульт ведущего: {URLS['host']}")
    print(f"  Игроки:         {URLS['player']}")
    print(f"\n  Паки лежат в {PACKS}")
    if "--no-browser" not in sys.argv:
        webbrowser.open(URLS["screen"])
    while True:  # the server runs in its own thread; Ctrl+C or closing the window stops it
        time.sleep(1)


if __name__ == "__main__":
    main()
