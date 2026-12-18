"""Производство из гипса: силиконовые формы и их ресурс, изделия и их себестоимость, расчёт партии.

Данные — в той же базе SQLite, что и остальное (таблицы molds, cast_products, cast_log), поля — в JSON,
как в REVER CRM: новые поля не требуют переделки базы. Связь с REVER — поле rever_product_id у изделия.

Слова:
- форма (mold) — силиконовая форма; за одну заливку даёт cavities изделий; выдерживает life заливок;
- изделие (product) — что получается из формы: сколько в нём гипса, краски, минут работы, упаковки;
- партия — «N штук к такому-то дню»: сколько дней, гипса, силикона, хватит ли ресурса форм.
"""
from __future__ import annotations

import json
import math
import time
from typing import Any, Optional

SCHEMA = """
CREATE TABLE IF NOT EXISTS cast_products (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    data TEXT NOT NULL,
    created_at REAL
);
CREATE TABLE IF NOT EXISTS molds (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    data TEXT NOT NULL,
    created_at REAL
);
CREATE TABLE IF NOT EXISTS cast_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    mold_id INTEGER NOT NULL,
    at REAL,
    casts INTEGER,
    defects INTEGER DEFAULT 0,
    note TEXT DEFAULT ''
);
"""

PRODUCT_DEFAULTS: dict[str, Any] = {
    "name": "", "rever_product_id": "",
    "plaster_g": 0.0,            # гипса на одно изделие, г (сухого порошка)
    "plaster_material_id": None,
    "paint_g": 0.0,              # лак/краска/поталь на изделие, г
    "paint_material_id": None,
    "labor_min": 0.0,            # минут работы на изделие (заливка, зачистка, покраска)
    "packaging": 0.0,            # упаковка на изделие, деньги
    "extra": 0.0,                # прочее на изделие, деньги
    "defect_pct": 5.0,           # брак, %
    "markup_pct": 100.0,         # наценка, %
    "casts_per_day": 3,          # заливок одной формы в день (гипс схватывается, форму надо освободить)
    "library_id": "", "notes": "",
}
MOLD_DEFAULTS: dict[str, Any] = {
    "name": "", "product_id": None,
    "cavities": 1,               # изделий за одну заливку
    "life": 50,                  # сколько заливок выдерживает форма
    "casts": 0,                  # сколько уже сделано
    "silicone_g": 0.0,           # силикона ушло на форму, г
    "silicone_material_id": None,
    "extra_cost": 0.0,           # прочие затраты на форму (печать опалубки, мастер-модель), деньги
    "made_at": None, "status": "active",          # active / retired
    "library_id": "", "notes": "",
}
WEAR_SOON = 0.8                  # с 80 % ресурса — «скоро менять»


def _num(v: Any, default: float = 0.0) -> float:
    try:
        return float(v) if v not in (None, "") else default
    except (TypeError, ValueError):
        return default


CASTING_MATERIALS = (
    {"name": "Гипс", "type": "гипс", "color": "#f3f2ec", "density": 2.6},
    {"name": "Силикон для форм", "type": "силикон", "color": "#5bbfbd", "density": 1.1},
    {"name": "Лак / краска", "type": "лак", "color": "#d9b45a", "density": 1.0},
)


