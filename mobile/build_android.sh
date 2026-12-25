#!/bin/sh
# Builds Zahvat.apk next to this script. Needs uv; Android SDK in ~/Android/Sdk; JDK 17 in ~/.cache/briefcase/tools/java17.
set -e
cd "$(dirname "$0")"
[ -d seed_packs ] || uv run -q --python 3.12 --with pillow python prepare_packs.py
[ -d .venv ] || { uv venv -q --python 3.12 .venv && uv pip install -q --python .venv briefcase; }
export PATH="$(dirname "$(uv python find 3.12)"):$PATH"  # Chaquopy needs python3.12 at build time
export ANDROID_HOME="${ANDROID_HOME:-$HOME/Android/Sdk}" JAVA_HOME="${JAVA_HOME:-$HOME/.cache/briefcase/tools/java17}"
[ -d build ] || .venv/bin/briefcase create android --no-input
.venv/bin/briefcase build android -u --no-input
cp build/zahvat/android/gradle/app/build/outputs/apk/debug/app-debug.apk Zahvat.apk
echo "Готово: $(pwd)/Zahvat.apk"
