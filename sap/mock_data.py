"""SAP Business One 모양의 테스트 데이터 만들기.

실제 회사 데이터가 아닌 가짜 데이터입니다. 열 이름과 값 형식은 SAP B1 표준(OCRD, OITM, OPOR, POR1, OPDN, PDN1, OWOR)을 따릅니다.
"""

import json
import random
from datetime import date, timedelta
from pathlib import Path

# 외주업체(협력사). 앞 12곳은 발주를 받고, 뒤 8곳은 작업지시를 받음 → 9~12번째 4곳은 둘 다 받음
VENDORS = [
    "대성정밀", "한빛전자부품", "세진금속", "우리포장", "동아케미칼", "삼우플라스틱", "신영인쇄",
    "태광산업자재", "미래소재", "정우테크", "하나라벨", "성원물산",
    "청솔생산", "백두가공", "한결OEM", "새봄제조",
]
PO_VENDORS = VENDORS[:12]
WO_VENDORS = VENDORS[8:]

ITEM_GROUPS = [
    ("RM", "원료", ["정제수", "글리세린", "에탄올", "구연산", "히알루론산", "판테놀", "향료A", "향료B", "색소 적색", "색소 청색"], "KG"),
    ("PK", "포장재", ["용기 100ml", "용기 250ml", "펌프캡", "스크류캡", "단상자 소", "단상자 대", "아웃박스", "튜브 50ml"], "EA"),
    ("LB", "라벨", ["전면라벨 A", "후면라벨 A", "전면라벨 B", "후면라벨 B", "바코드 스티커"], "EA"),
    ("SB", "반제품", ["로션 벌크", "토너 벌크", "크림 벌크", "세럼 벌크"], "KG"),
]
FG = ["수분 로션 250ml", "약산성 토너 200ml", "보습 크림 50ml", "비타민 세럼 30ml", "선크림 50ml", "클렌징폼 150ml"]
BUYERS = ["김구매", "이자재", "박조달"]


def _iso(d):
    return d.isoformat() if d else None


