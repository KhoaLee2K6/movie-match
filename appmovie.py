"""
KRYZON — MovieMatch (single-file complete application) — v2.

• Reads 4 MovieLens source CSVs (movies/ratings/links/tags) → 9.742 movies.
• 12 multi-label genre categories (Drama, Comedy, Thriller–Mystery, Action,
  Romance, Adventure, Crime, Sci-Fi, Horror, Animation–Children, Fantasy,
  Documentary & Other).
• Union of 12 categories = 9.742 unique movies (every movie falls into at
  least one category via fallback).
• Sum of category counts (multi-label) = 21.037 (matches Excel).
• Hero carousel keeps poster/backdrop images for ~9 featured movies.
• All list views below the hero are TEXT-ONLY.
• Light/Dark theme toggle (default Light, persisted in localStorage).
• PostgreSQL is used only when it contains ≥ MIN_DB_MOVIES movies and
  ≥ as many movies as movies.csv. Otherwise the app uses CSVs directly.
"""

import base64
import csv
import hashlib
import hmac
import json
import math
import os
import re
import secrets
import sys
import threading
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

# ============================================================================
# ENV LOADING
# ============================================================================

if not os.getenv("RENDER"):
    try:
        from dotenv import load_dotenv
        load_dotenv()
    except ImportError:
        pass

# ============================================================================
# CONFIGURATION
# ============================================================================

ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "data"


def find_source_dir() -> Path:
    candidates = [
        DATA_DIR / "ml-latest-small",
        ROOT / "ml-latest-small",
        DATA_DIR,
        ROOT,
    ]
    for p in candidates:
        if (p / "movies.csv").exists() and (p / "ratings.csv").exists():
            return p
    return DATA_DIR / "ml-latest-small"


SOURCE_DIR = find_source_dir()

MOVIES_SOURCE = SOURCE_DIR / "movies.csv"
RATINGS_SOURCE = SOURCE_DIR / "ratings.csv"
LINKS_SOURCE = SOURCE_DIR / "links.csv"
TAGS_SOURCE = SOURCE_DIR / "tags.csv"

MOVIES_READY = DATA_DIR / "movies_ready.csv"
SIMILARITIES_READY = DATA_DIR / "similarities_ready.csv"
LINKS_READY = DATA_DIR / "links_ready.csv"
TAGS_READY = DATA_DIR / "tags_ready.csv"

MIN_RATINGS_PER_MOVIE = 10
MIN_COMMON_RATERS = 3
SIGNIFICANCE_THRESHOLD = 10
CANDIDATE_K = 60
FINAL_K = 20
MAX_TAGS_PER_MOVIE = 15
MIN_DB_MOVIES = 9000

DEFAULT_DATABASE_URL = (
    "postgresql+psycopg://postgres:postgres@localhost:5432/moviematch"
)
RENDER_DATABASE_URL_FALLBACK = (
    "postgresql+psycopg://moviematch_htgl_user:"
    "rleNhRmd7K5hUf7P5EVOsAvQleR46dNA@"
    "dpg-dckvf4bl550s73fpvsgg-a/moviematch_htgl"
)

TMDB_W500 = "https://image.tmdb.org/t/p/w500"
TMDB_ORIG = "https://image.tmdb.org/t/p/original"

POSTER_PATHS = {
    122912: "/7WsyChQLEftFiDOVTGkv3hFpyyt.jpg",
    2571: "/f89U3ADr1oiB1s9GkdPOEpXUk5H.jpg",
    58559: "/qJ2tW6WMUDux911r6m7haRef0WH.jpg",
    79132: "/oYuLEt3zVCKq57qu2F8dT7NIa6f.jpg",
    109487: "/gEU2QniE6E77NI6lCU6MxlNBvIx.jpg",
    296: "/d5iIlFn5s0ImszYzBPb8JPIfbXD.jpg",
    858: "/3bhkrj58Vtu7enYsRolD1fZdja1.jpg",
    260: "/6FfCtAuVAW8XJjZ7eWeLibRLWTw.jpg",
    1: "/uXDfjJbdP4ijW5hWSBrPrlKpxab.jpg",
    2959: "/pB8BM7pdSp6B6Ih7QZ4DrQ3PmJK.jpg",
    356: "/arw2vcBveWOVZr6pxd9XTd1TdQa.jpg",
    318: "/9cqNxx0GxF0bflZmeSMuL5tnGzr.jpg",
}
BACKDROP_PATHS = {
    122912: "/bOGkgRGdhrBYJSLpXaxhXVstddV.jpg",
    2571: "/icmmSD4vTTDKOq2vvdulafOGw93.jpg",
    58559: "/hqkIcbrOHL86UncnHIsHVcVmzue.jpg",
    79132: "/s3TBrRGB1iav7gFOCNx3H31MoES.jpg",
    109487: "/xJHokMbljvjADYdit5fK5VQsXEG.jpg",
    296: "/suaEOtk1N1sgg2MTM7oZd2cfVp3.jpg",
    858: "/tmU7GeKVybMWFButWEGl2M4GeiP.jpg",
    260: "/6FfCtAuVAW8XJjZ7eWeLibRLWTw.jpg",
    1: "/3Rfvhy1Nl6sSGJwyjb0QRoMBGNZ.jpg",
    2959: "/hZkgoQYus5vegHoetLkCJzb17zJ.jpg",
    356: "/3h1JZGDhZ8nzxdgvkxha0hVVZ5w.jpg",
    318: "/kXfqcdQKsToO0OUXHcrrNCHDBzO.jpg",
}

FEATURED_IDS = [122912, 2571, 58559, 79132, 109487, 296, 858, 260, 1]

RUNTIME_BY_ID = {
    122912: 149, 2571: 136, 58559: 152, 79132: 148, 109487: 169,
    296: 154, 858: 175, 260: 121, 1: 81, 2959: 139, 356: 142, 318: 142,
    1198: 115, 1214: 117, 589: 137, 1036: 127,
}

SYNOPSIS_BY_ID = {
    122912: (
        "With the Avengers and their allies having protected the world from "
        "threats too large for any one hero to handle, a new danger emerges "
        "from the cosmic shadows: Thanos. A despot of intergalactic infamy, "
        "his goal is to collect all six Infinity Stones and inflict his "
        "twisted will on all of reality."
    ),
    2571: (
        "A computer hacker learns from mysterious rebels about the true "
        "nature of his reality and his role in the war against its controllers."
    ),
    58559: (
        "When the menace known as the Joker wreaks havoc and chaos on the "
        "people of Gotham, Batman must accept one of the greatest "
        "psychological and physical tests of his ability to fight injustice."
    ),
    79132: (
        "A thief who steals corporate secrets through the use of dream-sharing "
        "technology is given the inverse task of planting an idea into the "
        "mind of a C.E.O."
    ),
    109487: (
        "A team of explorers travel through a wormhole in space in an attempt "
        "to ensure humanity's survival."
    ),
    296: (
        "The lives of two mob hitmen, a boxer, a gangster and his wife, and a "
        "pair of diner bandits intertwine in four tales of violence and redemption."
    ),
    858: (
        "The aging patriarch of an organized crime dynasty transfers control "
        "of his clandestine empire to his reluctant son."
    ),
    260: (
        "Luke Skywalker joins forces with a Jedi Knight, a cocky pilot, a "
        "Wookiee and two droids to save the galaxy from the Empire's "
        "world-destroying battle station."
    ),
    1: (
        "A cowboy doll is profoundly threatened and jealous when a new "
        "spaceman action figure supplants him as top toy in a boy's bedroom."
    ),
}

GENRE_VN = {
    "Action": "Hành động",
    "Adventure": "Phiêu lưu",
    "Animation": "Hoạt hình",
    "Children": "Gia đình / Thiếu nhi",
    "Comedy": "Hài hước",
    "Crime": "Hình sự",
    "Documentary": "Tài liệu",
    "Drama": "Chính kịch",
    "Fantasy": "Giả tưởng",
    "Film-Noir": "Phim đen",
    "Horror": "Kinh dị",
    "IMAX": "IMAX",
    "Musical": "Âm nhạc",
    "Mystery": "Bí ẩn",
    "Romance": "Tình cảm",
    "Sci-Fi": "Khoa học viễn tưởng",
    "Thriller": "Ly kỳ / Giật gân",
    "War": "Chiến tranh",
    "Western": "Cao bồi / Viễn Tây",
    "(no genres listed)": "Chưa phân loại",
}

# 12 nhóm thể loại — MULTI-LABEL. Mỗi phim có thể thuộc nhiều nhóm.
# Tổng lượt phân loại = 21.037 (khớp Excel).
# Union (số phim unique được bao phủ) = 9.742.
GENRE_CATEGORIES = [
    {"slug": "drama",              "name": "Drama",                "vn": "Chính kịch",           "match": {"Drama"}},
    {"slug": "comedy",             "name": "Comedy",               "vn": "Hài hước",             "match": {"Comedy"}},
    {"slug": "thriller-mystery",   "name": "Thriller – Mystery",   "vn": "Giật gân, bí ẩn",      "match": {"Thriller", "Mystery"}},
    {"slug": "action",             "name": "Action",               "vn": "Hành động",            "match": {"Action"}},
    {"slug": "romance",            "name": "Romance",              "vn": "Tình cảm",             "match": {"Romance"}},
    {"slug": "adventure",          "name": "Adventure",            "vn": "Phiêu lưu",            "match": {"Adventure"}},
    {"slug": "crime",              "name": "Crime",                "vn": "Hình sự",              "match": {"Crime"}},
    {"slug": "sci-fi",             "name": "Sci-Fi",               "vn": "Khoa học viễn tưởng",  "match": {"Sci-Fi", "IMAX"}},
    {"slug": "horror",             "name": "Horror",               "vn": "Kinh dị",              "match": {"Horror"}},
    {"slug": "animation-children", "name": "Animation – Children", "vn": "Hoạt hình, thiếu nhi", "match": {"Animation", "Children"}},
    {"slug": "fantasy",            "name": "Fantasy",              "vn": "Giả tưởng",            "match": {"Fantasy"}},
    {"slug": "documentary-other",  "name": "Documentary & Other",  "vn": "Tài liệu và khác",     "match": None},
]

EXPECTED_COUNTS = {
    "drama": 4361, "comedy": 3922, "thriller-mystery": 2150,
    "action": 2082, "romance": 1596, "adventure": 1393,
    "crime": 1199, "sci-fi": 980, "horror": 978,
    "animation-children": 973, "fantasy": 779, "documentary-other": 624,
}

ALL_MATCHED_RAW_GENRES = set()
for _cat in GENRE_CATEGORIES[:-1]:
    ALL_MATCHED_RAW_GENRES |= _cat["match"]

ALL_OTHER_RAW_GENRES = sorted(set(GENRE_VN.keys()) - ALL_MATCHED_RAW_GENRES)
CATEGORY_BY_SLUG = {c["slug"]: c for c in GENRE_CATEGORIES}

RUNTIME = {
    "db_connected": False,
    "db_ready": False,
    "db_similarities_ready": False,
    "store": None,
    "genres_cache": None,
    "csv_movie_count": 0,
}

USER_STORE_FILE = DATA_DIR / "user_store.json"
_user_file_lock = threading.Lock()
SESSION_SECRET = os.getenv(
    "SESSION_SECRET", "kryzon-purple-cinema-secret"
).encode("utf-8")


def normalize_database_url(url: str) -> str:
    if url.startswith("postgres://"):
        return url.replace("postgres://", "postgresql+psycopg://", 1)
    if url.startswith("postgresql://"):
        return url.replace("postgresql://", "postgresql+psycopg://", 1)
    return url


def resolve_database_url() -> str:
    env_url = (os.getenv("DATABASE_URL") or "").strip()
    if env_url:
        return normalize_database_url(env_url)
    if os.getenv("RENDER"):
        print("[MovieMatch] WARN: DATABASE_URL not set on Render; "
              "using embedded Render PostgreSQL URL.")
        return normalize_database_url(RENDER_DATABASE_URL_FALLBACK)
    return normalize_database_url(DEFAULT_DATABASE_URL)


DATABASE_URL = resolve_database_url()


# ============================================================================
# HELPERS
# ============================================================================

def parse_year(title: str) -> int:
    if not title:
        return 0
    m = re.search(r"\((\d{4})\)\s*$", title.strip())
    if m:
        return int(m.group(1))
    m2 = re.search(r"\((\d{4})\)", title)
    return int(m2.group(1)) if m2 else 0


def clean_title(title: str) -> str:
    t = re.sub(r"\s*\(\d{4}\)\s*$", "", (title or "").strip()).strip()
    for suffix, prefix in ((", The", "The "), (", A", "A "), (", An", "An ")):
        if t.endswith(suffix):
            t = prefix + t[: -len(suffix)].strip()
            break
    return t


def split_hero_title(title: str) -> tuple:
    t = clean_title(title)
    if ":" in t:
        a, b = t.split(":", 1)
        return a.strip(), b.strip()
    words = t.split()
    if len(words) <= 1:
        return t, ""
    if len(words) == 2:
        return words[0], words[1]
    if words[0].lower() == "avengers":
        return words[0], " ".join(words[1:])
    return " ".join(words[:2]), " ".join(words[2:])


def format_duration(minutes: int) -> str:
    h = minutes // 60
    m = minutes % 60
    return f"{h}H {m:02d}M" if h else f"{m}M"


def get_runtime_minutes(movie_id: int) -> int:
    if int(movie_id) in RUNTIME_BY_ID:
        return RUNTIME_BY_ID[int(movie_id)]
    return 95 + (int(movie_id) * 7) % 55


def get_movie_categories(genres_list: list) -> list:
    """Multi-label: trả về LIST các category mà phim thuộc về.
    Phim không match bất kỳ token nào của 11 nhóm đầu → 'documentary-other'."""
    result = []
    for c in GENRE_CATEGORIES[:-1]:
        if any(g in c["match"] for g in genres_list):
            result.append(c)
    if not result:
        result.append(GENRE_CATEGORIES[-1])
    return result


def get_movie_category(genres_list: list) -> dict:
    """Tương thích ngược — trả về category ưu tiên cao nhất."""
    return get_movie_categories(genres_list)[0]


POSTER_PALETTES = [
    ("#7C3AED", "#312E81", "#A78BFA"),
    ("#312E81", "#7C3AED", "#C4B5FD"),
    ("#5B21B6", "#1E1B4B", "#A78BFA"),
    ("#4C1D95", "#312E81", "#DDD6FE"),
    ("#6D28D9", "#2E1065", "#A78BFA"),
    ("#4338CA", "#1E1B4B", "#C4B5FD"),
    ("#7E22CE", "#312E81", "#E9D5FF"),
    ("#312E81", "#4C1D95", "#A78BFA"),
]


def decorate_movie(d: dict) -> dict:
    title = d.get("title") or ""
    d["title"] = title
    d["clean_title"] = clean_title(title) or title or "Untitled"
    d["year"] = parse_year(title)
    genres = d.get("genres") or ""
    d["genres"] = genres
    g_list = [g for g in genres.split("|") if g]
    d["genres_list"] = g_list
    d["genres_vn"] = [GENRE_VN.get(g, g) for g in g_list]
    if not d["genres_vn"]:
        d["genres_vn"] = ["Chưa phân loại"]
    d["categories"] = get_movie_categories(g_list)
    d["category_names"] = [c["name"] for c in d["categories"]]
    d["category_vns"] = [c["vn"] for c in d["categories"]]

    avg = float(d.get("average_rating") or 0)
    d["average_rating"] = avg
    d["rating10"] = round(avg * 2, 1) if avg > 0 else 0.0
    d["rating_count"] = int(float(d.get("rating_count") or 0))

    rc = d["rating_count"]
    d["behavior_pct"] = min(100, int(round(rc / 500 * 100))) if rc else 0

    mid = int(d.get("movie_id") or 0)
    poster_path = POSTER_PATHS.get(mid)
    backdrop_path = BACKDROP_PATHS.get(mid)
    d["poster_url"] = f"{TMDB_W500}{poster_path}" if poster_path else None
    d["backdrop_url"] = f"{TMDB_ORIG}{backdrop_path}" if backdrop_path else None
    d["has_image"] = bool(poster_path)

    p_bg1, p_bg2, p_accent = POSTER_PALETTES[mid % len(POSTER_PALETTES)]
    d["poster_bg1"] = p_bg1
    d["poster_bg2"] = p_bg2
    d["poster_accent"] = p_accent

    d["duration_minutes"] = get_runtime_minutes(mid)
    d["duration_label"] = format_duration(d["duration_minutes"])

    d["synopsis"] = SYNOPSIS_BY_ID.get(mid) or (
        f"{d['clean_title']} ({d['year'] or 'N/A'}) là phim "
        f"{', '.join(d['genres_vn'])}, đạt "
        f"{avg:.2f}/5 từ {d['rating_count']:,} lượt đánh giá trên MovieLens."
    )
    d.setdefault("tags", [])
    d.setdefault("imdb_id", None)
    d.setdefault("tmdb_id", None)
    words = [w for w in re.findall(r"[A-Za-z0-9]+", d["clean_title"]) if w]
    d["poster_initials"] = "".join(w[0].upper() for w in words[:2]) or "K"
    d["primary_genre_vn"] = d["genres_vn"][0] if d["genres_vn"] else "Phim"
    return d


def enrich_fallback_movie(store: dict, movie_id: int):
    m = store["movies"].get(int(movie_id))
    if not m:
        return None
    link = store["links"].get(int(movie_id)) or {}
    d = {
        "movie_id": int(movie_id),
        "title": m.get("title") or "",
        "genres": m.get("genres") or "",
        "average_rating": m.get("average_rating") or 0,
        "rating_count": m.get("rating_count") or 0,
        "imdb_id": link.get("imdb_id"),
        "tmdb_id": link.get("tmdb_id"),
        "tags": store["tags"].get(int(movie_id), []),
    }
    return decorate_movie(d)


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt.encode("utf-8"), 120_000
    )
    return f"{salt}${dk.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        salt, hexhash = stored.split("$", 1)
        dk = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), salt.encode("utf-8"), 120_000
        )
        return hmac.compare_digest(dk.hex(), hexhash)
    except Exception:
        return False


