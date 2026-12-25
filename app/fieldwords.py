"""Field names in French, Thai, Greek, Arabic and Chinese for mapping suggestions (roadmap item 57.4).

A field called 客户名称, ชื่อลูกค้า, اسم_العميل, Όνομα_πελάτη or NomClient means "customer name": each is read into the
same English words the offline matcher already understands (matching.py), so it is suggested for Dbtr.Nm or
CustomerName with the reason shown ("客户名称 = customer name"). Chinese and Thai, written without spaces, are read
by the longest known word first; Greek by word stems (λογαριασμός, λογαριασμού → account); Arabic with or
without the article ال; French with or without accents.
"""
from __future__ import annotations

import re
import unicodedata

ZH = {
    "客户": "customer", "顾客": "customer", "用户": "customer", "名称": "name", "名字": "name", "姓名": "name",
    "户名": "account name", "全名": "name", "姓": "last name", "名": "name", "金额": "amount", "数额": "amount",
    "款项": "amount", "币种": "currency", "货币": "currency", "币别": "currency", "账号": "account", "帐号": "account",
    "账户": "account", "帳戶": "account", "帐户": "account", "卡号": "account", "日期": "date", "时间": "time",
    "交易": "transaction", "付款人": "debtor", "付款": "payment", "汇款人": "debtor", "收款人": "creditor",
    "收款": "creditor", "受益人": "creditor", "银行": "bank", "銀行": "bank", "开户行": "bank", "地址": "address",
    "电话": "phone", "手机": "mobile", "邮箱": "email", "电子邮件": "email", "编号": "id", "号码": "id", "号": "id",
    "参考": "reference", "流水号": "reference", "备注": "remittance", "附言": "remittance", "用途": "purpose",
    "摘要": "remittance", "国家": "country", "城市": "town", "邮编": "postcode", "邮政编码": "postcode",
    "发票": "invoice", "订单": "order", "数量": "quantity", "单价": "price", "价格": "price", "税": "tax",
    "税额": "tax", "总计": "total", "合计": "total", "总额": "total amount", "余额": "balance", "借方": "debit",
    "贷方": "credit", "代码": "code", "状态": "status", "类型": "type", "描述": "description", "说明": "description",
    "出生日期": "birth date", "生日": "birth date", "证件号": "id", "身份证": "id", "开始": "start", "结束": "end",
    "汇率": "rate", "费用": "charges", "手续费": "charges", "国际": "international", "代码号": "code",
}
TH = {
    "ลูกค้า": "customer", "ชื่อ": "name", "นามสกุล": "last name", "ชื่อเต็ม": "name", "จำนวนเงิน": "amount",
    "ยอดเงิน": "amount", "สกุลเงิน": "currency", "เลขที่บัญชี": "account", "เลขบัญชี": "account", "บัญชี": "account",
    "วันที่": "date", "เวลา": "time", "ธุรกรรม": "transaction", "รายการ": "transaction", "ธนาคาร": "bank",
    "ที่อยู่": "address", "โทรศัพท์": "phone", "เบอร์โทร": "phone", "มือถือ": "mobile", "อีเมล": "email",
    "อีเมล์": "email", "เลขที่": "id", "หมายเลข": "id", "รหัส": "code", "อ้างอิง": "reference", "หมายเหตุ": "remittance",
    "ประเทศ": "country", "จังหวัด": "town", "เมือง": "town", "รหัสไปรษณีย์": "postcode", "ใบแจ้งหนี้": "invoice",
    "ใบกำกับภาษี": "invoice", "คำสั่งซื้อ": "order", "จำนวน": "quantity", "ราคา": "price", "ภาษี": "tax",
    "ยอดรวม": "total", "รวม": "total", "ยอดคงเหลือ": "balance", "คงเหลือ": "balance", "ผู้จ่าย": "debtor",
    "ผู้โอน": "debtor", "ผู้รับเงิน": "creditor", "ผู้รับ": "creditor", "ผู้รับโอน": "creditor", "สถานะ": "status",
    "ประเภท": "type", "รายละเอียด": "description", "วันเกิด": "birth date", "บัตรประชาชน": "id", "ค่าธรรมเนียม": "charges",
}
AR = {
    "عميل": "customer", "زبون": "customer", "اسم": "name", "الاسم": "name", "مبلغ": "amount", "قيمة": "amount",
    "عملة": "currency", "رقم": "id", "حساب": "account", "ايبان": "account", "آيبان": "account", "تاريخ": "date",
    "وقت": "time", "معاملة": "transaction", "عملية": "transaction", "بنك": "bank", "مصرف": "bank", "عنوان": "address",
    "هاتف": "phone", "جوال": "mobile", "بريد": "email", "الكتروني": "", "إلكتروني": "", "مرجع": "reference",
    "ملاحظات": "remittance", "بيان": "remittance", "وصف": "description", "دولة": "country", "بلد": "country",
    "مدينة": "town", "رمز": "code", "بريدي": "postcode", "فاتورة": "invoice", "طلب": "order", "كمية": "quantity",
    "سعر": "price", "ضريبة": "tax", "اجمالي": "total", "إجمالي": "total", "مجموع": "total", "رصيد": "balance",
    "دافع": "debtor", "مرسل": "debtor", "محول": "debtor", "مستفيد": "creditor", "مستلم": "creditor",
    "حالة": "status", "نوع": "type", "ميلاد": "birth", "هوية": "id", "رسوم": "charges", "سويفت": "bic",
}
EL = {                      # stems, without accents, lower case
    "πελατ": "customer", "ονομ": "name", "επωνυμ": "last name", "ποσ": "amount", "νομισμ": "currency",
    "λογαριασμ": "account", "αριθμ": "id", "ημερομην": "date", "ωρα": "time", "συναλλαγ": "transaction",
    "τραπεζ": "bank", "διευθυνσ": "address", "τηλεφων": "phone", "κινητ": "mobile", "email": "email",
    "αναφορ": "reference", "αιτιολογ": "remittance", "χωρ": "country", "πολ": "town", "ταχυδρομικ": "postcode",
    "τκ": "postcode", "τιμολογ": "invoice", "παραγγελ": "order", "ποσοτητ": "quantity", "τιμ": "price",
    "φορ": "tax", "φπα": "tax", "συνολ": "total", "υπολοιπ": "balance", "πληρωτ": "debtor", "εντολε": "debtor",
    "δικαιουχ": "creditor", "κωδικ": "code", "κατασταση": "status", "τυπ": "type", "περιγραφ": "description",
    "γεννησ": "birth", "ταυτοτητ": "id", "χρεωσ": "debit", "πιστωσ": "credit", "προμηθει": "charges",
}
FR = {
    "client": "customer", "nom": "name", "prenom": "first name", "raisonsociale": "name", "montant": "amount",
    "devise": "currency", "monnaie": "currency", "compte": "account", "numero": "id", "num": "id", "no": "id",
    "date": "date", "heure": "time", "operation": "transaction", "banque": "bank", "adresse": "address",
    "telephone": "phone", "tel": "phone", "portable": "mobile", "courriel": "email", "mel": "email",
    "reference": "reference", "libelle": "remittance", "motif": "remittance", "pays": "country", "ville": "town",
    "postal": "postcode", "cp": "postcode", "facture": "invoice", "commande": "order", "quantite": "quantity",
    "prix": "price", "taxe": "tax", "tva": "tax", "ttc": "total", "ht": "", "total": "total", "solde": "balance",
    "payeur": "debtor", "debiteur": "debtor", "donneur": "debtor", "ordre": "", "beneficiaire": "creditor",
    "crediteur": "creditor", "creancier": "creditor", "statut": "status", "etat": "status", "naissance": "birth",
    "frais": "charges", "debit": "debit", "credit": "credit", "virement": "transfer", "emetteur": "sender",
    "destinataire": "receiver", "echeance": "due date", "valeur": "value",
}
_ZH_KEYS = sorted(ZH, key=len, reverse=True)
_TH_KEYS = sorted(TH, key=len, reverse=True)
_EL_KEYS = sorted(EL, key=len, reverse=True)


