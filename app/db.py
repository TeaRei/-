"""SQLite: пользователи, расклады, оплаты, настройки."""
import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

MSK = timezone(timedelta(hours=3))

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY, name TEXT NOT NULL DEFAULT '', username TEXT NOT NULL DEFAULT '',
  credits INTEGER NOT NULL DEFAULT 0, last_free TEXT NOT NULL DEFAULT '', created TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS readings(
  id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, spread TEXT NOT NULL,
  question TEXT NOT NULL, cards TEXT NOT NULL, text TEXT NOT NULL DEFAULT '',
  source TEXT NOT NULL, created TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS readings_user ON readings(user_id, id);
CREATE TABLE IF NOT EXISTS payments(
  charge_id TEXT PRIMARY KEY, user_id INTEGER NOT NULL, stars INTEGER NOT NULL,
  refunded INTEGER NOT NULL DEFAULT 0, created TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS usage(
  id INTEGER PRIMARY KEY AUTOINCREMENT, reading_id INTEGER NOT NULL, model TEXT NOT NULL,
  tokens_in INTEGER NOT NULL, tokens_out INTEGER NOT NULL, cost_rub REAL, created TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS awards(
  id INTEGER PRIMARY KEY AUTOINCREMENT, task TEXT NOT NULL, user_id INTEGER NOT NULL, key TEXT NOT NULL,
  amount INTEGER NOT NULL, created TEXT NOT NULL, seen INTEGER NOT NULL DEFAULT 0, UNIQUE(task, user_id, key));
CREATE INDEX IF NOT EXISTS awards_user ON awards(user_id, seen);
CREATE TABLE IF NOT EXISTS posts(
  day TEXT NOT NULL, slot TEXT NOT NULL, kind TEXT NOT NULL, cards TEXT NOT NULL,
  status TEXT NOT NULL, created TEXT NOT NULL, UNIQUE(day, slot));
CREATE TABLE IF NOT EXISTS yearly(
  user_id INTEGER PRIMARY KEY, reading_id INTEGER NOT NULL, text TEXT NOT NULL DEFAULT '', created TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""


class NeedPayment(Exception):
    pass


def now() -> datetime:
    return datetime.now(MSK)


class DB:
    def __init__(self, path, default_price: int):
        if str(path) != ":memory:":
            path.parent.mkdir(parents=True, exist_ok=True)
        self.c = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
        self.c.row_factory = sqlite3.Row
        self.c.execute("PRAGMA journal_mode=WAL")
        self.c.executescript(SCHEMA)
        self.c.execute("INSERT OR IGNORE INTO settings VALUES('price', ?)", (str(default_price),))
        # База от прошлых версий бота: добавляем колонки, данные не трогаем
        have = [r["name"] for r in self.all("PRAGMA table_info(users)")]
        for col in ("referrer INTEGER", "ref_kind TEXT NOT NULL DEFAULT ''", "streak INTEGER NOT NULL DEFAULT 0",
                    "last_visit TEXT NOT NULL DEFAULT ''"):
            if col.split()[0] not in have:
                self.c.execute("ALTER TABLE users ADD COLUMN " + col)
        if "kind" not in [r["name"] for r in self.all("PRAGMA table_info(payments)")]:  # за что заплатили
            self.c.execute("ALTER TABLE payments ADD COLUMN kind TEXT NOT NULL DEFAULT 'reading'")
        self.c.execute("INSERT OR IGNORE INTO settings VALUES('year_price', '70'), ('year_on', '1')")
        from .tasks import Tasks  # здесь, потому что tasks сам использует этот модуль
        self.tasks = Tasks(self)
        self.c.execute("CREATE INDEX IF NOT EXISTS users_referrer ON users(referrer)")

    @contextmanager
    def tx(self):
        self.c.execute("BEGIN IMMEDIATE")
        try:
            yield
            self.c.execute("COMMIT")
        except BaseException:
            self.c.execute("ROLLBACK")
            raise

    def one(self, sql, *a):
        r = self.c.execute(sql, a).fetchone()
        return dict(r) if r else None

    def all(self, sql, *a):
        return [dict(r) for r in self.c.execute(sql, a)]

    # --- пользователи
    def touch_user(self, uid: int, name="", username="") -> dict:
        self.c.execute(
            "INSERT INTO users(id,name,username,created) VALUES(?,?,?,?) "
            "ON CONFLICT(id) DO UPDATE SET name=excluded.name, username=excluded.username",
            (uid, name, username, now().isoformat()))
        return self.user(uid)

    def user(self, uid: int):
        return self.one("SELECT * FROM users WHERE id=?", uid)

    def register(self, uid: int, name="", username="", referrer=None, kind="ref") -> dict:
        """Вход через /start. Пригласившего запоминает только у новых и только если он сам есть в боте."""
        with self.tx():
            new = self.user(uid) is None
            self.touch_user(uid, name, username)
            if new and referrer and referrer != uid and self.user(referrer):
                self.c.execute("UPDATE users SET referrer=?, ref_kind=? WHERE id=?", (referrer, kind, uid))
                self.tasks.friend_joined(uid)
            elif new and kind == "channel":
                self.c.execute("UPDATE users SET ref_kind='channel' WHERE id=?", (uid,))
        return self.user(uid)

    @staticmethod
    def free_left(user: dict) -> bool:
        return user["last_free"] != now().date().isoformat()

    # --- расклады
    def create_reading(self, uid: int, spread: str, question: str, cards: list) -> dict:
        """Списывает бесплатный или купленный расклад и сохраняет карты одной транзакцией."""
        today = now().date().isoformat()
        with self.tx():
            if self.c.execute("UPDATE users SET last_free=? WHERE id=? AND last_free<>?",
                              (today, uid, today)).rowcount:
                source = "free"
            elif self.c.execute("UPDATE users SET credits=credits-1 WHERE id=? AND credits>0",
                                (uid,)).rowcount:
                source = "credit"
            else:
                raise NeedPayment
            rid = self.c.execute(
                "INSERT INTO readings(user_id,spread,question,cards,source,created) VALUES(?,?,?,?,?,?)",
                (uid, spread, question, json.dumps(cards), source, now().isoformat())).lastrowid
            self.tasks.friend_read(uid)
        return self.reading(rid, uid)

    @staticmethod
    def _reading(r):
        if r:
            r["cards"] = json.loads(r["cards"])
        return r

    def reading(self, rid: int, uid: int):
        return self._reading(self.one("SELECT * FROM readings WHERE id=? AND user_id=?", rid, uid))

    def reading_any(self, rid: int):
        return self._reading(self.one("SELECT * FROM readings WHERE id=?", rid))

    def add_usage(self, rid: int, model: str, u: dict):
        self.c.execute("INSERT INTO usage(reading_id,model,tokens_in,tokens_out,cost_rub,created) VALUES(?,?,?,?,?,?)",
                       (rid, model, u["in"], u["out"], u["cost"], now().isoformat()))

    def save_text(self, rid: int, text: str):
        self.c.execute("UPDATE readings SET text=? WHERE id=?", (text, rid))

    def history(self, uid: int, before: int = 0, limit: int = 20):
        return [self._reading(r) for r in self.all(
            "SELECT * FROM readings WHERE user_id=? AND (?=0 OR id<?) ORDER BY id DESC LIMIT ?",
            uid, before, before, limit)]

    # --- новогодний подарок: расклад на год
    def open_year(self, uid: int, cards: list) -> dict:
        """Один расклад на человека. Все 12 карт сохраняются сразу, бесплатный расклад дня не тратится."""
        with self.tx():
            if not self.year(uid):
                t = now().isoformat()
                rid = self.c.execute(
                    "INSERT INTO readings(user_id,spread,question,cards,source,created) VALUES(?,'year','',?,'gift',?)",
                    (uid, json.dumps(cards), t)).lastrowid
                self.c.execute("INSERT INTO yearly(user_id,reading_id,created) VALUES(?,?,?)", (uid, rid, t))
        return self.reading(self.year(uid)["reading_id"], uid)

    def year(self, uid: int):
        """text: толкование февраля-декабря. Толкование января лежит в самом раскладе."""
        return self.one("SELECT * FROM yearly WHERE user_id=?", uid)

    def year_paid(self, uid: int) -> bool:
        return bool(self.one("SELECT 1 x FROM payments WHERE user_id=? AND kind='year' AND refunded=0 LIMIT 1", uid))

    def save_year_text(self, uid: int, text: str):
        self.c.execute("UPDATE yearly SET text=? WHERE user_id=?", (text, uid))

    def year_conf(self) -> dict:
        s = {r["key"]: r["value"] for r in self.all("SELECT * FROM settings WHERE key IN ('year_price','year_on')")}
        return {"price": int(s["year_price"]), "on": s["year_on"] == "1"}

    def set_year_conf(self, price: int, on: bool):
        with self.tx():
            for k, v in (("year_price", price), ("year_on", int(on))):
                self.c.execute("UPDATE settings SET value=? WHERE key=?", (str(v), k))

    def year_stats(self) -> dict:
        return self.one("""SELECT (SELECT COUNT(*) FROM yearly) opened, COUNT(DISTINCT user_id) paid,
          COALESCE(SUM(stars),0) stars FROM payments WHERE kind='year' AND refunded=0""")

    # --- оплаты
    def add_payment(self, charge_id: str, uid: int, stars: int, kind: str = "reading") -> bool:
        """Повторное уведомление о той же оплате расклад второй раз не начислит."""
        with self.tx():
            new = self.c.execute("INSERT OR IGNORE INTO payments(charge_id,user_id,stars,created,kind) VALUES(?,?,?,?,?)",
                                 (charge_id, uid, stars, now().isoformat(), kind)).rowcount
            if new:
                self.c.execute("INSERT OR IGNORE INTO users(id,created) VALUES(?,?)", (uid, now().isoformat()))
                if kind == "reading":  # годовой расклад открывает сама запись об оплате
                    self.c.execute("UPDATE users SET credits=credits+1 WHERE id=?", (uid,))
        return bool(new)

    def payment(self, charge_id: str):
        return self.one("SELECT * FROM payments WHERE charge_id=?", charge_id)

    def mark_refunded(self, charge_id: str):
        with self.tx():
            if self.c.execute("UPDATE payments SET refunded=1 WHERE charge_id=? AND refunded=0",
                              (charge_id,)).rowcount:
                self.c.execute("UPDATE users SET credits=MAX(credits-1,0) WHERE id="
                               "(SELECT user_id FROM payments WHERE charge_id=? AND kind='reading')", (charge_id,))

    # --- админка
    @property
    def price(self) -> int:
        return int(self.one("SELECT value FROM settings WHERE key='price'")["value"])

    def set_price(self, v: int):
        self.c.execute("UPDATE settings SET value=? WHERE key='price'", (str(v),))

    @property
    def token_prices(self) -> dict:
        s = {r["key"]: float(r["value"]) for r in self.all("SELECT * FROM settings WHERE key LIKE 'token_%'")}
        return {"input": s.get("token_in", 0), "output": s.get("token_out", 0)}

    def set_token_prices(self, inp: float, out: float):
        with self.tx():
            for k, v in (("token_in", inp), ("token_out", out)):
                self.c.execute("INSERT OR REPLACE INTO settings VALUES(?,?)", (k, str(v)))

    def money(self) -> dict:
        """Доход в звёздах и расход на нейросеть в рублях за одни и те же периоды."""
        p, today = self.token_prices, now().date()
        out = {}
        for name, since in (("today", today.isoformat()), ("month", (today - timedelta(days=29)).isoformat()), ("all", "")):
            # Точная стоимость от ProxyAPI, а если её в ответе не было, то токены по ценам из админки
            c = self.one("""SELECT COALESCE(SUM(COALESCE(cost_rub, (tokens_in*? + tokens_out*?)/1e6)),0) rub,
              COALESCE(SUM(tokens_in),0) tokens_in, COALESCE(SUM(tokens_out),0) tokens_out,
              COUNT(DISTINCT NULLIF(reading_id,0)) readings, COALESCE(SUM(cost_rub IS NULL),0) estimated
              FROM usage WHERE created>=?""", p["input"], p["output"], since)
            # reading_id 0: посты в канал. В среднюю цену толкования они не входят
            c["posts_rub"] = self.one("""SELECT COALESCE(SUM(COALESCE(cost_rub, (tokens_in*? + tokens_out*?)/1e6)),0) r
              FROM usage WHERE reading_id=0 AND created>=?""", p["input"], p["output"], since)["r"]
            c["stars"] = self.one("SELECT COALESCE(SUM(stars),0) s FROM payments WHERE refunded=0 AND created>=?",
                                  since)["s"]
            out[name] = c
        return out

    def grant(self, uid: int, n: int) -> bool:
        return bool(self.c.execute("UPDATE users SET credits=credits+? WHERE id=?", (n, uid)).rowcount)

    def stats(self) -> dict:
        t = now().date().isoformat() + "%"
        return self.one("""SELECT
          (SELECT COUNT(*) FROM users) users, (SELECT COUNT(*) FROM users WHERE created LIKE ?) users_today,
          (SELECT COUNT(*) FROM readings) readings, (SELECT COUNT(*) FROM readings WHERE created LIKE ?) readings_today,
          (SELECT COUNT(*) FROM payments WHERE refunded=0) payments,
          (SELECT COALESCE(SUM(stars),0) FROM payments WHERE refunded=0) stars,
          (SELECT COALESCE(SUM(stars),0) FROM payments WHERE refunded=0 AND created LIKE ?) stars_today""", t, t, t)

    def users(self, q: str = "", offset: int = 0, limit: int = 30):
        q = q.strip().lstrip("@")
        return self.all("""SELECT u.id,u.name,u.username,u.credits,
          (SELECT COUNT(*) FROM readings r WHERE r.user_id=u.id) readings,
          (SELECT COALESCE(SUM(stars),0) FROM payments p WHERE p.user_id=u.id AND refunded=0) stars,
          (SELECT COUNT(*) FROM users f WHERE f.referrer=u.id) invited
          FROM users u WHERE ?='' OR CAST(u.id AS TEXT)=? OR instr(lower(u.username),lower(?)) OR instr(u.name,?)
          ORDER BY u.created DESC LIMIT ? OFFSET ?""", q, q, q, q, limit, offset)
