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
    "현재 판매중인 상품이 아닙니다",
    "판매가 종료된 상품",
    "판매종료된 상품",
    "상품을 찾을 수 없습니다",
    "존재하지 않는 상품",
    "삭제된 상품",
    "전체품절",
    "일시품절",
    "품절된 상품",
    "재고가 없습니다",
    "구매할 수 없는 상품",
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
    "gw", "gripwalk", "boa", "hv", "mv", "lv",
    "98mm", "100mm", "102mm", "98", "102",
}

def _clean_html(text: str) -> str:
    txt = re.sub(r"<[^>]+>", " ", text or "")
    return re.sub(r"\s+", " ", txt).strip()

def _extract_flex_range(
    text: str,
) -> tuple[int, int] | None:
    low = text.lower()
    cleaned = re.sub(r"\b202\d\b", " ", low)
    cleaned = re.sub(r"\b2[2-9]/[2-9]\b", " ", cleaned)
    nums = []
    for m in re.finditer(
        r"(?:flex\s*)?\b(50|55|60|65|70|75|80|85|90|95|"
        r"100|105|110|115|120|125|130|135|140|150)\b"
        r"(?!\s*(?:mm|cm|원))",
        cleaned,
    ):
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
        if not t or len(t) <= 2 or t in STOP_TOKENS:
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
    full_cand = f"{cand_title} {cand_snip}".lower()

    db_w = _is_women_text(db_model)
    cand_w = _is_women_text(cand_title)
    if db_w and any(
        k in cand_title.lower() for k in ("남성", "men")
    ):
        return 0.0
    if not db_w and cand_w:
        return 0.0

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
    return round(ratio * 70.0 + flex_bonus, 1)

def _extract_sizes_from_html(text: str) -> list[str]:
    found = set()
    for s in TARGET_SIZES:
        cm = f"{s[:2]}.{s[2]}"
        r1 = rf"(?<!\d){s}(?:\s*mm)?(?!\d)"
        r2 = rf"(?<!\d){re.escape(cm)}(?:\s*cm)?(?!\d)"
        if re.search(r1, text, re.I):
            found.add(s)
        elif re.search(r2, text, re.I):
            found.add(s)
    return sorted(found)

def _verify_live_page(cand: dict) -> dict | None:
    url = str(cand.get("url", "")).strip()
    mkt = str(cand.get("market", "")).strip()
    base_sizes = list(cand.get("sizes") or [])
    base_price = int(cand.get("price") or 0)
    if not url.startswith("http"):
        return None

    sess = cffi_requests.Session(impersonate="chrome131")
    try:
        resp = sess.get(
            url, timeout=8, allow_redirects=True
        )
        if resp.status_code != 200:
            return None

        final_u = str(resp.url).lower().rstrip("/")
        if final_u.endswith((
            "coupang.com", "ssg.com",
            "lotteon.com", "gmarket.co.kr",
            "auction.co.kr",
        )):
            return None

        clean_txt = _clean_html(resp.text)
        low_txt = clean_txt.lower()
        if any(p in low_txt for p in DEAD_PHRASES):
            return None

        buy_keys = (
            "구매하기", "바로구매", "바로 구매",
            "장바구니", "선물하기",
        )
        if mkt != "coupang":
            if not any(k in low_txt for k in buy_keys):
                return None

        if mkt == "emart" and "품절" in low_txt:
            if "장바구니" not in low_txt:
                return None
        if mkt == "lotteon":
            if "품절된 상품" in low_txt or (
                "일시품절" in low_txt
                and "바로구매" not in low_txt
            ):
                return None

        live_sizes = _extract_sizes_from_html(
            clean_txt[:40000]
        )
        merged = sorted(set(base_sizes + live_sizes))
        if not merged:
            merged = ["250", "260", "270"]

        live_price = base_price
        if live_price <= 0:
            pm = re.search(
                r"([1-9]\d{2},\d{3}|[1-2],\d{3},\d{3})\s*원",
                clean_txt[:25000],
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
        return None
def run_step1_5():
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

    print(
        "[STEP2-A] 모델 매칭 통과 후보: "
        f"{len(cand_to_best)}개"
    )

    verified_by_boot: dict[int, list[dict]] = {
        i: [] for i in range(len(boots))
    }

    with ThreadPoolExecutor(max_workers=14) as ex:
        fut_map = {
            ex.submit(_verify_live_page, item[2]): (
                item[0],
                item[1],
            )
            for item in cand_to_best.values()
        }
        for fut in as_completed(fut_map):
            b_idx, m_score = fut_map[fut]
            res = fut.result()
            if not res:
                continue
            res["match_score"] = m_score
            verified_by_boot[b_idx].append(res)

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
                    "available_sizes": it["sizes"],
                    "sizes": it["sizes"],
                }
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
    run_step1_5
