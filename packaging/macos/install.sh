#!/bin/bash
# Установка и обновление REVER 3D на macOS — Mac mini как сервер 3D-печати офиса.
#
#   curl -fsSL https://raw.githubusercontent.com/ilyasgaziev52-oss/printhub/main/packaging/macos/install.sh | bash
#
# Что делает (без прав администратора):
#   1. ставит uv (менеджер Python), если его нет; Python 3.12 uv скачивает сам — системный не нужен;
#   2. скачивает последний выпуск REVER3D-macOS-<версия>.tar.gz с GitHub и сверяет SHA-256;
#   3. кладёт его в ~/Library/Application Support/REVER3D/versions/<версия>, ставит библиотеки;
#   4. запускает программу фоновой службой launchd (сама поднимается после перезагрузки и сбоев).
# Данные — в ~/Library/Application Support/REVER3D/data, журнал — data/printhub.log и logs/.
# Обновляется программа потом сама (Настройки → Обновления), этот скрипт для первой установки.
#
# Ключи окружения:
#   REVER3D_PORT=8080      порт (по умолчанию 8080)
#   REVER3D_DAEMON=1       служба системы (LaunchDaemon, нужен пароль администратора): работает и без входа
#                          в учётную запись, и macOS не спрашивает разрешение «Локальная сеть»
#   REVER3D_FROM=файл.tgz  поставить из готового архива, а не скачивать
set -euo pipefail

REPO="ilyasgaziev52-oss/printhub"
ROOT="$HOME/Library/Application Support/REVER3D"
LABEL="kz.rever.rever3d"
PORT="${REVER3D_PORT:-8080}"
VER="${1:-}"
say() { printf '\n\033[1m▸ %s\033[0m\n' "$*"; }
die() { printf '\n\033[31m✗ %s\033[0m\n' "$*" >&2; exit 1; }

[ "$(uname -s)" = "Darwin" ] || die "Этот скрипт — для macOS"
mkdir -p "$ROOT/versions" "$ROOT/data" "$ROOT/logs"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

# ---------------------------------------------------------------- 1. uv
UV="$(command -v uv || true)"
[ -n "$UV" ] || { [ -x "$HOME/.local/bin/uv" ] && UV="$HOME/.local/bin/uv"; } || true
if [ -z "$UV" ]; then
  say "Ставлю uv (Python для программы)"
  curl -LsSf https://astral.sh/uv/install.sh | env UV_NO_MODIFY_PATH=1 sh
  UV="$HOME/.local/bin/uv"
fi
[ -x "$UV" ] || die "uv не установился"

# ---------------------------------------------------------------- 2. выпуск
if [ -n "${REVER3D_FROM:-}" ]; then
  cp "$REVER3D_FROM" "$TMP/r.tgz"
  VER="${VER:-$(basename "$REVER3D_FROM" | sed -E 's/^REVER3D-macOS-(.+)\.tar\.gz$/\1/')}"
else
  if [ -z "$VER" ]; then
    VER="$(curl -fsSL "https://api.github.com/repos/$REPO/releases/latest" | grep -m1 '"tag_name"' | sed -E 's/.*"v?([^"]+)".*/\1/')"
  fi
  [ -n "$VER" ] || die "Не удалось узнать последнюю версию на GitHub"
  URL="https://github.com/$REPO/releases/download/v$VER/REVER3D-macOS-$VER.tar.gz"
  say "Скачиваю REVER 3D $VER"
  curl -fL --progress-bar -o "$TMP/r.tgz" "$URL" || die "Нет архива для macOS в выпуске v$VER"
  curl -fsSL -o "$TMP/r.sha" "$URL.sha256" || die "Нет контрольной суммы архива"
  WANT="$(cut -d' ' -f1 "$TMP/r.sha")"
  GOT="$(shasum -a 256 "$TMP/r.tgz" | cut -d' ' -f1)"
  [ "$WANT" = "$GOT" ] || die "Контрольная сумма не совпала — архив повреждён"
fi

