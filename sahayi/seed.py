"""Made-up shop data. Names, emails and orders are fictional and use example.com addresses."""
from __future__ import annotations

import json
import random
from datetime import date, timedelta

from . import db

PRODUCTS = [
    ("KAD-250", "Kadumanga pickle", 180, "250 g", "Pickles"),
    ("NAR-250", "Naranga pickle", 160, "250 g", "Pickles"),
    ("MEE-250", "Meen pickle", 320, "250 g", "Pickles"),
    ("CHA-200", "Chammanthi podi", 150, "200 g", "Podi and snacks"),
    ("BAN-250", "Nendran banana chips", 140, "250 g", "Podi and snacks"),
    ("SHA-250", "Sharkara varatti", 170, "250 g", "Podi and snacks"),
    ("OIL-500", "Cold-pressed coconut oil", 290, "500 ml", "Oil and spices"),
    ("PEP-100", "Black pepper from Wayanad", 120, "100 g", "Oil and spices"),
    ("CAR-050", "Cardamom 8 mm", 260, "50 g", "Oil and spices"),
    ("TUR-200", "Turmeric powder", 110, "200 g", "Oil and spices"),
]

STOCK = {"KAD-250": (46, None), "NAR-250": (38, None), "MEE-250": (4, None), "CHA-200": (22, None), "BAN-250": (60, None),
         "SHA-250": (9, None), "OIL-500": (31, None), "PEP-100": (80, None), "CAR-050": (0, 14), "TUR-200": (54, None)}

# (id, name, email, phone, status, days_ago_created, delivered_days_ago, city, pin, payment, items, carrier)
KEY_ORDERS = [
    ("NP-10231", "Anjali Menon", "anjali.menon@example.com", "9847012345", "delivered", 4, 1, "Kochi", "682016", "UPI", [("KAD-250", 2), ("BAN-250", 1)], "Delhivery"),
    ("NP-10245", "Rahul Varma", "rahul.varma@example.com", "9845098450", "shipped", 3, None, "Bengaluru", "560034", "Card", [("NAR-250", 2), ("CHA-200", 1), ("PEP-100", 1)], "DTDC"),
    ("NP-10252", "Sneha George", "sneha.george@example.com", "9446012345", "packing", 0, None, "Thrissur", "680001", "COD", [("MEE-250", 1), ("SHA-250", 2)], "Delhivery"),
    ("NP-10198", "Joseph Mathew", "joseph.mathew@example.com", "9961012345", "delivered", 16, 12, "Chennai", "600020", "UPI", [("OIL-500", 2)], "DTDC"),
    ("NP-10240", "Priya Nair", "priya.nair@example.com", "9745012345", "shipped", 13, None, "Guwahati", "781001", "Card", [("KAD-250", 1), ("NAR-250", 1), ("CAR-050", 1), ("TUR-200", 2)], "India Post"),
    ("NP-10260", "Arun Kumar", "arun.kumar@example.com", "9895012345", "placed", 0, None, "Kollam", "691001", "UPI", [("BAN-250", 3)], "Delhivery"),
]

FIRST = ["Meera", "Nikhil", "Divya", "Basil", "Fathima", "Anand", "Lekshmi", "Reshma", "Jibin", "Deepa", "Vivek", "Asha"]
LAST = ["Pillai", "Thomas", "Rasheed", "Menon", "Varghese", "Iyer", "Joseph", "Nambiar"]
CITIES = [("Kochi", "682001"), ("Kozhikode", "673001"), ("Mumbai", "400001"), ("Hyderabad", "500001"), ("Pune", "411001"), ("Bengaluru", "560001")]


def _shipping(total: int, city: str, payment: str) -> int:
    fee = 0 if total >= 799 else (50 if city in ("Kochi", "Thrissur", "Kollam", "Kozhikode") else 90)
    return fee + (40 if payment == "COD" else 0)


def _events(status: str, created: date, delivered: date | None, carrier: str, today: date) -> tuple[list[dict], date | None]:
    ev = [{"at": created.isoformat(), "text": "Order packed and handed to " + carrier}] if status in ("shipped", "delivered") else []
    eta = None
    if status == "shipped":
        ev.append({"at": (created + timedelta(days=2)).isoformat(), "text": "In transit, left origin hub"})
        eta = created + timedelta(days=5 if carrier != "India Post" else 8)
        if eta < today:
            ev.append({"at": (created + timedelta(days=6)).isoformat(), "text": "Delay reported at destination hub"})
    if status == "delivered" and delivered:
        ev.append({"at": delivered.isoformat(), "text": "Delivered"})
    return ev, eta


def seed(con, today: date, force: bool = False) -> None:
    if db.one(con, "select 1 from products limit 1") and not force:
        return
    for table in ("order_items", "shipments", "orders", "customers", "stock", "products"):
        con.execute(f"delete from {table}")
    con.executemany("insert into products values (?,?,?,?,?)", PRODUCTS)
    for sku, (qty, restock) in STOCK.items():
        con.execute("insert into stock values (?,?,?)", (sku, qty, (today + timedelta(days=restock)).isoformat() if restock else None))
    price = {p[0]: p[2] for p in PRODUCTS}
    cust_id = 0

    def add_order(oid, name, email, phone, status, created_ago, delivered_ago, city, pin, payment, items, carrier):
        nonlocal cust_id
        cust_id += 1
        con.execute("insert into customers values (?,?,?,?)", (cust_id, name, email, phone))
        created = today - timedelta(days=created_ago)
        delivered = today - timedelta(days=delivered_ago) if delivered_ago is not None else None
        subtotal = sum(price[s] * q for s, q in items)
        ship = _shipping(subtotal, city, payment)
        con.execute("insert into orders values (?,?,?,?,?,?,?,?,?,?)",
                    (oid, cust_id, status, created.isoformat(), delivered.isoformat() if delivered else None, subtotal + ship, ship, payment, city, pin))
        for s, q in items:
            con.execute("insert into order_items values (?,?,?,?)", (oid, s, q, price[s]))
        if status in ("shipped", "delivered"):
            ev, eta = _events(status, created, delivered, carrier, today)
            track = f"{carrier[:3].upper()}{random.Random(oid).randint(10**8, 10**9 - 1)}"
            con.execute("insert into shipments values (?,?,?,?,?,?)",
                        (oid, carrier, track, "Delivered" if status == "delivered" else "In transit", eta.isoformat() if eta else None, json.dumps(ev)))

    for o in KEY_ORDERS:
        add_order(*o)
    rng = random.Random(11)
    for i in range(24):
        sku_pick = rng.sample([p[0] for p in PRODUCTS], rng.randint(1, 3))
        city, pin = rng.choice(CITIES)
        ago = rng.randint(2, 40)
        status = "delivered" if ago > 8 else rng.choice(["shipped", "delivered", "delivered"])
        if rng.random() < 0.05:
            status = "cancelled"
        add_order(f"NP-{10100 + i}", f"{rng.choice(FIRST)} {rng.choice(LAST)}", f"customer{i}@example.com", f"98{rng.randint(10**7, 10**8 - 1)}", status,
                  ago, max(0, ago - 5) if status == "delivered" else None, city, pin, rng.choice(["UPI", "Card", "COD"]),
                  [(s, rng.randint(1, 3)) for s in sku_pick], rng.choice(["Delhivery", "DTDC"]))
