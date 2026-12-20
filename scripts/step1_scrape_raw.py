from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import time
import urllib.parse
import urllib.request

from dotenv import find_dotenv, load_dotenv

ROOT_DIR = Path(__file__).resolve().parent.parent
load_dotenv(find_dotenv() or (ROOT_DIR / ".env"))

BOOTS_DB_PATH = ROOT_DIR / "data" / "boots_db.json"
RAW_OUT_PATH = ROOT_DIR / "data" / "raw_candidates.json"

NCP_CLIENT_ID = (
    os.getenv("X_NCP_APIGW_API_KEY_ID")
    or os.getenv("NAVER_CLIENT_ID")
    or ""
).strip()
NCP_CLIENT_SECRET = (
    os.getenv("X_NCP_APIGW_API_KEY")
    or os.getenv("NAVER_CLIENT_SECRET")
    or ""
).strip()

TARGET_SIZES = [
    "240", "245", "250", "255", "260", "265", "270", "275", "280"
]

BRAND_KO_MAP = {
    "Atomic": "아토믹",
    "Head": "헤드",
    "Nordica": "노르디카",
    "Lange": "랑게",
    "Tecnica": "테크니카",
    "Rossignol": "로시뇰",
    "Dalbello": "달벨로",
    "Fischer": "피셔",
    "K2": "케이투",
}

STRICT_NON_BOOT_KEYWORDS = (
    "스키폴", "폴대", "헬멧", "고글", "양말", "장갑", "왁스",
    "스키판", "플레이트", "주니어", "아동", "유아", "키즈",
    "pole", "helmet", "goggle", "sock", "junior", "kids",
)

def _clean_html(text: str) -> str:
    txt = re.sub(r"<[^>]+>", " ", text or "")
    return re.sub(r"\s+", " ", txt).strip()

def _is_valid_boot_title(title: str) -> bool:
    low = title.lower()
    if any(bad in low for bad in STRICT_NON_BOOT_KEYWORDS):
        return False
    # '부츠' 또는 'boots' 또는 주요 시리즈명이 포함된 경우 폭넓게 허용
    return any(
        k in low
        for k in ("부츠", "boot", "hawx", "redster", "mach", "shadow", "speedmachine", "promachine", "raptor", "formula", "edge", "hero", "alltrack", "panterra", "rc4", "ranger", "recon", "bfc")
    )

def _extract_sizes(text: str) -> list[str]:
    return [
        s for s in TARGET_SIZES
        if re.search(rf"(?<!\d){s}(?!\d)", text)
    ]

def _detect_market(link: str) -> str:
    u = link.lower()
    if "coupang.com" in u:
        return "coupang"
    if "ssg.com" in u:
        return "emart"
    if "lotteon.com" in u:
        return "lotteon"
    if "gmarket.co.kr" in u:
        return "gmarket"
    if "auction.co.kr" in u:
        return "auction"
    return ""

from playwright.sync_api import sync_playwright

NCP_HOST = "naverapihub" + ".apigw.ntruss.com"
NCP_WEB_PATH = "/search/v1/webkr"
NCP_DATALAB_PATH = "/shopping/v1/categories"

DEAD_OR_SOLDOUT_PHRASES = (
    "현재 판매 중인 상품이 아닙니다",
    "현재 판매중인 상품이 아닙니다",
    "판매가 종료된 상품",
    "판매종료된 상품",
    "상품을 찾을 수 없습니다",
    "존재하지 않는 상품",
    "삭제된 상품",
    "페이지를 찾을 수 없습니다",
    "일시품절",
    "품절된 상품",
    "sold out",
)
MONDO_SIZES = [
    "220", "225", "230", "235", "240", "245",
    "250", "255", "260", "265", "270", "275", "280", "285", "290"
]

def _extract_in_stock_mondo_sizes(page, title: str) -> list[str]:
    in_stock: set[str] = set()

    # 1) 닫혀 있는 옵션 드롭다운 버튼이 있으면 클릭해서 펼치기
    trigger_texts = ("옵션 선택", "옵션을 선택", "사이즈 선택", "사이즈를 선택", "선택하세요")
    for t_txt in trigger_texts:
        try:
            btn = page.locator(f"button:has-text('{t_txt}'), a:has-text('{t_txt}'), div[role='button']:has-text('{t_txt}')").first
            if btn.is_visible(timeout=500):
                btn.click(timeout=1000)
                page.wait_for_timeout(400)
                break
        except Exception:
            continue

    # 2) <select> 내 활성화된 <option> 태그 스캔
    try:
        options = page.locator("select option").all()
        for opt in options:
            if opt.get_attribute("disabled") is not None:
                continue
            txt = (opt.inner_text() or "").strip()
            low = txt.lower()
            if not txt or any(bad in low for bad in ("선택", "품절", "재고없음", "sold out")):
                continue
            for sz in MONDO_SIZES:
                if re.search(rf"(?<!\d){sz}(?!\d)", txt):
                    in_stock.add(sz)
    except Exception:
        pass

    # 3) 커스텀 옵션 리스트(<li>, <button>, role='option') 스캔 (쿠팡·SSG·롯데온 등)
    if not in_stock:
        try:
            items = page.locator("[role='option'], ul[class*='option'] li, div[class*='option'] li, button[class*='option']").all()
            for el in items[:60]:
                cls = (el.get_attribute("class") or "").lower()
                aria_dis = (el.get_attribute("aria-disabled") or "").lower()
                if "disabled" in cls or "soldout" in cls or "sold-out" in cls or aria_dis == "true":
                    continue
                txt = (el.inner_text() or "").strip()
                low = txt.lower()
                if not txt or len(txt) > 60 or any(bad in low for bad in ("품절", "재고없음", "sold out")):
                    continue
                for sz in MONDO_SIZES:
                    if re.search(rf"(?<!\d){sz}(?!\d)", txt):
                        in_stock.add(sz)
        except Exception:
            pass

    # 4) 옵션창이 아예 없는 단일 사이즈 상품인 경우 제목에서 추출
    if not in_stock:
        for sz in MONDO_SIZES:
            if re.search(rf"(?<!\d){sz}(?!\d)", title):
                in_stock.add(sz)

    return sorted(in_stock)

