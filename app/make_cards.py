"""Рисует карточки для словесных тем: подсказка на картинке, имя файла — ответ.

Формат списка (UTF-8), строка «подсказка = ответ»:
    # Общее слово
    Скрипичный / Дверной / Гаечный = Ключ        <- через « / » — столбиком со скобкой
    # Продолжи пословицу
    Без труда не вытащишь… = и рыбку из пруда
    # Анаграммы
    ЛДИОККРО = Крокодил                          <- одно слово заглавными — буквы вразрядку
    # Фильм по эмодзи
    🚢🧊💔 = Титаник                              <- одни эмодзи — крупно, цветными

Запуск:  python make_cards.py список.txt папка_пака
Результат: папка_пака/<Тема>/<Ответ>.png — добавьте пак в игру как обычно (zip или папкой).
"""
import re
import sys
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

W, H = 1280, 960
BG, PANEL, EDGE, TEXT = (17, 27, 39), (28, 39, 59), (120, 165, 215), (240, 244, 250)
FONTS = ["/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
         "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", "C:/Windows/Fonts/arialbd.ttf",
         "/System/Library/Fonts/Supplemental/Arial Bold.ttf"]
EMOJI_FONTS = ["/usr/share/fonts/truetype/noto/NotoColorEmoji.ttf", "C:/Windows/Fonts/seguiemj.ttf",
               "/System/Library/Fonts/Apple Color Emoji.ttc"]
EMOJI = re.compile("^[\U0001F000-\U0001FAFF\u2190-\u2BFF\u3030\u303D\u3297\u3299\u200D\uFE0F\u20E3\u00A90-9#* ]+$")


def first(paths):
    for p in paths:
        if Path(p).exists():
            return p
    sys.exit("Не нашёлся шрифт: " + ", ".join(paths))


FONT, EMOJI_FONT = first(FONTS), first(EMOJI_FONTS)


def font(size):
    return ImageFont.truetype(FONT, size)


def panel():
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    for k, a in enumerate((60, 110, 200)):  # soft glow around the card
        d.rounded_rectangle((40 - k * 3, 40 - k * 3, W - 40 + k * 3, H - 40 + k * 3), 48 + k * 3,
                            outline=tuple(int(c * a / 255 + b * (1 - a / 255)) for c, b in zip(EDGE, BG)), width=3)
    d.rounded_rectangle((70, 70, W - 70, H - 70), 36, fill=PANEL)
    return img, d


def wrap(d, text, size, width):
    words, lines = text.split(" "), [""]  # only plain spaces break: letter-spaced anagrams stay on one line
    for w in words:
        t = (lines[-1] + " " + w).strip()
        if d.textlength(t, font=font(size)) <= width or not lines[-1]:
            lines[-1] = t
        else:
            lines.append(w)
    return lines


def centered_text(text):
    if text.isupper() and " " not in text and len(text) > 1:  # an anagram: space the letters out
        text = "\u00a0".join(text)
    img, d = panel()
    for size in range(110, 30, -4):  # biggest size that fits the card
        lines = wrap(d, text, size, W - 260)
        lh = int(size * 1.25)
        if len(lines) * lh <= H - 280 and all(d.textlength(l, font=font(size)) <= W - 260 for l in lines):
            break
    y = (H - len(lines) * lh) // 2
    for l in lines:
        d.text((W // 2, y + lh // 2), l, font=font(size), fill=TEXT, anchor="mm")
        y += lh
    return img


def stacked(lines):
    """Several clues one under another and a brace pointing at the hidden answer."""
    img, d = panel()
    size = 96
    while max(d.textlength(l, font=font(size)) for l in lines) > W - 420 or len(lines) * size * 1.5 > H - 260:
        size -= 4
    lh = int(size * 1.5)
    tw = max(d.textlength(l, font=font(size)) for l in lines)
    x, y0 = int((W - tw - 110) // 2), (H - len(lines) * lh) // 2  # text + brace, centred
    for k, l in enumerate(lines):
        d.text((x, y0 + k * lh + lh // 2), l, font=font(size), fill=TEXT, anchor="lm")
    bx = x + tw + 50
    top, bot, mid, r = y0 + 10, y0 + len(lines) * lh - 10, y0 + len(lines) * lh // 2, 26
    pts = [(bx, top), (bx + r, top + r), (bx + r, mid - r), (bx + 2 * r, mid),
           (bx + r, mid + r), (bx + r, bot - r), (bx, bot)]
    d.line(pts, fill=TEXT, width=7, joint="curve")
    return img


def emoji_line(text):
    img, d = panel()
    glyphs = Image.new("RGBA", (3000, 200))
    ImageDraw.Draw(glyphs).text((10, 20), text.replace(" ", ""), font=ImageFont.truetype(EMOJI_FONT, 109),
                                embedded_color=True)
    glyphs = glyphs.crop(glyphs.getbbox())
    scale = min((W - 300) / glyphs.width, 300 / glyphs.height)
    glyphs = glyphs.resize((int(glyphs.width * scale), int(glyphs.height * scale)), Image.LANCZOS)
    img.paste(glyphs, ((W - glyphs.width) // 2, (H - glyphs.height) // 2), glyphs)
    return img


def card(prompt):
    if EMOJI.match(prompt):
        return emoji_line(prompt)
    if " / " in prompt:
        return stacked([p.strip() for p in prompt.split(" / ")])
    return centered_text(prompt)


def safe_name(answer):
    return re.sub(r'[<>:"/\\|?*]', "", answer).strip(" .")


def build(text, out):
    theme, n = None, 0
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("#"):
            theme = safe_name(line.lstrip("#").strip())
            continue
        if theme is None or " = " not in line:
            raise ValueError(f"Непонятная строка: {line!r} (нужно «# Тема», потом «подсказка = ответ»)")
        prompt, answer = (p.strip() for p in line.rsplit(" = ", 1))
        (out / theme).mkdir(parents=True, exist_ok=True)
        card(prompt).save(out / theme / f"{safe_name(answer)}.png", optimize=True)
        n += 1
    return n


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    n = build(Path(sys.argv[1]).read_text(encoding="utf-8-sig"), Path(sys.argv[2]))
    print(f"Готово: {n} карточек в {sys.argv[2]}")
