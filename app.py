import os
import re
import io
import json
import hmac
import html
import base64
import shutil
import urllib.request
import urllib.error
import streamlit as st
import pandas as pd
import numpy as np
import plotly.express as px
import plotly.graph_objects as go
from plotly.subplots import make_subplots
from plotly.colors import sample_colorscale
import folium
from streamlit_folium import st_folium
from datetime import date, datetime
from pathlib import Path
from pydantic import BaseModel, Field, ValidationError
from typing import Any, Literal, Optional

st.set_page_config(
    page_title="热带酸性土壤健康专项数据库",
    layout="wide",
)

DATA_PATH = Path("data/standardized/soil.parquet")
RAW_CSV_PATH = Path("data/raw/soil_raw.csv")
GPKG_PATH = Path("data/standardized/soil.gpkg")
STAGING_PATH = Path("data/staging/staging.csv")
PENDING_PHOTO_PATH = Path("data/staging/pending_photos.csv")
STAGING_PHOTO_DIR = Path("data/staging/photos")
AUDIT_PATH = Path("data/audit_log.csv")
PHOTO_DIR = Path("data/photos")

LOGO_CANDIDATES = [
    Path("data/logo.png"),
    Path("data/logo.jpg"),
    Path("data/logo.jpeg"),
    Path("data/logo.webp"),
    Path("logo.png"),
    Path("logo.jpg"),
    Path("logo.jpeg"),
]

STAGING_PATH.parent.mkdir(parents=True, exist_ok=True)
STAGING_PHOTO_DIR.mkdir(parents=True, exist_ok=True)
AUDIT_PATH.parent.mkdir(parents=True, exist_ok=True)
PHOTO_DIR.mkdir(parents=True, exist_ok=True)

ALLOWED_PHOTO_EXT = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}


def get_logo_path() -> Optional[Path]:
    for p in LOGO_CANDIDATES:
        if p.exists():
            return p
    return None


def get_admin_password() -> str:
    env_pwd = os.environ.get("SOIL_ADMIN_PASSWORD")
    if env_pwd:
        return str(env_pwd)
    try:
        secret_pwd = st.secrets.get("ADMIN_PASSWORD")
        if secret_pwd:
            return str(secret_pwd)
    except Exception:
        pass
    return "soil2026"


def get_llm_config() -> dict[str, str]:
    cfg = {
        "api_key": os.environ.get("LLM_API_KEY", ""),
        "base_url": os.environ.get("LLM_BASE_URL", "https://api.deepseek.com/v1/chat/completions"),
        "model": os.environ.get("LLM_MODEL", "deepseek-chat"),
    }
    try:
        if st.secrets.get("LLM_API_KEY"):
            cfg["api_key"] = str(st.secrets.get("LLM_API_KEY"))
        if st.secrets.get("LLM_BASE_URL"):
            cfg["base_url"] = str(st.secrets.get("LLM_BASE_URL"))
        if st.secrets.get("LLM_MODEL"):
            cfg["model"] = str(st.secrets.get("LLM_MODEL"))
    except Exception:
        pass
    return cfg


@st.cache_data
def load_data() -> pd.DataFrame:
    return pd.read_parquet(DATA_PATH)


class SoilLayer(BaseModel):
    site_id: str
    region: str
    lon: float = Field(ge=100, le=115)
    lat: float = Field(ge=15, le=25)
    depth_top_cm: float = Field(ge=0)
    depth_bottom_cm: float = Field(gt=0)
    ph: float = Field(ge=3.8, le=7.2)
    ph_method: Literal["H2O", "KCl", "CaCl2"]
    ex_al: Optional[float] = Field(default=None, ge=0)
    cec: Optional[float] = Field(default=None, ge=0)
    cec_method: Optional[Literal["NH4OAc", "BaCl2"]] = None
    soc_g_kg: Optional[float] = Field(default=None, ge=0, le=200)


def compute_health_score(ph_val: float, al_sat_val: float) -> float:
    health = 100 - 25 * max(0, (5.5 - ph_val) / 1.5) - 0.6 * al_sat_val
    return round(float(np.clip(health, 0, 100)), 1)


def find_site_photos(site_id: str, directory: Path = PHOTO_DIR) -> list[Path]:
    if not directory.exists():
        return []
    sid = str(site_id).strip().lower()
    photos: list[Path] = []
    for p in sorted(directory.iterdir()):
        if not p.is_file() or p.suffix.lower() not in ALLOWED_PHOTO_EXT:
            continue
        stem = p.stem.lower()
        if stem == sid or stem.startswith(sid + "_") or stem.startswith(sid + "-"):
            photos.append(p)
    return photos


def get_unique_photo_path(site_id: str, ext: str) -> Path:
    sid = re.sub(r"[^\w\-]", "_", str(site_id).strip())
    ext = ext.lower() if ext.lower() in ALLOWED_PHOTO_EXT else ".jpg"

    def exists_in_any(name: str) -> bool:
        return (STAGING_PHOTO_DIR / name).exists() or (PHOTO_DIR / name).exists()

    base = f"{sid}{ext}"
    if not exists_in_any(base):
        return STAGING_PHOTO_DIR / base

    i = 1
    while exists_in_any(f"{sid}_{i}{ext}"):
        i += 1
    return STAGING_PHOTO_DIR / f"{sid}_{i}{ext}"


def stage_uploaded_photos(site_id: str, uploaded_files: list[Any]) -> tuple[list[Path], list[str]]:
    saved_paths: list[Path] = []
    saved_names: list[str] = []
    if not uploaded_files:
        return saved_paths, saved_names

    for uf in uploaded_files:
        if uf is None:
            continue
        ext = Path(uf.name).suffix.lower()
        if ext not in ALLOWED_PHOTO_EXT:
            ext = ".jpg"
        target = get_unique_photo_path(site_id, ext)
        target.write_bytes(uf.getvalue())
        saved_paths.append(target)
        saved_names.append(target.name)
    return saved_paths, saved_names


def append_pending_photos(site_id: str, photo_names: list[str]) -> None:
    if not photo_names:
        return
    rows = [
        {
            "upload_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "site_id": str(site_id),
            "photo_file": name,
            "status": "待审核",
        }
        for name in photo_names
    ]
    new_df = pd.DataFrame(rows)
    if PENDING_PHOTO_PATH.exists() and PENDING_PHOTO_PATH.stat().st_size > 0:
        old = pd.read_csv(PENDING_PHOTO_PATH)
        pd.concat([old, new_df], ignore_index=True).to_csv(
            PENDING_PHOTO_PATH, index=False, encoding="utf-8-sig"
        )
    else:
        new_df.to_csv(PENDING_PHOTO_PATH, index=False, encoding="utf-8-sig")


def load_pending_photos() -> pd.DataFrame:
    if PENDING_PHOTO_PATH.exists() and PENDING_PHOTO_PATH.stat().st_size > 0:
        try:
            return pd.read_csv(PENDING_PHOTO_PATH)
        except Exception:
            return pd.DataFrame()
    return pd.DataFrame()


def move_staged_photo_to_main(filename: str) -> Optional[Path]:
    src = STAGING_PHOTO_DIR / filename
    if not src.exists():
        return None
    dst = PHOTO_DIR / filename
    if dst.exists():
        stem, ext = dst.stem, dst.suffix
        i = 1
        while (PHOTO_DIR / f"{stem}_{i}{ext}").exists():
            i += 1
        dst = PHOTO_DIR / f"{stem}_{i}{ext}"
    shutil.move(str(src), str(dst))
    return dst


