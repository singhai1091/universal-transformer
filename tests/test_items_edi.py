"""Step 1 of closing partly-solved problems: X12, EDIFACT, TRADACOMS and HL7 v2 (syntax only)."""
import json

import pytest

from app import wizard
from app.transform import TransformError, formats, transform

X12 = """ISA*00*          *00*          *ZZ*BUYERID        *ZZ*SELLERID       *261210*1015*^*00501*000000101*0*P*>~
GS*PO*BUYERID*SELLERID*20261210*1015*101*X*005010~
ST*850*0001~
BEG*00*SA*PO-88812**20261210~
N1*ST*Northwind Store 12*92*0012~
N3*1 Orchard Road~
PO1*1*24*EA*9.95**UP*012345678905*VN*TSH-001~
PID*F****Classic Cotton Tee~
PO1*2*6*EA*12.50**UP*012345678912*VN*MUG-014~
CTT*2~
SE*9*0001~
GE*1*101~
IEA*1*000000101~
"""
LOOPS = {"loops": {"PO1": ["PID", "PO4"], "N1": ["N2", "N3", "N4"]}}

EDIFACT = """UNA:+.? '
UNB+UNOC:3+SUPPLIER01:ZZ+BUYER01:ZZ+261210:1015+00042'
UNH+1+DELFOR:D:96A:UN'
BGM+241+DS-2026-118+9'
NAD+BY+BUYER01::92++Demo Manufacturing?'s Plant?+Co'
LIN+1++PART-778:BP'
QTY+113:500:PCE'
DTM+2:20261215:102'
LIN+2++PART-912:BP'
QTY+113:120:PCE'
UNT+9+1'
UNZ+1+00042'
"""

TRADACOMS = """STX=ANA:1+5000000000000:SUPPLIER LTD+5010000000000:RETAILER PLC+261210:101500+REF001'
MHD=1+ORDERS:9'
CLO=5010000000123:12+NORTHWIND STORE 12'
ORD=PO-4471::261210'
OLD=1+5012345678900+++24+++995'
OLD=2+5012345678917+++6+++1250'
MTR=6'
END=1'
"""

HL7 = ("MSH|^~\\&|HIS|HOSP|EMR|HOSP|20261210101500||ORU^R01|MSG1|P|2.5\r"
       "PID|1||MRN-1^^^HOSP^MR||TAN^MEI LING\r"
       "OBR|1||LAB-9|HBA1C^HbA1c\r"
       "OBX|1|NM|HBA1C^HbA1c||6.1|%|4.0-5.6|H\r"
       "NTE|1||Fasting sample \\T\\ repeat \\F\\ check\r"
       "OBR|2||LAB-10|GLU^Glucose\r"
       "OBX|1|NM|GLU^Glucose||5.2|mmol/L|3.9-5.5|N\r")


def test_x12_reads_loops_and_round_trips_exactly():
    t = formats.parse(X12, "x12", LOOPS)
    tx = t["transactions"][0]
    assert t["ISA"]["ISA06"] == "BUYERID" and t["GS"]["GS06"] == "101"
    assert tx["BEG"]["BEG03"] == "PO-88812"
    assert tx["N1_loop"][0]["N3"]["N301"] == "1 Orchard Road"
    assert [x["PO1"]["PO109"] for x in tx["PO1_loop"]] == ["TSH-001", "MUG-014"]
    assert tx["PO1_loop"][0]["PID"]["PID05"] == "Classic Cotton Tee" and "PID" not in tx["PO1_loop"][1]
    assert formats.serialize(t, "x12", {}) == X12


