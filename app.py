import os
import re
import io
import csv
import json
import math
import hmac
import html
import base64
import shutil
import hashlib
import secrets
import urllib.request
import streamlit as st
import streamlit.components.v1 as components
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
USERS_PATH = Path("data/users.csv")
HAINAN_GEOJSON_PATH = Path("data/hainan.geojson")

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
USERS_PATH.parent.mkdir(parents=True, exist_ok=True)

ALLOWED_PHOTO_EXT = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}

WMO_CODE_MAP = {
    0: "晴朗",
    1: "大部晴朗",
    2: "多云",
    3: "阴天",
    45: "雾",
    48: "沉积霜雾",
    51: "轻度毛毛雨",
    53: "中度毛毛雨",
    55: "浓毛毛雨",
    61: "小雨",
    63: "中雨",
    65: "大雨",
    66: "轻度冻雨",
    67: "强冻雨",
    71: "小雪",
    73: "中雪",
    75: "大雪",
    77: "米雪",
    80: "小阵雨",
    81: "中阵雨",
    82: "强阵雨",
    85: "小阵雪",
    86: "大阵雪",
    95: "雷阵雨",
    96: "雷阵雨伴小冰雹",
    99: "强雷雨伴冰雹",
}


# ---------- 基础配置与安全 ----------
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


def get_llm_config_plain() -> dict[str, str]:
    cfg = {
        "api_key": os.environ.get("LLM_API_KEY", ""),
        "base_url": os.environ.get("LLM_BASE_URL", "https://api.deepseek.com/v1/chat/completions"),
        "model": os.environ.get("LLM_MODEL", "deepseek-chat"),
    }
    try:
        import tomllib
        secrets_path = Path(__file__).resolve().parent / ".streamlit" / "secrets.toml"
        if secrets_path.exists():
            data = tomllib.loads(secrets_path.read_text(encoding="utf-8"))
            if data.get("LLM_API_KEY"):
                cfg["api_key"] = str(data["LLM_API_KEY"])
            if data.get("LLM_BASE_URL"):
                cfg["base_url"] = str(data["LLM_BASE_URL"])
            if data.get("LLM_MODEL"):
                cfg["model"] = str(data["LLM_MODEL"])
    except Exception:
        pass
    return cfg


# ---------- 用户系统 ----------
USER_FIELDS = ["username", "password_hash", "salt", "role", "motto", "created_at", "status"]


def hash_password(password: str, salt: str) -> str:
    dk = hashlib.pbkdf2_hmac(
        "sha256",
        str(password).encode("utf-8"),
        str(salt).encode("utf-8"),
        120_000,
    )
    return dk.hex()


def load_users() -> list[dict[str, str]]:
    if not USERS_PATH.exists():
        return []
    rows: list[dict[str, str]] = []
    with USERS_PATH.open("r", newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        for r in reader:
            if r.get("username"):
                rows.append({k: str(r.get(k, "") or "") for k in USER_FIELDS})
    return rows


def save_users(rows: list[dict[str, str]]) -> None:
    with USERS_PATH.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=USER_FIELDS)
        writer.writeheader()
        for r in rows:
            writer.writerow({k: r.get(k, "") for k in USER_FIELDS})


def ensure_users_file() -> None:
    if not USERS_PATH.exists():
        salt = secrets.token_hex(16)
        pwd_hash = hash_password(get_admin_password(), salt)
        with USERS_PATH.open("w", newline="", encoding="utf-8-sig") as f:
            writer = csv.DictWriter(f, fieldnames=USER_FIELDS)
            writer.writeheader()
            writer.writerow({
                "username": "admin",
                "password_hash": pwd_hash,
                "salt": salt,
                "role": "admin",
                "motto": "守护热带土壤健康",
                "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "status": "active",
            })
        return

    rows = load_users()
    has_admin_role = any(str(r.get("role", "")).lower() == "admin" for r in rows)
    if not has_admin_role:
        salt = secrets.token_hex(16)
        pwd_hash = hash_password(get_admin_password(), salt)
        rows.append({
            "username": "admin",
            "password_hash": pwd_hash,
            "salt": salt,
            "role": "admin",
            "motto": "守护热带土壤健康",
            "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "status": "active",
        })
    save_users(rows)


def find_user(username: str) -> Optional[dict[str, str]]:
    uname = str(username).strip().lower()
    for r in load_users():
        if str(r.get("username", "")).strip().lower() == uname:
            return r
    return None


def verify_user(username: str, password: str) -> Optional[dict[str, str]]:
    user = find_user(username)
    if not user:
        return None
    if str(user.get("status", "active")).lower() != "active":
        return None
    salt = str(user.get("salt", ""))
    expected = str(user.get("password_hash", ""))
    actual = hash_password(password, salt)
    if hmac.compare_digest(actual, expected):
        return user
    return None


def register_user(username: str, password: str, role: str = "member", motto: str = "") -> tuple[bool, str]:
    uname = str(username).strip()
    if len(uname) < 3:
        return False, "用户名至少 3 个字符。"
    if len(str(password)) < 6:
        return False, "密码至少 6 个字符。"
    if find_user(uname) is not None:
        return False, "该用户名已存在。"

    salt = secrets.token_hex(16)
    pwd_hash = hash_password(password, salt)
    rows = load_users()
    rows.append({
        "username": uname,
        "password_hash": pwd_hash,
        "salt": salt,
        "role": role,
        "motto": str(motto).strip()[:80],
        "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "status": "active",
    })
    save_users(rows)
    return True, "注册成功，请登录。"


def update_user_profile(old_username: str, new_username: str, new_motto: str) -> tuple[bool, str, Optional[dict[str, str]]]:
    old_uname = str(old_username).strip()
    new_uname = str(new_username).strip()
    motto_clean = str(new_motto).strip()[:80]

    if len(new_uname) < 3:
        return False, "用户名至少 3 个字符。", None

    rows = load_users()
    target_idx = None
    for i, r in enumerate(rows):
        if str(r.get("username", "")).strip().lower() == old_uname.lower():
            target_idx = i
            break

    if target_idx is None:
        return False, "未找到当前用户记录。", None

    for i, r in enumerate(rows):
        if i != target_idx and str(r.get("username", "")).strip().lower() == new_uname.lower():
            return False, f"用户名 `{new_uname}` 已被占用，请换一个。", None

    rows[target_idx]["username"] = new_uname
    rows[target_idx]["motto"] = motto_clean
    save_users(rows)
    return True, "资料已更新。", rows[target_idx]


# ---------- 数据模型与工具 ----------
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


def find_site_photos(
    site_id: str,
    directory: Path = PHOTO_DIR,
    sampling_date: Optional[str] = None,
) -> list[Path]:
    if not directory.exists():
        return []
    sid = str(site_id).strip().lower()
    date_digits = re.sub(r"\D", "", str(sampling_date or "").strip())
    exact_photos: list[Path] = []
    generic_photos: list[Path] = []

    for p in sorted(directory.iterdir()):
        if not p.is_file() or p.suffix.lower() not in ALLOWED_PHOTO_EXT:
            continue
        stem = p.stem.lower()
        if not (stem == sid or stem.startswith(sid + "_") or stem.startswith(sid + "-")):
            continue
        if date_digits and date_digits in re.sub(r"\D", "", stem):
            exact_photos.append(p)
        else:
            generic_photos.append(p)
    return exact_photos + generic_photos


def get_unique_photo_path(site_id: str, ext: str, sampling_date: Optional[str] = None) -> Path:
    base_sid = re.sub(r"[^\w\-]", "_", str(site_id).strip())
    if sampling_date:
        date_tag = re.sub(r"\D", "", str(sampling_date).strip())
        if date_tag:
            base_sid = f"{base_sid}_{date_tag}"
    ext = ext.lower() if ext.lower() in ALLOWED_PHOTO_EXT else ".jpg"

    def exists_in_any(name: str) -> bool:
        return (STAGING_PHOTO_DIR / name).exists() or (PHOTO_DIR / name).exists()

    base = f"{base_sid}{ext}"
    if not exists_in_any(base):
        return STAGING_PHOTO_DIR / base

    i = 1
    while exists_in_any(f"{base_sid}_{i}{ext}"):
        i += 1
    return STAGING_PHOTO_DIR / f"{base_sid}_{i}{ext}"


def stage_uploaded_photos(
    site_id: str,
    uploaded_files: list[Any],
    sampling_date: Optional[str] = None,
) -> tuple[list[Path], list[str]]:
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
        target = get_unique_photo_path(site_id, ext, sampling_date=sampling_date)
        target.write_bytes(uf.getvalue())
        saved_paths.append(target)
        saved_names.append(target.name)
    return saved_paths, saved_names


def append_pending_photos(
    site_id: str,
    photo_names: list[str],
    submitted_by: str,
    sampling_date: Optional[str] = None,
) -> None:
    if not photo_names:
        return
    rows = [
        {
            "upload_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "site_id": str(site_id),
            "sampling_date": str(sampling_date or ""),
            "photo_file": name,
            "submitted_by": submitted_by,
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


def blend_rgb(
    fg_hex: str,
    fg_alpha: float,
    bg_hex: str,
    bg_alpha: float,
    canvas_top_hex: str,
    canvas_bottom_hex: str,
) -> tuple[int, int, int]:
    fr, fg, fb = hex_to_rgb(fg_hex)
    br, bg, bb = hex_to_rgb(bg_hex)
    cr1, cg1, cb1 = hex_to_rgb(canvas_top_hex)
    cr2, cg2, cb2 = hex_to_rgb(canvas_bottom_hex)
    cr, cg, cb = (cr1 + cr2) / 2, (cg1 + cg2) / 2, (cb1 + cb2) / 2

    a_bg = max(0.0, min(1.0, float(bg_alpha)))
    r1 = br * a_bg + cr * (1 - a_bg)
    g1 = bg * a_bg + cg * (1 - a_bg)
    b1 = bb * a_bg + cb * (1 - a_bg)

    a_fg = max(0.0, min(1.0, float(fg_alpha)))
    r = fr * a_fg + r1 * (1 - a_fg)
    g = fg * a_fg + g1 * (1 - a_fg)
    b = fb * a_fg + b1 * (1 - a_fg)
    return int(round(r)), int(round(g)), int(round(b))


def rgb_luminance(rgb: tuple[int, int, int]) -> float:
    r, g, b = rgb
    return (0.299 * r + 0.587 * g + 0.114 * b) / 255.0


def contrast_text_color(lum: float, text_mode: str) -> str:
    if text_mode == "强制深色文字":
        return "#111827"
    if text_mode == "强制浅色文字":
        return "#f8fafc"
    return "#111827" if lum > 0.52 else "#f8fafc"


THEME_DEFAULTS = {
    "bg_color": "#071923",
    "bg_alpha": 0.88,
    "canvas_top": "#04131c",
    "canvas_bottom": "#0b2c3d",
    "sidebar_color": "#071e2b",
    "sidebar_alpha": 0.86,
    "card_color": "#0b2534",
    "card_alpha": 0.78,
    "glass_blur": 10,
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
    elif name == "深色科技大屏":
        st.session_state["bg_color"] = "#071923"
        st.session_state["bg_alpha"] = 0.88
        st.session_state["canvas_top"] = "#04131c"
        st.session_state["canvas_bottom"] = "#0b2c3d"
        st.session_state["sidebar_color"] = "#071e2b"
        st.session_state["sidebar_alpha"] = 0.86
        st.session_state["card_color"] = "#0b2534"
        st.session_state["card_alpha"] = 0.78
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


# ---------- 天气接口 ----------
@st.cache_data(ttl=1800, show_spinner=False)
def fetch_site_weather(lat: float, lon: float) -> Optional[dict[str, Any]]:
    url = (
        "https://api.open-meteo.com/v1/forecast"
        f"?latitude={lat:.4f}&longitude={lon:.4f}"
        "&current=temperature_2m,relative_humidity_2m,apparent_temperature,"
        "pressure_msl,surface_pressure,wind_speed_10m,wind_direction_10m,"
        "weather_code,precipitation"
        "&hourly=temperature_2m,relative_humidity_2m,precipitation_probability,weather_code"
        "&forecast_days=2&timezone=Asia%2FShanghai"
    )
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "SoilHealthDB/2026"})
        with urllib.request.urlopen(req, timeout=6) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception:
        return None


# ---------- 海南 3D 地图 GeoJSON ----------
def build_fallback_hainan_geojson() -> dict[str, Any]:
    """断网或在线 GeoJSON 不可用时的内置简化海南分块 GeoJSON"""
    blocks = [
        ("海口市", 110.15, 19.75, 0.35, 0.28),
        ("文昌市", 110.75, 19.60, 0.35, 0.32),
        ("琼海市", 110.45, 19.20, 0.30, 0.25),
        ("万宁市", 110.35, 18.80, 0.25, 0.25),
        ("陵水县", 109.95, 18.55, 0.22, 0.22),
        ("三亚市", 109.45, 18.28, 0.30, 0.22),
        ("乐东县", 109.15, 18.55, 0.25, 0.28),
        ("东方市", 108.75, 19.00, 0.22, 0.30),
        ("昌江县", 109.05, 19.30, 0.25, 0.25),
        ("儋州市", 109.55, 19.50, 0.35, 0.30),
        ("临高县", 109.75, 19.85, 0.22, 0.20),
        ("澄迈县", 110.00, 19.65, 0.25, 0.25),
        ("定安县", 110.25, 19.35, 0.22, 0.22),
        ("屯昌县", 110.00, 19.25, 0.20, 0.20),
        ("白沙县", 109.45, 19.15, 0.25, 0.25),
        ("琼中县", 109.85, 19.00, 0.25, 0.25),
        ("五指山市", 109.55, 18.80, 0.22, 0.22),
        ("保亭县", 109.70, 18.55, 0.20, 0.18),
    ]
    features = []
    for name, cx, cy, dx, dy in blocks:
        ring = [
            [cx - dx, cy - dy],
            [cx + dx, cy - dy],
            [cx + dx, cy + dy],
            [cx - dx, cy + dy],
            [cx - dx, cy - dy],
        ]
        features.append({
            "type": "Feature",
            "properties": {"name": name},
            "geometry": {"type": "Polygon", "coordinates": [ring]},
        })
    return {"type": "FeatureCollection", "features": features}
def load_hainan_geojson() -> dict[str, Any]:
    def valid_multi_city(data: Any) -> bool:
        if not isinstance(data, dict):
            return False
        feats = data.get("features") or []
        if len(feats) < 5:
            return False
        names = [str((f.get("properties") or {}).get("name", "")) for f in feats]
        # 至少包含几个海南市县名，避免被省级单多边形缓存顶替
        keywords = ("海口", "三亚", "儋州", "五指山", "琼海", "文昌", "东方", "保亭", "琼中")
        hit = sum(1 for nm in names if any(k in nm for k in keywords))
        return hit >= 3

    if HAINAN_GEOJSON_PATH.exists() and HAINAN_GEOJSON_PATH.stat().st_size > 100:
        try:
            cached = json.loads(HAINAN_GEOJSON_PATH.read_text(encoding="utf-8"))
            if valid_multi_city(cached):
                return cached
        except Exception:
            pass

    url = "https://geo.datav.aliyun.com/areas_v3/bound/460000_full.json"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "SoilHealthDB/2026"})
        with urllib.request.urlopen(req, timeout=8) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        if valid_multi_city(data):
            filtered = []
            for f in data["features"]:
                nm = str((f.get("properties") or {}).get("name", ""))
                if "三沙" in nm:
                    continue
                filtered.append(f)
            if len(filtered) >= 5:
                data["features"] = filtered
                HAINAN_GEOJSON_PATH.parent.mkdir(parents=True, exist_ok=True)
                HAINAN_GEOJSON_PATH.write_text(
                    json.dumps(data, ensure_ascii=False), encoding="utf-8"
                )
                return data
    except Exception:
        pass

    return build_fallback_hainan_geojson() 


def normalize_region_name(name: str) -> str:
    s = str(name or "").strip()
    for suffix in (
        "黎族苗族自治县",
        "黎族自治县",
        "苗族自治县",
        "市",
        "县",
        "区",
    ):
        if s.endswith(suffix):
            s = s[: -len(suffix)]
    return s


def build_region_stats_for_3d(df: pd.DataFrame) -> dict[str, dict[str, Any]]:
    if df is None or df.empty:
        return {}
    stats: dict[str, dict[str, Any]] = {}
    for reg, grp in df.groupby("region"):
        key = normalize_region_name(str(reg))
        stats[key] = {
            "region": str(reg),
            "records": int(len(grp)),
            "sites": int(grp["site_id"].nunique()),
            "ph_mean": round(float(grp["ph"].mean()), 2) if len(grp) else 0,
            "al_sat_mean": round(float(grp["al_sat"].mean()), 1) if len(grp) else 0,
            "health_mean": round(float(grp["health_score"].mean()), 1) if len(grp) else 0,
        }
    return stats

