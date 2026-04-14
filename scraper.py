import httpx
import asyncio
import re
import random
import math
from bs4 import BeautifulSoup
from datetime import date, timedelta
from typing import List, Dict, Optional
from database import (upsert_laptop, upsert_price, insert_price_history,
                      log_scrape_start, log_scrape_finish,
                      get_matching_alerts, get_laptop_by_id, update_alert_triggered,
                      get_price_history)

BRANDS = ["HP", "Dell", "Lenovo"]

SMARTPRIX_URLS = {
    "HP":     "https://www.smartprix.com/laptops/hp-laptops",
    "Dell":   "https://www.smartprix.com/laptops/dell-laptops",
    "Lenovo": "https://www.smartprix.com/laptops/lenovo-laptops",
}
FLIPKART_URLS = {
    "HP":     "https://www.flipkart.com/search?q=HP+laptop&marketplace=FLIPKART",
    "Dell":   "https://www.flipkart.com/search?q=Dell+laptop&marketplace=FLIPKART",
    "Lenovo": "https://www.flipkart.com/search?q=Lenovo+laptop&marketplace=FLIPKART",
}

HEADERS = [
    {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124.0.0.0 Safari/537.36", "Accept-Language": "en-IN,en;q=0.9"},
    {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 Safari/605.1.15", "Accept-Language": "en-GB,en;q=0.9"},
]

def rh(): return random.choice(HEADERS)

def parse_price(text: str) -> Optional[int]:
    if not text: return None
    c = re.sub(r"[^\d]", "", text)
    return int(c) if c and 4 <= len(c) <= 7 else None

def parse_ram(text: str) -> Optional[int]:
    m = re.search(r"(\d+)\s*GB\s*RAM", text, re.IGNORECASE)
    if not m: m = re.search(r"(\d+)\s*GB", text, re.IGNORECASE)
    return int(m.group(1)) if m else None

def parse_storage(text: str) -> Optional[int]:
    m = re.search(r"(\d+)\s*(TB|GB)\s*(?:SSD|HDD|NVMe|storage)?", text, re.IGNORECASE)
    if not m: return None
    v = int(m.group(1))
    return v * 1024 if "TB" in m.group(2).upper() else v

def extract_processor(text: str) -> tuple:
    t = text.lower()
    for p, k in [("core ultra","Core Ultra"),("core i9","Core i9"),("core i7","Core i7"),
                 ("core i5","Core i5"),("core i3","Core i3"),("ryzen 9","Ryzen 9"),
                 ("ryzen 7","Ryzen 7"),("ryzen 5","Ryzen 5"),("ryzen 3","Ryzen 3"),
                 (" i9","Core i9"),(" i7","Core i7"),(" i5","Core i5"),(" i3","Core i3")]:
        if p in t:
            m = re.search(r"(\d+)th", t)
            return k, (f"{m.group(1)}th" if m else "")
    return "Other", ""

def make_config_key(brand, processor, ram, storage) -> str:
    p = re.sub(r"[^a-z0-9]", "", (processor or "other").lower())
    return f"{brand.lower()}_{p}_{ram or 0}gb_{storage or 0}gb"

# ─── SMARTPRIX ───────────────────────────────────────────────────────────────
async def scrape_smartprix(client, brand) -> List[dict]:
    items = []
    try:
        await asyncio.sleep(random.uniform(1, 2))
        r = await client.get(SMARTPRIX_URLS[brand], headers=rh(), timeout=20, follow_redirects=True)
        if r.status_code != 200: return items
        soup = BeautifulSoup(r.text, "lxml")
        cards = soup.select("li.sm-product") or soup.select(".product-item") or soup.select("[class*='product']")
        for card in cards[:50]:
            try:
                ne = card.select_one("h2") or card.select_one(".name") or card.select_one("[class*='name']")
                pe = card.select_one(".price") or card.select_one("[class*='price']")
                le = card.select_one("a[href]")
                if not ne or not pe: continue
                name  = ne.get_text(strip=True)
                price = parse_price(pe.get_text(strip=True))
                if not price or not (5000 < price < 500000): continue
                link = le.get("href","") if le else ""
                if link.startswith("/"): link = "https://www.smartprix.com" + link
                specs = card.get_text(" ", strip=True)
                proc, gen = extract_processor(name + " " + specs)
                items.append({"name": name[:200], "brand": brand, "processor": proc,
                    "processor_gen": gen, "ram": parse_ram(specs) or parse_ram(name),
                    "storage": parse_storage(specs) or parse_storage(name),
                    "url_smartprix": link, "price": price, "source": "Smartprix"})
            except: continue
    except Exception as e:
        print(f"[Smartprix] {brand}: {e}")
    print(f"[Smartprix] {brand}: {len(items)} found")
    return items

# ─── FLIPKART ────────────────────────────────────────────────────────────────
async def scrape_flipkart(client, brand) -> List[dict]:
    items = []
    try:
        await asyncio.sleep(random.uniform(1.5, 3))
        r = await client.get(FLIPKART_URLS[brand], headers=rh(), timeout=20, follow_redirects=True)
        if r.status_code != 200: return items
        soup = BeautifulSoup(r.text, "lxml")
        cards = soup.select("div._1AtVbE") or soup.select("div[data-id]") or soup.select("div.col")
        seen = set()
        for card in cards[:60]:
            try:
                ne = (card.select_one("div._4rR01T") or card.select_one("a.s1Q9rs") or
                      card.select_one("div.KzDlHZ"))
                pe = card.select_one("div._30jeq3") or card.select_one("div._1_WHN1")
                le = card.select_one("a[href]")
                if not ne or not pe: continue
                name  = ne.get_text(strip=True)
                if not name or name in seen or len(name) < 5: continue
                seen.add(name)
                price = parse_price(pe.get_text(strip=True))
                if not price or not (5000 < price < 500000): continue
                if brand.lower() not in name.lower(): continue
                link = le.get("href","") if le else ""
                if link.startswith("/"): link = "https://www.flipkart.com" + link
                specs = card.get_text(" ", strip=True)
                proc, gen = extract_processor(name + " " + specs)
                items.append({"name": name[:200], "brand": brand, "processor": proc,
                    "processor_gen": gen, "ram": parse_ram(specs) or parse_ram(name),
                    "storage": parse_storage(specs) or parse_storage(name),
                    "url_flipkart": link, "price": price, "source": "Flipkart"})
            except: continue
    except Exception as e:
        print(f"[Flipkart] {brand}: {e}")
    print(f"[Flipkart] {brand}: {len(items)} found")
    return items

# ─── DEMO DATA ───────────────────────────────────────────────────────────────
DEMO_LAPTOPS = [
    {"name":"HP Pavilion 15 Core i5 12th Gen","brand":"HP","processor":"Core i5","processor_gen":"12th","ram":16,"storage":512,"base":52990},
    {"name":"HP Envy x360 Core i7 13th Gen","brand":"HP","processor":"Core i7","processor_gen":"13th","ram":16,"storage":1024,"base":82990},
    {"name":"HP 15s Core i3 12th Gen","brand":"HP","processor":"Core i3","processor_gen":"12th","ram":8,"storage":512,"base":38990},
    {"name":"HP Victus 15 Core i5 13th Gen Gaming","brand":"HP","processor":"Core i5","processor_gen":"13th","ram":16,"storage":512,"base":61990},
    {"name":"HP Laptop 14s Ryzen 5 5500U","brand":"HP","processor":"Ryzen 5","processor_gen":"","ram":16,"storage":512,"base":44990},
    {"name":"HP 255 G10 Ryzen 3 7320U","brand":"HP","processor":"Ryzen 3","processor_gen":"","ram":8,"storage":256,"base":24990},
    {"name":"HP Spectre x360 Core i7 13th Gen","brand":"HP","processor":"Core i7","processor_gen":"13th","ram":32,"storage":1024,"base":145990},
    {"name":"Dell Inspiron 15 Core i5 13th Gen","brand":"Dell","processor":"Core i5","processor_gen":"13th","ram":16,"storage":512,"base":56990},
    {"name":"Dell XPS 13 Core i7 13th Gen","brand":"Dell","processor":"Core i7","processor_gen":"13th","ram":16,"storage":512,"base":118990},
    {"name":"Dell Vostro 3520 Core i3 12th Gen","brand":"Dell","processor":"Core i3","processor_gen":"12th","ram":8,"storage":512,"base":34990},
    {"name":"Dell Inspiron 14 Ryzen 5 7530U","brand":"Dell","processor":"Ryzen 5","processor_gen":"","ram":16,"storage":512,"base":58990},
    {"name":"Dell G15 Gaming Core i7 13th Gen","brand":"Dell","processor":"Core i7","processor_gen":"13th","ram":16,"storage":512,"base":78990},
    {"name":"Dell Inspiron 16 Core i9 13th Gen","brand":"Dell","processor":"Core i9","processor_gen":"13th","ram":32,"storage":1024,"base":128990},
    {"name":"Dell Vostro 5620 Core i5 12th Gen","brand":"Dell","processor":"Core i5","processor_gen":"12th","ram":16,"storage":512,"base":67990},
    {"name":"Lenovo IdeaPad Slim 3 Core i5 12th Gen","brand":"Lenovo","processor":"Core i5","processor_gen":"12th","ram":16,"storage":512,"base":49990},
    {"name":"Lenovo ThinkPad E14 Core i7 13th Gen","brand":"Lenovo","processor":"Core i7","processor_gen":"13th","ram":16,"storage":512,"base":76990},
    {"name":"Lenovo IdeaPad 1 Core i3 12th Gen","brand":"Lenovo","processor":"Core i3","processor_gen":"12th","ram":8,"storage":256,"base":28990},
    {"name":"Lenovo Yoga 7i Core i5 13th Gen 2-in-1","brand":"Lenovo","processor":"Core i5","processor_gen":"13th","ram":16,"storage":512,"base":72990},
    {"name":"Lenovo LOQ 15 Core i5 13th Gen Gaming","brand":"Lenovo","processor":"Core i5","processor_gen":"13th","ram":16,"storage":512,"base":64990},
    {"name":"Lenovo ThinkBook 14 Core i5 13th Gen","brand":"Lenovo","processor":"Core i5","processor_gen":"13th","ram":16,"storage":512,"base":58990},
]

def seed_demo_history(laptop_id: int, base_price: int):
    today = date.today()
    price_sp = base_price
    price_fk = base_price + random.randint(0, 2000)
    for i in range(364, -1, -1):
        d = (today - timedelta(days=i)).isoformat()
        noise_sp = random.gauss(0, base_price * 0.004)
        seasonal  = math.sin(i / 55) * base_price * 0.015
        price_sp  = int(max(base_price*0.75, min(base_price*1.25, price_sp + noise_sp + seasonal*0.08)))
        if random.random() < 0.04: price_sp = int(price_sp * random.uniform(0.90, 0.96))
        noise_fk  = random.gauss(0, base_price * 0.005)
        price_fk  = int(max(base_price*0.75, min(base_price*1.30, price_fk + noise_fk)))
        insert_price_history(laptop_id, "Smartprix", price_sp, d)
        insert_price_history(laptop_id, "Flipkart",  price_fk, d)

async def load_demo_data():
    today = date.today().isoformat()
    saved = 0
    for item in DEMO_LAPTOPS:
        ck = make_config_key(item["brand"], item["processor"], item["ram"], item["storage"])
        sp = item["base"] + random.randint(-800, 1200)
        fk = item["base"] + random.randint(-500, 2500)
        lid = upsert_laptop({"name": item["name"], "brand": item["brand"],
            "processor": item["processor"], "processor_gen": item["processor_gen"],
            "ram": item["ram"], "storage": item["storage"],
            "url_smartprix": f"https://www.smartprix.com/laptops/{item['brand'].lower()}-laptops",
            "url_flipkart":  f"https://www.flipkart.com/search?q={item['brand']}+laptop",
            "image_url": "", "config_key": ck})
        upsert_price(lid, "Smartprix", sp)
        upsert_price(lid, "Flipkart",  fk)
        insert_price_history(lid, "Smartprix", sp, today)
        insert_price_history(lid, "Flipkart",  fk, today)
        hist = get_price_history(lid, 365)
        if len(hist) < 30:
            seed_demo_history(lid, item["base"])
        saved += 1
    return saved

# ─── MAIN SCRAPE ─────────────────────────────────────────────────────────────
async def run_scrape() -> dict:
    log_id = log_scrape_start()
    today  = date.today().isoformat()
    all_items: List[dict] = []
    errors = []

    async with httpx.AsyncClient(timeout=25) as client:
        for brand in BRANDS:
            try: all_items.extend(await scrape_smartprix(client, brand))
            except Exception as e: errors.append(f"SP {brand}: {e}")
        for brand in BRANDS:
            try: all_items.extend(await scrape_flipkart(client, brand))
            except Exception as e: errors.append(f"FK {brand}: {e}")

    # Use demo fallback if live scraping returned nothing
    if len(all_items) < 5:
        print("[Scraper] Live scraping blocked — loading demo data")
        saved = await load_demo_data()
        log_scrape_finish(log_id, saved, saved*2, "demo_fallback")
        return {"laptops": saved, "prices": saved*2, "source": "demo"}

    # Save real data
    by_config: Dict[str, dict] = {}
    for item in all_items:
        ck = make_config_key(item["brand"], item["processor"], item.get("ram"), item.get("storage"))
        item["config_key"] = ck
        if ck not in by_config:
            by_config[ck] = {"data": item, "prices": []}
        by_config[ck]["prices"].append({"source": item["source"], "price": item["price"],
            "url": item.get("url_smartprix") or item.get("url_flipkart","")})

    saved_l = saved_p = 0
    for ck, group in by_config.items():
        try:
            d = group["data"]
            lid = upsert_laptop({"name": d.get("name"), "brand": d.get("brand"),
                "processor": d.get("processor"), "processor_gen": d.get("processor_gen"),
                "ram": d.get("ram"), "storage": d.get("storage"),
                "url_smartprix": d.get("url_smartprix",""),
                "url_flipkart":  d.get("url_flipkart",""),
                "image_url": "", "config_key": ck})
            saved_l += 1
            best = None
            for p in group["prices"]:
                upsert_price(lid, p["source"], p["price"], p.get("url",""))
                insert_price_history(lid, p["source"], p["price"], today)
                saved_p += 1
                if best is None or p["price"] < best: best = p["price"]
            if best:
                laptop_obj = get_laptop_by_id(lid)
                for alert in get_matching_alerts(laptop_obj, best):
                    try:
                        from alerts import send_price_alert
                        send_price_alert(alert, laptop_obj, best)
                        update_alert_triggered(alert["id"])
                    except: pass
        except Exception as e:
            errors.append(str(e))

    log_scrape_finish(log_id, saved_l, saved_p, "; ".join(errors[:3]))
    return {"laptops": saved_l, "prices": saved_p, "source": "live"}
