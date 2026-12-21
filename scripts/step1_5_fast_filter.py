import asyncio
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import time

from playwright.async_api import async_playwright

ROOT_DIR = Path(__file__).resolve().parent.parent
RAW_IN_PATH = ROOT_DIR / "data" / "raw_candidates.json"
FILTERED_OUT_PATH = (
    ROOT_DIR / "data" / "filtered_candidates.json"
)

CONCURRENCY_LIMIT = 8
MAX_PER_MARKET = 60
MAX_PER_BRAND = 240

BRAND_ALIASES = {
    "Atomic": ("atomic", "아토믹"),
    "Head": ("head", "헤드"),
    "Nordica": ("nordica", "노르디카"),
    "Lange": ("lange", "랑게", "랭"),
    "Tecnica": ("tecnica", "테크니카", "테니카"),
    "Rossignol": ("rossignol", "로시뇰", "로시놀"),
    "Dalbello": ("dalbello", "달벨로"),
    "Fischer": ("fischer", "피셔"),
    "K2": ("k2", "케이투"),
}

SERIES_KEYWORDS = {
    "Atomic": (
        "hawx", "호크스", "혹스", "하욱스",
        "redster", "레드스터", "ultra", "울트라",
        "prime", "프라임", "magna", "마그나",
    ),
    "Head": (
        "formula", "포뮬라", "포뮬러",
        "edge", "엣지", "에지", "raptor", "랩터",
        "kaliber", "칼리버", "vector", "벡터",
        "advant", "어드밴트", "next", "넥스트",
    ),
    "Nordica": (
        "promachine", "프로머신",
        "speedmachine", "스피드머신",
        "sportmachine", "스포츠머신",
        "dobermann", "도베르만", "hf",
        "cruise", "크루즈", "unlimited", "언리미티드",
    ),
    "Lange": (
        "shadow", "섀도우", "쉐도우", "샤도우", "세도우",
        "rs", "알에스", "rx", "알엑스", "lx", "엘엑스",
        "xt3", "xt", "엑스티", "concept", "컨셉", "콘셉트",
        "starlett", "스탈렛", "스타렛", "world", "월드컵",
    ),
    "Tecnica": (
        "mach1", "마하1", "마흐1", "mach", "마하", "마흐",
        "cochise", "코치스", "ten.2", "텐2",
    ),
    "Rossignol": (
        "hi-speed", "하이스피드", "vizion", "비전", "비젼",
        "speed", "스피드", "pure", "퓨어",
        "alltrack", "올트랙", "hero", "히어로",
    ),
    "Dalbello": (
        "drs", "veloce", "벨로체", "panterra", "판테라",
        "cabrio", "카브리오", "aspire", "어스파이어",
        "il moro", "일모로", "ds", "ax",
    ),
    "Fischer": (
        "rc4", "curv", "커브", "rc one", "rc원",
        "podium", "포디움", "ranger", "레인저",
        "cruzar", "크루자", "soma", "소마",
    ),
    "K2": (
        "recon", "리콘", "bfc", "mindbender", "마인드벤더",
        "method", "메소드", "anthem", "앤섬",
        "revolve", "리볼브", "diverge", "다이버지",
    ),
}

ACCESSORY_NOISE = (
    "부츠백", "부츠 백", "부츠가방", "부츠 가방",
    "스키가방", "스키 가방", "백팩", "인솔", "깔창",
    "힐패드", "토패드", "스키폴", "스키양말", "보호대",
    "헬멧", "고글", "장갑", "워머", "건조기", "왁스",
)

HARD_DEAD_PHRASES = (
    "현재 판매 중인 상품이 아닙니다",
    "현재 판매중인 상품이 아닙니다",
    "판매가 종료된 상품",
    "판매종료된 상품",
    "상품을 찾을 수 없습니다",
    "존재하지 않는 상품",
    "삭제된 상품",
    "페이지를 찾을 수 없습니다",
    "요청하신 페이지를 찾을 수 없습니다",
    "품절된 상품입니다",
)

MONDO_SIZES = [
    "220", "225", "230", "235", "240", "245",
    "250", "255", "260", "265", "270", "275",
    "280", "285", "290",
]

HOME_URLS = {
    "https://coupang.com",
    "https://coupang.com",
    "https://ssg.com",
    "https://ssg.com",
    "https://lotteon.com",
    "https://lotteon.com",
    "https://gmarket.co.kr",
    "https://gmarket.co.kr",
    "https://auction.co.kr",
    "https://auction.co.kr",
}


