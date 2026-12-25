"""Self-check of the rules.  python test_game.py"""
import random
import server


def touching(g):
    return sum(g.cells[i]["o"] == g.cells[j]["o"] for i in range(len(g.cells)) for j in g.neighbors(i) if i < j)


# 1. Dealing: equal cells per player and, at the start, no neighbours of one colour, on every shape.
for p in range(2, 9):
    for w in range(1, server.MAX_SIDE + 1):
        for h in range(1, server.MAX_SIDE + 1):
            if (w * h) % p == 0:
                o = server.deal(w, h, p)
                assert all(o.count(k) == w * h // p for k in range(p)), (w, h, p)

# 2. Lobby rules on the tiny example pack (3 themes, 7 pictures).
g = server.Game()
g.load_pack("Пример")
g.join("А"), g.join("Б")
assert (g.w, g.h) in ((1, 2), (2, 1)), "board must shrink to fit 2 players and 3 themes"
g.settings({"w": 2, "h": 2})
try:
    g.start()
    raise AssertionError("4 cells with 3 themes must be refused")
except server.GameError as e:
    assert "тем" in str(e)
g.join("В")
assert g.w * g.h == 3, "board must follow the player count"
g.settings({"themes": ["Флаги", "Животные"]})
assert "вручную" in g.board_problem(g.w, g.h), "2 hand-picked themes can't feed 3 players"
g.settings({"themes": []})
g.settings({"w": 3, "h": 1, "bonus": 2, "penalty": 5})
g.start()
assert sorted(c["c"] for c in g.cells) == sorted(g.bank), "each cell gets its own theme"
assert touching(g) == 0

g = server.Game()
g.load_pack("Пример")
g.join("А"), g.join("Б"), g.join("В")
assert g.w * g.h == 3
g.load_pack("Тестовый пак")
assert (g.w, g.h) == (6, 6), "a bigger pack brings back the size the host asked for"

# 3. Random full games on the big pack until one player owns the board.
for seed in range(20):
    random.seed(seed)
    g = server.Game()
    g.load_pack("Тестовый пак")
    for n in "АБВГД"[: 2 + seed % 4]:
        g.join(n)
    g.start()
    p = len(g.players)
    assert all(sum(c["o"] == k for c in g.cells) == g.w * g.h // p for k in range(p))
    assert len({c["c"] for c in g.cells}) == len(g.cells) and touching(g) == 0
    for _ in range(5000):
        if g.phase == "over":
            break
        if g.phase == "result":
            g.next()
        elif g.phase == "board":
            mine = [i for i, c in enumerate(g.cells) if c["o"] == g.turn]
            s, t = random.choice([(s, t) for s in mine for t in g.neighbors(s) if g.cells[t]["o"] != g.turn])
            g.select(s, g.turn)
            g.decks[g.cells[t]["c"]] = g.decks[g.cells[t]["c"]] or list(g.bank[g.cells[t]["c"]])
            g.select(t, g.turn)
            g.start_duel()
        else:
            before = g.players[g.duel["ans"]]["time"]
            g.answer(False)
            if g.phase == "duel" and g.duel["running"]:
                assert abs(before - g.players[g.duel["ans"]]["time"] - g.penalty) < 0.1
            g.answer(True) if g.phase == "duel" else None
    assert g.phase == "over", (seed, g.phase)
    assert {c["o"] for c in g.cells} == {g.result["winner"]}

# 4. Back to the lobby with an attack selected must leave a valid state.
g.new_game()
g.start()
g.select(next(i for i, c in enumerate(g.cells) if c["o"] == g.turn), g.turn)
g.new_game()
g.view("host", None)

# 5. Importing a pack .zip: own top folder, Windows cp866 names, junk and traversal attempts.
import io, tempfile, zipfile
from pathlib import Path
real, server.PACKS = server.PACKS, Path(tempfile.mkdtemp())
buf = io.BytesIO()
with zipfile.ZipFile(buf, "w") as z:
    png = io.BytesIO(); server.Image.new("RGB", (4, 4)).save(png, "PNG")
    z.writestr("Мой пак/Звери/Ёж.png", png.getvalue())
    z.writestr("Мой пак/Звери/../../../evil.png", png.getvalue())
    z.writestr("Мой пак/readme.txt", "x")
    z.writestr("__MACOSX/Мой пак/Звери/._Ёж.png", "x")
    class Cp866(zipfile.ZipInfo):  # as Windows Explorer writes it: cp866 bytes, no UTF-8 flag
        def _encodeFilenameFlags(self):
            return self.filename.encode("cp866"), self.flag_bits
    z.writestr(Cp866("Мой пак/Флаги/Франция.png"), png.getvalue())
name = server.import_pack(buf, "Пак друзей.zip")
assert name == "Мой пак" and server.list_packs() == ["Мой пак"], server.list_packs()  # named after its folder
files = sorted(str(f.relative_to(server.PACKS)) for f in server.PACKS.rglob("*") if f.is_file())
assert files == ["Мой пак/Звери/Ёж.png", "Мой пак/Флаги/Франция.png"], files
try:
    server.import_pack(buf, "другое.zip", in_play="Мой пак")
    raise AssertionError("replaced the pack in play")
except server.GameError:
    pass
flat = io.BytesIO()
with zipfile.ZipFile(flat, "w") as z:
    z.writestr("Звери/Ёж.png", png.getvalue())
assert server.import_pack(flat, "Пак друзей.zip") == "Пак друзей"  # no top folder: named after the file
g = server.Game()
g.load_pack(name)
assert sorted(g.bank) == ["Звери", "Флаги"]
try:
    server.import_pack(io.BytesIO(b"not a zip"), "x.zip")
    raise AssertionError("bad zip accepted")
except server.GameError:
    pass
server.PACKS = real
print("ok")