def clear_staging_photos() -> int:
    count = 0
    if STAGING_PHOTO_DIR.exists():
        for p in STAGING_PHOTO_DIR.iterdir():
            if p.is_file():
                try:
                    p.unlink()
                    count += 1
                except Exception:
                    pass
    return count


@st.cache_data(show_spinner=False)
def encode_photo_data_uri(path_str: str, mtime: float, max_w: int = 220, max_h: int = 165) -> str:
    p = Path(path_str)
    try:
        from PIL import Image, ImageOps

        with Image.open(p) as img:
            img = ImageOps.exif_transpose(img)
            img = img.convert("RGB")
            img.thumbnail((max_w, max_h))
            buf = io.BytesIO()
            img.save(buf, format="JPEG", quality=78)
            b64 = base64.b64encode(buf.getvalue()).decode("utf-8")
            return f"data:image/jpeg;base64,{b64}"
    except Exception:
        b64 = base64.b64encode(p.read_bytes()).decode("utf-8")
        ext = p.suffix.lower().replace(".", "")
        mime = "jpeg" if ext in ("jpg", "jpeg") else ext
        return f"data:image/{mime};base64,{b64}"


def rgb_to_hex(color: str) -> str:
    m = re.match(r"rgba?\((\d+),\s*(\d+),\s*(\d+)", color)
    if m:
        return "#{:02x}{:02x}{:02x}".format(*(int(x) for x in m.groups()))
    return color


def hex_to_rgb(hex_color: str) -> tuple[int, int, int]:
    h = hex_color.strip().lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    if len(h) != 6:
        return (255, 255, 255)
    try:
        return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    except Exception:
        return (255, 255, 255)


def hex_to_rgba(hex_color: str, alpha: float) -> str:
    r, g, b = hex_to_rgb(hex_color)
    a = max(0.0, min(1.0, float(alpha)))
    return f"rgba({r}, {g}, {b}, {a:.2f})"


def perceived_luminance(fg_hex: str, fg_alpha: float, bg1_hex: str, bg2_hex: str) -> float:
    fr, fg, fb = hex_to_rgb(fg_hex)
    b1r, b1g, b1b = hex_to_rgb(bg1_hex)
    b2r, b2g, b2b = hex_to_rgb(bg2_hex)
    br = (b1r + b2r) / 2
    bg = (b1g + b2g) / 2
    bb = (b1b + b2b) / 2
    a = max(0.0, min(1.0, float(fg_alpha)))
    r = fr * a + br * (1 - a)
    g = fg * a + bg * (1 - a)
    b = fb * a + bb * (1 - a)
    return (0.299 * r + 0.587 * g + 0.114 * b) / 255.0


THEME_DEFAULTS = {
    "bg_color": "#ffffff",
    "bg_alpha": 1.0,
    "canvas_top": "#e9f4e4",
    "canvas_bottom": "#f7f1e6",
    "sidebar_color": "#ffffff",
    "sidebar_alpha": 1.0,
    "card_color": "#ffffff",
    "card_alpha": 0.95,
    "glass_blur": 4,
    "text_mode": "自动（按亮度）",
}

for k, v in THEME_DEFAULTS.items():
    if k not in st.session_state:
        st.session_state[k] = v


def apply_theme_preset(name: str) -> None:
    if name == "默认浅色":
        st.session_state["bg_color"] = "#ffffff"
        st.session_state["bg_alpha"] = 1.0
        st.session_state["canvas_top"] = "#eef4ea"
        st.session_state["canvas_bottom"] = "#f7f7f2"
        st.session_state["sidebar_color"] = "#ffffff"
        st.session_state["sidebar_alpha"] = 1.0
        st.session_state["card_color"] = "#ffffff"
        st.session_state["card_alpha"] = 0.95
        st.session_state["glass_blur"] = 4
        st.session_state["text_mode"] = "自动（按亮度）"
    elif name == "农田浅绿半透":
        st.session_state["bg_color"] = "#e8f5e4"
        st.session_state["bg_alpha"] = 0.72
        st.session_state["canvas_top"] = "#b7ddb0"
        st.session_state["canvas_bottom"] = "#f2e8cf"
        st.session_state["sidebar_color"] = "#ffffff"
        st.session_state["sidebar_alpha"] = 0.78
        st.session_state["card_color"] = "#ffffff"
        st.session_state["card_alpha"] = 0.72
        st.session_state["glass_blur"] = 8
        st.session_state["text_mode"] = "自动（按亮度）"
    elif name == "深色半透明":
        st.session_state["bg_color"] = "#11161b"
        st.session_state["bg_alpha"] = 0.78
        st.session_state["canvas_top"] = "#0a0d10"
        st.session_state["canvas_bottom"] = "#1d2b20"
        st.session_state["sidebar_color"] = "#1a2026"
        st.session_state["sidebar_alpha"] = 0.86
        st.session_state["card_color"] = "#222a31"
        st.session_state["card_alpha"] = 0.82
        st.session_state["glass_blur"] = 10
        st.session_state["text_mode"] = "自动（按亮度）"
    elif name == "暖土半透明":
        st.session_state["bg_color"] = "#fbf4e8"
        st.session_state["bg_alpha"] = 0.82
        st.session_state["canvas_top"] = "#e3c9a3"
        st.session_state["canvas_bottom"] = "#cfe2c4"
        st.session_state["sidebar_color"] = "#fffaf0"
        st.session_state["sidebar_alpha"] = 0.88
        st.session_state["card_color"] = "#ffffff"
        st.session_state["card_alpha"] = 0.80
        st.session_state["glass_blur"] = 6
        st.session_state["text_mode"] = "自动（按亮度）"


# ---------- 本地智能问答引擎 ----------
METRIC_LABELS = {
    "ph": ("pH", "pH"),
    "al_sat": ("铝饱和度", "%"),
    "health_score": ("健康评分", "分"),
    "soc_g_kg": ("有机碳", "g/kg"),
    "cec": ("CEC", "cmol/kg"),
    "ex_al": ("交换性 Al", "cmol/kg"),
}


def parse_metric(question: str) -> Optional[str]:
    q = question.lower()
    if "铝饱和" in q or "铝毒" in q or "al_sat" in q:
        return "al_sat"
    if "交换性铝" in q or "交换性 al" in q:
        return "ex_al"
    if "健康" in q or "评分" in q or "health" in q:
        return "health_score"
    if "有机碳" in q or "soc" in q or "碳" in q:
        return "soc_g_kg"
    if "cec" in q or "阳离子交换" in q:
        return "cec"
    if "ph" in q or "酸碱" in q:
        return "ph"
    return None


def extract_filters_from_question(question: str, df: pd.DataFrame) -> tuple[pd.DataFrame, list[str]]:
    sub = df.copy()
    notes: list[str] = []
    q = question.lower()

    for region in sorted(df["region"].dropna().unique()):
        if str(region).lower() in q:
            sub = sub[sub["region"] == region]
            notes.append(f"区域={region}")

    for lu in sorted(df["landuse"].dropna().unique()):
        if str(lu).lower() in q:
            sub = sub[sub["landuse"] == lu]
            notes.append(f"土地利用={lu}")

    return sub, notes


