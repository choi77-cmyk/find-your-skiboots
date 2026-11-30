from app.reconstruction.anatomical_analyzer import analyze_foot_anatomy
from app.matching.recommender import recommend_boots


def test_auto_estimation_pipeline():
    """1. 발 길이만 입력했을 때 발볼·발등 자동 계산 및 추천 테스트"""
    anatomy = analyze_foot_anatomy(
        foot_length_mm=265.0,
        forefoot_width_mm=None,  # 미입력 -> 자동 추정
        instep_height_mm=None,   # 미입력 -> 자동 추정
        skill_level="intermediate",
    )
    assert anatomy["is_width_estimated"] is True
    assert anatomy["is_instep_estimated"] is True

    results = recommend_boots(anatomy, skill_level="intermediate", weight_kg=72.0)
    assert len(results) == 3
    print("\n[테스트 1: 발 길이만 입력(자동 추정) 결과]")
    print("분석 요약:", anatomy)
    print("1위 추천:", results[0])


def test_manual_input_pipeline():
    """2. 발 길이 + 넓은 발볼 + 높은 발등을 직접 입력했을 때 추천 테스트"""
    anatomy = analyze_foot_anatomy(
        foot_length_mm=265.0,
        forefoot_width_mm=103.0,  # 직접 입력 (HV 발볼)
        instep_height_mm=67.0,    # 직접 입력 (높은 발등)
        skill_level="intermediate",
    )
    assert anatomy["is_width_estimated"] is False
    assert "HV" in anatomy["volume_class"]

    results = recommend_boots(anatomy, skill_level="intermediate", weight_kg=75.0)
    assert len(results) == 3
    print("\n[테스트 2: 발볼·발등 직접 입력 결과]")
    print("분석 요약:", anatomy)
    print("1위 추천:", results[0])


if __name__ == "__main__":
    test_auto_estimation_pipeline()
    test_manual_input_pipeline()