class ProductionStore:
    """Доступ к таблицам производства поверх Database (тот же замок и соединение)."""

    def __init__(self, db: Any):
        self.db = db
        with db._lock:
            db.conn.executescript(SCHEMA)
            db.conn.commit()
        # склад литья: гипс, силикон, лак — с нулевой ценой и остатком, их вписывает владелец
        if not any(m.get("technology") == "casting" for m in db.list_materials()):
            for m in CASTING_MATERIALS:
                db.save_material({**m, "technology": "casting", "price": 0, "diameter": 0, "remaining_g": 0, "notes": ""})

    # -------------------------------------------------- общее для JSON-таблиц
    def _list(self, table: str, defaults: dict[str, Any]) -> list[dict[str, Any]]:
        out = []
        for r in self.db._all(f"SELECT * FROM {table} ORDER BY id"):
            d = {**defaults, **json.loads(r["data"] or "{}")}
            d["id"], d["created_at"] = r["id"], r["created_at"]
            out.append(d)
        return out

    def _get(self, table: str, defaults: dict[str, Any], oid: int) -> Optional[dict[str, Any]]:
        r = self.db._one(f"SELECT * FROM {table} WHERE id=?", (oid,))
        if not r:
            return None
        d = {**defaults, **json.loads(r["data"] or "{}")}
        d["id"], d["created_at"] = r["id"], r["created_at"]
        return d

    def _save(self, table: str, defaults: dict[str, Any], body: dict[str, Any]) -> dict[str, Any]:
        oid = body.get("id")
        old = self._get(table, defaults, int(oid)) if oid else None
        data = {**defaults, **(old or {}), **{k: v for k, v in body.items() if k in defaults}}
        for k, v in defaults.items():                 # числа — числами, даже если пришли строкой из формы
            if isinstance(v, (int, float)) and not isinstance(v, bool) and k in data:
                data[k] = type(v)(_num(data[k], v)) if not isinstance(v, int) else int(round(_num(data[k], v)))
        for k in ("product_id", "plaster_material_id", "paint_material_id", "silicone_material_id"):
            if k in data:                             # ссылки — целыми числами или пусто
                v = data[k]
                data[k] = int(_num(v)) if v not in (None, "", 0, "0") and _num(v, -1) >= 0 else None
        blob = json.dumps({k: data[k] for k in defaults}, ensure_ascii=False)
        if old:
            self.db._exec(f"UPDATE {table} SET data=? WHERE id=?", (blob, old["id"]))
            return self._get(table, defaults, old["id"]) or {}
        cur = self.db._exec(f"INSERT INTO {table}(data, created_at) VALUES(?, ?)", (blob, time.time()))
        return self._get(table, defaults, int(cur.lastrowid)) or {}

    # -------------------------------------------------- изделия
    def products(self) -> list[dict[str, Any]]:
        return self._list("cast_products", PRODUCT_DEFAULTS)

    def product(self, pid: int) -> Optional[dict[str, Any]]:
        return self._get("cast_products", PRODUCT_DEFAULTS, pid)

    def save_product(self, body: dict[str, Any]) -> dict[str, Any]:
        old = self.product(int(body["id"])) if body.get("id") else None
        if not str(body.get("name", (old or {}).get("name", "")) or "").strip():
            raise ValueError("Укажите название изделия")
        return self._save("cast_products", PRODUCT_DEFAULTS, body)

    def delete_product(self, pid: int) -> None:
        self.db._exec("DELETE FROM cast_products WHERE id=?", (pid,))
        for m in self.molds():                        # формы остаются, просто без изделия
            if m.get("product_id") == pid:
                self._save("molds", MOLD_DEFAULTS, {"id": m["id"], "product_id": None})

    # -------------------------------------------------- формы
    def molds(self) -> list[dict[str, Any]]:
        return self._list("molds", MOLD_DEFAULTS)

    def mold(self, mid: int) -> Optional[dict[str, Any]]:
        return self._get("molds", MOLD_DEFAULTS, mid)

    def save_mold(self, body: dict[str, Any], take_silicone: bool = False) -> dict[str, Any]:
        new = not body.get("id")
        if new and not str(body.get("name") or "").strip():
            raise ValueError("Укажите название формы")
        if new and not body.get("made_at"):
            body = {**body, "made_at": time.time()}
        m = self._save("molds", MOLD_DEFAULTS, body)
        if new and take_silicone and m.get("silicone_material_id") and m.get("silicone_g"):
            self.db.consume_material(int(m["silicone_material_id"]), float(m["silicone_g"]))
        return m

    def delete_mold(self, mid: int) -> None:
        self.db._exec("DELETE FROM molds WHERE id=?", (mid,))
        self.db._exec("DELETE FROM cast_log WHERE mold_id=?", (mid,))

    def add_casts(self, mid: int, casts: int, defects: int = 0, note: str = "") -> dict[str, Any]:
        """Записать заливки: счётчик формы растёт, гипс списывается со склада (если у изделия задан гипс)."""
        m = self.mold(mid)
        if not m:
            raise KeyError(mid)
        casts = int(casts)
        if casts == 0:
            return m
        self.db._exec("INSERT INTO cast_log(mold_id, at, casts, defects, note) VALUES(?, ?, ?, ?, ?)",
                      (mid, time.time(), casts, max(0, int(defects or 0)), note or ""))
        m = self._save("molds", MOLD_DEFAULTS, {"id": mid, "casts": max(0, int(m["casts"]) + casts)})
        p = self.product(int(m["product_id"])) if m.get("product_id") else None
        if p and p.get("plaster_material_id") and p.get("plaster_g") and casts > 0:
            self.db.consume_material(int(p["plaster_material_id"]), casts * int(m["cavities"] or 1) * float(p["plaster_g"]))
        return m

    def cast_log(self, mid: Optional[int] = None, limit: int = 200) -> list[dict[str, Any]]:
        if mid:
            return self.db._all("SELECT * FROM cast_log WHERE mold_id=? ORDER BY at DESC LIMIT ?", (mid, limit))
        return self.db._all("SELECT * FROM cast_log ORDER BY at DESC LIMIT ?", (limit,))


