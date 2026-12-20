from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import time
from dotenv import find_dotenv, load_dotenv
from google import genai
from google.genai import types

ROOT_DIR = Path(__file__).resolve().parent.parent
load_dotenv(find_dotenv() or (ROOT_DIR / ".env"))

BOOTS_DB_PATH = ROOT_DIR / "data" / "boots_db.json"
RAW_IN_PATH = ROOT_DIR / "data" / "raw_candidates.json"
VERIFIED_OUT_PATH = ROOT_DIR / "data" / "live_stock.json"

GEMINI_API_KEY = (os.getenv("GEMINI_API_KEY") or "").strip()
_ai_client = genai.Client(api_key=GEMINI_API_KEY) if GEMINI_API_KEY else None

KO_TO_EN_GLOSSARY = {
    "아토믹": "Atomic", "호크스": "Hawx", "혹스": "Hawx", "레드스터": "Redster",
    "프라임": "Prime", "울트라": "Ultra", "마그나": "Magna",
    "테크니카": "Tecnica", "마흐": "Mach", "마하": "Mach", "코치스": "Cochise",
    "랑게": "Lange", "랑에": "Lange", "쉐도우": "Shadow", "섀도우": "Shadow",
    "노르디카": "Nordica", "스피드머신": "Speedmachine",
    "프로머신": "Promachine", "스포츠머신": "Sportmachine",
    "헤드": "Head", "랩터": "Raptor", "엣지": "Edge",
    "포뮬러": "Formula", "칼리버": "Kaliber",
    "로시뇰": "Rossignol", "히어로": "Hero", "올트랙": "Alltrack",
    "트랙": "Track", "퓨어": "Pure",
    "달벨로": "Dalbello", "판테라": "Panterra", "일모로": "Il Moro",
    "루포": "Lupo", "벨로체": "Veloce",
    "피셔": "Fischer", "RC4": "RC4", "레인저": "Ranger", "배큠": "Vacuum",
    "케이투": "K2", "리콘": "Recon", "마인드벤더": "Mindbender", "BFC": "BFC",
    "보아": "BOA", "더블보아": "Double BOA", "듀얼보아": "Dual BOA",
    "여성": "W", "여성용": "W", "우먼": "W", "레이디": "W",
}

def _enrich_title_with_english(title: str) -> str:
    hints: list[str] = []
    for ko, en in KO_TO_EN_GLOSSARY.items():
        if ko in title and en.lower() not in title.lower():
            hints.append(en)
    if hints:
        return f"{title} [영문힌트: {' '.join(hints)}]"
    return title

ACCESSORY_ONLY_PATTERN = re.compile(
    r"^(?!.*(스키부츠|ski\s*boot)).*(가방|백팩|파우치|인솔|깔창|부츠끈|스트랩|버클|힐패드|토패드|bag|insole|strap)",
    re.IGNORECASE,
)

def _sanitize_candidate_title(raw_title: str) -> str:
    # 1) '[당일발송]', '(정품)', '★특가★', '+ 사은품 가방 증정' 등 잡다한 수식어 제거
    t = re.sub(r"\[[^\]]*\]|\([^\)]*\)|【[^】]*】|★[^★]*★", " ", raw_title)
    t = re.split(r"\+\s*(?:부츠)?가방|\+\s*사은품|\+\s*증정|증정품\s*:", t, flags=re.IGNORECASE)[0]
    noise_words = (
        "당일발송", "당일출고", "무료배송", "국내정품", "공식수입", "정식수입",
        "병행수입", "관부가세포함", "특가", "할인", "세일", "이월", "신상",
        "남녀공용", "성인용", "알파인", "스키화", "스키장비",
    )
    for nw in noise_words:
        t = t.replace(nw, " ")
    t = re.sub(r"\s+", " ", t).strip()
    return _enrich_title_with_english(t)

def _get_active_model() -> str:
    if _ai_client is None:
        return ""

    deprecated = {"gemini-2.5-flash", "gemini-2.0-flash-exp"}
    preferred = [
        "gemini-3.1-flash-lite",
        "gemini-3-flash",
        "gemini-3-flash-preview",
        "gemini-2.5-flash-lite",
        "gemini-2.0-flash",
    ]

    candidates: list[str] = []
    try:
        available = [
            str(getattr(m, "name", "")).replace("models/", "")
            for m in _ai_client.models.list()
        ]
        for p in preferred:
            if p in available and p not in deprecated:
                candidates.append(p)
        for name in available:
            if (
                "gemini" in name
                and "flash" in name
                and name not in deprecated
                and name not in candidates
                and not any(
                    b in name
                    for b in ("embedding", "imagen", "tts", "audio", "1.5", "1.0")
                )
            ):
                candidates.append(name)
    except Exception:
        pass

    for fallback in preferred:
        if fallback not in candidates:
            candidates.append(fallback)

    for cand in candidates:
        try:
            _ai_client.models.generate_content(model=cand, contents="ok")
            return cand
        except Exception:
            continue

    return "gemini-2.5-flash-lite"

