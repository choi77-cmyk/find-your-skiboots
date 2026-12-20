from datetime import datetime, timezone
import json
import os
from pathlib import Path
import random
import re
import time
import urllib.parse

from playwright.sync_api import sync_playwright
from playwright_stealth import Stealth

ROOT_DIR = Path(__file__).resolve().parent.parent
BOOTS_DB_PATH = ROOT_DIR / "data" / "boots_db.json"
RAW_OUT_PATH = ROOT_DIR / "data" / "raw_candidates.json"
PROFILE_DIR = ROOT_DIR / ".bot_stealth_profile"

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

EXCLUDE_KEYWORDS = (
    "가방", "백팩", "파우치", "인솔", "깔창", "부츠끈", "스트랩",
    "스키폴", "폴대", "헬멧", "고글", "양말", "장갑", "왁스",
    "플레이트", "바인딩", "스키판", "주니어", "아동", "유아",
    "bag", "backpack", "pole", "helmet", "goggle", "sock",
    "junior", "jr",
)


def _build_url(host: str, path: str, params: dict) -> str:
    clean_path = path if path.startswith("/") else "/" + path
    query_str = urllib.parse.urlencode(params)
    return f"https://{host}{clean_path}?{query_str}"


def _is_blocked(html: str) -> bool:
    signs = (
        "비정상적인 접근", "보안문자", "자동입력 방지",
        "Access Denied", "로봇이 아닙니다", "captcha",
    )
    low = html.lower()
    return any(s.lower() in low for s in signs)


def _is_valid_boot_title(title: str) -> bool:
    low = title.lower()
    return not any(bad in low for bad in EXCLUDE_KEYWORDS)


def _scroll_to_bottom(page, max_scrolls: int = 12):
    prev_height = 0
    same_count = 0
    for _ in range(max_scrolls):
        try:
            curr_height = page.evaluate("document.body.scrollHeight")
            page.mouse.wheel(0, random.randint(1100, 1600))
            page.wait_for_timeout(random.randint(450, 650))
            new_height = page.evaluate("document.body.scrollHeight")
            if new_height == prev_height and new_height == curr_height:
                same_count += 1
                if same_count >= 2:
                    break
            else:
                same_count = 0
            prev_height = new_height
        except Exception:
            break
def _search_market(
    page, market: str, home: str, selectors: list[str],
    query: str, regex: str, builder, max_items: int = 120
) -> list[dict]:
    try:
        if home not in page.url or market == "coupang":
            page.goto(home, wait_until="domcontentloaded", timeout=12000)
            page.wait_for_timeout(random.randint(450, 750))

        inp = None
        for sel in selectors:
            loc = page.locator(sel).first
            if loc.count() > 0 and loc.is_visible():
                inp = loc
                break

        if inp is not None:
            inp.click()
            inp.fill("")
            inp.press_sequentially(query, delay=random.randint(20, 40))
            inp.press("Enter")
            page.wait_for_load_state("domcontentloaded", timeout=12000)
            page.wait_for_timeout(650)
        elif market == "coupang":
            url = _build_url(
                "www.coupang.com", "/np/search",
                {"component": "", "q": query, "channel": "user"}
            )
            page.goto(url, wait_until="domcontentloaded", timeout=12000)
            page.wait_for_timeout(850)
        else:
            return []

        if _is_blocked(page.content()):
            print(f"  [BLOCK/{market}] '{query}' 차단 감지 건너뜀")
            return []

        _scroll_to_bottom(page, max_scrolls=12)

        raw_links = page.eval_on_selector_all(
            "a[href]",
            """els => els.map(e => {
                const imgAlt = (e.querySelector('img')?.alt || '').trim();
                const titleAttr = (e.getAttribute('title') || '').trim();
                const ownTxt = (e.innerText || '').trim();
                const cardTxt = (
                    e.closest('li, div[class*="item"]')?.innerText || ''
                ).trim();
                let picked = ownTxt;
                if (picked.length < 5 || picked.includes('원')) {
                    if (imgAlt.length >= 5) picked = imgAlt;
                    else if (titleAttr.length >= 5) picked = titleAttr;
                }
                return { href: e.href || '', bestTitle: picked, cardTxt };
            })"""
        )
    except Exception:
        return []

    results: list[dict] = []
    seen: set[str] = set()
    for row in raw_links:
        m = re.search(regex, row.get("href", ""), re.IGNORECASE)
        if not m:
            continue
        code = m.group(1).upper()
        if code in seen:
            continue

        title = re.sub(r"\s+", " ", row.get("bestTitle", "")).strip()
        card = re.sub(r"\s+", " ", row.get("cardTxt", "")).strip()
        if len(title) < 5:
            title = card[:100]
        if len(title) < 5 or not _is_valid_boot_title(title):
            continue

        seen.add(code)
        pm = re.search(r"([\d,]{5,9})\s*원", card or title)
        price = int(pm.group(1).replace(",", "")) if pm else 0
        sizes = [
            s for s in TARGET_SIZES
            if re.search(rf"(?<!\d){s}(?!\d)", title)
        ]
        results.append({
            "market": market,
            "code": f"{market}:{code}",
            "url": builder(code),
            "title": title[:120],
            "price": price,
            "sizes": sizes,
        })
        if len(results) >= max_items:
            break
    return results