def call_llm_answer(question: str, data_summary: str) -> Optional[str]:
    cfg = get_llm_config()
    api_key = cfg.get("api_key", "").strip()
    if not api_key:
        return None

    system_prompt = (
        "你是热带酸性土壤健康专项数据库的智能助手。"
        "请严格依据下面提供的数据库统计摘要回答用户问题，不要编造不存在的数字；"
        "回答简洁、条理清晰，并结合热带酸性土壤酸化/铝毒治理给出必要建议。"
    )
    user_content = f"【数据库统计摘要】\n{data_summary}\n\n【用户问题】\n{question}"

    payload = {
        "model": cfg.get("model") or "deepseek-chat",
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_content},
        ],
        "temperature": 0.3,
    }
    req = urllib.request.Request(
        cfg["base_url"],
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            result = json.loads(resp.read().decode("utf-8"))
        return result["choices"][0]["message"]["content"].strip()
    except Exception:
        return None


def local_smart_qa(question: str, df: pd.DataFrame) -> tuple[str, Optional[pd.DataFrame]]:
    q = str(question).strip()
    q_low = q.lower()
    if not q:
        return "请输入您想查询的土壤问题，例如“五指山平均pH是多少”。", None

    sub, filter_notes = extract_filters_from_question(q, df)

    # 1. 具体样点查询
    m_site = re.search(r"[sS](\d{3,5})", q)
    if m_site:
        sid = f"S{int(m_site.group(1)):04d}"
        site_df = df[df["site_id"].astype(str).str.upper() == sid].sort_values("depth_top_cm")
        if site_df.empty:
            return f"数据库中没有找到样点 `{sid}`。", None
        photos = find_site_photos(sid, PHOTO_DIR)
        first = site_df.iloc[0]
        lines = [
            f"**样点 {sid}**（{first['region']} · {first['landuse']} · 母质：{first['parent_material']}）",
            f"- 深度层数：{len(site_df)} 层（{site_df['depth_top_cm'].min():.0f}–{site_df['depth_bottom_cm'].max():.0f} cm）",
            f"- 表层 pH：{float(first['ph']):.2f}（{first['ph_method']}）",
            f"- 表层交换性 Al：{float(first['ex_al']):.2f} cmol/kg，铝饱和度：{float(first['al_sat']):.1f}%",
            f"- CEC：{float(first['cec']):.2f} cmol/kg，健康评分：{float(first['health_score']):.1f}",
            f"- 航拍照片：主库 {len(photos)} 张",
        ]
        show_cols = ["site_id", "layer_no", "depth_top_cm", "depth_bottom_cm", "ph", "ph_method", "ex_al", "cec", "al_sat", "health_score"]
        show_cols = [c for c in show_cols if c in site_df.columns]
        return "\n".join(lines), site_df[show_cols]

    # 2. 治理/改良建议
    if any(k in q for k in ("改良", "治理", "建议", "石灰", "怎么调理", "措施")):
        target = sub if not sub.empty else df
        mean_ph = float(target["ph"].mean())
        mean_al = float(target["al_sat"].mean())
        high_al_cnt = int((target["al_sat"] > 23.5).sum())
        scope = "、".join(filter_notes) if filter_notes else "全库"
        suggestions = [
            f"**{scope}酸化治理与改良建议**（样本记录 {len(target)} 条）",
            f"- 当前均值：pH {mean_ph:.2f}，铝饱和度 {mean_al:.1f}%，铝饱和度>23.5% 的记录 {high_al_cnt} 条。",
            "- **优先治理单元**：pH < 4.5 或铝饱和度 > 23.5% 的表土样点，建议列为首批石灰/白云石调酸对象。",
            "- **调酸措施**：施用农用石灰或白云石粉，结合有机肥/生物炭/秸秆还田，提升交换性钙镁并降低交换性铝；避免单次过量导致微量元素固定。",
            "- **农艺配套**：酸性缺磷地块采用磷肥条施/穴施或与有机物料配施，减少铁铝固定；选择耐铝作物品种（如部分木薯、茶树、特定牧草）并配套深松改土。",
            "- **动态监测**：治理后按 1–2 年周期复测表层 pH、交换性 Al 与铝饱和度，在数据库中持续追踪变化。",
        ]
        return "\n".join(suggestions), None

    # 3. 条件筛选（高于/低于/超过/小于 数值）
    num_match = re.search(r"(\d+(?:\.\d+)?)", q)
    metric_col = parse_metric(q)
    if num_match and metric_col and any(
        k in q for k in ("高于", "超过", "大于", ">", "低于", "小于", "不足", "<")
    ):
        val = float(num_match.group(1))
        is_gt = any(k in q for k in ("高于", "超过", "大于", ">"))
        col_series = pd.to_numeric(sub[metric_col], errors="coerce")
        hit = sub[col_series > val] if is_gt else sub[col_series < val]
        if hit.empty:
            return f"当前筛选条件下没有找到 {METRIC_LABELS.get(metric_col, (metric_col, ''))[0]} {'>' if is_gt else '<'} {val} 的记录。", None
        site_cnt = hit["site_id"].nunique()
        label, unit = METRIC_LABELS.get(metric_col, (metric_col, ""))
        text = (
            f"在{'、'.join(filter_notes) if filter_notes else '全库'}中，"
            f"**{label} {'>' if is_gt else '<'} {val}{unit}** 的记录有 **{len(hit)}** 条，涉及 **{site_cnt}** 个样点。"
        )
        show_cols = ["site_id", "region", "landuse", "depth_top_cm", "ph", "ph_method", "al_sat", "health_score"]
        show_cols = [c for c in show_cols if c in hit.columns]
        return text, hit[show_cols].sort_values(metric_col, ascending=not is_gt).head(50)

    # 4. 区域 / 土地利用 对比与排名
    if any(k in q for k in ("哪个区域", "对比", "排名", "最高", "最低", "平均", "均值", "概况", "概况".replace("概况", "汇总"))):
        group_col = "region"
        if any(lu.lower() in q_low for lu in df["landuse"].dropna().unique()):
            group_col = "landuse"

        agg = (
            sub.groupby(group_col, as_index=False)
            .agg(
                sites=("site_id", "nunique"),
                records=("site_id", "count"),
                ph_mean=("ph", "mean"),
                al_sat_mean=("al_sat", "mean"),
                health_mean=("health_score", "mean"),
            )
            .round(2)
        )
        metric_col = parse_metric(q) or "ph"
        sort_map = {
            "ph": "ph_mean",
            "al_sat": "al_sat_mean",
            "health_score": "health_mean",
        }
        sort_col = sort_map.get(metric_col, "ph_mean")
        ascending = "最低" in q or "最小" in q
        if "最高" in q or "最大" in q:
            ascending = False
        agg = agg.sort_values(sort_col, ascending=ascending)

        top_name = agg.iloc[0][group_col]
        top_val = agg.iloc[0][sort_col]
        label, unit = METRIC_LABELS.get(metric_col, ("pH", ""))
        trend_word = "最低" if ascending else "最高"
        text = (
            f"按 **{group_col}** 统计（共 {len(agg)} 组），"
            f"{label}均值{trend_word}的是 **{top_name}**（{top_val:.2f}{unit}）。明细见下表："
        )
        return text, agg

    # 5. 总体概况
    if any(k in q for k in ("总体", "总览", "概况", "现状", "多少", "风险", "酸")):
        target = sub if not sub.empty else df
        n_rec = len(target)
        n_site = target["site_id"].nunique()
        mean_ph = float(target["ph"].mean())
        low_ph_ratio = float((target["ph"] < 5.0).mean() * 100)
        mean_al = float(target["al_sat"].mean())
        high_al_cnt = int((target["al_sat"] > 23.5).sum())
        mean_health = float(target["health_score"].mean())
        scope = "、".join(filter_notes) if filter_notes else "全库"
        text = (
            f"**{scope}土壤健康总体概况**\n"
            f"- 记录数：{n_rec} 条，样点数：{n_site} 个\n"
            f"- 平均 pH：{mean_ph:.2f}，pH < 5.0 的记录占比：{low_ph_ratio:.1f}%\n"
            f"- 平均铝饱和度：{mean_al:.1f}%，铝饱和度 > 23.5% 的高风险记录：{high_al_cnt} 条\n"
            f"- 平均健康评分：{mean_health:.1f}"
        )
        return text, None

    return (
        "我可以回答以下类型的问题：\n"
        "- `数据库总体酸度情况怎么样`\n"
        "- `五指山的平均pH是多少` / `哪个区域健康评分最高`\n"
        "- `pH低于4.5的样点有哪些` / `铝饱和度超过20%的样点`\n"
        "- `S0059的详细信息` / `S0059有照片吗`\n"
        "- `pH低于4.5怎么改良` / `五指山酸化治理建议`",
        None,
    )


def build_data_summary_for_llm(df: pd.DataFrame, question: str) -> str:
    sub, _ = extract_filters_from_question(question, df)
    target = sub if not sub.empty else df
    region_agg = (
        target.groupby("region", as_index=False)
        .agg(
            sites=("site_id", "nunique"),
            ph_mean=("ph", "mean"),
            al_sat_mean=("al_sat", "mean"),
            health_mean=("health_score", "mean"),
        )
        .round(2)
    )
    return json.dumps(
        {
            "filtered_records": len(target),
            "unique_sites": int(target["site_id"].nunique()),
            "mean_ph": round(float(target["ph"].mean()), 2),
            "mean_al_sat": round(float(target["al_sat"].mean()), 2),
            "mean_health": round(float(target["health_score"].mean()), 2),
            "high_al_sites": int((target["al_sat"] > 23.5).sum()),
            "region_summary": region_agg.to_dict(orient="records"),
        },
        ensure_ascii=False,
    )


def answer_question(question: str, df: pd.DataFrame) -> tuple[str, Optional[pd.DataFrame]]:
    summary = build_data_summary_for_llm(df, question)
    llm_ans = call_llm_answer(question, summary)
    _, table_df = local_smart_qa(question, df)
    if llm_ans:
        return llm_ans, table_df
    return local_smart_qa(question, df)


def build_hover_html(row: pd.Series) -> str:
    site_id = str(row["site_id"])
    region = html.escape(str(row.get("region", "")))
    landuse = html.escape(str(row.get("landuse", "")))
    ph = float(row["ph"]) if pd.notna(row.get("ph")) else np.nan
    ph_method = html.escape(str(row.get("ph_method", "")))
    al_sat = float(row["al_sat"]) if pd.notna(row.get("al_sat")) else np.nan
    health = float(row["health_score"]) if pd.notna(row.get("health_score")) else np.nan

    photos = find_site_photos(site_id, PHOTO_DIR)
    photo_html = ""
    if photos:
        for p in photos[:2]:
            uri = encode_photo_data_uri(str(p), p.stat().st_mtime)
            photo_html += (
                f'<img src="{uri}" '
                f'style="width:100%; max-height:150px; object-fit:cover; '
                f'border-radius:6px; margin-top:6px; display:block;" />'
            )
        if len(photos) > 2:
            photo_html += (
                f'<div style="font-size:11px; color:#777; margin-top:3px;">'
                f'共 {len(photos)} 张，仅预览前 2 张</div>'
            )
    else:
        photo_html = (
            '<div style="font-size:11px; color:#999; margin-top:6px;">'
            '暂无航拍照片</div>'
        )

    return f"""
    <div style="width:220px; font-family:Microsoft YaHei, sans-serif; line-height:1.45;">
      <div style="font-size:14px; font-weight:700; margin-bottom:3px;">样点 {html.escape(site_id)}</div>
      <div style="font-size:12px; color:#555; margin-bottom:5px;">{region} · {landuse}</div>
      <div style="font-size:12px;">
        pH：<b>{ph:.2f}</b>（{ph_method}）<br/>
        铝饱和度：<b>{al_sat:.1f}%</b><br/>
        健康评分：<b>{health:.1f}</b>
      </div>
      {photo_html}
    </div>
    """


def approve_staging_to_master(reviewer: str) -> tuple[int, int]:
    staging_df = pd.DataFrame()
    if STAGING_PATH.exists() and STAGING_PATH.stat().st_size > 0:
        try:
            staging_df = pd.read_csv(STAGING_PATH)
        except Exception:
            staging_df = pd.DataFrame()

    pending_photo_df = load_pending_photos()

    if staging_df.empty and pending_photo_df.empty:
        staged_files = [
            p for p in STAGING_PHOTO_DIR.iterdir()
            if p.is_file() and p.suffix.lower() in ALLOWED_PHOTO_EXT
        ] if STAGING_PHOTO_DIR.exists() else []
        if not staged_files:
            return 0, 0

    master_df = pd.read_parquet(DATA_PATH)
    master_cols = list(master_df.columns)

    loaded_count = 0
    moved_photo_count = 0
    audit_rows = []

    if not staging_df.empty:
        for _, row in staging_df.iterrows():
            rec = row.to_dict()

            if "parent_material" not in rec or pd.isna(rec.get("parent_material")):
                rec["parent_material"] = "未知"
            if "lab" not in rec or pd.isna(rec.get("lab")):
                rec["lab"] = "网页录入"
            for col in ("ex_ca", "ex_mg", "olsen_p_mg_kg", "available_k_mg_kg"):
                if col not in rec:
                    rec[col] = np.nan
            if "p_method" not in rec:
                rec["p_method"] = None

            ph_val = float(rec["ph"])
            al_sat_val = float(rec["al_sat"]) if pd.notna(rec.get("al_sat")) else 0.0
            if "health_score" not in rec or pd.isna(rec.get("health_score")):
                rec["health_score"] = compute_health_score(ph_val, al_sat_val)

            site_id = str(rec["site_id"])
            depth_top = float(rec["depth_top_cm"])

            existing_mask = (
                (master_df["site_id"].astype(str) == site_id)
                & (master_df["depth_top_cm"].astype(float) == depth_top)
            )

            if existing_mask.any():
                for col in master_cols:
                    if col in rec and pd.notna(rec[col]):
                        master_df.loc[existing_mask, col] = rec[col]
                action = "更新"
            else:
                same_site = master_df[master_df["site_id"].astype(str) == site_id]
                next_layer = (
                    int(same_site["layer_no"].max()) + 1
                    if len(same_site) > 0 and pd.notna(same_site["layer_no"].max())
                    else 1
                )
                rec["layer_no"] = next_layer
                if "profile_id" not in rec or pd.isna(rec.get("profile_id")):
                    rec["profile_id"] = site_id

                new_row = {col: rec.get(col, np.nan) for col in master_cols}
                master_df = pd.concat([master_df, pd.DataFrame([new_row])], ignore_index=True)
                action = "新增"

            photo_names: list[str] = []
            raw_photo_field = rec.get("photo_files")
            if isinstance(raw_photo_field, str) and raw_photo_field.strip():
                photo_names = [x.strip() for x in raw_photo_field.split(";") if x.strip()]
            if photo_names:
                for name in photo_names:
                    if move_staged_photo_to_main(name) is not None:
                        moved_photo_count += 1
            else:
                for p in find_site_photos(site_id, STAGING_PHOTO_DIR):
                    if move_staged_photo_to_main(p.name) is not None:
                        moved_photo_count += 1

            loaded_count += 1
            audit_rows.append({
                "审核时间": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "审核人": reviewer,
                "site_id": site_id,
                "region": rec.get("region"),
                "depth_top_cm": depth_top,
                "ph": rec.get("ph"),
                "ph_method": rec.get("ph_method"),
                "action": action,
                "photo_count": len(photo_names),
            })

    if not pending_photo_df.empty:
        for _, prow in pending_photo_df.iterrows():
            site_id = str(prow.get("site_id", "")).strip()
            fname = str(prow.get("photo_file", "")).strip()
            if not fname:
                continue
            moved = move_staged_photo_to_main(fname)
            if moved is not None:
                moved_photo_count += 1
                audit_rows.append({
                    "审核时间": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    "审核人": reviewer,
                    "site_id": site_id,
                    "region": "",
                    "depth_top_cm": np.nan,
                    "ph": np.nan,
                    "ph_method": "",
                    "action": "照片补充",
                    "photo_count": 1,
                })

    master_df["layer_no"] = pd.to_numeric(master_df["layer_no"], errors="coerce").fillna(1).astype(int)
    master_df.to_parquet(DATA_PATH, index=False)
    master_df.to_csv(RAW_CSV_PATH, index=False, encoding="utf-8-sig")

    try:
        import geopandas as gpd
        from shapely.geometry import Point

        gdf = gpd.GeoDataFrame(
            master_df,
            geometry=[
                Point(xy) for xy in zip(master_df["lon"], master_df["lat"])
            ],
            crs="EPSG:4326",
        )
        gdf.to_file(GPKG_PATH, driver="GPKG")
    except Exception:
        pass

    if audit_rows:
        audit_df = pd.DataFrame(audit_rows)
        if AUDIT_PATH.exists() and AUDIT_PATH.stat().st_size > 0:
            old_audit = pd.read_csv(AUDIT_PATH)
            pd.concat([old_audit, audit_df], ignore_index=True).to_csv(
                AUDIT_PATH, index=False, encoding="utf-8-sig"
            )
        else:
            audit_df.to_csv(AUDIT_PATH, index=False, encoding="utf-8-sig")

    staging_df.iloc[0:0].to_csv(STAGING_PATH, index=False, encoding="utf-8-sig")
    pending_photo_df.iloc[0:0].to_csv(PENDING_PHOTO_PATH, index=False, encoding="utf-8-sig")
    clear_staging_photos()
    return loaded_count, moved_photo_count


if not DATA_PATH.exists():
    st.error("未找到 data/standardized/soil.parquet，请先运行 python generate_sample_data.py")
    st.stop()

logo_path = get_logo_path()
df = load_data()
st.session_state.setdefault("selected_site", None)
st.session_state.setdefault("is_admin", False)
st.session_state.setdefault("upload_nonce", 0)
st.session_state.setdefault("qa_messages", [])

# ---------- 侧边栏 ----------
with st.sidebar:
    if logo_path is not None:
        st.image(str(logo_path), width="stretch")
        st.markdown("<div style='height:0.3rem;'></div>", unsafe_allow_html=True)

    st.header("筛选条件")
    regions = st.multiselect("区域", sorted(df["region"].dropna().unique()))
    landuse = st.multiselect("土地利用", sorted(df["landuse"].dropna().unique()))
    methods = st.multiselect("pH 测定方法", sorted(df["ph_method"].dropna().unique()))
    ph_range = st.slider("pH 范围", 3.8, 7.2, (4.2, 6.5), 0.1)
    depth_max = st.slider("深度上限 (cm)", 0, 100, 60, 10)
    color_by = st.selectbox(
        "地图上色字段",
        ["ph", "al_sat", "health_score", "soc_g_kg"],
    )

    st.divider()

    with st.expander("🎨 背景颜色与透明度设置", expanded=False):
        preset = st.selectbox(
            "快速预设",
            ["默认浅色", "农田浅绿半透", "深色半透明", "暖土半透明"],
            key="theme_preset_selector",
        )
        if st.button("应用预设", key="apply_preset_btn"):
            apply_theme_preset(preset)
            st.rerun()

        st.markdown("**1. 主背景**")
        st.color_picker("主背景颜色", key="bg_color")
        st.slider("主背景透明度", 0.0, 1.0, step=0.05, key="bg_alpha")

        st.markdown("**2. 底层画布（透明度透出颜色）**")
        st.color_picker("底层渐变左/上色", key="canvas_top")
        st.color_picker("底层渐变右/下色", key="canvas_bottom")

        st.markdown("**3. 侧边栏背景**")
        st.color_picker("侧边栏颜色", key="sidebar_color")
        st.slider("侧边栏透明度", 0.0, 1.0, step=0.05, key="sidebar_alpha")

        st.markdown("**4. 卡片/面板背景**")
        st.color_picker("卡片颜色", key="card_color")
        st.slider("卡片透明度", 0.0, 1.0, step=0.05, key="card_alpha")

        st.slider("毛玻璃模糊度 (px)", 0, 20, step=1, key="glass_blur")
        st.selectbox(
            "文字颜色模式",
            ["自动（按亮度）", "强制深色文字", "强制浅色文字"],
            key="text_mode",
        )

        if st.button("恢复默认样式", key="reset_theme_btn"):
            apply_theme_preset("默认浅色")
            st.rerun()

    st.divider()
    st.caption(f"全库记录数：{len(df)}")
    st.caption(f"样点数：{df['site_id'].nunique()}")

    main_photo_total = len([p for p in PHOTO_DIR.iterdir() if p.is_file()]) if PHOTO_DIR.exists() else 0
    staged_photo_total = len([p for p in STAGING_PHOTO_DIR.iterdir() if p.is_file()]) if STAGING_PHOTO_DIR.exists() else 0
    st.caption(f"主库航拍照片：{main_photo_total} 张")
    st.caption(f"暂存区照片：{staged_photo_total} 张")

    staging_count = 0
    if STAGING_PATH.exists() and STAGING_PATH.stat().st_size > 0:
        try:
            staging_count = len(pd.read_csv(STAGING_PATH))
        except Exception:
            staging_count = 0
    if staging_count > 0:
        st.caption(f"暂存区待审核数据：{staging_count} 条")

    st.divider()
    if st.session_state.get("is_admin"):
        st.success("🔓 已解锁审核权限")
        if st.button("退出审核模式"):
            st.session_state["is_admin"] = False
            st.rerun()
    else:
        st.caption("🔒 当前为普通浏览/采集模式")
        st.caption("审核入库需输入密码解锁")

# ---------- 动态主题 CSS ----------
bg_rgba = hex_to_rgba(st.session_state["bg_color"], st.session_state["bg_alpha"])
sidebar_rgba = hex_to_rgba(st.session_state["sidebar_color"], st.session_state["sidebar_alpha"])
card_rgba = hex_to_rgba(st.session_state["card_color"], st.session_state["card_alpha"])
canvas_top = st.session_state["canvas_top"]
canvas_bottom = st.session_state["canvas_bottom"]
blur_px = int(st.session_state["glass_blur"])

lum = perceived_luminance(
    st.session_state["bg_color"],
    float(st.session_state["bg_alpha"]),
    canvas_top,
    canvas_bottom,
)

text_mode_val = st.session_state["text_mode"]
if text_mode_val == "强制深色文字":
    text_color = "#111827"
elif text_mode_val == "强制浅色文字":
    text_color = "#f8fafc"
else:
    text_color = "#111827" if lum > 0.52 else "#f8fafc"

is_light_text = text_color.lower() in ("#f8fafc", "#ffffff")
border_rgba = "rgba(255, 255, 255, 0.22)" if is_light_text else "rgba(15, 23, 42, 0.14)"
muted_text = "rgba(248, 250, 252, 0.78)" if is_light_text else "rgba(17, 24, 39, 0.72)"

st.markdown(
    f"""
    <style>
    [data-testid="stHeader"] {{
        background: transparent !important;
    }}
    .stApp {{
        background: linear-gradient(135deg, {canvas_top} 0%, {canvas_bottom} 100%) !important;
    }}
    [data-testid="stAppViewContainer"] {{
        background-color: {bg_rgba} !important;
        backdrop-filter: blur({blur_px}px);
    }}
    .main .block-container {{
        background: transparent !important;
    }}
    [data-testid="stSidebar"] {{
        background-color: {sidebar_rgba} !important;
        backdrop-filter: blur({blur_px}px);
        border-right: 1px solid {border_rgba} !important;
    }}
    [data-testid="stSidebar"] > div:first-child,
    [data-testid="stSidebarContent"] {{
        background-color: transparent !important;
    }}
    [data-testid="stSidebarHeader"] {{
        padding: 0.25rem 0.35rem !important;
        height: auto !important;
        min-height: 1.6rem !important;
    }}
    [data-testid="stSidebarUserContent"] {{
        padding-top: 0.25rem !important;
        padding-left: 0.35rem !important;
        padding-right: 0.35rem !important;
    }}
    [data-testid="stMetric"],
    [data-testid="stExpander"],
    [data-testid="stVerticalBlockBorderWrapper"],
    div[data-testid="stForm"],
    [data-testid="stDataFrame"],
    [data-testid="stChatMessage"] {{
        background-color: {card_rgba} !important;
        border: 1px solid {border_rgba} !important;
        border-radius: 10px !important;
    }}
    [data-testid="stExpander"] details {{
        background-color: transparent !important;
    }}
    [data-testid="stMetric"] {{
        padding: 0.55rem 0.75rem !important;
    }}
    div[data-baseweb="select"] > div,
    div[data-baseweb="input"] > div,
    div[data-baseweb="base-input"],
    textarea {{
        background-color: {card_rgba} !important;
        color: {text_color} !important;
        border-color: {border_rgba} !important;
    }}
    .stApp h1, .stApp h2, .stApp h3, .stApp h4, .stApp h5, .stApp h6,
    .stApp p, .stApp label, .stApp .stMarkdown,
    [data-testid="stSidebar"] h1, [data-testid="stSidebar"] h2,
    [data-testid="stSidebar"] h3, [data-testid="stSidebar"] h4,
    [data-testid="stSidebar"] p, [data-testid="stSidebar"] label {{
        color: {text_color} !important;
    }}
    [data-testid="stCaptionContainer"], .stCaption, small {{
        color: {muted_text} !important;
    }}
    button[kind="primary"] {{
        color: #ffffff !important;
    }}
    </style>
    """,
    unsafe_allow_html=True,
)

st.title("热带酸性土壤健康专项数据库 v2026.1（模拟样本）")
st.caption(
    "当前为随机生成的演示数据，非真实观测；替换 data/standardized/soil.parquet 即可接入真实数据。"
)

if st.session_state.get("flash_msg"):
    st.success(st.session_state.pop("flash_msg"))

mask = df["ph"].between(*ph_range) & (df["depth_top_cm"] <= depth_max)
if regions:
    mask &= df["region"].isin(regions)
if landuse:
    mask &= df["landuse"].isin(landuse)
if methods:
    mask &= df["ph_method"].isin(methods)

sub = df[mask].copy()
sub["_row_key"] = sub.index

# ---------- 智能问答助手 ----------
with st.expander("🤖 智能问答助手（土壤诊断 / 数据查询）", expanded=False):
    st.caption("支持自然语言查询数据统计、样点详情、条件筛选及酸化治理建议；未配置大模型时默认使用本地智能解析。")

    quick_cols = st.columns(4)
    quick_questions = [
        "数据库总体酸度情况怎么样",
        "哪个区域pH最低",
        "铝饱和度超过20%的样点有哪些",
        "pH低于4.5怎么改良",
    ]
    for idx, qq in enumerate(quick_questions):
        if quick_cols[idx].button(qq, key=f"quick_qa_{idx}", width="stretch"):
            ans_text, ans_table = answer_question(qq, df)
            st.session_state["qa_messages"].append({"role": "user", "content": qq})
            st.session_state["qa_messages"].append({
                "role": "assistant",
                "content": ans_text,
                "table": ans_table.to_dict(orient="records") if ans_table is not None else None,
            })
            st.rerun()

    for msg in st.session_state["qa_messages"][-6:]:
        with st.chat_message(msg["role"]):
            st.markdown(msg["content"])
            if msg.get("table"):
                st.dataframe(pd.DataFrame(msg["table"]), width="stretch", hide_index=True)

    with st.form("qa_form", clear_on_submit=True):
        qc1, qc2 = st.columns([4.5, 1])
        user_q = qc1.text_input(
            "输入问题",
            placeholder="例如：五指山的平均pH是多少 / S0059的详情 / 铝饱和度超过20%的样点",
            label_visibility="collapsed",
        )
        ask_submitted = qc2.form_submit_button("提问", type="primary", width="stretch")

    if ask_submitted and user_q.strip():
        ans_text, ans_table = answer_question(user_q.strip(), df)
        st.session_state["qa_messages"].append({"role": "user", "content": user_q.strip()})
        st.session_state["qa_messages"].append({
            "role": "assistant",
            "content": ans_text,
            "table": ans_table.to_dict(orient="records") if ans_table is not None else None,
        })
        st.rerun()

    if st.session_state["qa_messages"]:
        if st.button("清空问答记录", key="clear_qa_btn"):
            st.session_state["qa_messages"] = []
            st.rerun()

# ---------- 地图 ----------
st.subheader("样点分布与诊断结果")
st.caption("鼠标悬浮在样点上：弹出航拍照片与关键指标；点击样点：下方左侧上下堆叠剖面折线图与区域柱状图，右侧并排显示采样点照片。")

if sub.empty:
    st.warning("当前筛选条件下没有样点，请放宽侧边栏筛选范围。")
    map_df = sub.copy()
else:
    map_df = (
        sub.sort_values(["site_id", "depth_top_cm"])
        .groupby("site_id", as_index=False)
        .first()
        .copy()
    )

    color_scale = "RdYlGn" if color_by in ("ph", "health_score") else "RdYlGn_r"
    vals = pd.to_numeric(map_df[color_by], errors="coerce").fillna(0)
    vmin, vmax = float(vals.min()), float(vals.max())
    if vmax > vmin:
        norm_vals = ((vals - vmin) / (vmax - vmin)).clip(0, 1).tolist()
    else:
        norm_vals = [0.5] * len(vals)
    hex_colors = [rgb_to_hex(c) for c in sample_colorscale(color_scale, norm_vals)]

    center_lat = float(map_df["lat"].mean())
    center_lon = float(map_df["lon"].mean())
    span = max(
        float(map_df["lat"].max() - map_df["lat"].min()),
        float(map_df["lon"].max() - map_df["lon"].min()),
    )
    zoom = 11 if span < 0.2 else 9 if span < 0.8 else 8 if span < 2.0 else 7

    fmap = folium.Map(
        location=[center_lat, center_lon],
        zoom_start=zoom,
        tiles="OpenStreetMap",
        control_scale=True,
    )

    for idx, row in map_df.reset_index(drop=True).iterrows():
        hover_html = build_hover_html(row)
        folium.CircleMarker(
            location=[float(row["lat"]), float(row["lon"])],
            radius=7,
            color="#333333",
            weight=1.2,
            fill=True,
            fill_color=hex_colors[idx],
            fill_opacity=0.92,
            tooltip=folium.Tooltip(hover_html, sticky=True),
        ).add_to(fmap)

    st.caption(f"当前上色字段：{color_by}（范围 {vmin:.2f} ~ {vmax:.2f}）")

    map_data = st_folium(
        fmap,
        height=520,
        use_container_width=True,
        returned_objects=["last_clicked"],
    )

    if map_data and map_data.get("last_clicked"):
        lc = map_data["last_clicked"]
        dist2 = (map_df["lon"] - float(lc["lng"])) ** 2 + (map_df["lat"] - float(lc["lat"])) ** 2
        nearest_idx = dist2.idxmin()
        tol = max(span * 0.08, 0.03)
        if float(dist2.loc[nearest_idx]) <= tol ** 2:
            st.session_state["selected_site"] = str(map_df.loc[nearest_idx, "site_id"])

selected_site: Optional[str] = st.session_state.get("selected_site")

# ---------- 点击详情：左列上下堆叠折线图+柱状图，右列显示照片+上传 ----------
if selected_site:
    site_all = df[df["site_id"] == selected_site].sort_values("depth_top_cm")
    site_sub = sub[sub["site_id"] == selected_site].sort_values("depth_top_cm")

    if len(site_all) == 0:
        st.warning("选中的样点不在全库中，请重新点击地图。")
        st.session_state["selected_site"] = None
    elif len(site_sub) == 0:
        st.info("该样点当前不在筛选结果中，请放宽筛选条件或重新点击地图样点。")
    else:
        hit_row = site_sub.iloc[0]
        site_region = str(hit_row["region"])

        st.markdown(
            f"### 样点 {selected_site} 分析结果（{site_region} · {hit_row['landuse']} · "
            f"当前命中层 {float(hit_row['depth_top_cm']):.0f}–{float(hit_row['depth_bottom_cm']):.0f} cm）"
        )

        c1, c2, c3, c4, c5 = st.columns(5)
        c1.metric("pH（当前层）", f"{float(hit_row['ph']):.2f}（{hit_row['ph_method']}）")
        c2.metric("交换性 Al", f"{float(hit_row['ex_al']):.2f} cmol/kg")
        c3.metric("铝饱和度", f"{float(hit_row['al_sat']):.1f}%")
        c4.metric("CEC", f"{float(hit_row['cec']):.2f} cmol/kg")
        c5.metric("健康评分", f"{float(hit_row['health_score']):.1f}")

        region_sub = sub[sub["region"] == site_region]
        col_charts, col_photo = st.columns([1.25, 0.95])

        with col_charts:
            fig_line = make_subplots(specs=[[{"secondary_y": True}]])  # type: ignore[list-item]
            fig_line.add_trace(
                go.Scatter(
                    x=site_all["depth_top_cm"],
                    y=site_all["ph"],
                    mode="lines+markers",
                    name="pH",
                    marker={"size": 7},
                ),
                secondary_y=False,
            )
            fig_line.add_trace(
                go.Scatter(
                    x=site_all["depth_top_cm"],
                    y=site_all["al_sat"],
                    mode="lines+markers",
                    name="铝饱和度 (%)",
                    marker={"size": 7},
                ),
                secondary_y=True,
            )
            fig_line.add_trace(
                go.Scatter(
                    x=[float(hit_row["depth_top_cm"])],
                    y=[float(hit_row["ph"])],
                    mode="markers",
                    name="当前命中层(pH)",
                    marker={"size": 12, "color": "red", "symbol": "diamond"},
                ),
                secondary_y=False,
            )
            fig_line.update_xaxes(title_text="深度 (cm)")
            fig_line.update_yaxes(title_text="pH", secondary_y=False)
            fig_line.update_yaxes(title_text="铝饱和度 (%)", secondary_y=True)
            fig_line.update_layout(
                **{
                    "title": "该样点全剖面随深度变化（pH / 铝饱和度）",
                    "height": 350,
                    "margin": {"l": 10, "r": 10, "t": 50, "b": 10},
                    "paper_bgcolor": "rgba(0,0,0,0)",
                    "plot_bgcolor": "rgba(0,0,0,0)",
                    "font": {"color": text_color},
                }
            )
            st.plotly_chart(fig_line, width="stretch")

            hist_col = (
                color_by
                if color_by in ("ph", "al_sat", "soc_g_kg", "health_score")
                else "ph"
            )
            region_hist = region_sub if len(region_sub) >= 3 else sub

            fig_hist = px.histogram(
                region_hist,
                x=hist_col,
                nbins=15,
                title=f"{site_region if len(region_sub) >= 3 else '当前筛选'} 的 {hist_col} 分布",
                opacity=0.75,
            )
            fig_hist.add_vline(
                x=float(hit_row[hist_col]),
                line_dash="dash",
                line_color="red",
                annotation_text=f"当前层 {float(hit_row[hist_col]):.2f}",
                annotation_position="top",
            )
            fig_hist.update_layout(
                **{
                    "height": 330,
                    "margin": {"l": 10, "r": 10, "t": 50, "b": 10},
                    "paper_bgcolor": "rgba(0,0,0,0)",
                    "plot_bgcolor": "rgba(0,0,0,0)",
                    "font": {"color": text_color},
                }
            )
            st.plotly_chart(fig_hist, width="stretch")

        with col_photo:
            st.markdown("#### 📷 采样点航拍照片")
            photos = find_site_photos(selected_site, PHOTO_DIR)
            pending_photos = find_site_photos(selected_site, STAGING_PHOTO_DIR)

            if not photos and not pending_photos:
                st.info(
                    f"样点 {selected_site} 暂无已入库航拍照片。\n\n"
                    "可以直接在下方上传，审核通过后显示。"
                )
            else:
                all_show = [(p, "主库") for p in photos[:3]] + [(p, "待审核") for p in pending_photos[:2]]
                st.caption(f"已入库 {len(photos)} 张，待审核 {len(pending_photos)} 张")
                for p, tag in all_show:
                    st.image(
                        str(p),
                        caption=f"[{tag}] {p.name}",
                        width="stretch",
                    )
                if len(photos) + len(pending_photos) > len(all_show):
                    st.caption("仅展示前几张，完整图片在审核/入库后可见。")

            with st.expander("📤 上传/补充该点位照片（暂存，待审核）", expanded=False):
                quick_key = f"quick_photo_{selected_site}_{st.session_state['upload_nonce']}"
                quick_files = st.file_uploader(
                    "选择该点位照片（可多选）",
                    type=["jpg", "jpeg", "png", "webp", "bmp"],
                    accept_multiple_files=True,
                    key=quick_key,
                )
                if st.button("提交照片到暂存区", key=f"quick_submit_{selected_site}"):
                    if not quick_files:
                        st.warning("请先选择至少一张照片。")
                    else:
                        saved_paths, saved_names = stage_uploaded_photos(selected_site, quick_files)
                        if saved_names:
                            append_pending_photos(selected_site, saved_names)
                            st.session_state["upload_nonce"] += 1
                            st.session_state["flash_msg"] = (
                                f"已为样点 {selected_site} 暂存 {len(saved_names)} 张照片。"
                                "请在页面底部“暂存区审核与入库”中解锁审核。"
                            )
                            st.rerun()

        st.markdown("#### 区域均值对比（当前筛选范围内）")
        region_summary = (
            sub.groupby("region", as_index=False)
            .agg(
                records=("site_id", "count"),
                sites=("site_id", "nunique"),
                ph_mean=("ph", "mean"),
                al_sat_mean=("al_sat", "mean"),
                health_mean=("health_score", "mean"),
            )
            .sort_values("ph_mean")
            .round(2)
        )
        st.dataframe(region_summary, width="stretch", hide_index=True)
else:
    if not sub.empty:
        st.info("💡 鼠标悬浮样点可看航拍照片；点击样点后，下方左侧上下显示剖面折线图与区域柱状图，右侧显示采样点航拍照片及上传入口。")

# ---------- 表格 + 下载 ----------
st.subheader("原始数据表（当前筛选）")
show_cols = [c for c in sub.columns if c != "_row_key"]
st.dataframe(sub[show_cols], width="stretch", height=300)

st.download_button(
    "下载当前筛选结果 CSV",
    sub[show_cols].to_csv(index=False).encode("utf-8-sig"),
    file_name=f"soil_subset_{date.today().isoformat()}.csv",
    mime="text/csv",
)

# ---------- 底部录入（含照片上传） ----------
st.divider()
with st.expander("📥 录入新数据与航拍照片（写入暂存区，待审核）", expanded=False):
    photo_uploader_key = f"photo_uploader_{st.session_state['upload_nonce']}"

    with st.form("entry_form"):
        c1, c2, c3 = st.columns(3)

        site_id_input = c1.text_input("样点编号", "S9999")
        region_input = c2.selectbox("区域", sorted(df["region"].unique()))
        landuse_input = c3.selectbox("土地利用", sorted(df["landuse"].unique()))

        lon_input = c1.number_input("经度", 100.0, 115.0, 109.5, format="%.6f")
        lat_input = c2.number_input("纬度", 15.0, 25.0, 19.0, format="%.6f")
        depth_top = c3.number_input("上深度 cm", 0, 100, 0)
        depth_bottom = c1.number_input("下深度 cm", 1, 120, 10)

        ph_input = c2.number_input("pH", 3.8, 7.2, 5.2, 0.1)
        ph_method_input = c3.selectbox("pH 方法", ["H2O", "KCl", "CaCl2"])
        ex_al_input = c1.number_input("交换性 Al (cmol/kg)", 0.0, 20.0, 1.0, 0.1)
        cec_input = c2.number_input("CEC (cmol/kg)", 0.0, 50.0, 10.0, 0.5)
        cec_method_input = c3.selectbox("CEC 方法", ["NH4OAc", "BaCl2"])
        soc_input = c1.number_input("有机碳 (g/kg)", 0.0, 200.0, 15.0, 0.5)

        uploaded_photos = st.file_uploader(
            "上传该采样点的航拍/现场照片（可多选，支持 jpg/png/webp/bmp）",
            type=["jpg", "jpeg", "png", "webp", "bmp"],
            accept_multiple_files=True,
            key=photo_uploader_key,
        )

        submitted = st.form_submit_button("提交到暂存区")

    if submitted:
        saved_paths: list[Path] = []
        try:
            rec = SoilLayer(
                site_id=site_id_input,
                region=region_input,
                lon=lon_input,
                lat=lat_input,
                depth_top_cm=depth_top,
                depth_bottom_cm=depth_bottom,
                ph=ph_input,
                ph_method=ph_method_input,
                ex_al=ex_al_input,
                cec=cec_input,
                cec_method=cec_method_input,
                soc_g_kg=soc_input,
            )

            saved_paths, saved_photo_names = stage_uploaded_photos(site_id_input, uploaded_photos or [])

            row: dict[str, Any] = rec.model_dump()
            row.update(
                {
                    "landuse": landuse_input,
                    "al_sat": round(float(ex_al_input) / float(cec_input) * 100, 1)
                    if cec_input and cec_input > 0
                    else None,
                    "health_score": None,
                    "sampling_date": date.today().isoformat(),
                    "source": "网页录入",
                    "layer_no": 1,
                    "profile_id": site_id_input,
                    "status": "待审核",
                    "photo_files": ";".join(saved_photo_names),
                }
            )
            new_df = pd.DataFrame([row])

            if STAGING_PATH.exists() and STAGING_PATH.stat().st_size > 0:
                old = pd.read_csv(STAGING_PATH)
                pd.concat([old, new_df], ignore_index=True).to_csv(
                    STAGING_PATH, index=False, encoding="utf-8-sig"
                )
            else:
                new_df.to_csv(STAGING_PATH, index=False, encoding="utf-8-sig")

            st.session_state["upload_nonce"] += 1
            st.session_state["flash_msg"] = (
                f"已写入暂存区：{site_id_input}，同时保存 {len(saved_photo_names)} 张照片。"
                "审核通过后照片会自动进入主库，并显示在图表旁边和地图悬浮窗。"
            )
            st.rerun()

        except ValidationError as e:
            st.error(f"校验失败：{e.errors()}")
        except Exception as e:
            for p in saved_paths:
                try:
                    p.unlink()
                except Exception:
                    pass
            st.error(f"写入失败：{e}")

# ---------- 暂存区审核与入库（需密码） ----------
with st.expander("🗂️ 暂存区审核与入库（需审核密码）", expanded=False):
    if STAGING_PATH.exists() and STAGING_PATH.stat().st_size > 0:
        try:
            staging_df = pd.read_csv(STAGING_PATH)
        except Exception:
            staging_df = pd.DataFrame()
    else:
        staging_df = pd.DataFrame()

    pending_photo_df = load_pending_photos()

    staged_photos = sorted(
        [p for p in STAGING_PHOTO_DIR.iterdir() if p.is_file() and p.suffix.lower() in ALLOWED_PHOTO_EXT]
    ) if STAGING_PHOTO_DIR.exists() else []

    if staging_df.empty and pending_photo_df.empty and not staged_photos:
        st.info("当前暂存区没有待审核数据或照片。可通过底部录入，或点击地图样点后上传补充照片。")
    else:
        if not staging_df.empty:
            st.warning(f"暂存区有 {len(staging_df)} 条待审核数据记录。")
            st.dataframe(staging_df, width="stretch", height=220)

        if not pending_photo_df.empty:
            st.warning(f"暂存区有 {len(pending_photo_df)} 条待审核照片补充记录。")
            st.dataframe(pending_photo_df, width="stretch", height=160)

        if staged_photos:
            st.markdown("#### 🖼️ 待审核照片预览")
            preview_cols = st.columns(min(4, len(staged_photos)))
            for i, p in enumerate(staged_photos[:8]):
                with preview_cols[i % len(preview_cols)]:
                    st.image(str(p), caption=p.name, width="stretch")
            if len(staged_photos) > 8:
                st.caption(f"仅预览前 8 张，共 {len(staged_photos)} 张。")

        if not st.session_state.get("is_admin"):
            st.markdown("#### 🔒 审核员解锁")
            pwd_input = st.text_input(
                "请输入审核密码",
                type="password",
                key="admin_pwd_input",
                placeholder="输入后点击解锁",
            )
            if st.button("解锁审核权限", type="primary"):
                expected = get_admin_password()
                if hmac.compare_digest(str(pwd_input), str(expected)):
                    st.session_state["is_admin"] = True
                    st.success("密码正确，已解锁审核权限。")
                    st.rerun()
                else:
                    st.error("密码错误，无权审核入库。")
        else:
            st.success("✅ 审核权限已解锁。请确认暂存区数据与照片无误后执行操作。")
            col_a, col_b = st.columns(2)
            with col_a:
                if st.button("✅ 审核通过并写入主库", type="primary"):
                    n, p_cnt = approve_staging_to_master(reviewer="管理员(密码验证)")
                    load_data.clear()
                    st.session_state["flash_msg"] = (
                        f"审核完成：写入/更新 {n} 条数据，迁移 {p_cnt} 张照片到主库，页面已刷新。"
                    )
                    st.rerun()

            with col_b:
                if st.button("🗑️ 驳回并清空暂存区"):
                    staging_df.iloc[0:0].to_csv(
                        STAGING_PATH, index=False, encoding="utf-8-sig"
                    )
                    pending_photo_df.iloc[0:0].to_csv(
                        PENDING_PHOTO_PATH, index=False, encoding="utf-8-sig"
                    )
                    cleared = clear_staging_photos()
                    st.session_state["flash_msg"] = f"暂存区已驳回清空，并删除 {cleared} 张暂存照片。"
                    st.rerun()