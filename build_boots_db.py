import json
from pathlib import Path

# 1. 남성용 10대 브랜드 라인업 (50개 시리즈 × 4개 플렉스 = 정확히 200개)
MALE_CATALOG = [
    ("Atomic", "Hawx Ultra", 98.0, "LV", "low", [100, 110, 120, 130]),
    ("Atomic", "Hawx Prime", 100.0, "MV", "normal", [90, 100, 110, 120]),
    ("Atomic", "Hawx Magna", 102.0, "HV", "high", [80, 90, 100, 110]),
    ("Atomic", "Redster TI", 96.0, "LV", "low", [110, 120, 130, 140]),
    ("Atomic", "Hawx Prime XTD", 100.0, "MV", "normal", [100, 110, 120, 130]),

    ("Salomon", "S/Pro Alpha", 98.0, "LV", "low", [100, 110, 120, 130]),
    ("Salomon", "S/Pro Supra", 100.0, "MV", "normal", [90, 100, 110, 120]),
    ("Salomon", "S/Pro HV", 102.0, "HV", "high", [90, 100, 110, 120]),
    ("Salomon", "S/Max", 98.0, "LV", "normal", [100, 110, 120, 130]),
    ("Salomon", "Select HV", 102.0, "HV", "high", [70, 80, 90, 100]),

    ("Tecnica", "Mach1 LV", 98.0, "LV", "normal", [100, 110, 120, 130]),
    ("Tecnica", "Mach1 MV", 100.0, "MV", "normal", [100, 110, 120, 130]),
    ("Tecnica", "Mach1 HV", 103.0, "HV", "high", [100, 110, 120, 130]),
    ("Tecnica", "Mach Sport MV", 100.0, "MV", "normal", [80, 90, 100, 110]),
    ("Tecnica", "Mach Sport HV", 103.0, "HV", "high", [70, 80, 90, 100]),

    ("Lange", "Shadow LV", 97.0, "LV", "low", [100, 110, 120, 130]),
    ("Lange", "Shadow MV", 100.0, "MV", "normal", [90, 100, 110, 120]),
    ("Lange", "LX HV", 102.0, "HV", "high", [80, 90, 100, 110]),
    ("Lange", "RS LV", 97.0, "LV", "low", [110, 120, 130, 140]),
    ("Lange", "RS MV", 100.0, "MV", "normal", [100, 110, 120, 130]),

    ("Nordica", "Promachine", 98.0, "LV", "normal", [100, 110, 120, 130]),
    ("Nordica", "Speedmachine 3", 100.0, "MV", "high", [90, 100, 110, 120]),
    ("Nordica", "Sportmachine 3", 102.0, "HV", "high", [80, 90, 100, 110]),
    ("Nordica", "Dobermann GP", 98.0, "LV", "low", [110, 120, 130, 140]),
    ("Nordica", "HF", 102.0, "HV", "high", [80, 90, 100, 110]),

    ("Head", "Formula LV", 98.0, "LV", "normal", [100, 110, 120, 130]),
    ("Head", "Formula MV", 100.0, "MV", "normal", [90, 100, 110, 120]),
    ("Head", "Edge LYT HV", 102.0, "HV", "high", [80, 90, 100, 110]),
    ("Head", "Raptor WCR", 96.0, "LV", "low", [110, 120, 130, 140]),
    ("Head", "Kaliber MV", 100.0, "MV", "normal", [95, 105, 115, 125]),

    ("Rossignol", "Hi-Speed Pro LV", 98.0, "LV", "normal", [100, 110, 120, 130]),
    ("Rossignol", "Hi-Speed Pro MV", 100.0, "MV", "normal", [90, 100, 110, 120]),
    ("Rossignol", "Hi-Speed Elite HV", 102.0, "HV", "high", [90, 100, 110, 120]),
    ("Rossignol", "Vizion 4B", 100.0, "MV", "high", [90, 100, 110, 120]),
    ("Rossignol", "Speed HV", 104.0, "HV", "high", [70, 80, 90, 100]),

    ("Dalbello", "DRS", 97.0, "LV", "low", [110, 120, 130, 140]),
    ("Dalbello", "Veloce", 100.0, "MV", "normal", [90, 100, 110, 120]),
    ("Dalbello", "Veloce Max", 104.0, "HV", "high", [75, 85, 95, 105]),
    ("Dalbello", "Panterra", 101.0, "MV", "high", [90, 100, 110, 120]),
    ("Dalbello", "Cabrio LV", 99.0, "LV", "normal", [100, 110, 120, 130]),

    ("K2", "Recon 98 LV", 98.0, "LV", "normal", [100, 110, 120, 130]),
    ("K2", "Recon 100 MV", 100.0, "MV", "normal", [90, 100, 110, 120]),
    ("K2", "BFC HV", 103.0, "HV", "high", [80, 90, 100, 110]),
    ("K2", "Mindbender", 99.0, "MV", "normal", [100, 110, 120, 130]),
    ("K2", "Method", 102.0, "HV", "high", [70, 80, 90, 100]),

    ("Fischer", "RC4 The Curv LV", 97.0, "LV", "low", [100, 110, 120, 130]),
    ("Fischer", "RC4 The Curv MV", 100.0, "MV", "normal", [90, 100, 110, 120]),
    ("Fischer", "RC One HV", 102.0, "HV", "high", [80, 90, 100, 110]),
    ("Fischer", "RC4 Podium", 95.0, "LV", "low", [110, 120, 130, 140]),
    ("Fischer", "Ranger MV", 99.0, "MV", "normal", [100, 110, 120, 130]),
]
# 2. 여성용 10대 브랜드 라인업 (50개 시리즈 × 4개 플렉스 = 정확히 200개)
FEMALE_CATALOG = [
    ("Atomic", "Hawx Ultra W", 98.0, "LV", "low", [75, 85, 95, 115]),
    ("Atomic", "Hawx Prime W", 100.0, "MV", "normal", [75, 85, 95, 105]),
    ("Atomic", "Hawx Magna W", 102.0, "HV", "high", [65, 75, 85, 95]),
    ("Atomic", "Redster CS W", 96.0, "LV", "low", [90, 100, 110, 120]),
    ("Atomic", "Hawx Prime XTD W", 100.0, "MV", "normal", [85, 95, 105, 115]),

    ("Salomon", "S/Pro Alpha W", 98.0, "LV", "low", [80, 90, 100, 110]),
    ("Salomon", "S/Pro Supra W", 100.0, "MV", "normal", [75, 85, 95, 105]),
    ("Salomon", "S/Pro HV W", 102.0, "HV", "high", [70, 80, 90, 100]),
    ("Salomon", "Select HV W", 102.0, "HV", "high", [60, 70, 80, 90]),
    ("Salomon", "S/Max W", 98.0, "LV", "normal", [80, 90, 100, 110]),

    ("Tecnica", "Mach1 LV W", 98.0, "LV", "normal", [85, 95, 105, 115]),
    ("Tecnica", "Mach1 MV W", 100.0, "MV", "normal", [85, 95, 105, 115]),
    ("Tecnica", "Mach1 HV W", 103.0, "HV", "high", [75, 85, 95, 105]),
    ("Tecnica", "Mach Sport MV W", 100.0, "MV", "normal", [65, 75, 85, 95]),
    ("Tecnica", "Mach Sport HV W", 103.0, "HV", "high", [60, 70, 80, 90]),

    ("Lange", "Shadow LV W", 97.0, "LV", "low", [85, 95, 105, 115]),
    ("Lange", "Shadow MV W", 100.0, "MV", "normal", [75, 85, 95, 105]),
    ("Lange", "LX HV W", 102.0, "HV", "high", [70, 80, 90, 100]),
    ("Lange", "RS SC LV W", 97.0, "LV", "low", [90, 100, 110, 120]),
    ("Lange", "Concept HV W", 103.0, "HV", "high", [65, 75, 85, 95]),

    ("Nordica", "Promachine W", 98.0, "LV", "normal", [85, 95, 105, 115]),
    ("Nordica", "Speedmachine 3 W", 100.0, "MV", "high", [75, 85, 95, 105]),
    ("Nordica", "Sportmachine 3 W", 102.0, "HV", "high", [65, 75, 85, 95]),
    ("Nordica", "HF W", 102.0, "HV", "high", [65, 75, 85, 95]),
    ("Nordica", "Cruise W", 104.0, "HV", "high", [60, 70, 80, 90]),

    ("Head", "Formula LV W", 98.0, "LV", "normal", [85, 95, 105, 115]),
    ("Head", "Formula MV W", 100.0, "MV", "normal", [75, 85, 95, 105]),
    ("Head", "Edge LYT HV W", 102.0, "HV", "high", [65, 75, 85, 95]),
    ("Head", "Raptor WCR W", 96.0, "LV", "low", [90, 100, 110, 120]),
    ("Head", "Kaliber MV W", 100.0, "MV", "normal", [75, 85, 95, 105]),

    ("Rossignol", "Hi-Speed Pro LV W", 98.0, "LV", "normal", [80, 90, 100, 110]),
    ("Rossignol", "Hi-Speed Pro MV W", 100.0, "MV", "normal", [75, 85, 95, 105]),
    ("Rossignol", "Pure Pro HV W", 102.0, "HV", "high", [70, 80, 90, 100]),
    ("Rossignol", "Vizion 4B W", 100.0, "MV", "high", [75, 85, 95, 105]),
    ("Rossignol", "Pure Comfort W", 104.0, "HV", "high", [60, 70, 80, 90]),

    ("Dalbello", "DRS W", 97.0, "LV", "low", [85, 95, 105, 115]),
    ("Dalbello", "Veloce W", 100.0, "MV", "normal", [75, 85, 95, 105]),
    ("Dalbello", "Veloce Max W", 104.0, "HV", "high", [65, 75, 85, 95]),
    ("Dalbello", "Panterra W", 101.0, "MV", "high", [75, 85, 95, 105]),
    ("Dalbello", "Aspire W", 103.0, "HV", "high", [60, 70, 80, 90]),

    ("K2", "Anthem 98 LV W", 98.0, "LV", "normal", [85, 95, 105, 115]),
    ("K2", "Anthem 100 MV W", 100.0, "MV", "normal", [75, 85, 95, 105]),
    ("K2", "BFC HV W", 103.0, "HV", "high", [65, 75, 85, 95]),
    ("K2", "Mindbender W", 99.0, "MV", "normal", [85, 95, 105, 115]),
    ("K2", "Revolve W", 99.0, "MV", "normal", [70, 80, 90, 100]),

    ("Fischer", "RC4 The Curv LV W", 97.0, "LV", "low", [85, 95, 105, 115]),
    ("Fischer", "RC4 The Curv MV W", 100.0, "MV", "normal", [75, 85, 95, 105]),
    ("Fischer", "RC One HV W", 102.0, "HV", "high", [65, 75, 85, 95]),
    ("Fischer", "My Ranger W", 103.0, "HV", "high", [60, 70, 80, 90]),
    ("Fischer", "Ranger MV W", 99.0, "MV", "normal", [85, 95, 105, 115]),
]


def build_list(catalog, gender: str):
    result = []
    for brand, series, last_val, vol, instep, flex_list in catalog:
        for flex in flex_list:
            result.append({
                "brand": brand,
                "model": f"{series} {flex}",
                "gender": gender,
                "last_265": last_val,
                "volume": vol,
                "flex": flex,
                "instep": instep,
            })
    return result


def generate_400_boots():
    male_boots = build_list(MALE_CATALOG, "male")
    female_boots = build_list(FEMALE_CATALOG, "female")

    assert len(male_boots) == 200, f"남성용 개수 오류: {len(male_boots)}"
    assert len(female_boots) == 200, f"여성용 개수 오류: {len(female_boots)}"

    final_db = male_boots + female_boots

    for target in ("data/boots_db.json", "app/static/boots.json"):
        out_path = Path(__file__).resolve().parent / target
        out_path.parent.mkdir(parents=True, exist_ok=True)
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(final_db, f, ensure_ascii=False, indent=2)

    print(f"✅ 생성 완료: 남성 {len(male_boots)}개 + 여성 {len(female_boots)}개 = 총 {len(final_db)}개")



if __name__ == "__main__":
    generate_400_boots()
