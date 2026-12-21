from concurrent.futures import (
    ThreadPoolExecutor,
    as_completed,
)
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import time

from curl_cffi import requests as cffi_requests

ROOT_DIR = Path(__file__).resolve().parent.parent
BOOTS_DB_PATH = ROOT_DIR / "data" / "boots_db.json"
RAW_IN_PATH = ROOT_DIR / "data" / "raw_candidates.json"
FILTERED_IN_PATH = (
    ROOT_DIR / "data" / "filtered_candidates.json"
)
LIVE_STOCK_PATH = ROOT_DIR / "data" / "live_stock.json"

TARGET_SIZES = [
    "220", "225", "230", "235", "240", "245", "250",
    "255", "260", "265", "270", "275", "280", "285",
    "290",
]

DEAD_PHRASES = (
    "현재 판매 중인 상품이 아닙니다",
    "판매가 종료된 상품",
    "판매종료된 상품",
    "상품을 찾을 수 없습니다",
    "존재하지 않는 상품",
    "삭제된 상품",
    "전체품절",
    "일시품절",
    "sold out",
)

FLEX_WORD_RANGES: list[
    tuple[str, tuple[int, int]]
] = [
    (r"\b(?:world\s*cup|wc|plug|rd)\b", (130, 160)),
    (r"\b(?:extra\s*hard)\b", (135, 160)),
    (
        r"\b(?:race|racing|rs|comp|expert|hard)\b",
        (115, 135),
    ),
    (r"\b(?:pro|stiff|performance)\b", (100, 125)),
    (
        r"\b(?:sport|medium|all[\s\-]*mountain)\b",
        (80, 100),
    ),
    (
        r"\b(?:soft|comfort|beginner|easy)\b",
        (50, 75),
    ),
]
SERIES_KO_ALIASES: dict[str, tuple[str, ...]] = {
    "hawx": ("호크스", "혹스", "하욱스", "호크"),
    "redster": ("레드스터", "레드시터"),
    "prime": ("프라임",),
    "ultra": ("울트라",),
    "magna": ("마그나",),
    "raptor": ("랩터", "렙터"),
    "formula": ("포뮬라", "포뮬러"),
    "edge": ("엣지", "에지"),
    "kaliber": ("칼리버",),
    "speedmachine": ("스피드머신", "스피드 머신"),
    "promachine": ("프로머신", "프로 머신"),
    "sportmachine": ("스포츠머신", "스포츠 머신"),
    "unlimited": ("언리미티드",),
    "shadow": ("섀도우", "쉐도우", "샤도우"),
    "mach1": ("마하1", "마흐1", "마하", "마흐"),
    "mach": ("마하", "마흐"),
    "cochise": ("코치스", "코치즈"),
    "hi-speed": ("하이스피드", "하이 스피드"),
    "vizion": ("비전", "비젼"),
    "alltrack": ("올트랙", "올 트랙"),
    "pure": ("퓨어",),
    "panterra": ("판테라", "팬테라"),
    "veloce": ("벨로체", "벨로세"),
    "il": ("일모로",),
    "rc4": ("알씨4", "rc4"),
    "ranger": ("레인저",),
    "recon": ("리콘",),
    "anthem": ("앤섬", "엔섬"),
    "bfc": ("비에프씨", "bfc"),
    "mindbender": ("마인드벤더",),
    "diverge": ("다이버지",),
}

STOP_TOKENS = {
    "ski", "boot", "boots", "스키", "부츠", "스키부츠",
    "남성", "여성", "공용", "알파인", "정품", "국내정품",
    "당일발송", "무료배송", "신상", "이월", "특가",
    "gw", "gripwalk", "boa",
    "98mm", "100mm", "102mm", "98", "102",
}

VOLUME_TOKENS = {"hv", "mv", "lv"}

NON_BOOT_WORDS = (
    "부츠백", "부츠가방", "스키가방", "백팩", "케이스",
    "인솔", "깔창", "스키양말", "양말", "파워스트랩",
    "히터", "건조기", "왁스", "바인딩", "스키판",
    "플레이트", "폴대", "헬멧", "고글", "장갑",
    "자켓", "팬츠", "의류", "렌탈", "대여",
)