def _verify_urls_with_browser(candidates: list[dict]) -> list[dict]:
    if not candidates:
        return []

    verified: list[dict] = []
    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=True,
            args=["--disable-blink-features=AutomationControlled"],
        )
        context = browser.new_context(
            user_agent=(
                "Mozilla/5.0 (Linux; Android 13; SM-S918N) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/131.0.0.0 Mobile Safari/537.36"
            ),
            locale="ko-KR",
            viewport={"width": 412, "height": 915},
            is_mobile=True,
        )
        page = context.new_page()

        for item in candidates:
            url = item["url"]
            try:
                resp = page.goto(url, wait_until="domcontentloaded", timeout=12000)
                if resp and resp.status in (404, 410):
                    continue

                page.wait_for_timeout(1000)
                final_url = page.url.lower().rstrip("/")
                if final_url in (
                    "https://coupang.com",
                    "https://coupang.com",
                    "https://ssg.com",
                    "https://ssg.com",
                    "https://lotteon.com",
                    "https://gmarket.co.kr",
                    "https://auction.co.kr",
                ):
                    continue

                body_text = page.inner_text("body")
                low_text = re.sub(r"\s+", " ", body_text).strip().lower()

                # 1) 명확한 품절·판매종료·404 문구 체크
                if any(phrase in low_text for phrase in DEAD_OR_SOLDOUT_PHRASES):
                    continue

                # 2) 쿠팡: 구매 버튼 존재 여부 확인 (단, 캡차/빈 화면일 때는 제목 스니펫 신뢰)
                if item["market"] == "coupang" and len(low_text) > 300:
                    if "현재 판매 중인 상품이 아닙니다" in low_text or "판매종료" in low_text:
                        continue
                    if not any(k in low_text for k in ("구매하기", "바로구매", "장바구니")):
                        continue

                # 3) 화면 텍스트에서 가격 보강 및 실제 구매 가능한 몬도 포인트 옵션 추출
                if item["price"] == 0:
                    pm = re.search(r"([\d,]{5,9})\s*원", body_text)
                    if pm:
                        item["price"] = int(pm.group(1).replace(",", ""))

                real_sizes = _extract_in_stock_mondo_sizes(page, item["title"])
                if real_sizes:
                    item["sizes"] = real_sizes

                verified.append(item)
            except Exception:
                continue

        browser.close()
    return verified

def _call_ncp(path: str, params: dict | None = None, body: dict | None = None) -> dict:
    if not NCP_CLIENT_ID or not NCP_CLIENT_SECRET:
        return {}

    qs = ("?" + urllib.parse.urlencode(params)) if params else ""
    url = f"https://{NCP_HOST}{path}{qs}"
    data_bytes = json.dumps(body, ensure_ascii=False).encode("utf-8") if body else None

    headers = {
        "X-NCP-APIGW-API-KEY-ID": NCP_CLIENT_ID,
        "X-NCP-APIGW-API-KEY": NCP_CLIENT_SECRET,
        "Content-Type": "application/json",
    }

    req = urllib.request.Request(url, data=data_bytes, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=12) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        err_body = err.read().decode("utf-8", errors="ignore")
        print(f"  [WARN/NCP-HTTP-{err.code}] ({path}) {err_body[:160]}")
        return {}
    except Exception as exc:
        print(f"  [WARN/NCP-API] ({path}) {exc}")
        return {}