_LOGIN_MAP_TEMPLATE = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<style>
html, body {
  margin: 0; padding: 0; width: 100%; height: 100%; overflow: hidden;
  background: transparent;
  font-family: "Microsoft YaHei", "PingFang SC", "Segoe UI", sans-serif;
  color: #d7f3ff;
}
#login-map {
  position: relative; width: 100%; height: 100%; overflow: hidden;
  border-radius: 0; border: 0; box-shadow: none;
  background: transparent;
}
#map3d { position: absolute; inset: 0; }
#login-map::after {
  content: ""; position: absolute; inset: 0; z-index: 2; pointer-events: none;
  background: radial-gradient(ellipse 90% 88% at 50% 50%, rgba(6,24,35,0) 50%, rgba(6,24,35,.38) 70%, rgba(6,24,35,.84) 88%, rgb(6,24,35) 100%);
}
#mapSizeControl {
  position: absolute; top: 72px; left: 28px; z-index: 20; pointer-events: auto;
  display: flex; align-items: center; gap: 9px; padding: 8px 12px;
  border-radius: 8px; border: 1px solid rgba(56,189,248,.3);
  background: rgba(4,26,38,.82); box-shadow: 0 8px 24px rgba(0,0,0,.3);
  backdrop-filter: blur(10px); font-size: 11px; color: #a5f3fc;
}
#mapSizeControl .ms-label { color: #7fa9bd; white-space: nowrap; }
#mapSizeControl input[type="range"] { width: 130px; margin: 0; accent-color: #22d3ee; cursor: pointer; }
#mapSizeControl .ms-value {
  width: 38px; text-align: right; color: #a5f3fc;
  font-family: "Bahnschrift", "Segoe UI", sans-serif;
}
.map-labels { position: absolute; inset: 0; overflow: hidden; pointer-events: none; z-index: 3; }
.region-label {
  position: absolute; transform: translate(-50%,-100%);
  padding: 4px 8px; border-radius: 4px; white-space: nowrap;
  background: rgba(2,18,28,.82); border: 1px solid rgba(34,211,238,.45);
  color: #c9f0ff; font-size: 12px; line-height: 1.2;
  box-shadow: 0 0 12px rgba(34,211,238,.25), inset 0 0 8px rgba(34,211,238,.12);
  pointer-events: auto; cursor: pointer; transition: opacity .2s, border-color .2s;
}
.region-label .rl-dot, .site-label .rl-dot {
  display: inline-block; width: 6px; height: 6px; border-radius: 50%;
  margin-right: 5px; vertical-align: 1px; box-shadow: 0 0 6px currentColor;
}
.region-label .rl-name { font-weight: 700; letter-spacing: 1px; }
.region-label .rl-val { margin-left: 6px; color: #7fe7f7; font-family: "Bahnschrift", "Segoe UI", sans-serif; }
.region-label::after {
  content: ""; position: absolute; left: 50%; top: 100%; width: 1px; height: 16px;
  background: linear-gradient(180deg, rgba(34,211,238,.8), rgba(34,211,238,0));
  transform: translateX(-50%);
}
.region-label.active { border-color: #67e8f9; color: #fff; box-shadow: 0 0 18px rgba(34,211,238,.55); }
.region-label.dim { opacity: .35; }
.site-label {
  position: absolute; transform: translate(-50%,-100%);
  padding: 4px 8px; border-radius: 4px; white-space: nowrap;
  background: rgba(2,16,26,.92); border: 1px solid #67e8f9; color: #eaffff;
  font-size: 11px; box-shadow: 0 0 14px rgba(34,211,238,.5);
}
.site-label::after {
  content: ""; position: absolute; left: 50%; top: 100%; width: 1px; height: 14px;
  background: linear-gradient(180deg, #67e8f9, rgba(34,211,238,0));
  transform: translateX(-50%);
}
.site-label .rl-val { margin-left: 6px; color: #7fe7f7; font-family: "Bahnschrift", "Segoe UI", sans-serif; }
.site-hover {
  position: absolute; width: 20px; height: 20px; margin: -10px 0 0 -10px;
  border-radius: 50%; border: 1px solid rgba(103,232,249,.9);
  box-shadow: 0 0 12px rgba(34,211,238,.8), inset 0 0 8px rgba(34,211,238,.4);
  display: none; pointer-events: none;
}
.map-tip {
  position: absolute; display: none; z-index: 5; pointer-events: none;
  padding: 9px 11px; border-radius: 6px; white-space: nowrap;
  background: rgba(2,16,26,.95); border: 1px solid rgba(34,211,238,.45);
  box-shadow: 0 0 18px rgba(34,211,238,.2); font-size: 11px; color: #cfefff;
  transform: translate(-50%,-115%);
}
.map-tip .tip-title { color: #a5f3fc; font-weight: 700; font-size: 12px; margin-bottom: 3px; }
.map-tip .tip-title span { color: #7c9fb2; font-weight: 400; font-size: 10px; margin-left: 4px; }
.map-tip .tip-row { display: flex; justify-content: space-between; gap: 18px; line-height: 1.65; }
.map-tip .tip-row b { color: #7fa9bd; font-weight: 400; }
.map-stats {
  position: absolute; top: 14px; left: 14px; z-index: 6;
  padding: 10px 12px; border-radius: 8px;
  background: linear-gradient(145deg, rgba(4,30,46,.88), rgba(6,52,78,.76));
  border: 1px solid rgba(34,211,238,.4);
  box-shadow: 0 0 20px rgba(0,229,255,.16), inset 0 0 14px rgba(34,211,238,.08);
  backdrop-filter: blur(8px); font-size: 11px; color: #b9dce9;
}
.map-stats .ms-title { font-size: 13px; font-weight: 700; color: #a5f3fc; letter-spacing: 1px; margin-bottom: 5px; }
.map-stats .ms-sub { color: #6f9cb1; font-size: 10px; margin-bottom: 7px; }
.map-stats .ms-row { display: flex; justify-content: space-between; gap: 24px; line-height: 1.7; }
.map-stats .ms-row b { color: #7fa9bd; font-weight: 400; }
.map-stats .ms-row span { color: #67e8f9; font-family: "Bahnschrift", "Segoe UI", sans-serif; }
.map-controls {
  position: absolute; top: 14px; right: 14px; z-index: 7;
  display: flex; align-items: center; gap: 8px;
  padding: 6px 10px; border-radius: 6px;
  background: rgba(2,16,26,.72); border: 1px solid rgba(56,189,248,.22);
  font-size: 10px; color: #8fb9cd; pointer-events: auto;
}
.map-controls .mc-label { letter-spacing: 1px; color: #7fa9bd; }
.map-controls input[type="range"] { width: 86px; height: 14px; margin: 0; accent-color: #22d3ee; cursor: pointer; }
.map-controls .mc-value { width: 30px; text-align: right; color: #a5f3fc; font-family: "Bahnschrift", "Segoe UI", sans-serif; }
.map-controls button {
  font-family: inherit; font-size: 10px; cursor: pointer;
  color: #a5f3fc; background: rgba(8,40,56,.78);
  border: 1px solid rgba(56,189,248,.32); border-radius: 4px;
  padding: 3px 8px; transition: all .2s;
}
.map-controls button:hover { color: #fff; border-color: #22d3ee; box-shadow: 0 0 10px rgba(34,211,238,.35); }
.map-controls button.paused { color: #04121a; background: #67e8f9; border-color: #67e8f9; }
.map-legend {
  position: absolute; left: 14px; bottom: 14px; z-index: 6;
  display: flex; align-items: center; gap: 10px; padding: 6px 10px; border-radius: 6px;
  border: 1px solid rgba(56,189,248,.2); background: rgba(2,16,26,.72);
  font-size: 10px; color: #8fb9cd;
}
.lg-dot { display: inline-block; width: 8px; height: 8px; border-radius: 2px; margin-right: 4px; }
.map-hint {
  position: absolute; right: 14px; bottom: 14px; z-index: 6;
  padding: 4px 8px; border-radius: 4px; font-size: 10px; color: #5f8498;
  background: rgba(2,16,26,.55); border: 1px solid rgba(56,189,248,.14);
}
.map-stats, .map-controls, .map-legend, .map-hint { display: none; }
.empty { display: flex; align-items: center; justify-content: center; height: 100%; color: #6f9cb1; font-size: 14px; }
</style>
</head>
<body>
<div id="login-map">
  <div id="mapSizeControl">
    <span class="ms-label">地图缩放</span>
    <input id="mapSizeRange" type="range" min="30" max="120" step="1" value="68" />
    <span class="ms-value" id="mapSizeValue">68%</span>
  </div>
  <div id="map3d"></div>
  <div id="mapLabels" class="map-labels"></div>
  <div id="mapTip" class="map-tip"></div>
  <div class="map-stats">
    <div class="ms-title">海南岛全岛</div>
    <div class="ms-sub">真实地貌 · 土壤健康</div>
    <div class="ms-row"><b>样点数量</b><span>__STAT_SITES__ 个</span></div>
    <div class="ms-row"><b>记录条数</b><span>__STAT_RECORDS__ 条</span></div>
    <div class="ms-row"><b>平均 pH</b><span>__STAT_PH__</span></div>
    <div class="ms-row"><b>平均铝饱和度</b><span>__STAT_AL__%</span></div>
    <div class="ms-row"><b>平均健康评分</b><span>__STAT_HEALTH__</span></div>
  </div>
  <div class="map-controls" id="mapControls">
    <span class="mc-label">旋转速度</span>
    <input id="rotateSpeed" type="range" min="0" max="100" step="1" value="52" />
    <span class="mc-value" id="rotateSpeedVal">52%</span>
    <button id="rotateToggle" type="button">暂停</button>
  </div>
  <div class="map-legend">
    <span><i class="lg-dot" style="background:#ff5266"></i>pH&lt;4.5</span>
    <span><i class="lg-dot" style="background:#ffb03a"></i>4.5-5.0</span>
    <span><i class="lg-dot" style="background:#f5d64e"></i>5.0-5.5</span>
    <span><i class="lg-dot" style="background:#3ddc97"></i>5.5-6.0</span>
    <span><i class="lg-dot" style="background:#2dd4bf"></i>≥6.0</span>
    <span>圆点 = 样点 · 地形 = SRTM</span>
  </div>
  <div class="map-hint">拖拽旋转 · 滚轮缩放 · 点击样点</div>
</div>
__MAP_SCRIPT__
<script>
var GEO = __GEO_JSON__;
var SITES = __SITES_JSON__;
(function () {
  'use strict';
  var map = null;
  var currentRegion = null;
  var selectedSite = null;
  var $ = function (id) { return document.getElementById(id); };

  function applyState() {
    if (!map) return;
    var visible = currentRegion
      ? SITES.filter(function (s) { return s.region === currentRegion; })
      : SITES;
    if (selectedSite && !visible.some(function (s) { return s.site === selectedSite; })) {
      selectedSite = null;
    }
    map.update({
      sites: SITES,
      visibleSites: visible,
      selectedSite: selectedSite,
      selectedRegion: currentRegion
    });
  }

  if (window.SoilMap3D) {
    map = window.SoilMap3D.create({
      container: $('map3d'),
      labelsEl: $('mapLabels'),
      tipEl: $('mapTip'),
      geo: GEO,
      dem: __DEM_JSON__,
      terrainTexture: "__TERRAIN_TEX__",
      maskTexture: "__MASK_TEX__",
      coastTexture: "__COAST_TEX__",
      enableZoom: false,
      onSelectSite: function (id) {
        selectedSite = selectedSite === id ? null : id;
        applyState();
      },
      onSelectRegion: function (region) {
        currentRegion = currentRegion === region ? null : region;
        applyState();
      }
    });
    applyMapSize();
    if (map && map.setPan) map.setPan(0.19, 0);
    applyState();
  } else {
    $('map3d').innerHTML = '<div class="empty">三维地图组件未加载，请确认 assets/soil_map_three.bundle.js 存在</div>';
    $('mapControls').style.display = 'none';
  }

  var mapSizeRangeEl = $('mapSizeRange');
  function applyMapSize() {
    var el = $('mapSizeRange');
    if (!el) return;
    var value = parseFloat(el.value);
    if (!isFinite(value)) value = 68;
    if (map && map.setZoom) map.setZoom(value / 100);
    if ($('mapSizeValue')) $('mapSizeValue').textContent = Math.round(value) + '%';
  }
  if (mapSizeRangeEl) {
    mapSizeRangeEl.addEventListener('input', applyMapSize);
    mapSizeRangeEl.addEventListener('change', applyMapSize);
  }

  var rotateSpeedEl = $('rotateSpeed');
  var rotateSpeedValEl = $('rotateSpeedVal');
  var rotateToggleEl = $('rotateToggle');
  var autoRotatePaused = false;
  function applyRotateSpeed() {
    if (!rotateSpeedEl) return;
    var value = parseFloat(rotateSpeedEl.value);
    if (!isFinite(value)) value = 52;
    if (map && map.setRotateSpeed) map.setRotateSpeed(value / 50);
    if (rotateSpeedValEl) rotateSpeedValEl.textContent = Math.round(value) + '%';
  }
  if (rotateSpeedEl) {
    rotateSpeedEl.addEventListener('input', applyRotateSpeed);
    applyRotateSpeed();
  }
  if (rotateToggleEl) {
    rotateToggleEl.addEventListener('click', function () {
      autoRotatePaused = !autoRotatePaused;
      if (map && map.setAutoRotate) map.setAutoRotate(!autoRotatePaused);
      rotateToggleEl.textContent = autoRotatePaused ? '继续' : '暂停';
      rotateToggleEl.classList.toggle('paused', autoRotatePaused);
    });
  }
})();
</script>
</body>
</html>
"""


def _login_map_script_tag() -> str:
    local = Path(__file__).resolve().parent / "assets" / "soil_map_three.bundle.js"
    if local.exists():
        try:
            js = local.read_text(encoding="utf-8")
            if len(js) > 10_000:
                return "<script>" + js.replace("</script", "<\\/script") + "</script>"
        except Exception:
            pass
    return "<!-- missing assets/soil_map_three.bundle.js -->"


def _login_map_assets() -> tuple[str, str, str, str]:
    dem_json = "null"
    terrain_uri = ""
    mask_uri = ""
    coast_uri = ""
    try:
        dem_path = Path("data/elevation/hainan_dem.json")
        if dem_path.exists():
            dem_json = json.dumps(
                json.loads(dem_path.read_text(encoding="utf-8")),
                ensure_ascii=False,
                separators=(",", ":"),
            )
        terrain_path = Path("data/elevation/hainan_terrain.jpg")
        if terrain_path.exists():
            terrain_uri = "data:image/jpeg;base64," + base64.b64encode(
                terrain_path.read_bytes()
            ).decode("ascii")
        mask_path = Path("data/elevation/hainan_mask.png")
        if mask_path.exists():
            mask_uri = "data:image/png;base64," + base64.b64encode(
                mask_path.read_bytes()
            ).decode("ascii")
        coast_path = Path("data/elevation/hainan_coast_glow.png")
        if coast_path.exists():
            coast_uri = "data:image/png;base64," + base64.b64encode(
                coast_path.read_bytes()
            ).decode("ascii")
    except Exception:
        dem_json = "null"
        terrain_uri = ""
        mask_uri = ""
        coast_uri = ""
    return dem_json, terrain_uri, mask_uri, coast_uri


def _login_map_num(value: Any, digits: int = 2) -> Optional[float]:
    try:
        if value is None:
            return None
        f = float(value)
        if not math.isfinite(f):
            return None
        return round(f, digits)
    except Exception:
        return None


def _login_map_sites(df: pd.DataFrame) -> list[dict[str, Any]]:
    sites: list[dict[str, Any]] = []
    if df is None or df.empty:
        return sites
    for sid, grp in df.groupby("site_id"):
        def mean_of(column: str) -> Optional[float]:
            if column not in grp.columns:
                return None
            values = pd.to_numeric(grp[column], errors="coerce")
            value = values.mean()
            return None if pd.isna(value) else float(value)

        lon = mean_of("lon")
        lat = mean_of("lat")
        if lon is None or lat is None:
            continue
        region = ""
        if "region" in grp.columns:
            non_null = grp["region"].dropna().astype(str)
            if len(non_null):
                region = normalize_region_name(non_null.iloc[0])
        dates: list[str] = []
        if "sampling_date" in grp.columns:
            dates = sorted(
                str(d)[:10]
                for d in grp["sampling_date"].dropna().tolist()
                if str(d).strip()
            )
        sites.append(
            {
                "site": str(sid),
                "region": region,
                "lon": round(lon, 5),
                "lat": round(lat, 5),
                "ph": _login_map_num(mean_of("ph"), 2),
                "al": _login_map_num(mean_of("al_sat"), 1),
                "health": _login_map_num(mean_of("health_score"), 1),
                "latest": dates[-1] if dates else "",
            }
        )
    return sites


def _login_map_stats(df: pd.DataFrame) -> dict[str, Any]:
    if df is None or df.empty:
        return {"sites": 0, "records": 0, "ph": None, "al": None, "health": None}

    def mean_of(column: str) -> Optional[float]:
        if column not in df.columns:
            return None
        values = pd.to_numeric(df[column], errors="coerce")
        value = values.mean()
        return None if pd.isna(value) else float(value)

    return {
        "sites": int(df["site_id"].nunique()) if "site_id" in df.columns else 0,
        "records": int(len(df)),
        "ph": mean_of("ph"),
        "al": mean_of("al_sat"),
        "health": mean_of("health_score"),
    }


def _login_map_fmt(value: Optional[float], digits: int) -> str:
    return "--" if value is None else f"{value:.{digits}f}"


def render_hainan_3d_map(df: pd.DataFrame) -> None:
    # 登录页 3D 地图：复用大屏的真实地貌 + 海水 + 土壤样点场景
    try:
        geo = load_hainan_geojson()
    except Exception:
        geo = build_fallback_hainan_geojson()
    sites = _login_map_sites(df)
    stats = _login_map_stats(df)
    dem_json, terrain_uri, mask_uri, coast_uri = _login_map_assets()
    html_doc = (
        _LOGIN_MAP_TEMPLATE.replace("__MAP_SCRIPT__", _login_map_script_tag())
        .replace("__GEO_JSON__", json.dumps(geo, ensure_ascii=False))
        .replace("__SITES_JSON__", json.dumps(sites, ensure_ascii=False))
        .replace("__DEM_JSON__", dem_json)
        .replace("__TERRAIN_TEX__", terrain_uri)
        .replace("__MASK_TEX__", mask_uri)
        .replace("__COAST_TEX__", coast_uri)
        .replace("__STAT_SITES__", str(stats.get("sites", 0)))
        .replace("__STAT_RECORDS__", str(stats.get("records", 0)))
        .replace("__STAT_PH__", _login_map_fmt(stats.get("ph"), 2))
        .replace("__STAT_AL__", _login_map_fmt(stats.get("al"), 1))
        .replace("__STAT_HEALTH__", _login_map_fmt(stats.get("health"), 1))
    )
    components.html(html_doc, height=615, scrolling=False)

# ---------- 大屏总览（三维驾驶舱） ----------
_DASH_DEM_PATH = Path("data/elevation/hainan_dem.json")
_DASH_TERRAIN_PATH = Path("data/elevation/hainan_terrain.jpg")
_DASH_MASK_PATH = Path("data/elevation/hainan_mask.png")
_DASH_COAST_PATH = Path("data/elevation/hainan_coast_glow.png")


def _dash_num(value: Any) -> Optional[float]:
    try:
        if value is None:
            return None
        f = float(value)
        return f if math.isfinite(f) else None
    except Exception:
        return None


def build_dashboard_payload(
    df: pd.DataFrame, username: str = "", motto: str = ""
) -> dict[str, Any]:
    records: list[dict[str, Any]] = []
    if df is not None and not df.empty:
        for _, row in df.iterrows():
            ph = _dash_num(row.get("ph"))
            lon = _dash_num(row.get("lon"))
            lat = _dash_num(row.get("lat"))
            if ph is None or lon is None or lat is None:
                continue
            depth_top = _dash_num(row.get("depth_top_cm"))
            depth_bottom = _dash_num(row.get("depth_bottom_cm"))
            layer_no = _dash_num(row.get("layer_no"))
            if depth_top is not None and depth_bottom is not None:
                depth_label = f"{int(round(depth_top))}-{int(round(depth_bottom))}"
            else:
                depth_label = ""
            al = _dash_num(row.get("al_sat"))
            health = _dash_num(row.get("health_score"))
            cec = _dash_num(row.get("cec"))
            soc = _dash_num(row.get("soc_g_kg"))
            ex_al = _dash_num(row.get("ex_al"))
            records.append(
                {
                    "site": str(row.get("site_id", "") or ""),
                    "region": normalize_region_name(row.get("region", "")),
                    "lon": round(lon, 5),
                    "lat": round(lat, 5),
                    "date": str(row.get("sampling_date", "") or "")[:10],
                    "depth": depth_label,
                    "depthTop": depth_top,
                    "depthBottom": depth_bottom,
                    "layerNo": None if layer_no is None else int(round(layer_no)),
                    "method": str(row.get("ph_method", "") or ""),
                    "parent": str(row.get("parent_material", "") or ""),
                    "ph": round(ph, 2),
                    "al": None if al is None else round(al, 1),
                    "health": None if health is None else round(health, 1),
                    "cec": None if cec is None else round(cec, 2),
                    "soc": None if soc is None else round(soc, 1),
                    "exAl": None if ex_al is None else round(ex_al, 2),
                    "landuse": str(row.get("landuse", "") or ""),
                }
            )
    return {
        "records": records,
        "user": username or "guest",
        "motto": motto or "",
        "generated": datetime.now().strftime("%Y-%m-%d %H:%M"),
    }


def _dashboard_script_tags() -> str:
    assets_dir = Path(__file__).resolve().parent / "assets"

    def _tag(filename: str, cdn_url: str = "") -> str:
        local = assets_dir / filename
        if local.exists():
            try:
                js = local.read_text(encoding="utf-8")
                if len(js) > 10_000:
                    return "<script>" + js.replace("</script", "<\\/script") + "</script>"
            except Exception:
                pass
        if cdn_url:
            return f'<script src="{cdn_url}"></script>'
        return f"<!-- missing assets/{filename} -->"

    return "\n".join(
        [
            _tag(
                "echarts.min.js",
                "https://fastly.jsdelivr.net/npm/echarts@5.5.0/dist/echarts.min.js",
            ),
            _tag("soil_map_three.bundle.js"),
        ]
    )


_DASHBOARD_TEMPLATE = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>热带酸性土壤健康专项数据库 · 总览大屏</title>
__SCRIPT_TAGS__
<style>
* { box-sizing: border-box; }
html, body {
  margin: 0; padding: 0; width: 100%; height: 100%;
  background: #020a10; overflow: hidden;
  font-family: "Microsoft YaHei", "PingFang SC", "Segoe UI", sans-serif;
  color: #d7f3ff;
}
#stage {
  position: absolute; left: 50%; top: 50%;
  width: 1920px; height: 1080px;
  transform-origin: center center;
  background: radial-gradient(1200px 720px at 50% 44%, #08374b 0%, #041a27 46%, #020a10 100%);
  overflow: hidden;
}
#stage::before {
  content: ""; position: absolute; inset: 0; pointer-events: none;
  background-image:
    linear-gradient(rgba(34,211,238,.045) 1px, transparent 1px),
    linear-gradient(90deg, rgba(34,211,238,.045) 1px, transparent 1px);
  background-size: 44px 44px;
  -webkit-mask-image: radial-gradient(circle at 50% 46%, #000 25%, transparent 80%);
  mask-image: radial-gradient(circle at 50% 46%, #000 25%, transparent 80%);
}
#stage::after {
  content: ""; position: absolute; left: 50%; top: 46%; width: 1180px; height: 1180px;
  transform: translate(-50%, -50%); border-radius: 50%; pointer-events: none;
  background: radial-gradient(circle, transparent 0%, transparent 58%, rgba(34,211,238,.05) 59%, transparent 60%, transparent 67%, rgba(34,211,238,.04) 68%, transparent 69%);
}
.topbar {
  position: relative; height: 78px; padding: 0 330px 0 140px; display: flex;
  align-items: center; justify-content: space-between; z-index: 6;
}
@media (max-width: 1400px) { .topbar { padding-left: 165px; } }
@media (max-width: 1100px) { .topbar { padding-left: 215px; } }
@media (max-width: 900px) { .topbar { padding-left: 255px; } }
.top-left, .top-right { display: flex; align-items: center; gap: 12px; font-size: 13px; color: #8fb9cd; }
.top-left .dot {
  width: 7px; height: 7px; border-radius: 50%; background: #34d399;
  box-shadow: 0 0 10px #34d399; display: inline-block;
}
.top-left .sep { width: 1px; height: 14px; background: rgba(56,189,248,.3); }
.chip {
  font-size: 11px; letter-spacing: 1px; color: #a5f3fc;
  border: 1px solid rgba(56,189,248,.45); border-radius: 4px; padding: 3px 8px;
  background: rgba(8,40,56,.75);
}
.chip.active { color: #04121a; background: linear-gradient(180deg,#a5f3fc,#22d3ee); border-color: #67e8f9; font-weight: 700; }
.clock { font-family: "Bahnschrift", "Consolas", monospace; font-size: 13px; color: #9fe8f5; letter-spacing: 1px; }
.title-wrap { position: absolute; left: 50%; top: 12px; transform: translateX(-50%); text-align: center; white-space: nowrap; }
.title-wrap::before, .title-wrap::after {
  content: ""; position: absolute; top: 22px; width: 210px; height: 1px;
}
.title-wrap::before { left: -230px; background: linear-gradient(90deg, transparent, rgba(34,211,238,.75)); }
.title-wrap::after { right: -230px; background: linear-gradient(90deg, rgba(34,211,238,.75), transparent); }
.title {
  font-size: 32px; font-weight: 800; letter-spacing: 7px; line-height: 1.1;
  background: linear-gradient(180deg, #ffffff 8%, #a5f3fc 62%, #38bdf8 100%);
  -webkit-background-clip: text; background-clip: text; color: transparent;
  filter: drop-shadow(0 0 14px rgba(34,211,238,.45));
}
.subtitle { font-size: 10px; letter-spacing: 3.5px; color: #5f8ca3; margin-top: 3px; }
.grid {
  position: relative; z-index: 4; height: calc(1080px - 78px);
  padding: 0 22px 18px; display: grid;
  grid-template-columns: 372px 1fr 388px; gap: 14px;
}
.col { display: flex; flex-direction: column; gap: 14px; min-height: 0; min-width: 0; }
.card {
  position: relative; display: flex; flex-direction: column; min-height: 0;
  padding: 10px 12px 8px; border-radius: 8px;
  border: 1px solid rgba(56,189,248,.22);
  background: linear-gradient(180deg, rgba(10,46,64,.74), rgba(4,20,31,.82));
  box-shadow: inset 0 0 28px rgba(34,211,238,.06), 0 8px 26px rgba(0,0,0,.3);
}
.card::before, .card::after {
  content: ""; position: absolute; width: 14px; height: 14px; pointer-events: none;
  border-color: #22d3ee; border-style: solid; opacity: .75;
}
.card::before { left: -1px; top: -1px; border-width: 2px 0 0 2px; border-radius: 4px 0 0 0; }
.card::after { right: -1px; bottom: -1px; border-width: 0 2px 2px 0; border-radius: 0 0 4px 0; }
.left > .card, .right > .card { flex: 1; }
.card-head {
  flex: none; height: 24px; display: flex; align-items: center; justify-content: space-between;
  font-size: 14px; font-weight: 700; letter-spacing: 1px; color: #c9f0ff;
}
.card-head > span:first-child { position: relative; padding-left: 10px; }
.card-head > span:first-child::before {
  content: ""; position: absolute; left: 0; top: 2px; bottom: 2px; width: 3px; border-radius: 2px;
  background: linear-gradient(180deg, #67e8f9, #0ea5e9);
  box-shadow: 0 0 8px rgba(34,211,238,.8);
}
.tag { font-size: 9px; letter-spacing: 2px; color: #4d7b91; border: 1px solid rgba(56,189,248,.25); padding: 2px 6px; border-radius: 3px; }
.chart { flex: 1; width: 100%; min-height: 0; }
.kpi-row { flex: none; height: 88px; display: grid; grid-template-columns: repeat(5, 1fr); gap: 10px; }
.kpi {
  position: relative; overflow: hidden; padding: 10px 14px; border-radius: 8px;
  border: 1px solid rgba(56,189,248,.22);
  background: linear-gradient(180deg, rgba(10,46,64,.74), rgba(4,20,31,.82));
  display: flex; flex-direction: column; justify-content: center;
}
.kpi::after { content: ""; position: absolute; left: 0; right: 0; top: 0; height: 2px; background: linear-gradient(90deg, transparent, #22d3ee, transparent); opacity: .75; }
.kpi-label { font-size: 11px; letter-spacing: 1px; color: #7fa9bd; }
.kpi-value {
  font-family: "Bahnschrift", "DIN Alternate", "Segoe UI", sans-serif;
  font-size: 30px; font-weight: 700; line-height: 1.15; color: #5eead4;
  text-shadow: 0 0 16px rgba(45,212,191,.45);
}
.kpi-unit { position: absolute; right: 12px; bottom: 9px; font-size: 10px; color: #4d7b91; }
.map-card { flex: 1; padding: 8px 8px 6px; }
.map-card .card-head { padding: 0 6px; }
.map-stage {
  position: relative; flex: 1; min-height: 0; overflow: hidden; border-radius: 6px;
  background: radial-gradient(62% 72% at 50% 55%, rgba(12,66,88,.28), rgba(2,10,16,0) 72%);
}
.map-canvas { position: absolute; inset: 0; }
.map-labels { position: absolute; inset: 0; overflow: hidden; pointer-events: none; z-index: 3; }
.region-label {
  position: absolute; transform: translate(-50%,-100%);
  padding: 4px 8px; border-radius: 4px; white-space: nowrap;
  background: rgba(2,18,28,.82); border: 1px solid rgba(34,211,238,.45);
  color: #c9f0ff; font-size: 12px; line-height: 1.2;
  box-shadow: 0 0 12px rgba(34,211,238,.25), inset 0 0 8px rgba(34,211,238,.12);
  pointer-events: auto; cursor: pointer; transition: opacity .2s, border-color .2s;
}
.region-label .rl-dot, .site-label .rl-dot {
  display: inline-block; width: 6px; height: 6px; border-radius: 50%;
  margin-right: 5px; vertical-align: 1px; box-shadow: 0 0 6px currentColor;
}
.region-label .rl-name { font-weight: 700; letter-spacing: 1px; }
.region-label .rl-val { margin-left: 6px; color: #7fe7f7; font-family: "Bahnschrift", "Segoe UI", sans-serif; }
.region-label::after {
  content: ""; position: absolute; left: 50%; top: 100%; width: 1px; height: 16px;
  background: linear-gradient(180deg, rgba(34,211,238,.8), rgba(34,211,238,0));
  transform: translateX(-50%);
}
.region-label.active { border-color: #67e8f9; color: #fff; box-shadow: 0 0 18px rgba(34,211,238,.55); }
.region-label.dim { opacity: .35; }
.site-label {
  position: absolute; transform: translate(-50%,-100%);
  padding: 4px 8px; border-radius: 4px; white-space: nowrap;
  background: rgba(2,16,26,.92); border: 1px solid #67e8f9; color: #eaffff;
  font-size: 11px; box-shadow: 0 0 14px rgba(34,211,238,.5);
}
.site-label::after {
  content: ""; position: absolute; left: 50%; top: 100%; width: 1px; height: 14px;
  background: linear-gradient(180deg, #67e8f9, rgba(34,211,238,0));
  transform: translateX(-50%);
}
.site-label .rl-val { margin-left: 6px; color: #7fe7f7; font-family: "Bahnschrift", "Segoe UI", sans-serif; }
.site-hover {
  position: absolute; width: 20px; height: 20px; margin: -10px 0 0 -10px;
  border-radius: 50%; border: 1px solid rgba(103,232,249,.9);
  box-shadow: 0 0 12px rgba(34,211,238,.8), inset 0 0 8px rgba(34,211,238,.4);
  display: none; pointer-events: none;
}
.map-tip {
  position: absolute; display: none; z-index: 5; pointer-events: none;
  padding: 9px 11px; border-radius: 6px; white-space: nowrap;
  background: rgba(2,16,26,.95); border: 1px solid rgba(34,211,238,.45);
  box-shadow: 0 0 18px rgba(34,211,238,.2); font-size: 11px; color: #cfefff;
  transform: translate(-50%,-115%);
}
.map-tip .tip-title { color: #a5f3fc; font-weight: 700; font-size: 12px; margin-bottom: 3px; }
.map-tip .tip-title span { color: #7c9fb2; font-weight: 400; font-size: 10px; margin-left: 4px; }
.map-tip .tip-row { display: flex; justify-content: space-between; gap: 18px; line-height: 1.65; }
.map-tip .tip-row b { color: #7fa9bd; font-weight: 400; }
.map-hint {
  position: absolute; right: 14px; bottom: 12px; z-index: 4;
  padding: 4px 8px; border-radius: 4px; font-size: 10px; color: #5f8498;
  background: rgba(2,16,26,.55); border: 1px solid rgba(56,189,248,.14);
}
.map-controls {
  position: absolute; top: 12px; right: 14px; z-index: 7;
  display: flex; align-items: center; gap: 8px;
  padding: 6px 10px; border-radius: 6px;
  background: rgba(2,16,26,.72); border: 1px solid rgba(56,189,248,.22);
  font-size: 10px; color: #8fb9cd; pointer-events: auto;
}
.map-controls .mc-label { letter-spacing: 1px; color: #7fa9bd; }
.map-controls input[type="range"] {
  width: 86px; height: 14px; margin: 0; accent-color: #22d3ee; cursor: pointer;
}
.map-controls .mc-value {
  width: 30px; text-align: right; color: #a5f3fc;
  font-family: "Bahnschrift", "Segoe UI", sans-serif;
}
.map-controls button {
  font-family: inherit; font-size: 10px; cursor: pointer;
  color: #a5f3fc; background: rgba(8,40,56,.78);
  border: 1px solid rgba(56,189,248,.32); border-radius: 4px;
  padding: 3px 8px; transition: all .2s;
}
.map-controls button:hover { color: #fff; border-color: #22d3ee; box-shadow: 0 0 10px rgba(34,211,238,.35); }
.map-controls button.paused { color: #04121a; background: #67e8f9; border-color: #67e8f9; }
.map-legend {
  position: absolute; left: 14px; bottom: 12px; z-index: 3;
  display: flex; align-items: center; gap: 10px; padding: 6px 10px; border-radius: 6px;
  border: 1px solid rgba(56,189,248,.2); background: rgba(2,16,26,.72);
  font-size: 10px; color: #8fb9cd;
}
.lg-dot { display: inline-block; width: 8px; height: 8px; border-radius: 2px; margin-right: 4px; }
.region-tabs { flex: none; height: 50px; display: flex; align-items: center; justify-content: center; gap: 10px; }
.region-tabs button {
  font-family: inherit; font-size: 12px; letter-spacing: 1px; cursor: pointer;
  color: #9fd0e3; background: rgba(8,40,56,.78); border: 1px solid rgba(56,189,248,.28);
  border-radius: 14px; padding: 6px 16px; transition: all .2s;
}
.region-tabs button:hover { color: #fff; border-color: #22d3ee; box-shadow: 0 0 12px rgba(34,211,238,.35); }
.region-tabs button.active {
  color: #fff; border-color: #67e8f9;
  background: linear-gradient(180deg, rgba(34,211,238,.3), rgba(14,116,144,.38));
  box-shadow: 0 0 16px rgba(34,211,238,.5), inset 0 0 12px rgba(34,211,238,.25);
}
.site-title {
  flex: none; margin-top: 2px; font-family: "Bahnschrift", "Segoe UI", sans-serif;
  font-size: 23px; font-weight: 700; letter-spacing: 1px; color: #eaffff;
}
.site-sub { flex: none; margin: 2px 0 8px; font-size: 10px; color: #6f9cb1; }
.site-metrics { flex: 1; display: grid; grid-template-columns: repeat(3, 1fr); gap: 8px; align-content: stretch; }
.sm { padding: 6px 8px; min-height: 52px; border-radius: 6px; border: 1px solid rgba(56,189,248,.16); background: rgba(5,26,38,.62); }
.sm-label { font-size: 10px; color: #749db2; }
.sm-value { margin-top: 2px; font-family: "Bahnschrift", "Segoe UI", sans-serif; font-size: 19px; font-weight: 700; color: #67e8f9; line-height: 1.15; }
.sm-value small { margin-left: 2px; font-size: 9px; font-weight: 400; color: #5c8497; }
.card-head-right { display: flex; align-items: center; gap: 6px; }
.map-tools { display: flex; align-items: center; gap: 6px; }
.tool-btn {
  font-family: inherit; font-size: 10px; letter-spacing: .5px; cursor: pointer;
  color: #9fe8f5; background: rgba(8,40,56,.78);
  border: 1px solid rgba(56,189,248,.3); border-radius: 4px;
  padding: 3px 8px; transition: all .2s;
}
.tool-btn:hover { color: #fff; border-color: #22d3ee; box-shadow: 0 0 10px rgba(34,211,238,.35); }
.float-panel {
  position: absolute; z-index: 45; display: none; flex-direction: column;
  overflow: hidden; border-radius: 12px;
  border: 1px solid rgba(56,189,248,.42);
  background: linear-gradient(180deg, rgba(7,36,52,.96), rgba(3,16,26,.97));
  box-shadow: 0 18px 60px rgba(0,0,0,.55), 0 0 30px rgba(0,229,255,.12), inset 0 0 30px rgba(0,180,255,.05);
  backdrop-filter: blur(10px);
}
.float-panel.show { display: flex; }
.float-head {
  flex: none; display: flex; align-items: center; justify-content: space-between;
  padding: 10px 14px; cursor: move; user-select: none;
  border-bottom: 1px solid rgba(56,189,248,.22);
  background: rgba(4,26,40,.82);
}
.float-title { font-size: 13px; font-weight: 700; color: #a5f3fc; letter-spacing: .6px; }
.float-close {
  width: 28px; height: 28px; border-radius: 7px; cursor: pointer;
  color: #a5f3fc; background: rgba(8,40,56,.78);
  border: 1px solid rgba(56,189,248,.3); font-size: 18px; line-height: 1;
}
.float-close:hover { color: #fff; border-color: #22d3ee; }
.float-body { flex: 1; min-height: 0; overflow: auto; padding: 12px; }
.float-body.qa-float-body { display: flex; flex-direction: column; gap: 8px; overflow: hidden; }
.float-panel .detail-head { flex-wrap: wrap; align-items: center; }
.float-panel .detail-metrics { grid-template-columns: repeat(3, 1fr); }
.float-panel .photo-grid { grid-template-columns: repeat(auto-fill, minmax(220px, 1fr)); }
#floatQa { left: 1368px; top: 104px; width: 520px; height: 660px; }
#floatSite { left: 28px; top: 104px; width: 560px; height: 770px; }
#floatFilters { left: 600px; top: 100px; width: 760px; height: 500px; }
#floatMulti { left: 600px; top: 110px; width: 760px; height: 600px; }
#floatOpacity { left: 760px; top: 104px; width: 360px; height: 218px; }
#floatFilters .float-body { display: flex; flex-direction: column; gap: 12px; overflow: auto; }
.float-body.multi-float-body { display: flex; flex-direction: column; gap: 8px; overflow: hidden; }
.opacity-body { display: flex; flex-direction: column; gap: 10px; }
.opacity-row { display: flex; justify-content: space-between; align-items: center; font-size: 12px; color: #a5f3fc; }
.opacity-body input[type="range"] { width: 100%; accent-color: #22d3ee; }
.opacity-actions { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.opacity-status { margin-left: auto; font-size: 10px; color: #6f9cb1; }
/* 全屏地图背景 + 顶部固定悬浮侧窗 */
.map-bg { position: absolute; inset: 0; z-index: 1; overflow: hidden; }
.map-bg .map-stage {
  position: absolute; inset: 0; border-radius: 0;
  background: radial-gradient(70% 80% at 50% 55%, rgba(12,66,88,.22), rgba(2,10,16,0) 72%);
}
.map-bg .map-canvas { filter: blur(.35px) brightness(.92) saturate(.96); }
.map-depth {
  position: absolute; inset: 0; z-index: 2; pointer-events: none;
  background:
    radial-gradient(circle at 50% 50%, transparent 38%, rgba(2,10,16,.28) 72%, rgba(2,10,16,.62) 100%),
    linear-gradient(180deg, rgba(2,10,16,.5) 0%, transparent 18%, transparent 76%, rgba(2,10,16,.55) 100%);
}
.map-bg .map-controls { top: 250px; right: 430px; }
.map-bg .map-legend { left: 430px; bottom: 146px; }
.map-bg .map-hint { right: 430px; bottom: 146px; }
#stage::before, #stage::after { z-index: 2; }
.grid {
  position: absolute; inset: 0; z-index: 10; height: auto; padding: 0;
  display: block; pointer-events: none;
}
.left, .right {
  position: absolute; top: 92px; bottom: 18px; z-index: 12;
  pointer-events: auto;
}
.left { left: 22px; width: 372px; }
.right { right: 22px; width: 388px; }
.center {
  position: absolute; left: 408px; right: 410px; top: 92px; bottom: 18px; z-index: 11;
  display: flex; flex-direction: column; gap: 12px; pointer-events: none; min-height: 0;
}
.center > * { pointer-events: auto; }
.center .region-tabs { margin-top: 0; }
.timeline-bar {
  flex: none; height: 52px; width: 100%; margin-top: auto; padding: 0 14px;
  display: flex; align-items: center; gap: 12px;
  border-radius: 8px; border: 1px solid rgba(56,189,248,.22);
  background: linear-gradient(180deg, rgba(7,34,49,.82), rgba(3,18,28,.88));
  backdrop-filter: blur(14px) saturate(1.1); -webkit-backdrop-filter: blur(14px) saturate(1.1);
  box-shadow: 0 12px 30px rgba(0,0,0,.3), inset 0 0 20px rgba(34,211,238,.05);
  pointer-events: auto;
}
.timeline-play {
  flex: none; width: 32px; height: 32px; border-radius: 8px; cursor: pointer;
  color: #04121a; background: linear-gradient(180deg, #a5f3fc, #22d3ee);
  border: 1px solid #67e8f9; font-size: 14px; font-weight: 700;
}
.timeline-play:hover { box-shadow: 0 0 14px rgba(34,211,238,.5); }
.timeline-current { flex: none; width: 132px; display: flex; flex-direction: column; gap: 2px; }
.timeline-label { font-size: 9px; letter-spacing: .8px; color: #6f9cb1; }
.timeline-value { font-family: "Bahnschrift", "Segoe UI", sans-serif; font-size: 14px; color: #a5f3fc; }
.timeline-slider-wrap { position: relative; flex: 1; height: 38px; display: flex; align-items: center; }
#timelineRange { width: 100%; accent-color: #22d3ee; cursor: pointer; }
.timeline-ticks {
  position: absolute; left: 0; right: 0; top: 28px; pointer-events: none;
  display: flex; justify-content: space-between; font-size: 8px; color: #5f8ca3;
  font-family: "Bahnschrift", "Segoe UI", sans-serif;
}
.timeline-tick.active { color: #a5f3fc; }
.timeline-reset {
  flex: none; font-family: inherit; font-size: 10px; cursor: pointer;
  color: #9fd0e3; background: rgba(8,40,56,.78); border: 1px solid rgba(56,189,248,.28);
  border-radius: 4px; padding: 4px 8px;
}
.timeline-reset:hover { color: #fff; border-color: #22d3ee; }
.left > .card, .right > .card {
  flex: 1; backdrop-filter: blur(16px) saturate(1.15); -webkit-backdrop-filter: blur(16px) saturate(1.15);
  background: linear-gradient(180deg, rgb(7 34 49 / var(--side-alpha-top, .35)), rgb(3 16 26 / var(--side-alpha-bottom, .55)));
  box-shadow: 0 18px 40px rgba(0,0,0,.38), inset 0 0 28px rgba(34,211,238,.08);
}
.kpi {
  backdrop-filter: blur(14px) saturate(1.15); -webkit-backdrop-filter: blur(14px) saturate(1.15);
  background: linear-gradient(180deg, rgba(7,34,49,.84), rgba(3,16,26,.9));
  box-shadow: 0 14px 34px rgba(0,0,0,.32), inset 0 0 22px rgba(34,211,238,.06);
}
.map-titlebar {
  flex: none; height: 46px; padding: 0 14px; display: flex; align-items: center; justify-content: space-between;
  border-radius: 8px; border: 1px solid rgba(56,189,248,.22);
  background: linear-gradient(180deg, rgba(7,34,49,.82), rgba(3,18,28,.88));
  backdrop-filter: blur(14px) saturate(1.1); -webkit-backdrop-filter: blur(14px) saturate(1.1);
  box-shadow: 0 12px 30px rgba(0,0,0,.3), inset 0 0 20px rgba(34,211,238,.05);
}
.map-titlebar-title {
  position: relative; padding-left: 10px; font-size: 14px; font-weight: 700;
  letter-spacing: 1px; color: #c9f0ff;
}
.map-titlebar-title::before {
  content: ""; position: absolute; left: 0; top: 2px; bottom: 2px; width: 3px;
  border-radius: 2px; background: linear-gradient(180deg, #67e8f9, #0ea5e9);
  box-shadow: 0 0 8px rgba(34,211,238,.8);
}
.topbar {
  z-index: 30;
  background: linear-gradient(180deg, rgba(2,10,16,.55), rgba(2,10,16,0) 100%);
}
.sm {
  display: flex; flex-direction: column; align-items: center; justify-content: center;
  text-align: center; gap: 1px; padding: 4px 6px;
}
.detail-metric {
  display: flex; flex-direction: column; align-items: center; justify-content: center;
  text-align: center; gap: 2px;
}
.sm-label, .detail-metric .dm-label { display: block; }
.sm .metric-icon, .detail-metric .metric-icon { margin-bottom: 2px; }
.metric-icon { display: inline-flex; flex: none; width: 42px; height: 42px; opacity: .95; }
.metric-icon svg { display: block; width: 100%; height: 100%; }
.metric-icon.mi-ph { color: #67e8f9; }
.metric-icon.mi-al { color: #fbbf24; }
.metric-icon.mi-health { color: #34d399; }
.metric-icon.mi-cec { color: #a78bfa; }
.metric-icon.mi-soc { color: #4ade80; }
.metric-icon.mi-exal { color: #fb7185; }
.panel-note { color: #6f9cb1; font-size: 11px; line-height: 1.6; }
.filter-grid { display: grid; grid-template-columns: repeat(3, 1fr); gap: 14px; }
.filter-group {
  padding: 10px 12px; border-radius: 8px; background: rgba(4,22,34,.55);
  border: 1px solid rgba(56,189,248,.16);
}
.fg-title { margin-bottom: 8px; font-size: 11px; color: #88b6c9; letter-spacing: .5px; }
.check-grid { display: flex; flex-wrap: wrap; gap: 6px 12px; max-height: 128px; overflow: auto; }
.chk { display: inline-flex; align-items: center; gap: 5px; font-size: 11px; color: #c9e8f3; cursor: pointer; }
.chk input { accent-color: #22d3ee; }
.filter-group select,
.filter-group input[type="number"] {
  width: 100%; background: rgba(2,14,22,.85); color: #cfefff;
  border: 1px solid rgba(56,189,248,.25); border-radius: 5px; padding: 6px 8px;
}
.filter-group select[multiple] { height: 148px; }
.range-row { display: flex; align-items: center; gap: 8px; font-size: 11px; color: #c9e8f3; }
.range-row input[type="range"] { flex: 1; accent-color: #22d3ee; }
.panel-actions { display: flex; gap: 10px; }
.primary-btn {
  font-family: inherit; font-weight: 700; cursor: pointer; color: #04121a;
  background: linear-gradient(180deg, #a5f3fc, #22d3ee);
  border: 1px solid #67e8f9; border-radius: 6px; padding: 8px 18px;
}
.primary-btn:hover { box-shadow: 0 0 16px rgba(34,211,238,.5); }
.ghost-btn {
  font-family: inherit; cursor: pointer; color: #9fd0e3;
  background: rgba(8,40,56,.78); border: 1px solid rgba(56,189,248,.28);
  border-radius: 6px; padding: 8px 18px;
}
.ghost-btn:hover { color: #fff; border-color: #22d3ee; }
.qa-messages {
  flex: 1; min-height: 0; overflow: auto; display: flex; flex-direction: column;
  gap: 10px; padding-right: 6px;
}
.qa-msg {
  max-width: 88%; padding: 10px 12px; border-radius: 8px;
  font-size: 12px; line-height: 1.65; overflow-x: auto;
}
.qa-msg.user {
  align-self: flex-end; color: #eaffff; background: rgba(34,211,238,.18);
  border: 1px solid rgba(34,211,238,.35);
}
.qa-msg.assistant {
  align-self: flex-start; color: #cfefff; background: rgba(5,28,40,.8);
  border: 1px solid rgba(56,189,248,.2);
}
.qa-badge {
  display: inline-block; margin-right: 6px; padding: 1px 6px; border-radius: 4px;
  font-size: 9px; font-weight: 700; color: #04121a; background: linear-gradient(180deg,#a5f3fc,#22d3ee);
  vertical-align: 1px;
}
.qa-loading { color: #7fa9bd; font-size: 11px; }
.qa-sub { margin-top: 8px; font-size: 10px; color: #6f9cb1; }
.qa-msg code { padding: 1px 4px; border-radius: 3px; background: rgba(34,211,238,.12); color: #a5f3fc; }
.qa-quick { display: flex; flex-wrap: wrap; gap: 8px; }
.qa-quick button { font-size: 11px; }
.qa-form { display: flex; gap: 10px; }
.qa-form input {
  flex: 1; min-width: 0; padding: 8px 10px; color: #eaffff;
  background: rgba(2,14,22,.85); border: 1px solid rgba(56,189,248,.28); border-radius: 6px;
}
.qa-form input:focus { outline: none; border-color: #22d3ee; box-shadow: 0 0 12px rgba(34,211,238,.25); }
.qa-table { width: 100%; border-collapse: collapse; margin-top: 8px; font-size: 10px; }
.qa-table th, .qa-table td {
  padding: 4px 7px; text-align: left; white-space: nowrap;
  border-bottom: 1px solid rgba(56,189,248,.12);
}
.qa-table th { color: #7fa9bd; font-weight: 400; }
.qa-table td { color: #c9e8f3; }
.detail-head { display: flex; align-items: baseline; gap: 12px; }
.detail-title { font-family: "Bahnschrift", "Segoe UI", sans-serif; font-size: 26px; font-weight: 700; color: #eaffff; }
.detail-sub { font-size: 11px; color: #6f9cb1; }
.site-select {
  margin-left: auto; padding: 6px 10px; color: #cfefff; background: rgba(2,14,22,.85);
  border: 1px solid rgba(56,189,248,.25); border-radius: 5px;
}
.detail-metrics { display: grid; grid-template-columns: repeat(6, 1fr); gap: 10px; }
.detail-metric {
  padding: 9px 10px; border-radius: 7px; background: rgba(5,26,38,.62);
  border: 1px solid rgba(56,189,248,.16);
}
.detail-metric .dm-label { font-size: 10px; color: #749db2; }
.detail-metric .dm-value {
  margin-top: 3px; font-family: "Bahnschrift", "Segoe UI", sans-serif;
  font-size: 20px; font-weight: 700; color: #67e8f9;
}
.detail-metric .dm-value small { font-size: 9px; color: #5c8497; font-weight: 400; margin-left: 2px; }
.detail-section-title { margin-top: 4px; font-size: 12px; color: #9fe8f5; font-weight: 700; }
.photo-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(250px, 1fr)); gap: 12px; }
.photo-card {
  padding: 6px; border-radius: 8px; background: rgba(4,22,34,.55);
  border: 1px solid rgba(56,189,248,.16);
}
.photo-card img { display: block; width: 100%; border-radius: 5px; }
.photo-card .photo-name { margin-top: 5px; font-size: 10px; color: #6f9cb1; }
.multi-head { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
.multi-head select {
  padding: 6px 10px; color: #cfefff; background: rgba(2,14,22,.85);
  border: 1px solid rgba(56,189,248,.25); border-radius: 5px;
}
#multiTitle { font-size: 14px; color: #a5f3fc; font-weight: 700; letter-spacing: .5px; }
#multiChart { flex: 1; min-height: 0; width: 100%; }
.empty { display: flex; align-items: center; justify-content: center; height: 100%; color: #6f9cb1; font-size: 14px; }

@keyframes dashMapReveal {
  0% { opacity: 0; transform: scale(1.07); filter: brightness(.4) saturate(.72); }
  55% { opacity: 1; }
  100% { opacity: 1; transform: scale(1); filter: brightness(1) saturate(1); }
}
@keyframes dashSideLeft {
  0% { opacity: 0; transform: translateX(-118%) scale(.97); }
  58% { opacity: 1; transform: translateX(2.4%) scale(1.006); }
  78% { transform: translateX(-1.1%) scale(1); }
  100% { opacity: 1; transform: translateX(0) scale(1); }
}
@keyframes dashSideRight {
  0% { opacity: 0; transform: translateX(118%) scale(.97); }
  58% { opacity: 1; transform: translateX(-2.4%) scale(1.006); }
  78% { transform: translateX(1.1%) scale(1); }
  100% { opacity: 1; transform: translateX(0) scale(1); }
}
@keyframes dashTopIn {
  0% { opacity: 0; transform: translateY(-14px); }
  100% { opacity: 1; transform: translateY(0); }
}
@keyframes dashCenterIn {
  0% { opacity: 0; transform: translateY(16px) scale(.985); }
  100% { opacity: 1; transform: translateY(0) scale(1); }
}
@keyframes dashFadeIn {
  0% { opacity: 0; }
  100% { opacity: 1; }
}
body.is-preparing .map-bg .map-stage {
  opacity: 0; transform: scale(1.07); filter: brightness(.4) saturate(.72);
  transform-origin: 50% 50%;
}
body.is-preparing .topbar { opacity: 0; transform: translateY(-14px); }
body.is-preparing .left { opacity: 0; transform: translateX(-118%) scale(.97); pointer-events: none; }
body.is-preparing .right { opacity: 0; transform: translateX(118%) scale(.97); pointer-events: none; }
body.is-preparing .center > * { opacity: 0; transform: translateY(16px) scale(.985); }
body.is-preparing .map-bg .map-controls,
body.is-preparing .map-bg .map-legend,
body.is-preparing .map-bg .map-hint { opacity: 0; }
body.is-entering .map-bg .map-stage {
  transform-origin: 50% 50%; will-change: transform, opacity, filter;
  animation: dashMapReveal 1.35s cubic-bezier(.16,1,.3,1) both;
}
body.is-entering .topbar {
  animation: dashTopIn .85s cubic-bezier(.16,1,.3,1) .08s both;
}
body.is-entering .left {
  pointer-events: none; will-change: transform, opacity;
  animation: dashSideLeft 1.05s cubic-bezier(.16,1,.3,1) .28s both;
}
body.is-entering .right {
  pointer-events: none; will-change: transform, opacity;
  animation: dashSideRight 1.05s cubic-bezier(.16,1,.3,1) .36s both;
}
body.is-entering .center > * {
  animation: dashCenterIn .78s cubic-bezier(.16,1,.3,1) both;
}
body.is-entering .center > *:nth-child(1) { animation-delay: .32s; }
body.is-entering .center > *:nth-child(2) { animation-delay: .38s; }
body.is-entering .center > *:nth-child(3) { animation-delay: .44s; }
body.is-entering .center > *:nth-child(4) { animation-delay: .50s; }
body.is-entering .map-bg .map-controls,
body.is-entering .map-bg .map-legend,
body.is-entering .map-bg .map-hint {
  animation: dashFadeIn .8s ease-out .5s both;
}
@media (prefers-reduced-motion: reduce) {
  body.is-preparing .map-bg .map-stage,
  body.is-preparing .topbar,
  body.is-preparing .left,
  body.is-preparing .right,
  body.is-preparing .center > *,
  body.is-preparing .map-bg .map-controls,
  body.is-preparing .map-bg .map-legend,
  body.is-preparing .map-bg .map-hint {
    opacity: 1 !important; transform: none !important; filter: none !important;
  }
  body.is-entering .map-stage,
  body.is-entering .topbar,
  body.is-entering .left,
  body.is-entering .right,
  body.is-entering .center > *,
  body.is-entering .map-bg .map-controls,
  body.is-entering .map-bg .map-legend,
  body.is-entering .map-bg .map-hint {
    animation: none !important;
  }
  body.is-entering .left,
  body.is-entering .right,
  body.is-preparing .left,
  body.is-preparing .right { pointer-events: auto; }
}
</style>
</head>
<body class="__ENTER_CLASS__">
<div id="stage">
  <header class="topbar">
    <div class="top-left">
      <span class="dot"></span>
      <span>海南省 · 热带土壤监测</span>
      <span class="sep"></span>
      <span id="topDate">--</span>
    </div>
    <div class="title-wrap">
      <div class="title">热带酸性土壤健康专项数据库</div>
      <div class="subtitle">TROPICAL ACID SOIL HEALTH DASHBOARD · HAINAN</div>
    </div>
    <div class="top-right">
      <span class="chip active">总览大屏</span>
      <span class="chip">三维驾驶舱</span>
      <span class="clock" id="clock">--:--:--</span>
    </div>
  </header>
  <div class="map-bg" id="mapBg">
    <div class="map-stage">
      <div id="map3d" class="map-canvas"></div>
      <div id="mapLabels" class="map-labels"></div>
      <div id="mapTip" class="map-tip"></div>
      <div class="map-depth"></div>
      <div class="map-controls" id="mapControls">
        <span class="mc-label">旋转速度</span>
        <input id="rotateSpeed" type="range" min="0" max="100" step="1" value="52" />
        <span class="mc-value" id="rotateSpeedVal">52%</span>
        <button id="rotateToggle" type="button">暂停</button>
      </div>
    </div>
    <div class="map-legend">
      <span><i class="lg-dot" style="background:#ef4444"></i>pH&lt;4.5</span>
      <span><i class="lg-dot" style="background:#f59e0b"></i>4.5-5.0</span>
      <span><i class="lg-dot" style="background:#eab308"></i>5.0-5.5</span>
      <span><i class="lg-dot" style="background:#22c55e"></i>5.5-6.0</span>
      <span><i class="lg-dot" style="background:#14b8a6"></i>≥6.0</span>
      <span>圆点 = 样点 · 地形 = SRTM 真实海拔</span>
    </div>
    <div class="map-hint">点击样点飞行聚焦 · 拖拽旋转 · 滚轮缩放</div>
  </div>
  <main class="grid">
    <section class="col left">
      <div class="card">
        <div class="card-head"><span>区域平均 pH</span><span class="tag">REGION</span></div>
        <div id="regionChart" class="chart"></div>
      </div>
      <div class="card">
        <div class="card-head"><span>pH 分级占比</span><span class="tag">DISTRIBUTION</span></div>
        <div id="phDonut" class="chart"></div>
      </div>
      <div class="card">
        <div class="card-head"><span>年度 pH / 铝饱和度趋势</span><span class="tag">TREND</span></div>
        <div id="trendChart" class="chart"></div>
      </div>
    </section>
    <section class="col center">
      <div class="kpi-row">
        <div class="kpi"><div class="kpi-label">样点数</div><div class="kpi-value" id="kpiSites">--</div><div class="kpi-unit">个</div></div>
        <div class="kpi"><div class="kpi-label">采样记录</div><div class="kpi-value" id="kpiRecords">--</div><div class="kpi-unit">条</div></div>
        <div class="kpi"><div class="kpi-label">平均 pH</div><div class="kpi-value" id="kpiPh">--</div><div class="kpi-unit"></div></div>
        <div class="kpi"><div class="kpi-label">平均铝饱和度</div><div class="kpi-value" id="kpiAl">--</div><div class="kpi-unit">%</div></div>
        <div class="kpi"><div class="kpi-label">平均健康评分</div><div class="kpi-value" id="kpiHealth">--</div><div class="kpi-unit">分</div></div>
      </div>
      <div class="map-titlebar">
        <span class="map-titlebar-title">海南岛真实地貌与土壤健康三维分布</span>
        <span class="map-tools">
          <button class="tool-btn" data-open-float="filters">筛选</button>
          <button class="tool-btn" data-open-float="qa">问答</button>
          <button class="tool-btn" data-open-float="siteDetail">详情</button>
          <button class="tool-btn" data-open-float="multi">多期</button>
          <button class="tool-btn" data-open-float="opacity" title="窗口透明度">透明</button>
          <span class="tag">3D TERRAIN</span>
        </span>
      </div>
      <div class="timeline-bar">
        <button class="timeline-play" id="timelinePlay" type="button" title="播放时间轴">▶</button>
        <div class="timeline-current">
          <span class="timeline-label">时间轴 · 累计</span>
          <span class="timeline-value" id="timelineValue">全部时期</span>
        </div>
        <div class="timeline-slider-wrap">
          <input id="timelineRange" type="range" min="0" max="0" step="1" value="0" />
          <div class="timeline-ticks" id="timelineTicks"></div>
        </div>
        <button class="timeline-reset" id="timelineReset" type="button">全部</button>
      </div>
      <div class="region-tabs" id="regionTabs"></div>
    </section>
    <section class="col right">
      <div class="card">
        <div class="card-head">
          <span>样点详情</span>
          <span class="card-head-right">
            <button class="tool-btn" data-open-float="siteDetail">展开</button>
            <span class="tag" id="siteTag">SITE</span>
          </span>
        </div>
        <div class="site-title" id="siteTitle">请选择样点</div>
        <div class="site-sub" id="siteSub">点击地图上的样点查看详情</div>
        <div class="site-metrics" id="siteMetrics"></div>
      </div>
      <div class="card">
        <div class="card-head"><span>深度剖面</span><span class="tag">PROFILE</span></div>
        <div id="profileChart" class="chart"></div>
      </div>
      <div class="card">
        <div class="card-head"><span>样点 vs 区域</span><span class="tag">RADAR</span></div>
        <div id="radarChart" class="chart"></div>
      </div>
    </section>
  </main>
  <div id="floatFilters" class="float-panel">
    <div class="float-head" data-drag-handle="floatFilters" title="拖动标题栏移动">
      <span class="float-title">筛选条件</span>
      <button class="float-close" type="button" data-close-float="filters">×</button>
    </div>
    <div class="float-body">
      <div class="filter-grid">
        <div class="filter-group">
          <div class="fg-title">区域（可多选）</div>
          <div id="fRegions" class="check-grid"></div>
        </div>
        <div class="filter-group">
          <div class="fg-title">土地利用</div>
          <div id="fLanduse" class="check-grid"></div>
        </div>
        <div class="filter-group">
          <div class="fg-title">pH 测定方法</div>
          <div id="fMethods" class="check-grid"></div>
        </div>
        <div class="filter-group">
          <div class="fg-title">采样时间（可多选，空 = 全部）</div>
          <select id="fDates" multiple size="8"></select>
        </div>
        <div class="filter-group">
          <div class="fg-title">pH 范围</div>
          <div class="range-row">
            <span>下限</span>
            <input id="fPhMin" type="range" min="3.0" max="8.0" step="0.1" value="3.0" />
            <span id="fPhMinVal">3.00</span>
          </div>
          <div class="range-row" style="margin-top:8px;">
            <span>上限</span>
            <input id="fPhMax" type="range" min="3.0" max="8.0" step="0.1" value="8.0" />
            <span id="fPhMaxVal">8.00</span>
          </div>
        </div>
        <div class="filter-group">
          <div class="fg-title">深度上限（cm）</div>
          <div class="range-row">
            <input id="fDepth" type="range" min="0" max="100" step="10" value="100" />
            <span id="fDepthVal">100</span>
          </div>
          <label class="chk" style="margin-top:10px;">
            <input id="fLatest" type="checkbox" />
            <span>仅分析各点位最新一期</span>
          </label>
        </div>
      </div>
      <div class="panel-actions">
        <button id="filterApply" class="primary-btn" type="button">应用筛选</button>
        <button id="filterReset" class="ghost-btn" type="button">重置全部筛选</button>
      </div>
      <div class="panel-note">筛选会同步更新 KPI、区域图、pH 分级、年度趋势、3D 地图和样点面板；区域底部标签也可快速切换单个区域。</div>
    </div>
  </div>
  <div id="floatMulti" class="float-panel">
    <div class="float-head" data-drag-handle="floatMulti" title="拖动标题栏移动">
      <span class="float-title">多期图表</span>
      <button class="float-close" type="button" data-close-float="multi">×</button>
    </div>
    <div class="float-body multi-float-body">
      <div class="multi-head">
        <div id="multiTitle">多期图表</div>
        <select id="multiMetric">
          <option value="ph">pH</option>
          <option value="al">铝饱和度</option>
          <option value="health">健康评分</option>
        </select>
      </div>
      <div id="multiChart"></div>
    </div>
  </div>
  <div id="floatOpacity" class="float-panel">
    <div class="float-head" data-drag-handle="floatOpacity" title="拖动标题栏移动">
      <span class="float-title">窗口透明度</span>
      <button class="float-close" type="button" data-close-float="opacity">×</button>
    </div>
    <div class="float-body opacity-body">
      <div class="opacity-row">
        <span>左右侧边窗口</span>
        <span id="opacityValue">35% / 55%</span>
      </div>
      <input id="sideAlphaRange" type="range" min="5" max="90" step="1" value="35" />
      <div class="panel-note">数值越小越透明；设置会保存到当前浏览器。</div>
      <div class="opacity-actions">
        <button id="opacitySave" class="primary-btn" type="button">保存</button>
        <button id="opacityReset" class="ghost-btn" type="button">恢复默认</button>
        <span id="opacityStatus" class="opacity-status"></span>
      </div>
    </div>
  </div>
  <div id="floatQa" class="float-panel">
    <div class="float-head" data-drag-handle="floatQa" title="拖动标题栏移动">
      <span class="float-title">智能问答</span>
      <button class="float-close" type="button" data-close-float="qa">×</button>
    </div>
    <div class="float-body qa-float-body">
      <div id="qaMessages" class="qa-messages"></div>
      <div class="panel-note" id="qaModeNote">本地实时统计问答，基于全库数据。</div>
      <div id="qaQuick" class="qa-quick"></div>
      <form id="qaForm" class="qa-form">
        <input id="qaInput" type="text" autocomplete="off" placeholder="例如：五指山的平均pH是多少 / S0059的详情 / 哪些样点有多期采样时间" />
        <button class="primary-btn" type="submit">提问</button>
      </form>
    </div>
  </div>
  <div id="floatSite" class="float-panel">
    <div class="float-head" data-drag-handle="floatSite" title="拖动标题栏移动">
      <span class="float-title">样点详情</span>
      <button class="float-close" type="button" data-close-float="siteDetail">×</button>
    </div>
    <div class="float-body" id="siteDetailContent"></div>
  </div>
</div>
<script>
(function () {
  'use strict';

  var DATA = __DATA_JSON__;
  var QA_API = DATA.qaApi || { enabled: false };
  var GEO = __GEO_JSON__;
  var DEM = __DEM_JSON__;
  var $ = function (id) { return document.getElementById(id); };
  var fmt = function (v, d) {
    if (v === null || v === undefined || isNaN(Number(v))) return '--';
    return Number(v).toFixed(d === undefined ? 1 : d);
  };
  var mean = function (arr) {
    var a = (arr || []).filter(function (v) { return v !== null && v !== undefined && !isNaN(Number(v)); });
    if (!a.length) return null;
    return a.reduce(function (x, y) { return x + Number(y); }, 0) / a.length;
  };
  var uniq = function (arr) { return Array.from(new Set(arr)); };
  var norm = function (s) { return String(s === null || s === undefined ? '' : s).replace(/(黎族苗族自治县|黎族自治县|苗族自治县|市|县|区)$/, ''); };

  var records = (DATA.records || []).filter(function (r) { return r && r.site; });
  records.forEach(function (r) { r.region = norm(r.region); });
  var PHOTOS = DATA.photos || {};
  var esc = function (s) {
    return String(s === null || s === undefined ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  };

  function aggregateSites(recs) {
    var siteMap = new Map();
    recs.forEach(function (r) {
      if (!siteMap.has(r.site)) siteMap.set(r.site, { site: r.site, region: r.region, lon: 0, lat: 0, rows: [] });
      siteMap.get(r.site).rows.push(r);
    });
    return Array.from(siteMap.values()).map(function (s) {
      s.lon = mean(s.rows.map(function (r) { return r.lon; }));
      s.lat = mean(s.rows.map(function (r) { return r.lat; }));
      s.ph = mean(s.rows.map(function (r) { return r.ph; }));
      s.al = mean(s.rows.map(function (r) { return r.al; }));
      s.health = mean(s.rows.map(function (r) { return r.health; }));
      s.cec = mean(s.rows.map(function (r) { return r.cec; }));
      s.soc = mean(s.rows.map(function (r) { return r.soc; }));
      s.exAl = mean(s.rows.map(function (r) { return r.exAl; }));
      s.records = s.rows.length;
      s.dates = uniq(s.rows.map(function (r) { return r.date; }).filter(Boolean)).sort();
      s.latest = s.dates.length ? s.dates[s.dates.length - 1] : '';
      return s;
    });
  }

  var sites = aggregateSites(records);
  var siteById = new Map(sites.map(function (s) { return [s.site, s]; }));
  var regions = uniq(records.map(function (r) { return r.region; }).filter(Boolean)).sort(function (a, b) { return a.localeCompare(b, 'zh'); });
  var allDates = uniq(records.map(function (r) { return r.date; }).filter(Boolean)).sort();
  var allLanduse = uniq(records.map(function (r) { return r.landuse; }).filter(Boolean)).sort();
  var allMethods = uniq(records.map(function (r) { return r.method; }).filter(Boolean)).sort();
  var timelineYears = uniq(records.map(function (r) { return String(r.date || "").slice(0, 4); }).filter(Boolean)).sort();

  var defaultFilters = function () {
    return { regions: [], landuse: [], methods: [], dates: [], latestOnly: false, phMin: 3.0, phMax: 8.0, depthMax: 100 };
  };
  var state = {
    region: null, site: null, filters: defaultFilters(),
    timelineIndex: timelineYears.length ? timelineYears.length - 1 : 0,
    timelinePlaying: false, timelineTimer: null, qaHighlight: []
  };
  var chartMulti = null;
  var floatZ = 50;
  if (sites.length) {
    var initial = sites.slice().sort(function (a, b) {
      return (b.dates.length - a.dates.length) || ((a.ph || 9) - (b.ph || 9));
    })[0];
    state.site = initial.site;
  }

  var activeRecords = records;
  var filteredRecords = function () { return activeRecords; };
  var filteredSites = function () { return sites; };

  function applyFilters() {
    var f = state.filters;
    var cutoffYear = timelineYears[state.timelineIndex] || "";
    var list = records.filter(function (r) {
      if (f.regions.length && f.regions.indexOf(r.region) < 0) return false;
      if (f.landuse.length && f.landuse.indexOf(r.landuse) < 0) return false;
      if (f.methods.length && f.methods.indexOf(r.method) < 0) return false;
      if (f.dates.length && f.dates.indexOf(r.date) < 0) return false;
      if (cutoffYear && String(r.date || "").slice(0, 4) > cutoffYear) return false;
      if (r.ph !== null && r.ph !== undefined && (r.ph < f.phMin || r.ph > f.phMax)) return false;
      if (r.depthTop !== null && r.depthTop !== undefined && r.depthTop > f.depthMax) return false;
      return true;
    });
    if (f.latestOnly) {
      var latest = {};
      list.forEach(function (r) {
        if (!latest[r.site] || (r.date || '') > latest[r.site]) latest[r.site] = r.date || '';
      });
      list = list.filter(function (r) { return (r.date || '') === latest[r.site]; });
    }
    activeRecords = list;
    sites = aggregateSites(list);
    siteById = new Map(sites.map(function (s) { return [s.site, s]; }));
    state.region = f.regions.length === 1 ? f.regions[0] : null;
    if (!state.site || !siteById.has(state.site)) {
      var pick = sites.slice().sort(function (a, b) { return (b.health || 0) - (a.health || 0); })[0];
      state.site = pick ? pick.site : null;
    }
    renderAll();
    syncFilterPanel();
    updateTimelineUI();
  }

  function stopTimeline() {
    if (state.timelineTimer) {
      clearInterval(state.timelineTimer);
      state.timelineTimer = null;
    }
    state.timelinePlaying = false;
    if ($("timelinePlay")) {
      $("timelinePlay").textContent = "▶";
      $("timelinePlay").classList.remove("playing");
    }
  }

  function updateTimelineUI() {
    var range = $("timelineRange");
    if (!range) return;
    var last = Math.max(0, timelineYears.length - 1);
    var idx = Math.max(0, Math.min(last, state.timelineIndex));
    range.max = String(last);
    range.value = String(idx);
    if ($("timelineValue")) {
      $("timelineValue").textContent =
        timelineYears.length && idx < last ? "截至 " + timelineYears[idx] : "全部时期";
    }
    var ticks = $("timelineTicks");
    if (ticks) {
      Array.prototype.forEach.call(ticks.querySelectorAll(".timeline-tick"), function (tick) {
        tick.classList.toggle("active", Number(tick.getAttribute("data-index")) === idx);
      });
    }
    if ($("timelinePlay")) {
      $("timelinePlay").textContent = state.timelinePlaying ? "❚❚" : "▶";
      $("timelinePlay").classList.toggle("playing", state.timelinePlaying);
      $("timelinePlay").disabled = !timelineYears.length;
    }
  }

  function toggleTimelinePlay() {
    if (state.timelinePlaying) {
      stopTimeline();
      updateTimelineUI();
      return;
    }
    if (!timelineYears.length) return;
    var last = timelineYears.length - 1;
    if (state.timelineIndex >= last) {
      state.timelineIndex = 0;
      applyFilters();
    }
    state.timelinePlaying = true;
    updateTimelineUI();
    state.timelineTimer = setInterval(function () {
      if (state.timelineIndex >= last) {
        stopTimeline();
        updateTimelineUI();
        return;
      }
      state.timelineIndex += 1;
      applyFilters();
      if (state.timelineIndex >= last) {
        stopTimeline();
        updateTimelineUI();
      }
    }, 900);
  }

  function buildTimelineUI() {
    var range = $("timelineRange");
    if (!range) return;
    range.max = String(Math.max(0, timelineYears.length - 1));
    range.value = String(state.timelineIndex);
    if ($("timelineTicks")) {
      $("timelineTicks").innerHTML = timelineYears.map(function (year, idx) {
        return '<span class="timeline-tick" data-index="' + idx + '">' + esc(year) + "</span>";
      }).join("");
    }
    range.addEventListener("input", function () {
      stopTimeline();
      state.timelineIndex = parseInt(range.value, 10) || 0;
      applyFilters();
    });
    if ($("timelinePlay")) $("timelinePlay").addEventListener("click", toggleTimelinePlay);
    if ($("timelineReset")) {
      $("timelineReset").addEventListener("click", function () {
        stopTimeline();
        state.timelineIndex = Math.max(0, timelineYears.length - 1);
        applyFilters();
      });
    }
    updateTimelineUI();
  }

  var SIDE_ALPHA_DEFAULT = 0.35;
  var SIDE_ALPHA_KEY = "soil-side-alpha-" + String(DATA.user || "guest");

  function readSideAlpha() {
    try {
      var saved = JSON.parse(window.localStorage.getItem(SIDE_ALPHA_KEY) || "null");
      if (saved && isFinite(Number(saved.top))) return Math.max(0.05, Math.min(0.9, Number(saved.top)));
    } catch (e) {}
    return null;
  }

  function saveSideAlpha(top, bottom) {
    try {
      window.localStorage.setItem(SIDE_ALPHA_KEY, JSON.stringify({ top: top, bottom: bottom }));
      return true;
    } catch (e) {
      return false;
    }
  }

  function applySideAlpha(top) {
    top = Number(top);
    if (!isFinite(top)) top = SIDE_ALPHA_DEFAULT;
    top = Math.max(0.05, Math.min(0.9, top));
    var bottom = Math.min(1, top + 0.20);
    document.documentElement.style.setProperty("--side-alpha-top", top.toFixed(2));
    document.documentElement.style.setProperty("--side-alpha-bottom", bottom.toFixed(2));
    if ($("sideAlphaRange")) $("sideAlphaRange").value = String(Math.round(top * 100));
    if ($("opacityValue")) $("opacityValue").textContent = Math.round(top * 100) + "% / " + Math.round(bottom * 100) + "%";
    return { top: top, bottom: bottom };
  }

  function setupOpacitySettings() {
    if (!$("sideAlphaRange")) return;
    var saved = readSideAlpha();
    applySideAlpha(saved === null ? SIDE_ALPHA_DEFAULT : saved);
    if (saved !== null && $("opacityStatus")) $("opacityStatus").textContent = "已恢复上次保存";
    $("sideAlphaRange").addEventListener("input", function () {
      applySideAlpha(Number(this.value) / 100);
      if ($("opacityStatus")) $("opacityStatus").textContent = "未保存";
    });
    if ($("opacitySave")) {
      $("opacitySave").addEventListener("click", function () {
        var current = applySideAlpha(Number($("sideAlphaRange").value) / 100);
        var ok = saveSideAlpha(current.top, current.bottom);
        if ($("opacityStatus")) $("opacityStatus").textContent = ok ? "已保存" : "保存失败";
      });
    }
    if ($("opacityReset")) {
      $("opacityReset").addEventListener("click", function () {
        var current = applySideAlpha(SIDE_ALPHA_DEFAULT);
        var ok = saveSideAlpha(current.top, current.bottom);
        if ($("opacityStatus")) $("opacityStatus").textContent = ok ? "已恢复默认" : "保存失败";
      });
    }
  }

  function makeChecks(id, values, selected) {
    var el = $(id);
    if (!el) return;
    el.innerHTML = values.map(function (v) {
      var checked = selected.indexOf(v) >= 0 ? ' checked' : '';
      return '<label class="chk"><input type="checkbox" value="' + esc(v) + '"' + checked +
        '><span>' + esc(v) + '</span></label>';
    }).join('');
  }

  function syncFilterPanel() {
    var f = state.filters;
    if (!$('fRegions')) return;
    makeChecks('fRegions', regions, f.regions);
    makeChecks('fLanduse', allLanduse, f.landuse);
    makeChecks('fMethods', allMethods, f.methods);
    var dateSelect = $('fDates');
    if (dateSelect) {
      dateSelect.innerHTML = allDates.map(function (d) {
        var selected = f.dates.indexOf(d) >= 0 ? ' selected' : '';
        return '<option value="' + esc(d) + '"' + selected + '>' + esc(d) + '</option>';
      }).join('');
    }
    if ($('fPhMin')) {
      $('fPhMin').value = String(f.phMin);
      $('fPhMax').value = String(f.phMax);
      $('fPhMinVal').textContent = Number(f.phMin).toFixed(2);
      $('fPhMaxVal').textContent = Number(f.phMax).toFixed(2);
      $('fDepth').value = String(f.depthMax);
      $('fDepthVal').textContent = String(f.depthMax);
      $('fLatest').checked = Boolean(f.latestOnly);
    }
  }

  function readFilterPanel() {
    var checked = function (id) {
      return Array.prototype.slice.call(document.querySelectorAll('#' + id + ' input:checked')).map(function (i) {
        return i.value;
      });
    };
    var dateSelect = $('fDates');
    var dates = dateSelect ? Array.prototype.slice.call(dateSelect.options).filter(function (o) {
      return o.selected;
    }).map(function (o) { return o.value; }) : [];
    var phMin = parseFloat($('fPhMin').value);
    var phMax = parseFloat($('fPhMax').value);
    if (!isFinite(phMin)) phMin = 3.0;
    if (!isFinite(phMax)) phMax = 8.0;
    if (phMin > phMax) {
      var tmp = phMin;
      phMin = phMax;
      phMax = tmp;
    }
    var depthMax = parseFloat($('fDepth').value);
    if (!isFinite(depthMax)) depthMax = 100;
    return {
      regions: checked('fRegions'),
      landuse: checked('fLanduse'),
      methods: checked('fMethods'),
      dates: dates,
      latestOnly: Boolean($('fLatest') && $('fLatest').checked),
      phMin: phMin,
      phMax: phMax,
      depthMax: depthMax
    };
  }

  function buildFilterPanel() {
    if (!$('filterApply')) return;
    ['fPhMin', 'fPhMax', 'fDepth'].forEach(function (id) {
      var el = $(id);
      if (!el) return;
      el.addEventListener('input', function () {
        if (id === 'fPhMin' && $('fPhMinVal')) $('fPhMinVal').textContent = Number(el.value).toFixed(2);
        if (id === 'fPhMax' && $('fPhMaxVal')) $('fPhMaxVal').textContent = Number(el.value).toFixed(2);
        if (id === 'fDepth' && $('fDepthVal')) $('fDepthVal').textContent = el.value;
      });
    });
    $('filterApply').addEventListener('click', function () {
      state.qaHighlight = [];
      state.filters = readFilterPanel();
      applyFilters();
      closeFloat('filters');
    });
    $('filterReset').addEventListener('click', function () {
      state.qaHighlight = [];
      state.filters = defaultFilters();
      applyFilters();
      closeFloat('filters');
    });
    syncFilterPanel();
  }

  var qaHistory = [];
  var qaLastAction = null;
  var qaPanelReady = false;
  var qaQuickQuestions = [
    "数据库总体酸度情况怎么样",
    "哪些样点有多期采样时间",
    "铝饱和度超过20%的样点有哪些",
    "pH低于4.5怎么改良"
  ];

  function metricInfo(key) {
    var map = {
      ph: { label: "pH", unit: "", field: "ph", digits: 2 },
      al: { label: "铝饱和度", unit: "%", field: "al", digits: 1 },
      health: { label: "健康评分", unit: "分", field: "health", digits: 1 },
      cec: { label: "CEC", unit: "cmol/kg", field: "cec", digits: 2 },
      soc: { label: "有机碳", unit: "g/kg", field: "soc", digits: 1 },
      exAl: { label: "交换性 Al", unit: "cmol/kg", field: "exAl", digits: 2 }
    };
    return map[key] || { label: key, unit: "", field: key, digits: 1 };
  }

  function parseQaMetric(q) {
    var s = String(q || "").toLowerCase();
    if (s.indexOf("ph") >= 0) return "ph";
    if (q.indexOf("铝饱和") >= 0 || q.indexOf("铝毒") >= 0) return "al";
    if (q.indexOf("健康") >= 0) return "health";
    if (q.indexOf("有机碳") >= 0) return "soc";
    if (s.indexOf("cec") >= 0) return "cec";
    if (q.indexOf("交换性") >= 0) return "exAl";
    return null;
  }

  function qaTable(rows, cols, limit) {
    var maxRows = limit || 20;
    var head = "<tr>" + cols.map(function (c) { return "<th>" + esc(c.label) + "</th>"; }).join("") + "</tr>";
    var body = rows.slice(0, maxRows).map(function (r) {
      return "<tr>" + cols.map(function (c) {
        var v = r[c.key];
        var text;
        if (v === null || v === undefined || v === "") {
          text = "--";
        } else if (c.digits !== undefined && !isNaN(Number(v)) && String(v).trim() !== "") {
          text = Number(v).toFixed(c.digits);
        } else {
          text = String(v);
        }
        return "<td>" + esc(text) + "</td>";
      }).join("") + "</tr>";
    }).join("");
    var more = rows.length > maxRows ? '<div class="panel-note">仅显示前 ' + maxRows + ' 条，共 ' + rows.length + ' 条。</div>' : "";
    return '<table class="qa-table">' + head + body + "</table>" + more;
  }

  function questionScope(q) {
    var regs = regions.filter(function (r) { return q.indexOf(r) >= 0; });
    var lus = allLanduse.filter(function (lu) { return q.indexOf(lu) >= 0; });
    var sub = records.filter(function (r) {
      return (!regs.length || regs.indexOf(r.region) >= 0) && (!lus.length || lus.indexOf(r.landuse) >= 0);
    });
    var notes = [];
    if (regs.length) notes.push("区域=" + regs.join("、"));
    if (lus.length) notes.push("土地利用=" + lus.join("、"));
    return {
      records: sub,
      regions: regs,
      landuse: lus,
      scopeLabel: notes.length ? notes.join("，") : "全库"
    };
  }

  function qaAnswer(question) {
    var q = String(question || "").trim();
    if (!q) return "请输入您想查询的土壤问题。";
    qaLastAction = null;
    var scope = questionScope(q);
    var qMetric = parseQaMetric(q);

    if (/多期|不同采样时间|时间变化|趋势|变化趋势|多时间/.test(q)) {
      var bySite = new Map();
      records.forEach(function (r) {
        if (!bySite.has(r.site)) bySite.set(r.site, []);
        bySite.get(r.site).push(r);
      });
      var multi = [];
      bySite.forEach(function (rows, sid) {
        var dates = uniq(rows.map(function (r) { return r.date; }).filter(Boolean)).sort();
        if (dates.length > 1) {
          var sorted = rows.slice().sort(function (a, b) { return String(a.date || "").localeCompare(String(b.date || "")); });
          multi.push({
            site: sid,
            dates: dates.length,
            first: dates[0],
            last: dates[dates.length - 1],
            firstPh: sorted[0].ph,
            lastPh: sorted[sorted.length - 1].ph,
            delta: sorted[sorted.length - 1].ph - sorted[0].ph
          });
        }
      });
      if (!multi.length) return "当前数据库中每个样点只有 1 个采样时间，尚未形成多期时间序列。";
      multi.sort(function (a, b) { return (b.dates - a.dates) || a.site.localeCompare(b.site); });
      var maxDates = Math.max.apply(null, multi.map(function (m) { return m.dates; }));
      qaLastAction = { type: "sites", sites: multi.map(function (m) { return m.site; }) };
      return "<b>当前库中共有 " + multi.length + " 个样点包含多期采样时间，最多 " + maxDates + " 期。</b>" +
        qaTable(multi, [
          { key: "site", label: "样点" }, { key: "dates", label: "期数" },
          { key: "first", label: "首期" }, { key: "last", label: "末期" },
          { key: "firstPh", label: "首期 pH", digits: 2 }, { key: "lastPh", label: "末期 pH", digits: 2 },
          { key: "delta", label: "pH 变化", digits: 2 }
        ], 30);
    }

    var siteMatch = q.match(/[sS](\d{3,5})/);
    if (siteMatch) {
      var sid = "S" + String(parseInt(siteMatch[1], 10)).padStart(4, "0");
      var rows = records.filter(function (r) { return r.site === sid; });
      if (!rows.length) return "数据库中没有找到样点 <b>" + esc(sid) + "</b>。";
      rows.sort(function (a, b) {
        return (String(a.date || "").localeCompare(String(b.date || ""))) ||
          ((a.depthTop || 0) - (b.depthTop || 0));
      });
      var dates = uniq(rows.map(function (r) { return r.date; }).filter(Boolean)).sort();
      var first = rows[0];
      qaLastAction = { type: "site", site: sid };
      return "<b>样点 " + esc(sid) + "</b>（" + esc(first.region) + " · " + esc(first.landuse) +
        " · 母质：" + esc(first.parent) + "）<br>" +
        "- 采样期数：" + dates.length + " 期（" + esc(dates.join("、")) + "）<br>" +
        "- 记录数：" + rows.length + " 条<br>" +
        "- pH 均值：" + fmt(mean(rows.map(function (r) { return r.ph; })), 2) +
        "；铝饱和度均值：" + fmt(mean(rows.map(function (r) { return r.al; })), 1) + "%<br>" +
        "- 健康评分：" + fmt(mean(rows.map(function (r) { return r.health; })), 1) +
        "；CEC：" + fmt(mean(rows.map(function (r) { return r.cec; })), 2) + " cmol/kg" +
        qaTable(rows, [
          { key: "date", label: "采样日期" }, { key: "depth", label: "深度 cm" },
          { key: "ph", label: "pH", digits: 2 }, { key: "method", label: "方法" },
          { key: "al", label: "铝饱和 %", digits: 1 }, { key: "health", label: "健康评分", digits: 1 }
        ], 30);
    }

    if (/改良|治理|建议|石灰|怎么调理|措施/.test(q)) {
      var target = scope.records.length ? scope.records : records;
      var meanPh = mean(target.map(function (r) { return r.ph; }));
      var meanAl = mean(target.map(function (r) { return r.al; }));
      var highAl = target.filter(function (r) { return r.al !== null && r.al > 23.5; }).length;
      var lowPh = target.filter(function (r) { return r.ph !== null && r.ph < 4.5; }).length;
      var riskIds = uniq(target.filter(function (r) {
        return (r.ph !== null && r.ph < 4.5) || (r.al !== null && r.al > 23.5);
      }).map(function (r) { return r.site; }));
      if (riskIds.length) qaLastAction = { type: "sites", sites: riskIds };
      return "<b>" + esc(scope.scopeLabel) + "酸化治理与改良建议</b>（记录 " + target.length + " 条）<br>" +
        "- 当前均值：pH " + fmt(meanPh, 2) + "，铝饱和度 " + fmt(meanAl, 1) + "%；pH < 4.5 记录 " + lowPh +
        " 条，铝饱和度 > 23.5% 记录 " + highAl + " 条。<br>" +
        "- 优先治理 pH < 4.5 或铝饱和度 > 23.5% 的表土样点。<br>" +
        "- 施用农用石灰或白云石粉，配合有机肥、生物炭或秸秆还田，提升交换性钙镁并降低交换性铝。<br>" +
        "- 酸性缺磷地块采用磷肥条施/穴施，选择耐铝作物品种并配套深松改土。<br>" +
        "- 治理后按 1–2 年周期复测表层 pH、交换性 Al 与铝饱和度。";
    }

    var numMatch = q.match(/(\d+(?:\.\d+)?)/);
    if (numMatch && qMetric && /高于|超过|大于|>|低于|小于|不足|</.test(q)) {
      var val = parseFloat(numMatch[1]);
      var isGt = /高于|超过|大于|>/.test(q);
      var info = metricInfo(qMetric);
      var hit = scope.records.filter(function (r) {
        var v = r[info.field];
        return v !== null && v !== undefined && (isGt ? v > val : v < val);
      });
      if (!hit.length) {
        return "当前筛选条件下没有找到 " + info.label + (isGt ? " > " : " < ") + val + info.unit + " 的记录。";
      }
      hit.sort(function (a, b) {
        return isGt ? (b[info.field] - a[info.field]) : (a[info.field] - b[info.field]);
      });
      qaLastAction = { type: "sites", sites: uniq(hit.map(function (r) { return r.site; })) };
      return "在<b>" + esc(scope.scopeLabel) + "</b>中，<b>" + info.label + (isGt ? " > " : " < ") +
        val + info.unit + "</b> 的记录有 <b>" + hit.length + "</b> 条，涉及 <b>" +
        uniq(hit.map(function (r) { return r.site; })).length + "</b> 个样点。" +
        qaTable(hit, [
          { key: "site", label: "样点" }, { key: "date", label: "采样日期" },
          { key: "region", label: "区域" }, { key: "landuse", label: "土地利用" },
          { key: "depth", label: "深度 cm" }, { key: "ph", label: "pH", digits: 2 },
          { key: "al", label: "铝饱和 %", digits: 1 }, { key: "health", label: "健康评分", digits: 1 }
        ], 30);
    }

    if (qMetric && /平均|均值|多少/.test(q) && (scope.regions.length || scope.landuse.length)) {
      var info2 = metricInfo(qMetric);
      var target2 = scope.records.length ? scope.records : records;
      var targetSiteIds = uniq(target2.map(function (r) { return r.site; }));
      if (scope.regions.length === 1) {
        qaLastAction = { type: "region", region: scope.regions[0], sites: targetSiteIds };
      } else {
        qaLastAction = { type: "sites", sites: targetSiteIds };
      }
      return "在<b>" + esc(scope.scopeLabel) + "</b>中，" + info2.label + "平均值为 <b>" +
        fmt(mean(target2.map(function (r) { return r[info2.field]; })), info2.digits) + info2.unit +
        "</b>（记录 " + target2.length + " 条，样点 " +
        uniq(target2.map(function (r) { return r.site; })).length + " 个）。";
    }

    if (/哪个区域|哪个土地利用|对比|排名|最高|最低|平均|均值|汇总/.test(q)) {
      var groupCol = scope.landuse.length ? "landuse" : "region";
      var metricKey = qMetric || "ph";
      var info3 = metricInfo(metricKey);
      var target3 = scope.records.length ? scope.records : records;
      var groups = {};
      target3.forEach(function (r) {
        var k = r[groupCol] || "未知";
        if (!groups[k]) groups[k] = { rows: [] };
        groups[k].rows.push(r);
      });
      var ranked = Object.keys(groups).map(function (k) {
        var g = groups[k];
        return {
          name: k,
          sites: uniq(g.rows.map(function (r) { return r.site; })).length,
          records: g.rows.length,
          ph: mean(g.rows.map(function (r) { return r.ph; })),
          al: mean(g.rows.map(function (r) { return r.al; })),
          health: mean(g.rows.map(function (r) { return r.health; })),
          value: mean(g.rows.map(function (r) { return r[info3.field]; }))
        };
      });
      if (!ranked.length) return "当前筛选条件下没有可统计的数据。";
      var ascending = /最低|最小/.test(q);
      ranked.sort(function (a, b) { return ascending ? (a.value - b.value) : (b.value - a.value); });
      var top = ranked[0];
      if (groupCol === "region") {
        qaLastAction = {
          type: "region",
          region: top.name,
          sites: uniq(groups[top.name].rows.map(function (r) { return r.site; }))
        };
      } else {
        qaLastAction = {
          type: "sites",
          sites: uniq(groups[top.name].rows.map(function (r) { return r.site; }))
        };
      }
      return "按 <b>" + (groupCol === "region" ? "区域" : "土地利用") + "</b> 统计，<b>" +
        info3.label + "</b>均值" + (ascending ? "最低" : "最高") + "的是 <b>" + esc(top.name) +
        "</b>（" + fmt(top.value, info3.digits) + info3.unit + "）。" +
        qaTable(ranked, [
          { key: "name", label: groupCol === "region" ? "区域" : "土地利用" },
          { key: "sites", label: "样点" }, { key: "records", label: "记录" },
          { key: "ph", label: "平均 pH", digits: 2 }, { key: "al", label: "平均铝饱和 %", digits: 1 },
          { key: "health", label: "平均健康评分", digits: 1 },
          { key: "value", label: info3.label + "均值", digits: info3.digits }
        ], 30);
    }

    if (/总体|总览|概况|现状|多少|风险|酸/.test(q)) {
      var target4 = scope.records.length ? scope.records : records;
      qaLastAction = { type: "reset" };
      var lowRatio = target4.length ? target4.filter(function (r) { return r.ph < 5.0; }).length / target4.length * 100 : 0;
      return "<b>" + esc(scope.scopeLabel) + "土壤健康总体概况</b><br>" +
        "- 记录数：" + target4.length + " 条，样点数：" +
        uniq(target4.map(function (r) { return r.site; })).length + " 个<br>" +
        "- 平均 pH：" + fmt(mean(target4.map(function (r) { return r.ph; })), 2) +
        "，pH < 5.0 的记录占比：" + fmt(lowRatio, 1) + "%<br>" +
        "- 平均铝饱和度：" + fmt(mean(target4.map(function (r) { return r.al; })), 1) +
        "%，铝饱和度 > 23.5% 的高风险记录：" +
        target4.filter(function (r) { return r.al !== null && r.al > 23.5; }).length + " 条<br>" +
        "- 平均健康评分：" + fmt(mean(target4.map(function (r) { return r.health; })), 1);
    }

    return "我可以回答以下类型的问题：<br>" +
      "- 数据库总体酸度情况怎么样<br>" +
      "- 五指山的平均 pH 是多少 / 哪个区域健康评分最高<br>" +
      "- pH 低于 4.5 的样点有哪些 / 铝饱和度超过 20% 的样点<br>" +
      "- S0059 的详细信息 / 哪些样点有多期采样时间<br>" +
      "- pH 低于 4.5 怎么改良";
  }

  function renderQaMessages() {
    var box = $("qaMessages");
    if (!box) return;
    box.innerHTML = qaHistory.map(function (m) {
      return '<div class="qa-msg ' + m.role + '">' + m.html + "</div>";
    }).join("");
    box.scrollTop = box.scrollHeight;
  }

  function qaAdd(role, html) {
    var msg = { role: role, html: html };
    qaHistory.push(msg);
    renderQaMessages();
    return msg;
  }

  function markdownLite(text) {
    var s = esc(String(text || ""));
    s = s.replace(/\*\*(.+?)\*\*/g, "<b>$1</b>");
    s = s.replace(/`([^`]+)`/g, "<code>$1</code>");
    s = s.replace(/^#{1,6}\s+(.+)$/gm, "<b>$1</b>");
    s = s.replace(/\n/g, "<br>");
    return s;
  }

  function localQaTables(html) {
    var box = document.createElement("div");
    box.innerHTML = html || "";
    var tables = box.querySelectorAll("table.qa-table");
    if (!tables.length) return "";
    return '<div class="qa-sub">本地统计表</div>' +
      Array.prototype.map.call(tables, function (t) { return t.outerHTML; }).join("");
  }

  function askQa(question) {
    var q = String(question || "").trim();
    if (!q) return;
    qaAdd("user", esc(q));
    qaLastAction = null;
    var localHtml = qaAnswer(q);
    applyQaAction(qaLastAction);
    if (!QA_API || !QA_API.enabled || !QA_API.url) {
      qaAdd("assistant", localHtml);
      return;
    }
    var pending = qaAdd("assistant", '<span class="qa-loading">正在调用大模型 API，请稍候…</span>');
    var controller = typeof AbortController !== "undefined" ? new AbortController() : null;
    var timer = setTimeout(function () {
      if (controller) controller.abort();
    }, 30000);
    fetch(QA_API.url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ question: q, token: QA_API.token }),
      signal: controller ? controller.signal : undefined
    })
      .then(function (resp) {
        return resp.json().then(function (data) {
          return { ok: resp.ok && data && data.ok, data: data || {} };
        });
      })
      .then(function (result) {
        clearTimeout(timer);
        if (result.ok && result.data.answer) {
          pending.html = '<span class="qa-badge">API</span>' +
            markdownLite(result.data.answer) + localQaTables(localHtml);
        } else {
          pending.html = localHtml +
            '<div class="panel-note">大模型 API 未返回有效回答，已回退本地规则。</div>';
        }
        renderQaMessages();
      })
      .catch(function () {
        clearTimeout(timer);
        pending.html = localHtml +
          '<div class="panel-note">大模型 API 调用失败，已回退本地规则。</div>';
        renderQaMessages();
      });
  }

  function applyQaAction(action) {
    if (!action) return;
    if (action.type === "site") {
      if (!siteById.has(action.site)) {
        resetScopeForQa();
      }
      if (!siteById.has(action.site)) return;
      state.site = action.site;
      state.qaHighlight = [action.site];
      renderAll();
      if (soilMap && soilMap.focusSite) soilMap.focusSite(action.site);
      return;
    }
    if (action.type === "sites") {
      var wanted = action.sites || [];
      var ids = (action.sites || []).filter(function (id) { return siteById.has(id); });
      if (ids.length < wanted.length) {
        resetScopeForQa();
        ids = wanted.filter(function (id) { return siteById.has(id); });
      }
      state.qaHighlight = ids;
      if (ids.length === 1) state.site = ids[0];
      else if (state.site && ids.indexOf(state.site) < 0) state.site = null;
      renderAll();
      if (ids.length === 1) {
        if (soilMap && soilMap.focusSite) soilMap.focusSite(ids[0]);
      } else if (ids.length > 1 && soilMap && soilMap.focusSites) {
        soilMap.focusSites(ids);
      }
      return;
    }
    if (action.type === "region") {
      var regionWanted = action.sites || [];
      var regionSites = sites.filter(function (s) { return s.region === action.region; })
        .map(function (s) { return s.site; });
      if (regionWanted.length && regionSites.length < regionWanted.length) {
        resetScopeForQa();
        regionSites = sites.filter(function (s) { return s.region === action.region; })
          .map(function (s) { return s.site; });
      }
      state.qaHighlight = regionSites;
      if (state.site && regionSites.indexOf(state.site) < 0) state.site = null;
      renderAll();
      if (soilMap && soilMap.focusRegion) soilMap.focusRegion(action.region);
      return;
    }
    if (action.type === "reset") {
      state.qaHighlight = [];
      renderAll();
      if (soilMap && soilMap.resetView) soilMap.resetView();
    }
  }

  function resetScopeForQa() {
    stopTimeline();
    state.filters = defaultFilters();
    state.timelineIndex = timelineYears.length ? timelineYears.length - 1 : 0;
    state.qaHighlight = [];
    applyFilters();
  }

  function setupQaPanel() {
    if (qaPanelReady || !$("qaForm")) return;
    qaPanelReady = true;
    if (!qaHistory.length) {
      qaHistory.push({
        role: "assistant",
        html: QA_API && QA_API.enabled
          ? "<b>智能问答已就绪</b><br>已接入大模型 API，并保留本地规则、统计表和地图联动。"
          : "<b>智能问答已就绪</b><br>可以查询总体概况、区域均值、阈值样点、样点详情、多期样点和改良建议。"
      });
    }
    if ($("qaModeNote")) {
      $("qaModeNote").textContent = QA_API && QA_API.enabled
        ? "已接入大模型 API：输入问题由服务端模型回答，API Key 不会暴露到浏览器；地图联动与本地统计表仍会同步触发。"
        : "本地实时统计问答，基于全库数据。未配置 LLM_API_KEY 时使用本地规则。";
    }
    $("qaQuick").innerHTML = qaQuickQuestions.map(function (q) {
      return '<button type="button" class="tool-btn" data-q="' + esc(q) + '">' + esc(q) + "</button>";
    }).join("");
    Array.prototype.forEach.call($("qaQuick").querySelectorAll("button"), function (btn) {
      btn.addEventListener("click", function () { askQa(btn.getAttribute("data-q")); });
    });
    $("qaForm").addEventListener("submit", function (ev) {
      ev.preventDefault();
      var input = $("qaInput");
      if (!input) return;
      askQa(input.value);
      input.value = "";
    });
    renderQaMessages();
  }

  function renderSiteDetailPanel() {
    var box = $("siteDetailContent");
    if (!box) return;
    var s = siteById.get(state.site);
    if (!s) {
      box.innerHTML = '<div class="empty" style="height:420px;">当前筛选条件下没有样点</div>';
      return;
    }
    var rows = s.rows.slice().sort(function (a, b) {
      return String(a.date || "").localeCompare(String(b.date || "")) ||
        ((a.depthTop || 0) - (b.depthTop || 0));
    });
    var first = rows[0] || {};
    var metrics = [
      ["pH", fmt(s.ph, 2), "", "ph"],
      ["铝饱和度", fmt(s.al, 1), "%", "al"],
      ["健康评分", fmt(s.health, 1), "分", "health"],
      ["CEC", fmt(s.cec, 2), "cmol/kg", "cec"],
      ["有机碳", fmt(s.soc, 1), "g/kg", "soc"],
      ["交换性 Al", fmt(s.exAl, 2), "cmol/kg", "exAl"]
    ];
    var photos = PHOTOS[s.site] || [];
    var siteOptions = sites.slice().sort(function (a, b) {
      return a.site.localeCompare(b.site);
    }).map(function (x) {
      return '<option value="' + esc(x.site) + '"' + (x.site === s.site ? " selected" : "") +
        ">" + esc(x.site) + " · " + esc(x.region) + "</option>";
    }).join("");
    var html = '<div class="detail-head"><div class="detail-title">' + esc(s.site) + "</div>" +
      '<div class="detail-sub">' + esc(s.region) + " · " + esc(first.landuse || "") +
      " · 母质：" + esc(first.parent || "-") + " · 采样 " + s.records + " 条 / " +
      s.dates.length + " 期 · 最新 " + esc(s.latest || "-") + "</div>" +
      '<select id="siteDetailSelect" class="site-select">' + siteOptions + "</select></div>" +
      '<div class="detail-metrics">' + metrics.map(function (it) {
        return '<div class="detail-metric">' + metricIcon(it[3]) + '<div class="dm-label">' + it[0] +
          '</div><div class="dm-value">' + it[1] +
          (it[2] ? "<small>" + it[2] + "</small>" : "") + "</div></div>";
      }).join("") + "</div>" +
      '<div class="detail-section-title">航拍影像</div>';
    if (photos.length) {
      html += '<div class="photo-grid">' + photos.map(function (uri, idx) {
        return '<div class="photo-card"><img src="' + uri + '" alt="航拍图" />' +
          '<div class="photo-name">' + esc(s.site) + " 航拍图 " + (idx + 1) + "</div></div>";
      }).join("") + "</div>";
    } else {
      html += '<div class="panel-note">该样点暂无已入库的航拍照片。</div>';
    }
    html += '<div class="detail-section-title">采样记录</div>' + qaTable(rows, [
      { key: "date", label: "采样日期" }, { key: "depth", label: "深度 cm" },
      { key: "method", label: "pH 方法" }, { key: "ph", label: "pH", digits: 2 },
      { key: "al", label: "铝饱和 %", digits: 1 }, { key: "cec", label: "CEC", digits: 2 },
      { key: "health", label: "健康评分", digits: 1 }
    ], 30);
    box.innerHTML = html;
    var siteSelect = $("siteDetailSelect");
    if (siteSelect) {
      siteSelect.addEventListener("change", function () { selectSite(siteSelect.value); });
    }
  }

  function renderMultiChart() {
    var chartEl = $("multiChart");
    var title = $("multiTitle");
    if (!chartEl) return;
    var s = siteById.get(state.site);
    if (!s) {
      if (chartMulti) chartMulti.clear();
      if (title) title.textContent = "多期图表 · 未选择样点";
      return;
    }
    if (!chartMulti) chartMulti = echarts.init(chartEl);
    var metricEl = $("multiMetric");
    var metric = metricEl ? metricEl.value : "ph";
    var info = metricInfo(metric);
    var byDate = new Map();
    s.rows.forEach(function (r) {
      if (!r.date) return;
      if (!byDate.has(r.date)) byDate.set(r.date, []);
      byDate.get(r.date).push(r);
    });
    var dates = Array.from(byDate.keys()).sort();
    var values = dates.map(function (d) {
      var v = mean(byDate.get(d).map(function (r) { return r[metric]; }));
      return v === null ? null : +v.toFixed(info.digits);
    });
    if (title) title.textContent = s.site + " 多期变化 · " + info.label;
    chartMulti.resize();
    if (!dates.length) {
      chartMulti.clear();
      chartMulti.setOption({
        title: { text: "暂无采样时间数据", left: "center", top: "middle", textStyle: { color: "#6f9cb1", fontSize: 12 } }
      });
      return;
    }
    var yAxis = {
      type: "value", name: info.label,
      nameTextStyle: { color: "#5f8ca3", fontSize: 9 },
      axisLabel: axisLabel, splitLine: splitLine, axisLine: { show: false }
    };
    if (metric === "ph") { yAxis.min = 3.8; yAxis.max = 7.2; }
    if (metric === "al") { yAxis.min = 0; yAxis.max = 60; }
    if (metric === "health") { yAxis.min = 0; yAxis.max = 100; }
    chartMulti.setOption({
      tooltip: Object.assign(tooltipBase(), { trigger: "axis" }),
      grid: { left: 54, right: 30, top: 40, bottom: 38 },
      xAxis: {
        type: "category", boundaryGap: false, data: dates,
        axisLabel: { color: "#7fa9bd", fontSize: 10, rotate: dates.length > 8 ? 25 : 0 },
        axisLine: axisLine, axisTick: { show: false }
      },
      yAxis: yAxis,
      series: [{
        name: info.label, type: "line", smooth: true, symbol: "circle", symbolSize: 6, data: values,
        lineStyle: { width: 2, color: "#22d3ee", shadowBlur: 10, shadowColor: "rgba(34,211,238,.6)" },
        itemStyle: { color: "#67e8f9" },
        areaStyle: { color: new echarts.graphic.LinearGradient(0, 0, 0, 1, [{ offset: 0, color: "rgba(34,211,238,.28)" }, { offset: 1, color: "rgba(34,211,238,0)" }]) }
      }]
    }, true);
  }

  function bringFloatToFront(el) {
    floatZ = Math.min(58, floatZ + 1);
    el.style.zIndex = String(floatZ);
  }

  var floatIds = {
    qa: "floatQa", siteDetail: "floatSite", filters: "floatFilters",
    multi: "floatMulti", opacity: "floatOpacity"
  };

  function openFloat(name) {
    var el = $(floatIds[name] || "");
    if (!el) return;
    el.classList.add("show");
    bringFloatToFront(el);
    if (name === "qa") {
      setupQaPanel();
      renderQaMessages();
      setTimeout(function () { if ($("qaInput")) $("qaInput").focus(); }, 50);
    }
    if (name === "siteDetail") renderSiteDetailPanel();
    if (name === "filters") syncFilterPanel();
    if (name === "multi") setTimeout(renderMultiChart, 60);
  }

  function closeFloat(name) {
    var el = $(floatIds[name] || "");
    if (el) el.classList.remove("show");
  }

  function makeDraggable(panelId) {
    var panel = $(panelId);
    if (!panel) return;
    var handle = panel.querySelector("[data-drag-handle]");
    if (!handle) return;
    panel.addEventListener("pointerdown", function () { bringFloatToFront(panel); });
    handle.addEventListener("pointerdown", function (ev) {
      if (ev.target.closest("button")) return;
      var stage = $("stage");
      if (!stage) return;
      var stageRect = stage.getBoundingClientRect();
      var scale = stageRect.width / 1920 || 1;
      var rect = panel.getBoundingClientRect();
      var startX = ev.clientX;
      var startY = ev.clientY;
      var startLeft = (rect.left - stageRect.left) / scale;
      var startTop = (rect.top - stageRect.top) / scale;
      bringFloatToFront(panel);
      try { handle.setPointerCapture(ev.pointerId); } catch (e) {}
      function move(e) {
        var left = startLeft + (e.clientX - startX) / scale;
        var top = startTop + (e.clientY - startY) / scale;
        left = Math.max(0, Math.min(1920 - panel.offsetWidth, left));
        top = Math.max(0, Math.min(1080 - panel.offsetHeight, top));
        panel.style.left = left + "px";
        panel.style.top = top + "px";
      }
      function up() {
        handle.removeEventListener("pointermove", move);
        handle.removeEventListener("pointerup", up);
        handle.removeEventListener("pointercancel", up);
        try { handle.releasePointerCapture(ev.pointerId); } catch (e) {}
      }
      handle.addEventListener("pointermove", move);
      handle.addEventListener("pointerup", up);
      handle.addEventListener("pointercancel", up);
      ev.preventDefault();
    });
  }

  function setupPanelEvents() {
    Array.prototype.forEach.call(document.querySelectorAll("[data-open-float]"), function (btn) {
      btn.addEventListener("click", function () { openFloat(btn.getAttribute("data-open-float")); });
    });
    Array.prototype.forEach.call(document.querySelectorAll("[data-close-float]"), function (btn) {
      btn.addEventListener("click", function () { closeFloat(btn.getAttribute("data-close-float")); });
    });
    makeDraggable("floatQa");
    makeDraggable("floatSite");
    makeDraggable("floatFilters");
    makeDraggable("floatMulti");
    makeDraggable("floatOpacity");
    document.addEventListener("keydown", function (ev) {
      if (ev.key !== "Escape") return;
      Object.keys(floatIds).forEach(function (name) { closeFloat(name); });
    });
    var metricSelect = $("multiMetric");
    if (metricSelect) metricSelect.addEventListener("change", function () { renderMultiChart(); });
  }

  var METRIC_ICONS = {
    ph: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 2.8c3.2 3.7 5.6 6.3 5.6 9.2a5.6 5.6 0 0 1-11.2 0c0-2.9 2.4-5.5 5.6-9.2Z"/><path d="M9.3 13.6a2.8 2.8 0 0 0 2.7 2.7"/></svg>',
    al: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 3.4 21 19H3L12 3.4Z"/><path d="M12 9v4.2"/><circle cx="12" cy="16.2" r=".8" fill="currentColor" stroke="none"/></svg>',
    health: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M20.8 4.6a5.4 5.4 0 0 0-7.6 0L12 5.8l-1.2-1.2a5.4 5.4 0 1 0-7.6 7.6L12 21l8.8-8.8a5.4 5.4 0 0 0 0-7.6Z"/><path d="M4.5 12h3l1.4-2.8 2.8 5.6 1.5-2.8h6.3"/></svg>',
    cec: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M13 2 4.5 13.5H11L10 22l8.5-11.5H12L13 2Z"/></svg>',
    soc: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M20 3.5C10.5 3.5 4.5 8.7 4.5 16.5c0 2.2.8 3.5 1.1 4 5.8 0 14.4-2.3 14.4-17Z"/><path d="M4.5 20.5c2.8-5.7 6.8-8.8 11.6-10.7"/></svg>',
    exAl: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="1.4"/><ellipse cx="12" cy="12" rx="9" ry="3.6"/><ellipse cx="12" cy="12" rx="9" ry="3.6" transform="rotate(60 12 12)"/><ellipse cx="12" cy="12" rx="9" ry="3.6" transform="rotate(120 12 12)"/></svg>'
  };

  function metricIcon(key) {
    var k = key || "";
    return '<span class="metric-icon mi-' + String(k).toLowerCase() + '">' + (METRIC_ICONS[k] || "") + "</span>";
  }

  var phClass = function (ph) {
    if (ph === null || ph === undefined || isNaN(Number(ph))) return { name: '未知', color: '#64748b' };
    if (ph < 4.5) return { name: 'pH<4.5', color: '#ef4444' };
    if (ph < 5.0) return { name: '4.5-5.0', color: '#f59e0b' };
    if (ph < 5.5) return { name: '5.0-5.5', color: '#eab308' };
    if (ph < 6.0) return { name: '5.5-6.0', color: '#22c55e' };
    return { name: 'pH>=6.0', color: '#14b8a6' };
  };

  var tooltipBase = function () {
    return {
      backgroundColor: 'rgba(2,16,26,.94)',
      borderColor: 'rgba(34,211,238,.55)',
      borderWidth: 1,
      textStyle: { color: '#d9f6ff', fontSize: 12 },
      extraCssText: 'box-shadow:0 0 18px rgba(34,211,238,.25);border-radius:6px;',
      confine: true
    };
  };
  var axisLabel = { color: '#7fa9bd', fontSize: 10 };
  var splitLine = { lineStyle: { color: 'rgba(56,189,248,.08)' } };
  var axisLine = { lineStyle: { color: 'rgba(56,189,248,.28)' } };

  if (!records.length) {
    $('map3d').innerHTML = '<div class="empty">暂无数据</div>';
    $('siteTitle').textContent = '暂无数据';
    return;
  }

  var chartRegion = echarts.init($('regionChart'));
  var chartDonut = echarts.init($('phDonut'));
  var chartTrend = echarts.init($('trendChart'));
  var chartProfile = echarts.init($('profileChart'));
  var chartRadar = echarts.init($('radarChart'));

  var soilMap = null;
  if (window.SoilMap3D) {
    soilMap = window.SoilMap3D.create({
      container: $('map3d'),
      labelsEl: $('mapLabels'),
      tipEl: $('mapTip'),
      geo: GEO,
      dem: DEM,
      terrainTexture: "__TERRAIN_TEX__",
      maskTexture: "__TERRAIN_MASK__",
      coastTexture: "__COAST_TEX__",
      onSelectSite: function (id) { selectSite(id); },
      onSelectRegion: function (reg) { setRegion(reg); }
    });
    if (soilMap && soilMap.setZoom) soilMap.setZoom(0.66);
  } else {
    $('map3d').innerHTML = '<div class="empty">三维地图组件未加载，请确认 assets/soil_map_three.bundle.js 存在</div>';
    $('mapControls').style.display = 'none';
  }

  var rotateSpeedEl = $('rotateSpeed');
  var rotateSpeedValEl = $('rotateSpeedVal');
  var rotateToggleEl = $('rotateToggle');
  var autoRotatePaused = false;
  function applyRotateSpeed() {
    if (!rotateSpeedEl) return;
    var value = parseFloat(rotateSpeedEl.value);
    if (!isFinite(value)) value = 52;
    if (soilMap && soilMap.setRotateSpeed) soilMap.setRotateSpeed(value / 50);
    if (rotateSpeedValEl) rotateSpeedValEl.textContent = Math.round(value) + '%';
  }
  if (rotateSpeedEl) {
    rotateSpeedEl.addEventListener('input', applyRotateSpeed);
    applyRotateSpeed();
  }
  if (rotateToggleEl) {
    rotateToggleEl.addEventListener('click', function () {
      autoRotatePaused = !autoRotatePaused;
      if (soilMap && soilMap.setAutoRotate) soilMap.setAutoRotate(!autoRotatePaused);
      rotateToggleEl.textContent = autoRotatePaused ? '继续' : '暂停';
      rotateToggleEl.classList.toggle('paused', autoRotatePaused);
    });
  }

  function renderKpis() {
    var fr = filteredRecords();
    var fs = filteredSites();
    $('kpiSites').textContent = fs.length;
    $('kpiRecords').textContent = fr.length;
    $('kpiPh').textContent = fmt(mean(fr.map(function (r) { return r.ph; })), 2);
    $('kpiAl').textContent = fmt(mean(fr.map(function (r) { return r.al; })), 1);
    $('kpiHealth').textContent = fmt(mean(fr.map(function (r) { return r.health; })), 1);
  }

  function renderRegionChart() {
    var vals = regions.map(function (reg) {
      return mean(sites.filter(function (s) { return s.region === reg; }).map(function (s) { return s.ph; }));
    });
    var data = regions.map(function (reg, i) {
      var active = state.region === reg;
      return {
        value: vals[i] === null ? 0 : +vals[i].toFixed(2),
        itemStyle: {
          borderRadius: [6, 6, 0, 0],
          color: new echarts.graphic.LinearGradient(0, 0, 0, 1, active
            ? [{ offset: 0, color: '#a5f3fc' }, { offset: 1, color: 'rgba(34,211,238,.28)' }]
            : [{ offset: 0, color: '#22d3ee' }, { offset: 1, color: 'rgba(14,116,144,.14)' }])
        },
        label: { color: active ? '#ffffff' : '#8fd8ea' }
      };
    });
    chartRegion.setOption({
      animationDuration: 500,
      grid: { left: 40, right: 14, top: 26, bottom: 24 },
      tooltip: Object.assign(tooltipBase(), {
        trigger: 'axis', axisPointer: { type: 'shadow' },
        valueFormatter: function (v) { return Number(v).toFixed(2); }
      }),
      xAxis: { type: 'category', data: regions, axisLabel: axisLabel, axisLine: axisLine, axisTick: { show: false } },
      yAxis: { type: 'value', min: 3.8, max: 7.2, interval: 0.6, axisLabel: axisLabel, splitLine: splitLine, axisLine: { show: false } },
      series: [{
        type: 'bar', barWidth: 24, data: data,
        label: {
          show: true, position: 'top', distance: 4, color: '#9fe8f5', fontSize: 11, fontWeight: 600,
          formatter: function (p) { return Number(p.value).toFixed(2); }
        },
        emphasis: { itemStyle: { shadowBlur: 14, shadowColor: 'rgba(34,211,238,.8)' } }
      }]
    }, true);
  }

  function renderDonut() {
    var fr = filteredRecords();
    var bins = [
      { name: 'pH < 4.5', test: function (r) { return r.ph < 4.5; }, color: '#ef4444' },
      { name: '4.5 - 5.0', test: function (r) { return r.ph >= 4.5 && r.ph < 5.0; }, color: '#f59e0b' },
      { name: '5.0 - 5.5', test: function (r) { return r.ph >= 5.0 && r.ph < 5.5; }, color: '#eab308' },
      { name: '5.5 - 6.0', test: function (r) { return r.ph >= 5.5 && r.ph < 6.0; }, color: '#22c55e' },
      { name: 'pH >= 6.0', test: function (r) { return r.ph >= 6.0; }, color: '#14b8a6' }
    ];
    var data = bins.map(function (b) {
      return { name: b.name, value: fr.filter(b.test).length, itemStyle: { color: b.color } };
    }).filter(function (d) { return d.value > 0; });
    chartDonut.setOption({
      tooltip: Object.assign(tooltipBase(), { trigger: 'item', formatter: '{b}<br/>{c} 条（{d}%）' }),
      legend: {
        orient: 'vertical', right: 2, top: 'middle', itemWidth: 8, itemHeight: 8, itemGap: 8,
        textStyle: { color: '#8fb9cd', fontSize: 10 },
        formatter: function (name) {
          var it = data.find(function (d) { return d.name === name; });
          return it ? name + '  ' + it.value : name;
        }
      },
      title: {
        text: String(fr.length), subtext: '采样记录', left: '36%', top: '36%',
        textAlign: 'center', textVerticalAlign: 'middle',
        textStyle: { color: '#eaffff', fontSize: 26, fontWeight: 700, fontFamily: 'Bahnschrift' },
        subtextStyle: { color: '#6f9cb1', fontSize: 11 }
      },
      series: [{
        type: 'pie', radius: ['52%', '74%'], center: ['36%', '52%'], avoidLabelOverlap: false,
        itemStyle: { borderColor: 'rgba(2,14,22,.9)', borderWidth: 3, borderRadius: 4 },
        label: { show: false }, labelLine: { show: false },
        emphasis: { scale: true, scaleSize: 5, itemStyle: { shadowBlur: 18, shadowColor: 'rgba(34,211,238,.7)' } },
        data: data
      }]
    }, true);
  }

  function renderTrend() {
    var fr = filteredRecords();
    var byYear = new Map();
    fr.forEach(function (r) {
      var y = (r.date || '').slice(0, 4);
      if (!y) return;
      if (!byYear.has(y)) byYear.set(y, []);
      byYear.get(y).push(r);
    });
    var years = Array.from(byYear.keys()).sort();
    var phY = years.map(function (y) { var v = mean(byYear.get(y).map(function (r) { return r.ph; })); return v === null ? null : +v.toFixed(2); });
    var alY = years.map(function (y) { var v = mean(byYear.get(y).map(function (r) { return r.al; })); return v === null ? null : +v.toFixed(1); });
    chartTrend.setOption({
      tooltip: Object.assign(tooltipBase(), { trigger: 'axis' }),
      legend: {
        data: ['平均 pH', '铝饱和度'], right: 6, top: 0, itemWidth: 14, itemHeight: 2,
        textStyle: { color: '#8fb9cd', fontSize: 10 }
      },
      grid: { left: 36, right: 40, top: 30, bottom: 24 },
      xAxis: { type: 'category', boundaryGap: false, data: years.map(function (y) { return y + '年'; }), axisLabel: axisLabel, axisLine: axisLine, axisTick: { show: false } },
      yAxis: [
        { type: 'value', name: 'pH', nameTextStyle: { color: '#5f8ca3', fontSize: 9 }, min: 3.8, max: 7.2, interval: 0.8, axisLabel: axisLabel, splitLine: splitLine, axisLine: { show: false } },
        { type: 'value', name: '铝饱和 %', nameTextStyle: { color: '#5f8ca3', fontSize: 9 }, min: 0, max: 60, axisLabel: axisLabel, splitLine: { show: false }, axisLine: { show: false } }
      ],
      series: [
        {
          name: '平均 pH', type: 'line', smooth: true, symbol: 'circle', symbolSize: 6, data: phY,
          lineStyle: { width: 2, color: '#22d3ee', shadowBlur: 10, shadowColor: 'rgba(34,211,238,.6)' },
          itemStyle: { color: '#67e8f9' },
          areaStyle: { color: new echarts.graphic.LinearGradient(0, 0, 0, 1, [{ offset: 0, color: 'rgba(34,211,238,.28)' }, { offset: 1, color: 'rgba(34,211,238,0)' }]) }
        },
        {
          name: '铝饱和度', type: 'line', yAxisIndex: 1, smooth: true, symbol: 'none', data: alY,
          lineStyle: { width: 1.5, type: 'dashed', color: '#f59e0b' }, itemStyle: { color: '#f59e0b' }
        }
      ]
    }, true);
  }

  function renderMap() {
    if (!soilMap) return;
    soilMap.update({
      sites: sites,
      visibleSites: filteredSites(),
      selectedSite: state.site,
      selectedRegion: state.region,
      photos: PHOTOS,
      highlightSites: state.qaHighlight
    });
  }

  function renderSite() {
    var s = siteById.get(state.site);
    if (!s) {
      $('siteTag').textContent = 'SITE';
      $('siteTitle').textContent = '请选择样点';
      $('siteSub').textContent = '点击地图上的样点查看详情';
      $('siteMetrics').innerHTML = '';
      return;
    }
    $('siteTag').textContent = s.region;
    $('siteTitle').textContent = s.site;
    $('siteSub').textContent = s.records + ' 条记录 · ' + s.dates.length + ' 个采样期次 · 最新 ' + (s.latest || '-');
    var items = [
      ['pH', fmt(s.ph, 2), '', 'ph'],
      ['铝饱和度', fmt(s.al, 1), '%', 'al'],
      ['健康评分', fmt(s.health, 1), '分', 'health'],
      ['CEC', fmt(s.cec, 2), 'cmol/kg', 'cec'],
      ['有机碳', fmt(s.soc, 1), 'g/kg', 'soc'],
      ['交换性 Al', fmt(s.exAl, 2), 'cmol/kg', 'exAl']
    ];
    $('siteMetrics').innerHTML = items.map(function (it) {
      return '<div class="sm">' + metricIcon(it[3]) + '<div class="sm-label">' + it[0] + '</div><div class="sm-value">' + it[1] +
        (it[2] ? '<small>' + it[2] + '</small>' : '') + '</div></div>';
    }).join('');
  }

  function renderProfile() {
    var s = siteById.get(state.site);
    if (!s) { chartProfile.clear(); return; }
    var groups = new Map();
    s.rows.forEach(function (r) {
      var key = r.depth || (r.depthTop !== null && r.depthTop !== undefined ? r.depthTop + 'cm' : '-');
      if (!groups.has(key)) groups.set(key, { key: key, top: r.depthTop === null || r.depthTop === undefined ? 999 : r.depthTop, ph: [], al: [] });
      var g = groups.get(key);
      g.ph.push(r.ph);
      g.al.push(r.al);
    });
    var list = Array.from(groups.values()).sort(function (a, b) { return a.top - b.top; });
    var labels = list.map(function (g) { return g.key; });
    var ph = list.map(function (g) { var v = mean(g.ph); return v === null ? null : +v.toFixed(2); });
    var al = list.map(function (g) { var v = mean(g.al); return v === null ? null : +v.toFixed(1); });
    chartProfile.setOption({
      tooltip: Object.assign(tooltipBase(), { trigger: 'axis' }),
      legend: {
        data: ['pH', '铝饱和度'], right: 6, top: 0, itemWidth: 14, itemHeight: 2,
        textStyle: { color: '#8fb9cd', fontSize: 10 }
      },
      grid: { left: 34, right: 38, top: 30, bottom: 24 },
      xAxis: {
        type: 'category', data: labels,
        axisLabel: { color: '#7fa9bd', fontSize: 9, formatter: function (v) { return v; } },
        axisLine: axisLine, axisTick: { show: false }
      },
      yAxis: [
        { type: 'value', name: 'pH', nameTextStyle: { color: '#5f8ca3', fontSize: 9 }, min: 3.8, max: 7.2, interval: 0.8, axisLabel: axisLabel, splitLine: splitLine, axisLine: { show: false } },
        { type: 'value', name: '铝饱和 %', nameTextStyle: { color: '#5f8ca3', fontSize: 9 }, min: 0, max: 60, axisLabel: axisLabel, splitLine: { show: false }, axisLine: { show: false } }
      ],
      series: [
        {
          name: 'pH', type: 'line', smooth: true, symbol: 'circle', symbolSize: 5, data: ph,
          lineStyle: { width: 2, color: '#22d3ee' }, itemStyle: { color: '#67e8f9' },
          areaStyle: { color: new echarts.graphic.LinearGradient(0, 0, 0, 1, [{ offset: 0, color: 'rgba(34,211,238,.25)' }, { offset: 1, color: 'rgba(34,211,238,0)' }]) }
        },
        {
          name: '铝饱和度', type: 'bar', yAxisIndex: 1, barWidth: 12, data: al,
          itemStyle: { color: 'rgba(245,158,11,.55)', borderRadius: [4, 4, 0, 0] }
        }
      ]
    }, true);
  }

  function renderRadar() {
    var s = siteById.get(state.site);
    chartRadar.clear();
    if (!s) return;
    var scope = state.region ? sites.filter(function (x) { return x.region === state.region; }) : sites;
    var avg = function (key) { return mean(scope.map(function (x) { return x[key]; })); };
    var scale = function (v, min, max) {
      if (v === null || v === undefined || isNaN(Number(v))) return 0;
      return Math.max(0, Math.min(100, (v - min) / (max - min) * 100));
    };
    var rev = function (v, min, max) {
      if (v === null || v === undefined || isNaN(Number(v))) return 0;
      return 100 - scale(v, min, max);
    };
    var siteVals = [
      scale(s.ph, 3.8, 7.2), rev(s.al, 0, 60), scale(s.health, 0, 100), scale(s.cec, 0, 30), scale(s.soc, 0, 40)
    ].map(function (v) { return +v.toFixed(1); });
    var areaVals = [
      scale(avg('ph'), 3.8, 7.2), rev(avg('al'), 0, 60), scale(avg('health'), 0, 100), scale(avg('cec'), 0, 30), scale(avg('soc'), 0, 40)
    ].map(function (v) { return +v.toFixed(1); });
    var areaName = state.region ? state.region + '均值' : '全区均值';
    chartRadar.setOption({
      tooltip: Object.assign(tooltipBase(), { trigger: 'item' }),
      legend: {
        data: ['当前样点', areaName], right: 6, top: 0, itemWidth: 12, itemHeight: 2,
        textStyle: { color: '#8fb9cd', fontSize: 10 }
      },
      radar: {
        center: ['50%', '56%'], radius: '62%',
        indicator: [
          { name: 'pH', max: 100 }, { name: '铝饱和度', max: 100 }, { name: '健康评分', max: 100 },
          { name: 'CEC', max: 100 }, { name: '有机碳', max: 100 }
        ],
        axisName: { color: '#7fa9bd', fontSize: 9 },
        splitNumber: 4,
        splitArea: { areaStyle: { color: ['rgba(8,47,64,.25)', 'rgba(6,30,44,.35)'] } },
        splitLine: { lineStyle: { color: 'rgba(56,189,248,.18)' } },
        axisLine: { lineStyle: { color: 'rgba(56,189,248,.22)' } }
      },
      series: [{
        type: 'radar', symbol: 'circle', symbolSize: 4,
        data: [
          { value: siteVals, name: '当前样点', lineStyle: { color: '#67e8f9', width: 2 }, itemStyle: { color: '#67e8f9' }, areaStyle: { color: 'rgba(34,211,238,.22)' } },
          { value: areaVals, name: areaName, lineStyle: { color: '#f59e0b', width: 1.5, type: 'dashed' }, itemStyle: { color: '#f59e0b' }, areaStyle: { color: 'rgba(245,158,11,.08)' } }
        ]
      }]
    }, true);
  }

  function renderTabs() {
    var selected = state.filters.regions;
    var html = ['<button data-reg="" class="' + (selected.length === 0 ? 'active' : '') + '">全部</button>'];
    regions.forEach(function (r) {
      var active = selected.length === 1 && selected[0] === r;
      html.push('<button data-reg="' + r + '" class="' + (active ? 'active' : '') + '">' + r + '</button>');
    });
    $('regionTabs').innerHTML = html.join('');
    Array.prototype.forEach.call($('regionTabs').querySelectorAll('button'), function (btn) {
      btn.onclick = function () { setRegion(btn.getAttribute('data-reg') || null); };
    });
  }

  function setRegion(reg) {
    state.qaHighlight = [];
    state.region = reg || null;
    state.filters.regions = reg ? [reg] : [];
    applyFilters();
    if (soilMap) {
      if (reg && soilMap.focusRegion) soilMap.focusRegion(reg);
      else if (!reg && soilMap.resetView) soilMap.resetView();
    }
  }

  function selectSite(id) {
    if (!siteById.has(id)) return;
    state.qaHighlight = [];
    state.site = id;
    renderAll();
    if (soilMap && soilMap.focusSite) soilMap.focusSite(id);
  }

  function renderAll() {
    renderKpis();
    renderRegionChart();
    renderDonut();
    renderTrend();
    renderMap();
    renderSite();
    renderProfile();
    renderRadar();
    renderTabs();
    var floatFilters = $("floatFilters");
    if (floatFilters && floatFilters.classList.contains("show")) syncFilterPanel();
    var floatMulti = $("floatMulti");
    if (floatMulti && floatMulti.classList.contains("show")) setTimeout(renderMultiChart, 30);
    var floatSite = $("floatSite");
    if (floatSite && floatSite.classList.contains("show")) renderSiteDetailPanel();
  }

  chartRegion.on('click', function (p) { setRegion(p.name); });

  function tick() {
    var now = new Date();
    var pad = function (n) { return String(n).padStart(2, '0'); };
    var weeks = ['周日', '周一', '周二', '周三', '周四', '周五', '周六'];
    $('clock').textContent = pad(now.getHours()) + ':' + pad(now.getMinutes()) + ':' + pad(now.getSeconds());
    $('topDate').textContent = (now.getMonth() + 1) + '月' + now.getDate() + '日 ' + weeks[now.getDay()];
  }
  tick();
  setInterval(tick, 1000);

  function fit() {
    var s = Math.min(window.innerWidth / 1920, window.innerHeight / 1080);
    $('stage').style.transform = 'translate(-50%, -50%) scale(' + s + ')';
  }
  window.addEventListener('resize', fit);
  fit();

  buildFilterPanel();
  buildTimelineUI();
  setupOpacitySettings();
  setupPanelEvents();
  setupQaPanel();
  renderAll();

  if (document.body.classList.contains("is-preparing")) {
    requestAnimationFrame(function () {
      requestAnimationFrame(function () {
        document.body.classList.remove("is-preparing");
        document.body.classList.add("is-entering");
        setTimeout(function () {
          document.body.classList.remove("is-entering");
        }, 1900);
      });
    });
  }

})();
</script>
</body>
</html>
"""


_DASHBOARD_STREAMLIT_CSS = """
<style>
[data-testid="stSidebar"], [data-testid="stHeader"] { display: none !important; }
.stApp { overflow: hidden !important; }
.main .block-container,
[data-testid="stMainBlockContainer"],
[data-testid="stAppViewBlockContainer"] {
    padding: 0 !important; margin: 0 !important; max-width: 100% !important;
}
.stApp iframe {
    position: fixed !important; top: 0 !important; left: 0 !important;
    z-index: 1 !important;
    width: 100vw !important; height: 100vh !important;
    display: block !important; border: 0 !important;
}
.stApp div:has(> iframe) {
    height: 100vh !important; width: 100vw !important;
    max-width: 100vw !important; padding: 0 !important; overflow: hidden !important;
}
.st-key-dash_nav {
    position: fixed !important; top: 12px !important; right: 18px !important;
    width: auto !important; max-width: none !important;
    z-index: 999999 !important;
    gap: 6px !important;
}
.st-key-dash_nav button {
    background: rgba(3, 22, 32, .88) !important;
    color: #a5f3fc !important;
    border: 1px solid rgba(34, 211, 238, .4) !important;
    border-radius: 8px !important;
    padding: 5px 12px !important;
    font-size: 12px !important;
    min-height: 0 !important;
    box-shadow: 0 0 14px rgba(34, 211, 238, .18) !important;
}
.st-key-dash_nav_dashboard button {
    background: linear-gradient(180deg, rgba(34, 211, 238, .28), rgba(14, 116, 144, .35)) !important;
    color: #ffffff !important;
    border-color: #67e8f9 !important;
    box-shadow: 0 0 16px rgba(34, 211, 238, .45), inset 0 0 12px rgba(34, 211, 238, .2) !important;
}
.st-key-dash_logout {
    position: fixed !important; top: 12px !important; left: 18px !important;
    width: auto !important; max-width: none !important;
    z-index: 999999 !important;
    gap: 6px !important;
}
.st-key-dash_logout button {
    background: rgba(3, 22, 32, .88) !important;
    color: #fecaca !important;
    border: 1px solid rgba(248, 113, 113, .45) !important;
    border-radius: 8px !important;
    padding: 5px 12px !important;
    font-size: 12px !important;
    min-height: 0 !important;
    box-shadow: 0 0 14px rgba(248, 113, 113, .12) !important;
}
.st-key-dash_logout button:hover {
    color: #ffffff !important;
    border-color: #fca5a5 !important;
    box-shadow: 0 0 16px rgba(248, 113, 113, .25) !important;
}
</style>
"""


def render_dashboard_page(df: pd.DataFrame, username: str = "guest", motto: str = "") -> None:
    enter_transition = bool(st.session_state.pop("dashboard_enter_transition", False))
    payload = build_dashboard_payload(df, username, motto)
    payload["enterTransition"] = enter_transition
    photos: dict[str, list[str]] = {}
    try:
        if df is not None and not df.empty:
            for sid in sorted({str(x) for x in df["site_id"].dropna().unique()}):
                uris: list[str] = []
                for photo_path in find_site_photos(sid, PHOTO_DIR)[:4]:
                    try:
                        uris.append(
                            encode_photo_data_uri(
                                str(photo_path),
                                photo_path.stat().st_mtime,
                                max_w=560,
                                max_h=420,
                            )
                        )
                    except Exception:
                        pass
                if uris:
                    photos[sid] = uris
    except Exception:
        photos = {}
    payload["photos"] = photos
    try:
        qa_port, qa_token = ensure_qa_api_server()
        cfg = get_llm_config_plain()
        api_key = str(cfg.get("api_key", "")).strip()
        payload["qaApi"] = {
            "enabled": bool(api_key) and api_key != "your_api_key_here",
            "url": f"http://127.0.0.1:{qa_port}/api/qa",
            "token": qa_token,
        }
    except Exception:
        payload["qaApi"] = {"enabled": False, "url": "", "token": ""}
    try:
        geo = load_hainan_geojson()
    except Exception:
        geo = build_fallback_hainan_geojson()
    dem_json = "null"
    terrain_uri = ""
    mask_uri = ""
    coast_uri = ""
    try:
        if _DASH_DEM_PATH.exists():
            dem_json = json.dumps(
                json.loads(_DASH_DEM_PATH.read_text(encoding="utf-8")),
                ensure_ascii=False,
                separators=(",", ":"),
            )
        if _DASH_TERRAIN_PATH.exists():
            terrain_uri = "data:image/jpeg;base64," + base64.b64encode(
                _DASH_TERRAIN_PATH.read_bytes()
            ).decode("ascii")
        if _DASH_MASK_PATH.exists():
            mask_uri = "data:image/png;base64," + base64.b64encode(
                _DASH_MASK_PATH.read_bytes()
            ).decode("ascii")
        if _DASH_COAST_PATH.exists():
            coast_uri = "data:image/png;base64," + base64.b64encode(
                _DASH_COAST_PATH.read_bytes()
            ).decode("ascii")
    except Exception:
        dem_json = "null"
        terrain_uri = ""
        mask_uri = ""
        coast_uri = ""
    html_doc = (
        _DASHBOARD_TEMPLATE.replace("__SCRIPT_TAGS__", _dashboard_script_tags())
        .replace("__ENTER_CLASS__", "is-preparing" if enter_transition else "")
        .replace("__GEO_JSON__", json.dumps(geo, ensure_ascii=False))
        .replace("__DATA_JSON__", json.dumps(payload, ensure_ascii=False))
        .replace("__DEM_JSON__", dem_json)
        .replace("__TERRAIN_TEX__", terrain_uri)
        .replace("__TERRAIN_MASK__", mask_uri)
        .replace("__COAST_TEX__", coast_uri)
    )
    st.markdown(_DASHBOARD_STREAMLIT_CSS, unsafe_allow_html=True)
    with st.container(key="dash_logout", horizontal=True, gap="small", wrap=False):
        if st.button("退出登录", key="dash_logout_btn", width="content"):
            st.session_state["current_user"] = None
            st.session_state["is_admin"] = False
            st.session_state["selected_site"] = None
            st.session_state["selected_sampling_date"] = None
            st.session_state.pop("dashboard_enter_transition", None)
            st.rerun()
    with st.container(key="dash_nav", horizontal=True, gap="small", wrap=False):
        st.button("总览大屏", key="dash_nav_dashboard", type="primary", width="content")
        if st.button("工作台", key="dash_nav_workbench", width="content"):
            st.session_state["view_mode"] = "workbench"
            st.rerun()
        if st.button("数据管理", key="dash_nav_data", width="content"):
            st.session_state["view_mode"] = "workbench"
            st.session_state["scroll_to"] = "data_management"
            st.rerun()
    components.html(html_doc, height=1080, scrolling=False)


# ---------- 本地智能问答引擎 ----------
METRIC_LABELS = {
    "ph": ("pH", ""),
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
    return call_llm_answer_with_config(question, data_summary, get_llm_config())


def call_llm_answer_with_config(question: str, data_summary: str, cfg: dict[str, str]) -> Optional[str]:
    api_key = cfg.get("api_key", "").strip()
    if not api_key or api_key == "your_api_key_here":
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


@st.cache_resource
def ensure_qa_api_server() -> tuple[int, str]:
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    token = secrets.token_urlsafe(24)
    data_path = DATA_PATH if DATA_PATH.is_absolute() else Path(__file__).resolve().parent / DATA_PATH

    class QaApiHandler(BaseHTTPRequestHandler):
        expected_token = token

        def log_message(self, fmt, *args):
            return

        def _cors_headers(self):
            origin = self.headers.get("Origin")
            self.send_header("Access-Control-Allow-Origin", origin if origin else "*")
            self.send_header("Vary", "Origin")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.send_header("Access-Control-Allow-Methods", "POST, OPTIONS")
            self.send_header("Content-Type", "application/json; charset=utf-8")

        def _json(self, status: int, payload: dict[str, Any]) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self._cors_headers()
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_OPTIONS(self):
            self.send_response(204)
            self._cors_headers()
            self.end_headers()

        def do_POST(self):
            if self.path != "/api/qa":
                self._json(404, {"ok": False, "error": "not found"})
                return
            try:
                length = int(self.headers.get("Content-Length") or 0)
                if length <= 0 or length > 100_000:
                    self._json(413, {"ok": False, "error": "invalid request size"})
                    return
                payload = json.loads(self.rfile.read(length).decode("utf-8"))
                if not hmac.compare_digest(str(payload.get("token", "")), self.expected_token):
                    self._json(403, {"ok": False, "error": "forbidden"})
                    return
                question = str(payload.get("question", "")).strip()[:2000]
                if not question:
                    self._json(400, {"ok": False, "error": "question required"})
                    return
                cfg = get_llm_config_plain()
                api_key = str(cfg.get("api_key", "")).strip()
                if not api_key or api_key == "your_api_key_here":
                    self._json(503, {"ok": False, "error": "LLM_API_KEY not configured"})
                    return
                df = pd.read_parquet(data_path)
                summary = build_data_summary_for_llm(df, question)
                answer = call_llm_answer_with_config(question, summary, cfg)
                if not answer:
                    self._json(502, {"ok": False, "error": "LLM API call failed"})
                    return
                self._json(200, {"ok": True, "answer": answer})
            except Exception as exc:
                self._json(500, {"ok": False, "error": str(exc)[:400]})

    server = ThreadingHTTPServer(("127.0.0.1", 0), QaApiHandler)
    server.daemon_threads = True
    port = int(server.server_address[1])
    thread = threading.Thread(
        target=server.serve_forever,
        kwargs={"poll_interval": 0.2},
        daemon=True,
    )
    thread.start()
    return port, token


def local_smart_qa(question: str, df: pd.DataFrame) -> tuple[str, Optional[pd.DataFrame]]:
    q = str(question).strip()
    q_low = q.lower()
    if not q:
        return "请输入您想查询的土壤问题，例如“五指山平均pH是多少”。", None

    sub, filter_notes = extract_filters_from_question(q, df)

    if any(k in q for k in ("多期", "不同采样时间", "时间变化", "趋势", "变化趋势", "多时间")):
        if "sampling_date" not in df.columns:
            return "当前数据缺少采样时间字段。", None
        multi_sites = (
            df.groupby("site_id")["sampling_date"]
            .nunique()
            .reset_index(name="date_cnt")
        )
        multi_sites = multi_sites[multi_sites["date_cnt"] > 1]
        if multi_sites.empty:
            return "当前数据库中每个样点只有 1 个采样时间，尚未形成多期时间序列。", None
        summary_rows = []
        for sid in multi_sites["site_id"].head(30):
            sdf = df[df["site_id"] == sid].sort_values("sampling_date")
            first_s = sdf.iloc[0]
            last_s = sdf.iloc[-1]
            summary_rows.append({
                "site_id": sid,
                "sampling_dates": sdf["sampling_date"].nunique(),
                "first_date": first_s["sampling_date"],
                "last_date": last_s["sampling_date"],
                "ph_first": round(float(first_s["ph"]), 2),
                "ph_last": round(float(last_s["ph"]), 2),
                "delta_ph": round(float(last_s["ph"]) - float(first_s["ph"]), 2),
                "al_sat_first": round(float(first_s["al_sat"]), 1),
                "al_sat_last": round(float(last_s["al_sat"]), 1),
                "delta_al_sat": round(float(last_s["al_sat"]) - float(first_s["al_sat"]), 1),
            })
        summary_df = pd.DataFrame(summary_rows)
        text = (
            f"当前库中共有 **{len(multi_sites)}** 个样点包含多期采样时间，"
            f"最多采样期数为 **{int(multi_sites['date_cnt'].max())}** 期。下面列出部分样点的首末期 pH 与铝饱和度变化："
        )
        return text, summary_df

    m_site = re.search(r"[sS](\d{3,5})", q)
    if m_site:
        sid = f"S{int(m_site.group(1)):04d}"
        site_df = df[df["site_id"].astype(str).str.upper() == sid].sort_values(["sampling_date", "depth_top_cm"])
        if site_df.empty:
            return f"数据库中没有找到样点 `{sid}`。", None

        dates = sorted(site_df["sampling_date"].astype(str).unique().tolist()) if "sampling_date" in site_df.columns else []
        first = site_df.iloc[0]
        lines = [
            f"**样点 {sid}**（{first['region']} · {first['landuse']} · 母质：{first['parent_material']}）",
            f"- 采样期数：{len(dates)} 期（{', '.join(dates) if dates else '未知'}）",
            f"- 记录数：{len(site_df)} 条，深度范围：{site_df['depth_top_cm'].min():.0f}–{site_df['depth_bottom_cm'].max():.0f} cm",
            f"- 最早一期表层 pH：{float(first['ph']):.2f}（{first['ph_method']}）",
            f"- 表层交换性 Al：{float(first['ex_al']):.2f} cmol/kg，铝饱和度：{float(first['al_sat']):.1f}%",
            f"- CEC：{float(first['cec']):.2f} cmol/kg，健康评分：{float(first['health_score']):.1f}",
        ]
        show_cols = [
            "site_id", "sampling_date", "layer_no", "depth_top_cm", "depth_bottom_cm",
            "ph", "ph_method", "ex_al", "cec", "al_sat", "health_score"
        ]
        show_cols = [c for c in show_cols if c in site_df.columns]
        return "\n".join(lines), site_df[show_cols]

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
            "- **调酸措施**：施用农用石灰或白云石粉，结合有机肥/生物炭/秸秆还田，提升交换性钙镁并降低交换性铝。",
            "- **农艺配套**：酸性缺磷地块采用磷肥条施/穴施或与有机物料配施；选择耐铝作物品种并配套深松改土。",
            "- **动态监测**：治理后按 1–2 年周期复测表层 pH、交换性 Al 与铝饱和度，持续追踪变化。",
        ]
        return "\n".join(suggestions), None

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
        show_cols = [
            "site_id", "sampling_date", "region", "landuse", "depth_top_cm",
            "ph", "ph_method", "al_sat", "health_score"
        ]
        show_cols = [c for c in show_cols if c in hit.columns]
        return text, hit[show_cols].sort_values(metric_col, ascending=not is_gt).head(50)

    if any(k in q for k in ("哪个区域", "对比", "排名", "最高", "最低", "平均", "均值", "汇总")):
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
        "- `S0059的详细信息` / `哪些样点有多期采样时间`\n"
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
    multi_date_sites = (
        int(
            target.groupby("site_id")["sampling_date"]
            .nunique()
            .gt(1)
            .sum()
        )
        if "sampling_date" in target.columns
        else 0
    )
    return json.dumps(
        {
            "filtered_records": len(target),
            "unique_sites": int(target["site_id"].nunique()),
            "multi_sampling_sites": multi_date_sites,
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


def build_hover_html(row: pd.Series, period_idx: int = 1, period_total: int = 1) -> str:
    site_id = str(row["site_id"])
    sampling_date = str(row.get("sampling_date", "未知"))
    region = html.escape(str(row.get("region", "")))
    landuse = html.escape(str(row.get("landuse", "")))
    ph = float(row["ph"]) if pd.notna(row.get("ph")) else np.nan
    ph_method = html.escape(str(row.get("ph_method", "")))
    al_sat = float(row["al_sat"]) if pd.notna(row.get("al_sat")) else np.nan
    health = float(row["health_score"]) if pd.notna(row.get("health_score")) else np.nan

    photos = find_site_photos(site_id, PHOTO_DIR, sampling_date=sampling_date)
    photo_html = ""
    if photos:
        for p in photos[:2]:
            uri = encode_photo_data_uri(str(p), p.stat().st_mtime)
            photo_html += (
                f'<img src="{uri}" '
                f'style="width:100%; max-height:140px; object-fit:cover; '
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

    period_badge = (
        f'<div style="font-size:11px; color:#0ea5e9; margin-bottom:3px;">'
        f'第 {period_idx}/{period_total} 期采样</div>'
        if period_total > 1
        else ""
    )

    return f"""
    <div style="width:230px; font-family:Microsoft YaHei, sans-serif; line-height:1.45;">
      <div style="font-size:14px; font-weight:700; margin-bottom:2px;">样点 {html.escape(site_id)}</div>
      {period_badge}
      <div style="font-size:12px; color:#0ea5e9; margin-bottom:4px;">📅 {html.escape(sampling_date)}</div>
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
    if "sampling_date" not in master_df.columns:
        master_df["sampling_date"] = ""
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

            sampling_date = str(rec.get("sampling_date", "") or date.today().isoformat())
            rec["sampling_date"] = sampling_date

            ph_val = float(rec["ph"])
            al_sat_val = float(rec["al_sat"]) if pd.notna(rec.get("al_sat")) else 0.0
            if "health_score" not in rec or pd.isna(rec.get("health_score")):
                rec["health_score"] = compute_health_score(ph_val, al_sat_val)

            site_id = str(rec["site_id"])
            depth_top = float(rec["depth_top_cm"])

            existing_mask = (
                (master_df["site_id"].astype(str) == site_id)
                & (master_df["sampling_date"].astype(str) == sampling_date)
                & (master_df["depth_top_cm"].astype(float) == depth_top)
            )

            if existing_mask.any():
                for col in master_cols:
                    if col in rec and pd.notna(rec[col]):
                        master_df.loc[existing_mask, col] = rec[col]
                action = "更新"
            else:
                same_site_date = master_df[
                    (master_df["site_id"].astype(str) == site_id)
                    & (master_df["sampling_date"].astype(str) == sampling_date)
                ]
                next_layer = (
                    int(same_site_date["layer_no"].max()) + 1
                    if len(same_site_date) > 0 and pd.notna(same_site_date["layer_no"].max())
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
                "提交人": rec.get("submitted_by", ""),
                "site_id": site_id,
                "sampling_date": sampling_date,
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
                    "提交人": str(prow.get("submitted_by", "")),
                    "site_id": site_id,
                    "sampling_date": str(prow.get("sampling_date", "")),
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

ensure_users_file()
logo_path = get_logo_path()
df = load_data()
if "sampling_date" not in df.columns:
    df["sampling_date"] = ""

st.session_state.setdefault("selected_site", None)
st.session_state.setdefault("selected_sampling_date", None)
st.session_state.setdefault("is_admin", False)
st.session_state.setdefault("upload_nonce", 0)
st.session_state.setdefault("qa_messages", [])
st.session_state.setdefault("current_user", None)

# ---------- 动态主题 CSS ----------
bg_rgba = hex_to_rgba(st.session_state["bg_color"], st.session_state["bg_alpha"])
sidebar_rgba = hex_to_rgba(st.session_state["sidebar_color"], st.session_state["sidebar_alpha"])
card_rgba = hex_to_rgba(st.session_state["card_color"], st.session_state["card_alpha"])
canvas_top = st.session_state["canvas_top"]
canvas_bottom = st.session_state["canvas_bottom"]
blur_px = int(st.session_state["glass_blur"])
text_mode_val = st.session_state["text_mode"]

page_rgb = blend_rgb(
    st.session_state["bg_color"],
    float(st.session_state["bg_alpha"]),
    "#ffffff",
    0.0,
    canvas_top,
    canvas_bottom,
)
sidebar_rgb = blend_rgb(
    st.session_state["sidebar_color"],
    float(st.session_state["sidebar_alpha"]),
    st.session_state["bg_color"],
    float(st.session_state["bg_alpha"]),
    canvas_top,
    canvas_bottom,
)
card_rgb = blend_rgb(
    st.session_state["card_color"],
    float(st.session_state["card_alpha"]),
    st.session_state["bg_color"],
    float(st.session_state["bg_alpha"]),
    canvas_top,
    canvas_bottom,
)

page_lum = rgb_luminance(page_rgb)
sidebar_lum = rgb_luminance(sidebar_rgb)
card_lum = rgb_luminance(card_rgb)

text_color = contrast_text_color(page_lum, text_mode_val)
sidebar_text_color = contrast_text_color(sidebar_lum, text_mode_val)
card_text_color = contrast_text_color(card_lum, text_mode_val)

page_is_light_text = text_color.lower() in ("#f8fafc", "#ffffff")
sidebar_is_light_text = sidebar_text_color.lower() in ("#f8fafc", "#ffffff")
card_is_light_text = card_text_color.lower() in ("#f8fafc", "#ffffff")

border_rgba = "rgba(56, 189, 248, 0.35)" if page_is_light_text else "rgba(15, 23, 42, 0.14)"
sidebar_border_rgba = "rgba(56, 189, 248, 0.32)" if sidebar_is_light_text else "rgba(15, 23, 42, 0.14)"
card_border_rgba = "rgba(56, 189, 248, 0.32)" if card_is_light_text else "rgba(15, 23, 42, 0.14)"

page_muted = "rgba(226, 232, 240, 0.78)" if page_is_light_text else "rgba(17, 24, 39, 0.72)"
sidebar_muted = "rgba(226, 232, 240, 0.78)" if sidebar_is_light_text else "rgba(17, 24, 39, 0.72)"
card_muted = "rgba(226, 232, 240, 0.72)" if card_is_light_text else "rgba(17, 24, 39, 0.68)"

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
        padding-top: 0.8rem !important;
        padding-bottom: 1.5rem !important;
        max-width: 100% !important;
    }}
    [data-testid="stSidebar"] {{
        background-color: {sidebar_rgba} !important;
        backdrop-filter: blur({blur_px}px);
        border-right: 1px solid {sidebar_border_rgba} !important;
    }}
    [data-testid="stSidebar"] > div:first-child,
    [data-testid="stSidebarContent"] {{
        background-color: transparent !important;
    }}
    [data-testid="stSidebarHeader"] {{
        padding: 0.2rem 0.35rem !important;
        height: auto !important;
        min-height: 1.4rem !important;
    }}
    [data-testid="stSidebarUserContent"] {{
        padding-top: 0.2rem !important;
        padding-left: 0.35rem !important;
        padding-right: 0.35rem !important;
    }}
    .stApp h1, .stApp h2, .stApp h3, .stApp h4, .stApp h5, .stApp h6 {{
        color: {text_color} !important;
    }}
    [data-testid="stAppViewContainer"] > section > div > div > div p,
    [data-testid="stAppViewContainer"] > section > div > div > div label,
    [data-testid="stAppViewContainer"] > section > div > div > div .stMarkdown,
    [data-testid="stAppViewContainer"] > section > div > div > div li,
    [data-testid="stAppViewContainer"] > section > div > div > div strong {{
        color: {text_color} !important;
    }}
    [data-testid="stCaptionContainer"], .stCaption, small {{
        color: {page_muted} !important;
    }}
    [data-testid="stSidebar"] h1,
    [data-testid="stSidebar"] h2,
    [data-testid="stSidebar"] h3,
    [data-testid="stSidebar"] h4,
    [data-testid="stSidebar"] p,
    [data-testid="stSidebar"] label,
    [data-testid="stSidebar"] .stMarkdown,
    [data-testid="stSidebar"] li,
    [data-testid="stSidebar"] strong {{
        color: {sidebar_text_color} !important;
    }}
    [data-testid="stSidebar"] [data-testid="stCaptionContainer"],
    [data-testid="stSidebar"] small {{
        color: {sidebar_muted} !important;
    }}
    [data-testid="stVerticalBlockBorderWrapper"],
    [data-testid="stPopoverBody"] {{
        background-color: {card_rgba} !important;
        border: 1px solid {card_border_rgba} !important;
        border-radius: 12px !important;
    }}
    [data-testid="stVerticalBlockBorderWrapper"] {{
        padding: 0.7rem 0.85rem !important;
        box-shadow: 0 4px 18px rgba(0, 0, 0, 0.08) !important;
    }}
    [data-testid="stPopoverBody"] {{
        padding: 0.8rem !important;
    }}
    [data-testid="stPopoverBody"] p,
    [data-testid="stPopoverBody"] label,
    [data-testid="stPopoverBody"] .stMarkdown,
    [data-testid="stPopoverBody"] strong {{
        color: {card_text_color} !important;
    }}
    [data-testid="stMetric"],
    [data-testid="stExpander"],
    div[data-testid="stForm"],
    [data-testid="stDataFrame"],
    [data-testid="stChatMessage"] {{
        background-color: {card_rgba} !important;
        border: 1px solid {card_border_rgba} !important;
        border-radius: 10px !important;
    }}
    [data-testid="stExpander"] details {{
        background-color: transparent !important;
    }}
    [data-testid="stMetric"] {{
        padding: 0.45rem 0.65rem !important;
    }}
    [data-testid="stMetricLabel"] p,
    [data-testid="stMetricValue"],
    [data-testid="stMetricDelta"],
    [data-testid="stExpander"] summary,
    [data-testid="stExpander"] summary p,
    [data-testid="stExpander"] summary svg,
    [data-testid="stChatMessage"] p,
    [data-testid="stChatMessage"] li,
    [data-testid="stChatMessage"] strong,
    div[data-testid="stForm"] label,
    div[data-testid="stForm"] p {{
        color: {card_text_color} !important;
        fill: {card_text_color} !important;
    }}
    div[data-baseweb="input"],
    div[data-baseweb="base-input"],
    div[data-baseweb="input"] > div,
    input,
    textarea {{
        background-color: {card_rgba} !important;
        color: {card_text_color} !important;
        border-color: {card_border_rgba} !important;
        -webkit-text-fill-color: {card_text_color} !important;
    }}
    input::placeholder,
    textarea::placeholder {{
        color: {card_muted} !important;
        opacity: 1 !important;
    }}
    [data-testid="stSelectbox"] div[data-baseweb="select"] > div,
    [data-testid="stMultiSelect"] div[data-baseweb="select"] > div,
    div[data-baseweb="select"] > div,
    div[data-baseweb="select"] div[data-baseweb="input"],
    div[data-baseweb="select"] div[data-baseweb="base-input"] {{
        background-color: {card_rgba} !important;
        color: {card_text_color} !important;
        border-color: {card_border_rgba} !important;
    }}
    div[data-baseweb="select"] span,
    div[data-baseweb="select"] div,
    div[data-baseweb="select"] input {{
        color: {card_text_color} !important;
    }}
    div[data-baseweb="select"] svg {{
        fill: {card_text_color} !important;
        color: {card_text_color} !important;
    }}
    span[data-baseweb="tag"] {{
        background-color: #0ea5e9 !important;
        color: #ffffff !important;
    }}
    span[data-baseweb="tag"] span,
    span[data-baseweb="tag"] svg {{
        color: #ffffff !important;
        fill: #ffffff !important;
    }}
    div[data-baseweb="popover"],
    div[data-baseweb="popover"] ul,
    div[data-baseweb="popover"] li,
    div[role="listbox"],
    div[role="option"] {{
        background-color: {card_rgba} !important;
        color: {card_text_color} !important;
    }}
    button[kind="secondary"],
    button[kind="secondaryFormSubmit"],
    [data-testid="stBaseButton-secondary"],
    [data-testid="stBaseButton-secondaryFormSubmit"],
    .stButton > button,
    .stDownloadButton > button {{
        background-color: {card_rgba} !important;
        color: {card_text_color} !important;
        border: 1px solid {card_border_rgba} !important;
        border-radius: 8px !important;
    }}
    button[kind="secondary"] p,
    button[kind="secondary"] span,
    button[kind="secondary"] div,
    button[kind="secondaryFormSubmit"] p,
    [data-testid="stBaseButton-secondary"] p,
    [data-testid="stBaseButton-secondaryFormSubmit"] p,
    .stButton > button p,
    .stDownloadButton > button p {{
        color: {card_text_color} !important;
    }}
    button[kind="primary"],
    [data-testid="stBaseButton-primary"],
    [data-testid="stBaseButton-primaryFormSubmit"] {{
        background-color: #0ea5e9 !important;
        color: #ffffff !important;
        border: 1px solid #0ea5e9 !important;
        border-radius: 8px !important;
    }}
    button[kind="primary"] p,
    button[kind="primary"] span,
    button[kind="primary"] div,
    [data-testid="stBaseButton-primary"] p,
    [data-testid="stBaseButton-primaryFormSubmit"] p {{
        color: #ffffff !important;
    }}
    [data-testid="stFileUploader"],
    [data-testid="stFileUploaderDropzone"] {{
        background-color: {card_rgba} !important;
        border-color: {card_border_rgba} !important;
        color: {card_text_color} !important;
    }}
    [data-testid="stFileUploaderDropzone"] * {{
        color: {card_text_color} !important;
    }}
    .motto-badge {{
        display: inline-block;
        padding: 0.35rem 0.75rem;
        border-radius: 999px;
        background-color: {card_rgba};
        border: 1px solid {card_border_rgba};
        color: {text_color};
        font-size: 0.92rem;
        margin-bottom: 0.4rem;
    }}
    </style>
    """,
    unsafe_allow_html=True,
)


# ---------- 登录 / 注册页（含海南岛 3D 地图模块） ----------
def render_auth_page() -> None:
    st.markdown(
        """
        <style>
        iframe[data-testid="stIFrame"] {
            position: fixed !important;
            inset: 0 !important;
            width: 100vw !important;
            height: 100vh !important;
            z-index: 0 !important;
            pointer-events: auto !important;
            background: transparent !important;
            border: 0 !important;
        }
        [data-testid="stMain"] {
            overflow: hidden !important;
        }
        [data-testid="stHorizontalBlock"]:has(iframe) {
            position: relative !important;
            z-index: 4 !important;
        }
        [data-testid="stHorizontalBlock"]:not(:has(iframe)) {
            position: relative !important;
            z-index: 6 !important;
        }
        [data-testid="stHorizontalBlock"]:has(iframe) > [data-testid="stColumn"]:last-child {
            position: relative !important;
            z-index: 5 !important;
            max-height: calc(100vh - 300px);
            overflow-y: auto !important;
            overflow-x: hidden !important;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )
    # 顶部品牌栏
    header_left, header_right = st.columns([1.2, 2.8])
    with header_left:
        if logo_path is not None:
            st.image(str(logo_path), width="stretch")
    with header_right:
        st.markdown(
            "<h1 style='margin-bottom:0.15rem; color:#f8fafc;'>热带酸性土壤健康专项数据库</h1>"
            "<div style='color:#7dd3fc; font-size:0.95rem;'>海南岛 3D 土壤健康空间驾驶舱 · 请登录或注册账号进入系统</div>",
            unsafe_allow_html=True,
        )

    st.markdown("<div style='height:0.4rem;'></div>", unsafe_allow_html=True)

    col_3d, col_auth = st.columns([1.6, 1.0], gap="medium")

    with col_3d:
        render_hainan_3d_map(df)

    with col_auth:
        with st.container(border=True):
            st.markdown("### 🔐 系统登录 / 注册")
            st.caption(
                "默认管理员：`admin` / 密码同 secrets.toml 中 ADMIN_PASSWORD（默认 `soil2026`）"
            )

            tab_login, tab_register = st.tabs(["登录", "注册新用户"])

            with tab_login:
                with st.form("login_form"):
                    login_user = st.text_input("用户名", placeholder="admin 或你的用户名")
                    login_pwd = st.text_input("密码", type="password")
                    submitted = st.form_submit_button("登录进入系统", type="primary", width="stretch")
                if submitted:
                    user = verify_user(login_user, login_pwd)
                    if user is None:
                        st.error("用户名或密码错误，或账号已停用。")
                    else:
                        st.session_state["current_user"] = user
                        st.session_state["view_mode"] = "dashboard"
                        st.session_state["is_admin"] = user.get("role") in ("admin", "reviewer")
                        st.session_state["dashboard_enter_transition"] = True
                        st.session_state["flash_msg"] = (
                            f"欢迎回来，{user['username']}（{user['role']}）。"
                            + (f" 座右铭：{user.get('motto', '')}" if user.get("motto") else "")
                        )
                        st.rerun()

            with tab_register:
                with st.form("register_form"):
                    reg_user = st.text_input("新用户名（至少 3 位）")
                    reg_pwd = st.text_input("新密码（至少 6 位）", type="password")
                    reg_pwd2 = st.text_input("确认密码", type="password")
                    reg_motto = st.text_input(
                        "个人座右铭（选填，最多 80 字）",
                        placeholder="例如：精准诊断酸化，守护热带农田",
                    )
                    reg_role = st.selectbox(
                        "注册角色",
                        ["普通用户（member）", "审核员（reviewer）", "管理员（admin）"],
                    )
                    invite_code = st.text_input(
                        "审核/管理员邀请码（仅选后两项时填写）",
                        type="password",
                    )
                    reg_submit = st.form_submit_button("注册账号", width="stretch")

                if reg_submit:
                    if reg_pwd != reg_pwd2:
                        st.error("两次输入的密码不一致。")
                    else:
                        role_value = "member"
                        if reg_role.startswith("审核员"):
                            role_value = "reviewer"
                        elif reg_role.startswith("管理员"):
                            role_value = "admin"

                        if role_value in ("reviewer", "admin"):
                            if not hmac.compare_digest(str(invite_code), str(get_admin_password())):
                                st.error("邀请码错误，无法注册为审核员/管理员。")
                                st.stop()

                        ok, msg = register_user(reg_user, reg_pwd, role_value, reg_motto)
                        if ok:
                            st.success(msg + " 请切换到登录页登录。")
                        else:
                            st.error(msg)


if st.session_state.get("current_user") is None:
    render_auth_page()
    st.stop()

current_user: dict[str, str] = st.session_state["current_user"]
current_username = current_user.get("username", "guest")
current_role = current_user.get("role", "member")
current_motto = current_user.get("motto", "")
is_privileged_role = current_role in ("admin", "reviewer")

all_sampling_dates = sorted(
    [d for d in df["sampling_date"].dropna().astype(str).unique().tolist() if d.strip()]
)

st.session_state.setdefault("view_mode", "dashboard")
if st.session_state.get("view_mode") == "dashboard":
    render_dashboard_page(df, current_username, current_motto)
    st.stop()

# ---------- 左侧边栏 ----------
with st.sidebar:
    if logo_path is not None:
        st.image(str(logo_path), width="stretch")
        st.markdown("<div style='height:0.25rem;'></div>", unsafe_allow_html=True)

    with st.container(border=True):
        role_cn = {"admin": "管理员", "reviewer": "审核员", "member": "普通用户"}.get(current_role, current_role)
        st.markdown(f"**👤 {html.escape(current_username)}**")
        st.caption(f"角色：{role_cn}")
        motto_display = current_motto.strip() if current_motto and current_motto.strip() else "暂未设置座右铭"
        st.markdown(f"📜 座右铭：*{html.escape(motto_display)}*")
        st.markdown("<div style='height:0.25rem;'></div>", unsafe_allow_html=True)
        if st.button("🖥️ 总览大屏", key="open_dashboard_btn", type="primary", width="stretch"):
            st.session_state["view_mode"] = "dashboard"
            st.rerun()

        with st.popover("✏️ 修改用户名 / 座右铭", width="stretch"):
            with st.form("profile_update_form"):
                new_username = st.text_input("新用户名（至少 3 位）", value=current_username)
                new_motto = st.text_input(
                    "个人座右铭（最多 80 字）",
                    value=current_motto,
                    placeholder="输入你的座右铭，留空则清除",
                )
                save_profile = st.form_submit_button("保存修改", type="primary", width="stretch")
            if save_profile:
                ok, msg, updated_user = update_user_profile(current_username, new_username, new_motto)
                if ok and updated_user is not None:
                    st.session_state["current_user"] = updated_user
                    st.session_state["flash_msg"] = f"资料已更新：用户名 `{updated_user['username']}`。"
                    st.rerun()
                else:
                    st.error(msg)

        if st.button("退出登录", key="logout_btn", width="stretch"):
            st.session_state["current_user"] = None
            st.session_state["is_admin"] = False
            st.session_state["selected_site"] = None
            st.session_state["selected_sampling_date"] = None
            st.rerun()

    st.header("筛选条件")
    regions = st.multiselect("区域", sorted(df["region"].dropna().unique()))
    landuse = st.multiselect("土地利用", sorted(df["landuse"].dropna().unique()))
    methods = st.multiselect("pH 测定方法", sorted(df["ph_method"].dropna().unique()))
    selected_dates = st.multiselect(
        "采样时间（可多选，空=全部）",
        all_sampling_dates,
        help="选择特定采样时间；同一点位不同采样时间会以多期偏移点显示在地图上。",
    )
    map_time_mode = st.radio(
        "地图时间显示模式",
        ["全部采样时间（多期对比）", "仅显示最新采样时间"],
        horizontal=False,
    )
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
            ["默认浅色", "农田浅绿半透", "深色科技大屏", "暖土半透明"],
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
    multi_date_site_cnt = int(df.groupby("site_id")["sampling_date"].nunique().gt(1).sum())
    st.caption(f"多期采样样点：{multi_date_site_cnt} 个")
    st.caption(f"采样时间期数：{len(all_sampling_dates)} 期")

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
        st.success("🔓 审核权限已解锁")
        if st.button("锁定审核模式"):
            st.session_state["is_admin"] = False
            st.rerun()
    else:
        if is_privileged_role:
            st.info("当前角色具备审核权限")
            if st.button("解锁审核模式", type="primary"):
                st.session_state["is_admin"] = True
                st.rerun()
        else:
            st.caption("🔒 当前为普通浏览/采集模式")
            st.caption("审核入库需审核员/管理员或输入审核密码")

# ---------- 顶部导航 ----------
with st.container(key="main_nav", horizontal=True, gap="small", wrap=False):
    if st.button("🖥️ 总览大屏", key="main_nav_dashboard", width="content"):
        st.session_state["view_mode"] = "dashboard"
        st.rerun()
    st.button("🧰 工作台", key="main_nav_workbench", type="primary", width="content")
    if st.button("📥 数据管理", key="main_nav_data", width="content"):
        st.session_state["scroll_to"] = "data_management"
        st.rerun()
st.markdown("<div style='height:0.35rem;'></div>", unsafe_allow_html=True)

# ---------- 顶部标题与用户座右铭 ----------
st.title("热带酸性土壤健康专项数据库 v2026.1")
motto_banner = current_motto.strip() if current_motto and current_motto.strip() else "暂未设置座右铭（点击左侧 ✏️ 修改）"
st.markdown(
    f"<div class='motto-badge'>👤 当前用户：<b>{html.escape(current_username)}</b> &nbsp;|&nbsp; "
    f"📜 座右铭：<i>{html.escape(motto_banner)}</i></div>",
    unsafe_allow_html=True,
)
st.caption("开放共享 · 动态更新 · 多期时间序列 · 空间诊断 · 智能问答（当前为模拟数据，替换 soil.parquet 即可接入真实数据）")

if st.session_state.get("flash_msg"):
    st.success(st.session_state.pop("flash_msg"))

mask = df["ph"].between(*ph_range) & (df["depth_top_cm"] <= depth_max)
if regions:
    mask &= df["region"].isin(regions)
if landuse:
    mask &= df["landuse"].isin(landuse)
if methods:
    mask &= df["ph_method"].isin(methods)
if selected_dates:
    mask &= df["sampling_date"].astype(str).isin(selected_dates)

sub = df[mask].copy()
sub["_row_key"] = sub.index

if map_time_mode == "仅显示最新采样时间" and not sub.empty:
    latest_date_per_site = sub.groupby("site_id")["sampling_date"].transform("max").astype(str)
    sub_map_source = sub[sub["sampling_date"].astype(str) == latest_date_per_site].copy()
else:
    sub_map_source = sub.copy()

# ---------- 上方：智能问答 ----------
with st.container(border=True):
    st.subheader("🤖 智能问答助手（土壤诊断 / 数据查询）")
    st.caption("支持自然语言查询总体概况、区域对比、条件筛选、单点详情、多期采样时间趋势及酸化改良建议。")

    quick_cols = st.columns(4)
    quick_questions = [
        "数据库总体酸度情况怎么样",
        "哪些样点有多期采样时间",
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

    for msg in st.session_state["qa_messages"][-4:]:
        with st.chat_message(msg["role"]):
            st.markdown(msg["content"])
            if msg.get("table"):
                st.dataframe(pd.DataFrame(msg["table"]), width="stretch", hide_index=True)

    with st.form("qa_form", clear_on_submit=True):
        qc1, qc2 = st.columns([5, 1])
        user_q = qc1.text_input(
            "输入问题",
            placeholder="例如：五指山的平均pH是多少 / S0059的详情 / 哪些样点有多期采样时间",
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

# ---------- 中间主区域：左侧地图 + 右侧（1指标卡，2航拍图） ----------
col_map, col_right = st.columns([1.65, 1.0], gap="medium")

with col_map:
    with st.container(border=True):
        st.subheader("🗺️ 样点分布与多期空间诊断")
        st.caption("同一点位不同采样时间以环形微偏移显示；鼠标悬浮查看采样日期与航拍图，点击样点后可在右侧切换期次。")

        if sub_map_source.empty:
            st.warning("当前筛选条件下没有样点，请放宽左侧筛选范围。")
            map_df = sub_map_source.copy()
        else:
            map_df = (
                sub_map_source.sort_values(["site_id", "sampling_date", "depth_top_cm"])
                .groupby(["site_id", "sampling_date"], as_index=False)
                .first()
                .copy()
            )

            map_df["plot_lat"] = map_df["lat"].astype(float)
            map_df["plot_lon"] = map_df["lon"].astype(float)
            map_df["period_idx"] = 1
            map_df["period_total"] = 1

            for sid, grp in map_df.groupby("site_id"):
                if len(grp) <= 1:
                    continue
                dates_sorted = sorted(grp["sampling_date"].astype(str).unique().tolist())
                n = len(dates_sorted)
                base_lat = float(grp["lat"].iloc[0])
                base_lon = float(grp["lon"].iloc[0])
                radius_deg = 0.00075
                cos_lat = max(0.2, math.cos(math.radians(base_lat)))

                for i, d in enumerate(dates_sorted):
                    angle = 2 * math.pi * i / max(n, 1)
                    d_lat = base_lat + radius_deg * math.sin(angle)
                    d_lon = base_lon + (radius_deg * math.cos(angle) / cos_lat)
                    cond = (map_df["site_id"] == sid) & (map_df["sampling_date"].astype(str) == d)
                    map_df.loc[cond, "plot_lat"] = d_lat
                    map_df.loc[cond, "plot_lon"] = d_lon
                    map_df.loc[cond, "period_idx"] = i + 1
                    map_df.loc[cond, "period_total"] = n

            color_scale = "RdYlGn" if color_by in ("ph", "health_score") else "RdYlGn_r"
            vals = pd.to_numeric(map_df[color_by], errors="coerce").fillna(0)
            vmin, vmax = float(vals.min()), float(vals.max())
            if vmax > vmin:
                norm_vals = ((vals - vmin) / (vmax - vmin)).clip(0, 1).tolist()
            else:
                norm_vals = [0.5] * len(vals)
            hex_colors = [rgb_to_hex(c) for c in sample_colorscale(color_scale, norm_vals)]

            center_lat = float(map_df["plot_lat"].mean())
            center_lon = float(map_df["plot_lon"].mean())
            span = max(
                float(map_df["plot_lat"].max() - map_df["plot_lat"].min()),
                float(map_df["plot_lon"].max() - map_df["plot_lon"].min()),
            )
            zoom = 11 if span < 0.2 else 9 if span < 0.8 else 8 if span < 2.0 else 7

            fmap = folium.Map(
                location=[center_lat, center_lon],
                zoom_start=zoom,
                tiles="OpenStreetMap",
                control_scale=True,
            )

            for idx, row in map_df.reset_index(drop=True).iterrows():
                hover_html = build_hover_html(
                    row,
                    period_idx=int(row["period_idx"]),
                    period_total=int(row["period_total"]),
                )
                period_total = int(row["period_total"])
                marker_radius = 7 if period_total <= 1 else 6
                border_color = "#0f172a" if period_total <= 1 else "#f59e0b"
                border_weight = 1.2 if period_total <= 1 else 1.8

                folium.CircleMarker(
                    location=[float(row["plot_lat"]), float(row["plot_lon"])],
                    radius=marker_radius,
                    color=border_color,
                    weight=border_weight,
                    fill=True,
                    fill_color=hex_colors[idx],
                    fill_opacity=0.92,
                    tooltip=folium.Tooltip(hover_html, sticky=True),
                ).add_to(fmap)

            map_data = st_folium(
                fmap,
                height=585,
                use_container_width=True,
                returned_objects=["last_clicked"],
            )

            if map_data and map_data.get("last_clicked"):
                lc = map_data["last_clicked"]
                dist2 = (
                    (map_df["plot_lon"] - float(lc["lng"])) ** 2
                    + (map_df["plot_lat"] - float(lc["lat"])) ** 2
                )
                nearest_idx = dist2.idxmin()
                tol = max(span * 0.08, 0.04)
                if float(dist2.loc[nearest_idx]) <= tol ** 2:
                    hit = map_df.loc[nearest_idx]
                    st.session_state["selected_site"] = str(hit["site_id"])
                    st.session_state["selected_sampling_date"] = str(hit["sampling_date"])

            multi_cnt = int((map_df.groupby("site_id").size() > 1).sum())
            st.caption(
                f"当前上色字段：{color_by}（范围 {vmin:.2f} ~ {vmax:.2f}）｜"
                f"地图显示 {len(map_df)} 条“点位-采样时间”记录，其中 {multi_cnt} 个样点为多期采样（橙边表示多期点位）"
            )

    # 地图正下方：实时微气象卡片（对应之前红圈区域）
    ref_lat = float(sub_map_source["lat"].mean()) if not sub_map_source.empty else 18.78
    ref_lon = float(sub_map_source["lon"].mean()) if not sub_map_source.empty else 109.52
    weather = fetch_site_weather(ref_lat, ref_lon)

    with st.container(border=True):
        st.subheader("🌦️ 采样区域实时微气象")
        if weather and "current" in weather:
            cur = weather["current"]
            w_code = int(cur.get("weather_code", 0) or 0)
            w_desc = WMO_CODE_MAP.get(w_code, "未知天气")
            press_val = cur.get("surface_pressure") or cur.get("pressure_msl", 0.0)

            st.caption(f"参考坐标：北纬 {ref_lat:.4f}°、东经 {ref_lon:.4f}° ｜ 当前天气：{w_desc}")

            w1, w2, w3, w4, w5 = st.columns(5)
            w1.metric("气温", f"{float(cur.get('temperature_2m', 0)):.1f} °C")
            w2.metric("体感温度", f"{float(cur.get('apparent_temperature', 0)):.1f} °C")
            w3.metric("相对湿度", f"{float(cur.get('relative_humidity_2m', 0)):.0f} %")
            w4.metric("地面气压", f"{float(press_val):.1f} hPa")
            w5.metric(
                "风速 / 降水",
                f"{float(cur.get('wind_speed_10m', 0)):.1f} km/h / {float(cur.get('precipitation', 0)):.1f} mm",
            )

            hourly = weather.get("hourly") or {}
            h_times = hourly.get("time") or []
            h_temp = hourly.get("temperature_2m") or []
            h_rain = hourly.get("precipitation_probability") or []
            if h_times and h_temp:
                trend_df = pd.DataFrame({
                    "时间": pd.to_datetime(h_times[:24]),
                    "气温 (°C)": h_temp[:24],
                    "降水概率 (%)": h_rain[:24] if len(h_rain) >= 24 else [0] * 24,
                })
                fig_w = make_subplots(specs=[[{"secondary_y": True}]])
                fig_w.add_trace(
                    go.Scatter(
                        x=trend_df["时间"],
                        y=trend_df["气温 (°C)"],
                        mode="lines+markers",
                        name="气温 (°C)",
                        marker={"size": 5},
                        line={"color": "#38bdf8"},
                    ),
                    secondary_y=False,
                )
                fig_w.add_trace(
                    go.Bar(
                        x=trend_df["时间"],
                        y=trend_df["降水概率 (%)"],
                        name="降水概率 (%)",
                        opacity=0.35,
                        marker_color="#f59e0b",
                    ),
                    secondary_y=True,
                )
                fig_w.update_yaxes(title_text="气温 (°C)", secondary_y=False)
                fig_w.update_yaxes(title_text="降水概率 (%)", secondary_y=True)
                fig_w.update_layout(
                    **{
                        "height": 185,
                        "margin": {"l": 10, "r": 10, "t": 15, "b": 10},
                        "paper_bgcolor": "rgba(0,0,0,0)",
                        "plot_bgcolor": "rgba(0,0,0,0)",
                        "font": {"color": text_color},
                        "legend": {"orientation": "h", "y": -0.25},
                    }
                )
                st.plotly_chart(fig_w, width="stretch")
        else:
            st.info("当前网络无法连接天气接口，已跳过气象同步。")

selected_site: Optional[str] = st.session_state.get("selected_site")
selected_sampling_date: Optional[str] = st.session_state.get("selected_sampling_date")

with col_right:
    with st.container(border=True):
        st.subheader("📊 样点分析与航拍影像")

        if selected_site:
            site_all_df = df[df["site_id"].astype(str) == str(selected_site)].copy()
        else:
            site_all_df = pd.DataFrame()

        if selected_site and len(site_all_df) > 0:
            site_dates = sorted(
                [d for d in site_all_df["sampling_date"].dropna().astype(str).unique().tolist() if d.strip()]
            )

            if not selected_sampling_date or selected_sampling_date not in site_dates:
                selected_sampling_date = site_dates[-1] if site_dates else ""
                st.session_state["selected_sampling_date"] = selected_sampling_date

            if len(site_dates) > 1:
                date_idx = (
                    site_dates.index(selected_sampling_date)
                    if selected_sampling_date in site_dates
                    else len(site_dates) - 1
                )
                picked_date = st.selectbox(
                    f"该点位采样时间（共 {len(site_dates)} 期）",
                    site_dates,
                    index=date_idx,
                    key=f"date_selector_{selected_site}",
                )
                if picked_date != st.session_state.get("selected_sampling_date"):
                    st.session_state["selected_sampling_date"] = picked_date
                    st.rerun()
                selected_sampling_date = st.session_state["selected_sampling_date"]
            else:
                st.caption(f"该点位当前仅 1 期采样时间：{site_dates[0] if site_dates else '未知'}")

            site_period_all = site_all_df[
                site_all_df["sampling_date"].astype(str) == str(selected_sampling_date)
            ].sort_values("depth_top_cm")
            if site_period_all.empty:
                site_period_all = site_all_df.sort_values("depth_top_cm")

            site_sub = sub[
                (sub["site_id"].astype(str) == str(selected_site))
                & (sub["sampling_date"].astype(str) == str(selected_sampling_date))
            ].sort_values("depth_top_cm")

            hit_df = site_sub if len(site_sub) > 0 else site_period_all
            hit_row = hit_df.iloc[0]
            site_region = str(hit_row["region"])

            st.markdown(
                f"**样点 {selected_site}**（📅 {html.escape(str(selected_sampling_date))} · {site_region} · {hit_row['landuse']} · "
                f"命中层 {float(hit_row['depth_top_cm']):.0f}–{float(hit_row['depth_bottom_cm']):.0f} cm）"
            )

            m1, m2, m3 = st.columns(3)
            m1.metric("pH", f"{float(hit_row['ph']):.2f}", help=f"方法：{hit_row['ph_method']}")
            m2.metric("铝饱和度", f"{float(hit_row['al_sat']):.1f}%")
            m3.metric("健康评分", f"{float(hit_row['health_score']):.1f}")

            m4, m5, m6 = st.columns(3)
            m4.metric("交换性 Al", f"{float(hit_row['ex_al']):.2f}")
            m5.metric("CEC", f"{float(hit_row['cec']):.2f}")
            m6.metric("有机碳", f"{float(hit_row['soc_g_kg']):.1f}")

            st.markdown("#### 📷 采样点航拍图")
            photos = find_site_photos(selected_site, PHOTO_DIR, sampling_date=selected_sampling_date)
            pending_photos = find_site_photos(selected_site, STAGING_PHOTO_DIR, sampling_date=selected_sampling_date)

            if not photos and not pending_photos:
                st.info("该点位/该采样时间暂无航拍图，可在下方直接上传补充（审核后入库）。")
            else:
                all_show = [(p, "主库") for p in photos[:3]] + [(p, "待审核") for p in pending_photos[:2]]
                st.caption(f"已入库 {len(photos)} 张，待审核 {len(pending_photos)} 张")
                for p, tag in all_show[:2]:
                    st.image(str(p), caption=f"[{tag}] {p.name}", width="stretch")
                if len(all_show) > 2:
                    st.caption(f"共 {len(all_show)} 张，已显示前 2 张。")

            with st.expander("📤 上传/补充该点位照片（暂存，待审核）", expanded=False):
                quick_key = f"quick_photo_{selected_site}_{selected_sampling_date}_{st.session_state['upload_nonce']}"
                quick_files = st.file_uploader(
                    f"选择 {selected_site}（{selected_sampling_date}）照片（可多选）",
                    type=["jpg", "jpeg", "png", "webp", "bmp"],
                    accept_multiple_files=True,
                    key=quick_key,
                )
                if st.button("提交照片到暂存区", key=f"quick_submit_{selected_site}_{selected_sampling_date}"):
                    if not quick_files:
                        st.warning("请先选择至少一张照片。")
                    else:
                        saved_paths, saved_names = stage_uploaded_photos(
                            selected_site,
                            quick_files,
                            sampling_date=selected_sampling_date,
                        )
                        if saved_names:
                            append_pending_photos(
                                selected_site,
                                saved_names,
                                current_username,
                                sampling_date=selected_sampling_date,
                            )
                            st.session_state["upload_nonce"] += 1
                            st.session_state["flash_msg"] = (
                                f"已为样点 {selected_site}（{selected_sampling_date}）暂存 {len(saved_names)} 张照片（提交人：{current_username}）。"
                            )
                            st.rerun()

        elif selected_site:
            st.info("该样点不在当前筛选结果中，请放宽筛选或重新点击地图样点。")
        else:
            st.info("💡 点击左侧地图中的样点，这里显示指标卡、采样时间切换与航拍图；下方显示多期变化、剖面折线图和区域柱状图。")

# ---------- 3：下方宽区域放折线图 + 柱状图 ----------
with st.container(border=True):
    st.subheader("📈 同一点位多期变化 / 深度剖面折线图 / 区域分布柱状图")

    if selected_site and len(site_all_df) > 0:
        site_dates = sorted(
            [d for d in site_all_df["sampling_date"].dropna().astype(str).unique().tolist() if d.strip()]
        )
        site_period_df = site_all_df[
            site_all_df["sampling_date"].astype(str) == str(selected_sampling_date)
        ].sort_values("depth_top_cm")
        if site_period_df.empty:
            site_period_df = site_all_df.sort_values("depth_top_cm")

        hit_row = site_period_df.iloc[0]
        site_region = str(hit_row["region"])
        region_sub = sub[sub["region"] == site_region]

        if len(site_dates) > 1:
            time_surface = (
                site_all_df.sort_values(["sampling_date", "depth_top_cm"])
                .groupby("sampling_date", as_index=False)
                .first()
                .sort_values("sampling_date")
                .copy()
            )
            chart_a, chart_b = st.columns(2, gap="medium")

            with chart_a:
                fig_time = make_subplots(specs=[[{"secondary_y": True}]])
                fig_time.add_trace(
                    go.Scatter(
                        x=time_surface["sampling_date"],
                        y=time_surface["ph"],
                        mode="lines+markers+text",
                        text=[f"{v:.2f}" for v in time_surface["ph"]],
                        textposition="top center",
                        name="表层 pH",
                        marker={"size": 8},
                    ),
                    secondary_y=False,
                )
                fig_time.add_trace(
                    go.Scatter(
                        x=time_surface["sampling_date"],
                        y=time_surface["al_sat"],
                        mode="lines+markers",
                        name="铝饱和度 (%)",
                        marker={"size": 8},
                        line={"dash": "dash"},
                    ),
                    secondary_y=True,
                )
                fig_time.add_trace(
                    go.Scatter(
                        x=time_surface["sampling_date"],
                        y=time_surface["health_score"],
                        mode="lines+markers",
                        name="健康评分",
                        marker={"size": 6},
                        visible="legendonly",
                    ),
                    secondary_y=True,
                )
                cur_rows = time_surface[time_surface["sampling_date"].astype(str) == str(selected_sampling_date)]
                if len(cur_rows) > 0:
                    fig_time.add_trace(
                        go.Scatter(
                            x=[str(selected_sampling_date)],
                            y=[float(cur_rows.iloc[0]["ph"])],
                            mode="markers",
                            name="当前选中时间",
                            marker={"size": 13, "color": "#ef4444", "symbol": "diamond"},
                        ),
                        secondary_y=False,
                    )
                fig_time.update_xaxes(title_text="采样时间")
                fig_time.update_yaxes(title_text="pH", secondary_y=False)
                fig_time.update_yaxes(title_text="铝饱和度(%) / 健康评分", secondary_y=True)
                fig_time.update_layout(
                    **{
                        "title": f"样点 {selected_site} 多期采样时间变化",
                        "height": 360,
                        "margin": {"l": 15, "r": 15, "t": 48, "b": 15},
                        "paper_bgcolor": "rgba(0,0,0,0)",
                        "plot_bgcolor": "rgba(0,0,0,0)",
                        "font": {"color": text_color},
                        "legend": {"orientation": "h", "y": -0.2},
                    }
                )
                st.plotly_chart(fig_time, width="stretch")

            with chart_b:
                fig_line = make_subplots(specs=[[{"secondary_y": True}]])
                for d_val, grp in site_all_df.groupby("sampling_date"):
                    grp_sorted = grp.sort_values("depth_top_cm")
                    fig_line.add_trace(
                        go.Scatter(
                            x=grp_sorted["depth_top_cm"],
                            y=grp_sorted["ph"],
                            mode="lines+markers",
                            name=f"pH {d_val}",
                            marker={"size": 6},
                        ),
                        secondary_y=False,
                    )
                    fig_line.add_trace(
                        go.Scatter(
                            x=grp_sorted["depth_top_cm"],
                            y=grp_sorted["al_sat"],
                            mode="lines+markers",
                            name=f"铝饱和度 {d_val}",
                            line={"dash": "dot"},
                            marker={"size": 5},
                            visible="legendonly",
                        ),
                        secondary_y=True,
                    )
                fig_line.update_xaxes(title_text="深度 (cm)")
                fig_line.update_yaxes(title_text="pH", secondary_y=False)
                fig_line.update_yaxes(title_text="铝饱和度 (%)", secondary_y=True)
                fig_line.update_layout(
                    **{
                        "title": f"样点 {selected_site} 多期深度剖面",
                        "height": 360,
                        "margin": {"l": 15, "r": 15, "t": 48, "b": 15},
                        "paper_bgcolor": "rgba(0,0,0,0)",
                        "plot_bgcolor": "rgba(0,0,0,0)",
                        "font": {"color": text_color},
                        "legend": {"orientation": "h", "y": -0.22},
                    }
                )
                st.plotly_chart(fig_line, width="stretch")

            with st.container(border=True):
                hist_col = (
                    color_by
                    if color_by in ("ph", "al_sat", "soc_g_kg", "health_score")
                    else "ph"
                )
                region_hist = region_sub if len(region_sub) >= 3 else sub
                fig_hist = px.histogram(
                    region_hist,
                    x=hist_col,
                    nbins=16,
                    title=f"{site_region} 的 {hist_col} 分布柱状图",
                    opacity=0.78,
                )
                fig_hist.add_vline(
                    x=float(hit_row[hist_col]),
                    line_dash="dash",
                    line_color="#ef4444",
                    annotation_text=f"当前 {float(hit_row[hist_col]):.2f}",
                    annotation_position="top",
                )
                fig_hist.update_layout(
                    **{
                        "height": 330,
                        "margin": {"l": 15, "r": 15, "t": 48, "b": 15},
                        "paper_bgcolor": "rgba(0,0,0,0)",
                        "plot_bgcolor": "rgba(0,0,0,0)",
                        "font": {"color": text_color},
                    }
                )
                st.plotly_chart(fig_hist, width="stretch")

        else:
            chart_left, chart_right = st.columns(2, gap="medium")
            with chart_left:
                fig_line = make_subplots(specs=[[{"secondary_y": True}]])
                fig_line.add_trace(
                    go.Scatter(
                        x=site_period_df["depth_top_cm"],
                        y=site_period_df["ph"],
                        mode="lines+markers",
                        name="pH",
                        marker={"size": 7},
                    ),
                    secondary_y=False,
                )
                fig_line.add_trace(
                    go.Scatter(
                        x=site_period_df["depth_top_cm"],
                        y=site_period_df["al_sat"],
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
                        name="当前命中层",
                        marker={"size": 12, "color": "#ef4444", "symbol": "diamond"},
                    ),
                    secondary_y=False,
                )
                fig_line.update_xaxes(title_text="深度 (cm)")
                fig_line.update_yaxes(title_text="pH", secondary_y=False)
                fig_line.update_yaxes(title_text="铝饱和度 (%)", secondary_y=True)
                fig_line.update_layout(
                    **{
                        "title": f"样点 {selected_site} 剖面折线图（{selected_sampling_date}）",
                        "height": 360,
                        "margin": {"l": 15, "r": 15, "t": 48, "b": 15},
                        "paper_bgcolor": "rgba(0,0,0,0)",
                        "plot_bgcolor": "rgba(0,0,0,0)",
                        "font": {"color": text_color},
                        "legend": {"orientation": "h", "y": -0.18},
                    }
                )
                st.plotly_chart(fig_line, width="stretch")

            with chart_right:
                hist_col = (
                    color_by
                    if color_by in ("ph", "al_sat", "soc_g_kg", "health_score")
                    else "ph"
                )
                region_hist = region_sub if len(region_sub) >= 3 else sub
                fig_hist = px.histogram(
                    region_hist,
                    x=hist_col,
                    nbins=16,
                    title=f"{site_region} 的 {hist_col} 分布柱状图",
                    opacity=0.78,
                )
                fig_hist.add_vline(
                    x=float(hit_row[hist_col]),
                    line_dash="dash",
                    line_color="#ef4444",
                    annotation_text=f"当前层 {float(hit_row[hist_col]):.2f}",
                    annotation_position="top",
                )
                fig_hist.update_layout(
                    **{
                        "height": 360,
                        "margin": {"l": 15, "r": 15, "t": 48, "b": 15},
                        "paper_bgcolor": "rgba(0,0,0,0)",
                        "plot_bgcolor": "rgba(0,0,0,0)",
                        "font": {"color": text_color},
                    }
                )
                st.plotly_chart(fig_hist, width="stretch")

    else:
        if not sub.empty:
            st.caption("未选中具体样点时，下方先展示当前筛选区域的均值对比柱状图；点击地图样点后切换为该点的多期时间变化、深度剖面与区域柱状图。")
            default_region_agg = (
                sub.groupby("region", as_index=False)
                .agg(ph_mean=("ph", "mean"), al_sat_mean=("al_sat", "mean"), health_mean=("health_score", "mean"))
                .round(2)
            )
            fig_bar = px.bar(
                default_region_agg,
                x="region",
                y="ph_mean",
                color="al_sat_mean",
                color_continuous_scale="RdYlGn_r",
                title="区域均值对比（平均 pH 与平均铝饱和度）",
                labels={"ph_mean": "平均 pH", "al_sat_mean": "平均铝饱和度(%)"},
            )
            fig_bar.update_layout(
                **{
                    "height": 350,
                    "margin": {"l": 15, "r": 15, "t": 48, "b": 15},
                    "paper_bgcolor": "rgba(0,0,0,0)",
                    "plot_bgcolor": "rgba(0,0,0,0)",
                    "font": {"color": text_color},
                }
            )
            st.plotly_chart(fig_bar, width="stretch")
        else:
            st.info("当前筛选结果为空，暂无可绘制的图表。")

# ---------- 区域均值对比 + 原始数据表 ----------
with st.container(border=True):
    st.subheader("📋 区域均值对比与原始数据表（当前筛选）")
    if not sub.empty:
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
        st.markdown("**区域均值对比**")
        st.dataframe(region_summary, width="stretch", hide_index=True)

    show_cols = [c for c in sub.columns if c != "_row_key"]
    st.dataframe(sub[show_cols], width="stretch", height=260)
    st.download_button(
        "下载当前筛选结果 CSV",
        sub[show_cols].to_csv(index=False).encode("utf-8-sig"),
        file_name=f"soil_subset_{date.today().isoformat()}.csv",
        mime="text/csv",
    )

# ---------- 底部两栏：录入新数据 | 暂存区审核与入库 ----------
st.markdown('<div id="data-management-anchor"></div>', unsafe_allow_html=True)
st.divider()
col_entry, col_audit = st.columns([1.2, 1.0], gap="medium")

with col_entry:
    with st.container(border=True):
        st.subheader("📥 录入新数据与航拍照片（暂存区待审核）")
        photo_uploader_key = f"photo_uploader_{st.session_state['upload_nonce']}"

        with st.form("entry_form"):
            c1, c2, c3 = st.columns(3)

            site_id_input = c1.text_input("样点编号", "S9999")
            region_input = c2.selectbox("区域", sorted(df["region"].unique()))
            landuse_input = c3.selectbox("土地利用", sorted(df["landuse"].unique()))

            sampling_date_input = c1.date_input("采样日期 / 时间", value=date.today())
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
                sampling_date_str = (
                    sampling_date_input.isoformat()
                    if isinstance(sampling_date_input, date)
                    else str(sampling_date_input)
                )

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

                saved_paths, saved_photo_names = stage_uploaded_photos(
                    site_id_input,
                    uploaded_photos or [],
                    sampling_date=sampling_date_str,
                )

                row: dict[str, Any] = rec.model_dump()
                row.update(
                    {
                        "landuse": landuse_input,
                        "sampling_date": sampling_date_str,
                        "al_sat": round(float(ex_al_input) / float(cec_input) * 100, 1)
                        if cec_input and cec_input > 0
                        else None,
                        "health_score": None,
                        "source": "网页录入",
                        "layer_no": 1,
                        "profile_id": site_id_input,
                        "submitted_by": current_username,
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
                    f"已写入暂存区：{site_id_input}（采样时间 {sampling_date_str}，提交人：{current_username}），"
                    f"同时保存 {len(saved_photo_names)} 张照片。审核通过后自动进入主库。"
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

with col_audit:
    with st.container(border=True):
        st.subheader("🗂️ 暂存区审核与入库（审核密码 / 审核员）")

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
            st.info("当前暂存区没有待审核数据或照片。")
        else:
            if not staging_df.empty:
                st.warning(f"暂存区有 {len(staging_df)} 条待审核数据记录。")
                st.dataframe(staging_df, width="stretch", height=170)

            if not pending_photo_df.empty:
                st.warning(f"暂存区有 {len(pending_photo_df)} 条待审核照片补充记录。")
                st.dataframe(pending_photo_df, width="stretch", height=130)

            if staged_photos:
                st.markdown("#### 🖼️ 待审核照片预览")
                preview_cols = st.columns(min(4, len(staged_photos)))
                for i, p in enumerate(staged_photos[:8]):
                    with preview_cols[i % len(preview_cols)]:
                        st.image(str(p), caption=p.name, width="stretch")

            if not st.session_state.get("is_admin"):
                st.markdown("#### 🔒 审核权限解锁")
                if is_privileged_role:
                    st.caption(f"当前用户 {current_username} 角色为 {current_role}，可直接解锁审核。")
                    if st.button("以当前角色解锁审核权限", type="primary"):
                        st.session_state["is_admin"] = True
                        st.rerun()
                pwd_input = st.text_input(
                    "或输入审核密码（管理员邀请码）",
                    type="password",
                    key="admin_pwd_input",
                    placeholder="输入后点击解锁",
                )
                if st.button("输入密码解锁审核权限"):
                    expected = get_admin_password()
                    if hmac.compare_digest(str(pwd_input), str(expected)):
                        st.session_state["is_admin"] = True
                        st.success("密码正确，已解锁审核权限。")
                        st.rerun()
                    else:
                        st.error("密码错误，无权审核入库。")
            else:
                st.success(f"✅ 审核权限已解锁（审核人：{current_username}，角色：{current_role}）")
                col_a, col_b = st.columns(2)
                with col_a:
                    if st.button("✅ 审核通过并写入主库", type="primary"):
                        n, p_cnt = approve_staging_to_master(reviewer=current_username)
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


if st.session_state.pop("scroll_to", None) == "data_management":
    components.html(
        """
        <script>
        (function () {
          var tries = 0;
          var timer = setInterval(function () {
            try {
              var doc = window.parent.document;
              var el = doc.getElementById("data-management-anchor");
              if (el) {
                el.scrollIntoView({ behavior: "smooth", block: "start" });
                clearInterval(timer);
              }
            } catch (e) {
              clearInterval(timer);
            }
            if (++tries > 50) clearInterval(timer);
          }, 150);
        })();
        </script>
        """,
        height=1,
        scrolling=False,
    )
