import json
from pathlib import Path
from typing import Any, Dict, List, Optional

from app.reconstruction.anatomical_analyzer import analyze_foot_anatomy

ROOT_DIR = Path(__file__).resolve().parents[2]
BOOTS_DB_PATH = ROOT_DIR / "data" / "boots_db.json"
LIVE_STOCK_PATH = ROOT_DIR / "data" / "live_stock.json"


def load_boots_database() -> List[Dict[str, Any]]:
    if not BOOTS_DB_PATH.exists():
        raise FileNotFoundError(f"부츠 데이터 파일이 없습니다: {BOOTS_DB_PATH}")
    with open(BOOTS_DB_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def _merge_stock_sources(
    all_boots: List[Dict[str, Any]]
) -> Dict[str, Dict[str, Any]]:
    """live_stock.json과 boots_db.json의 stock_offers를 통합합니다."""
    merged: Dict[str, Dict[str, Any]] = {}

    if LIVE_STOCK_PATH.exists():
        try:
            raw = json.loads(LIVE_STOCK_PATH.read_text(encoding="utf-8"))
            items = raw.get("items", {})
            for name, info in items.items():
                if isinstance(info, dict) and info.get("in_stock"):
                    merged[name] = {
                        "in_stock": True,
                        "best_keyword": info.get("best_keyword", ""),
                        "min_price": info.get("min_price", 0),
                        "markets": dict(info.get("markets", {})),
                    }
        except Exception:
            pass

    for boot in all_boots:
        full_name = f"{boot['brand']} {boot['model']}"
        offers = boot.get("stock_offers") or []
        valid_offers = [
            o for o in offers
            if isinstance(o, dict) and o.get("url")
            and float(o.get("match_score", 80)) >= 70.0
        ]
        if not valid_offers:
            continue

        entry = merged.setdefault(
            full_name,
            {
                "in_stock": True,
                "best_keyword": f"{full_name} 스키부츠",
                "min_price": 0,
                "markets": {},
            },
        )
        for off in valid_offers:
            mkt = off.get("market", "")
            if not mkt or mkt in entry["markets"]:
                continue
            price = int(off.get("price") or 0)
            sizes = off.get("sizes") or []
            entry["markets"][mkt] = {
                "url": off["url"],
                "title": off.get("title", ""),
                "price": price,
                "available_sizes": sizes,
                "sizes": sizes,
            }
            if price > 0 and (
                entry["min_price"] == 0 or price < entry["min_price"]
            ):
                entry["min_price"] = price

    return merged
def ensure_anatomy_summary(
    anatomy: Dict[str, Any],
    user_tier: str = "beginner",
) -> Dict[str, Any]:
    if (
        "equivalent_last_265" in anatomy
        and "recommended_mondopoint" in anatomy
        and "instep_class" in anatomy
    ):
        return anatomy

    gender = anatomy.get("gender", "male")
    default_mondo = 240.0 if gender == "female" else 265.0
    foot_len = float(
        anatomy.get("measured_length_mm")
        or anatomy.get("foot_length_mm")
        or (int(anatomy["shoe_size_mm"]) - 10 if anatomy.get("shoe_size_mm") else 0)
        or default_mondo
    )
    return analyze_foot_anatomy(
        foot_length_mm=foot_len,
        gender=gender,
        forefoot_width_mm=anatomy.get("forefoot_width_mm"),
        instep_height_mm=anatomy.get("instep_height_mm"),
        skill_level=user_tier,
    )


def calculate_target_flex(
    skill: str, gender: str, weight_kg: float, foot_length_mm: float
) -> float:
    male_base = {
        "quick": 82.0, "beginner": 82.0, "novice": 92.0,
        "intermediate": 102.0, "advanced": 118.0,
        "custom": 118.0, "expert": 130.0,
    }
    female_base = {
        "quick": 68.0, "beginner": 68.0, "novice": 76.0,
        "intermediate": 86.0, "advanced": 98.0,
        "custom": 98.0, "expert": 115.0,
    }
    if gender == "female":
        base = female_base.get(skill, 86.0)
        adj = (weight_kg - 56.0) * 0.45 + (foot_length_mm - 240.0) * 0.15
        return round(max(60.0, min(125.0, base + adj)), 1)

    base = male_base.get(skill, 102.0)
    adj = (weight_kg - 72.0) * 0.45 + (foot_length_mm - 265.0) * 0.15
    return round(max(70.0, min(140.0, base + adj)), 1)


def recommend_boots(
    anatomy: Dict[str, Any],
    skill_level: str,
    weight_kg: float,
    preferred_flex: Optional[int] = None,
) -> List[Dict[str, Any]]:
    all_boots = load_boots_database()
    in_stock_map = _merge_stock_sources(all_boots)
    norm = ensure_anatomy_summary(anatomy, user_tier=skill_level)

    gender = norm["gender"]
    gender_boots = [
        b for b in all_boots
        if b.get("gender") == gender
        and "salomon" not in str(b.get("brand", "")).lower()
    ]

    target_last = norm["equivalent_last_265"]
    foot_len = norm["measured_length_mm"]
    user_instep = norm["instep_class"]
    instep_mm = norm["instep_height_mm"]

    if preferred_flex is not None:
        target_flex = float(preferred_flex)
        flex_label = f"직접 선택하신 희망 강도(Flex {int(target_flex)})"
    else:
        target_flex = calculate_target_flex(skill_level, gender, weight_kg, foot_len)
        flex_label = f"체중({weight_kg}kg)·실력·발 길이에 맞춘 권장 강도(Flex {target_flex})"

    scored_list: List[Dict[str, Any]] = []
    for boot in gender_boots:
        boot_last = float(boot["last_265"])
        boot_flex = int(boot["flex"])
        boot_vol = boot["volume"]
        boot_instep = boot.get("instep", "normal")
        full_name = f"{boot['brand']} {boot['model']}"
        stock_info = in_stock_map.get(full_name)
        has_live_stock = bool(stock_info)

        last_diff = abs(boot_last - target_last)
        s_last = max(0.0, 35.0 - (last_diff * 7.5))
        r_last = {
            "title": f"발볼 너비 맞춤도 ({round(s_last, 1)}/35점)",
            "detail": (
                f"몬도 {norm['recommended_mondopoint']}mm 기준 환산 발볼({target_last}mm)과 "
                f"부츠 내부 폭({boot_last}mm, {boot_vol})의 차이가 {round(last_diff, 1)}mm로 "
                f"발 저림이나 헛돌기를 최소화합니다."
            ),
        }

        flex_diff = abs(boot_flex - target_flex)
        s_flex = max(0.0, 25.0 - (flex_diff * 1.1))
        r_flex = {
            "title": f"부츠 단단함(플렉스) 밸런스 ({round(s_flex, 1)}/25점)",
            "detail": (
                f"{flex_label}와 이 부츠 강도(Flex {boot_flex})가 조화를 이루어 "
                f"무릎을 굽혀 턴할 때 힘을 안정적으로 전달합니다."
            ),
        }

        is_exact = (
            ("높음" in user_instep and boot_instep == "high")
            or ("낮음" in user_instep and boot_instep == "low")
            or ("보통" in user_instep and boot_instep == "normal")
        )
        is_opp = (
            ("높음" in user_instep and boot_instep == "low")
            or ("낮음" in user_instep and boot_instep == "high")
        )
        if is_exact:
            s_instep = 15.0
            i_desc = f"발등 높이({instep_mm}mm, {user_instep})에 맞춰 설계되어 압박을 줄여줍니다."
        elif is_opp:
            s_instep = 5.0
            i_desc = f"발등({user_instep})과 부츠 공간에 차이가 있어 버클 강도 조절을 권장합니다."
        else:
            s_instep = 11.5
            i_desc = f"발등({user_instep})을 무리 없이 감싸주는 표준 높이 설계입니다."
        r_instep = {"title": f"발등 압박감 및 여유 공간 ({round(s_instep, 1)}/15점)", "detail": i_desc}

        if skill_level in ("advanced", "custom", "expert"):
            s_heel = 15.0 if boot_vol == "LV" else (13.0 if boot_vol == "MV" else 10.0)
            h_desc = f"강한 카빙 턴에서도 뒤꿈치가 들리지 않도록 {boot_vol} 쉘이 단단히 고정합니다."
        elif skill_level == "intermediate":
            s_heel = 14.5 if boot_vol == "MV" else 12.5
            h_desc = f"중급 슬로프 연속 턴에서 뒤꿈치를 안정적으로 받쳐주는 {boot_vol} 구조입니다."
        else:
            s_heel = 14.5 if boot_vol in ("MV", "HV") else 11.0
            h_desc = f"입문·초급 단계에서도 발목이 뻐근하지 않도록 감싸주는 {boot_vol} 핏입니다."
        r_heel = {"title": f"뒤꿈치 고정 및 발목 안정감 ({round(s_heel, 1)}/15점)", "detail": h_desc}

        s_energy = 9.5 if last_diff <= 1.5 and flex_diff <= 10 else 7.8
        r_energy = {
            "title": f"추후 발 맞춤(열성형) 여유도 ({round(s_energy, 1)}/10점)",
            "detail": f"필요시 {boot['brand']} 전용 열성형으로 미세 피팅하기 좋은 모델입니다.",
        }

        total_score = round(min(99.5, max(60.0, s_last + s_flex + s_instep + s_heel + s_energy)), 1)

        mkt_dict = (stock_info or {}).get("markets", {})
        direct_urls = {m: v["url"] for m, v in mkt_dict.items() if v.get("url")}
        market_details = {
            m: {
                "price": v.get("price", 0),
                "available_sizes": v.get("available_sizes") or v.get("sizes") or [],
            }
            for m, v in mkt_dict.items()
        }

        scored_list.append({
            "brand": boot["brand"],
            "model": boot["model"],
            "gender": boot.get("gender", gender),
            "recommended_size_mm": norm["recommended_mondopoint"],
            "calculated_last_mm": target_last,
            "calculated_instep": user_instep,
            "target_flex": target_flex,
            "match_rate_percent": total_score,
            "has_live_stock": has_live_stock,
            "stock_data": {
                "in_stock": has_live_stock,
                "best_keyword": (stock_info or {}).get("best_keyword", f"{full_name} 스키부츠"),
                "markets": list(mkt_dict.keys()),
                "direct_urls": direct_urls,
                "market_details": market_details,
            },
            "spec_summary": f"발볼 {boot_last}mm ({boot_vol}) | 강도 Flex {boot_flex}",
            "match_reasons": [r_last, r_flex, r_instep, r_heel, r_energy],
        })

    scored_list.sort(
        key=lambda x: (
            1 if x["has_live_stock"] else 0,
            x["match_rate_percent"],
        ),
        reverse=True,
    )
    return scored_list[:5]

