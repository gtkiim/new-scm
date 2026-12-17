"""위쪽 메뉴 막대, 경로 표시(HOME › 발주관리 › 발주조회), 열린 화면 탭에 쓰는 메뉴 구조."""

from django.urls import reverse


def _item(key, label, url_name, match, show=True):
    return {"key": key, "label": label, "url": reverse(url_name), "match": match, "show": show}


def build(user):
    v, p, a = user.is_vendor, user.is_purchaser, user.is_scm_admin
    work = v or p
    groups = [
        {"label": "발주관리", "show": work, "items": [
            _item("po", "발주조회", "orders:po_list", [("orders", "po_")]),
            _item("wo", "작업지시", "orders:wo_list", [("orders", "wo_list")]),
        ]},
        {"label": "납품관리", "show": work, "items": [
            _item("dn_new", "납품서 생성", "deliveries:create", [("deliveries", "create")], show=v),
            _item("dn", "납품서 조회/출력", "deliveries:list", [("deliveries", "")]),
            _item("returns", "반품확인", "deliveries:returns", [("deliveries", "return")], show=p),
        ]},
        {"label": "품질관리", "show": work, "items": [
            _item("ncr", "시정조치(NCR)", "quality:ncr_list", [("quality", "ncr_")]),
            _item("ncr_new", "NCR 발행", "quality:ncr_create", [("quality", "ncr_create")], show=p),
        ]},
        {"label": "견적문의", "show": work, "items": [
            _item("rfq", "견적문의 조회", "quotes:rfq_list", [("quotes", "")]),
            _item("rfq_new", "견적문의 등록", "quotes:rfq_create", [("quotes", "rfq_create")], show=p),
        ]},
        {"label": "구매분석", "show": p, "items": [
            _item("spend", "업체별 구매금액", "analysis:spend", [("analysis", "spend")]),
            _item("prices", "단가변동", "analysis:prices", [("analysis", "prices")]),
            _item("eval", "업체 평가", "evaluation:list", [("evaluation", "")]),
        ]},
        {"label": "구매 MRP", "show": p or a, "items": [
            _item("mrp", "구매 MRP 조회", "mrp:plan_list", [("mrp", "plan_")]),
            _item("mrp_new", "구매 MRP 등록", "mrp:plan_create", [("mrp", "plan_create")]),
            _item("auto", "자동 발주 제안", "mrp:auto_list", [("mrp", "auto_")]),
        ]},
        {"label": "생산 MRP", "show": p or a, "items": [
            _item("pmrp", "생산품목번호 MRP 조회", "mrp:prod_list", [("mrp", "prod_")]),
            _item("pmrp_new", "생산품목번호 MRP 등록", "mrp:prod_create", [("mrp", "prod_create")]),
            _item("omrp", "생산오더번호 MRP 조회", "mrp:word_list", [("mrp", "word_")]),
            _item("omrp_new", "생산오더번호 MRP 등록", "mrp:word_create", [("mrp", "word_create")]),
        ]},
        {"label": "조립가능", "show": p or a, "items": [
            _item("asm", "조립가능 조회", "mrp:asm_list", [("mrp", "asm_")]),
            _item("asm_kinds", "품종 리스트", "mrp:asm_kinds", [("mrp", "asm_kinds")]),
        ]},
        {"label": "생산실적", "show": p or a, "items": [
            _item("prod_results", "생산실적", "production:results", [("production", "results"), ("production", "order_check")]),
            _item("prod_sequence", "가공생산순서", "production:sequence", [("production", "sequence")]),
        ]},
        {"label": "시스템관리", "show": a, "items": [
            _item("users", "사용자", "accounts:user_list", [("accounts", "user_")]),
            _item("logins", "접속 기록", "accounts:login_history", [("accounts", "login_history")]),
            _item("sync", "연동 상태", "dashboard:sync_status", [("dashboard", "sync_")]),
        ]},
    ]
    out = []
    for g in groups:
        items = [i for i in g["items"] if i["show"]]
        if g["show"] and items:
            out.append({"label": g["label"], "items": items, "url": items[0]["url"]})
    return out


def current(menu, match):
    """지금 화면의 (메뉴 묶음, 메뉴 항목). 해당 없으면 (None, None)."""
    if match is None:
        return None, None
    ns, name = match.namespace, match.url_name or ""
    best = (None, None, -1)
    for g in menu:
        for it in g["items"]:
            for m_ns, prefix in it["match"]:
                if ns == m_ns and name.startswith(prefix) and len(prefix) > best[2]:
                    best = (g, it, len(prefix))
    return best[0], best[1]


def context(request):
    user = getattr(request, "user", None)
    if not user or not user.is_authenticated:
        return {}
    menu = build(user)
    group, item = current(menu, getattr(request, "resolver_match", None))
    ctx = {"MENU": menu, "MENU_GROUP": group, "MENU_ITEM": item}
    if user.is_purchaser or user.is_scm_admin:  # 생산오더 불일치 (동기화 때 남긴 결과만 읽음)
        from django.conf import settings

        if settings.MES_ORDER_CHECK:
            from production.ordercheck import latest

            chk = latest()
            ctx["ORDER_MISMATCH"] = chk.mismatch_count if chk and chk.mismatch else 0
    return ctx