def _passes_hard_guard(boot: dict, cand_title: str) -> bool:
    model_str = str(boot.get("model", "")).lower()
    title_low = cand_title.lower()

    # 1) BOA 유무 일치 확인 (둘 중 한쪽에만 boa가 있으면 오매칭)
    model_has_boa = "boa" in model_str
    title_has_boa = "boa" in title_low or "보아" in title_low
    if model_has_boa != title_has_boa:
        return False

    # 2) 플렉스(강도) 숫자 불일치 차단 (단, 제목에 숫자가 아예 없으면 허용)
    target_flex = str(boot.get("flex", "")).strip()
    if target_flex.isdigit():
        title_nums = re.findall(r"(?<!\d)(60|65|70|75|80|85|90|95|100|105|110|115|120|125|130|135|140)(?!\d)", title_low)
        if title_nums and target_flex not in title_nums:
            return False

    # 3) 라스트 등급(Ultra vs Prime vs Magna, LV vs MV vs HV) 불일치 차단
    for group in [("ultra", "prime", "magna"), ("lv", "mv", "hv")]:
        m_tags = [t for t in group if re.search(rf"\b{t}\b", model_str)]
        t_tags = [t for t in group if re.search(rf"\b{t}\b", title_low)]
        if m_tags and t_tags and set(m_tags) != set(t_tags):
            return False

    return True
def _match_brand_with_ai(
    model_name: str,
    brand_en: str,
    brand_boots: list[dict],
    brand_candidates: list[dict],
) -> dict[str, dict]:
    if not brand_boots or _ai_client is None:
        return {}

    boots_lines = []
    boot_map: dict[str, dict] = {}
    for idx, b in enumerate(brand_boots):
        bid = str(b.get("id") or f"{brand_en}_{idx}")
        boot_map[bid] = b
        boots_lines.append(
            f"- ID: {bid} | 모델: {b.get('model')} | 플렉스: {b.get('flex')} | 라스트: {b.get('last')}"
        )

    cand_lines = []
    cand_map: dict[str, dict] = {}
    for idx, c in enumerate(brand_candidates):
        raw_t = str(c.get("title", ""))
        if ACCESSORY_ONLY_PATTERN.search(raw_t):
            continue
        cid = f"C{idx}"
        cand_map[cid] = c
        cleaned_enriched = _sanitize_candidate_title(raw_t)
        cand_lines.append(
            f"- {cid}: [{c['market']}] {cleaned_enriched} (가격:{c['price']}원, 사이즈:{','.join(c['sizes'])})"
        )

    raw_matches: dict = {}
    if cand_lines:
        prompt = f"""당신은 알파인 스키부츠 전문 데이터 매칭 엔지니어입니다.
아래 [기준 부츠 모델 목록] 각각에 대해 [쇼핑몰 판매 상품 후보] 중 실제로 같은 모델인 상품의 ID(C0, C1...)를 매칭하세요.

[매칭 판정 규칙]
1. 한·영 음차 및 표기 유연성 (적극 허용):
   - 영문 모델명과 한글 음차 표기는 동일 모델로 인정한다.
     (예: Hawx=호크스/혹스, Mach1=마흐1/마하1, Speedmachine=스피드머신, Shadow=쉐도우/섀도우, Panterra=판테라, Recon=리콘, Kaliber=칼리버)
   - 브랜드 한글/영문 혼용, 연식 표기(23/24, 24/25, 25/26, MY24, MY25 등), 색상명, 수식어 차이는 무시한다.
   - 여성용 표기(W, Women, 여성, 여성용, 우먼)는 서로 동일하게 인정한다.
2. 엄격한 구분 기준:
   - 플렉스 숫자(예: 100 vs 110 vs 120)가 다르면 매칭하지 않는다. (제목에 플렉스 숫자가 생략된 경우 시리즈명이 일치하면 허용)
   - 볼넓이/등급(Ultra vs Prime vs Magna, LV vs MV vs HV) 및 BOA 유무가 다르면 매칭하지 않는다.

[기준 부츠 모델 목록]
{chr(10).join(boots_lines)}

[쇼핑몰 판매 상품 후보]
{chr(10).join(cand_lines)}

반드시 아래 JSON 형식으로만 응답하세요 (매칭된 상품이 있는 모델만 포함):
{{"matches": {{"모델ID": ["C0", "C2"]}}}}
"""
        for attempt in range(3):
            try:
                resp = _ai_client.models.generate_content(
                    model=model_name,
                    contents=prompt,
                    config=types.GenerateContentConfig(
                        response_mime_type="application/json",
                        temperature=0.1,
                    ),
                )
                parsed = json.loads(resp.text or "{}")
                raw_matches = parsed.get("matches", {})
                break
            except Exception as exc:
                err_str = str(exc)
                if "429" in err_str and attempt < 2:
                    time.sleep(15)
                    continue
                print(f"  [AI ERR] {err_str[:140]}")
                break

    # app/main.py가 읽는 "items": {"Brand Model": {"in_stock": ..., "markets": {...}}} 형식으로 변환
    formatted_items: dict[str, dict] = {}
    for bid, b_obj in boot_map.items():
        model_key = f"{b_obj.get('brand', '').strip()} {b_obj.get('model', '').strip()}".strip()
        cids = raw_matches.get(bid, []) if isinstance(raw_matches, dict) else []

        markets_dict: dict[str, dict] = {}
        prices: list[int] = []
        for cid in cids:
            c_obj = cand_map.get(str(cid))
            if not c_obj or not _passes_hard_guard(b_obj, c_obj["title"]):
                continue
            mkt = c_obj["market"]
            price = int(c_obj.get("price") or 0)
            if price > 0:
                prices.append(price)

            # 같은 쇼핑몰에 여러 매물이 있으면 최저가(또는 첫 번째) 매물 저장
            if mkt not in markets_dict or (
                price > 0 and (markets_dict[mkt]["price"] == 0 or price < markets_dict[mkt]["price"])
            ):
                markets_dict[mkt] = {
                    "url": c_obj["url"],
                    "title": c_obj["title"],
                    "price": price,
                    "sizes": c_obj.get("sizes", []),
                    "code": c_obj.get("code", ""),
                }

        formatted_items[model_key] = {
            "in_stock": len(markets_dict) > 0,
            "best_keyword": f"{model_key} 스키부츠" if markets_dict else "",
            "min_price": min(prices) if prices else 0,
            "markets": markets_dict,
        }

    return formatted_items

