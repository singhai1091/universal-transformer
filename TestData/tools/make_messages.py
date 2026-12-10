"""Writes the sample messages in TestData/messages/. Run it again after changing the data below,
or edit the files in messages/ by hand. All names, accounts and amounts are fictional.

    python TestData/tools/make_messages.py
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent / "tests"))
OUT = ROOT / "messages"


def write(integration, name, data):
    d = OUT / integration
    d.mkdir(parents=True, exist_ok=True)
    p = d / name
    if isinstance(data, bytes):
        p.write_bytes(data)
    else:
        p.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


# ---- retailer product feeds (partners of td-retail-template)
PRODUCTS = [("TEE-001", "Classic Cotton Tee ", 19.9, 120), ("MUG-014", "Ceramic Coffee Mug", 12.5, 300),
            ("BAG-220", "Canvas Tote Bag", 24.0, 75), ("CAP-031", "Baseball Cap", 15.0, 0),
            ("SOX-008", "Bamboo Socks (3 pairs)", 9.9, 640), ("BTL-500", "Steel Water Bottle 500ml", 28.0, 54)]
for partner in ("td-retailer-fairmart", "td-retailer-greenleaf"):
    for i in range(5):
        items = PRODUCTS[i:i + 2]
        write(partner, f"{i + 1:02d}-feed.json",
              {"feed_id": f"{partner[-4:].upper()}-{i + 1:03d}",
               "products": [{"sku": s, "name": n, "price": p, "stock": q} for s, n, p, q in items]})

# ---- shop orders (routed to SAP); 06 has a negative total and fails validation on purpose
CUSTOMERS = ["Tan Wei Ming", "Priya Nair", "Ahmad Faiz", "Nguyen Thi Lan", "Somchai Prasert", "Maria Santos"]
COUNTRIES = ["SG", "MY", "SG", "VN", "TH", "SG"]
for i in range(6):
    orders = [{"id": f"SO-2026-{1000 + i * 3 + j}", "customer_name": CUSTOMERS[(i + j) % 6],
               "country": COUNTRIES[(i + j) % 6], "total": round(48.5 + 37.25 * (i + 1) * (j + 1), 2)}
              for j in range(3)]
    if i == 5:
        orders[1]["total"] = -10.0
    write("td-shop-orders", f"{i + 1:02d}-orders{'-invalid' if i == 5 else ''}.json",
          {"batch_id": f"WEB-{20261201 + i}", "orders": orders})

# ---- bulk payments: several currencies; 05 repeats batch 01 and is rejected as a duplicate
PAYEES = [("Harbour Engineering Pte Ltd", "SG12HBEN0001234567"), ("Sunrise Foods Co Ltd", "TH45SUNF0009876543"),
          ("Global Logistics Sdn Bhd", "MY78GLOB0004561230"), ("Acme Industries Pte Ltd", "SG34ACME0007654321"),
          ("Example Analytics Pvt Ltd", "IN56EXAN0003216549")]
CCY = ["SGD", "THB", "MYR", "USD", "INR"]
for i in range(6):
    bid = f"PAY-2026-12-{(i % 5) + 1:02d}" if i < 5 else "PAY-2026-12-01"
    pays = [{"ref": f"{bid}-{k + 1}", "beneficiary": PAYEES[(i + k) % 5][0], "account": PAYEES[(i + k) % 5][1],
             "amount": round(1250 + 980.4 * (k + 1) * (i + 1), 2), "currency": CCY[(i + k) % 5]} for k in range(4)]
    write("td-bulk-payments", f"{i + 1:02d}-batch{'-duplicate' if i == 5 else ''}.json",
          {"batch": {"id": bid, "debtor": "Demo Treasury Pte Ltd", "payments": pays}})

# ---- supplier e-invoices; 06 has no invoice number and fails validation
SUPPLIERS = ["Northwind Trading Pte Ltd", "Acme Industries Pte Ltd", "Harbour Engineering Pte Ltd",
             "Global Logistics Sdn Bhd", "Sunrise Foods Co Ltd", "Precision Parts Pte Ltd"]
for i in range(6):
    inv = {"number": f"INV-{88100 + i}", "supplier": SUPPLIERS[i], "date": f"{1 + i * 2:02d}/12/2026",
           "total": round(2180 + 1530.75 * i, 2), "currency": ["SGD", "SGD", "USD", "MYR", "SGD", "EUR"][i]}
    if i == 5:
        inv.pop("number")
    write("td-supplier-invoices", f"{i + 1:02d}-invoice{'-no-number' if i == 5 else ''}.json", {"invoice": inv})

# ---- PDF invoices (text PDFs); 05 has no invoice number, so it waits for document review
from pdfgen import text_pdf  # noqa: E402

LINES = [("BRG-6204", 200, 3.20), ("SEAL-40X52", 500, 0.45), ("VLV-DN50", 12, 84.50), ("BLT-M16", 200, 0.62),
         ("GSK-DN50", 40, 2.75)]
for i in range(5):
    items = LINES[i:i + 2] if i < 4 else LINES[:3]
    sub = sum(q * p for _, q, p in items)
    gst = round(sub * 0.09, 2)
    text = [f"{SUPPLIERS[i].upper()}", "TAX INVOICE",
            *([] if i == 4 else [f"Invoice No: PINV-2026-{700 + i}"]),
            f"Date: {3 + i:02d}/12/2026", "",
            "Item  SKU          Qty   Price   Amount",
            *[f"{n + 1}     {s:<12} {q:<5} {p:.2f}    {q * p:,.2f}" for n, (s, q, p) in enumerate(items)],
            f"Subtotal  {sub:,.2f}", f"GST 9%  {gst:,.2f}", f"Total SGD  {sub + gst:,.2f}"]
    write("td-pdf-invoices", f"{i + 1:02d}-invoice{'-missing-number' if i == 4 else ''}.pdf", text_pdf(text))

print("messages written to", OUT)