def _pre_score_candidate(brand_en: str, item: dict) -> int:
    title = str(item.get("title", "")).lower()
    snippet = str(item.get("snippet", "")).lower()
    text = f"{title} {snippet}"

    aliases = BRAND_ALIASES.get(brand_en, (brand_en.lower(),))
    if not any(a in text for a in aliases):
        return 0

    if any(n in title for n in ACCESSORY_NOISE):
        if "부츠" not in title and "boot" not in title:
            return 0
        if any(
            bag in title
            for bag in ("부츠백", "부츠 가방", "부츠가방", "백팩")
        ):
            return 0

    score = 15
    s_keys = SERIES_KEYWORDS.get(brand_en, ())
    if any(sk in text for sk in s_keys):
        score += 30

    flex_pat = (
        r"(?<!\d)(?:50|55|60|65|70|75|80|85|90|95|"
        r"100|105|110|115|120|125|130|135|140)(?!\d)"
    )
    if re.search(flex_pat, text):
        score += 20

    boot_hints = (
        "모음", "스키부츠", "스키 부츠", "ski boot",
        "gw", "gripwalk", "boa", "보아", "mv", "lv", "hv",
    )
    if any(w in text for w in boot_hints):
        score += 15

    if item.get("price", 0) >= 80000:
        score += 10
    if item.get("sizes"):
        score += 10
    return score
def _parse_sizes_from_text(text: str) -> set[str]:
    found: set[str] = set()
    for sz in MONDO_SIZES:
        cm_str = f"{sz[:2]}.{sz[2]}"
        if re.search(
            rf"(?<!\d){sz}(?:\s*mm)?(?!\d)",
            text,
            re.IGNORECASE,
        ):
            found.add(sz)
        elif re.search(
            rf"(?<!\d){re.escape(cm_str)}(?:\s*cm)?(?!\d)",
            text,
            re.IGNORECASE,
        ):
            found.add(sz)
    return found


async def _extract_in_stock_mondo_sizes(
    page, title: str
) -> list[str]:
    in_stock: set[str] = set()
    opt_btns = (
        "옵션 선택", "옵션을 선택", "사이즈 선택",
        "사이즈를 선택", "선택하세요", "옵션선택",
    )
    for t_txt in opt_btns:
        try:
            sel = (
                f"button:has-text('{t_txt}'), "
                f"a:has-text('{t_txt}'), "
                f"div[role='button']:has-text('{t_txt}')"
            )
            btn = page.locator(sel).first
            if await btn.is_visible(timeout=250):
                await btn.click(timeout=500)
                await page.wait_for_timeout(250)
                break
        except Exception:
            continue

    try:
        for opt in await page.locator("select option").all():
            if await opt.get_attribute("disabled") is not None:
                continue
            txt = ((await opt.inner_text()) or "").strip()
            if not txt or any(
                bad in txt.lower()
                for bad in ("선택", "품절", "재고없음", "sold out")
            ):
                continue
            in_stock.update(_parse_sizes_from_text(txt))
    except Exception:
        pass

    if not in_stock:
        try:
            opt_sel = (
                "[role='option'], ul[class*='option'] li, "
                "div[class*='option'] li, button[class*='option'], "
                "li[class*='item_option']"
            )
            items = await page.locator(opt_sel).all()
            for el in items[:60]:
                cls = (
                    (await el.get_attribute("class")) or ""
                ).lower()
                aria_dis = (
                    (await el.get_attribute("aria-disabled"))
                    or ""
                ).lower()
                if (
                    "disabled" in cls
                    or "soldout" in cls
                    or "sold-out" in cls
                    or aria_dis == "true"
                ):
                    continue
                txt = ((await el.inner_text()) or "").strip()
                if (
                    not txt
                    or len(txt) > 80
                    or any(
                        bad in txt.lower()
                        for bad in ("품절", "재고없음", "sold out")
                    )
                ):
                    continue
                in_stock.update(_parse_sizes_from_text(txt))
        except Exception:
            pass

    if not in_stock:
        in_stock.update(_parse_sizes_from_text(title))

    return sorted(in_stock)