def _plain(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", s) if not unicodedata.combining(c) or
                   "\u0e00" <= c <= "\u0e7f").casefold()


def _greedy(s: str, keys: list[str], table: dict) -> list[str]:
    out, i = [], 0
    while i < len(s):
        hit = next((k for k in keys if s.startswith(k, i)), None)
        if hit:
            out += table[hit].split()
            i += len(hit)
        else:
            i += 1
    return out


def words(seg: str) -> list[str] | None:
    """English words for a field name in one of the five languages, or None when it isn't one (or nothing in it
    is known)."""
    s = unicodedata.normalize("NFC", seg)
    if re.search(r"[\u3400-\u9fff\uf900-\ufaff]", s):
        out = _greedy(re.sub(r"[^\u3400-\u9fff\uf900-\ufaff]", "", _traditional(s)), _ZH_KEYS, ZH)
    elif re.search(r"[\u0e00-\u0e7f]", s):
        out = _greedy(re.sub(r"[^\u0e00-\u0e7f]", "", s), _TH_KEYS, TH)
    elif re.search(r"[\u0600-\u06ff]", s):
        out = []
        for w in re.split(r"[^\u0600-\u06ff]+", s.replace("ـ", "")):
            if not w:
                continue
            w2 = w[2:] if w.startswith("ال") and len(w) > 3 else w
            w2 = w2.replace("ة", "ة")
            out += (AR.get(w) or AR.get(w2) or "").split()
    elif re.search(r"[\u0370-\u03ff\u1f00-\u1fff]", s):
        out = []
        for w in re.split(r"[\W_]+", _plain(s)):
            hit = next((k for k in _EL_KEYS if w.startswith(k)), None) if w else None
            if hit:
                out += EL[hit].split()
    elif not s.isascii():                     # French with accents: Numéro, Référence, Prénom, Échéance
        out = []
        for w in re.findall(r"[A-Z]?[^\W\d_A-Z]+|[A-Z]+(?![a-z])", s):
            out += FR.get(_plain(w), "").split()
    else:
        return None
    return [w for w in out if w] or None


def french(word: str) -> str | None:
    """English for one lower-case ASCII word of a French field name (nom → name, montant → amount)."""
    return FR.get(word)


_T2S = None


def _traditional(s: str) -> str:
    """Traditional characters as Simplified so one dictionary serves both (帳戶 → 帐户)."""
    global _T2S
    if _T2S is None:
        try:
            import opencc
            _T2S = opencc.OpenCC("t2s").convert
        except Exception:  # noqa: BLE001
            _T2S = lambda x: x  # noqa: E731
    return _T2S(s)
