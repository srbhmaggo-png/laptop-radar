import os
import asyncio
from fastapi import FastAPI, HTTPException, Query, BackgroundTasks
from fastapi.responses import HTMLResponse
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from typing import Optional
from dotenv import load_dotenv

load_dotenv()

import database as db
from scraper import run_scrape

app = FastAPI(title="LaptopRadar")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

_scrape_running = False

# ─── FRONTEND ────────────────────────────────────────────────────────────────
@app.get("/", response_class=HTMLResponse)
async def frontend():
    with open("index.html", encoding="utf-8") as f:
        return f.read()

# ─── DASHBOARD ───────────────────────────────────────────────────────────────
@app.get("/api/dashboard")
async def dashboard():
    stats = db.get_dashboard_stats()
    stats["price_bands"] = db.get_price_band_counts()
    return stats

# ─── LAPTOPS ─────────────────────────────────────────────────────────────────
@app.get("/api/laptops")
async def list_laptops(
    brand: Optional[str]     = Query(None),
    processor: Optional[str] = Query(None),
    ram: Optional[str]       = Query(None),
    storage: Optional[str]   = Query(None),
    min_price: Optional[int] = Query(None),
    max_price: Optional[int] = Query(None),
    search: Optional[str]    = Query(None),
):
    laptops = db.get_laptops(
        brand=brand.split(",")             if brand     else None,
        processor=processor.split(",")     if processor else None,
        ram=[int(r) for r in ram.split(",")]         if ram     else None,
        storage=[int(s) for s in storage.split(",")]  if storage else None,
        min_price=min_price, max_price=max_price, search=search
    )
    return {"laptops": laptops, "total": len(laptops)}

@app.get("/api/laptops/{laptop_id}")
async def get_laptop(laptop_id: int):
    return {
        "laptop":  db.get_laptop_by_id(laptop_id),
        "prices":  db.get_prices_for_laptop(laptop_id),
        "history": db.get_price_history(laptop_id, 365),
        "trend":   db.get_price_trend_summary(laptop_id),
    }

# ─── SCRAPE ──────────────────────────────────────────────────────────────────
@app.post("/api/scrape")
async def trigger_scrape(bg: BackgroundTasks):
    global _scrape_running
    if _scrape_running:
        return {"status": "already_running"}
    _scrape_running = True
    bg.add_task(_do_scrape)
    return {"status": "started"}

async def _do_scrape():
    global _scrape_running
    try:
        result = await run_scrape()
        print(f"[Scrape] {result}")
    finally:
        _scrape_running = False

@app.get("/api/scrape/status")
async def scrape_status():
    return {"running": _scrape_running}

# ─── ALERTS ──────────────────────────────────────────────────────────────────
class AlertIn(BaseModel):
    email: str
    brand: Optional[str] = None
    processor: Optional[str] = None
    ram: Optional[int] = None
    storage: Optional[int] = None
    max_price: int
    label: Optional[str] = ""

@app.post("/api/alerts")
async def create_alert(d: AlertIn):
    db.save_alert(d.email, d.brand, d.processor, d.ram, d.storage, d.max_price, d.label)
    return {"status": "created"}

@app.get("/api/alerts")
async def list_alerts():
    return {"alerts": db.get_alerts()}

@app.delete("/api/alerts/{alert_id}")
async def remove_alert(alert_id: int):
    db.delete_alert(alert_id)
    return {"status": "deleted"}

# ─── PORTFOLIO ───────────────────────────────────────────────────────────────
class PortfolioIn(BaseModel):
    config_key: str
    brand: Optional[str] = None
    label: str
    cost_price: int
    quantity: int = 0
    notes: Optional[str] = ""

@app.post("/api/portfolio")
async def save_portfolio(d: PortfolioIn):
    db.upsert_portfolio(d.config_key, d.brand, d.label, d.cost_price, d.quantity, d.notes)
    return {"status": "saved"}

@app.get("/api/portfolio")
async def get_portfolio():
    items = db.get_portfolio()
    total_inv = sum((i.get("cost_price") or 0) * (i.get("quantity") or 0) for i in items)
    total_mkt = sum((i.get("market_price") or 0) * (i.get("quantity") or 0) for i in items)
    return {"items": items, "total_invested": total_inv,
            "total_market": total_mkt, "total_margin": total_mkt - total_inv}

@app.delete("/api/portfolio/{config_key}")
async def del_portfolio(config_key: str):
    db.delete_portfolio_item(config_key)
    return {"status": "deleted"}

# ─── STARTUP ─────────────────────────────────────────────────────────────────
@app.on_event("startup")
async def startup():
    db.init_db()
    stats = db.get_dashboard_stats()
    print(f"[LaptopRadar] Started. Laptops in DB: {stats['total_laptops']}")
    if stats["total_laptops"] == 0:
        print("[LaptopRadar] Empty DB — running initial data load...")
        asyncio.create_task(_do_scrape())

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="0.0.0.0", port=int(os.getenv("PORT", 8000)), reload=False)