async def _verify_single_item(
    sem: asyncio.Semaphore, context, item: dict
) -> dict | None:
    async with sem:
        page = await context.new_page()
        try:
            resp = await page.goto(
                item["url"],
                wait_until="domcontentloaded",
                timeout=8500,
            )
            if resp and resp.status in (404, 410):
                return None

            await page.wait_for_timeout(650)
            final_url = page.url.lower().rstrip("/")
            if final_url in HOME_URLS or "/error" in final_url:
                return None

            body_text = await page.inner_text("body")
            low_text = (
                re.sub(r"\s+", " ", body_text).strip().lower()
            )
            if any(
                phrase in low_text
                for phrase in HARD_DEAD_PHRASES
            ):
                return None

            if item["market"] == "coupang":
                if len(low_text) < 200:
                    return None

                cp_dead = (
                    "일시품절",
                    "재입고 알림",
                    "품절된 옵션",
                    "판매가 중단",
                    "구매할 수 없는 상품",
                )
                buy_box = page.locator(
                    ".prod-buy, .prod-buy-blocker, "
                    ".oos-label, .prod-not-find-known"
                )
                if await buy_box.count() > 0:
                    box_txt = (
                        await buy_box.all_inner_texts()
                    )
                    joined_box = " ".join(box_txt)
                    if any(k in joined_box for k in cp_dead):
                        return None

                buy_keys = ("구매하기", "바로구매", "장바구니")
                if not any(k in low_text for k in buy_keys):
                    return None

            if item.get("price", 0) == 0:
                pm = re.search(
                    r"([\d,]{6,9})\s*원", body_text
                )
                if pm:
                    item["price"] = int(
                        pm.group(1).replace(",", "")
                    )

            real_sizes = await _extract_in_stock_mondo_sizes(
                page, item["title"]
            )
            if real_sizes:
                item["sizes"] = real_sizes

            item["url"] = page.url
            return item
        except Exception:
            return None
        finally:
            await page.close()


async def _parallel_verify_urls(
    candidates: list[dict],
) -> list[dict]:
    if not candidates:
        return []

    sem = asyncio.Semaphore(CONCURRENCY_LIMIT)
    async with async_playwright() as p:
        browser = await p.chromium.launch(
            headless=True,
            args=[
                "--disable-blink-features=AutomationControlled"
            ],
        )
        context = await browser.new_context(
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/131.0.0.0 Safari/537.36"
            ),
            locale="ko-KR",
            viewport={"width": 1280, "height": 800},
        )
        await context.route(
            "**/*",
            lambda route: route.abort()
            if route.request.resource_type
            in ("image", "media", "font", "stylesheet")
            else route.continue_(),
        )
        tasks = [
            _verify_single_item(sem, context, it)
            for it in candidates
        ]
        results = await asyncio.gather(*tasks)
        await browser.close()

    return [r for r in results if r is not None]


def run_step1_5():
    if not RAW_IN_PATH.exists():
        print(
            "[ERROR] raw_candidates.json이 없습니다. "
            "step1을 먼저 실행하세요."
        )
        return

    raw_data = json.loads(
        RAW_IN_PATH.read_text(encoding="utf-8")
    ).get("brands", {})
    filtered_by_brand: dict[str, list[dict]] = {}
    start_ts = time.time()

    for idx, (br_en, cands) in enumerate(
        raw_data.items(), 1
    ):
        scored = []
        for c in cands:
            sc = _pre_score_candidate(br_en, c)
            if sc >= 20:
                c["pre_score"] = sc
                scored.append(c)

        scored.sort(
            key=lambda x: x["pre_score"], reverse=True
        )
        selected, per_mkt = [], {}
        for item in scored:
            m = item["market"]
            if per_mkt.get(m, 0) < MAX_PER_MARKET:
                selected.append(item)
                per_mkt[m] = per_mkt.get(m, 0) + 1
            if len(selected) >= MAX_PER_BRAND:
                break

        verified = asyncio.run(
            _parallel_verify_urls(selected)
        )
        filtered_by_brand[br_en] = verified

        mkt_stat = {}
        for v in verified:
            mkt_stat[v["market"]] = (
                mkt_stat.get(v["market"], 0) + 1
            )
        stat_str = " ".join(
            f"{k}:{v}" for k, v in mkt_stat.items()
        )

        print(
            f"[STEP1.5 {idx}/{len(raw_data)}] {br_en}: "
            f"원본 {len(cands)}개 -> "
            f"병렬선별 {len(selected)}개 -> "
            f"실재고 {len(verified)}개 ({stat_str}) "
            f"[{int(time.time() - start_ts)}초]"
        )

    FILTERED_OUT_PATH.parent.mkdir(
        parents=True, exist_ok=True
    )
    FILTERED_OUT_PATH.write_text(
        json.dumps(
            {
                "filtered_at": datetime.now(
                    timezone.utc
                ).isoformat(),
                "brands": filtered_by_brand,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    print(
        f"[STEP1.5 완료] {FILTERED_OUT_PATH} 저장 완료!"
    )


if __name__ == "__main__":
    run_step1_5()
