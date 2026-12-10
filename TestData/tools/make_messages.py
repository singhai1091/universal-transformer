"""Writes the banking sample messages in TestData/messages/. Run it again after changing the data
below, or edit the files in messages/ by hand. All names, accounts, BICs and amounts are fictional.

    python TestData/tools/make_messages.py
"""
import json
import shutil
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
    elif isinstance(data, str):
        p.write_text(data, encoding="utf-8")
    else:
        p.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


shutil.rmtree(OUT, ignore_errors=True)

PAYEES = [("Harbour Engineering Pte Ltd", "SG12HBEN0001234567", "HBENSGSGXXX"),
          ("Sunrise Foods Co Ltd", "MY45SUNF0009876543", "SUNFMYKLXXX"),
          ("Global Logistics Sdn Bhd", "MY78GLOB0004561230", "GLOBMYKLXXX"),
          ("Acme Industries Pte Ltd", "SG34ACME0007654321", "ACMESGSGXXX"),
          ("Example Analytics Pvt Ltd", "IN56EXAN0003216549", "EXANINBBXXX"),
          ("Lion City Properties Pte Ltd", "SG90LCPR0005556667", "LCPRSGSGXXX")]

# ---- corporate payment files (CSV), one client per format
for i in range(5):
    rows = [PAYEES[(i + k) % 6] for k in range(3)]
    amts = [round(1850.25 + 1420.5 * (i + 1) * (k + 1), 2) for k in range(3)]
    ccys = [["SGD", "SGD", "USD"], ["SGD", "MYR", "SGD"], ["USD", "SGD", "SGD"], ["SGD", "SGD", "SGD"], ["INR", "SGD", "USD"]][i]
    write("td-client-harbour", f"{i + 1:02d}-payments.csv",
          "PayeeName,PayeeAccount,PayeeBank,Amount,Currency,Reference\n" +
          "".join(f"{n},{a},{b.lower()},{amt},{c},HBR-2612{i + 1:02d}-{k + 1}\n"
                  for k, ((n, a, b), amt, c) in enumerate(zip(rows, amts, ccys))))
    write("td-client-sunrise", f"{i + 1:02d}-payments.csv",
          "Beneficiary;BeneficiaryAcct;SwiftCode;Amt;Ccy;Ref\n" +
          "".join(f"{n};{a};{b};{round(amt * 0.8, 2)};{c};SUN-2612{i + 1:02d}-{k + 1}\n"
                  for k, ((n, a, b), amt, c) in enumerate(zip(rows[::-1], amts, ccys))))

# ---- internet banking bulk payments: split per payment; > 50,000 also goes to sanctions screening
#      05 has an invalid currency (rejected), 06 repeats batch 01 (rejected as a duplicate)
BRANCHES = ["001", "002", "101", "001", "201"]
for i in range(6):
    bid = f"IB-2026-12-{i + 1:02d}" if i < 5 else "IB-2026-12-01"
    pays = []
    for k in range(3):
        n, acct, _ = PAYEES[(i + k) % 6]
        amt = round(2500 + 9875.5 * (i + 1) * (k + 1), 2)
        pays.append({"ref": f"{bid}-{k + 1}", "beneficiary": n, "account": acct, "amount": amt,
                     "currency": "SGD" if k != 2 else ["USD", "SGD", "EUR", "SGD", "SGX", "USD"][i]})
    write("td-channel-payments", f"{i + 1:02d}-batch{'-invalid-currency' if i == 4 else '-duplicate' if i == 5 else ''}.json",
          {"batch": {"id": bid, "debtor": "Demo Treasury Pte Ltd", "debit_account": "0012-000111-009",
                     "branch": BRANCHES[i % 5], "value_date": f"2026-12-{10 + i:02d}", "payments": pays}})

# ---- SWIFT MT103 customer transfers; 06 has no :20: reference and fails
SENDERS = ["DEMOSGSGAXXX", "DEMOMYKLAXXX", "DEMOINBBAXXX", "DEMOHKHHAXXX", "DEMOGB2LAXXX", "DEMOSGSGAXXX"]
for i in range(6):
    n, acct, _ = PAYEES[i]
    ccy = ["SGD", "USD", "EUR", "HKD", "GBP", "SGD"][i]
    amount = f"{12500 + 7350 * i},{(i * 17) % 100:02d}"
    ref = "" if i == 5 else f":20:MT103-2612-{i + 1:03d}\n"
    write("td-swift-mt103", f"{i + 1:02d}-mt103{'-no-reference' if i == 5 else ''}.txt",
          f"{{1:F01{SENDERS[i]}0000000000}}{{2:I103DEMOSGSGXXXXN}}{{4:\n{ref}:23B:CRED\n"
          f":32A:2612{10 + i:02d}{ccy}{amount}\n:50K:/ORD{100200300 + i}\nDEMO TRADING PTE LTD\n1 DEMO STREET\n"
          f":59:/{acct}\n{n.upper()}\n:70:INVOICE {7781 + i}\n:71A:{['SHA', 'OUR', 'BEN'][i % 3]}\n-}}\n")

# ---- card settlement files (fixed width, amounts in cents)
MERCH = [("FAIRPRICE ORCHARD", "5411"), ("GRAB TRANSPORT", "4121"), ("SINGAPORE AIRLINES", "4511"),
         ("COLD STORAGE", "5411"), ("SHELL BUKIT TIMAH", "5541"), ("DIN TAI FUNG", "5812")]
for i in range(5):
    lines = []
    for k in range(4):
        m, mcc = MERCH[(i + k) % 6]
        cents = 1250 + 3375 * (i + 1) * (k + 1)
        lines.append(f"202612{10 + i:02d}{(4321 + 111 * k) % 10000:04d}{m:<20}{mcc}{cents:012d}SGD")
    write("td-card-settlement", f"{i + 1:02d}-settlement.txt", "\n".join(lines) + "\n")

# ---- KYC account-opening forms (text PDFs); 05 has no passport number, so it waits for review
from pdfgen import text_pdf  # noqa: E402

APPLICANTS = [("Meera Iyer", "12/07/1988", "India", "Z9988776", "Data Analyst", "Salary", "8,000", "No"),
              ("Daniel Lim Wei Jie", "03/02/1979", "Singapore", "K1234567", "Engineer", "Salary", "12,000", "No"),
              ("Nur Aisyah binti Hassan", "21/09/1993", "Malaysia", "A55443322", "Teacher", "Salary", "5,500", "No"),
              ("Budi Santoso", "15/04/1975", "Indonesia", "B7766554", "Business owner", "Business income", "40,000", "Yes"),
              ("Maria Clara Reyes", "30/11/1986", "Philippines", "", "Nurse", "Salary", "6,000", "No")]
for i, (name, dob, nat, pp, occ, sof, monthly, pep) in enumerate(APPLICANTS):
    text = ["DEMO BANK - PERSONAL ACCOUNT OPENING FORM", "Section A: Applicant",
            f"Full name: {name}", f"Date of birth: {dob}", f"Nationality: {nat}",
            *([f"Passport no.: {pp}"] if pp else []),
            f"Residential address: {10 + i} Sample Avenue #0{i + 1}-12, Singapore 23888{i}",
            f"Occupation: {occ}", "Section B: Funds", f"Source of funds: {sof}",
            f"Expected monthly deposits: SGD {monthly}", f"Politically exposed person: {pep}",
            f"Signed: {name}        Date: 0{i + 1}/12/2026"]
    write("td-kyc-onboarding", f"{i + 1:02d}-form{'-missing-passport' if not pp else ''}.pdf", text_pdf(text))

print("messages written to", OUT)
