"""Задания за бесплатные расклады. Все начисления проходят через _award внутри одной транзакции.

Один друг засчитывается в одно задание: пришёл по ссылке-приглашению (ref_) или из поделённого расклада (share_).
"""
import re
from datetime import timedelta

from . import db as dbm  # берём время оттуда же, откуда база

# limit: для друзей это максимум наград в месяц, для серии число дней подряд
DEFAULTS = {
    "invite": {"on": 1, "reward": 1, "limit": 10},
    "subscribe": {"on": 1, "reward": 1, "limit": 1},
    "streak": {"on": 1, "reward": 1, "limit": 7},
    "share": {"on": 1, "reward": 1, "limit": 3},
}


def clean_channel(raw: str) -> str:
    """@name, name или ссылка t.me/name → @name. Пустая строка выключает задание. ValueError, если это не канал."""
    name = re.sub(r"^(https?://)?(t\.me|telegram\.me)/", "", raw.strip()).lstrip("@").rstrip("/")
    if name and not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{3,31}", name):
        raise ValueError(raw)
    return "@" + name if name else ""


class Tasks:
    def __init__(self, db):
        self.db = db

    # ---------- настройки
    def config(self) -> dict:
        saved = {r["key"]: r["value"] for r in self.db.all("SELECT * FROM settings WHERE key LIKE 'task.%'")}
        out = {t: {k: int(saved.get(f"task.{t}.{k}", v)) for k, v in d.items()} for t, d in DEFAULTS.items()}
        out["channel"] = saved.get("task.channel", "")
        return out

    def save(self, conf: dict, channel: str):
        with self.db.tx():
            for t in DEFAULTS:
                for k in ("on", "reward", "limit"):
                    self._set(f"task.{t}.{k}", int(conf[t][k]))
            self._set("task.channel", channel)

    def _set(self, key, value):
        self.db.c.execute("INSERT OR REPLACE INTO settings VALUES(?,?)", (key, str(value)))

    def _on(self, conf: dict, task: str) -> bool:
        return bool(conf[task]["on"]) and (task != "subscribe" or bool(conf["channel"]))

    # ---------- начисление
    def month_count(self, uid: int, task: str) -> int:
        return self.db.one("SELECT COUNT(*) n FROM awards WHERE user_id=? AND task=? AND amount>0 AND created LIKE ?",
                           uid, task, dbm.now().strftime("%Y-%m") + "%")["n"]

    def _award(self, task: str, uid: int, key: str) -> int:
        """Вызывать только внутри tx(). Повтор с тем же key ничего не даёт: за этим следит UNIQUE в базе."""
        conf = self.config()
        if not self._on(conf, task):
            return 0
        amount = conf[task]["reward"]
        if task in ("invite", "share") and self.month_count(uid, task) >= conf[task]["limit"]:
            amount = 0  # выполнено сверх лимита: в статистике видно, расклад не даём
        new = self.db.c.execute("INSERT OR IGNORE INTO awards(task,user_id,key,amount,created) VALUES(?,?,?,?,?)",
                                (task, uid, key, amount, dbm.now().isoformat())).rowcount
        if not new or not amount:
            return 0
        self.db.c.execute("UPDATE users SET credits=credits+? WHERE id=?", (amount, uid))
        return amount

    # ---------- события
    def friend_joined(self, uid: int):
        """Новый пользователь пришёл из поделённого расклада. Внутри транзакции регистрации."""
        u = self.db.user(uid)
        if u["referrer"] and u["ref_kind"] == "share":
            self._award("share", u["referrer"], str(uid))

    def friend_read(self, uid: int):
        """Приглашённый сделал расклад. Внутри транзакции расклада."""
        u = self.db.user(uid)
        if u["referrer"] and u["ref_kind"] != "share":
            self._award("invite", u["referrer"], str(uid))

    def visit(self, uid: int):
        """Пользователь открыл мини-апп. День считается по Москве, один раз."""
        today = dbm.now().date()
        with self.db.tx():
            u = self.db.user(uid)
            if u["last_visit"] == today.isoformat():
                return
            days = self.config()["streak"]["limit"]
            going = u["last_visit"] == (today - timedelta(days=1)).isoformat() and u["streak"] < days
            streak = u["streak"] + 1 if going else 1
            self.db.c.execute("UPDATE users SET last_visit=?, streak=? WHERE id=?", (today.isoformat(), streak, uid))
            if streak >= days:
                self._award("streak", uid, today.isoformat())

    def subscribed(self, uid: int) -> int:
        """Подписка уже проверена в Telegram."""
        with self.db.tx():
            return self._award("subscribe", uid, "once")

    # ---------- показ
    def has_subscribed(self, uid: int) -> bool:
        return bool(self.db.one("SELECT 1 x FROM awards WHERE task='subscribe' AND user_id=?", uid))

    def list(self, uid: int) -> list:
        conf, u, out = self.config(), self.db.user(uid), []
        for t in ("invite", "subscribe", "streak", "share"):
            if not self._on(conf, t):
                continue
            goal = conf[t]["limit"]
            if t == "subscribe":
                goal, now = 1, int(self.has_subscribed(uid))
            elif t == "streak":
                yesterday = (dbm.now().date() - timedelta(days=1)).isoformat()
                now = min(u["streak"], goal) if u["last_visit"] >= yesterday else 0
            else:
                now = min(self.month_count(uid, t), goal)
            out.append({"id": t, "reward": conf[t]["reward"], "progress": now, "goal": goal, "done": now >= goal,
                        **({"channel": conf["channel"]} if t == "subscribe" else {})})
        return out

    def take_news(self, uid: int) -> list:
        """Награды, о которых пользователь ещё не видел уведомления."""
        with self.db.tx():
            rows = self.db.all("SELECT task, SUM(amount) amount, COUNT(*) count FROM awards "
                               "WHERE user_id=? AND seen=0 AND amount>0 GROUP BY task", uid)
            self.db.c.execute("UPDATE awards SET seen=1 WHERE user_id=? AND seen=0", (uid,))
        return rows

    def stats(self) -> dict:
        out = {t: {"done": 0, "given": 0} for t in DEFAULTS}
        for r in self.db.all("SELECT task, COUNT(*) done, SUM(amount) given FROM awards GROUP BY task"):
            out[r["task"]] = {"done": r["done"], "given": r["given"]}
        return out
