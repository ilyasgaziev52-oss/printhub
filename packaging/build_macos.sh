#!/usr/bin/env bash
# Архив REVER 3D для macOS: исходники программы + список библиотек. Ставится и обновляется
# скриптом packaging/macos/install.sh (Python и библиотеки — через uv, служба — launchd).
# Запуск: ./packaging/build_macos.sh 0.3.42  →  dist/REVER3D-macOS-0.3.42.tar.gz и .sha256
set -euo pipefail
cd "$(dirname "$0")/.."
V="${1:?версия}"
OUT="dist"
NAME="REVER3D-macOS-$V"
STAGE="$(mktemp -d)/$NAME"
mkdir -p "$STAGE/packaging" "$OUT"
cp -R printhub "$STAGE/printhub"
cp requirements.txt README.md "$STAGE/"
cp -R packaging/macos "$STAGE/packaging/macos"
find "$STAGE" -name '__pycache__' -type d -prune -exec rm -rf {} +
find "$STAGE" -name '*.pyc' -delete
tar -C "$(dirname "$STAGE")" -czf "$OUT/$NAME.tar.gz" "$NAME"
( cd "$OUT" && sha256sum "$NAME.tar.gz" > "$NAME.tar.gz.sha256" )
echo "готово: $OUT/$NAME.tar.gz"