def test_x12_written_from_a_mapping_gets_trailers_and_counts():
    data = {"po": "PO-1", "lines": [{"sku": "A", "qty": 2}, {"sku": "B", "qty": 3}]}
    spec = {"source": {"format": "json"}, "target": {"format": "x12", "options": {"line_breaks": False}},
            "mapping": {"fields": [
                {"value": "00", "to": "ISA.ISA01"}, {"value": "ZZ", "to": "ISA.ISA05"}, {"value": "ME", "to": "ISA.ISA06"},
                {"value": "ZZ", "to": "ISA.ISA07"}, {"value": "YOU", "to": "ISA.ISA08"}, {"value": "261210", "to": "ISA.ISA09"},
                {"value": "1015", "to": "ISA.ISA10"}, {"value": "00501", "to": "ISA.ISA12"}, {"value": "7", "to": "ISA.ISA13"},
                {"value": "0", "to": "ISA.ISA14"}, {"value": "T", "to": "ISA.ISA15"},
                {"value": "PO", "to": "GS.GS01"}, {"value": "55", "to": "GS.GS06"},
                {"value": "850", "to": "transactions[0].ST.ST01"}, {"value": "0001", "to": "transactions[0].ST.ST02"},
                {"from": "po", "to": "transactions[0].BEG.BEG03"},
                {"from": "lines[*].qty", "to": "transactions[0].PO1_loop[*].PO1.PO102"},
                {"from": "lines[*].sku", "to": "transactions[0].PO1_loop[*].PO1.PO107"},
            ]}}
    out = transform(json.dumps(data), spec).output
    assert out.startswith("ISA*00*          *  *          *ZZ*ME             *ZZ*YOU            *261210*1015*^*00501*000000007*0*T*>~")
    assert out.endswith("ST*850*0001~BEG***PO-1~PO1**2*****A~PO1**3*****B~SE*5*0001~GE*1*55~IEA*1*000000007~")
    assert len(out.split("~")[0]) == 105                       # ISA is fixed width
    with pytest.raises(TransformError, match="no escape character"):
        transform('{"a": "x*y"}', {"target": {"format": "x12"}, "mapping": {"fields": [
            {"value": "850", "to": "transactions[0].ST.ST01"}, {"from": "a", "to": "transactions[0].BEG.BEG03"}]}})


def test_edifact_una_release_character_composites_and_round_trip():
    t = formats.parse(EDIFACT, "edifact", {"loops": {"LIN": ["QTY", "DTM"]}})
    m = t["messages"][0]
    assert m["NAD"]["NAD04"] == "Demo Manufacturing's Plant+Co"
    assert m["NAD"]["NAD02"] == {"1": "BUYER01", "3": "92"}
    assert m["LIN_loop"][0]["QTY"]["QTY01"] == {"1": "113", "2": "500", "3": "PCE"}
    assert "DTM" not in m["LIN_loop"][1]
    assert formats.serialize(t, "edifact", {}) == EDIFACT
    custom = "UNA*|,! #UNB|UNOC*3|A|B|261210*1015|9#UNH|1|ORDERS*D*96A*UN#BGM|220|P!|1#UNT|3|1#UNZ|1|9#"
    t2 = formats.parse(custom, "edifact", {})
    assert t2["messages"][0]["BGM"]["BGM02"] == "P|1"


def test_tradacoms_round_trip():
    t = formats.parse(TRADACOMS, "tradacoms", {})
    assert t["STX"]["STX01"] == {"1": "ANA", "2": "1"}
    assert t["messages"][0]["OLD"][1]["OLD05"] == "6"
    assert formats.serialize(t, "tradacoms", {}) == TRADACOMS


def test_hl7_components_repetitions_escapes_loops():
    t = formats.parse(HL7, "hl7", {"loops": {"OBR": ["OBX", "NTE"]}})
    assert t["MSH"]["MSH_9"] == {"1": "ORU", "2": "R01"} and t["MSH"]["MSH_1"] == "|"
    assert t["PID"]["PID_5"] == {"1": "TAN", "2": "MEI LING"}
    assert [o["OBX"]["OBX_5"] for o in t["OBR_loop"]] == ["6.1", "5.2"]
    assert t["OBR_loop"][0]["NTE"]["NTE_3"] == "Fasting sample & repeat | check"
    assert formats.serialize(t, "hl7", {}) == HL7
    rep = formats.parse("MSH|^~\\&|A\rPID|1||||||||||||+65 1~+65 2\r", "hl7", {})
    assert rep["PID"]["PID_13"] == ["+65 1", "+65 2"]
    sub = formats.parse("MSH|^~\\&|A\rPID|1||X&Y^Z\r", "hl7", {})
    assert sub["PID"]["PID_3"] == {"1": {"1": "X", "2": "Y"}, "2": "Z"}
    assert formats.serialize(sub, "hl7", {}) == "MSH|^~\\&|A\rPID|1||X&Y^Z\r"


@pytest.mark.parametrize("fmt,bad,msg", [
    ("x12", "GS*PO~", "starts with a 106-character ISA"),
    ("hl7", "PID|1", "starts with MSH"),
    ("edifact", "UNB+X'12 3+Y'", "not a segment tag"),
])
def test_bad_input_gives_parse_errors(fmt, bad, msg):
    with pytest.raises(TransformError, match=msg):
        transform(bad, {"source": {"format": fmt}})


def test_wizard_recognises_segment_formats():
    assert wizard.detect_format(X12)[0] == "x12"
    assert wizard.detect_format(EDIFACT)[0] == "edifact"
    assert wizard.detect_format(TRADACOMS)[0] == "tradacoms"
    assert wizard.detect_format(HL7)[0] == "hl7"
