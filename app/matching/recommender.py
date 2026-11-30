import json
from pathlib import Path
from typing import Dict, Any, List, Optional


ROOT_DIR = Path(__file__).resolve().parents[2]
BOOTS_DB_PATH = ROOT_DIR / "data" / "boots_db.json"


def load_boots_database() -> List[Dict[str, Any]]:
    if not BOOTS_DB_PATH.exists():
        raise FileNotFoundError(f"부츠 데이터 파일이 없습니다: {BOOTS_DB_PATH}")
    with open(BOOTS_DB_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def calculate_target_flex(skill: str, gender: str, weight_kg: float, foot_length_mm: float) -> float:
    """5단계 실력 + 성별 + 체중 + 발 길이(지렛대 효과)를 반영한 정밀 목표 플렉스를 계산합니다."""
    male_base = {"beginner": 80.0, "novice": 92.0, "intermediate": 105.0, "advanced": 120.0, "expert": 130.0}
    female_base = {"beginner": 65.0, "novice": 75.0, "intermediate": 88.0, "advanced": 100.0, "expert": 115.0}

    if gender == "female":
        base = female_base.get(skill, 88.0)
        # 기준 체중(56kg) 및 기준 발길이(240mm) 대비 미세 보정
        weight_adj = (weight_kg - 56.0) * 0.45
        leverage_adj = (foot_length_mm - 240.0) * 0.15
        return round(max(60.0, min(125.0, base + weight_adj + leverage_adj)), 1)
    else:
        base = male_base.get(skill, 105.0)
        # 기준 체중(72kg) 및 기준 발길이(265mm) 대비 미세 보정
        weight_adj = (weight_kg - 72.0) * 0.45
        leverage_adj = (foot_length_mm - 265.0) * 0.15
        return round(max(70.0, min(140.0, base + weight_adj + leverage_adj)), 1)


def recommend_boots(
    anatomy: Dict[str, Any],
    skill_level: str,
    weight_kg: float,
    preferred_flex: Optional[int] = None,
) -> List[Dict[str, Any]]:
    """5가지 피팅 포인트를 알기 쉽게 풀이하여 TOP 5 부츠와 상세 사유를 반환합니다."""
    all_boots = load_boots_database()
    gender = anatomy["gender"]
    gender_boots = [b for b in all_boots if b.get("gender") == gender]

    target_last = anatomy["equivalent_last_265"]
    foot_len = anatomy["measured_length_mm"]

    if preferred_flex is not None:
        target_flex = float(preferred_flex)
        flex_source_label = f"직접 고르신 희망 강도(Flex {int(target_flex)})"
    else:
        target_flex = calculate_target_flex(skill_level, gender, weight_kg, foot_len)
        flex_source_label = f"체중({weight_kg}kg)과 실력에 맞춘 권장 강도(Flex {target_flex})"

    user_instep = anatomy["instep_class"]
    instep_mm = anatomy["instep_height_mm"]

    scored_list = []
    for boot in gender_boots:
        boot_last = float(boot["last_265"])
        boot_flex = int(boot["flex"])
        boot_vol = boot["volume"]
        boot_instep = boot.get("instep", "normal")

        # 1. 발볼 너비 편안함 (35점 만점)
        last_diff = abs(boot_last - target_last)
        s_last = max(0.0, 35.0 - (last_diff * 7.5))
        r_last = {
            "title": f"발볼 너비 맞춤도 ({round(s_last, 1)}/35점)",
            "detail": f"고객님 발볼(기준 환산 {target_last}mm)과 부츠 내부 폭({boot_last}mm, {boot_vol})의 차이가 {round(last_diff, 1)}mm로 매우 잘 맞습니다. 장시간 스키를 타셔도 발가락이 조이거나 발이 안에서 헛돌지 않아 편안합니다."
        }

        # 2. 부츠 휨 강도(플렉스) 밸런스 (25점 만점)
        flex_diff = abs(boot_flex - target_flex)
        s_flex = max(0.0, 25.0 - (flex_diff * 1.1))
        r_flex = {
            "title": f"부츠 단단함(플렉스) 밸런스 ({round(s_flex, 1)}/25점)",
            "detail": f"{flex_source_label}와 이 부츠의 강도(Flex {boot_flex})가 잘 어울립니다. 무릎을 굽혀 턴을 할 때 너무 딱딱해 부담스럽지 않으면서도 힘을 안정적으로 받아줍니다."
        }

        # 3. 발등 눌림 방지 (15점 만점)
        if ("높음" in user_instep and boot_instep == "high") or \
           ("낮음" in user_instep and boot_instep == "low") or \
           ("보통" in user_instep and boot_instep == "normal"):
            s_instep = 15.0
            instep_desc = f"고객님 발등 높이({instep_mm}mm, {user_instep})에 딱 맞게 설계된 모델이라 버클을 채워도 발등이 눌리거나 저리는 현상을 줄여줍니다."
        elif ("높음" in user_instep and boot_instep == "low") or ("낮음" in user_instep and boot_instep == "high"):
            s_instep = 5.0
            instep_desc = f"고객님 발등({user_instep})에 비해 부츠 발등 공간이 다소 좁거나 여유가 있는 편입니다. 착용 시 버클 강도를 조절하거나 깔창으로 맞춰 신으시는 것을 권장합니다."
        else:
            s_instep = 11.5
            instep_desc = f"고객님 발등({user_instep})을 무리 없이 감싸주는 표준 높이의 디자인이라 일상적인 라이딩에서 답답함 없이 신으실 수 있습니다."
        r_instep = {
            "title": f"발등 압박감 및 여유 공간 ({round(s_instep, 1)}/15점)",
            "detail": instep_desc
        }

        # 4. 뒤꿈치 고정 및 발목 안정감 (15점 만점)
        if skill_level in ("advanced", "expert"):
            s_heel = 15.0 if boot_vol == "LV" else (13.0 if boot_vol == "MV" else 10.0)
            heel_desc = f"속도를 내어 강하게 턴할 때도 뒤꿈치가 들썩이지 않도록 {boot_vol} 타입의 쉘이 발목과 뒤꿈치를 단단하게 잡아줍니다."
        elif skill_level == "intermediate":
            s_heel = 14.5 if boot_vol == "MV" else 12.5
            heel_desc = f"중급 슬로프에서 연속으로 턴을 이어갈 때 발목에 무리를 주지 않으면서 뒤꿈치를 안정적으로 받쳐주는 {boot_vol} 구조입니다."
        else:
            s_heel = 14.5 if boot_vol in ("MV", "HV") else 11.0
            heel_desc = f"입문·초급 단계에서도 발목이 뻐근하지 않도록 부드럽고 편안하게 감싸주는 {boot_vol} 핏 설계입니다."
        r_heel = {
            "title": f"뒤꿈치 고정 및 발목 안정감 ({round(s_heel, 1)}/15점)",
            "detail": heel_desc
        }

        # 5. 열성형(발 맞춤) 및 컨트롤 반응성 (10점 만점)
        s_energy = 9.5 if last_diff <= 1.5 and flex_diff <= 10 else 7.8
        r_energy = {
            "title": f"추후 발 맞춤(열성형) 여유도 ({round(s_energy, 1)}/10점)",
            "detail": f"기본 핏이 발 모양과 잘 맞아 그대로 신으셔도 좋으며, 혹시 특정 부위가 닿더라도 {boot['brand']} 전용 열성형으로 내 발에 꼭 맞게 다듬기 좋은 모델입니다."
        }

        total_score = round(min(99.5, max(60.0, s_last + s_flex + s_instep + s_heel + s_energy)), 1)

        scored_list.append({
            "brand": boot["brand"],
            "model": boot["model"],
            "recommended_size_mm": anatomy["recommended_mondopoint"],
            "match_rate_percent": total_score,
            "spec_summary": f"발볼 {boot_last}mm ({boot_vol}) | 강도 Flex {boot_flex}",
            "match_reasons": [r_last, r_flex, r_instep, r_heel, r_energy],
        })

    scored_list.sort(key=lambda x: x["match_rate_percent"], reverse=True)
    return scored_list[:5]


    scored_list = []
    for boot in gender_boots:
        boot_last = float(boot["last_265"])
        boot_flex = int(boot["flex"])
        boot_vol = boot["volume"]
        boot_instep = boot.get("instep", "normal")

        # 1. 전족부 발볼(Last) 정밀 일치도 (35점 만점)
        last_diff = abs(boot_last - target_last)
        s_last = max(0.0, 35.0 - (last_diff * 7.5))
        r_last = {
            "title": f"전족부 발볼(Last) 정합성 ({round(s_last, 1)}/35점)",
            "detail": f"환산 발볼 {target_last}mm 대비 부츠 라스트 {boot_last}mm({boot_vol})로 오차가 {round(last_diff, 1)}mm에 불과해 발가락 저림과 헛돌기를 최소화합니다."
        }

        # 2. 플렉스(Flex) 동적 강성 적합도 (25점 만점)
        flex_diff = abs(boot_flex - target_flex)
        s_flex = max(0.0, 25.0 - (flex_diff * 1.1))
        r_flex = {
            "title": f"동적 플렉스(강성) 적합도 ({round(s_flex, 1)}/25점)",
            "detail": f"체중({weight_kg}kg)·실력·지렛대 하중을 반영한 권장 플렉스({target_flex})와 부츠 강도(Flex {boot_flex})가 균형을 이루어 턴 진입 시 힘 전달이 안정적입니다."
        }

        # 3. 발등(Instep) 압박 및 볼륨 밸런스 (15점 만점)
        if ("높음" in user_instep and boot_instep == "high") or \
           ("낮음" in user_instep and boot_instep == "low") or \
           ("보통" in user_instep and boot_instep == "normal"):
            s_instep = 15.0
            instep_desc = f"사용자 발등 높이({instep_mm}mm, {user_instep})와 부츠의 {boot_instep.upper()} 인스텝 설계가 정확히 일치해 발등 혈류 압박을 방지합니다."
        elif ("높음" in user_instep and boot_instep == "low") or ("낮음" in user_instep and boot_instep == "high"):
            s_instep = 5.0
            instep_desc = f"발등 높이({user_instep})와 부츠 인스텝({boot_instep.upper()})에 차이가 있어 이너부츠 패드나 버클 미세 조정이 권장됩니다."
        else:
            s_instep = 11.5
            instep_desc = f"사용자 발등({user_instep})을 무리 없이 수용하는 표준 상단 볼륨({boot_instep.upper()}) 구조입니다."
        r_instep = {
            "title": f"발등(Instep) 압박 밸런스 ({round(s_instep, 1)}/15점)",
            "detail": instep_desc
        }

        # 4. 힐 홀드(Heel Hold) 및 발목 지지력 (15점 만점)
        if skill_level in ("advanced", "expert"):
            s_heel = 15.0 if boot_vol == "LV" else (13.0 if boot_vol == "MV" else 10.0)
            heel_desc = f"고속 카빙·숏턴 시 뒤꿈치 들림(Heel Lift)을 억제하기 위해 {boot_vol} 쉘의 발목 고정력이 발휘됩니다."
        elif skill_level == "intermediate":
            s_heel = 14.5 if boot_vol == "MV" else 12.5
            heel_desc = f"중급 사면 연속 턴에서 발목 피로도를 줄이면서 뒤꿈치를 안정적으로 잡아주는 {boot_vol} 힐 포켓 구조입니다."
        else:
            s_heel = 14.5 if boot_vol in ("MV", "HV") else 11.0
            heel_desc = f"입문·초급 단계에서 발목 관절에 과도한 긴장을 주지 않고 편안하게 감싸주는 {boot_vol} 커프 설계입니다."
        r_heel = {
            "title": f"힐 홀드 및 발목 지지력 ({round(s_heel, 1)}/15점)",
            "detail": heel_desc
        }

        # 5. 열성형(Custom Fit) 및 에너지 전달 효율 (10점 만점)
        s_energy = 9.5 if last_diff <= 1.5 and flex_diff <= 10 else 7.8
        r_energy = {
            "title": f"열성형 여력 및 엣징 효율 ({round(s_energy, 1)}/10점)",
            "detail": f"{boot['brand']} {boot_vol} 쉘 특성상 기본 핏이 우수하여 추후 열성형(쉘 피팅) 시 미세 튜닝 여력이 충분하고 스키판 엣지 반응이 빠릅니다."
        }

        total_score = round(min(99.5, max(60.0, s_last + s_flex + s_instep + s_heel + s_energy)), 1)

        scored_list.append({
            "brand": boot["brand"],
            "model": boot["model"],
            "recommended_size_mm": anatomy["recommended_mondopoint"],
            "match_rate_percent": total_score,
            "spec_summary": f"Last {boot_last}mm ({boot_vol}) | Flex {boot_flex}",
            "match_reasons": [r_last, r_flex, r_instep, r_heel, r_energy],
        })

    scored_list.sort(key=lambda x: x["match_rate_percent"], reverse=True)
    return scored_list[:5]