SOLDOUT_OPTION_WORDS = (
    "품절",
    "일시품절",
    "재고없음",
    "재고 없음",
    "선택불가",
    "선택 불가",
    "판매종료",
    "sold out",
    "soldout",
    "out of stock",
    "disabled",
)

def _clean_html(text: str) -> str:
    txt = re.sub(r"<[^>]+>", " ", text or "")
    return re.sub(r"\s+", " ", txt).strip()

def _extract_volume(text: str) -> str | None:
    pat = r"(?:^|[\s\-_/()])(hv|mv|lv)(?:$|[\s\-_/()])"
    m = re.search(pat, text.lower())
    return m.group(1) if m else None

def _extract_flex_range(
    text: str,
) -> tuple[int, int] | None:
    low = text.lower()
    cleaned = re.sub(r"\b202\d\b", " ", low)
    cleaned = re.sub(r"\b2[2-9]/[2-9]\b", " ", cleaned)
    nums = []
    flex_pat = (
        r"(?:flex\s*)?\b(50|55|60|65|70|75|80|85|90|95|"
        r"100|105|110|115|120|125|130|135|140|150)\b"
        r"(?!\s*(?:mm|cm|원))"
    )
    for m in re.finditer(flex_pat, cleaned):
        nums.append(int(m.group(1)))
    if nums:
        return (min(nums), max(nums))
    for pat, rng in FLEX_WORD_RANGES:
        if re.search(pat, cleaned):
            return rng
    return None

def _is_women_text(text: str) -> bool:
    low = text.lower()
    if any(
        k in low for k in ("여성", "우먼", "women", "lady")
    ):
        return True
    if re.search(
        r"(?:^|[\s\-_/])w(?:$|[\s\-_/0-9])", low
    ):
        return True
    return False

def _tokenize_model(model_name: str) -> list[str]:
    raw = re.split(r"[\s\-_/()]+", model_name.lower())
    tokens = []
    for t in raw:
        if (
            not t
            or len(t) <= 2
            or t in STOP_TOKENS
            or t in VOLUME_TOKENS
        ):
            continue
        if re.match(r"^(?:202\d|2[2-9])$", t):
            continue
        if re.match(
            r"^(?:50|55|60|65|70|75|80|85|90|95|"
            r"100|105|110|115|120|125|130|135|140|150)$",
            t,
        ):
            continue
        tokens.append(t)
    return tokens

def _match_score(boot: dict, cand: dict) -> float:
    db_model = str(boot.get("model", ""))
    cand_title = str(cand.get("title", ""))
    cand_snip = str(cand.get("snippet", ""))
    low_title = cand_title.lower()
    full_cand = f"{cand_title} {cand_snip}".lower()

    if any(nb in low_title for nb in NON_BOOT_WORDS):
        return 0.0

    db_w = _is_women_text(db_model)
    cand_w = _is_women_text(cand_title)
    if db_w and any(
        k in low_title for k in ("남성", "men")
    ):
        return 0.0
    if not db_w and cand_w:
        return 0.0

    db_vol = _extract_volume(db_model)
    cand_vol = _extract_volume(cand_title)
    vol_bonus = 0.0
    if db_vol and cand_vol:
        if db_vol != cand_vol:
            return 0.0
        vol_bonus = 10.0

    db_flex = _extract_flex_range(db_model)
    cand_flex = _extract_flex_range(cand_title)
    flex_bonus = 10.0
    if db_flex and cand_flex:
        lo = max(db_flex[0], cand_flex[0])
        hi = min(db_flex[1], cand_flex[1])
        if lo <= hi + 5:
            flex_bonus = 25.0
        else:
            return 0.0

    tokens = _tokenize_model(db_model)
    if not tokens:
        return 0.0

    matched = 0
    for idx, tk in enumerate(tokens):
        aliases = (tk,) + SERIES_KO_ALIASES.get(tk, ())
        if any(al in full_cand for al in aliases):
            matched += 1
        elif idx == 0:
            return 0.0

    ratio = matched / len(tokens)
    if ratio < 0.45:
        return 0.0
    return round(ratio * 70.0 + flex_bonus + vol_bonus, 1)