def run_step2():
    if not GEMINI_API_KEY or _ai_client is None:
        print("[ERROR] .env 파일에 GEMINI_API_KEY가 없습니다.")
        return
    if not RAW_IN_PATH.exists():
        print(f"[ERROR] {RAW_IN_PATH} 파일이 없습니다. step1을 먼저 실행하세요.")
        return

    print("\n=== [2/2단계] AI 정밀 매칭 및 오매칭 하드 가드 검증 시작 ===")
    active_model = _get_active_model()
    print(f"[STEP2 시작] 사용 모델: {active_model}")

    boots = json.loads(BOOTS_DB_PATH.read_text(encoding="utf-8"))
    raw_data = json.loads(RAW_IN_PATH.read_text(encoding="utf-8"))
    brands_raw: dict[str, list[dict]] = raw_data.get("brands", {})

    boots_by_brand: dict[str, list[dict]] = {}
    for b in boots:
        br = str(b.get("brand", "")).strip()
        if br and "salomon" not in br.lower():
            boots_by_brand.setdefault(br, []).append(b)

    all_items: dict[str, dict] = {}
    total_in_stock = 0

    for br_en, b_list in boots_by_brand.items():
        c_list = brands_raw.get(br_en, [])
        brand_items = _match_brand_with_ai(active_model, br_en, b_list, c_list)
        all_items.update(brand_items)
        in_cnt = sum(1 for v in brand_items.values() if v.get("in_stock"))
        total_in_stock += in_cnt
        print(f"  -> {br_en}: {in_cnt}개 모델 실재고 매칭 완료 (후보 {len(c_list)}개 대조)")
        time.sleep(1.0)

    VERIFIED_OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    VERIFIED_OUT_PATH.write_text(
        json.dumps(
            {
                "updated_at": datetime.now(timezone.utc).isoformat(),
                "model_used": active_model,
                "total_in_stock_models": total_in_stock,
                "items": all_items,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"[STEP2 완료] 실재고 보유 모델: {total_in_stock}/{len(all_items)}개 -> {VERIFIED_OUT_PATH} 저장 완료!")

if __name__ == "__main__":
    run_step2()

