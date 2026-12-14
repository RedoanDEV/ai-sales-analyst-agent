"""Generate a synthetic sales database for a fictional Bangladeshi industrial group.

"Nodi Industries Ltd." is fictional. Every name and number here is generated
from a fixed random seed, so the database is the same on every run.

Usage:  python data/generate_data.py            -> writes data/sales.db
"""
from __future__ import annotations

import random
import sqlite3
from datetime import date, timedelta
from pathlib import Path

SEED = 487
DB_PATH = Path(__file__).with_name("sales.db")
START, END = date(2025, 1, 1), date(2026, 11, 30)

REGIONS = ["Dhaka", "Chattogram", "Khulna", "Rajshahi", "Sylhet", "Barishal", "Rangpur", "Mymensingh"]
REGION_WEIGHT = [0.34, 0.22, 0.09, 0.08, 0.08, 0.06, 0.06, 0.07]

# (product, division, unit, unit_cost_bdt, list_price_bdt)
PRODUCTS = [
    ("Cotton Yarn 30s", "Textiles", "kg", 310, 395),
    ("Denim Fabric 12oz", "Textiles", "metre", 245, 330),
    ("Knit Fabric Single Jersey", "Textiles", "kg", 420, 540),
    ("Polo Shirt (Export)", "Textiles", "piece", 380, 520),
    ("OPC Cement 50kg", "Cement", "bag", 455, 540),
    ("PCC Cement 50kg", "Cement", "bag", 420, 500),
    ("Rebar 500W 12mm", "Steel", "tonne", 82000, 96000),
    ("Rebar 500W 16mm", "Steel", "tonne", 81000, 95000),
    ("MS Angle 50mm", "Steel", "tonne", 86000, 101000),
]
# typical order quantity range per unit
QTY = {"kg": (200, 5000), "metre": (500, 8000), "piece": (300, 6000), "bag": (100, 3000), "tonne": (2, 60)}

CUSTOMER_TYPES = ["Dealer", "Corporate", "Retail", "Export Buyer"]
NAME_A = ["Shapla", "Jamuna", "Karnaphuli", "Surma", "Teesta", "Rupsha", "Buriganga", "Madhumati",
          "Sonar Bangla", "Lal Sobuj", "Nobanno", "Ruposhi", "Megh", "Akash", "Shonar Tori", "Kashful"]
NAME_B = ["Traders", "Enterprise", "Builders", "Construction", "Garments", "Fashion", "Steel House",
          "Hardware", "Developers", "Apparels", "Corporation", "Distributors"]


def seasonality(d: date, division: str) -> float:
    """Simple demand pattern: construction slows in the monsoon, apparel peaks before Eid/winter."""
    m = d.month
    if division in ("Cement", "Steel"):
        return {6: 0.7, 7: 0.6, 8: 0.65, 9: 0.8, 12: 1.15, 1: 1.2, 2: 1.2, 3: 1.15}.get(m, 1.0)
    return {3: 1.2, 4: 1.25, 10: 1.15, 11: 1.2}.get(m, 1.0)


