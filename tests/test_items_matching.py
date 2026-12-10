"""Roadmap item 4: offline smarter mapping with reasons and learning."""
import json

from app import wizard as w
from app.matching import concept, learn, score, suggest
from tests.conftest import apply_change

ISO = ('<Document><CstmrCdtTrfInitn><GrpHdr><MsgId>1</MsgId><CreDtTm>2026-01-01T00:00:00</CreDtTm></GrpHdr><PmtInf>'
       '<ReqdExctnDt><Dt>2026-01-02</Dt></ReqdExctnDt><Dbtr><Nm>x</Nm></Dbtr><DbtrAcct><Id><Othr><Id>1</Id></Othr></Id>'
       '</DbtrAcct><CdtTrfTxInf><PmtId><EndToEndId>e</EndToEndId></PmtId><Amt><InstdAmt Ccy="SGD">1</InstdAmt></Amt>'
       '<Cdtr><Nm>c</Nm></Cdtr><CdtrAcct><Id><Othr><Id>2</Id></Othr></Id></CdtrAcct><RmtInf><Ustrd>u</Ustrd></RmtInf>'
       '</CdtTrfTxInf><CdtTrfTxInf><PmtId><EndToEndId>f</EndToEndId></PmtId></CdtTrfTxInf>'
       '</PmtInf></CstmrCdtTrfInitn></Document>')
BANK = json.dumps({"batchRef": "B1", "created": "2026-01-01T00:00:00", "execDate": "2026-01-02",
                   "payer": {"fullName": "x", "accountNo": "1"},
                   "txns": [{"e2eRef": "e", "amount": 1, "currency": "SGD",
                             "payee": {"name": "c", "accountNumber": "2"}, "narrative": "u"}]})


def fields(text):
    return w.field_paths(w.parse_sample(text, *w.detect_format(text)))


def test_iso_abbreviations_and_meaning(client):
    rows = {r["to"].split("CstmrCdtTrfInitn.")[1]: r for r in suggest(fields(BANK), fields(ISO))}
    expect = {"GrpHdr.MsgId": "batchRef", "GrpHdr.CreDtTm": "created", "PmtInf.ReqdExctnDt.Dt": "execDate",
              "PmtInf.Dbtr.Nm": "payer.fullName", "PmtInf.DbtrAcct.Id.Othr.Id": "payer.accountNo",
              "PmtInf.CdtTrfTxInf[*].PmtId.EndToEndId": "txns[*].e2eRef",
              "PmtInf.CdtTrfTxInf[*].Amt.InstdAmt.@Ccy": "txns[*].currency",
              "PmtInf.CdtTrfTxInf[*].Amt.InstdAmt.#text": "txns[*].amount",
              "PmtInf.CdtTrfTxInf[*].Cdtr.Nm": "txns[*].payee.name",
              "PmtInf.CdtTrfTxInf[*].CdtrAcct.Id.Othr.Id": "txns[*].payee.accountNumber",
              "PmtInf.CdtTrfTxInf[*].RmtInf.Ustrd": "txns[*].narrative"}
    for to, frm in expect.items():
        assert rows[to]["from"] == frm, (to, rows[to])
    assert "Ustrd = remittance" in rows["PmtInf.CdtTrfTxInf[*].RmtInf.Ustrd"]["reason"]


def test_role_conflicts_are_not_matched(client):
    assert concept("Document.X.Dbtr.Nm") == {"name": 1.0, "debtor": 0.5}
    sc, reason = score({"path": "payment.creditor.name"}, {"path": "Payment.DebtorName"})
    assert sc < 0.3 and reason == "role conflict"
    sc, _ = score({"path": "txn.creditAmount"}, {"path": "Ntry.DebitAmount"})
    assert sc < 0.3


def test_learns_from_approved_integrations(client):
    src = [{"path": "zz.kundenName", "type": "text"}]
    tgt = [{"path": "Doc.Cust.Nm", "type": "text"}]
    assert suggest(src, tgt)[0]["from"] is None                   # unknown word: no match yet
    cfg = ("id: learned-demo\nname: L\ninbound: {type: http, auth: {type: none}}\nsource: {format: json}\n"
           "target: {format: xml}\nmapping:\n  fields:\n    - {from: zz.kundenName, to: Doc.Cust.Nm}\n")
    apply_change(client, "learned-demo", cfg)                     # approval teaches the matcher
    r = suggest(src, tgt)[0]
    assert r["from"] == "zz.kundenName" and "learned from approved integration 'learned-demo'" in r["reason"]
    apply_change(client, "learned-demo", delete=True)