def make_session_token(user_id: int, username: str) -> str:
    payload = f"{user_id}:{username}"
    sig = hmac.new(SESSION_SECRET, payload.encode("utf-8"), hashlib.sha256).hexdigest()
    raw = f"{payload}:{sig}".encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def parse_session_token(token: str):
    try:
        pad = "=" * (-len(token) % 4)
        raw = base64.urlsafe_b64decode(token + pad).decode("utf-8")
        user_id_s, username, sig = raw.rsplit(":", 2)
        payload = f"{user_id_s}:{username}"
        expected = hmac.new(
            SESSION_SECRET, payload.encode("utf-8"), hashlib.sha256
        ).hexdigest()
        if not hmac.compare_digest(sig, expected):
            return None
        return {"user_id": int(user_id_s), "username": username}
    except Exception:
        return None


# ============================================================================
# FILE USER STORE
# ============================================================================

def _read_user_store_unlocked() -> dict:
    if USER_STORE_FILE.exists():
        try:
            data = json.loads(USER_STORE_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                data.setdefault("next_user_id", 1)
                data.setdefault("users", {})
                data.setdefault("favorites", {})
                return data
        except Exception:
            pass
    return {"next_user_id": 1, "users": {}, "favorites": {}}


def _write_user_store_unlocked(data: dict) -> None:
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        tmp = USER_STORE_FILE.with_suffix(".tmp")
        tmp.write_text(
            json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        tmp.replace(USER_STORE_FILE)
    except Exception as exc:
        print(f"[MovieMatch] WARN: save user store failed: {exc}")


def file_create_user(username: str, password_hash: str):
    with _user_file_lock:
        data = _read_user_store_unlocked()
        key = username.strip().lower()
        if key in data["users"]:
            return None, "Tên đăng nhập đã tồn tại."
        uid = int(data.get("next_user_id", 1))
        data["next_user_id"] = uid + 1
        user = {
            "user_id": uid,
            "username": username.strip(),
            "password_hash": password_hash,
            "created_at": datetime.utcnow().strftime("%Y-%m-%d"),
        }
        data["users"][key] = user
        data["favorites"].setdefault(key, [])
        _write_user_store_unlocked(data)
        return dict(user), None


def file_get_user_by_username(username: str):
    with _user_file_lock:
        data = _read_user_store_unlocked()
        u = data["users"].get(username.strip().lower())
        return dict(u) if u else None


def file_get_user_by_id(user_id: int):
    with _user_file_lock:
        data = _read_user_store_unlocked()
        for u in data["users"].values():
            if int(u.get("user_id", -1)) == int(user_id):
                return dict(u)
        return None


def file_change_password(user_id: int, new_hash: str) -> bool:
    with _user_file_lock:
        data = _read_user_store_unlocked()
        for u in data["users"].values():
            if int(u.get("user_id", -1)) == int(user_id):
                u["password_hash"] = new_hash
                _write_user_store_unlocked(data)
                return True
        return False


def file_delete_user(user_id: int) -> bool:
    with _user_file_lock:
        data = _read_user_store_unlocked()
        target_key = None
        for key, u in data["users"].items():
            if int(u.get("user_id", -1)) == int(user_id):
                target_key = key
                break
        if not target_key:
            return False
        data["users"].pop(target_key, None)
        data["favorites"].pop(target_key, None)
        _write_user_store_unlocked(data)
        return True


def file_get_favorites(username: str) -> list:
    with _user_file_lock:
        data = _read_user_store_unlocked()
        key = username.strip().lower()
        return [int(x) for x in data["favorites"].get(key, [])]


def file_toggle_favorite(user_id: int, username: str, movie_id: int):
    with _user_file_lock:
        data = _read_user_store_unlocked()
        key = username.strip().lower()
        if key not in data["users"]:
            return False, 0
        favs = [int(x) for x in data["favorites"].get(key, [])]
        mid = int(movie_id)
        if mid in favs:
            favs = [x for x in favs if x != mid]
            favorited = False
        else:
            favs.append(mid)
            favorited = True
        data["favorites"][key] = favs
        _write_user_store_unlocked(data)
        return favorited, len(favs)


# ============================================================================
# SCHEMA
# ============================================================================

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS movies (
    movie_id       INTEGER PRIMARY KEY,
    title          TEXT NOT NULL,
    genres         TEXT NOT NULL DEFAULT '',
    average_rating FLOAT NOT NULL DEFAULT 0,
    rating_count   INTEGER NOT NULL DEFAULT 0,
    CHECK (average_rating >= 0 AND average_rating <= 5),
    CHECK (rating_count >= 0)
);

CREATE TABLE IF NOT EXISTS movie_links (
    movie_id INTEGER PRIMARY KEY
        REFERENCES movies(movie_id) ON DELETE CASCADE,
    imdb_id  TEXT,
    tmdb_id  INTEGER
);

CREATE TABLE IF NOT EXISTS movie_tags (
    movie_id  INTEGER NOT NULL
        REFERENCES movies(movie_id) ON DELETE CASCADE,
    tag       TEXT NOT NULL,
    tag_count INTEGER NOT NULL DEFAULT 1,
    PRIMARY KEY (movie_id, tag),
    CHECK (tag_count >= 1)
);

CREATE TABLE IF NOT EXISTS movie_similarities (
    movie_id          INTEGER NOT NULL
        REFERENCES movies(movie_id) ON DELETE CASCADE,
    similar_movie_id  INTEGER NOT NULL
        REFERENCES movies(movie_id) ON DELETE CASCADE,
    similarity        FLOAT NOT NULL,
    common_raters     SMALLINT NOT NULL,
    rank              SMALLINT NOT NULL,
    PRIMARY KEY (movie_id, similar_movie_id),
    CHECK (movie_id <> similar_movie_id),
    CHECK (similarity >= -1 AND similarity <= 1),
    CHECK (common_raters >= 0),
    CHECK (rank >= 1)
);

CREATE TABLE IF NOT EXISTS app_users (
    user_id       SERIAL PRIMARY KEY,
    username      TEXT UNIQUE NOT NULL,
    password_hash TEXT NOT NULL,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS user_favorites (
    user_id    INTEGER NOT NULL REFERENCES app_users(user_id) ON DELETE CASCADE,
    movie_id   INTEGER NOT NULL REFERENCES movies(movie_id) ON DELETE CASCADE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (user_id, movie_id)
);

CREATE INDEX IF NOT EXISTS idx_movies_lower_title
    ON movies (LOWER(title));
CREATE UNIQUE INDEX IF NOT EXISTS idx_similarity_movie_rank
    ON movie_similarities (movie_id, rank);
CREATE INDEX IF NOT EXISTS idx_tags_movie_count
    ON movie_tags (movie_id, tag_count DESC);
CREATE INDEX IF NOT EXISTS idx_user_favorites_user
    ON user_favorites (user_id);
"""


# ============================================================================
# BUILD / LOAD / HELP
# ============================================================================

def build_pipeline() -> None:
    import numpy as np
    import pandas as pd
    from scipy.sparse import csr_matrix
    from sklearn.neighbors import NearestNeighbors

    for path in (MOVIES_SOURCE, RATINGS_SOURCE, LINKS_SOURCE, TAGS_SOURCE):
        if not path.exists():
            raise FileNotFoundError(
                f"Missing source data: {path}\n"
                f"Download ml-latest-small from "
                f"https://grouplens.org/datasets/movielens/"
            )

    DATA_DIR.mkdir(parents=True, exist_ok=True)

    movies = pd.read_csv(
        MOVIES_SOURCE,
        usecols=["movieId", "title", "genres"],
        dtype={"movieId": "int32", "title": "string", "genres": "string"},
    )
    ratings = pd.read_csv(
        RATINGS_SOURCE,
        usecols=["userId", "movieId", "rating"],
        dtype={"userId": "int32", "movieId": "int32", "rating": "float32"},
    )
    links = pd.read_csv(
        LINKS_SOURCE,
        usecols=["movieId", "imdbId", "tmdbId"],
        dtype={"movieId": "int32", "imdbId": "string", "tmdbId": "Int64"},
    ).rename(columns={"movieId": "movie_id", "imdbId": "imdb_id", "tmdbId": "tmdb_id"})
    tags = pd.read_csv(
        TAGS_SOURCE,
        usecols=["movieId", "tag"],
        dtype={"movieId": "int32", "tag": "string"},
    ).rename(columns={"movieId": "movie_id"})
    tags = tags.dropna(subset=["tag"])
    tags = tags[tags["tag"].str.len() > 0].copy()

    stats = (
        ratings.groupby("movieId", as_index=False)["rating"]
        .agg(average_rating="mean", rating_count="count")
    )
    movie_table = movies.merge(stats, on="movieId", how="left")
    movie_table["average_rating"] = movie_table["average_rating"].fillna(0).round(4)
    movie_table["rating_count"] = movie_table["rating_count"].fillna(0).astype("int32")
    movie_table = movie_table.rename(columns={"movieId": "movie_id"})

    valid_movie_ids = set(movie_table["movie_id"].tolist())
    links = links[links["movie_id"].isin(valid_movie_ids)].copy()
    links["imdb_id"] = links["imdb_id"].where(
        links["imdb_id"].notna() & (links["imdb_id"] != ""), other=None
    )
    links = links.reset_index(drop=True)

    tags = tags[tags["movie_id"].isin(valid_movie_ids)].copy()
    tags_agg = (
        tags.groupby(["movie_id", "tag"], as_index=False)
        .size()
        .rename(columns={"size": "tag_count"})
    )
    tags_agg = tags_agg.sort_values(
        ["movie_id", "tag_count"], ascending=[True, False]
    )
    tags_agg = tags_agg.groupby("movie_id", group_keys=False).head(MAX_TAGS_PER_MOVIE)
    tags_agg = tags_agg.reset_index(drop=True)

    counts = ratings.groupby("movieId").size()
    valid_ids = counts[counts >= MIN_RATINGS_PER_MOVIE].index
    filtered = ratings[ratings["movieId"].isin(valid_ids)].copy()

    user_means = filtered.groupby("userId")["rating"].transform("mean")
    filtered["centered"] = (filtered["rating"] - user_means).astype("float32")

    movie_codes, movie_ids = pd.factorize(filtered["movieId"], sort=True)
    user_codes, _ = pd.factorize(filtered["userId"], sort=True)

    matrix = csr_matrix(
        (filtered["centered"].to_numpy(), (movie_codes, user_codes)),
        shape=(len(movie_ids), int(user_codes.max()) + 1),
        dtype=np.float32,
    )
    observed = csr_matrix(
        (np.ones(len(filtered), dtype=np.int16), (movie_codes, user_codes)),
        shape=matrix.shape,
        dtype=np.int16,
    )
    movie_ids_array = movie_ids.to_numpy(dtype=np.int32)

    n_neighbors = min(CANDIDATE_K + 1, matrix.shape[0])
    model = NearestNeighbors(
        metric="cosine", algorithm="brute",
        n_neighbors=n_neighbors, n_jobs=-1,
    )
    model.fit(matrix)
    distances, neighbor_indices = model.kneighbors(matrix)

    rows = []
    for source_index, source_movie_id in enumerate(movie_ids_array):
        candidates = []
        for distance, target_index in zip(
            distances[source_index], neighbor_indices[source_index]
        ):
            target_movie_id = int(movie_ids_array[target_index])
            if target_movie_id == int(source_movie_id):
                continue
            common = int(
                observed[source_index].multiply(observed[target_index]).sum()
            )
            if common < MIN_COMMON_RATERS:
                continue
            raw = 1.0 - float(distance)
            if not np.isfinite(raw) or raw <= 0:
                continue
            weight = min(common / SIGNIFICANCE_THRESHOLD, 1.0)
            candidates.append((target_movie_id, raw * weight, common))
        candidates.sort(key=lambda t: (t[1], t[2]), reverse=True)
        for rank, (target_movie_id, similarity, common) in enumerate(
            candidates[:FINAL_K], start=1
        ):
            rows.append({
                "movie_id": int(source_movie_id),
                "similar_movie_id": target_movie_id,
                "similarity": round(similarity, 6),
                "common_raters": common,
                "rank": rank,
            })

    similarity_table = pd.DataFrame(rows)

    movie_table.to_csv(MOVIES_READY, index=False)
    similarity_table.to_csv(SIMILARITIES_READY, index=False)
    links.to_csv(LINKS_READY, index=False)
    tags_agg.to_csv(TAGS_READY, index=False)

    print(f"Movies:       {len(movie_table):>8,} -> {MOVIES_READY}")
    print(f"Similarities: {len(similarity_table):>8,} -> {SIMILARITIES_READY}")
    print(f"Links:        {len(links):>8,} -> {LINKS_READY}")
    print(f"Tags:         {len(tags_agg):>8,} -> {TAGS_READY}")


def load_db() -> None:
    import psycopg
    for path in (MOVIES_READY, SIMILARITIES_READY, LINKS_READY, TAGS_READY):
        if not path.exists():
            raise FileNotFoundError(
                f"Missing ready data: {path}\n"
                f"Run: python {Path(__file__).name} build"
            )
    pg_url = DATABASE_URL.replace("postgresql+psycopg://", "postgresql://", 1)
    with psycopg.connect(pg_url) as conn:
        with conn.cursor() as cur:
            for statement in SCHEMA_SQL.split(";"):
                statement = statement.strip()
                if statement:
                    cur.execute(statement)
            cur.execute(
                "TRUNCATE user_favorites, movie_tags, movie_links, "
                "movie_similarities, movies;"
            )
            with cur.copy(
                "COPY movies (movie_id, title, genres, average_rating, rating_count) "
                "FROM STDIN WITH (FORMAT CSV, HEADER TRUE)"
            ) as copy:
                with MOVIES_READY.open("r", encoding="utf-8") as src:
                    while chunk := src.read(1024 * 1024):
                        copy.write(chunk)
            with cur.copy(
                "COPY movie_links (movie_id, imdb_id, tmdb_id) "
                "FROM STDIN WITH (FORMAT CSV, HEADER TRUE)"
            ) as copy:
                with LINKS_READY.open("r", encoding="utf-8") as src:
                    while chunk := src.read(1024 * 1024):
                        copy.write(chunk)
            with cur.copy(
                "COPY movie_tags (movie_id, tag, tag_count) "
                "FROM STDIN WITH (FORMAT CSV, HEADER TRUE)"
            ) as copy:
                with TAGS_READY.open("r", encoding="utf-8") as src:
                    while chunk := src.read(1024 * 1024):
                        copy.write(chunk)
            with cur.copy(
                "COPY movie_similarities "
                "(movie_id, similar_movie_id, similarity, common_raters, rank) "
                "FROM STDIN WITH (FORMAT CSV, HEADER TRUE)"
            ) as copy:
                with SIMILARITIES_READY.open("r", encoding="utf-8") as src:
                    while chunk := src.read(1024 * 1024):
                        copy.write(chunk)
            for t in ("movies", "movie_links", "movie_tags", "movie_similarities"):
                cur.execute(f"ANALYZE {t};")
            cur.execute("SELECT COUNT(*) FROM movies;")
            movie_count = cur.fetchone()[0]
            cur.execute("SELECT COUNT(*) FROM movie_similarities;")
            similarity_count = cur.fetchone()[0]
        conn.commit()
    print(f"Loaded {movie_count:,} movies, {similarity_count:,} similarity rows.")


def print_setup_help() -> None:
    print("KRYZON MovieMatch — setup guide")
    print("=" * 70)
    print(f"  export DATABASE_URL='{DEFAULT_DATABASE_URL}'")
    print("  python moviematch.py build")
    print("  python moviematch.py load")
    print("  python moviematch.py serve")


# ============================================================================
# LAZY PURE-PYTHON SIMILARITY + FALLBACK STORE
# ============================================================================

def lazy_similar_for_movie(store: dict, movie_id: int, limit: int = 20) -> list:
    movie_id = int(movie_id)
    cached = store["similarities"].get(movie_id)
    if cached is not None and cached:
        return cached[:limit]

    rd = store.get("rating_data")
    if not rd:
        return []
    valid = rd["valid_movies"]
    if movie_id not in valid:
        return []
    cm = rd["centered_by_movie"].get(movie_id)
    if not cm:
        return []

    uc = rd["user_centered"]
    norms = rd["norms"]
    n1 = norms.get(movie_id, 0.0)
    if n1 <= 0:
        return []

    dot = defaultdict(float)
    common = defaultdict(int)
    for uid, r_c in cm.items():
        umap = uc.get(uid)
        if not umap:
            continue
        for other_mid, other_c in umap.items():
            if other_mid == movie_id or other_mid not in valid:
                continue
            dot[other_mid] += r_c * other_c
            common[other_mid] += 1

    candidates = []
    for other_mid, dval in dot.items():
        c = common[other_mid]
        if c < MIN_COMMON_RATERS:
            continue
        n2 = norms.get(other_mid, 0.0)
        if n2 <= 0:
            continue
        cos = dval / (n1 * n2)
        if not math.isfinite(cos):
            continue
        weight = min(c / SIGNIFICANCE_THRESHOLD, 1.0)
        final = cos * weight
        if final <= 0:
            continue
        candidates.append((int(other_mid), float(final), int(c)))

    candidates.sort(key=lambda t: (t[1], t[2]), reverse=True)
    rows = []
    for rank, (other_mid, sim, c) in enumerate(candidates[:limit], start=1):
        rows.append({
            "movie_id": other_mid,
            "similar_movie_id": other_mid,
            "similarity": round(sim, 6),
            "common_raters": c,
            "rank": rank,
        })
    store["similarities"][movie_id] = rows
    return rows


def _prepare_movie_metadata(movies_by_id: dict) -> None:
    for m in movies_by_id.values():
        title = m.get("title") or ""
        m["_title_lower"] = title.lower()
        m["_year"] = parse_year(title)
        m["_clean_title"] = clean_title(title)
        g_list = [g for g in (m.get("genres") or "").split("|") if g]
        m["_genres_list"] = g_list
        cats = get_movie_categories(g_list)
        m["_categories"] = cats
        m["_category_slugs"] = {c["slug"] for c in cats}


def _load_ratings_data_into_store(store: dict) -> None:
    if not RATINGS_SOURCE.exists():
        return
    user_ratings = defaultdict(dict)
    movie_counts = defaultdict(int)
    sums = defaultdict(float)
    try:
        with RATINGS_SOURCE.open("r", encoding="utf-8", newline="") as f:
            for row in csv.DictReader(f):
                try:
                    uid = int(row["userId"])
                    mid = int(row["movieId"])
                    rating = float(row["rating"])
                except Exception:
                    continue
                if mid not in store["movies"]:
                    continue
                user_ratings[uid][mid] = rating
                movie_counts[mid] += 1
                sums[mid] += rating
    except Exception as exc:
        print(f"[MovieMatch] WARN: read ratings.csv failed: {exc}")
        return

    for mid, cnt in movie_counts.items():
        if mid in store["movies"] and cnt > 0:
            store["movies"][mid]["rating_count"] = cnt
            store["movies"][mid]["average_rating"] = round(sums[mid] / cnt, 4)

    valid_movies = {
        mid for mid, cnt in movie_counts.items() if cnt >= MIN_RATINGS_PER_MOVIE
    }
    user_means = {
        uid: sum(r.values()) / len(r.values())
        for uid, r in user_ratings.items() if r
    }
    user_centered = {}
    centered_by_movie = {mid: {} for mid in valid_movies}
    for uid, rmap in user_ratings.items():
        mean = user_means.get(uid, 0.0)
        uc = {}
        for mid, rating in rmap.items():
            if mid not in valid_movies:
                continue
            c = rating - mean
            uc[mid] = c
            centered_by_movie[mid][uid] = c
        if uc:
            user_centered[uid] = uc

    norms = {}
    for mid, umap in centered_by_movie.items():
        sq = sum(v * v for v in umap.values())
        norms[mid] = math.sqrt(sq) if sq > 0 else 0.0

    store["rating_data"] = {
        "user_centered": user_centered,
        "centered_by_movie": centered_by_movie,
        "norms": norms,
        "valid_movies": valid_movies,
        "movie_counts": dict(movie_counts),
    }
    print(
        f"[MovieMatch] INFO: Built rating structures: "
        f"{len(user_centered):,} users, {len(valid_movies):,} valid movies."
    )


def _load_movies_from_source() -> dict:
    result = {}
    if not MOVIES_SOURCE.exists():
        print(f"[MovieMatch] WARN: movies.csv not found: {MOVIES_SOURCE}")
        return result
    try:
        with MOVIES_SOURCE.open("r", encoding="utf-8", newline="") as f:
            for row in csv.DictReader(f):
                try:
                    mid = int(row["movieId"])
                except Exception:
                    continue
                result[mid] = {
                    "movie_id": mid,
                    "title": row.get("title") or "",
                    "genres": row.get("genres") or "",
                    "average_rating": 0.0,
                    "rating_count": 0,
                }
    except Exception as exc:
        print(f"[MovieMatch] WARN: read movies.csv failed: {exc}")
    return result


def _load_links_from_source() -> dict:
    result = {}
    if not LINKS_SOURCE.exists():
        return result
    try:
        with LINKS_SOURCE.open("r", encoding="utf-8", newline="") as f:
            for row in csv.DictReader(f):
                try:
                    mid = int(row["movieId"])
                except Exception:
                    continue
                imdb = (row.get("imdbId") or "").strip() or None
                if imdb and imdb.lower() in ("nan", "none"):
                    imdb = None
                tmdb_raw = (row.get("tmdbId") or "").strip()
                tmdb = None
                if tmdb_raw and tmdb_raw.lower() not in ("nan", "none"):
                    try:
                        tmdb = int(float(tmdb_raw))
                    except Exception:
                        tmdb = None
                result[mid] = {"imdb_id": imdb, "tmdb_id": tmdb}
    except Exception as exc:
        print(f"[MovieMatch] WARN: read links.csv failed: {exc}")
    return result


def _load_tags_from_source() -> dict:
    result = {}
    if not TAGS_SOURCE.exists():
        return result
    try:
        tag_counts = {}
        with TAGS_SOURCE.open("r", encoding="utf-8", newline="") as f:
            for row in csv.DictReader(f):
                try:
                    mid = int(row["movieId"])
                except Exception:
                    continue
                tag = (row.get("tag") or "").strip()
                if not tag:
                    continue
                tag_counts.setdefault(mid, {})
                tag_counts[mid][tag] = tag_counts[mid].get(tag, 0) + 1
        for mid, tc in tag_counts.items():
            top = sorted(tc.items(), key=lambda kv: kv[1], reverse=True)[:MAX_TAGS_PER_MOVIE]
            result[mid] = [t for t, _ in top]
    except Exception as exc:
        print(f"[MovieMatch] WARN: read tags.csv failed: {exc}")
    return result


def build_fallback_store() -> dict:
    movies_by_id = {}
    links_by_id = {}
    tags_by_id = {}
    similar_by_id = {}

    try:
        if MOVIES_READY.exists():
            with MOVIES_READY.open("r", encoding="utf-8", newline="") as f:
                for row in csv.DictReader(f):
                    try:
                        mid = int(row["movie_id"])
                    except Exception:
                        continue
                    movies_by_id[mid] = {
                        "movie_id": mid,
                        "title": row.get("title") or "",
                        "genres": row.get("genres") or "",
                        "average_rating": float(row.get("average_rating") or 0),
                        "rating_count": int(float(row.get("rating_count") or 0)),
                    }
        if LINKS_READY.exists():
            with LINKS_READY.open("r", encoding="utf-8", newline="") as f:
                for row in csv.DictReader(f):
                    try:
                        mid = int(row["movie_id"])
                    except Exception:
                        continue
                    imdb = row.get("imdb_id") or None
                    if isinstance(imdb, str) and imdb.strip().lower() in ("", "nan", "none"):
                        imdb = None
                    tmdb_raw = row.get("tmdb_id")
                    tmdb = None
                    if tmdb_raw not in (None, "", "nan", "None"):
                        try:
                            tmdb = int(float(tmdb_raw))
                        except Exception:
                            tmdb = None
                    links_by_id[mid] = {"imdb_id": imdb, "tmdb_id": tmdb}
        if TAGS_READY.exists():
            with TAGS_READY.open("r", encoding="utf-8", newline="") as f:
                for row in csv.DictReader(f):
                    try:
                        mid = int(row["movie_id"])
                    except Exception:
                        continue
                    tag = (row.get("tag") or "").strip()
                    if tag:
                        tags_by_id.setdefault(mid, []).append(tag)
        if SIMILARITIES_READY.exists():
            with SIMILARITIES_READY.open("r", encoding="utf-8", newline="") as f:
                for row in csv.DictReader(f):
                    try:
                        mid = int(row["movie_id"])
                        smid = int(row["similar_movie_id"])
                        sim = float(row["similarity"])
                        common = int(float(row["common_raters"]))
                        rank = int(float(row["rank"]))
                    except Exception:
                        continue
                    similar_by_id.setdefault(mid, []).append({
                        "movie_id": smid,
                        "similar_movie_id": smid,
                        "similarity": sim,
                        "common_raters": common,
                        "rank": rank,
                    })
            for mid in similar_by_id:
                similar_by_id[mid].sort(key=lambda r: r["rank"])
    except Exception as exc:
        print(f"[MovieMatch] WARN: ready-CSV fallback load failed: {exc}")

    source_movies = _load_movies_from_source()
    if source_movies and len(source_movies) > len(movies_by_id):
        print(f"[MovieMatch] INFO: nạp lại {len(source_movies):,} phim từ movies.csv.")
        movies_by_id = source_movies

    source_links = _load_links_from_source()
    if source_links and len(source_links) > len(links_by_id):
        print(f"[MovieMatch] INFO: nạp lại {len(source_links):,} links từ links.csv.")
        links_by_id = source_links

    source_tags = _load_tags_from_source()
    if source_tags and len(source_tags) > len(tags_by_id):
        print(f"[MovieMatch] INFO: nạp lại tags cho {len(source_tags):,} phim.")
        tags_by_id = source_tags

    store = {
        "movies": movies_by_id,
        "links": links_by_id,
        "tags": tags_by_id,
        "similarities": similar_by_id,
        "rating_data": None,
    }

    if RATINGS_SOURCE.exists() and movies_by_id:
        _load_ratings_data_into_store(store)

    _prepare_movie_metadata(movies_by_id)
    total_movies = len(movies_by_id)

    cat_counts = defaultdict(int)
    for m in movies_by_id.values():
        for slug in (m.get("_category_slugs") or set()):
            cat_counts[slug] += 1
    total_labels = sum(cat_counts.values())

    print(f"[MovieMatch] INFO: Fallback store: {total_movies:,} movies")
    print(f"[MovieMatch] INFO: Tổng số phim unique (union 12 thể loại) = {total_movies:,}")
    print(f"[MovieMatch] INFO: Tổng lượt phân loại (multi-label) = {total_labels:,}")

    mismatches = []
    for slug, exp in EXPECTED_COUNTS.items():
        got = cat_counts.get(slug, 0)
        if got != exp:
            mismatches.append(f"{slug}: {got} (kỳ vọng {exp})")
    if mismatches:
        print("[MovieMatch] WARN: Số phim theo thể loại lệch kỳ vọng:")
        for line in mismatches:
            print(f"    - {line}")
    else:
        print("[MovieMatch] INFO: ✓ Cả 12 thể loại khớp đúng bảng Excel (multi-label = 21.037).")

    if total_movies == 9742:
        print("[MovieMatch] INFO: ✓ Đúng 9.742 phim unique từ MovieLens Latest Small.")
    elif total_movies > 0:
        print(f"[MovieMatch] WARN: Có {total_movies:,} phim, không phải 9.742.")
    return store


# ============================================================================
# WEB APP
# ============================================================================

def create_app():
    from fastapi import Depends, FastAPI, Form, Query, Request
    from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
    from jinja2 import DictLoader, Environment
    from sqlalchemy import bindparam, create_engine, text
    from sqlalchemy.exc import IntegrityError
    from sqlalchemy.orm import sessionmaker

    def _count_csv_movies() -> int:
        if not MOVIES_SOURCE.exists():
            return 0
        try:
            with MOVIES_SOURCE.open("r", encoding="utf-8", newline="") as f:
                return sum(1 for _ in csv.DictReader(f))
        except Exception as exc:
            print(f"[MovieMatch] WARN: count movies.csv failed: {exc}")
            return 0

    csv_movie_count = _count_csv_movies()
    RUNTIME["csv_movie_count"] = csv_movie_count
    print(f"[MovieMatch] INFO: SOURCE_DIR = {SOURCE_DIR} "
          f"(movies.csv={csv_movie_count:,} phim)")

    engine_kwargs = {
        "pool_pre_ping": True, "pool_size": 2, "max_overflow": 1,
        "pool_timeout": 10, "pool_recycle": 300,
    }
    if DATABASE_URL.startswith("postgresql"):
        engine_kwargs["connect_args"] = {"connect_timeout": 5}
    engine = create_engine(DATABASE_URL, **engine_kwargs)

    SessionLocal = sessionmaker(
        bind=engine, autoflush=False, autocommit=False, expire_on_commit=False,
    )

    try:
        with engine.begin() as conn:
            for statement in SCHEMA_SQL.split(";"):
                statement = statement.strip()
                if statement:
                    conn.execute(text(statement))
        with engine.connect() as conn:
            cnt = conn.execute(text("SELECT COUNT(*) FROM movies")).scalar()
            scnt = conn.execute(text("SELECT COUNT(*) FROM movie_similarities")).scalar()
            RUNTIME["db_connected"] = True
            db_movie_count = int(cnt or 0)
            use_db = db_movie_count >= MIN_DB_MOVIES
            if use_db and csv_movie_count > 0 and db_movie_count < csv_movie_count:
                print(f"[MovieMatch] INFO: DB có {db_movie_count:,} < CSV {csv_movie_count:,} → ưu tiên CSV.")
                use_db = False
            RUNTIME["db_ready"] = use_db
            RUNTIME["db_similarities_ready"] = bool(scnt and int(scnt) > 0)
            print(
                f"[MovieMatch] INFO: DB movies={db_movie_count:,}, "
                f"CSV movies={csv_movie_count:,}, db_ready={use_db}"
            )
    except Exception as exc:
        print(f"[MovieMatch] WARN: DB/schema init failed: {exc}")
        RUNTIME["db_connected"] = False
        RUNTIME["db_ready"] = False
        RUNTIME["db_similarities_ready"] = False

    def ensure_store() -> dict:
        if RUNTIME["store"] is None:
            RUNTIME["store"] = build_fallback_store()
        return RUNTIME["store"]

    if not RUNTIME["db_ready"]:
        ensure_store()

    def get_db():
        db = SessionLocal()
        try:
            yield db
        finally:
            db.close()

    def safe_next(next_url):
        if not next_url:
            return "/"
        n = next_url.strip()
        if n.startswith("/") and not n.startswith("//"):
            return n
        return "/"

    def pagination_pages(page: int, total_pages: int) -> list:
        if total_pages <= 7:
            return list(range(1, total_pages + 1))
        pages = {1, total_pages, page - 1, page, page + 1}
        if page <= 3:
            pages.update([2, 3, 4])
        if page >= total_pages - 2:
            pages.update([total_pages - 3, total_pages - 2, total_pages - 1])
        clean = sorted(p for p in pages if 1 <= p <= total_pages)
        out, prev = [], 0
        for p in clean:
            if prev and p > prev + 1:
                out.append(None)
            out.append(p)
            prev = p
        return out

    def get_categories_cached(db) -> list:
        if RUNTIME["genres_cache"] is not None:
            return RUNTIME["genres_cache"]
        counts = {c["slug"]: 0 for c in GENRE_CATEGORIES}

        def _count_from_genre_str(g_str: str):
            g_list = [g for g in (g_str or "").split("|") if g]
            for cat in get_movie_categories(g_list):
                counts[cat["slug"]] = counts.get(cat["slug"], 0) + 1

        if RUNTIME["db_ready"] and db is not None:
            try:
                rows = db.execute(text("SELECT genres FROM movies")).scalars().all()
                for g_str in rows:
                    _count_from_genre_str(g_str)
                out = []
                for c in GENRE_CATEGORIES:
                    item = dict(c)
                    item["count"] = counts.get(c["slug"], 0)
                    item["url"] = c["slug"]
                    out.append(item)
                RUNTIME["genres_cache"] = out
                return out
            except Exception as exc:
                print(f"[MovieMatch] WARN: DB categories count failed: {exc}")

        store = ensure_store()
        for m in store["movies"].values():
            _count_from_genre_str(m.get("genres") or "")
        out = []
        for c in GENRE_CATEGORIES:
            item = dict(c)
            item["count"] = counts.get(c["slug"], 0)
            item["url"] = c["slug"]
            out.append(item)
        RUNTIME["genres_cache"] = out
        return out

    def get_nav_genres() -> list:
        return get_categories_cached(None)

    SQL_YEAR_EXPR = (
        r"COALESCE(CAST(substring(title from '\(([0-9]{4})\)') AS INTEGER), 0)"
    )
    SORT_SQL = {
        "rating_desc": "average_rating DESC, rating_count DESC, movie_id ASC",
        "count_desc": "rating_count DESC, average_rating DESC, movie_id ASC",
        "year_desc": f"{SQL_YEAR_EXPR} DESC, rating_count DESC, movie_id ASC",
        "year_asc": f"{SQL_YEAR_EXPR} ASC, rating_count DESC, movie_id ASC",
        "title_asc": "LOWER(title) ASC, movie_id ASC",
        "title_desc": "LOWER(title) DESC, movie_id ASC",
    }

    def add_genre_match_clause(tokens: list, params: dict, prefix: str) -> str:
        if not tokens:
            return "(1=0)"
        parts = []
        for i, tok in enumerate(tokens):
            k = f"{prefix}{i}"
            parts.append(
                f"(genres = :{k}e OR genres LIKE :{k}s OR genres LIKE :{k}b OR genres LIKE :{k}m)"
            )
            params[f"{k}e"] = tok
            params[f"{k}s"] = f"{tok}|%"
            params[f"{k}b"] = f"%|{tok}"
            params[f"{k}m"] = f"%|{tok}|%"
        return "(" + " OR ".join(parts) + ")"

    def add_category_clause(cat: dict, params: dict, prefix: str) -> str:
        if cat["slug"] == "documentary-other":
            union_clause = add_genre_match_clause(
                sorted(ALL_MATCHED_RAW_GENRES), params, prefix + "all"
            )
            return f"(genres = '' OR genres IS NULL OR NOT {union_clause})"
        return add_genre_match_clause(sorted(cat["match"]), params, prefix + "m")

    def fetch_tags_db(db, movie_ids: list) -> dict:
        if not movie_ids:
            return {}
        try:
            stmt = text(
                "SELECT movie_id, tag FROM movie_tags "
                "WHERE movie_id IN :ids ORDER BY movie_id ASC, tag_count DESC"
            ).bindparams(bindparam("ids", expanding=True))
            res = {}
            for row in db.execute(stmt, {"ids": list(movie_ids)}).mappings().all():
                mid = int(row["movie_id"])
                if len(res.setdefault(mid, [])) < MAX_TAGS_PER_MOVIE:
                    res[mid].append(row["tag"])
            return res
        except Exception as exc:
            print(f"[MovieMatch] WARN: fetch tags failed: {exc}")
            return {}

    def db_enrich_movies(db, rows) -> list:
        if not rows:
            return []
        ids = [int(r["movie_id"]) for r in rows]
        links_map = {}
        tags_map = fetch_tags_db(db, ids)
        try:
            stmt = text(
                "SELECT movie_id, imdb_id, tmdb_id FROM movie_links "
                "WHERE movie_id IN :ids"
            ).bindparams(bindparam("ids", expanding=True))
            for r in db.execute(stmt, {"ids": ids}).mappings().all():
                links_map[int(r["movie_id"])] = {
                    "imdb_id": r["imdb_id"], "tmdb_id": r["tmdb_id"],
                }
        except Exception as exc:
            print(f"[MovieMatch] WARN: fetch links failed: {exc}")
        out = []
        for r in rows:
            mid = int(r["movie_id"])
            link = links_map.get(mid, {})
            d = {
                "movie_id": mid,
                "title": r["title"] or "",
                "genres": r["genres"] or "",
                "average_rating": r["average_rating"] or 0,
                "rating_count": r["rating_count"] or 0,
                "imdb_id": link.get("imdb_id"),
                "tmdb_id": link.get("tmdb_id"),
                "tags": tags_map.get(mid, []),
            }
            out.append(decorate_movie(d))
        return out

    def fallback_list_movies(q: str, category_slug: str, sort: str, page: int, page_size: int):
        store = ensure_store()
        ql = (q or "").strip().lower()
        cat_slug = (category_slug or "").strip()
        if cat_slug and cat_slug not in CATEGORY_BY_SLUG:
            return [], 0
        filtered = []
        for m in store["movies"].values():
            if ql and ql not in (m.get("_title_lower") or ""):
                continue
            if cat_slug and cat_slug not in (m.get("_category_slugs") or set()):
                continue
            filtered.append(m)

        if sort == "rating_desc":
            filtered.sort(key=lambda m: (float(m.get("average_rating") or 0), int(m.get("rating_count") or 0)), reverse=True)
        elif sort == "year_desc":
            filtered.sort(key=lambda m: (int(m.get("_year") or 0), int(m.get("rating_count") or 0)), reverse=True)
        elif sort == "year_asc":
            filtered.sort(key=lambda m: (int(m.get("_year") or 9999), -int(m.get("rating_count") or 0)))
        elif sort == "title_asc":
            filtered.sort(key=lambda m: m.get("_title_lower") or "")
        elif sort == "title_desc":
            filtered.sort(key=lambda m: m.get("_title_lower") or "", reverse=True)
        else:
            filtered.sort(key=lambda m: (int(m.get("rating_count") or 0), float(m.get("average_rating") or 0)), reverse=True)

        total = len(filtered)
        start = (page - 1) * page_size
        page_rows = filtered[start:start + page_size]
        items = []
        for m in page_rows:
            item = enrich_fallback_movie(store, int(m["movie_id"]))
            if item:
                items.append(item)
        return items, total

    def list_movies_service(db, q: str = "", category_slug: str = "", sort: str = "count_desc", page: int = 1, page_size: int = 24):
        page = max(1, int(page))
        page_size = max(1, min(100, int(page_size)))
        if RUNTIME["db_ready"]:
            try:
                where = ["1=1"]
                params = {}
                if q and q.strip():
                    where.append("LOWER(title) LIKE LOWER(:pattern)")
                    params["pattern"] = f"%{q.strip()}%"
                if category_slug and category_slug.strip():
                    cat = CATEGORY_BY_SLUG.get(category_slug.strip())
                    if not cat:
                        return [], 0
                    where.append(add_category_clause(cat, params, "c"))
                where_sql = " AND ".join(where)
                order_sql = SORT_SQL.get(sort, SORT_SQL["count_desc"])

                count_sql = f"SELECT COUNT(*) FROM movies WHERE {where_sql}"
                total = int(db.execute(text(count_sql), dict(params)).scalar() or 0)
                select_sql = (
                    "SELECT movie_id, title, genres, average_rating, rating_count "
                    f"FROM movies WHERE {where_sql} ORDER BY {order_sql} "
                    "LIMIT :limit OFFSET :offset"
                )
                sel_params = dict(params)
                sel_params["limit"] = page_size
                sel_params["offset"] = (page - 1) * page_size
                rows = db.execute(text(select_sql), sel_params).mappings().all()
                return db_enrich_movies(db, rows), total
            except Exception as exc:
                print(f"[MovieMatch] WARN: DB list failed, fallback: {exc}")
        return fallback_list_movies(q, category_slug, sort, page, page_size)

    def get_movie_service(db, movie_id: int):
        movie_id = int(movie_id)
        if RUNTIME["db_ready"]:
            try:
                row = db.execute(
                    text(
                        "SELECT m.movie_id, m.title, m.genres, m.average_rating, "
                        "m.rating_count, l.imdb_id, l.tmdb_id "
                        "FROM movies m LEFT JOIN movie_links l "
                        "ON l.movie_id = m.movie_id WHERE m.movie_id = :id"
                    ),
                    {"id": movie_id},
                ).mappings().first()
                if not row:
                    return None
                tags_map = fetch_tags_db(db, [movie_id])
                d = {
                    "movie_id": int(row["movie_id"]),
                    "title": row["title"] or "",
                    "genres": row["genres"] or "",
                    "average_rating": row["average_rating"] or 0,
                    "rating_count": row["rating_count"] or 0,
                    "imdb_id": row["imdb_id"],
                    "tmdb_id": row["tmdb_id"],
                    "tags": tags_map.get(movie_id, []),
                }
                return decorate_movie(d)
            except Exception as exc:
                print(f"[MovieMatch] WARN: DB get movie failed, fallback: {exc}")
        store = ensure_store()
        return enrich_fallback_movie(store, movie_id)

    def fallback_get_similar(movie_id: int, limit: int = 20) -> list:
        store = ensure_store()
        sims = lazy_similar_for_movie(store, int(movie_id), limit)
        out = []
        for s in sims:
            target = enrich_fallback_movie(store, int(s["similar_movie_id"]))
            if not target:
                continue
            target["similarity"] = float(s.get("similarity") or 0)
            target["common_raters"] = int(s.get("common_raters") or 0)
            target["rank"] = int(s.get("rank") or 0)
            out.append(target)
        return out

    def get_similar_service(db, movie_id: int, limit: int = 20) -> list:
        movie_id = int(movie_id)
        if RUNTIME["db_ready"] and RUNTIME["db_similarities_ready"]:
            try:
                stmt = text(
                    "SELECT m.movie_id, m.title, m.genres, m.average_rating, "
                    "m.rating_count, s.similarity, s.common_raters, s.rank, "
                    "l.imdb_id, l.tmdb_id "
                    "FROM movie_similarities s "
                    "JOIN movies m ON m.movie_id = s.similar_movie_id "
                    "LEFT JOIN movie_links l ON l.movie_id = m.movie_id "
                    "WHERE s.movie_id = :id ORDER BY s.rank ASC LIMIT :limit"
                )
                rows = db.execute(stmt, {"id": movie_id, "limit": limit}).mappings().all()
                if rows:
                    ids = [int(r["movie_id"]) for r in rows]
                    tags_map = fetch_tags_db(db, ids)
                    out = []
                    for r in rows:
                        mid = int(r["movie_id"])
                        d = {
                            "movie_id": mid,
                            "title": r["title"] or "",
                            "genres": r["genres"] or "",
                            "average_rating": r["average_rating"] or 0,
                            "rating_count": r["rating_count"] or 0,
                            "imdb_id": r["imdb_id"],
                            "tmdb_id": r["tmdb_id"],
                            "tags": tags_map.get(mid, []),
                            "similarity": r["similarity"],
                            "common_raters": r["common_raters"],
                            "rank": r["rank"],
                        }
                        out.append(decorate_movie(d))
                    return out
            except Exception as exc:
                print(f"[MovieMatch] WARN: DB similar failed, fallback: {exc}")
        return fallback_get_similar(movie_id, limit)

    def get_movies_by_ids_service(db, ids: list) -> list:
        clean_ids = [int(i) for i in ids]
        if not clean_ids:
            return []
        if RUNTIME["db_ready"]:
            try:
                stmt = text(
                    "SELECT movie_id, title, genres, average_rating, rating_count "
                    "FROM movies WHERE movie_id IN :ids"
                ).bindparams(bindparam("ids", expanding=True))
                rows = db.execute(stmt, {"ids": clean_ids}).mappings().all()
                items = db_enrich_movies(db, rows)
                by_id = {int(m["movie_id"]): m for m in items}
                return [by_id[i] for i in clean_ids if i in by_id]
            except Exception as exc:
                print(f"[MovieMatch] WARN: DB get movies by ids failed: {exc}")
        store = ensure_store()
        out = []
        for mid in clean_ids:
            item = enrich_fallback_movie(store, mid)
            if item:
                out.append(item)
        return out

    def get_current_user(request: Request, db):
        token = request.cookies.get("mm_session")
        if not token:
            return None
        parsed = parse_session_token(token)
        if not parsed:
            return None
        if RUNTIME["db_ready"]:
            try:
                row = db.execute(
                    text(
                        "SELECT user_id, username, created_at FROM app_users "
                        "WHERE user_id = :uid AND LOWER(username) = LOWER(:u)"
                    ),
                    {"uid": parsed["user_id"], "u": parsed["username"]},
                ).mappings().first()
                if row:
                    return {
                        "user_id": int(row["user_id"]),
                        "username": row["username"],
                        "created_at": str(row["created_at"])[:10],
                        "source": "db",
                    }
            except Exception as exc:
                print(f"[MovieMatch] WARN: DB get_current_user failed: {exc}")
        u = file_get_user_by_id(parsed["user_id"])
        if u and u["username"].strip().lower() == parsed["username"].strip().lower():
            return {
                "user_id": int(u["user_id"]),
                "username": u["username"],
                "created_at": u.get("created_at", ""),
                "source": "file",
            }
        return None

    def authenticate_user(db, username: str, password: str):
        uname = username.strip()
        if RUNTIME["db_ready"]:
            try:
                row = db.execute(
                    text(
                        "SELECT user_id, username, password_hash, created_at "
                        "FROM app_users WHERE LOWER(username) = LOWER(:u)"
                    ),
                    {"u": uname},
                ).mappings().first()
                if row:
                    if verify_password(password, row["password_hash"]):
                        return {
                            "user_id": int(row["user_id"]),
                            "username": row["username"],
                            "created_at": str(row["created_at"])[:10],
                            "source": "db",
                        }
                    return None
            except Exception as exc:
                print(f"[MovieMatch] WARN: DB auth failed: {exc}")
        u = file_get_user_by_username(uname)
        if u and verify_password(password, u.get("password_hash", "")):
            return {
                "user_id": int(u["user_id"]),
                "username": u["username"],
                "created_at": u.get("created_at", ""),
                "source": "file",
            }
        return None

    def create_user_account(db, username: str, password: str):
        uname = username.strip()
        pw_hash = hash_password(password)
        if RUNTIME["db_ready"]:
            try:
                exists = db.execute(
                    text("SELECT 1 FROM app_users WHERE LOWER(username) = LOWER(:u)"),
                    {"u": uname},
                ).first()
                if exists:
                    return None, "Tên đăng nhập đã tồn tại."
                row = db.execute(
                    text(
                        "INSERT INTO app_users (username, password_hash) "
                        "VALUES (:u, :p) RETURNING user_id, username, created_at"
                    ),
                    {"u": uname, "p": pw_hash},
                ).mappings().first()
                db.commit()
                return {
                    "user_id": int(row["user_id"]),
                    "username": row["username"],
                    "created_at": str(row["created_at"])[:10],
                    "source": "db",
                }, None
            except IntegrityError:
                db.rollback()
                return None, "Tên đăng nhập đã tồn tại."
            except Exception as exc:
                db.rollback()
                print(f"[MovieMatch] WARN: DB create user failed, fallback file: {exc}")
        u, err = file_create_user(uname, pw_hash)
        if err:
            return None, err
        return {
            "user_id": int(u["user_id"]),
            "username": u["username"],
            "created_at": u.get("created_at", ""),
            "source": "file",
        }, None

    def change_password_service(db, user: dict, current_pw: str, new_pw: str):
        if user.get("source") == "db":
            try:
                row = db.execute(
                    text("SELECT password_hash FROM app_users WHERE user_id = :u"),
                    {"u": user["user_id"]},
                ).mappings().first()
                if not row or not verify_password(current_pw, row["password_hash"]):
                    return "Mật khẩu hiện tại không đúng."
                db.execute(
                    text("UPDATE app_users SET password_hash = :p WHERE user_id = :u"),
                    {"p": hash_password(new_pw), "u": user["user_id"]},
                )
                db.commit()
                return None
            except Exception as exc:
                db.rollback()
                print(f"[MovieMatch] WARN: DB change password failed: {exc}")
                return "Không thể đổi mật khẩu lúc này."
        u = file_get_user_by_id(user["user_id"])
        if not u or not verify_password(current_pw, u.get("password_hash", "")):
            return "Mật khẩu hiện tại không đúng."
        file_change_password(user["user_id"], hash_password(new_pw))
        return None

    def delete_account_service(db, user: dict, password: str):
        if user.get("source") == "db":
            try:
                row = db.execute(
                    text("SELECT password_hash FROM app_users WHERE user_id = :u"),
                    {"u": user["user_id"]},
                ).mappings().first()
                if not row or not verify_password(password, row["password_hash"]):
                    return "Mật khẩu xác nhận không đúng."
                db.execute(
                    text("DELETE FROM app_users WHERE user_id = :u"),
                    {"u": user["user_id"]},
                )
                db.commit()
                return None
            except Exception as exc:
                db.rollback()
                print(f"[MovieMatch] WARN: DB delete user failed: {exc}")
                return "Không thể xóa tài khoản lúc này."
        u = file_get_user_by_id(user["user_id"])
        if not u or not verify_password(password, u.get("password_hash", "")):
            return "Mật khẩu xác nhận không đúng."
        file_delete_user(user["user_id"])
        return None

    def get_favorite_ids_ordered(db, user: dict) -> list:
        if not user:
            return []
        if user.get("source") == "db":
            try:
                rows = db.execute(
                    text(
                        "SELECT movie_id FROM user_favorites WHERE user_id = :u "
                        "ORDER BY created_at DESC, movie_id DESC"
                    ),
                    {"u": user["user_id"]},
                ).scalars().all()
                return [int(x) for x in rows]
            except Exception as exc:
                print(f"[MovieMatch] WARN: DB favorites failed: {exc}")
                return []
        return list(reversed(file_get_favorites(user["username"])))

    def get_favorite_ids(db, user) -> set:
        return set(get_favorite_ids_ordered(db, user))

    def toggle_favorite_service(db, user: dict, movie_id: int):
        if user.get("source") == "db":
            try:
                mid = int(movie_id)
                uid = int(user["user_id"])
                exists = db.execute(
                    text("SELECT 1 FROM user_favorites WHERE user_id = :u AND movie_id = :m"),
                    {"u": uid, "m": mid},
                ).first()
                if exists:
                    db.execute(
                        text("DELETE FROM user_favorites WHERE user_id = :u AND movie_id = :m"),
                        {"u": uid, "m": mid},
                    )
                    favorited = False
                else:
                    db.execute(
                        text(
                            "INSERT INTO user_favorites (user_id, movie_id) "
                            "VALUES (:u, :m) ON CONFLICT DO NOTHING"
                        ),
                        {"u": uid, "m": mid},
                    )
                    favorited = True
                db.commit()
                cnt = int(
                    db.execute(
                        text("SELECT COUNT(*) FROM user_favorites WHERE user_id = :u"),
                        {"u": uid},
                    ).scalar() or 0
                )
                return favorited, cnt
            except Exception as exc:
                db.rollback()
                print(f"[MovieMatch] WARN: DB toggle favorite failed: {exc}")
                return False, 0
        return file_toggle_favorite(user["user_id"], user["username"], int(movie_id))

    # ====================================================================
    # TEMPLATES
    # ====================================================================

    BASE_HTML = r"""<!doctype html>
<html lang="vi" data-theme="light">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{% block title %}KRYZON — Purple Cinema{% endblock %}</title>
  <script>
    (function(){
      try{
        var t = localStorage.getItem('mm-theme') || 'light';
        if(t !== 'dark') t = 'light';
        document.documentElement.setAttribute('data-theme', t);
      }catch(e){}
    })();
  </script>
  <link rel="preconnect" href="https://fonts.googleapis.com">
  <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
  <link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&family=Poppins:wght@600;700;800&display=swap" rel="stylesheet">
  <style>
    :root{
      --white:#FFFFFF;
      --bg:#F5F3FF;
      --primary:#7C3AED;
      --light:#A78BFA;
      --dark:#312E81;
      --ink:#312E81;
      --muted:#5B568A;
      --border:rgba(49,46,129,.13);
      --surface:#FFFFFF;
      --surface-2:#F5F3FF;
      --surface-3:#EDE9FE;
      --footer-bg:#312E81;
      --footer-ink:#DDD6FE;
      --danger-bg:#FEF2F2;--danger-border:#FCA5A5;--danger-ink:#B91C1C;
      --success-bg:#ECFDF5;--success-border:#6EE7B7;--success-ink:#047857;
      --shadow-sm:0 4px 20px rgba(49,46,129,.06);
      --shadow-md:0 8px 24px rgba(49,46,129,.14);
      --shadow-lg:0 18px 50px rgba(49,46,129,.08);
      --hero-o1:rgba(49,46,129,.97);
      --hero-o2:rgba(49,46,129,.88);
      --hero-o3:rgba(124,58,237,.45);
      --hero-o4:rgba(49,46,129,.92);
    }
    [data-theme="dark"]{
      --bg:#0F0B2E;
      --primary:#8B5CF6;
      --light:#C4B5FD;
      --ink:#E9E3FF;
      --muted:#A5A0D6;
      --border:rgba(167,139,250,.22);
      --surface:#1A1740;
      --surface-2:#24224D;
      --surface-3:#2E2A5C;
      --footer-bg:#0A0820;
      --footer-ink:#A5A0D6;
      --danger-bg:#3B0A0A;--danger-border:#7F1D1D;--danger-ink:#FCA5A5;
      --success-bg:#052E1F;--success-border:#065F46;--success-ink:#6EE7B7;
      --shadow-sm:0 4px 20px rgba(0,0,0,.35);
      --shadow-md:0 8px 24px rgba(0,0,0,.45);
      --shadow-lg:0 18px 50px rgba(0,0,0,.5);
      --hero-o1:rgba(15,11,46,.97);
      --hero-o2:rgba(15,11,46,.88);
      --hero-o3:rgba(124,58,237,.55);
      --hero-o4:rgba(15,11,46,.94);
    }
    *{box-sizing:border-box;}
    html{scroll-behavior:smooth;}
    body{
      margin:0;font-family:Inter,system-ui,-apple-system,"Segoe UI",sans-serif;
      color:var(--ink);background:var(--bg);min-height:100vh;
      display:flex;flex-direction:column;transition:background .25s,color .25s;
    }
    a{color:inherit;}

    .site-header{
      position:sticky;top:0;z-index:60;background:var(--surface);
      border-bottom:1px solid var(--border);box-shadow:var(--shadow-sm);
      transition:background .25s,border-color .25s;
    }
    .header-inner{
      max-width:1320px;margin:0 auto;padding:16px 28px;
      display:flex;align-items:center;justify-content:space-between;gap:22px;
    }
    .brand{
      font-family:Poppins,Inter,sans-serif;font-size:26px;font-weight:800;
      letter-spacing:-.8px;text-decoration:none;color:var(--ink);
      display:inline-flex;align-items:center;gap:3px;flex-shrink:0;
    }
    .brand-dot{color:var(--primary);}
    .main-nav{display:flex;align-items:center;gap:24px;}
    .nav-link{
      color:var(--ink);text-decoration:none;font-size:13.5px;font-weight:600;
      transition:color .18s;white-space:nowrap;opacity:.85;
    }
    .nav-link:hover{color:var(--primary);opacity:1;}
    .nav-link.active{color:var(--primary);opacity:1;font-weight:700;}
    .nav-dropdown{position:relative;}
    .dropdown-menu{
      display:none;position:absolute;top:100%;left:0;min-width:280px;
      max-height:420px;overflow-y:auto;padding:10px;margin-top:10px;
      background:var(--surface);border:1px solid var(--border);
      border-radius:12px;box-shadow:var(--shadow-lg);z-index:100;
    }
    .nav-dropdown:hover .dropdown-menu{display:block;}
    .dropdown-menu a{
      display:flex;justify-content:space-between;gap:14px;padding:8px 10px;
      border-radius:8px;color:var(--ink);text-decoration:none;font-size:12.5px;font-weight:500;
    }
    .dropdown-menu a:hover{background:var(--surface-2);color:var(--primary);}
    .dropdown-menu small{color:var(--primary);font-weight:700;}

    .header-actions{display:flex;align-items:center;gap:12px;}
    .header-search{display:flex;align-items:center;}
    .header-search input{
      width:160px;padding:9px 11px;font-size:12px;color:var(--ink);
      background:var(--surface-2);border:1px solid var(--border);border-right:0;
      border-radius:8px 0 0 8px;outline:none;font-family:inherit;
    }
    .header-search input:focus{border-color:var(--primary);background:var(--surface);}
    .header-search button{
      padding:9px 11px;border:1px solid var(--border);
      border-radius:0 8px 8px 0;background:var(--surface-2);
      color:var(--primary);cursor:pointer;font-weight:700;
    }
    .header-search button:hover{background:var(--primary);color:var(--white);}

    .theme-toggle{
      width:36px;height:36px;border-radius:50%;border:1px solid var(--border);
      background:var(--surface-2);color:var(--ink);font-size:15px;cursor:pointer;
      display:grid;place-items:center;transition:all .18s;padding:0;
    }
    .theme-toggle:hover{border-color:var(--primary);color:var(--primary);transform:rotate(15deg);}

    .btn-getstarted{
      display:inline-flex;align-items:center;justify-content:center;
      padding:10px 20px;border-radius:8px;background:var(--primary);
      color:var(--white);text-decoration:none;font-size:11.5px;font-weight:800;
      letter-spacing:.6px;box-shadow:0 6px 18px rgba(124,58,237,.25);
      transition:background .18s,transform .18s;white-space:nowrap;
    }
    .btn-getstarted:hover{background:var(--dark);transform:translateY(-1px);}
    .user-chip{
      display:inline-flex;align-items:center;gap:8px;padding:8px 13px;
      border-radius:999px;background:var(--surface-2);color:var(--ink);
      text-decoration:none;font-size:12.5px;font-weight:600;
      border:1px solid var(--border);white-space:nowrap;
    }
    .user-chip:hover{border-color:var(--primary);color:var(--primary);}
    .fav-badge{
      display:inline-grid;place-items:center;min-width:20px;height:20px;
      padding:0 5px;border-radius:999px;background:var(--primary);
      color:var(--white);font-size:11px;font-weight:800;
    }

    .page-wrap{width:min(1320px,calc(100% - 40px));margin:0 auto;padding:26px 0 44px;flex:1;}
    .page-head{display:flex;align-items:flex-end;justify-content:space-between;gap:18px;margin:8px 0 20px;}
    .page-title{font-family:Poppins,Inter,sans-serif;font-size:clamp(26px,3vw,34px);margin:0;color:var(--ink);letter-spacing:-.5px;}
    .page-title span{color:var(--primary);}
    .page-sub{color:var(--muted);font-size:13px;margin-top:6px;}

    .hero-frame{
      position:relative;border-radius:20px;overflow:hidden;background:var(--dark);
      box-shadow:0 24px 60px rgba(49,46,129,.24);
      border:1px solid rgba(167,139,250,.35);
    }
    .hero-slides{position:relative;min-height:540px;}
    .hero-slide{
      position:absolute;inset:0;opacity:0;visibility:hidden;
      transition:opacity .65s ease;
      display:grid;grid-template-columns:1.15fr .85fr;align-items:center;
      padding:48px 58px;background-color:var(--dark);
      background-image:
        linear-gradient(90deg,var(--hero-o1) 0%,var(--hero-o2) 45%,var(--hero-o3) 80%,var(--hero-o4) 100%),
        var(--hero-bg,radial-gradient(circle at 70% 50%,#7C3AED 0%,#312E81 65%,#1f1c58 100%));
      background-size:cover;background-position:center;
    }
    .hero-slide.active{opacity:1;visibility:visible;z-index:2;}
    .hero-content{position:relative;z-index:3;max-width:580px;}
    .hero-badge{
      display:inline-block;padding:5px 12px;border-radius:999px;
      background:rgba(167,139,250,.25);color:#E9E3FF;font-size:11px;
      font-weight:700;letter-spacing:.8px;margin-bottom:14px;
      border:1px solid rgba(167,139,250,.45);
    }
    .hero-title{
      font-family:Poppins,Inter,sans-serif;font-size:clamp(36px,4.8vw,60px);
      line-height:1.04;font-weight:800;letter-spacing:-1.2px;margin:0 0 18px;
      color:var(--white);
    }
    .hero-title span{color:#C4B5FD;}
    .hero-desc{color:#E3DEFF;font-size:14px;line-height:1.68;margin:0 0 22px;max-width:520px;}
    .hero-stats{display:flex;flex-wrap:wrap;gap:18px;margin-bottom:26px;font-size:12.5px;color:#F5F3FF;font-weight:500;}
    .stat{display:inline-flex;align-items:center;gap:7px;}
    .stat svg{width:15px;height:15px;color:#A78BFA;flex-shrink:0;}
    .hero-buttons{display:flex;gap:12px;flex-wrap:wrap;}
    .btn-primary{
      display:inline-flex;align-items:center;justify-content:center;gap:8px;
      background:var(--primary);color:var(--white);text-decoration:none;
      padding:12px 24px;border-radius:8px;border:0;font-family:inherit;
      font-size:11.5px;font-weight:800;letter-spacing:.6px;cursor:pointer;
      box-shadow:0 8px 22px rgba(124,58,237,.38);transition:background .18s,transform .18s;
    }
    .btn-primary:hover{background:var(--dark);transform:translateY(-1px);}
    .btn-outline{
      display:inline-flex;align-items:center;justify-content:center;
      border:1.5px solid var(--white);color:var(--white);background:transparent;
      text-decoration:none;padding:11px 22px;border-radius:8px;font-size:11.5px;
      font-weight:800;letter-spacing:.5px;cursor:pointer;transition:background .18s,color .18s;
    }
    .btn-outline:hover{background:var(--white);color:var(--dark);}
    .btn-primary.small,.btn-outline.small{padding:9px 15px;font-size:11px;}

    .hero-art{position:relative;z-index:2;height:100%;display:flex;align-items:center;justify-content:center;}
    .hero-portal{
      position:absolute;width:420px;height:420px;border-radius:50%;
      border:10px solid rgba(167,139,250,.18);
      box-shadow:0 0 0 1px rgba(255,255,255,.12) inset,0 0 80px rgba(167,139,250,.45);
      background:radial-gradient(circle,rgba(124,58,237,.22),transparent 65%);
    }
    .hero-poster-card{
      position:relative;width:270px;aspect-ratio:2/3;border-radius:14px;overflow:hidden;
      transform:rotate(2deg);box-shadow:0 28px 60px rgba(0,0,0,.48),0 0 0 3px var(--light);
      background:linear-gradient(160deg,var(--primary),var(--dark));
    }
    .hero-poster-css{
      position:absolute;inset:0;display:flex;flex-direction:column;justify-content:flex-end;
      padding:22px;
      background:
        radial-gradient(circle at 30% 20%,rgba(167,139,250,.5),transparent 50%),
        radial-gradient(circle at 80% 70%,rgba(124,58,237,.6),transparent 50%),
        linear-gradient(155deg,#7C3AED,#312E81 75%);
      font-family:Poppins,Inter,sans-serif;font-weight:800;font-size:22px;
      line-height:1.1;color:var(--white);text-shadow:0 2px 12px rgba(0,0,0,.45);
    }
    .hero-poster-card img{
      position:absolute;inset:0;width:100%;height:100%;object-fit:cover;z-index:2;
    }
    .hero-dots{
      position:absolute;bottom:20px;left:50%;transform:translateX(-50%);
      display:flex;gap:9px;z-index:8;
    }
    .hero-dot{
      width:8px;height:8px;border-radius:999px;border:0;padding:0;
      background:rgba(255,255,255,.4);cursor:pointer;transition:all .2s;
    }
    .hero-dot.active{width:22px;background:var(--light);}

    .section{margin-top:44px;}
    .section-head{display:flex;justify-content:space-between;align-items:flex-end;gap:16px;margin-bottom:18px;}
    .section-title{font-family:Poppins,Inter,sans-serif;font-size:22px;font-weight:700;margin:0;color:var(--ink);letter-spacing:-.4px;}
    .section-title span{color:var(--primary);}
    .see-all{color:var(--primary);text-decoration:none;font-size:12.5px;font-weight:700;}
    .see-all:hover{color:var(--ink);text-decoration:underline;}

    .movie-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(220px,1fr));gap:16px;}

    .tcard{
      position:relative;border-radius:12px;overflow:hidden;background:var(--surface);
      border:1px solid var(--border);box-shadow:var(--shadow-sm);
      transition:transform .18s,box-shadow .18s,border-color .18s;
      display:flex;flex-direction:column;min-height:250px;
    }
    .tcard:hover{transform:translateY(-4px);border-color:var(--primary);box-shadow:var(--shadow-md);}
    .tcard::before{
      content:"";position:absolute;inset:0 0 auto 0;height:5px;
      background:linear-gradient(90deg,var(--p-bg1,#7C3AED),var(--p-bg2,#312E81));
    }
    .tcard-body{padding:16px 14px 12px;display:flex;flex-direction:column;gap:8px;flex:1;}
    .tcard-head{display:flex;align-items:center;justify-content:space-between;gap:8px;}
    .tcard-id{
      font-family:'Courier New',monospace;font-size:10.5px;font-weight:700;
      color:var(--muted);background:var(--surface-2);padding:2px 7px;
      border-radius:999px;border:1px solid var(--border);letter-spacing:.3px;
    }
    .tcard-rating{color:var(--primary);font-weight:800;font-size:12px;}
    .tcard-title{
      font-family:Poppins,Inter,sans-serif;font-weight:700;font-size:14.5px;
      line-height:1.25;color:var(--ink);text-decoration:none;
      display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden;
    }
    .tcard-title:hover{color:var(--primary);}
    .tcard-sub{font-size:11px;color:var(--muted);}
    .tcard-genres{display:flex;flex-wrap:wrap;gap:4px;}
    .tcard-tags{display:flex;flex-wrap:wrap;gap:4px;}
    .tcard-tags .tag-chip{font-size:9.5px;padding:1px 6px;}
    .tcard-behavior{margin-top:auto;padding-top:6px;}
    .behavior-bar{height:5px;border-radius:999px;background:var(--surface-2);overflow:hidden;}
    .behavior-fill{height:100%;background:linear-gradient(90deg,var(--primary),var(--light));border-radius:999px;}
    .behavior-label{font-size:10px;color:var(--muted);margin-top:4px;display:flex;justify-content:space-between;gap:6px;}
    .tcard-actions{display:flex;justify-content:space-between;align-items:center;gap:6px;margin-top:6px;}
    .tfav{
      border:1px solid var(--border);background:var(--surface-2);color:var(--ink);
      width:28px;height:28px;border-radius:8px;cursor:pointer;font-size:13px;
      display:grid;place-items:center;padding:0;transition:all .15s;
    }
    .tfav:hover{border-color:var(--primary);color:var(--primary);}
    .tfav.active{background:var(--primary);color:#fff;border-color:var(--primary);}
    .tcard-cta{font-size:11px;font-weight:700;color:var(--primary);text-decoration:none;white-space:nowrap;}
    .tcard-cta:hover{color:var(--ink);}

    .genre-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(240px,1fr));gap:16px;}
    .genre-card{
      position:relative;padding:22px;border-radius:14px;text-decoration:none;
      color:var(--white);overflow:hidden;
      background:linear-gradient(135deg,var(--primary),var(--dark));
      border:1px solid rgba(167,139,250,.3);
      box-shadow:0 8px 24px rgba(49,46,129,.15);
      transition:transform .2s,box-shadow .2s;
    }
    .genre-card:nth-child(3n+2){background:linear-gradient(135deg,var(--dark),var(--primary));}
    .genre-card:nth-child(3n+3){background:linear-gradient(135deg,var(--light),var(--primary));color:var(--dark);}
    .genre-card:hover{transform:translateY(-4px);box-shadow:0 14px 34px rgba(124,58,237,.28);}
    .genre-card h3{font-family:Poppins,Inter,sans-serif;font-size:18px;margin:0 0 5px;}
    .genre-card .raw{font-size:10.5px;text-transform:uppercase;letter-spacing:.6px;opacity:.8;}
    .genre-card .count{margin-top:14px;font-size:12px;font-weight:800;opacity:.95;}

    .filter-bar{
      display:flex;flex-wrap:wrap;gap:10px;align-items:center;
      margin:16px 0 18px;padding:14px 16px;background:var(--surface);
      border:1px solid var(--border);border-radius:14px;box-shadow:var(--shadow-sm);
    }
    .filter-bar input,.filter-bar select{
      background:var(--surface-2);color:var(--ink);border:1px solid var(--border);
      border-radius:8px;padding:10px 12px;font-size:13px;outline:none;font-family:inherit;
    }
    .filter-bar input{flex:1;min-width:190px;}
    .filter-bar input:focus,.filter-bar select:focus{
      border-color:var(--primary);background:var(--surface);
      box-shadow:0 0 0 3px rgba(124,58,237,.12);
    }
    .data-table-wrap{
      overflow-x:auto;border-radius:14px;border:1px solid var(--border);
      background:var(--surface);box-shadow:var(--shadow-sm);
    }
    .data-table{width:100%;border-collapse:collapse;min-width:1100px;font-size:12.5px;}
    .data-table th{
      text-align:left;padding:12px 14px;color:var(--white);background:var(--dark);
      font-size:10.5px;letter-spacing:.6px;text-transform:uppercase;white-space:nowrap;
    }
    .data-table td{padding:11px 14px;border-bottom:1px solid var(--border);vertical-align:middle;color:var(--ink);}
    .data-table tr:hover td{background:var(--surface-2);}
    .table-title-cell{display:flex;align-items:center;gap:10px;min-width:240px;}
    .table-title-cell a{color:var(--ink);font-weight:700;text-decoration:none;}
    .table-title-cell a:hover{color:var(--primary);}
    .table-sub{color:var(--muted);font-size:11px;margin-top:3px;}
    .tag-chip,.genre-chip{
      display:inline-block;padding:2px 7px;border-radius:999px;font-size:10px;
      margin:1px 3px 1px 0;text-decoration:none;white-space:nowrap;font-weight:600;
    }
    .genre-chip{background:var(--surface-3);color:var(--ink);border:1px solid var(--light);}
    .genre-chip:hover{background:var(--primary);color:var(--white);border-color:var(--primary);}
    .tag-chip{background:var(--surface-2);color:var(--primary);border:1px solid rgba(167,139,250,.45);}
    .link-chip{color:var(--primary);text-decoration:none;font-size:11px;margin-right:8px;font-weight:700;white-space:nowrap;}
    .link-chip:hover{text-decoration:underline;color:var(--ink);}
    .action-btns{display:flex;gap:6px;align-items:center;flex-wrap:wrap;}
    .btn-outline-small{
      display:inline-flex;align-items:center;justify-content:center;
      padding:6px 10px;border-radius:6px;font-size:11px;text-decoration:none;
      border:1px solid var(--light);color:var(--ink);background:var(--surface);font-weight:600;
    }
    .btn-outline-small:hover{background:var(--primary);color:var(--white);border-color:var(--primary);}
    .pagination{display:flex;gap:6px;justify-content:center;flex-wrap:wrap;margin-top:26px;}
    .page-link{
      padding:8px 12px;border-radius:8px;text-decoration:none;
      background:var(--surface);color:var(--ink);font-size:12px;
      border:1px solid var(--border);font-weight:600;
    }
    .page-link:hover{border-color:var(--primary);color:var(--primary);}
    .page-link.active{background:var(--primary);border-color:var(--primary);color:var(--white);font-weight:700;}
    .page-link.disabled{opacity:.35;pointer-events:none;}
    .page-ellipsis{color:var(--muted);padding:8px 4px;font-size:12px;}

    .back-link{
      display:inline-flex;align-items:center;gap:8px;color:var(--primary);
      text-decoration:none;font-size:13px;font-weight:600;margin:6px 0 16px;
    }
    .back-link:hover{color:var(--ink);}
    .detail-header{
      display:grid;grid-template-columns:320px 1fr;gap:28px;padding:26px;
      border-radius:20px;border:1px solid var(--border);
      background:var(--surface);box-shadow:var(--shadow-lg);
    }
    .detail-info h1{
      font-family:Poppins,Inter,sans-serif;font-size:clamp(26px,3.8vw,40px);
      line-height:1.1;margin:0 0 12px;color:var(--ink);letter-spacing:-.8px;
    }
    .detail-meta-row{
      display:flex;flex-wrap:wrap;gap:10px 16px;align-items:center;
      color:var(--muted);font-size:13px;margin-bottom:14px;font-weight:500;
    }
    .detail-rating{color:var(--primary);font-weight:800;}
    .detail-tags{margin:14px 0;}
    .detail-synopsis{color:var(--ink);font-size:14px;line-height:1.7;max-width:800px;}
    .detail-actions{display:flex;gap:10px;flex-wrap:wrap;margin-top:20px;align-items:center;}
    .sim-meta{color:var(--primary);font-size:10.5px;margin-top:5px;line-height:1.4;font-weight:600;}

    .auth-wrap{max-width:460px;margin:34px auto;}
    .auth-card{
      background:var(--surface);border:1px solid var(--border);
      border-radius:20px;padding:34px;box-shadow:var(--shadow-lg);
    }
    .auth-card h1{font-family:Poppins,Inter,sans-serif;font-size:26px;margin:0 0 6px;color:var(--ink);}
    .auth-card .sub{color:var(--muted);font-size:13px;margin-bottom:22px;}
    .form-group{margin-bottom:16px;}
    .form-group label{display:block;font-size:12px;font-weight:700;color:var(--ink);margin-bottom:6px;}
    .form-group input{
      width:100%;background:var(--surface-2);border:1px solid var(--border);
      border-radius:10px;padding:12px 14px;color:var(--ink);font-size:14px;
      outline:none;font-family:inherit;
    }
    .form-group input:focus{border-color:var(--primary);background:var(--surface);box-shadow:0 0 0 3px rgba(124,58,237,.14);}
    .btn-primary.wide,.btn-outline.wide{width:100%;justify-content:center;margin-top:6px;}
    .btn-outline.wide{cursor:pointer;font-family:inherit;border-color:var(--primary);color:var(--primary);}
    .btn-outline.wide:hover{background:var(--primary);color:var(--white);}
    .form-error{background:var(--danger-bg);border:1px solid var(--danger-border);color:var(--danger-ink);padding:10px 12px;border-radius:10px;font-size:12px;margin-bottom:14px;font-weight:500;}
    .form-success{background:var(--success-bg);border:1px solid var(--success-border);color:var(--success-ink);padding:10px 12px;border-radius:10px;font-size:12px;margin-bottom:14px;font-weight:500;}
    .auth-alt{margin-top:16px;font-size:12.5px;color:var(--muted);text-align:center;}
    .auth-alt a{color:var(--primary);text-decoration:none;font-weight:700;}
    .auth-alt a:hover{text-decoration:underline;}

    .account-grid{display:grid;grid-template-columns:1fr 1fr;gap:20px;}
    .panel{
      background:var(--surface);border:1px solid var(--border);
      border-radius:16px;padding:24px;box-shadow:var(--shadow-sm);
    }
    .panel h3{font-family:Poppins,Inter,sans-serif;margin:0 0 14px;font-size:17px;color:var(--ink);}
    .info-row{display:flex;justify-content:space-between;gap:12px;padding:9px 0;border-bottom:1px dashed var(--border);font-size:13px;}
    .info-row span:first-child{color:var(--muted);}
    .empty-box{
      text-align:center;padding:50px 24px;border-radius:16px;background:var(--surface);
      border:1.5px dashed var(--light);color:var(--muted);box-shadow:var(--shadow-sm);
    }
    .empty-box h2{font-family:Poppins,Inter,sans-serif;color:var(--ink);margin:0 0 8px;}

    .site-footer{background:var(--footer-bg);color:var(--footer-ink);padding:26px 20px;text-align:center;font-size:12px;margin-top:auto;}
    .site-footer strong{color:var(--white);}

    @media (max-width:980px){
      .header-inner{flex-wrap:wrap;}
      .main-nav{order:3;width:100%;overflow-x:auto;padding-bottom:4px;gap:18px;}
      .header-search{display:none;}
      .hero-slides{min-height:520px;}
      .hero-slide{grid-template-columns:1fr;padding:34px 28px;}
      .hero-art{display:none;}
      .detail-header{grid-template-columns:1fr;}
      .account-grid{grid-template-columns:1fr;}
    }
    @media (max-width:620px){
      .page-wrap{width:calc(100% - 24px);}
      .header-inner{padding:14px 16px;}
      .hero-slides{min-height:480px;}
      .hero-slide{padding:26px 20px;}
      .hero-title{font-size:34px;}
      .hero-desc{font-size:13px;}
      .movie-grid{grid-template-columns:repeat(auto-fill,minmax(160px,1fr));gap:12px;}
    }
  </style>
</head>
<body>
  <header class="site-header">
    <div class="header-inner">
      <a class="brand" href="/">KRYZON<span class="brand-dot">.</span></a>
      <nav class="main-nav">
        <a class="nav-link {% if request and request.url.path == '/' %}active{% endif %}" href="/">Trang chủ</a>
        <a class="nav-link {% if request and (request.url.path.startswith('/movies') or request.url.path.startswith('/movie/')) %}active{% endif %}" href="/movies">Danh sách phim</a>
        <div class="nav-dropdown">
          <a class="nav-link {% if request and request.url.path.startswith('/genres') %}active{% endif %}" href="/genres">Thể loại ▾</a>
          <div class="dropdown-menu">
            {% for g in nav_genres %}
            <a href="/genres/{{ g.url }}">{{ g.vn }} <small>{{ g.count }}</small></a>
            {% endfor %}
          </div>
        </div>
        <a class="nav-link {% if request and request.url.path.startswith('/favorites') %}active{% endif %}" href="/favorites">Yêu thích</a>
        <a class="nav-link {% if request and request.url.path.startswith('/search') %}active{% endif %}" href="/search">Tìm kiếm</a>
      </nav>
      <div class="header-actions">
        <button type="button" class="theme-toggle" id="theme-toggle" aria-label="Chuyển giao diện">🌙</button>
        <form class="header-search" action="/search" method="get">
          <input name="q" value="{{ header_q or '' }}" placeholder="Tìm phim...">
          <button type="submit" aria-label="Tìm kiếm">⌕</button>
        </form>
        {% if current_user %}
        <a class="user-chip" href="/account">👤 {{ current_user.username }} <span class="fav-badge" id="fav-count-badge">{{ fav_count }}</span></a>
        {% else %}
        <a class="btn-getstarted" href="/login">ĐĂNG NHẬP</a>
        {% endif %}
      </div>
    </div>
  </header>
  <main class="page-wrap">
    {% block content %}{% endblock %}
  </main>
  <footer class="site-footer">
    <strong>KRYZON · MovieMatch</strong> — Purple Cinema · MovieLens Latest Small · 9.742 phim · 12 thể loại
  </footer>
  <script>
    (function(){
      var root = document.documentElement;
      var saved = 'light';
      try{ saved = localStorage.getItem('mm-theme') || 'light'; }catch(e){}
      if(saved !== 'dark') saved = 'light';
      root.setAttribute('data-theme', saved);
      function updateIcon(btn, theme){
        btn.textContent = theme === 'dark' ? '☀️' : '🌙';
        btn.title = theme === 'dark' ? 'Chuyển sang giao diện sáng' : 'Chuyển sang giao diện tối';
        btn.setAttribute('aria-label', btn.title);
      }
      document.addEventListener('DOMContentLoaded', function(){
        var btn = document.getElementById('theme-toggle');
        if(btn){
          updateIcon(btn, saved);
          btn.addEventListener('click', function(){
            var cur = root.getAttribute('data-theme') === 'dark' ? 'dark' : 'light';
            var next = cur === 'dark' ? 'light' : 'dark';
            root.setAttribute('data-theme', next);
            try{ localStorage.setItem('mm-theme', next); }catch(e){}
            updateIcon(btn, next);
          });
        }
      });
    })();

    (function(){
      var slides = Array.prototype.slice.call(document.querySelectorAll('.hero-slide'));
      var dots = Array.prototype.slice.call(document.querySelectorAll('.hero-dot'));
      var idx = 0, timer = null;
      function show(n){
        if(!slides.length) return;
        idx = (n + slides.length) % slides.length;
        slides.forEach(function(s,i){ s.classList.toggle('active', i===idx); });
        dots.forEach(function(d,i){ d.classList.toggle('active', i===idx); });
      }
      function start(){
        if(timer) clearInterval(timer);
        if(slides.length > 1) timer = setInterval(function(){ show(idx+1); }, 7000);
      }
      dots.forEach(function(d,i){ d.addEventListener('click', function(){ show(i); start(); }); });
      show(0); start();

      document.addEventListener('click', async function(e){
        var btn = e.target.closest('[data-fav-btn]');
        if(!btn) return;
        e.preventDefault();
        var mid = btn.getAttribute('data-fav-btn');
        try{
          var res = await fetch('/api/favorites/toggle/' + mid, {method:'POST', credentials:'same-origin'});
          if(res.status === 401){
            window.location.href = '/login?next=' + encodeURIComponent(window.location.pathname + window.location.search);
            return;
          }
          var data = await res.json();
          if(!res.ok){ alert(data.detail || 'Có lỗi xảy ra'); return; }
          document.querySelectorAll('[data-fav-btn="' + mid + '"]').forEach(function(b){
            b.classList.toggle('active', !!data.favorited);
            b.title = data.favorited ? 'Đã yêu thích' : 'Yêu thích';
          });
          var badge = document.getElementById('fav-count-badge');
          if(badge) badge.textContent = data.count;
        }catch(err){ console.error(err); }
      });
    })();
  </script>
</body>
</html>
"""

    MACROS_HTML = r"""{% macro movie_card(movie, fav_ids, show_remove=false) %}
<article class="tcard" style="--p-bg1: {{ movie.poster_bg1 }}; --p-bg2: {{ movie.poster_bg2 }};">
  <div class="tcard-body">
    <div class="tcard-head">
      <span class="tcard-id">ID #{{ movie.movie_id }}</span>
      <span class="tcard-rating">⭐ {{ "%.1f"|format(movie.rating10 or 0) }}/10</span>
    </div>
    <a class="tcard-title" href="/movie/{{ movie.movie_id }}" title="{{ movie.title }}">{{ movie.clean_title }}</a>
    <div class="tcard-sub">{{ movie.year or 'N/A' }} · {{ movie.duration_label }} · {{ "%.2f"|format(movie.average_rating or 0) }}/5</div>
    <div class="tcard-genres">
      {% for g in movie.genres_vn[:3] %}<span class="genre-chip">{{ g }}</span>{% endfor %}
    </div>
    {% if movie.tags %}
    <div class="tcard-tags">
      {% for tag in movie.tags[:4] %}<span class="tag-chip">#{{ tag }}</span>{% endfor %}
    </div>
    {% endif %}
    <div class="tcard-behavior">
      <div class="behavior-bar"><div class="behavior-fill" style="width: {{ movie.behavior_pct or 0 }}%"></div></div>
      <div class="behavior-label">
        <span>👥 {{ "{:,}".format(movie.rating_count or 0) }} lượt</span>
        <span>{{ movie.category_vns[:1]|join('') }}</span>
      </div>
    </div>
    <div class="tcard-actions">
      <button type="button" class="tfav {% if movie.movie_id in fav_ids %}active{% endif %}" data-fav-btn="{{ movie.movie_id }}" title="{% if movie.movie_id in fav_ids %}Bỏ yêu thích{% else %}Yêu thích{% endif %}">♥</button>
      <a class="tcard-cta" href="/movie/{{ movie.movie_id }}">Chi tiết →</a>
    </div>
  </div>
</article>
{% endmacro %}
"""

    HOME_HTML = r"""{% extends "base.html" %}
{% from "macros.html" import movie_card %}
{% block title %}KRYZON — Trang chủ{% endblock %}
{% block content %}
{% if slides %}
<section class="hero-frame">
  <div class="hero-slides">
    {% for slide in slides %}
    <div class="hero-slide {% if loop.first %}active{% endif %}" style="{% if slide.backdrop_url %}--hero-bg: url('{{ slide.backdrop_url }}');{% endif %}">
      <div class="hero-content">
        <span class="hero-badge">PHIM NỔI BẬT #{{ loop.index }}</span>
        <h1 class="hero-title">{{ slide.title_main }} <span>{{ slide.title_accent }}</span></h1>
        <p class="hero-desc">{{ slide.description }}</p>
        <div class="hero-stats">
          <span class="stat">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><polygon points="12 2 15.1 8.6 22 9.3 17 14.1 18.3 21 12 17.8 5.7 21 7 14.1 2 9.3 8.9 8.6 12 2"/></svg>
            {{ slide.rating10 }}/10
          </span>
          <span class="stat">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/></svg>
            {{ slide.duration }}
          </span>
          <span class="stat">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><rect x="3" y="5" width="18" height="16" rx="2"/><path d="M16 3v4M8 3v4M3 10h18"/></svg>
            {{ slide.year }}
          </span>
          <span class="stat">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><circle cx="12" cy="12" r="9"/><path d="M12 3v18M3 12h18"/></svg>
            ID #{{ slide.movie.movie_id }}
          </span>
        </div>
        <div class="hero-buttons">
          <a class="btn-primary" href="/movie/{{ slide.movie.movie_id }}">▶ XEM CHI TIẾT</a>
          <a class="btn-outline" href="/movie/{{ slide.movie.movie_id }}#similar">PHIM TƯƠNG TỰ</a>
        </div>
      </div>
      <div class="hero-art">
        <div class="hero-portal"></div>
        <div class="hero-poster-card">
          <div class="hero-poster-css">{{ slide.movie.clean_title }}</div>
          {% if slide.poster_url %}
          <img src="{{ slide.poster_url }}" alt="{{ slide.movie.title }}" onerror="this.remove()">
          {% endif %}
        </div>
      </div>
    </div>
    {% endfor %}
  </div>
  <div class="hero-dots">
    {% for slide in slides %}
    <button type="button" class="hero-dot {% if loop.first %}active{% endif %}" aria-label="Slide {{ loop.index }}"></button>
    {% endfor %}
  </div>
</section>
{% endif %}

<section class="section">
  <div class="section-head">
    <h2 class="section-title">Phim <span>mới</span></h2>
    <a class="see-all" href="/movies?sort=year_desc">Xem tất cả →</a>
  </div>
  <div class="movie-grid">
    {% for movie in new_movies %}{{ movie_card(movie, fav_ids) }}{% endfor %}
  </div>
</section>

<section class="section">
  <div class="section-head">
    <h2 class="section-title">Phim <span>hot</span></h2>
    <a class="see-all" href="/movies?sort=count_desc">Xem tất cả →</a>
  </div>
  <div class="movie-grid">
    {% for movie in hot_movies %}{{ movie_card(movie, fav_ids) }}{% endfor %}
  </div>
</section>

<section class="section">
  <div class="section-head">
    <h2 class="section-title">Khám phá theo <span>12 thể loại</span></h2>
    <a class="see-all" href="/genres">Tất cả thể loại →</a>
  </div>
  <div class="genre-grid">
    {% for g in genres %}
    <a class="genre-card" href="/genres/{{ g.url }}">
      <h3>{{ g.vn }}</h3>
      <div class="raw">{{ g.name }}</div>
      <div class="count">{{ g.count }} phim</div>
    </a>
    {% endfor %}
  </div>
</section>
{% endblock %}
"""

    MOVIES_HTML = r"""{% extends "base.html" %}
{% block title %}Danh sách phim — KRYZON{% endblock %}
{% block content %}
<div class="page-head">
  <div>
    <h1 class="page-title">Danh sách <span>phim</span></h1>
    <div class="page-sub">{{ total }} kết quả · tổng 9.742 phim unique · 12 thể loại (multi-label) · không hiển thị ảnh</div>
  </div>
</div>

<form class="filter-bar" method="get" action="/movies">
  <input name="q" value="{{ q }}" placeholder="Tìm theo tên phim...">
  <select name="genre">
    <option value="">Tất cả thể loại</option>
    {% for g in genres %}
    <option value="{{ g.slug }}" {% if g.slug == selected_genre %}selected{% endif %}>{{ g.vn }} ({{ g.count }})</option>
    {% endfor %}
  </select>
  <select name="sort">
    <option value="count_desc" {% if sort == 'count_desc' %}selected{% endif %}>Nhiều lượt đánh giá</option>
    <option value="rating_desc" {% if sort == 'rating_desc' %}selected{% endif %}>Điểm cao nhất</option>
    <option value="year_desc" {% if sort == 'year_desc' %}selected{% endif %}>Năm mới nhất</option>
    <option value="year_asc" {% if sort == 'year_asc' %}selected{% endif %}>Năm cũ nhất</option>
    <option value="title_asc" {% if sort == 'title_asc' %}selected{% endif %}>Tên A → Z</option>
    <option value="title_desc" {% if sort == 'title_desc' %}selected{% endif %}>Tên Z → A</option>
  </select>
  <button class="btn-primary small" type="submit">Lọc</button>
  <a class="btn-outline small" href="/movies" style="border-color:var(--light);color:var(--ink)">Xóa lọc</a>
</form>

{% if movies %}
<div class="data-table-wrap">
  <table class="data-table">
    <thead>
      <tr>
        <th>Mã định danh</th>
        <th>Phim</th>
        <th>Thể loại (12 nhóm)</th>
        <th>Điểm TB</th>
        <th>Hành vi</th>
        <th>Từ khóa</th>
        <th>Liên kết</th>
        <th>Yêu thích</th>
      </tr>
    </thead>
    <tbody>
      {% for m in movies %}
      <tr>
        <td><span class="tcard-id" style="font-size:11px;">#{{ m.movie_id }}</span></td>
        <td>
          <div>
            <a href="/movie/{{ m.movie_id }}">{{ m.clean_title }}</a>
            <div class="table-sub">{{ m.year or 'N/A' }} · {{ m.duration_label }} · {{ m.primary_genre_vn }}</div>
          </div>
        </td>
        <td>
          {% for c in m.categories %}<a class="genre-chip" href="/genres/{{ c.slug }}">{{ c.vn }}</a>{% endfor %}
          <div class="table-sub">{{ m.genres_list[:4]|join(', ') or '—' }}</div>
        </td>
        <td>
          <strong style="color:var(--primary)">{{ "%.2f"|format(m.average_rating or 0) }}/5</strong>
          <div class="table-sub">⭐ {{ "%.1f"|format(m.rating10 or 0) }}/10</div>
        </td>
        <td>
          <div class="behavior-bar" style="width:100px;"><div class="behavior-fill" style="width: {{ m.behavior_pct or 0 }}%"></div></div>
          <div class="table-sub">👥 {{ "{:,}".format(m.rating_count or 0) }} lượt</div>
        </td>
        <td>
          {% if m.tags %}
            {% for tag in m.tags[:4] %}<span class="tag-chip">#{{ tag }}</span>{% endfor %}
          {% else %}
            <span class="table-sub">—</span>
          {% endif %}
        </td>
        <td>
          {% if m.imdb_id %}<a class="link-chip" target="_blank" rel="noopener" href="https://www.imdb.com/title/tt{{ m.imdb_id }}">IMDb</a>{% endif %}
          {% if m.tmdb_id %}<a class="link-chip" target="_blank" rel="noopener" href="https://www.themoviedb.org/movie/{{ m.tmdb_id }}">TMDB</a>{% endif %}
          {% if not m.imdb_id and not m.tmdb_id %}<span class="table-sub">—</span>{% endif %}
        </td>
        <td><button type="button" class="tfav {% if m.movie_id in fav_ids %}active{% endif %}" data-fav-btn="{{ m.movie_id }}" title="Yêu thích">♥</button></td>
      </tr>
      {% endfor %}
    </tbody>
  </table>
</div>

{% if pages|length > 1 %}
<nav class="pagination">
  <a class="page-link {% if page <= 1 %}disabled{% endif %}" href="/movies?q={{ q }}&genre={{ selected_genre }}&sort={{ sort }}&page={{ page - 1 }}">‹ Trước</a>
  {% for p in pages %}
    {% if p is none %}<span class="page-ellipsis">…</span>
    {% else %}<a class="page-link {% if p == page %}active{% endif %}" href="/movies?q={{ q }}&genre={{ selected_genre }}&sort={{ sort }}&page={{ p }}">{{ p }}</a>{% endif %}
  {% endfor %}
  <a class="page-link {% if page >= total_pages %}disabled{% endif %}" href="/movies?q={{ q }}&genre={{ selected_genre }}&sort={{ sort }}&page={{ page + 1 }}">Sau ›</a>
</nav>
{% endif %}
{% else %}
<div class="empty-box"><h2>Không tìm thấy phim</h2><p>Thử từ khóa khác hoặc xóa bộ lọc.</p></div>
{% endif %}
{% endblock %}
"""

    MOVIE_DETAIL_HTML = r"""{% extends "base.html" %}
{% from "macros.html" import movie_card %}
{% block title %}{{ movie.clean_title }} — KRYZON{% endblock %}
{% block content %}
<a class="back-link" href="/movies">← Quay lại danh sách</a>

<div class="detail-header">
  <div class="tcard" style="--p-bg1: {{ movie.poster_bg1 }}; --p-bg2: {{ movie.poster_bg2 }}; min-height:300px;">
    <div class="tcard-body" style="padding:22px 18px;">
      <div class="tcard-head">
        <span class="tcard-id" style="font-size:12px;">ID #{{ movie.movie_id }}</span>
        <span class="tcard-rating" style="font-size:14px;">⭐ {{ "%.1f"|format(movie.rating10 or 0) }}/10</span>
      </div>
      <div style="font-family:Poppins,Inter,sans-serif;font-weight:800;font-size:24px;color:var(--ink);line-height:1.15;">{{ movie.clean_title }}</div>
      <div class="tcard-sub">{{ movie.year or 'N/A' }} · {{ movie.duration_label }} · {{ "%.2f"|format(movie.average_rating or 0) }}/5</div>
      <div class="tcard-behavior" style="margin-top:14px;">
        <div class="behavior-bar" style="height:8px;"><div class="behavior-fill" style="width: {{ movie.behavior_pct or 0 }}%"></div></div>
        <div class="behavior-label"><span>👥 {{ "{:,}".format(movie.rating_count or 0) }} lượt đánh giá</span><span>{{ movie.behavior_pct or 0 }}%</span></div>
      </div>
      <div class="tcard-genres" style="margin-top:10px;">
        {% for g in movie.genres_vn %}<span class="genre-chip">{{ g }}</span>{% endfor %}
      </div>
      {% if movie.tags %}
      <div class="tcard-tags" style="margin-top:8px;">
        {% for tag in movie.tags[:8] %}<span class="tag-chip">#{{ tag }}</span>{% endfor %}
      </div>
      {% endif %}
    </div>
  </div>

  <div class="detail-info">
    <h1>{{ movie.clean_title }}</h1>
    <div class="detail-meta-row">
      <span class="detail-rating">⭐ {{ "%.1f"|format(movie.rating10 or 0) }}/10</span>
      <span>{{ movie.year or 'N/A' }}</span>
      <span>{{ movie.duration_label }}</span>
      <span>ID #{{ movie.movie_id }}</span>
    </div>
    <div class="detail-tags">
      {% for c in movie.categories %}<a class="genre-chip" href="/genres/{{ c.slug }}">{{ c.vn }}</a>{% endfor %}
    </div>
    <p class="detail-synopsis">{{ movie.synopsis }}</p>
    <div class="detail-actions">
      <button type="button" class="tfav {% if movie.movie_id in fav_ids %}active{% endif %}" data-fav-btn="{{ movie.movie_id }}" style="width:auto;height:auto;padding:10px 16px;border-radius:8px;display:inline-flex;gap:8px;align-items:center;font-size:12px;">♥ Yêu thích</button>
      {% if movie.imdb_id %}<a class="btn-outline-small" target="_blank" rel="noopener" href="https://www.imdb.com/title/tt{{ movie.imdb_id }}">IMDb</a>{% endif %}
      {% if movie.tmdb_id %}<a class="btn-outline-small" target="_blank" rel="noopener" href="https://www.themoviedb.org/movie/{{ movie.tmdb_id }}">TMDB</a>{% endif %}
    </div>
  </div>
</div>

<section class="section" id="similar">
  <div class="section-head">
    <h2 class="section-title">Phim <span>tương tự</span></h2>
  </div>
  {% if similar %}
  <div class="movie-grid">
    {% for s in similar %}
    <article class="tcard" style="--p-bg1: {{ s.poster_bg1 }}; --p-bg2: {{ s.poster_bg2 }};">
      <div class="tcard-body">
        <div class="tcard-head">
          <span class="tcard-id">ID #{{ s.movie_id }}</span>
          <span class="tcard-rating">⭐ {{ "%.1f"|format(s.rating10 or 0) }}</span>
        </div>
        <a class="tcard-title" href="/movie/{{ s.movie_id }}">{{ s.clean_title }}</a>
        <div class="tcard-sub">{{ s.year or 'N/A' }} · {{ s.duration_label }}</div>
        <div class="tcard-genres">{% for g in s.genres_vn[:2] %}<span class="genre-chip">{{ g }}</span>{% endfor %}</div>
        <div class="sim-meta">Độ tương đồng: {{ "%.0f"|format((s.similarity or 0) * 100) }}% · {{ s.common_raters or 0 }} người chung</div>
        <div class="tcard-actions">
          <button type="button" class="tfav {% if s.movie_id in fav_ids %}active{% endif %}" data-fav-btn="{{ s.movie_id }}">♥</button>
          <a class="tcard-cta" href="/movie/{{ s.movie_id }}">Chi tiết →</a>
        </div>
      </div>
    </article>
    {% endfor %}
  </div>
  {% else %}
  <div class="empty-box"><h2>Chưa có phim tương tự</h2><p>Phim này chưa đủ dữ liệu để tính tương đồng.</p></div>
  {% endif %}
</section>
{% endblock %}
"""

    GENRES_HTML = r"""{% extends "base.html" %}
{% block title %}12 thể loại — KRYZON{% endblock %}
{% block content %}
<div class="page-head">
  <div>
    <h1 class="page-title">12 <span>thể loại</span></h1>
    <div class="page-sub">Multi-label: mỗi phim có thể thuộc nhiều nhóm · union = 9.742 phim unique · tổng lượt gán nhãn = 21.037</div>
  </div>
</div>
<div class="genre-grid">
  {% for g in genres %}
  <a class="genre-card" href="/genres/{{ g.url }}">
    <h3>{{ g.vn }}</h3>
    <div class="raw">{{ g.name }}</div>
    <div class="count">{{ g.count }} phim</div>
  </a>
  {% endfor %}
</div>
{% endblock %}
"""

    GENRE_DETAIL_HTML = r"""{% extends "base.html" %}
{% from "macros.html" import movie_card %}
{% block title %}{{ category.vn }} — KRYZON{% endblock %}
{% block content %}
<a class="back-link" href="/genres">← Tất cả thể loại</a>
<div class="page-head">
  <div>
    <h1 class="page-title">{{ category.vn }}</h1>
    <div class="page-sub">{{ category.name }} · {{ total }} phim (multi-label) · union tất cả 12 nhóm = 9.742</div>
  </div>
</div>

<form class="filter-bar" method="get" action="/genres/{{ category.slug }}">
  <input name="q" value="{{ q }}" placeholder="Tìm trong thể loại...">
  <select name="sort">
    <option value="count_desc" {% if sort == 'count_desc' %}selected{% endif %}>Nhiều lượt đánh giá</option>
    <option value="rating_desc" {% if sort == 'rating_desc' %}selected{% endif %}>Điểm cao nhất</option>
    <option value="year_desc" {% if sort == 'year_desc' %}selected{% endif %}>Năm mới nhất</option>
    <option value="year_asc" {% if sort == 'year_asc' %}selected{% endif %}>Năm cũ nhất</option>
    <option value="title_asc" {% if sort == 'title_asc' %}selected{% endif %}>Tên A → Z</option>
    <option value="title_desc" {% if sort == 'title_desc' %}selected{% endif %}>Tên Z → A</option>
  </select>
  <button class="btn-primary small" type="submit">Lọc</button>
</form>

{% if movies %}
<div class="movie-grid">
  {% for movie in movies %}{{ movie_card(movie, fav_ids) }}{% endfor %}
</div>
{% if pages|length > 1 %}
<nav class="pagination">
  <a class="page-link {% if page <= 1 %}disabled{% endif %}" href="/genres/{{ category.slug }}?q={{ q }}&sort={{ sort }}&page={{ page - 1 }}">‹ Trước</a>
  {% for p in pages %}
    {% if p is none %}<span class="page-ellipsis">…</span>
    {% else %}<a class="page-link {% if p == page %}active{% endif %}" href="/genres/{{ category.slug }}?q={{ q }}&sort={{ sort }}&page={{ p }}">{{ p }}</a>{% endif %}
  {% endfor %}
  <a class="page-link {% if page >= total_pages %}disabled{% endif %}" href="/genres/{{ category.slug }}?q={{ q }}&sort={{ sort }}&page={{ page + 1 }}">Sau ›</a>
</nav>
{% endif %}
{% else %}
<div class="empty-box"><h2>Không có phim trong thể loại này</h2><p>Thử lại với bộ lọc khác.</p></div>
{% endif %}
{% endblock %}
"""

    SEARCH_HTML = r"""{% extends "base.html" %}
{% from "macros.html" import movie_card %}
{% block title %}Tìm kiếm — KRYZON{% endblock %}
{% block content %}
<div class="page-head">
  <div>
    <h1 class="page-title">Tìm <span>kiếm</span></h1>
    <div class="page-sub">{% if q %}{{ total }} kết quả cho "{{ q }}"{% else %}Nhập từ khóa để tìm phim{% endif %}</div>
  </div>
</div>

<form class="filter-bar" method="get" action="/search">
  <input name="q" value="{{ q }}" placeholder="Tên phim..." autofocus>
  <button class="btn-primary small" type="submit">Tìm</button>
</form>

{% if q %}
  {% if movies %}
  <div class="movie-grid">
    {% for movie in movies %}{{ movie_card(movie, fav_ids) }}{% endfor %}
  </div>
  {% if pages|length > 1 %}
  <nav class="pagination">
    <a class="page-link {% if page <= 1 %}disabled{% endif %}" href="/search?q={{ q }}&page={{ page - 1 }}">‹ Trước</a>
    {% for p in pages %}
      {% if p is none %}<span class="page-ellipsis">…</span>
      {% else %}<a class="page-link {% if p == page %}active{% endif %}" href="/search?q={{ q }}&page={{ p }}">{{ p }}</a>{% endif %}
    {% endfor %}
    <a class="page-link {% if page >= total_pages %}disabled{% endif %}" href="/search?q={{ q }}&page={{ page + 1 }}">Sau ›</a>
  </nav>
  {% endif %}
  {% else %}
  <div class="empty-box"><h2>Không tìm thấy</h2><p>Thử từ khóa khác.</p></div>
  {% endif %}
{% endif %}
{% endblock %}
"""

    FAVORITES_HTML = r"""{% extends "base.html" %}
{% from "macros.html" import movie_card %}
{% block title %}Yêu thích — KRYZON{% endblock %}
{% block content %}
<div class="page-head">
  <div>
    <h1 class="page-title">Phim <span>yêu thích</span></h1>
    <div class="page-sub">{{ movies|length }} phim đã lưu</div>
  </div>
</div>

{% if not current_user %}
<div class="empty-box">
  <h2>Đăng nhập để xem yêu thích</h2>
  <p>Vui lòng đăng nhập để lưu và xem phim yêu thích của bạn.</p>
  <a class="btn-primary" href="/login?next=/favorites" style="margin-top:14px;">ĐĂNG NHẬP</a>
</div>
{% elif movies %}
<div class="movie-grid">
  {% for movie in movies %}{{ movie_card(movie, fav_ids) }}{% endfor %}
</div>
{% else %}
<div class="empty-box">
  <h2>Chưa có phim yêu thích</h2>
  <p>Nhấn ♥ trên bất kỳ phim nào để thêm vào đây.</p>
  <a class="btn-primary" href="/movies" style="margin-top:14px;">KHÁM PHÁ PHIM</a>
</div>
{% endif %}
{% endblock %}
"""

    LOGIN_HTML = r"""{% extends "base.html" %}
{% block title %}Đăng nhập — KRYZON{% endblock %}
{% block content %}
<div class="auth-wrap">
  <div class="auth-card">
    <h1>Đăng nhập</h1>
    <div class="sub">Chào mừng trở lại KRYZON</div>
    {% if error %}<div class="form-error">{{ error }}</div>{% endif %}
    {% if success %}<div class="form-success">{{ success }}</div>{% endif %}
    <form method="post" action="/login">
      <input type="hidden" name="next" value="{{ next_url }}">
      <div class="form-group">
        <label>Tên đăng nhập</label>
        <input name="username" value="{{ username or '' }}" required autofocus>
      </div>
      <div class="form-group">
        <label>Mật khẩu</label>
        <input type="password" name="password" required>
      </div>
      <button class="btn-primary wide" type="submit">ĐĂNG NHẬP</button>
    </form>
    <div class="auth-alt">Chưa có tài khoản? <a href="/register?next={{ next_url }}">Đăng ký ngay</a></div>
  </div>
</div>
{% endblock %}
"""

    REGISTER_HTML = r"""{% extends "base.html" %}
{% block title %}Đăng ký — KRYZON{% endblock %}
{% block content %}
<div class="auth-wrap">
  <div class="auth-card">
    <h1>Đăng ký</h1>
    <div class="sub">Tạo tài khoản KRYZON miễn phí</div>
    {% if error %}<div class="form-error">{{ error }}</div>{% endif %}
    <form method="post" action="/register">
      <input type="hidden" name="next" value="{{ next_url }}">
      <div class="form-group">
        <label>Tên đăng nhập</label>
        <input name="username" value="{{ username or '' }}" required minlength="3" autofocus>
      </div>
      <div class="form-group">
        <label>Mật khẩu</label>
        <input type="password" name="password" required minlength="6">
      </div>
      <div class="form-group">
        <label>Xác nhận mật khẩu</label>
        <input type="password" name="password2" required>
      </div>
      <button class="btn-primary wide" type="submit">TẠO TÀI KHOẢN</button>
    </form>
    <div class="auth-alt">Đã có tài khoản? <a href="/login?next={{ next_url }}">Đăng nhập</a></div>
  </div>
</div>
{% endblock %}
"""

    ACCOUNT_HTML = r"""{% extends "base.html" %}
{% block title %}Tài khoản — KRYZON{% endblock %}
{% block content %}
<div class="page-head">
  <div>
    <h1 class="page-title">Tài <span>khoản</span></h1>
    <div class="page-sub">Quản lý thông tin cá nhân</div>
  </div>
</div>
<div class="account-grid">
  <div class="panel">
    <h3>Thông tin</h3>
    <div class="info-row"><span>Tên đăng nhập</span><span><strong>{{ current_user.username }}</strong></span></div>
    <div class="info-row"><span>Ngày tạo</span><span>{{ current_user.created_at }}</span></div>
    <div class="info-row"><span>Phim yêu thích</span><span><strong>{{ fav_count }}</strong></span></div>
    <div class="info-row"><span>Nguồn dữ liệu</span><span>{{ current_user.source|upper }}</span></div>
    <form method="post" action="/logout" style="margin-top:16px;">
      <button class="btn-outline wide" type="submit">ĐĂNG XUẤT</button>
    </form>
  </div>
  <div class="panel">
    <h3>Đổi mật khẩu</h3>
    {% if pwd_error %}<div class="form-error">{{ pwd_error }}</div>{% endif %}
    {% if pwd_success %}<div class="form-success">{{ pwd_success }}</div>{% endif %}
    <form method="post" action="/account/password">
      <div class="form-group"><label>Mật khẩu hiện tại</label><input type="password" name="current" required></div>
      <div class="form-group"><label>Mật khẩu mới</label><input type="password" name="new" required minlength="6"></div>
      <div class="form-group"><label>Xác nhận mật khẩu mới</label><input type="password" name="new2" required></div>
      <button class="btn-primary wide" type="submit">ĐỔI MẬT KHẨU</button>
    </form>
    <h3 style="margin-top:24px;color:var(--danger-ink);">Xóa tài khoản</h3>
    {% if del_error %}<div class="form-error">{{ del_error }}</div>{% endif %}
    <form method="post" action="/account/delete">
      <div class="form-group"><label>Xác nhận mật khẩu</label><input type="password" name="password" required></div>
      <button class="btn-outline wide" type="submit" style="border-color:var(--danger-border);color:var(--danger-ink);">XÓA TÀI KHOẢN</button>
    </form>
  </div>
</div>
{% endblock %}
"""

    templates_env = Environment(loader=DictLoader({
        "base.html": BASE_HTML,
        "macros.html": MACROS_HTML,
        "home.html": HOME_HTML,
        "movies.html": MOVIES_HTML,
        "movie_detail.html": MOVIE_DETAIL_HTML,
        "genres.html": GENRES_HTML,
        "genre_detail.html": GENRE_DETAIL_HTML,
        "search.html": SEARCH_HTML,
        "favorites.html": FAVORITES_HTML,
        "login.html": LOGIN_HTML,
        "register.html": REGISTER_HTML,
        "account.html": ACCOUNT_HTML,
    }))
    templates_env.globals["enumerate"] = enumerate
    templates_env.filters["quote"] = lambda s: quote(str(s) if s is not None else "")

    app = FastAPI(title="KRYZON MovieMatch")

    def _base_ctx(request, current_user, fav_count=0, header_q=""):
        return {
            "request": request,
            "current_user": current_user,
            "nav_genres": get_nav_genres(),
            "fav_count": fav_count,
            "header_q": header_q,
        }

    def _render(template_name: str, ctx: dict) -> HTMLResponse:
        html = templates_env.get_template(template_name).render(**ctx)
        return HTMLResponse(html)

    # ====================================================================
    # ROUTES
    # ====================================================================

    @app.get("/", response_class=HTMLResponse)
    def home(request: Request, db=Depends(get_db)):
        current_user = get_current_user(request, db)
        fav_ids = get_favorite_ids(db, current_user) if current_user else set()

        slides = []
        for mid in FEATURED_IDS:
            m = get_movie_service(db, mid)
            if not m:
                continue
            title_main, title_accent = split_hero_title(m["title"])
            slides.append({
                "movie": m,
                "title_main": title_main or m["clean_title"],
                "title_accent": title_accent,
                "description": m["synopsis"],
                "rating10": m["rating10"],
                "duration": m["duration_label"],
                "year": m["year"] or "N/A",
                "poster_url": m["poster_url"],
                "backdrop_url": m["backdrop_url"],
            })

        new_movies, _ = list_movies_service(db, sort="year_desc", page=1, page_size=8)
        hot_movies, _ = list_movies_service(db, sort="count_desc", page=1, page_size=8)

        ctx = _base_ctx(
            request, current_user,
            fav_count=len(fav_ids) if current_user else 0,
        )
        ctx.update({
            "slides": slides,
            "new_movies": new_movies,
            "hot_movies": hot_movies,
            "genres": get_nav_genres(),
            "fav_ids": fav_ids,
        })
        return _render("home.html", ctx)

    @app.get("/movies", response_class=HTMLResponse)
    def movies_list(
        request: Request,
        q: str = Query(""),
        genre: str = Query(""),
        sort: str = Query("count_desc"),
        page: int = Query(1),
        db=Depends(get_db),
    ):
        current_user = get_current_user(request, db)
        fav_ids = get_favorite_ids(db, current_user) if current_user else set()

        page_size = 24
        movies, total = list_movies_service(
            db, q=q, category_slug=genre, sort=sort, page=page, page_size=page_size
        )
        total_pages = max(1, (total + page_size - 1) // page_size)
        pages = pagination_pages(page, total_pages)

        ctx = _base_ctx(
            request, current_user,
            fav_count=len(fav_ids) if current_user else 0,
        )
        ctx.update({
            "movies": movies,
            "total": total,
            "q": q,
            "selected_genre": genre,
            "sort": sort,
            "page": page,
            "total_pages": total_pages,
            "pages": pages,
            "genres": get_nav_genres(),
            "fav_ids": fav_ids,
        })
        return _render("movies.html", ctx)

    @app.get("/movie/{movie_id}", response_class=HTMLResponse)
    def movie_detail(movie_id: int, request: Request, db=Depends(get_db)):
        current_user = get_current_user(request, db)
        movie = get_movie_service(db, movie_id)
        if not movie:
            return HTMLResponse(
                "<h1>404 — Không tìm thấy phim</h1><p><a href='/movies'>Quay lại danh sách</a></p>",
                status_code=404,
            )
        fav_ids = get_favorite_ids(db, current_user) if current_user else set()
        similar = get_similar_service(db, movie_id, limit=12)

        ctx = _base_ctx(
            request, current_user,
            fav_count=len(fav_ids) if current_user else 0,
        )
        ctx.update({
            "movie": movie,
            "similar": similar,
            "fav_ids": fav_ids,
        })
        return _render("movie_detail.html", ctx)

    @app.get("/genres", response_class=HTMLResponse)
    def genres_list(request: Request, db=Depends(get_db)):
        current_user = get_current_user(request, db)
        fav_ids = get_favorite_ids(db, current_user) if current_user else set()
        ctx = _base_ctx(
            request, current_user,
            fav_count=len(fav_ids) if current_user else 0,
        )
        ctx.update({"genres": get_nav_genres()})
        return _render("genres.html", ctx)

    @app.get("/genres/{slug}", response_class=HTMLResponse)
    def genre_detail(
        slug: str,
        request: Request,
        q: str = Query(""),
        sort: str = Query("count_desc"),
        page: int = Query(1),
        db=Depends(get_db),
    ):
        cat = CATEGORY_BY_SLUG.get(slug)
        if not cat:
            return HTMLResponse(
                "<h1>404 — Không tìm thấy thể loại</h1><p><a href='/genres'>Xem tất cả thể loại</a></p>",
                status_code=404,
            )

        current_user = get_current_user(request, db)
        fav_ids = get_favorite_ids(db, current_user) if current_user else set()

        page_size = 24
        movies, total = list_movies_service(
            db, q=q, category_slug=slug, sort=sort, page=page, page_size=page_size
        )
        total_pages = max(1, (total + page_size - 1) // page_size)
        pages = pagination_pages(page, total_pages)

        ctx = _base_ctx(
            request, current_user,
            fav_count=len(fav_ids) if current_user else 0,
        )
        ctx.update({
            "category": {
                "slug": cat["slug"],
                "name": cat["name"],
                "vn": cat["vn"],
            },
            "movies": movies,
            "total": total,
            "q": q,
            "sort": sort,
            "page": page,
            "total_pages": total_pages,
            "pages": pages,
            "fav_ids": fav_ids,
        })
        return _render("genre_detail.html", ctx)

    @app.get("/search", response_class=HTMLResponse)
    def search(
        request: Request,
        q: str = Query(""),
        page: int = Query(1),
        db=Depends(get_db),
    ):
        current_user = get_current_user(request, db)
        fav_ids = get_favorite_ids(db, current_user) if current_user else set()

        page_size = 24
        movies = []
        total = 0
        if q.strip():
            movies, total = list_movies_service(
                db, q=q, sort="count_desc", page=page, page_size=page_size
            )
        total_pages = max(1, (total + page_size - 1) // page_size)
        pages = pagination_pages(page, total_pages)

        ctx = _base_ctx(
            request, current_user,
            fav_count=len(fav_ids) if current_user else 0,
            header_q=q,
        )
        ctx.update({
            "q": q,
            "movies": movies,
            "total": total,
            "page": page,
            "total_pages": total_pages,
            "pages": pages,
            "fav_ids": fav_ids,
        })
        return _render("search.html", ctx)

    @app.get("/favorites", response_class=HTMLResponse)
    def favorites_list(request: Request, db=Depends(get_db)):
        current_user = get_current_user(request, db)
        movies = []
        fav_ids = set()
        if current_user:
            fav_id_list = get_favorite_ids_ordered(db, current_user)
            fav_ids = set(fav_id_list)
            if fav_id_list:
                movies = get_movies_by_ids_service(db, fav_id_list)

        ctx = _base_ctx(
            request, current_user,
            fav_count=len(fav_ids) if current_user else 0,
        )
        ctx.update({
            "movies": movies,
            "fav_ids": fav_ids,
        })
        return _render("favorites.html", ctx)

    # ---- AUTH ----

    @app.get("/login", response_class=HTMLResponse)
    def login_page(
        request: Request,
        next: str = Query("/"),
        error: str = Query(""),
        username: str = Query(""),
    ):
        ctx = {
            "request": request,
            "current_user": None,
            "nav_genres": get_nav_genres(),
            "fav_count": 0,
            "header_q": "",
            "next_url": safe_next(next),
            "error": error,
            "success": "",
            "username": username,
        }
        return _render("login.html", ctx)

    @app.post("/login")
    def login_submit(
        request: Request,
        username: str = Form(...),
        password: str = Form(...),
        next: str = Form("/"),
        db=Depends(get_db),
    ):
        safe = safe_next(next)
        user = authenticate_user(db, username, password)
        if not user:
            return RedirectResponse(
                f"/login?error=Mật+khẩu+hoặc+tài+khoản+không+đúng"
                f"&next={quote(safe)}&username={quote(username)}",
                status_code=303,
            )
        token = make_session_token(user["user_id"], user["username"])
        resp = RedirectResponse(safe, status_code=303)
        resp.set_cookie(
            "mm_session", token,
            httponly=True, samesite="lax",
            max_age=60 * 60 * 24 * 30,
        )
        return resp

    @app.get("/register", response_class=HTMLResponse)
    def register_page(
        request: Request,
        next: str = Query("/"),
        error: str = Query(""),
        username: str = Query(""),
    ):
        ctx = {
            "request": request,
            "current_user": None,
            "nav_genres": get_nav_genres(),
            "fav_count": 0,
            "header_q": "",
            "next_url": safe_next(next),
            "error": error,
            "username": username,
        }
        return _render("register.html", ctx)

    @app.post("/register")
    def register_submit(
        request: Request,
        username: str = Form(...),
        password: str = Form(...),
        password2: str = Form(...),
        next: str = Form("/"),
        db=Depends(get_db),
    ):
        safe = safe_next(next)
        uname = username.strip()
        if len(uname) < 3:
            return RedirectResponse(
                f"/register?error=Tên+đăng+nhập+phải+từ+3+ký+tự"
                f"&next={quote(safe)}&username={quote(uname)}",
                status_code=303,
            )
        if len(password) < 6:
            return RedirectResponse(
                f"/register?error=Mật+khẩu+phải+từ+6+ký+tự"
                f"&next={quote(safe)}&username={quote(uname)}",
                status_code=303,
            )
        if password != password2:
            return RedirectResponse(
                f"/register?error=Mật+khẩu+xác+nhận+không+khớp"
                f"&next={quote(safe)}&username={quote(uname)}",
                status_code=303,
            )
        user, err = create_user_account(db, uname, password)
        if err:
            return RedirectResponse(
                f"/register?error={quote(err)}&next={quote(safe)}&username={quote(uname)}",
                status_code=303,
            )
        token = make_session_token(user["user_id"], user["username"])
        resp = RedirectResponse(safe, status_code=303)
        resp.set_cookie(
            "mm_session", token,
            httponly=True, samesite="lax",
            max_age=60 * 60 * 24 * 30,
        )
        return resp

    @app.post("/logout")
    def logout():
        resp = RedirectResponse("/", status_code=303)
        resp.delete_cookie("mm_session")
        return resp

    # ---- ACCOUNT ----

    @app.get("/account", response_class=HTMLResponse)
    def account_page(
        request: Request,
        db=Depends(get_db),
        pwd_error: str = Query(""),
        pwd_success: str = Query(""),
        del_error: str = Query(""),
    ):
        current_user = get_current_user(request, db)
        if not current_user:
            return RedirectResponse("/login?next=/account", status_code=303)
        fav_count = len(get_favorite_ids(db, current_user))
        ctx = _base_ctx(request, current_user, fav_count=fav_count)
        ctx.update({
            "pwd_error": pwd_error,
            "pwd_success": pwd_success,
            "del_error": del_error,
        })
        return _render("account.html", ctx)

    @app.post("/account/password")
    def account_password(
        request: Request,
        current: str = Form(...),
        new: str = Form(...),
        new2: str = Form(...),
        db=Depends(get_db),
    ):
        current_user = get_current_user(request, db)
        if not current_user:
            return RedirectResponse("/login?next=/account", status_code=303)
        if new != new2:
            return RedirectResponse(
                f"/account?pwd_error={quote('Mật khẩu xác nhận không khớp')}",
                status_code=303,
            )
        if len(new) < 6:
            return RedirectResponse(
                f"/account?pwd_error={quote('Mật khẩu phải từ 6 ký tự')}",
                status_code=303,
            )
        err = change_password_service(db, current_user, current, new)
        if err:
            return RedirectResponse(
                f"/account?pwd_error={quote(err)}", status_code=303
            )
        return RedirectResponse(
            f"/account?pwd_success={quote('Đổi mật khẩu thành công')}",
            status_code=303,
        )

    @app.post("/account/delete")
    def account_delete(
        request: Request,
        password: str = Form(...),
        db=Depends(get_db),
    ):
        current_user = get_current_user(request, db)
        if not current_user:
            return RedirectResponse("/login", status_code=303)
        err = delete_account_service(db, current_user, password)
        if err:
            return RedirectResponse(
                f"/account?del_error={quote(err)}", status_code=303
            )
        resp = RedirectResponse("/", status_code=303)
        resp.delete_cookie("mm_session")
        return resp

    # ---- API ----

    @app.post("/api/favorites/toggle/{movie_id}")
    def api_toggle_favorite(
        movie_id: int,
        request: Request,
        db=Depends(get_db),
    ):
        current_user = get_current_user(request, db)
        if not current_user:
            return JSONResponse(
                {"detail": "Chưa đăng nhập"}, status_code=401
            )
        favorited, count = toggle_favorite_service(
            db, current_user, movie_id
        )
        return JSONResponse({"favorited": favorited, "count": count})

    @app.get("/healthz")
    def healthz():
        return JSONResponse({
            "status": "ok",
            "db_ready": RUNTIME["db_ready"],
            "csv_movie_count": RUNTIME["csv_movie_count"],
        })

    return app


# ============================================================================
# CLI ENTRY
# ============================================================================

def main():
    if len(sys.argv) >= 2:
        cmd = sys.argv[1].lower()
        if cmd == "build":
            build_pipeline()
            return
        if cmd == "load":
            load_db()
            return
        if cmd == "serve":
            import uvicorn
            app = create_app()
            port = int(os.getenv("PORT", "8000"))
            print(f"[MovieMatch] INFO: Serving on http://0.0.0.0:{port}")
            uvicorn.run(app, host="0.0.0.0", port=port)
            return
        if cmd == "help":
            print_setup_help()
            return
    print_setup_help()


if __name__ == "__main__":
    main()