DEST="$ROOT/versions/$VER"
rm -rf "$DEST"
mkdir -p "$DEST"
tar -xzf "$TMP/r.tgz" -C "$DEST" --strip-components=1
printf '{"version": "%s", "platform": "macos"}\n' "$VER" > "$DEST/installed.json"

# ---------------------------------------------------------------- 3. Python и библиотеки
if [ ! -x "$ROOT/venv/bin/python" ]; then
  say "Готовлю Python 3.12"
  "$UV" venv --python 3.12 --seed "$ROOT/venv"
fi
say "Ставлю библиотеки (первый раз — пара минут)"
"$UV" pip install --python "$ROOT/venv/bin/python" -q -r "$DEST/packaging/macos/requirements-mac.txt"
ln -sfn "$DEST" "$ROOT/current"
# для автообновления: где uv
printf '%s\n' "$UV" > "$ROOT/uv-path.txt"

# ---------------------------------------------------------------- 4. служба launchd
PY="$ROOT/venv/bin/python"
write_plist() {  # $1 — файл, $2 — пользователь для LaunchDaemon (пусто для LaunchAgent)
  cat > "$1" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key><array>
    <string>$PY</string><string>-m</string><string>printhub.desktop</string>
    <string>--no-tray</string><string>--no-browser</string>
    <string>--data</string><string>$ROOT/data</string><string>--port</string><string>$PORT</string>
  </array>
  <key>WorkingDirectory</key><string>$ROOT/current</string>
  <key>EnvironmentVariables</key><dict>
    <key>PYTHONPATH</key><string>$ROOT/current</string>
    <key>REVER3D_ROOT</key><string>$ROOT</string>
    <key>PATH</key><string>/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin</string>
  </dict>
  $( [ -n "$2" ] && printf '<key>UserName</key><string>%s</string>' "$2" )
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>10</integer>
  <key>ProcessType</key><string>Interactive</string>
  <key>StandardOutPath</key><string>$ROOT/logs/stdout.log</string>
  <key>StandardErrorPath</key><string>$ROOT/logs/stderr.log</string>
</dict></plist>
PLIST
}

if [ "${REVER3D_DAEMON:-}" = "1" ]; then
  say "Запускаю службой системы (нужен пароль администратора)"
  PL="/Library/LaunchDaemons/$LABEL.plist"
  write_plist "$TMP/svc.plist" "$(id -un)"
  launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
  rm -f "$HOME/Library/LaunchAgents/$LABEL.plist"
  sudo launchctl bootout "system/$LABEL" 2>/dev/null || true
  sudo install -m 644 -o root -g wheel "$TMP/svc.plist" "$PL"
  sudo launchctl bootstrap system "$PL"
  sudo launchctl kickstart -k "system/$LABEL"
  printf 'system\n' > "$ROOT/service-domain.txt"
else
  say "Запускаю фоновой службой"
  mkdir -p "$HOME/Library/LaunchAgents"
  PL="$HOME/Library/LaunchAgents/$LABEL.plist"
  write_plist "$PL" ""
  launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
  launchctl bootstrap "gui/$(id -u)" "$PL"
  launchctl kickstart -k "gui/$(id -u)/$LABEL"
  printf 'gui/%s\n' "$(id -u)" > "$ROOT/service-domain.txt"
fi

# ---------------------------------------------------------------- 5. проверка
say "Жду запуска"
for _ in $(seq 1 60); do
  if curl -fsS "http://127.0.0.1:$PORT/api/info" >/dev/null 2>&1; then
    IP="$(ipconfig getifaddr en0 2>/dev/null || ipconfig getifaddr en1 2>/dev/null || echo 'адрес-mac-mini')"
    printf '\n\033[32m✓ REVER 3D %s работает\033[0m\n' "$VER"
    printf '  на этом Mac:       http://127.0.0.1:%s\n' "$PORT"
    printf '  с других устройств: http://%s:%s\n' "$IP" "$PORT"
    printf '  журнал: %s/data/printhub.log\n' "$ROOT"
    exit 0
  fi
  sleep 2
done
tail -n 30 "$ROOT/logs/stderr.log" 2>/dev/null || true
die "Программа не ответила за 2 минуты — журнал выше"