def generate(today: date | None = None, seed: int = 42) -> dict:
    rnd = random.Random(seed)
    today = today or date.today()
    start = today - timedelta(days=400)

    ocrd = []
    codes = {}
    for i, name in enumerate(VENDORS):
        codes[name] = f"V{1001 + i}"
        ocrd.append({
            "CardCode": codes[name], "CardName": f"(주){name}", "CardType": "S", "GroupCode": 101,
            "validFor": "Y", "frozenFor": "N", "Phone1": f"031-{rnd.randint(200, 999)}-{rnd.randint(1000, 9999)}",
            "UpdateDate": _iso(start), "UpdateTS": 90000,
        })
    # 고객(CardType C)도 섞어 둠: 동기화에서 걸러져야 함
    ocrd.append({"CardCode": "C0001", "CardName": "(주)고객상사", "CardType": "C", "GroupCode": 100,
                 "validFor": "Y", "frozenFor": "N", "UpdateDate": _iso(start), "UpdateTS": 90000})

    oitm = []
    items_by_group = {}
    for prefix, gname, names, unit in ITEM_GROUPS:
        for j, n in enumerate(names):
            code = f"{prefix}-{10001 + j}"
            spec = {"RM": "25kg/drum", "PK": "PP 백색", "LB": "아트지 90x60", "SB": "1000kg/IBC"}[prefix]
            oitm.append({"ItemCode": code, "ItemName": n, "BuyUnitMsr": unit, "U_Spec": spec,
                         "validFor": "Y", "frozenFor": "N", "UpdateDate": _iso(start), "UpdateTS": 90000})
            items_by_group.setdefault(prefix, []).append((code, n, unit))
    for j, n in enumerate(FG):
        oitm.append({"ItemCode": f"FG-{20001 + j}", "ItemName": n, "BuyUnitMsr": "EA", "U_Spec": "",
                     "validFor": "Y", "frozenFor": "N", "UpdateDate": _iso(start), "UpdateTS": 90000})

    # 외주업체마다 주로 납품하는 품목 그룹
    supplier_groups = {}
    groups = list(items_by_group)
    for i, name in enumerate(PO_VENDORS):
        supplier_groups[codes[name]] = groups[i % len(groups)]

    opor, por1 = [], []
    price_rnd, prices = random.Random(seed * 17 + 3), {}
    entry, docnum = 3000, 26000
    day = today - timedelta(days=380)
    while day <= today:
        for _ in range(rnd.choice([0, 1, 1, 2, 2, 3] if (today - day).days < 60 else [0, 0, 1, 1, 1, 2])):
            if day.weekday() >= 5:
                continue
            entry += 1
            docnum += 1
            card = rnd.choice(list(supplier_groups))
            age = (today - day).days
            due = day + timedelta(days=rnd.choice([7, 10, 14, 14, 21, 30]))
            canceled = rnd.random() < 0.03
            # 오래된 발주는 대부분 마감
            closed = not canceled and (due < today - timedelta(days=10) and rnd.random() < 0.95 or age > 120)
            lines_total = 0
            n_lines = rnd.randint(1, 5)
            picks = rnd.sample(items_by_group[supplier_groups[card]], k=min(n_lines, len(items_by_group[supplier_groups[card]])))
            for ln, (code, name, unit) in enumerate(picks):
                qty = rnd.choice([100, 200, 300, 500, 1000, 2000, 5000]) if unit == "EA" else rnd.choice([25, 50, 100, 200, 500])
                price = rnd.choice([120, 250, 380, 450, 900, 1500]) if unit == "EA" else rnd.choice([3200, 4800, 8500, 12000, 25000])
                # 업체·품목마다 단가를 유지하다 가끔 올리거나 내림 (단가변동 화면용). 위 rnd 호출 순서는 그대로 둠
                if (card, code) not in prices:
                    prices[(card, code)] = price
                elif price_rnd.random() < 0.06:
                    rate = price_rnd.choice([-0.12, -0.08, -0.05, -0.03, 0.03, 0.05, 0.07, 0.1, 0.15])
                    prices[(card, code)] = max(10, round(prices[(card, code)] * (1 + rate) / 10) * 10)
                price = prices[(card, code)]
                if closed or canceled:
                    open_qty = 0 if closed else qty
                elif due < today:
                    open_qty = rnd.choice([qty, qty, qty // 2])
                else:
                    open_qty = qty
                total = qty * price
                lines_total += total
                por1.append({
                    "DocEntry": entry, "LineNum": ln, "ItemCode": code, "Dscription": name, "Quantity": qty,
                    "OpenQty": open_qty, "Price": price, "LineTotal": total, "unitMsr": unit,
                    "ShipDate": _iso(due), "LineStatus": "C" if closed else "O",
                })
            opor.append({
                "DocEntry": entry, "DocNum": docnum, "CardCode": card,
                "CardName": next(c["CardName"] for c in ocrd if c["CardCode"] == card),
                "DocDate": _iso(day), "DocDueDate": _iso(due), "DocStatus": "C" if (closed or canceled) else "O",
                "CANCELED": "Y" if canceled else "N", "DocTotal": round(lines_total * 1.1), "DocCur": "KRW",
                "SlpName": rnd.choice(BUYERS), "Comments": "",
                "UpdateDate": _iso(min(today, due if closed else day)), "UpdateTS": rnd.randint(80000, 175959),
            })
        day += timedelta(days=1)

    owor = []
    wentry, wnum = 7000, 52000
    for k in range(45):
        wentry += 1
        wnum += 1
        startd = today - timedelta(days=rnd.randint(-10, 120))
        due = startd + timedelta(days=rnd.choice([7, 14, 21]))
        planned = rnd.choice([1000, 2000, 3000, 5000, 10000])
        if due < today - timedelta(days=7) and rnd.random() < 0.85:
            status, done = "L", planned
        elif startd > today:
            status, done = "P", 0
        else:
            status, done = "R", rnd.choice([0, planned // 4, planned // 2])
        fg = rnd.randrange(len(FG))
        owor.append({
            "DocEntry": wentry, "DocNum": wnum, "ItemCode": f"FG-{20001 + fg}", "ProdName": FG[fg],
            "PlannedQty": planned, "CmpltQty": done, "StartDate": _iso(startd), "DueDate": _iso(due),
            "Status": status, "U_Vendor": codes[WO_VENDORS[k % len(WO_VENDORS)]],
            "UpdateDate": _iso(min(today, startd)), "UpdateTS": 100000,
        })

    # 지금까지 들어온 입고: 발주 수량 - 미납 잔량 만큼, 납기일(또는 오늘)에 한 번에
    opdn, pdn1 = [], []
    gentry, gnum = 9000, 41000
    for po in opor:
        received = [ln for ln in por1 if ln["DocEntry"] == po["DocEntry"] and ln["Quantity"] > ln["OpenQty"]]
        if not received or po["CANCELED"] == "Y":
            continue
        gentry += 1
        gnum += 1
        # 업체 평가 데모용: 업체마다 늦게 들어오는 정도를 다르게 (주 RNG 순서를 바꾸지 않게 따로 뽑음)
        late_rnd = random.Random(f"{seed}-{po['DocEntry']}")
        late_rate = 0.05 + (int(po["CardCode"][1:]) % 4) * 0.08
        late = late_rnd.choice([1, 2, 3, 5, 8]) if late_rnd.random() < late_rate else 0
        d = min(today, date.fromisoformat(po["DocDueDate"]) + timedelta(days=late))
        opdn.append({"DocEntry": gentry, "DocNum": gnum, "CardCode": po["CardCode"], "DocDate": _iso(d),
                     "NumAtCard": "", "CANCELED": "N", "UpdateDate": _iso(d), "UpdateTS": 150000})
        for i, ln in enumerate(received):
            pdn1.append({"DocEntry": gentry, "LineNum": i, "BaseType": 22, "BaseEntry": po["DocEntry"],
                         "BaseLine": ln["LineNum"], "ItemCode": ln["ItemCode"], "Quantity": ln["Quantity"] - ln["OpenQty"]})

    oitt, itt1 = add_mrp_data(oitm, por1, supplier_groups, seed)
    wor1 = production_order_lines(owor)
    orpd, rpd1 = add_returns(opdn, pdn1, seed, por1, ocrd)
    oinm = add_usage(oitm, today, seed)

    return {"_meta": {"generated_for": _iso(today), "seed": seed, "note": "가짜 테스트 데이터"},
            "OCRD": ocrd, "OITM": oitm, "OPOR": opor, "POR1": por1, "OPDN": opdn, "PDN1": pdn1, "OWOR": owor,
            "OITT": oitt, "ITT1": itt1, "WOR1": wor1, "ORPD": orpd, "RPD1": rpd1, "OINM": oinm}


RETURN_BUYERS = ["-담당자 없음-", "김구매", "박자재"]  # SlpCode -1, 1, 2
RETURN_REASONS = ["외관 불량(찍힘)", "치수 불량", "수량 초과 입고", "도금 불량", "포장 파손", ""]


def add_returns(opdn, pdn1, seed, por1=(), ocrd=()):
    """구매 반품(ORPD/RPD1): 입고의 일부를 불량으로 되돌려 보냄. 업체마다 불량 정도를 다르게."""
    rnd = random.Random(seed * 17 + 3)
    why = random.Random(seed * 19 + 5)  # 비고 문구용 (위 rnd 순서를 바꾸지 않게 따로)
    po_lines = {(ln["DocEntry"], ln["LineNum"]): ln for ln in por1}
    names = {bp["CardCode"]: bp.get("CardName", "") for bp in ocrd}
    orpd, rpd1 = [], []
    entry, num = 12000, 61000
    for rec in opdn:
        rate = 0.03 + (int(rec["CardCode"][1:]) % 3) * 0.06
        if rnd.random() >= rate:
            continue
        lines = [ln for ln in pdn1 if ln["DocEntry"] == rec["DocEntry"]]
        ln = rnd.choice(lines)
        entry += 1
        num += 1
        d = date.fromisoformat(rec["DocDate"]) + timedelta(days=rnd.choice([1, 2, 3]))
        qty = max(1, round(ln["Quantity"] * rnd.choice([0.01, 0.02, 0.05, 0.1])))
        po_ln = po_lines.get((ln.get("BaseEntry"), ln.get("BaseLine")), {})
        price = po_ln.get("Price", 0)
        orpd.append({"DocEntry": entry, "DocNum": num, "CardCode": rec["CardCode"],
                     "CardName": names.get(rec["CardCode"], ""), "DocDate": _iso(d), "NumAtCard": "",
                     "Comments": why.choice(RETURN_REASONS), "DocTotal": round(qty * price), "DocCur": "KRW",
                     "SlpCode": (entry % 3) or -1, "SlpName": RETURN_BUYERS[entry % 3], "U_NAME": "이입고",
                     "CANCELED": "N", "UpdateDate": _iso(d), "UpdateTS": 120000})
        rpd1.append({"DocEntry": entry, "LineNum": 0, "ItemCode": ln["ItemCode"], "Dscription": po_ln.get("Dscription", ""),
                     "Quantity": qty, "unitMsr": po_ln.get("unitMsr", ""), "Price": price, "LineTotal": round(qty * price),
                     "BaseType": 20, "BaseEntry": rec["DocEntry"], "BaseLine": ln["LineNum"]})
    return orpd, rpd1


def add_usage(oitm, today, seed):
    """재고 거래(OINM): 구매 품목을 최근 90일 동안 꾸준히 출고(생산 출고 TransType 60)."""
    rnd = random.Random(seed * 13 + 1)
    out = []
    for it in oitm:
        if it.get("PrcrmntMtd") != "B":
            continue
        kg = it["BuyUnitMsr"] == "KG"
        daily = rnd.choice([0, 2, 5, 10, 20]) if kg else rnd.choice([0, 50, 120, 300, 800])
        it["MinLevel"] = daily * rnd.choice([0, 3, 5, 7])
        if not daily:
            continue
        for back in range(90, 0, -7):  # 일주일에 한 번 묶어서 출고
            qty = round(daily * 7 * rnd.uniform(0.6, 1.4))
            out.append({"ItemCode": it["ItemCode"], "DocDate": _iso(today - timedelta(days=back)), "TransType": 60,
                        "OutQty": qty, "InQty": 0})
    return out


# 완제품 BOM (하위품목코드, 수량). 머리 기준 수량(Qauntity)이 100인 BOM도 하나 둠
BOMS = {
    "FG-20001": (1, [("RM-10001", 0.2), ("RM-10002", 0.012), ("RM-10007", 0.001), ("PK-10002", 1), ("PK-10003", 1),
                     ("PK-10006", 1), ("LB-10001", 1), ("LB-10002", 1), ("PK-10007", 0.05), ("SB-10001", 0.25)]),
    "FG-20002": (1, [("RM-10001", 0.18), ("RM-10004", 0.002), ("PK-10002", 1), ("PK-10004", 1), ("PK-10006", 1),
                     ("LB-10003", 1), ("LB-10004", 1), ("PK-10007", 0.05), ("SB-10002", 0.2)]),
    "FG-20003": (100, [("RM-10001", 3.5), ("RM-10002", 0.5), ("RM-10005", 0.05), ("PK-10001", 100), ("PK-10004", 100),
                       ("PK-10005", 100), ("LB-10001", 100), ("LB-10005", 100), ("PK-10007", 4), ("SB-10003", 5)]),
    "FG-20004": (1, [("RM-10001", 0.02), ("RM-10006", 0.001), ("PK-10001", 1), ("PK-10003", 1), ("PK-10005", 1),
                     ("LB-10003", 1), ("LB-10005", 1), ("SB-10004", 0.03)]),
}


def add_mrp_data(oitm, por1, supplier_groups, seed):
    """품목 마스터의 재고·구매 값(기본 공급업체, MOQ, 배수, 리드타임, 최근 구매단가)과 BOM(OITT/ITT1)."""
    rnd = random.Random(seed * 31 + 5)
    vendor_by_group = {}
    for card, prefix in supplier_groups.items():
        vendor_by_group.setdefault(prefix, card)
    on_order = {}
    for ln in por1:
        if ln["LineStatus"] == "O":
            on_order[ln["ItemCode"]] = on_order.get(ln["ItemCode"], 0) + ln["OpenQty"]
    for it in oitm:
        prefix = it["ItemCode"].split("-")[0]
        it["InvntryUom"] = it["BuyUnitMsr"]
        it["OnOrder"] = on_order.get(it["ItemCode"], 0)
        if prefix == "FG":
            it.update(OnHand=rnd.choice([0, 0, 120, 500, 1500]), CardCode=None, MinOrdrQty=0, OrdrMulti=0,
                      LeadTime=0, LastPurPrc=0, PrchseItem="N", PrcrmntMtd="M")
            continue
        kg = it["BuyUnitMsr"] == "KG"
        it.update(
            OnHand=rnd.choice([0, 25, 50, 100, 300, 800]) if kg else rnd.choice([0, 500, 1000, 3000, 8000, 20000]),
            CardCode=vendor_by_group.get(prefix),
            MinOrdrQty=rnd.choice([25, 50, 100, 200]) if kg else rnd.choice([1000, 2000, 5000, 10000]),
            OrdrMulti=25 if kg else rnd.choice([0, 500, 1000]),
            LeadTime=rnd.choice([3, 5, 7, 10, 14, 21]),
            LastPurPrc=rnd.choice([3200, 4800, 8500, 12000, 25000]) if kg else rnd.choice([120, 250, 380, 450, 900, 1500]),
            PrchseItem="Y", PrcrmntMtd="M" if prefix == "SB" else "B",
        )
    oitt, itt1 = [], []
    for father, (base_qty, comps) in BOMS.items():
        oitt.append({"Code": father, "Qauntity": base_qty, "TreeType": "P"})
        for i, (code, qty) in enumerate(comps):
            itt1.append({"Father": father, "ChildNum": i, "Code": code, "Quantity": qty, "Type": 4})
    return oitt, itt1


def production_order_lines(owor):
    """생산오더 자재 목록(WOR1): BOM × 계획수량. 출고량은 완료 비율만큼 (마감은 전부, 계획은 0)."""
    wor1 = []
    for wo in owor:
        if wo["ItemCode"] not in BOMS:
            continue
        base_qty, comps = BOMS[wo["ItemCode"]]
        done = 1 if wo["Status"] == "L" else (wo["CmpltQty"] / wo["PlannedQty"] if wo["PlannedQty"] else 0)
        for i, (code, qty) in enumerate(comps):
            planned = round(wo["PlannedQty"] * qty / base_qty, 4)
            wor1.append({"DocEntry": wo["DocEntry"], "LineNum": i, "ItemCode": code, "PlannedQty": planned,
                         "IssuedQty": round(planned * done, 4), "ItemType": 4})
    return wor1


def post_receipt(data: dict, card_code: str, picks: list[tuple[int, int, float]], num_at_card: str = "",
                 today: date | None = None, ts: int = 160000) -> int:
    """SAP에서 입고(GRPO)를 하는 것처럼: OPDN/PDN1을 추가하고 발주 미납 잔량을 줄임.

    picks: [(발주 DocEntry, 줄 LineNum, 수량)]. 새 입고번호(DocNum)를 돌려줌.
    """
    today = today or date.today()
    data.setdefault("OPDN", [])
    data.setdefault("PDN1", [])
    entry = max([r["DocEntry"] for r in data["OPDN"]] or [9000]) + 1
    num = max([r["DocNum"] for r in data["OPDN"]] or [41000]) + 1
    data["OPDN"].append({"DocEntry": entry, "DocNum": num, "CardCode": card_code, "DocDate": _iso(today),
                         "NumAtCard": num_at_card, "CANCELED": "N", "UpdateDate": _iso(today), "UpdateTS": ts})
    touched = set()
    for i, (po_entry, line_num, qty) in enumerate(picks):
        data["PDN1"].append({"DocEntry": entry, "LineNum": i, "BaseType": 22, "BaseEntry": po_entry,
                             "BaseLine": line_num, "ItemCode": "", "Quantity": qty})
        for ln in data["POR1"]:
            if ln["DocEntry"] == po_entry and ln["LineNum"] == line_num:
                data["PDN1"][-1]["ItemCode"] = ln["ItemCode"]
                ln["OpenQty"] = max(0, ln["OpenQty"] - qty)
                if ln["OpenQty"] == 0:
                    ln["LineStatus"] = "C"
        touched.add(po_entry)
    for po in data["OPOR"]:
        if po["DocEntry"] in touched:
            po["UpdateDate"], po["UpdateTS"] = _iso(today), ts
            if all(ln["LineStatus"] == "C" for ln in data["POR1"] if ln["DocEntry"] == po["DocEntry"]):
                po["DocStatus"] = "C"
    return num


def cancel_po(data: dict, doc_num: int, today: date | None = None) -> None:
    """B1 구매오더 취소 흉내: CANCELED=Y, 문서·줄 닫힘, UpdateDate 갱신."""
    today = today or date.today()
    po = next(p for p in data["OPOR"] if p["DocNum"] == doc_num)
    po["CANCELED"], po["DocStatus"], po["UpdateDate"] = "Y", "C", _iso(today)
    po["UpdateTS"] = po.get("UpdateTS", 0) + 1
    for ln in data["POR1"]:
        if ln["DocEntry"] == po["DocEntry"]:
            ln["LineStatus"] = "C"


def cancel_receipt(data: dict, doc_num: int, today: date | None = None) -> None:
    """입고 취소 흉내: 원래 입고를 취소됨(Y)으로 바꾸고 미납 잔량을 되돌림."""
    today = today or date.today()
    rec = next(r for r in data["OPDN"] if r["DocNum"] == doc_num)
    rec["CANCELED"], rec["UpdateDate"] = "Y", _iso(today)
    for pl in [p for p in data["PDN1"] if p["DocEntry"] == rec["DocEntry"]]:
        for ln in data["POR1"]:
            if ln["DocEntry"] == pl["BaseEntry"] and ln["LineNum"] == pl["BaseLine"]:
                ln["OpenQty"] += pl["Quantity"]
                ln["LineStatus"] = "O"
        for po in data["OPOR"]:
            if po["DocEntry"] == pl["BaseEntry"]:
                po["DocStatus"], po["UpdateDate"] = "O", _iso(today)


def simulate_changes(data: dict, today: date | None = None, seed: int | None = None) -> list[str]:
    """SAP에서 일어날 법한 변경을 흉내 냄: 수량 변경, 새 발주, 입고로 마감."""
    rnd = random.Random(seed)
    today = today or date.today()
    ts = rnd.randint(80000, 175959)
    notes = []
    open_pos = [p for p in data["OPOR"] if p["DocStatus"] == "O" and p["CANCELED"] == "N"]

    if open_pos:
        po = rnd.choice(open_pos)
        lines = [ln for ln in data["POR1"] if ln["DocEntry"] == po["DocEntry"]]
        ln = rnd.choice(lines)
        old = ln["Quantity"]
        ln["Quantity"] = old + (100 if ln["unitMsr"] == "EA" else 25)
        ln["OpenQty"] = ln["OpenQty"] + (ln["Quantity"] - old)
        ln["LineTotal"] = ln["Quantity"] * ln["Price"]
        po["DocTotal"] = round(sum(x["LineTotal"] for x in lines) * 1.1)
        po["UpdateDate"], po["UpdateTS"] = today.isoformat(), ts
        notes.append(f"발주 {po['DocNum']} 줄 {ln['LineNum']} 수량 {old} → {ln['Quantity']}")

    if len(open_pos) > 1:
        po = rnd.choice(open_pos)
        po["DocStatus"] = "C"
        po["UpdateDate"], po["UpdateTS"] = today.isoformat(), ts
        for ln in data["POR1"]:
            if ln["DocEntry"] == po["DocEntry"]:
                ln["OpenQty"], ln["LineStatus"] = 0, "C"
        notes.append(f"발주 {po['DocNum']} 입고 완료로 마감")

    src = rnd.choice(data["OPOR"])
    new_entry = max(p["DocEntry"] for p in data["OPOR"]) + 1
    new_num = max(p["DocNum"] for p in data["OPOR"]) + 1
    due = today + timedelta(days=14)
    src_lines = [ln for ln in data["POR1"] if ln["DocEntry"] == src["DocEntry"]]
    total = 0
    for ln in src_lines:
        new = dict(ln, DocEntry=new_entry, OpenQty=ln["Quantity"], ShipDate=due.isoformat(), LineStatus="O")
        total += new["LineTotal"]
        data["POR1"].append(new)
    data["OPOR"].append(dict(src, DocEntry=new_entry, DocNum=new_num, DocDate=today.isoformat(),
                             DocDueDate=due.isoformat(), DocStatus="O", CANCELED="N",
                             DocTotal=round(total * 1.1), UpdateDate=today.isoformat(), UpdateTS=ts))
    notes.append(f"새 발주 {new_num} ({src['CardName']})")
    return notes


def save(data: dict, path: Path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


def load(path: Path) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))