def _match_size_tokens(chunk: str) -> list[str]:
    hits = set()
    # 1. 쉘 공용 범위 표기 (예: 260-265, 260~265, 260/265)
    for rm in re.finditer(
        r"(?<!\d)(2[2-9][05])\s*[-~/]\s*(2[2-9][05]|30[05])(?!\d)",
        chunk,
    ):
        for s in (rm.group(1), rm.group(2)):
            if s in TARGET_SIZES:
                hits.add(s)

    # 2. 소수점 cm 표기 (예: 26.5, 26.5cm, 27.0)
    for cm_m in re.finditer(
        r"(?<!\d)(2[2-9])\.(0|5)(?:\s*cm)?(?!\d)",
        chunk,
        re.I,
    ):
        mondo = f"{cm_m.group(1)}{cm_m.group(2)}"
        if mondo in TARGET_SIZES:
            hits.add(mondo)

    # 3. 일반 몬도포인트 표기 (예: 265, 265mm)
    for s in TARGET_SIZES:
        if re.search(
            rf"(?<!\d){s}(?:\s*mm)?(?!\d)", chunk, re.I
        ):
            hits.add(s)

    return sorted(hits, key=int)

def _is_soldout_context(ctx: str) -> bool:
    low = ctx.lower()
    if any(w in low for w in SOLDOUT_OPTION_WORDS):
        return True
    if re.search(
        r'"(?:issoldout|soldout|outofstock|sold_out)"\s*:\s*true',
        low,
    ):
        return True
    if re.search(
        r'"(?:stock|stockqty|stkqty|remainqty|qty|availqty)"\s*:\s*0\b',
        low,
    ):
        return True
    if re.search(
        r'"(?:useyn|saleyn|availyn)"\s*:\s*"n"',
        low,
    ):
        return True
    return False

def _get_json_object_slice(text: str, pos: int) -> str:
    """매칭된 위치가 속한 단일 JSON 객체 {...} 범위만 정확히 추출"""
    left = text.rfind("{", max(0, pos - 250), pos)
    right = text.find("}", pos, min(len(text), pos + 250))
    if left != -1 and right != -1 and left < right:
        return text[left : right + 1]
    return text[max(0, pos - 40) : min(len(text), pos + 60)]


def _parse_market_specific_sizes(
    raw_html: str, market: str
) -> set[str]:
    found = set()
    mkt = market.lower().strip()

    key_map = {
        "gmarket": (
            r'"(?:OptionText|OptionName|OptionValue|'
            r'DisplayText|Text|text|name|Value|value|'
            r'optValue|itemName)"\s*:\s*"([^"]{1,60})"'
        ),
        "auction": (
            r'"(?:OptionText|OptionName|OptionValue|'
            r'DisplayText|Text|text|name|Value|value|'
            r'optValue|itemName)"\s*:\s*"([^"]{1,60})"'
        ),
        "lotteon": (
            r'"(?:optValNm|itemNm|optNm|attrValNm|'
            r'dispOptNm)"\s*:\s*"([^"]{1,60})"'
        ),
        "emart": (
            r'"(?:uitemOptnNm\d?|optnValNm|itemNm|'
            r'optnNm)"\s*:\s*"([^"]{1,60})"'
        ),
        "coupang": (
            r'"(?:optionName|attributeValueName|name|'
            r'title)"\s*:\s*"([^"]{1,60})"'
        ),
    }

    pat = key_map.get(mkt)
    if not pat:
        return found

    for m in re.finditer(pat, raw_html):
        val = m.group(1)
        obj_ctx = _get_json_object_slice(
            raw_html, m.start()
        )
        if _is_soldout_context(obj_ctx):
            continue
        if mkt == "lotteon" and re.search(
            r'"slStatCd"\s*:\s*"(?:SOUT|END|STOP)"',
            obj_ctx,
        ):
            continue
        for sz in _match_size_tokens(val):
            found.add(sz)

    return found

