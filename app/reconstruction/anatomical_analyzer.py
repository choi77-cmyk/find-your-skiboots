from typing import Dict, Any, Optional


def estimate_missing_dimensions(
    foot_length_mm: float,
    gender: str = "male",
    forefoot_width_mm: Optional[float] = None,
    instep_height_mm: Optional[float] = None,
) -> Dict[str, Any]:
    """
    발볼/발등이 비어 있을 때 성별 및 발 길이를 기준으로 자동 추정합니다.
    - 남성 평균 비율: 발볼 38.5%, 발등 23.8%
    - 여성 평균 비율: 발볼 37.3%, 발등 22.8%
    """
    is_width_estimated = False
    is_instep_estimated = False

    width_ratio = 0.373 if gender == "female" else 0.385
    instep_ratio = 0.228 if gender == "female" else 0.238

    if forefoot_width_mm is None or forefoot_width_mm <= 0:
        forefoot_width_mm = round(foot_length_mm * width_ratio, 1)
        is_width_estimated = True

    if instep_height_mm is None or instep_height_mm <= 0:
        instep_height_mm = round(foot_length_mm * instep_ratio, 1)
        is_instep_estimated = True

    return {
        "foot_length_mm": round(foot_length_mm, 1),
        "forefoot_width_mm": round(forefoot_width_mm, 1),
        "instep_height_mm": round(instep_height_mm, 1),
        "is_width_estimated": is_width_estimated,
        "is_instep_estimated": is_instep_estimated,
    }


def analyze_foot_anatomy(
    foot_length_mm: float,
    gender: str,
    forefoot_width_mm: Optional[float],
    instep_height_mm: Optional[float],
    skill_level: str,
) -> Dict[str, Any]:
    """확정된 치수를 265mm 기준 라스트, 몬도포인트, 볼륨 등급으로 변환합니다."""
    dims = estimate_missing_dimensions(foot_length_mm, gender, forefoot_width_mm, instep_height_mm)
    length_mm = dims["foot_length_mm"]
    width_mm = dims["forefoot_width_mm"]
    instep_mm = dims["instep_height_mm"]

    # 5단계 실력별 권장 몬도포인트 사이즈 계산
    # - beginner(입문), novice(초급): 여유 핏
    # - intermediate(중급): 정사이즈
    # - advanced(상급), expert(최상급/레이싱): 타이트 퍼포먼스 핏
    base_mondo = round(length_mm / 5.0) * 5
    if skill_level in ("beginner", "novice") and (length_mm - base_mondo) > 1.0:
        rec_mondo = base_mondo + 5
    elif skill_level in ("advanced", "expert") and (base_mondo - length_mm) > 1.5:
        rec_mondo = base_mondo - 5
    else:
        rec_mondo = base_mondo

    # 265mm 기준 환산 라스트 계산
    size_diff_steps = (rec_mondo - 265.0) / 5.0
    eq_last_265 = round(width_mm - (size_diff_steps * 1.2), 1)

    if eq_last_265 <= 98.5:
        vol_class = "LV (Low Volume / 좁은 발볼)"
    elif eq_last_265 <= 101.5:
        vol_class = "MV (Medium Volume / 보통 발볼)"
    else:
        vol_class = "HV (High Volume / 넓은 발볼)"

    instep_ratio = instep_mm / max(length_mm, 1.0)
    if instep_ratio > 0.244:
        instep_class = "높음 (High)"
    elif instep_ratio < 0.220:
        instep_class = "낮음 (Low)"
    else:
        instep_class = "보통 (Normal)"

    return {
        "gender": gender,
        "measured_length_mm": length_mm,
        "recommended_mondopoint": int(rec_mondo),
        "forefoot_width_mm": width_mm,
        "is_width_estimated": dims["is_width_estimated"],
        "equivalent_last_265": eq_last_265,
        "volume_class": vol_class,
        "instep_height_mm": instep_mm,
        "is_instep_estimated": dims["is_instep_estimated"],
        "instep_class": instep_class,
    }
