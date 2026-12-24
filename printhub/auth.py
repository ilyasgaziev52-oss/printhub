"""Вход по ПИН-коду: сессии, защита от перебора, проверка «свой ли это компьютер и своя ли страница».

Правила:
* ПИН-код задан — любой запрос к /api требует входа (cookie сессии или Basic).
* ПИН-код ещё не задан — программа доступна только с этого же компьютера и через REVER CRM
  (там вход уже по сессии CRM), остальным устройствам сети — отказ. Интерфейс сразу просит придумать код.
* Запросы со страниц чужих сайтов отклоняются всегда.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import ipaddress
import os
import re
import secrets
import time
from pathlib import Path
from typing import Any, Callable, Mapping, Optional
from urllib.parse import urlsplit

COOKIE = "ph_session"
COOKIE_FRAME = "ph_session_f"     # та же сессия для окна REVER CRM: там программа открыта во фрейме другого адреса
SESSION_DAYS = 30
TUNNEL_HEADER = "x-r3d-tunnel"
PIN_RE = re.compile(r"[0-9]{4,12}")

FREE_TRIES = 5                    # столько ошибок подряд прощаем, дальше — пауза
FIRST_PAUSE_S = 60.0
MAX_PAUSE_S = 3600.0
NET_LIMIT = 30                    # неверных попыток в час со всей сети вместе (много адресов — не обход)
NET_WINDOW_S = 3600.0


class PinError(Exception):
    def __init__(self, text: str, status: int = 401, retry_after: int = 0):
        super().__init__(text)
        self.status = status
        self.retry_after = retry_after


class Limiter:
    """Перебор: после 5 ошибок — пауза 1 минута, дальше вдвое дольше (до часа)."""

    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self.clock = clock
        self.fails: dict[str, tuple[int, float, float]] = {}    # кто → (ошибок, закрыт до, последняя ошибка)
        self.net: list[float] = []

    def wait_s(self, who: str, trusted: bool) -> float:
        now = self.clock()
        n, until, _ = self.fails.get(who, (0, 0.0, 0.0))
        wait = max(0.0, until - now)
        if not trusted:
            self.net = [t for t in self.net if now - t < NET_WINDOW_S]
            if len(self.net) >= NET_LIMIT:
                wait = max(wait, NET_WINDOW_S - (now - self.net[0]))
        return wait

    def fail(self, who: str, trusted: bool) -> None:
        now = self.clock()
        n, _, last = self.fails.get(who, (0, 0.0, 0.0))
        if now - last > 24 * 3600:
            n = 0
        n += 1
        pause = min(MAX_PAUSE_S, FIRST_PAUSE_S * 2 ** min(n - FREE_TRIES, 10)) if n >= FREE_TRIES else 0.0
        self.fails[who] = (n, now + pause, now)
        if not trusted:
            self.net.append(now)
        if len(self.fails) > 2000:
            for k in sorted(self.fails, key=lambda k: self.fails[k][2])[:1000]:
                self.fails.pop(k)

    def ok(self, who: str) -> None:
        self.fails.pop(who, None)


def _host_name(host: str) -> str:
    return (urlsplit("//" + host).hostname or "").lower() if host else ""


def _loopback(name: str) -> bool:
    if name == "localhost":
        return True
    try:
        return ipaddress.ip_address(name).is_loopback
    except ValueError:
        return False


class Auth:
    def __init__(self, data_dir: Path, get_pin: Callable[[], str]):
        self.get_pin = get_pin
        self.limiter = Limiter()
        self.tunnel_token = secrets.token_hex(16)    # известен только туннелю в этом же процессе
        self._key = self._load_key(Path(data_dir) / "session.key")

    @staticmethod
    def _load_key(p: Path) -> bytes:
        """Случайный ключ сессий: без него cookie не подделать, даже зная все 10 000 возможных кодов."""
        try:
            k = p.read_bytes()
            if len(k) >= 32:
                return k
        except OSError:
            pass
        k = secrets.token_bytes(32)
        fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(k)
        return k

    # ------------------------------------------------------------------ откуда запрос
    def via_crm(self, headers: Mapping[str, str]) -> bool:
        return hmac.compare_digest(headers.get(TUNNEL_HEADER, "").encode(), self.tunnel_token.encode())

    def is_trusted(self, conn: Any) -> bool:
        """Этот же компьютер (адрес и имя сайта — местные) или REVER CRM."""
        if self.via_crm(conn.headers):
            return True
        host = conn.client.host if conn.client else ""
        return _loopback(host) and _loopback(_host_name(conn.headers.get("host", "")))

    def foreign_page(self, conn: Any) -> bool:
        """Запрос отправила страница другого сайта."""
        site = conn.headers.get("sec-fetch-site", "")
        if self.via_crm(conn.headers):
            return site == "cross-site"
        if site in ("cross-site", "same-site"):
            return True
        origin = conn.headers.get("origin")
        return origin is not None and urlsplit(origin).netloc.lower() != conn.headers.get("host", "").lower()

    def _who(self, conn: Any) -> str:
        if self.via_crm(conn.headers):
            return "crm"
        return "local" if self.is_trusted(conn) else (conn.client.host if conn.client else "?")

    # ------------------------------------------------------------------ сессия
    def token(self, pin: str) -> str:
        exp = int(time.time() + SESSION_DAYS * 86400)
        return f"{exp}.{self._sign(pin, exp)}"

    def _sign(self, pin: str, exp: int) -> str:
        return hmac.new(self._key, f"{exp}:{pin}".encode(), hashlib.sha256).hexdigest()

    def valid_token(self, tok: str, pin: str) -> bool:
        exp, _, sig = (tok or "").partition(".")
        if not re.fullmatch(r"[0-9]{1,12}", exp) or int(exp) < time.time():
            return False
        return hmac.compare_digest(sig.encode(), self._sign(pin, int(exp)).encode())

    def set_cookies(self, resp: Any, conn: Any, pin: Optional[str]) -> None:
        crm = self.via_crm(conn.headers)
        path = "/r3d" if crm else "/"
        value, age = (self.token(pin), SESSION_DAYS * 86400) if pin else ("", 0)
        resp.set_cookie(COOKIE, value, max_age=age, path=path, httponly=True, samesite="strict", secure=crm)
        if not crm and self.is_trusted(conn):
            # окно REVER CRM на этом компьютере: фрейм с другого адреса, Strict-cookie там не работает.
            # От чужих страниц защищает foreign_page().
            resp.set_cookie(COOKIE_FRAME, value, max_age=age, path=path, httponly=True, samesite="none", secure=True)

    # ------------------------------------------------------------------ проверка
    def check_pin(self, conn: Any, given: str) -> None:
        """Верный код — тишина, неверный — PinError. Между проверкой паузы и подсчётом нет await."""
        pin, who, trusted = self.get_pin(), self._who(conn), self.is_trusted(conn)
        wait = self.limiter.wait_s(who, trusted)
        if wait > 0:
            raise PinError(f"Слишком много неверных попыток. Попробуйте через {_human(wait)}.", 429, int(wait) + 1)
        if not pin or not hmac.compare_digest(given.encode(), pin.encode()):
            self.limiter.fail(who, trusted)
            wait = self.limiter.wait_s(who, trusted)
            if wait > 0:
                raise PinError(f"Неверный ПИН-код. Следующая попытка через {_human(wait)}.", 429, int(wait) + 1)
            raise PinError("Неверный ПИН-код")
        self.limiter.ok(who)

    def state(self, conn: Any) -> str:
        """ok — вход выполнен; setup — кода нет, можно задать; setup_elsewhere — задать можно только
        на компьютере с программой; locked — нужен код."""
        pin = self.get_pin()
        if not pin:
            return "setup" if self.is_trusted(conn) else "setup_elsewhere"
        if any(self.valid_token(conn.cookies.get(c, ""), pin) for c in (COOKIE, COOKIE_FRAME)):
            return "ok"
        return "locked"

    def allow(self, conn: Any) -> None:
        """Пропустить запрос к API или поднять PinError."""
        if self.foreign_page(conn):
            raise PinError("Запрос с чужого сайта отклонён", 403)
        st = self.state(conn)
        if st in ("ok", "setup"):
            return
        if st == "setup_elsewhere":
            raise PinError("ПИН-код ещё не задан: откройте REVER 3D на компьютере, где стоит программа", 403)
        hdr = conn.headers.get("authorization", "")
        if hdr.lower().startswith("basic "):        # для своих скриптов: логин любой, пароль — ПИН-код
            try:
                given = base64.b64decode(hdr[6:]).decode().partition(":")[2]
            except ValueError:
                given = ""
            self.check_pin(conn, given)
            return
        raise PinError("Введите ПИН-код")


def _human(s: float) -> str:
    return f"{int(s) + 1} с" if s < 60 else f"{int(s / 60 + 0.999)} мин"