def _extract_sizes_from_html(
    raw_html: str, title: str = "", market: str = ""
) -> list[str]:
    found = _parse_market_specific_sizes(raw_html, market)

    # <option> 태그 내부 옵션 추출 (비활성/품절 제외)
    opt_pat = r"<option\b([^>]*)>(.*?)</option>"
    for opt_m in re.finditer(opt_pat, raw_html, re.I | re.S):
        attrs = opt_m.group(1).lower()
        body = _clean_html(opt_m.group(2))
        if (
            "disabled" in attrs
            or "soldout" in attrs
            or _is_soldout_context(body)
        ):
            continue
        if 2 <= len(body) <= 65:
            for sz in _match_size_tokens(body):
                found.add(sz)

    # JSON/JS 배열 내 옵션 텍스트 추가 스캔 (예: "optNm":"265", "size":"26.5")
    js_opt_pat = (
        r'"(?:size|Size|SIZE|opt|Opt|option|Option|'
        r'itemName|optNm|optionName|text)"\s*:\s*"([^"]{1,50})"'
    )
    for jm in re.finditer(js_opt_pat, raw_html):
        val = jm.group(1)
        obj_ctx = _get_json_object_slice(raw_html, jm.start())
        if _is_soldout_context(obj_ctx):
            continue
        for sz in _match_size_tokens(val):
            found.add(sz)

    # 제목 자체에 사이즈가 명시된 경우 추가
    if title:
        for sz in _match_size_tokens(title):
            found.add(sz)

    # 14개 이상 한꺼번에 잡히면 본문 사이즈 조견표 오탐이므로 폐기
    if len(found) >= 14:
        return []

    return sorted(found, key=int)

def _clean_candidate_sizes(
    raw_sizes: list, title: str = ""
) -> list[str]:
    valid = set()
    for item in raw_sizes or []:
        s_item = str(item)
        if _is_soldout_context(s_item):
            continue
        for sz in _match_size_tokens(s_item):
            valid.add(sz)
    if title:
        for sz in _match_size_tokens(title):
            valid.add(sz)
    if len(valid) >= 13:
        return []
    return sorted(valid, key=int)

def _fetch_mobile_option_html(
    sess, url: str, market: str, fallback_html: str
) -> str:
    mkt = market.lower().strip()
    try:
        if mkt == "gmarket":
            gm = re.search(r"goodscode=(\d+)", url, re.I)
            if gm:
                m_url = (
                    "https://m."
                    + "gmarket.co.kr"
                    + "/vi/product/"
                    + gm.group(1)
                )
                mr = sess.get(
                    m_url, timeout=8, allow_redirects=True
                )
                if (
                    mr.status_code == 200
                    and len(mr.text) > 15000
                ):
                    return mr.text
        elif mkt == "auction":
            am = re.search(
                r"itemno=([A-Za-z0-9]+)", url, re.I
            )
            if am:
                m_url = (
                    "https://m."
                    + "auction.co.kr"
                    + "/vi/product/"
                    + am.group(1)
                )
                mr = sess.get(
                    m_url, timeout=8, allow_redirects=True
                )
                if (
                    mr.status_code == 200
                    and len(mr.text) > 15000
                ):
                    return mr.text
    except Exception:
        pass
    return fallback_html

try:
    from playwright.sync_api import sync_playwright
    HAS_PLAYWRIGHT = True
except ImportError:
    sync_playwright = None
    HAS_PLAYWRIGHT = False


