import sqlite3
import os
from contextlib import contextmanager
from datetime import datetime, date, timedelta
from typing import Optional, List

DB_PATH = os.getenv("DB_PATH", "laptop_radar.db")

@contextmanager
def get_conn():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

def init_db():
    with get_conn() as conn:
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS laptops (
            id            INTEGER PRIMARY KEY AUTOINCREMENT,
            name          TEXT NOT NULL,
            brand         TEXT NOT NULL,
            processor     TEXT,
            processor_gen TEXT,
            ram           INTEGER,
            storage       INTEGER,
            storage_type  TEXT DEFAULT 'SSD',
            url_smartprix TEXT,
            url_flipkart  TEXT,
            image_url     TEXT,
            config_key    TEXT UNIQUE,
            created_at    TEXT DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS prices (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            laptop_id  INTEGER NOT NULL REFERENCES laptops(id),
            source     TEXT NOT NULL,
            price      INTEGER NOT NULL,
            url        TEXT,
            in_stock   INTEGER DEFAULT 1,
            scraped_at TEXT DEFAULT (datetime('now')),
            UNIQUE(laptop_id, source)
        );

        CREATE TABLE IF NOT EXISTS price_history (
            id        INTEGER PRIMARY KEY AUTOINCREMENT,
            laptop_id INTEGER NOT NULL REFERENCES laptops(id),
            source    TEXT NOT NULL,
            price     INTEGER NOT NULL,
            date      TEXT NOT NULL,
            UNIQUE(laptop_id, source, date)
        );

        CREATE TABLE IF NOT EXISTS alerts (
            id             INTEGER PRIMARY KEY AUTOINCREMENT,
            email          TEXT NOT NULL,
            brand          TEXT,
            processor      TEXT,
            ram            INTEGER,
            storage        INTEGER,
            max_price      INTEGER NOT NULL,
            label          TEXT,
            active         INTEGER DEFAULT 1,
            last_triggered TEXT,
            created_at     TEXT DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS portfolio (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            config_key TEXT UNIQUE NOT NULL,
            brand      TEXT,
            label      TEXT NOT NULL,
            cost_price INTEGER,
            quantity   INTEGER DEFAULT 0,
            notes      TEXT,
            updated_at TEXT DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS scrape_log (
            id             INTEGER PRIMARY KEY AUTOINCREMENT,
            status         TEXT DEFAULT 'running',
            laptops_found  INTEGER DEFAULT 0,
            prices_updated INTEGER DEFAULT 0,
            errors         TEXT,
            started_at     TEXT DEFAULT (datetime('now')),
            finished_at    TEXT
        );

        CREATE INDEX IF NOT EXISTS idx_laptops_brand     ON laptops(brand);
        CREATE INDEX IF NOT EXISTS idx_prices_laptop     ON prices(laptop_id);
        CREATE INDEX IF NOT EXISTS idx_ph_laptop_date    ON price_history(laptop_id, date);
        """)

# ─── LAPTOPS ─────────────────────────────────────────────────────────────────

def upsert_laptop(data: dict) -> int:
    with get_conn() as conn:
        row = conn.execute("SELECT id FROM laptops WHERE config_key=?", (data["config_key"],)).fetchone()
        if row:
            lid = row["id"]
            conn.execute("""UPDATE laptops SET name=?,brand=?,processor=?,processor_gen=?,
                ram=?,storage=?,url_smartprix=?,url_flipkart=?,image_url=? WHERE id=?""",
                (data.get("name"), data.get("brand"), data.get("processor"),
                 data.get("processor_gen"), data.get("ram"), data.get("storage"),
                 data.get("url_smartprix"), data.get("url_flipkart"),
                 data.get("image_url"), lid))
            return lid
        else:
            cur = conn.execute("""INSERT OR IGNORE INTO laptops
                (name,brand,processor,processor_gen,ram,storage,url_smartprix,url_flipkart,image_url,config_key)
                VALUES(?,?,?,?,?,?,?,?,?,?)""",
                (data.get("name"), data.get("brand"), data.get("processor"),
                 data.get("processor_gen"), data.get("ram"), data.get("storage"),
                 data.get("url_smartprix"), data.get("url_flipkart"),
                 data.get("image_url"), data.get("config_key")))
            return cur.lastrowid

def get_laptops(brand=None, processor=None, ram=None, storage=None,
                min_price=None, max_price=None, search=None, limit=200):
    with get_conn() as conn:
        q = """
            SELECT l.*,
                MIN(p.price) as best_price,
                GROUP_CONCAT(DISTINCT p.source) as sources,
                (SELECT MIN(ph.price) FROM price_history ph
                 WHERE ph.laptop_id=l.id AND ph.date >= date('now','-365 days')) as min_1yr,
                (SELECT MAX(ph.price) FROM price_history ph
                 WHERE ph.laptop_id=l.id AND ph.date >= date('now','-365 days')) as max_1yr,
                (SELECT CAST(AVG(ph.price) AS INTEGER) FROM price_history ph
                 WHERE ph.laptop_id=l.id AND ph.date >= date('now','-365 days')) as avg_1yr,
                CASE
                  WHEN (SELECT AVG(ph.price) FROM price_history ph WHERE ph.laptop_id=l.id AND ph.date >= date('now','-7 days'))
                     < (SELECT AVG(ph.price) FROM price_history ph WHERE ph.laptop_id=l.id AND ph.date BETWEEN date('now','-30 days') AND date('now','-7 days')) * 0.97
                  THEN 'falling'
                  WHEN (SELECT AVG(ph.price) FROM price_history ph WHERE ph.laptop_id=l.id AND ph.date >= date('now','-7 days'))
                     > (SELECT AVG(ph.price) FROM price_history ph WHERE ph.laptop_id=l.id AND ph.date BETWEEN date('now','-30 days') AND date('now','-7 days')) * 1.03
                  THEN 'rising'
                  ELSE 'stable'
                END as trend
            FROM laptops l
            LEFT JOIN prices p ON l.id=p.laptop_id AND p.in_stock=1
            WHERE 1=1
        """
        params = []
        if brand:
            q += f" AND l.brand IN ({','.join('?'*len(brand))})"
            params.extend(brand)
        if processor:
            q += f" AND l.processor IN ({','.join('?'*len(processor))})"
            params.extend(processor)
        if ram:
            q += f" AND l.ram IN ({','.join('?'*len(ram))})"
            params.extend(ram)
        if storage:
            q += f" AND l.storage IN ({','.join('?'*len(storage))})"
            params.extend(storage)
        if search:
            q += " AND l.name LIKE ?"
            params.append(f"%{search}%")
        q += " GROUP BY l.id"
        having = []
        if min_price: having.append("best_price >= ?"); params.append(min_price)
        if max_price: having.append("best_price <= ?"); params.append(max_price)
        if having: q += " HAVING " + " AND ".join(having)
        q += f" ORDER BY best_price ASC LIMIT {limit}"
        rows = conn.execute(q, params).fetchall()
        return [dict(r) for r in rows]

def get_laptop_by_id(laptop_id: int) -> dict:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM laptops WHERE id=?", (laptop_id,)).fetchone()
        return dict(row) if row else {}

# ─── PRICES ──────────────────────────────────────────────────────────────────

def upsert_price(laptop_id: int, source: str, price: int, url: str = ""):
    with get_conn() as conn:
        conn.execute("""INSERT INTO prices(laptop_id,source,price,url,in_stock,scraped_at)
            VALUES(?,?,?,?,1,datetime('now'))
            ON CONFLICT(laptop_id,source) DO UPDATE SET
            price=excluded.price, url=excluded.url, scraped_at=excluded.scraped_at""",
            (laptop_id, source, price, url))

def get_prices_for_laptop(laptop_id: int) -> List[dict]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM prices WHERE laptop_id=? AND in_stock=1 ORDER BY price",
            (laptop_id,)).fetchall()
        return [dict(r) for r in rows]

# ─── PRICE HISTORY ───────────────────────────────────────────────────────────

def insert_price_history(laptop_id: int, source: str, price: int, date_str: str):
    with get_conn() as conn:
        conn.execute("""INSERT OR IGNORE INTO price_history(laptop_id,source,price,date)
            VALUES(?,?,?,?)""", (laptop_id, source, price, date_str))

def get_price_history(laptop_id: int, days: int = 365) -> List[dict]:
    with get_conn() as conn:
        since = (date.today() - timedelta(days=days)).isoformat()
        rows = conn.execute("""
            SELECT date, source, MIN(price) as price
            FROM price_history WHERE laptop_id=? AND date>=?
            GROUP BY date,source ORDER BY date ASC""",
            (laptop_id, since)).fetchall()
        return [dict(r) for r in rows]

def get_price_trend_summary(laptop_id: int) -> dict:
    history = get_price_history(laptop_id, 365)
    if not history:
        return {}
    prices = [h["price"] for h in history]
    recent = prices[-7:] if len(prices) >= 7 else prices
    older  = prices[-30:-7] if len(prices) >= 30 else prices[:max(1, len(prices)-7)]
    trend = "stable"
    if len(recent) > 1 and len(older) > 0:
        avg_r = sum(recent)/len(recent)
        avg_o = sum(older)/len(older)
        if avg_r < avg_o * 0.97:   trend = "falling"
        elif avg_r > avg_o * 1.03: trend = "rising"
    return {"min_1yr": min(prices), "max_1yr": max(prices),
            "avg_1yr": int(sum(prices)/len(prices)), "trend": trend}

# ─── DASHBOARD ───────────────────────────────────────────────────────────────

def get_dashboard_stats() -> dict:
    with get_conn() as conn:
        stats = {}
        stats["total_laptops"] = conn.execute("SELECT COUNT(*) FROM laptops").fetchone()[0]
        stats["total_prices"]  = conn.execute("SELECT COUNT(*) FROM prices WHERE in_stock=1").fetchone()[0]
        log = conn.execute("SELECT * FROM scrape_log ORDER BY id DESC LIMIT 1").fetchone()
        stats["last_scrape"] = dict(log) if log else None
        bc = conn.execute("SELECT brand, COUNT(*) as cnt FROM laptops GROUP BY brand").fetchall()
        stats["brand_counts"] = {r["brand"]: r["cnt"] for r in bc}
        drops = conn.execute("""
            SELECT COUNT(DISTINCT l.id) as cnt FROM laptops l
            JOIN prices p ON l.id=p.laptop_id AND p.in_stock=1
            WHERE p.price < (SELECT AVG(ph.price)*0.97 FROM price_history ph
                WHERE ph.laptop_id=l.id AND ph.date >= date('now','-7 days'))
        """).fetchone()
        stats["price_drops_7d"] = drops["cnt"] if drops else 0
        return stats

def get_price_band_counts() -> dict:
    with get_conn() as conn:
        rows = conn.execute("""
            SELECT MIN(p.price) as bp FROM laptops l
            JOIN prices p ON l.id=p.laptop_id AND p.in_stock=1
            GROUP BY l.id""").fetchall()
        bands = {"under_20k":0,"20_30k":0,"30_40k":0,"40_60k":0,"60_80k":0,"above_80k":0}
        for r in rows:
            p = r["bp"] or 0
            if p < 20000:    bands["under_20k"] += 1
            elif p < 30000:  bands["20_30k"] += 1
            elif p < 40000:  bands["30_40k"] += 1
            elif p < 60000:  bands["40_60k"] += 1
            elif p < 80000:  bands["60_80k"] += 1
            else:            bands["above_80k"] += 1
        return bands

# ─── ALERTS ──────────────────────────────────────────────────────────────────

def save_alert(email, brand, processor, ram, storage, max_price, label):
    with get_conn() as conn:
        conn.execute("""INSERT INTO alerts(email,brand,processor,ram,storage,max_price,label)
            VALUES(?,?,?,?,?,?,?)""", (email,brand,processor,ram,storage,max_price,label))

def get_alerts() -> List[dict]:
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM alerts WHERE active=1 ORDER BY created_at DESC").fetchall()
        return [dict(r) for r in rows]

def delete_alert(alert_id: int):
    with get_conn() as conn:
        conn.execute("UPDATE alerts SET active=0 WHERE id=?", (alert_id,))

def update_alert_triggered(alert_id: int):
    with get_conn() as conn:
        conn.execute("UPDATE alerts SET last_triggered=datetime('now') WHERE id=?", (alert_id,))

def get_matching_alerts(laptop: dict, best_price: int) -> List[dict]:
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM alerts WHERE active=1").fetchall()
        matches = []
        for a in rows:
            a = dict(a)
            if a.get("brand") and a["brand"].lower() != laptop.get("brand","").lower(): continue
            if a.get("processor") and a["processor"].lower() not in laptop.get("processor","").lower(): continue
            if a.get("ram") and a["ram"] != laptop.get("ram"): continue
            if a.get("storage") and a["storage"] != laptop.get("storage"): continue
            if best_price <= a["max_price"]: matches.append(a)
        return matches

# ─── PORTFOLIO ───────────────────────────────────────────────────────────────

def get_portfolio() -> List[dict]:
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM portfolio ORDER BY updated_at DESC").fetchall()
        items = [dict(r) for r in rows]
        for item in items:
            params = []
            q = "SELECT MIN(p.price) as bp FROM laptops l JOIN prices p ON l.id=p.laptop_id AND p.in_stock=1 WHERE 1=1"
            if item.get("brand"):
                q += " AND l.brand=?"; params.append(item["brand"])
            row = conn.execute(q, params).fetchone()
            mp = row["bp"] if row else None
            item["market_price"] = mp
            if item.get("cost_price") and mp:
                item["margin"]     = mp - item["cost_price"]
                item["margin_pct"] = round((item["margin"] / item["cost_price"]) * 100, 1)
            else:
                item["margin"] = None; item["margin_pct"] = None
        return items

def upsert_portfolio(config_key, brand, label, cost_price, quantity, notes):
    with get_conn() as conn:
        conn.execute("""INSERT INTO portfolio(config_key,brand,label,cost_price,quantity,notes,updated_at)
            VALUES(?,?,?,?,?,?,datetime('now'))
            ON CONFLICT(config_key) DO UPDATE SET
            brand=excluded.brand, label=excluded.label, cost_price=excluded.cost_price,
            quantity=excluded.quantity, notes=excluded.notes, updated_at=excluded.updated_at""",
            (config_key, brand, label, cost_price, quantity, notes))

def delete_portfolio_item(config_key: str):
    with get_conn() as conn:
        conn.execute("DELETE FROM portfolio WHERE config_key=?", (config_key,))

# ─── SCRAPE LOG ──────────────────────────────────────────────────────────────

def log_scrape_start() -> int:
    with get_conn() as conn:
        cur = conn.execute("INSERT INTO scrape_log(status) VALUES('running')")
        return cur.lastrowid

def log_scrape_finish(log_id: int, laptops_found: int, prices_updated: int, errors: str = ""):
    with get_conn() as conn:
        conn.execute("""UPDATE scrape_log SET status=?,laptops_found=?,prices_updated=?,
            errors=?,finished_at=datetime('now') WHERE id=?""",
            ("done" if not errors else "partial", laptops_found, prices_updated, errors, log_id))