# ------------------------------------------------------------------ расчёты (без базы — легко проверить)
def _price_per_g(materials: dict[int, dict[str, Any]], mid: Any) -> float:
    m = materials.get(int(mid)) if mid not in (None, "") else None
    return _num(m.get("price")) / 1000.0 if m else 0.0


def mold_cost(m: dict[str, Any], materials: dict[int, dict[str, Any]]) -> float:
    return _num(m.get("silicone_g")) * _price_per_g(materials, m.get("silicone_material_id")) + _num(m.get("extra_cost"))


def mold_state(m: dict[str, Any]) -> dict[str, Any]:
    life, casts = max(1, int(_num(m.get("life"), 50))), int(_num(m.get("casts")))
    wear = casts / life
    status = "retired" if m.get("status") == "retired" else ("worn" if wear >= 1 else "soon" if wear >= WEAR_SOON else "ok")
    return {"wear": round(wear, 3), "left": max(0, life - casts), "state": status}


def product_cost(p: dict[str, Any], molds: list[dict[str, Any]], materials: dict[int, dict[str, Any]],
                 labor_per_hour: float) -> dict[str, Any]:
    """Себестоимость одного изделия по статьям и цена с наценкой."""
    own = [m for m in molds if m.get("product_id") == p["id"] and m.get("status") != "retired"]
    wear = [mold_cost(m, materials) / (max(1, int(_num(m.get("life"), 50))) * max(1, int(_num(m.get("cavities"), 1))))
            for m in own]
    parts = {
        "plaster": _num(p.get("plaster_g")) * _price_per_g(materials, p.get("plaster_material_id")),
        "mold": sum(wear) / len(wear) if wear else 0.0,
        "paint": _num(p.get("paint_g")) * _price_per_g(materials, p.get("paint_material_id")),
        "labor": _num(p.get("labor_min")) * labor_per_hour / 60.0,
        "packaging": _num(p.get("packaging")),
        "extra": _num(p.get("extra")),
    }
    base = sum(parts.values())
    defect = base * _num(p.get("defect_pct")) / 100.0
    cost = base + defect
    price = cost * (1 + _num(p.get("markup_pct")) / 100.0)
    return {"parts": {k: round(v, 2) for k, v in parts.items()}, "defect": round(defect, 2), "cost": round(cost, 2),
            "price": round(price, 0), "molds": len(own),
            "missing": [w for w, ok in (("цена гипса", not parts["plaster"] and _num(p.get("plaster_g"))),
                                        ("цена силикона", own and not any(mold_cost(m, materials) for m in own)),
                                        ("ставка работы", _num(p.get("labor_min")) and not labor_per_hour)) if ok]}