def _fetch_auction_sizes_playwright(url: str, title: str) -> list[str]:
    # 1. 제목에 이미 사이즈가 명시된 상품은 브라우저 없이 즉시 추출 (0.001초)
    if title:
        title_sizes = _match_size_tokens(title)
        if title_sizes:
            return title_sizes

    if not HAS_PLAYWRIGHT or sync_playwright is None:
        return []

    found = set()
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(
                headless=True,
                args=[
                    "--disable-gpu",
                    "--no-sandbox",
                    "--disable-dev-shm-usage",
                    "--blink-settings=imagesEnabled=false",
                ],
            )
            context = browser.new_context(
                user_agent=(
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/131.0.0.0 Safari/537.36"
                ),
                locale="ko-KR",
            )
            page = context.new_page()
            page.route(
                "**/*.{png,jpg,jpeg,gif,webp,svg,woff,woff2,css,mp4}",
                lambda route: route.abort(),
            )
            # 타임아웃을 7초로 단축하고 불필요한 2초 고정 대기 제거
            page.goto(url, wait_until="domcontentloaded", timeout=7000)
            try:
                page.wait_for_selector(
                    "select, button.select-item, .item_option, [class*='option']",
                    timeout=1800,
                )
            except Exception:
                pass

            for selector in [
                "button.select-item",
                ".item_option button",
                "button:has-text('사이즈')",
            ]:
                try:
                    btn = page.locator(selector).first
                    if btn.is_visible(timeout=250):
                        btn.click(timeout=500)
                        page.wait_for_timeout(300)
                        break
                except Exception:
                    continue

            rendered_html = page.content()
            browser.close()

            for tag_m in re.finditer(
                r"<(?:option|li|a|button|span)\b([^>]*)>(.*?)</(?:option|li|a|button|span)>",
                rendered_html,
                re.I | re.S,
            ):
                attrs = tag_m.group(1).lower()
                body = _clean_html(tag_m.group(2))
                if not body or len(body) > 65:
                    continue
                if (
                    "disabled" in attrs
                    or "soldout" in attrs
                    or _is_soldout_context(body)
                ):
                    continue
                for sz in _match_size_tokens(body):
                    found.add(sz)
    except Exception:
        pass

    if len(found) >= 14:
        return []
    return sorted(found, key=int)


def _verify_live_page(cand: dict) -> dict | None:
    url = str(cand.get("url", "")).strip()
    title = str(cand.get("title", "")).strip()
    market = str(cand.get("market", "")).strip()
    mkt_low = market.lower().strip()
    base_sizes = _clean_candidate_sizes(
        cand.get("sizes") or [], title
    )
    base_price = int(cand.get("price") or 0)
    if not url.startswith("http"):
        return None

    # 옥션은 일반 HTTP 요청이 봇 챌린지로 차단되므로 Playwright 전용 처리
    if mkt_low == "auction":
        live_sizes = _fetch_auction_sizes_playwright(
            url, title
        )
        merged = live_sizes if live_sizes else base_sizes
        if 0 < base_price < 80000:
            return None
        return {
            **cand,
            "price": base_price,
            "sizes": merged,
            "verified": "playwright" if live_sizes else "fallback",
        }

    sess = cffi_requests.Session(impersonate="chrome131")
    try:
        resp = sess.get(
            url, timeout=8, allow_redirects=True
        )
        if resp.status_code == 404:
            return None
        if resp.status_code != 200:
            return {
                **cand,
                "sizes": base_sizes,
                "verified": "fallback",
            }

        raw_html = resp.text
        clean_txt = _clean_html(raw_html)
        low_txt = clean_txt.lower()
        if any(p in low_txt for p in DEAD_PHRASES):
            return None

        opt_html = _fetch_mobile_option_html(
            sess, url, market, raw_html
        )
        live_sizes = _extract_sizes_from_html(
            opt_html, title, market
        )
        merged = live_sizes if live_sizes else base_sizes

        live_price = base_price
        if live_price <= 0:
            price_pat = (
                r"([1-9]\d{2},\d{3}|[1-2],\d{3},\d{3})\s*원"
            )
            pm = re.search(
                price_pat, clean_txt[:25000]
            )
            if pm:
                live_price = int(
                    pm.group(1).replace(",", "")
                )

        if 0 < live_price < 80000:
            return None

        return {
            **cand,
            "price": live_price,
            "sizes": merged,
            "verified": "live",
        }
    except Exception:
        if 0 < base_price < 80000:
            return None
        return {
            **cand,
            "sizes": base_sizes,
            "verified": "fallback",
        }

