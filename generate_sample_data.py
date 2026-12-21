import numpy as np
import pandas as pd
from datetime import date, timedelta
from pathlib import Path

rng = np.random.default_rng(42)

REGIONS = {
    "琼海": (110.47, 19.25, "冲积物"),
    "儋州": (109.58, 19.52, "玄武岩"),
    "三亚": (109.51, 18.25, "花岗岩"),
    "东方": (108.65, 19.10, "砂页岩"),
    "五指山": (109.52, 18.78, "花岗岩"),
}
LANDUSE = ["橡胶林", "香蕉园", "水稻田", "林地", "撂荒地"]

rows = []
site_counter = 1

for region, (cx, cy, parent) in REGIONS.items():
    for _ in range(12):  # 每个区域 12 个样点
        site_id = f"S{site_counter:04d}"
        profile_id = f"P{site_counter:04d}"
        site_counter += 1

        lon = rng.normal(cx, 0.12)
        lat = rng.normal(cy, 0.10)
        landuse = rng.choice(LANDUSE)

        # 母岩决定 pH 基线
        if parent == "玄武岩":
            ph_base = rng.uniform(4.8, 6.0)
        elif parent == "石灰岩":
            ph_base = rng.uniform(6.0, 7.0)
        else:
            ph_base = rng.uniform(4.3, 5.6)

        if landuse == "水稻田":
            ph_base += 0.2
        elif landuse == "林地":
            ph_base -= 0.1

        depths = [(0, 10), (10, 20), (20, 40), (40, 60)]
        if rng.random() < 0.5:
            depths.append((60, 100))

        soc_top = rng.uniform(12, 38)

        for i, (d_top, d_bot) in enumerate(depths):
            depth_mid = (d_top + d_bot) / 2

            # pH 随深度略降
            ph = ph_base - 0.15 * i + rng.normal(0, 0.15)
            ph = float(np.clip(ph, 3.8, 7.2))

            # 方法绑定
            r = rng.random()
            if r < 0.85:
                ph_method, ph_val = "H2O", ph
            elif r < 0.95:
                ph_method, ph_val = "KCl", ph - 0.5 + rng.normal(0, 0.1)
            else:
                ph_method, ph_val = "CaCl2", ph - 0.4 + rng.normal(0, 0.1)

            # SOC 指数衰减
            soc = soc_top * np.exp(-0.035 * depth_mid) * rng.uniform(0.85, 1.15)
            soc = float(np.clip(soc, 0.5, 60))

            # CEC 与 SOC 正相关
            cec = 6 + 0.35 * soc + rng.normal(0, 2)
            cec = float(np.clip(cec, 3, 35))
            cec_method = rng.choice(["NH4OAc", "BaCl2"], p=[0.7, 0.3])

            # 交换性铝与 pH 负相关
            ex_al = max(0, (5.8 - ph_val) * 0.9 + rng.normal(0, 0.3))
            ex_al = float(np.clip(ex_al, 0, cec * 0.9))

            al_sat = ex_al / cec * 100 if cec > 0 else np.nan
            al_sat = float(np.clip(al_sat, 0, 95))

            # 有效磷：酸性固定，pH 低时偏低
            p_olsen = 12 - 1.8 * max(0, 5.8 - ph_val) + rng.normal(0, 3)
            p_olsen = float(np.clip(p_olsen, 1, 40))
            p_method = rng.choice(["Olsen", "Mehlich-3"], p=[0.8, 0.2])

            ak = rng.uniform(30, 180)
            ex_ca = max(0.1, (ph_val - 3.5) * 1.5 + rng.normal(0, 0.5))
            ex_mg = max(0.05, (ph_val - 3.5) * 0.6 + rng.normal(0, 0.2))

            # 简单健康评分：pH 越低、铝饱和度越高，分越低
            health = 100 - 25 * max(0, (5.5 - ph_val) / 1.5) - 0.6 * al_sat
            health = float(np.clip(health, 0, 100))

            days = rng.integers(0, 365 * 5)
            sampling_date = (date(2019, 1, 1) + timedelta(days=int(days))).isoformat()

            rows.append({
                "site_id": site_id,
                "profile_id": profile_id,
                "layer_no": i + 1,
                "region": region,
                "lon": round(lon, 6),
                "lat": round(lat, 6),
                "parent_material": parent,
                "landuse": landuse,
                "depth_top_cm": d_top,
                "depth_bottom_cm": d_bot,
                "ph": round(ph_val, 2),
                "ph_method": ph_method,
                "ex_al": round(ex_al, 2),
                "cec": round(cec, 2),
                "cec_method": cec_method,
                "al_sat": round(al_sat, 1),
                "ex_ca": round(ex_ca, 2),
                "ex_mg": round(ex_mg, 2),
                "soc_g_kg": round(soc, 1),
                "olsen_p_mg_kg": round(p_olsen, 1),
                "p_method": p_method,
                "available_k_mg_kg": round(ak, 1),
                "health_score": round(health, 1),
                "sampling_date": sampling_date,
                "source": "模拟数据_v1",
                "lab": "模拟实验室",
            })

df = pd.DataFrame(rows)
Path("data/raw").mkdir(parents=True, exist_ok=True)
Path("data/standardized").mkdir(parents=True, exist_ok=True)

df.to_csv("data/raw/soil_raw.csv", index=False, encoding="utf-8-sig")
df.to_parquet("data/standardized/soil.parquet", index=False)

try:
    import geopandas as gpd
    from shapely.geometry import Point
    gdf = gpd.GeoDataFrame(
        df,
        geometry=[Point(xy) for xy in zip(df["lon"], df["lat"])],
        crs="EPSG:4326",
    )
    gdf.to_file("data/standardized/soil.gpkg", driver="GPKG")
    print("GeoPackage 已生成")
except Exception as e:
    print("跳过 GeoPackage：", e)

print(f"生成 {len(df)} 条记录，{df['site_id'].nunique()} 个样点")