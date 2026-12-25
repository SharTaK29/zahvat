"""Собирает пак картинок из простого текстового списка, скачивая фото из Википедии.

Формат списка (UTF-8):
    # Животные
    Дикобраз
    Капибара
    # Флаги
    Франция | Флаг Франции        <- ответ | что искать в Википедии
    Апельсин | en:Orange (fruit)  <- en: — искать в английской Википедии

Запуск:  python make_pack.py мой_список.txt [папка_для_zip]   (или кнопка «Создать пак» в пульте ведущего)
Результат: папка packs/<имя списка>/<Категория>/<Ответ>.jpg — её и импортируйте в игру.
Повторный запуск докачивает только недостающие картинки.
"""
import io, json, re, shutil, sys, time, urllib.error, urllib.parse, urllib.request
from pathlib import Path
from PIL import Image

API = "https://ru.wikipedia.org/w/api.php"
UA = {"User-Agent": "party-game-pack-maker/1.0"}  # Wikimedia requires a User-Agent
MAX_SIDE = 1024  # sharp enough on a TV, keeps a shareable pack around 30 MB


def parse_list(text):
    """-> {category: [(answer, query), ...]}"""
    pack, category = {}, None
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        if line.startswith("#"):
            category = line.lstrip("#").strip()
            pack.setdefault(category, [])
        elif category:
            answer, _, query = (part.strip() for part in line.partition("|"))
            pack[category].append((answer, query or answer))
    return pack


def safe_name(answer):
    return re.sub(r'[<>:"/\\|?*]', "", answer).strip(" .")


def fetch(url, timeout=30):
    """GET with polite retries: Wikimedia answers 429 when asked too fast."""
    for attempt in range(7):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code not in (429, 503) or attempt == 6:
                raise
            wait = e.headers.get("Retry-After", "")
            time.sleep(min(int(wait), 120) if wait.isdigit() else 2 ** attempt)


def get_json(params, api=API):
    return json.loads(fetch(api + "?" + urllib.parse.urlencode({"format": "json", **params}), timeout=20))


def find_image_url(query):
    api = API
    if query.startswith("en:"):  # "Апельсин | en:Orange (fruit)": the English article has a better picture
        api, query = API.replace("//ru.", "//en."), query[3:]
    common = {"action": "query", "prop": "pageimages", "piprop": "thumbnail", "pithumbsize": 960}  # a standard thumbnail width: others get throttled
    # Exact article first (follows redirects), then full-text search.
    for params in ({"titles": query, "redirects": 1},
                   {"generator": "search", "gsrsearch": query, "gsrlimit": 1}):
        pages = get_json({**common, **params}, api).get("query", {}).get("pages", {})
        for page in pages.values():
            if "thumbnail" in page:
                return page["thumbnail"]["source"]
    return None


def batch_image_urls(queries):
    """Exact-title lookups, 50 titles per request: the API throttles one-by-one calls. -> {query: url}"""
    found = {}
    for i in range(0, len(queries), 50):
        chunk = queries[i:i + 50]
        q = get_json({"action": "query", "prop": "pageimages", "piprop": "thumbnail", "pithumbsize": 960,
                      "pilimit": 50, "titles": "|".join(chunk), "redirects": 1}).get("query", {})
        alias = {x["from"]: x["to"] for kind in ("normalized", "redirects") for x in q.get(kind, [])}
        urls = {p["title"]: p["thumbnail"]["source"] for p in q.get("pages", {}).values() if "thumbnail" in p}
        for t in chunk:
            r = t
            for _ in range(3):  # normalized -> redirect -> target
                r = alias.get(r, r)
            if r in urls:
                found[t] = urls[r]
    return found


def download(url, target):
    img = Image.open(io.BytesIO(fetch(url)))
    img.load()
    if img.mode in ("RGBA", "LA", "P"):
        img.convert("RGBA").save(target.with_suffix(".png"))
    else:
        img.thumbnail((MAX_SIDE, MAX_SIDE))
        img.convert("RGB").save(target.with_suffix(".jpg"), quality=85)


def build(pack, out, log=print):
    """Downloads missing pictures of {category: [(answer, query)]} into out/. Returns what was not found."""
    missing = []
    todo = [q for category, items in pack.items() for answer, q in items
            if not q.startswith("en:") and not any((out / safe_name(category)).glob(safe_name(answer) + ".*"))]
    try:
        known = batch_image_urls(sorted(set(todo)))
    except Exception as exc:
        log(f"  !!  пакетный поиск не удался ({exc}), ищу по одной")
        known = {}
    for category, items in pack.items():
        folder = out / safe_name(category)
        folder.mkdir(parents=True, exist_ok=True)
        for answer, query in items:
            target = folder / safe_name(answer)
            if any(folder.glob(target.name + ".*")):
                continue
            try:
                url = known.get(query) or find_image_url(query)
                if url:
                    download(url, target)
                    log(f"  ok  {category} / {answer}")
                    continue
            except Exception as exc:
                log(f"  !!  {category} / {answer}: {exc}")
            missing.append(f"{category} / {answer}")
    return missing


def main():
    if len(sys.argv) not in (2, 3):
        sys.exit(__doc__)
    list_file = Path(sys.argv[1])
    out = Path(__file__).resolve().parent / "packs" / list_file.stem
    missing = build(parse_list(list_file.read_text(encoding="utf-8-sig")), out)
    print(f"\nГотово: {out}")
    if len(sys.argv) == 3:  # also pack it into a .zip that the game imports with «Добавить пак»
        archive = shutil.make_archive(str(Path(sys.argv[2]) / list_file.stem), "zip", out)
        print(f"Архив: {archive}")
    if missing:
        print("Не нашлось картинки (положите файл вручную в папку категории):")
        print("\n".join("  - " + m for m in missing))


if __name__ == "__main__":
    main()