def run_step2():
    src_path = (
        FILTERED_IN_PATH
        if FILTERED_IN_PATH.exists()
        else RAW_IN_PATH
    )
    if not src_path.exists():
        print(f"[STEP2 오류] {src_path} 파일이 없습니다.")
        return

    boots = json.loads(
        BOOTS_DB_PATH.read_text(encoding="utf-8")
    )
    raw_data = json.loads(
        src_path.read_text(encoding="utf-8")
    )
    brands_map: dict[str, list[dict]] = raw_data.get(
        "brands", {}
    )

    start_ts = time.time()
    cand_to_best: dict[
        str, tuple[int, float, dict]
    ] = {}

    for b_idx, boot in enumerate(boots):
        br = str(boot.get("brand", "")).strip()
        for c in brands_map.get(br, []):
            score = _match_score(boot, c)
            if score <= 0:
                continue
            code = c["code"]
            prev = cand_to_best.get(code)
            if not prev or score > prev[1]:
                cand_to_best[code] = (b_idx, score, c)

    total_cands = len(cand_to_best)
    print(
        "[STEP2-A] 모델 매칭 통과 후보: "
        f"{total_cands}개",
        flush=True,
    )

    verified_by_boot: dict[int, list[dict]] = {
        i: [] for i in range(len(boots))
    }
    valid_cnt = 0

    with ThreadPoolExecutor(max_workers=6) as ex:
        fut_map = {
            ex.submit(_verify_live_page, item[2]): (
                item[0],
                item[1],
            )
            for item in cand_to_best.values()
        }
        for idx, fut in enumerate(as_completed(fut_map), 1):
            b_idx, m_score = fut_map[fut]
            res = fut.result()
            if res:
                res["match_score"] = m_score
                verified_by_boot[b_idx].append(res)
                valid_cnt += 1

            if idx % 25 == 0 or idx == total_cands:
                pct = (
                    (idx / total_cands * 100)
                    if total_cands
                    else 100.0
                )
                elapsed = time.time() - start_ts
                print(
                    f"[STEP2-B 진행] {idx}/{total_cands}개 "
                    f"({pct:.1f}%) · 유효 {valid_cnt}개 "
                    f"· 경과 {elapsed:.1f}초",
                    flush=True,
                )

    total_links = 0
    matched_models = 0
    live_items: dict[str, dict] = {}

    for b_idx, boot in enumerate(boots):
        items = verified_by_boot.get(b_idx, [])
        items.sort(
            key=lambda x: (
                -x.get("match_score", 0),
                x.get("price") or 9999999,
            )
        )
        per_mkt: dict[str, int] = {}
        final_offers = []
        markets_dict = {}
        min_price = 0

        for it in items:
            mkt = it["market"]
            if per_mkt.get(mkt, 0) >= 3:
                continue
            per_mkt[mkt] = per_mkt.get(mkt, 0) + 1
            final_offers.append({
                "market": mkt,
                "title": it["title"],
                "price": it["price"],
                "url": it["url"],
                "sizes": it["sizes"],
                "match_score": it["match_score"],
            })
            if mkt not in markets_dict:
                markets_dict[mkt] = {
                    "url": it["url"],
                    "title": it["title"],
                    "price": it["price"],
                    "available_sizes": list(it["sizes"]),
                    "sizes": list(it["sizes"]),
                }
            else:
                prev_sz = markets_dict[mkt][
                    "available_sizes"
                ]
                merged_sz = sorted(
                    set(prev_sz + it["sizes"]),
                    key=int,
                )
                markets_dict[mkt][
                    "available_sizes"
                ] = merged_sz
                markets_dict[mkt]["sizes"] = merged_sz

            if it["price"] > 0 and (
                min_price == 0 or it["price"] < min_price
            ):
                min_price = it["price"]

        boot["stock_offers"] = final_offers
        boot["in_stock"] = len(final_offers) > 0
        full_name = f"{boot['brand']} {boot['model']}"
        live_items[full_name] = {
            "in_stock": len(final_offers) > 0,
            "best_keyword": f"{full_name} 스키부츠",
            "min_price": min_price,
            "markets": markets_dict,
        }

        if final_offers:
            matched_models += 1
            total_links += len(final_offers)

    BOOTS_DB_PATH.write_text(
        json.dumps(boots, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    LIVE_STOCK_PATH.write_text(
        json.dumps(
            {
                "updated_at": datetime.now(
                    timezone.utc
                ).isoformat(),
                "items": live_items,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    el = int(time.time() - start_ts)
    print(
        f"[STEP2 완료] 매칭 모델 {matched_models}/"
        f"{len(boots)}개, 총 유효 링크 {total_links}개 "
        f"(boots_db + live_stock 동기화 완료) [{el}초]"
    )

if __name__ == "__main__":
    run_step2()