def _fetch_ncp_web_items(query: str, trend_score: float) -> list[dict]:
    # display를 100으로 늘려 검색 결과 2배 확보
    data = _call_ncp(
        NCP_WEB_PATH,
        params={"query": query, "display": 100, "start": 1, "format": "json"},
    )
    results: list[dict] = []

    for it in data.get("items", []):
        title = _clean_html(str(it.get("title", "")))
        desc = _clean_html(str(it.get("description", "")))
        if len(title) < 5 or not _is_valid_boot_title(title):
            continue

        snippet_low = f"{title} {desc}".lower()
        if any(p in snippet_low for p in DEAD_OR_SOLDOUT_PHRASES):
            continue

        link = str(it.get("link", "")).strip()
        mkt = _detect_market(link)
        if not mkt:
            continue

        pid = hashlib.md5((link or title).encode("utf-8")).hexdigest()[:10].upper()
        combined = f"{title} {desc}"
        pm = re.search(r"([\d,]{5,9})\s*원", combined)
        price = int(pm.group(1).replace(",", "")) if pm else 0

        results.append({
            "market": mkt,
            "code": f"{mkt}:{pid}",
            "url": link,
            "title": title[:120],
            "price": price,
            "sizes": _extract_sizes(combined),
            "trend_score": round(trend_score, 1),
        })
    return results

def _fetch_brand_trend_score(br_ko: str) -> float:
    end_dt = datetime.now(timezone.utc)
    start_dt = end_dt - timedelta(days=30)
    payload = {
        "startDate": start_dt.strftime("%Y-%m-%d"),
        "endDate": end_dt.strftime("%Y-%m-%d"),
        "timeUnit": "week",
        "category": [
            {"name": "스포츠/레저", "param": ["50000029"]}
        ],
    }
    res = _call_ncp(NCP_DATALAB_PATH, body=payload)
    try:
        pts = res["results"][0]["data"]
        if pts:
            return float(pts[-1].get("ratio", 50.0))
    except Exception:
        pass
    return 50.0

def _extract_brand_series(boots: list[dict], brand_en: str) -> list[str]:
    series_counts: dict[str, int] = {}
    for b in boots:
        if str(b.get("brand", "")).strip().lower() != brand_en.lower():
            continue
        model = str(b.get("model", "")).strip()
        words = [w for w in re.split(r"[\s\-_/]+", model) if len(w) >= 3 and not w.isdigit()]
        if words:
            key = words[0]
            series_counts[key] = series_counts.get(key, 0) + 1
    # 해당 브랜드에서 가장 많은 모델을 보유한 상위 4개 시리즈 추출
    sorted_s = sorted(series_counts.items(), key=lambda x: x[1], reverse=True)
    return [s[0] for s in sorted_s[:4]]

def run_step1():
    if not NCP_CLIENT_ID or not NCP_CLIENT_SECRET:
        print("[ERROR] .env 파일에 NCP API 키가 없습니다.")
        return

    boots = json.loads(BOOTS_DB_PATH.read_text(encoding="utf-8"))
    brands: list[str] = []
    for b in boots:
        br = str(b.get("brand", "")).strip()
        if br and "salomon" not in br.lower() and br not in brands:
            brands.append(br)

    all_by_brand: dict[str, list[dict]] = {}
    start_ts = time.time()

    for idx, br_en in enumerate(brands, 1):
        br_ko = BRAND_KO_MAP.get(br_en, br_en)
        trend_score = _fetch_brand_trend_score(br_ko)
        top_series = _extract_brand_series(boots, br_en)

        queries = [
            f"{br_ko} 스키부츠 쿠팡",
            f"{br_ko} 스키부츠 이마트몰 SSG",
            f"{br_ko} 스키부츠 롯데온",
            f"{br_ko} 스키부츠 G마켓",
            f"{br_ko} 스키부츠 옥션",
            f"{br_en} 스키부츠",
        ]
        # 핵심 시리즈별 검색 쿼리 추가 (예: 아토믹 Hawx 스키부츠, 테크니카 Mach1 스키부츠)
        for ser in top_series:
            queries.append(f"{br_ko} {ser} 스키부츠")

        raw_pool: list[dict] = []
        seen_codes: set[str] = set()

        for q in queries:
            items = _fetch_ncp_web_items(q, trend_score)
            for it in items:
                if it["code"] not in seen_codes:
                    seen_codes.add(it["code"])
                    raw_pool.append(it)
            time.sleep(0.1)

        # 브랜드당 1번만 브라우저를 열어 일괄 검증 (속도 향상 + 봇 차단 방지)
        pool = _verify_urls_with_browser(raw_pool)

        mkt_counts = {
            "coupang": 0,
            "emart": 0,
            "lotteon": 0,
            "gmarket": 0,
            "auction": 0,
        }
        for it in pool:
            mkt_counts[it["market"]] += 1

        stat_str = " ".join(f"{k}:{v}" for k, v in mkt_counts.items())
        all_by_brand[br_en] = pool
        print(
            f"[STEP1 {idx}/{len(brands)}] {br_en}({br_ko}, 시리즈:{','.join(top_series)}) -> "
            f"후보 {len(raw_pool)}개 중 실재고 {len(pool)}개 ({stat_str}) [{int(time.time()-start_ts)}초]"
        )

    RAW_OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    RAW_OUT_PATH.write_text(
        json.dumps(
            {
                "scraped_at": datetime.now(timezone.utc).isoformat(),
                "brands": all_by_brand,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"[STEP1 완료] {RAW_OUT_PATH} 저장 완료!")

if __name__ == "__main__":
    run_step1()