def build(db_path: Path = DB_PATH) -> Path:
    rng = random.Random(SEED)
    if db_path.exists():
        db_path.unlink()
    con = sqlite3.connect(db_path)
    cur = con.cursor()
    cur.executescript(
        """
        CREATE TABLE products (
            product_id INTEGER PRIMARY KEY,
            product_name TEXT NOT NULL,
            division TEXT NOT NULL,          -- Textiles | Cement | Steel
            unit TEXT NOT NULL,              -- kg | metre | piece | bag | tonne
            unit_cost_bdt REAL NOT NULL,
            list_price_bdt REAL NOT NULL
        );
        CREATE TABLE customers (
            customer_id INTEGER PRIMARY KEY,
            customer_name TEXT NOT NULL,
            customer_type TEXT NOT NULL,     -- Dealer | Corporate | Retail | Export Buyer
            region TEXT NOT NULL,            -- one of 8 Bangladeshi divisions
            joined_on TEXT NOT NULL          -- ISO date
        );
        CREATE TABLE orders (
            order_id INTEGER PRIMARY KEY,
            order_date TEXT NOT NULL,        -- ISO date YYYY-MM-DD
            customer_id INTEGER NOT NULL REFERENCES customers(customer_id),
            product_id INTEGER NOT NULL REFERENCES products(product_id),
            quantity REAL NOT NULL,
            unit_price_bdt REAL NOT NULL,    -- price actually charged per unit
            discount_pct REAL NOT NULL,      -- 0-15
            revenue_bdt REAL NOT NULL,       -- quantity * unit_price * (1 - discount_pct/100)
            status TEXT NOT NULL             -- Delivered | Returned | Cancelled
        );
        CREATE TABLE monthly_targets (
            month TEXT NOT NULL,             -- YYYY-MM
            division TEXT NOT NULL,
            target_revenue_bdt REAL NOT NULL,
            PRIMARY KEY (month, division)
        );
        """
    )

    cur.executemany(
        "INSERT INTO products VALUES (?,?,?,?,?,?)",
        [(i + 1, *p) for i, p in enumerate(PRODUCTS)],
    )

    customers = []
    used: dict[str, int] = {}
    for cid in range(1, 241):
        base = f"{rng.choice(NAME_A)} {rng.choice(NAME_B)}"
        used[base] = used.get(base, 0) + 1
        # repeat names get a branch suffix so every customer name stays unique
        name = base if used[base] == 1 else f"{base} ({rng.choice(REGIONS)} Branch {used[base]})"
        ctype = rng.choices(CUSTOMER_TYPES, [0.45, 0.25, 0.2, 0.1])[0]
        region = rng.choices(REGIONS, REGION_WEIGHT)[0]
        joined = START - timedelta(days=rng.randint(0, 1500))
        customers.append((cid, name, ctype, region, joined.isoformat()))
    cur.executemany("INSERT INTO customers VALUES (?,?,?,?,?)", customers)

    # customers buy from the divisions that fit their type
    fits = {
        "Dealer": ["Cement", "Steel"],
        "Corporate": ["Cement", "Steel", "Textiles"],
        "Retail": ["Cement", "Textiles"],
        "Export Buyer": ["Textiles"],
    }
    orders, oid = [], 1
    day = START
    while day <= END:
        months_in = (day.year - START.year) * 12 + day.month - 1
        growth = 1 + 0.012 * months_in  # ~1.2% growth per month
        n_orders = rng.randint(18, 34)
        for _ in range(n_orders):
            cust = rng.choice(customers)
            division = rng.choice(fits[cust[2]])
            choices = [p for p in enumerate(PRODUCTS, 1) if p[1][1] == division]
            pid, prod = rng.choice(choices)
            if rng.random() > seasonality(day, division) * 0.85:
                continue
            lo, hi = QTY[prod[2]]
            qty = round(rng.uniform(lo, hi) * growth ** 0.5, 2 if prod[2] == "tonne" else 0)
            # price drifts up slowly with inflation, plus noise
            price = round(prod[4] * (1 + 0.004 * months_in) * rng.uniform(0.96, 1.04), 2)
            disc = rng.choices([0, 2.5, 5, 7.5, 10, 15], [0.4, 0.2, 0.2, 0.1, 0.07, 0.03])[0]
            if cust[2] == "Dealer":
                disc = min(15, disc + 2.5)
            status = rng.choices(["Delivered", "Returned", "Cancelled"], [0.94, 0.03, 0.03])[0]
            revenue = round(qty * price * (1 - disc / 100), 2)
            orders.append((oid, day.isoformat(), cust[0], pid, qty, price, disc, revenue, status))
            oid += 1
        day += timedelta(days=1)
    cur.executemany("INSERT INTO orders VALUES (?,?,?,?,?,?,?,?,?)", orders)

    # targets: last year's actual for the month * 1.12, with noise (first year: rough estimate)
    actual = dict(
        ((m, d), r)
        for m, d, r in cur.execute(
            """SELECT substr(o.order_date,1,7), p.division, SUM(o.revenue_bdt)
               FROM orders o JOIN products p USING(product_id)
               WHERE o.status='Delivered' GROUP BY 1,2"""
        )
    )
    targets = []
    for (m, d), r in actual.items():
        targets.append((m, d, round(r * rng.uniform(0.95, 1.15), -4)))
    cur.executemany("INSERT INTO monthly_targets VALUES (?,?,?)", targets)

    con.commit()
    con.close()
    return db_path


if __name__ == "__main__":
    path = build()
    con = sqlite3.connect(path)
    n = con.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
    print(f"Wrote {path} with {n:,} orders")
