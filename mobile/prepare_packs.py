"""Builds seed_packs/: compact copies of the packs bundled into the APK.
Pictures are shrunk to 1024 px (plenty for a phone) so the app stays small.

    python prepare_packs.py
"""
import shutil
from pathlib import Path

from PIL import Image

Image.MAX_IMAGE_PIXELS = None
HERE = Path(__file__).resolve().parent
PACKS = {  # name in the app -> source folder; bigger packs are separate .zip downloads (zahvat-packs releases)
    "Пример": HERE.parent / "app" / "packs" / "Пример",
}
OUT = HERE / "seed_packs"
SIDE = 1024

shutil.rmtree(OUT, ignore_errors=True)
for name, src in PACKS.items():
    for f in src.rglob("*"):
        if not f.is_file():
            continue
        target = OUT / name / f.relative_to(src)
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            with Image.open(f) as img:
                img.seek(0)
                img.draft("RGB", (SIDE, SIDE))
                img.thumbnail((SIDE, SIDE))
                rgba = img.convert("RGBA")
                if rgba.getextrema()[3][0] < 255:  # real transparency: keep it, the game picks a backdrop for it
                    rgba.save(target.with_suffix(".png"), optimize=True)
                else:
                    img.convert("RGB").save(target.with_suffix(".jpg"), quality=78)
        except Exception as e:  # not a picture (e.g. a .txt note) or unreadable: skip it
            print("skip", f, e)
print(sum(f.stat().st_size for f in OUT.rglob("*") if f.is_file()) // 2**20, "MB in", OUT)