def run_step1():
    boots = json.loads(BOOTS_DB_PATH.read_text(encoding="utf-8"))
    brands: list[str] = []
    for b in boots:
        br = str(b.get("brand", "")).strip()
        if br and "salomon" not in br.lower() and br not in brands:
            brands.append(br)

    is_ci = bool(os.getenv("CI"))
    PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    launch_kwargs = {
        "user_data_dir": str(PROFILE_DIR),
        "headless": is_ci,
        "locale": "ko-KR",
        "timezone_id": "Asia/Seoul",
        "viewport": {"width": 1366, "height": 900},
        "args": ["--disable-blink-features=AutomationControlled"],
    }
    if not is_ci:
        launch_kwargs["channel"] = "chrome"

    markets_cfg = [
        (
            "gmarket", "https://gmarket.co.kr",
            ['input[name="keyword"]', 'input[title*="검색"]'],
            r"goodscode=(\d{8,12})",
            lambda c: _build_url(
                "item.gmarket.co.kr", "/Item", {"goodscode": c}
            ),
        ),
        (
            "auction", "https://auction.co.kr",
            ['input[name="keyword"]', "#txtKeyword", "input[type='text']"],
            r"itemno=([A-Z0-9]{8,12})",
            lambda c: _build_url(
                "itempage3.auction.co.kr", "/DetailView.aspx", {"itemno": c}
            ),
        ),
        (
            "emart", "https://ssg.com",
            ["#ssg-query", 'input[name="query"]'],
            r"itemId=(\d{10,15})",
            lambda c: _build_url(
                "https://ssg.com", "/item/itemView.ssg", {"itemId": c}
            ),
        ),
        (
            "coupang", "https://www.coupang.com",
            ['input[name="q"]', 'input[type="search"]'],
            r"/vp/products/(\d{6,14})",
            lambda c: f"https://coupang.com{c}",
        ),
    ]

    all_by_brand: dict[str, list[dict]] = {}
    start_ts = time.time()

    with Stealth().use_sync(sync_playwright()) as p:
        try:
            ctx = p.chromium.launch_persistent_context(**launch_kwargs)
        except Exception:
            launch_kwargs.pop("channel", None)
            ctx = p.chromium.launch_persistent_context(**launch_kwargs)

        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        for idx, br_en in enumerate(brands, 1):
            br_ko = BRAND_KO_MAP.get(br_en, br_en)
            queries = [f"{br_ko} 스키부츠"]
            if br_en.lower() != br_ko.lower():
                queries.append(f"{br_en} 스키부츠")

            pool: list[dict] = []
            seen_codes: set[str] = set()
            for m_name, home, sels, rx, bld in markets_cfg:
                for q in queries:
                    items = _search_market(
                        page, m_name, home, sels, q, rx, bld, max_items=120
                    )
                    for it in items:
                        if it["code"] not in seen_codes:
                            seen_codes.add(it["code"])
                            pool.append(it)

            all_by_brand[br_en] = pool
            print(
                f"[STEP1 {idx}/{len(brands)}] {br_en}({br_ko}) -> "
                f"순수 후보 {len(pool)}개 ({int(time.time()-start_ts)}초)"
            )
        ctx.close()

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