def plan_batch(p: dict[str, Any], qty: int, days: Optional[int], molds: list[dict[str, Any]],
               materials: dict[int, dict[str, Any]], labor_per_hour: float) -> dict[str, Any]:
    """Партия из qty годных изделий: сколько заливок и дней, хватит ли форм и материалов.
    days — к какому сроку (рабочих дней); None — без срока, считаем на имеющихся формах."""
    qty = max(1, int(qty))
    defect = min(90.0, max(0.0, _num(p.get("defect_pct")))) / 100.0
    per_day_mold = max(1, int(_num(p.get("casts_per_day"), 3)))
    active = [m for m in molds if m.get("product_id") == p["id"] and m.get("status") != "retired"
              and mold_state(m)["left"] > 0]
    cav = (sum(max(1, int(_num(m.get("cavities"), 1))) for m in active) / len(active)) if active else 1.0
    pieces = math.ceil(qty / (1 - defect))                     # с запасом на брак
    casts = math.ceil(pieces / cav)
    res: dict[str, Any] = {"qty": qty, "pieces": pieces, "casts": casts, "molds_active": len(active),
                           "casts_per_day_mold": per_day_mold, "warnings": []}
    # сколько форм нужно, чтобы успеть к сроку, и сколько дней выйдет на имеющихся
    daily = sum(max(1, int(_num(m.get("cavities"), 1))) for m in active) * per_day_mold
    res["days_with_current"] = math.ceil(pieces / daily) if daily else None
    if days:
        need_daily = math.ceil(pieces / max(1, int(days)))
        need_molds = math.ceil(need_daily / (cav * per_day_mold))
        res["days"] = int(days)
        res["molds_needed_for_deadline"] = need_molds
        res["molds_to_add_for_deadline"] = max(0, need_molds - len(active))
        if need_molds > len(active):
            res["warnings"].append(f"К сроку не успеть на {len(active)} формах: нужно {need_molds} "
                                   f"(+{need_molds - len(active)}) или {res['days_with_current'] or '∞'} дн. на нынешних")
    # ресурс форм: заливки раскладываются поровну; не хватит — сколько новых форм сделать
    left_total = sum(mold_state(m)["left"] for m in active)
    short = max(0, casts - left_total)
    life_new = int(_num((active[0] if active else {}).get("life"), 50)) or 50
    new_molds = math.ceil(short / life_new) if short else 0
    if res.get("molds_to_add_for_deadline"):
        new_molds = max(new_molds, res["molds_to_add_for_deadline"])
    res["mold_casts_left"] = left_total
    res["new_molds"] = new_molds
    if short:
        res["warnings"].append(f"Ресурса форм хватит на {left_total} заливок из {casts}: сделайте ещё {new_molds} "
                               f"{'форму' if new_molds == 1 else 'формы' if new_molds < 5 else 'форм'}")
    # материалы: сколько нужно и сколько есть
    sil_g = _num((active[0] if active else molds[0] if molds else {}).get("silicone_g")) * new_molds
    sil_mid = (active[0] if active else {}).get("silicone_material_id")
    need = [("Гипс", p.get("plaster_material_id"), pieces * _num(p.get("plaster_g"))),
            ("Лак/краска", p.get("paint_material_id"), qty * _num(p.get("paint_g"))),
            ("Силикон на новые формы", sil_mid, sil_g)]
    mats = []
    for label, mid, g in need:
        if g <= 0:
            continue
        m = materials.get(int(mid)) if mid not in (None, "") else None
        have = _num(m.get("remaining_g")) if m else None
        row = {"what": label, "material": m.get("name") if m else "", "need_g": round(g), "have_g": have,
               "buy_g": round(max(0.0, g - have)) if have is not None else round(g),
               "cost": round(g * _price_per_g(materials, mid), 2)}
        mats.append(row)
        if have is not None and have < g:
            res["warnings"].append(f"{label}: нужно {g / 1000:.1f} кг, на складе {have / 1000:.1f} кг — докупить "
                                   f"{(g - have) / 1000:.1f} кг")
    res["materials"] = mats
    c = product_cost(p, molds, materials, labor_per_hour)
    res["cost_total"] = round(c["cost"] * qty, 0)
    res["price_total"] = round(c["price"] * qty, 0)
    res["unit"] = c
    return res
