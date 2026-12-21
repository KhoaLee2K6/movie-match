"""
MovieMatch — single-file complete application.

Commands:
    python moviematch.py build    # build data CSVs from MovieLens
    python moviematch.py load     # load CSVs into PostgreSQL
    python moviematch.py setup    # build + load (one-shot)
    python moviematch.py serve    # start web server (default)
    python moviematch.py help     # print setup instructions for current OS

Environment variables:
    DATABASE_URL   PostgreSQL connection string
                   default: postgresql+psycopg://postgres:postgres@localhost:5432/moviematch

Data layout:
    Place 4 MovieLens CSVs in ./data/ml-latest-small/:
        movies.csv, ratings.csv, links.csv, tags.csv

================================================================================
SETUP — LINUX / MACOS (bash / zsh)
================================================================================
    # 1) Create database (requires PostgreSQL installed locally)
    createdb moviematch
    # or: psql -U postgres -c "CREATE DATABASE moviematch;"

    # 2) Export connection string
    export DATABASE_URL='postgresql+psycopg://postgres:postgres@localhost:5432/moviematch'

    # 3) Build ready CSVs from MovieLens sources (needs pandas/numpy/scipy/sklearn)
    python moviematch.py build

    # 4) Load CSVs into PostgreSQL
    python moviematch.py load

    # 5) Run web server
    python moviematch.py serve

    # 6) Open http://localhost:8000

================================================================================
SETUP — WINDOWS POWERSHELL
================================================================================
    # 1) Create database (run in a shell where psql/createdb is in PATH)
    createdb moviematch
    # or: psql -U postgres -c "CREATE DATABASE moviematch;"

    # 2) Set environment variable for THIS session
    $env:DATABASE_URL = 'postgresql+psycopg://postgres:postgres@localhost:5432/moviematch'

    # 3) Build + load + serve (or run each step separately)
    python moviematch.py build
    python moviematch.py load
    python moviematch.py serve

    # Note: in PowerShell, `export` does NOT exist. Use `$env:VAR = 'value'`.
    # Note: `$env:` only lasts for the current PowerShell window. Use
    #       System Properties → Environment Variables, or
    #       `[Environment]::SetEnvironmentVariable('DATABASE_URL', '...', 'User')`
    #       for a permanent setting.

================================================================================
SETUP — WINDOWS CMD (Command Prompt)
================================================================================
    # 1) Create database
    createdb moviematch
    # or: psql -U postgres -c "CREATE DATABASE moviematch;"

    # 2) Set environment variable for THIS session
    set DATABASE_URL=postgresql+psycopg://postgres:postgres@localhost:5432/moviematch

    # 3) Build + load + serve
    python moviematch.py build
    python moviematch.py load
    python moviematch.py serve

    # Note: CMD uses `set VAR=value` — NO quotes around value, NO `$env:`.
    # Note: `set` only lasts for the current CMD window. For a permanent setting:
    #       setx DATABASE_URL "postgresql+psycopg://postgres:postgres@localhost:5432/moviematch"
    #       (then open a NEW CMD window for it to take effect)

================================================================================
DEPLOY — RENDER.COM
================================================================================
    1) Create a PostgreSQL instance on Render (same region as Web Service).
    2) Copy the "Internal Database URL".
    3) Web Service → Environment → add:
           Key:   DATABASE_URL
           Value: <Internal Database URL>
    4) Redeploy.
    5) Commit the 4 ready CSVs (movies_ready.csv, links_ready.csv,
       tags_ready.csv, similarities_ready.csv) to the repo, then in
       Render Shell run:  python moviematch.py load
       (pandas/numpy/scipy/sklearn are NOT in requirements.txt — build locally.)
    6) Verify:  https://<app>.onrender.com/health
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

# ============================================================================
# CONFIGURATION
# ============================================================================

ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "data"
SOURCE_DIR = DATA_DIR / "ml-latest-small"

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

DEFAULT_DATABASE_URL = (
    "postgresql+psycopg://postgres:postgres@localhost:5432/moviematch"
)


def normalize_database_url(url: str) -> str:
    if url.startswith("postgres://"):
        return url.replace("postgres://", "postgresql+psycopg://", 1)
    if url.startswith("postgresql://"):
        return url.replace("postgresql://", "postgresql+psycopg://", 1)
    return url


DATABASE_URL = normalize_database_url(
    os.getenv("DATABASE_URL", DEFAULT_DATABASE_URL)
)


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

CREATE INDEX IF NOT EXISTS idx_movies_lower_title
    ON movies (LOWER(title));

CREATE UNIQUE INDEX IF NOT EXISTS idx_similarity_movie_rank
    ON movie_similarities (movie_id, rank);

CREATE INDEX IF NOT EXISTS idx_tags_movie_count
    ON movie_tags (movie_id, tag_count DESC);
"""


# ============================================================================
# BUILD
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
    ).rename(columns={
        "movieId": "movie_id",
        "imdbId": "imdb_id",
        "tmdbId": "tmdb_id",
    })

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
        (
            filtered["centered"].to_numpy(),
            (movie_codes, user_codes),
        ),
        shape=(len(movie_ids), int(user_codes.max()) + 1),
        dtype=np.float32,
    )

    observed = csr_matrix(
        (
            np.ones(len(filtered), dtype=np.int16),
            (movie_codes, user_codes),
        ),
        shape=matrix.shape,
        dtype=np.int16,
    )

    movie_ids_array = movie_ids.to_numpy(dtype=np.int32)

    n_neighbors = min(CANDIDATE_K + 1, matrix.shape[0])
    model = NearestNeighbors(
        metric="cosine",
        algorithm="brute",
        n_neighbors=n_neighbors,
        n_jobs=-1,
    )
    model.fit(matrix)
    distances, neighbor_indices = model.kneighbors(matrix)

    rows: list[dict] = []
    for source_index, source_movie_id in enumerate(movie_ids_array):
        candidates: list[tuple[int, float, int]] = []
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
            final_similarity = raw * weight
            candidates.append((target_movie_id, final_similarity, common))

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
    print(f"Sparse matrix: {matrix.shape}, nonzero={matrix.nnz:,}")


# ============================================================================
# LOAD
# ============================================================================

def load_db() -> None:
    import psycopg

    for path in (MOVIES_READY, SIMILARITIES_READY, LINKS_READY, TAGS_READY):
        if not path.exists():
            raise FileNotFoundError(
                f"Missing ready data: {path}\n"
                f"Run: python {Path(__file__).name} build"
            )

    pg_url = DATABASE_URL.replace(
        "postgresql+psycopg://", "postgresql://", 1
    )

    with psycopg.connect(pg_url) as conn:
        with conn.cursor() as cur:
            for statement in SCHEMA_SQL.split(";"):
                statement = statement.strip()
                if statement:
                    cur.execute(statement)

            cur.execute(
                "TRUNCATE movie_tags, movie_links, "
                "movie_similarities, movies;"
            )

            with cur.copy(
                "COPY movies "
                "(movie_id, title, genres, average_rating, rating_count) "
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
                "(movie_id, similar_movie_id, similarity, "
                "common_raters, rank) "
                "FROM STDIN WITH (FORMAT CSV, HEADER TRUE)"
            ) as copy:
                with SIMILARITIES_READY.open("r", encoding="utf-8") as src:
                    while chunk := src.read(1024 * 1024):
                        copy.write(chunk)

            cur.execute("ANALYZE movies;")
            cur.execute("ANALYZE movie_links;")
            cur.execute("ANALYZE movie_tags;")
            cur.execute("ANALYZE movie_similarities;")

            cur.execute("SELECT COUNT(*) FROM movies;")
            movie_count = cur.fetchone()[0]
            cur.execute("SELECT COUNT(*) FROM movie_links;")
            link_count = cur.fetchone()[0]
            cur.execute("SELECT COUNT(*) FROM movie_tags;")
            tag_count = cur.fetchone()[0]
            cur.execute("SELECT COUNT(*) FROM movie_similarities;")
            similarity_count = cur.fetchone()[0]

        conn.commit()

    print(f"Loaded {movie_count:,} movies.")
    print(f"Loaded {link_count:,} link rows.")
    print(f"Loaded {tag_count:,} tag rows.")
    print(f"Loaded {similarity_count:,} similarity rows.")


# ============================================================================
# HELP (OS-aware setup guide)
# ============================================================================

def print_setup_help() -> None:
    """Print setup commands tailored to the current OS."""
    is_windows = os.name == "nt"
    shell = os.environ.get("COMSPEC", "")
    is_powershell = is_windows and "powershell" in shell.lower()

    print("MovieMatch — setup guide for your OS")
    print("=" * 70)

    if is_windows:
        if is_powershell:
            print("Detected: Windows PowerShell")
            print()
            print("  createdb moviematch")
            print(f"  $env:DATABASE_URL = '{DEFAULT_DATABASE_URL}'")
            print("  python moviematch.py build")
            print("  python moviematch.py load")
            print("  python moviematch.py serve")
            print()
            print("Permanent (User scope):")
            print("  [Environment]::SetEnvironmentVariable(")
            print(f"    'DATABASE_URL', '{DEFAULT_DATABASE_URL}', 'User')")
        else:
            print("Detected: Windows CMD")
            print()
            print("  createdb moviematch")
            print(f"  set DATABASE_URL={DEFAULT_DATABASE_URL}")
            print("  python moviematch.py build")
            print("  python moviematch.py load")
            print("  python moviematch.py serve")
            print()
            print("Permanent (User scope):")
            print(f'  setx DATABASE_URL "{DEFAULT_DATABASE_URL}"')
            print("  (then open a NEW CMD window)")
    else:
        print("Detected: Linux / macOS (bash / zsh)")
        print()
        print("  createdb moviematch")
        print(f"  export DATABASE_URL='{DEFAULT_DATABASE_URL}'")
        print("  python moviematch.py build")
        print("  python moviematch.py load")
        print("  python moviematch.py serve")
        print()
        print("Add to ~/.bashrc or ~/.zshrc to make it permanent:")
        print(f"  export DATABASE_URL='{DEFAULT_DATABASE_URL}'")

    print()
    print("Note: `scripts/load_to_postgres.py` does NOT exist in this project.")
    print("      Use `python moviematch.py load` (or `setup` for build+load).")
    print()
    print("Render.com deploy:")
    print("  1) Create PostgreSQL on Render, copy Internal Database URL")
    print("  2) Web Service → Environment → DATABASE_URL = <that URL>")
    print("  3) Commit the 4 *_ready.csv files to the repo")
    print("  4) In Render Shell: python moviematch.py load")
    print("  5) Open https://<your-app>.onrender.com/health")


# ============================================================================
# WEB APP
# ============================================================================

def create_app():
    from fastapi import Depends, FastAPI, HTTPException, Query
    from fastapi.responses import HTMLResponse
    from jinja2 import DictLoader, Environment
    from sqlalchemy import bindparam, create_engine, text
    from sqlalchemy.orm import sessionmaker

    engine = create_engine(
        DATABASE_URL,
        pool_pre_ping=True,
        pool_size=2,
        max_overflow=1,
        pool_timeout=10,
        pool_recycle=300,
    )

    SessionLocal = sessionmaker(
        bind=engine,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
    )

    # --- Tự tạo các bảng còn thiếu (tránh UndefinedTable khi nâng cấp schema) ---
    try:
        with engine.begin() as conn:
            for statement in SCHEMA_SQL.split(";"):
                statement = statement.strip()
                if statement:
                    conn.execute(text(statement))
    except Exception as exc:
        print(f"[MovieMatch] WARN: schema init failed: {exc}")
        print("[MovieMatch] HINT: check DATABASE_URL env variable.")

    def get_db():
        db = SessionLocal()
        try:
            yield db
        finally:
            db.close()

    SEARCH_MOVIES = text("""
        SELECT movie_id, title, genres, average_rating, rating_count
        FROM movies
        WHERE LOWER(title) LIKE LOWER(:pattern)
        ORDER BY rating_count DESC, average_rating DESC
        LIMIT :limit
    """)

    GET_MOVIE = text("""
        SELECT
            m.movie_id, m.title, m.genres,
            m.average_rating, m.rating_count,
            l.imdb_id, l.tmdb_id
        FROM movies AS m
        LEFT JOIN movie_links AS l ON l.movie_id = m.movie_id
        WHERE m.movie_id = :movie_id
    """)

    GET_SIMILAR_MOVIES = text("""
        SELECT
            m.movie_id, m.title, m.genres,
            m.average_rating, m.rating_count,
            s.similarity, s.common_raters, s.rank,
            l.imdb_id, l.tmdb_id
        FROM movie_similarities AS s
        JOIN movies AS m ON m.movie_id = s.similar_movie_id
        LEFT JOIN movie_links AS l ON l.movie_id = m.movie_id
        WHERE s.movie_id = :movie_id
        ORDER BY s.rank
        LIMIT :limit
    """)

    GET_TAGS_FOR_MOVIES = text("""
        SELECT movie_id, tag, tag_count
        FROM movie_tags
        WHERE movie_id IN :movie_ids
        ORDER BY movie_id, tag_count DESC
    """)

    BASE_HTML = """<!doctype html>
<html lang="vi">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{% block title %}MovieMatch{% endblock %}</title>
  <style>
    :root {
      --bg: #f6f7fb; --surface: #fff; --text: #18202a;
      --muted: #667085; --accent: #5b4bdb; --border: #e5e7eb;
    }
    * { box-sizing: border-box; }
    body {
      margin: 0;
      font-family: Inter, system-ui, -apple-system, "Segoe UI", sans-serif;
      color: var(--text);
      background: var(--bg);
    }
    .site-header {
      display: flex; justify-content: space-between; align-items: center;
      padding: 18px max(20px, calc((100% - 1040px) / 2));
      background: var(--surface);
      border-bottom: 1px solid var(--border);
    }
    .brand { color: var(--text); font-weight: 800; text-decoration: none; }
    .docs-link, .back { color: var(--accent); text-decoration: none; }
    .container {
      width: min(1040px, calc(100% - 40px));
      margin: 0 auto; padding: 52px 0;
    }
    .hero, .selected {
      padding: 44px; border-radius: 24px;
      background: #ece9ff; margin-bottom: 34px;
    }
    .eyebrow {
      color: var(--accent); font-weight: 800;
      letter-spacing: .12em; font-size: .78rem;
    }
    h1 { font-size: clamp(2rem, 5vw, 3.6rem); line-height: 1.05; margin: 10px 0 16px; }
    h2 { margin-top: 34px; }
    .search { display: flex; gap: 10px; margin-top: 26px; }
    .search input {
      flex: 1; min-width: 0; padding: 14px 16px;
      border: 1px solid var(--border); border-radius: 12px;
      font-size: 1rem;
    }
    button {
      border: 0; border-radius: 12px; padding: 14px 20px;
      color: #fff; background: var(--accent);
      font-weight: 700; cursor: pointer;
    }
    .grid {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(245px, 1fr));
      gap: 16px;
    }
    .card {
      position: relative; display: block; padding: 22px;
      border: 1px solid var(--border); border-radius: 16px;
      background: var(--surface); color: var(--text);
      text-decoration: none;
      box-shadow: 0 6px 24px rgba(16,24,40,.05);
    }
    .card h3 { margin: 0 0 10px; }
    .card p, .card small { color: var(--muted); }
    .rank {
      position: absolute; right: 16px; top: 16px;
      color: var(--accent); font-weight: 800;
    }
    .tags { display: flex; flex-wrap: wrap; gap: 6px; margin: 8px 0 10px; }
    .tag {
      display: inline-block; padding: 2px 8px;
      background: #eef2ff; color: var(--accent);
      border-radius: 999px; font-size: .72rem; font-weight: 600;
    }
    .imdb {
      display: inline-block; margin-top: 8px;
      color: var(--accent); text-decoration: none;
      font-size: .85rem; font-weight: 600;
    }
    @media (max-width: 620px) {
      .container { padding-top: 28px; }
      .hero, .selected { padding: 26px; }
      .search { flex-direction: column; }
    }
  </style>
</head>
<body>
  <header class="site-header">
    <a class="brand" href="/">MovieMatch</a>
    <a class="docs-link" href="/docs">API Docs</a>
  </header>
  <main class="container">
    {% block content %}{% endblock %}
  </main>
</body>
</html>
"""

    INDEX_HTML = """{% extends "base.html" %}
{% block title %}Tim phim - MovieMatch{% endblock %}
{% block content %}
<section class="hero">
  <p class="eyebrow">MOVIELENS RECOMMENDER</p>
  <h1>Tim mot bo phim ban thich</h1>
  <p>Chon mot phim de xem cac phim co mau danh gia tuong tu.</p>
  <form class="search" method="get" action="/">
    <input name="q" value="{{ query }}" placeholder="Vi du: Toy Story" required>
    <button type="submit">Tim phim</button>
  </form>
</section>
{% if query %}
<section>
  <h2>Ket qua cho &ldquo;{{ query }}&rdquo;</h2>
  {% if movies %}
    <div class="grid">
      {% for movie in movies %}
      <a class="card" href="/recommendations/{{ movie.movie_id }}">
        <h3>{{ movie.title }}</h3>
        <p>{{ movie.genres | replace('|', ' / ') }}</p>
        <small>
          {{ "%.2f" | format(movie.average_rating) }}/5 /
          {{ movie.rating_count }} luot
        </small>
      </a>
      {% endfor %}
    </div>
  {% else %}
    <p>Khong tim thay phim phu hop.</p>
  {% endif %}
</section>
{% endif %}
{% endblock %}
"""

    RECOMMENDATIONS_HTML = """{% extends "base.html" %}
{% block title %}Goi y cho {{ movie.title }}{% endblock %}
{% block content %}
<a class="back" href="/">&larr; Tim phim khac</a>
<section class="selected">
  <p class="eyebrow">PHIM DA CHON</p>
  <h1>{{ movie.title }}</h1>
  <p>{{ movie.genres | replace('|', ' / ') }}</p>
  {% if movie.tags %}
  <div class="tags">
    {% for tag in movie.tags[:10] %}<span class="tag">{{ tag }}</span>{% endfor %}
  </div>
  {% endif %}
  <small>
    {{ "%.2f" | format(movie.average_rating) }}/5 /
    {{ movie.rating_count }} luot danh gia
  </small>
  {% if movie.imdb_id %}
  <br><a class="imdb" href="https://www.imdb.com/title/tt{{ movie.imdb_id }}/" target="_blank" rel="noopener">View on IMDb &rarr;</a>
  {% endif %}
</section>
<h2>Phim tuong tu</h2>
{% if recommendations %}
  <div class="grid">
    {% for item in recommendations %}
    <article class="card">
      <span class="rank">#{{ item.rank }}</span>
      <h3>{{ item.title }}</h3>
      <p>{{ item.genres | replace('|', ' / ') }}</p>
      {% if item.tags %}
      <div class="tags">
        {% for tag in item.tags[:6] %}<span class="tag">{{ tag }}</span>{% endfor %}
      </div>
      {% endif %}
      <small>
        Tuong dong {{ "%.3f" | format(item.similarity) }} /
        {{ item.common_raters }} nguoi danh gia chung /
        {{ "%.2f" | format(item.average_rating) }}/5
      </small>
      {% if item.imdb_id %}
      <br><a class="imdb" href="https://www.imdb.com/title/tt{{ item.imdb_id }}/" target="_blank" rel="noopener">IMDb &rarr;</a>
      {% endif %}
    </article>
    {% endfor %}
  </div>
{% else %}
  <p>Phim nay chua co du du lieu de tao goi y dang tin cay.</p>
{% endif %}
{% endblock %}
"""

    env = Environment(
        loader=DictLoader({
            "base.html": BASE_HTML,
            "index.html": INDEX_HTML,
            "recommendations.html": RECOMMENDATIONS_HTML,
        }),
        autoescape=True,
    )

    def fetch_tags(db, movie_ids: list[int]) -> dict[int, list[str]]:
        if not movie_ids:
            return {}
        stmt = GET_TAGS_FOR_MOVIES.bindparams(
            bindparam("movie_ids", expanding=True)
        )
        rows = db.execute(stmt, {"movie_ids": movie_ids}).mappings().all()
        result: dict[int, list[str]] = {}
        for row in rows:
            result.setdefault(int(row["movie_id"]), []).append(row["tag"])
        return result

    app = FastAPI(
        title="MovieMatch",
        description=(
            "He thong goi y phim MovieLens theo "
            "item-item collaborative filtering."
        ),
        version="1.0.0",
    )

    @app.get("/", response_class=HTMLResponse, include_in_schema=False)
    def home(
        q: str = Query(default="", max_length=100),
        db=Depends(get_db),
    ):
        movies = []
        clean_query = q.strip()
        if clean_query:
            rows = db.execute(
                SEARCH_MOVIES,
                {"pattern": f"%{clean_query}%", "limit": 20},
            ).mappings().all()
            movies = [dict(row) for row in rows]

        html = env.get_template("index.html").render(
            query=clean_query,
            movies=movies,
        )
        return HTMLResponse(html)

    @app.get(
        "/recommendations/{movie_id}",
        response_class=HTMLResponse,
        include_in_schema=False,
    )
    def recommendation_page(
        movie_id: int,
        db=Depends(get_db),
    ):
        movie = db.execute(
            GET_MOVIE, {"movie_id": movie_id}
        ).mappings().first()
        if movie is None:
            raise HTTPException(
                status_code=404, detail="Khong tim thay phim."
            )

        recommendations = [
            dict(row)
            for row in db.execute(
                GET_SIMILAR_MOVIES,
                {"movie_id": movie_id, "limit": 20},
            ).mappings().all()
        ]

        all_ids = [movie_id] + [r["movie_id"] for r in recommendations]
        tags_map = fetch_tags(db, all_ids)

        movie_dict = dict(movie)
        movie_dict["tags"] = tags_map.get(movie_id, [])
        for rec in recommendations:
            rec["tags"] = tags_map.get(rec["movie_id"], [])

        html = env.get_template("recommendations.html").render(
            movie=movie_dict,
            recommendations=recommendations,
        )
        return HTMLResponse(html)

    @app.get("/api/movies", tags=["Movies"])
    def search_movies_api(
        q: str = Query(min_length=1, max_length=100),
        limit: int = Query(default=10, ge=1, le=50),
        db=Depends(get_db),
    ):
        rows = db.execute(
            SEARCH_MOVIES,
            {"pattern": f"%{q.strip()}%", "limit": limit},
        ).mappings().all()
        return [dict(row) for row in rows]

    @app.get(
        "/api/movies/{movie_id}/similar",
        tags=["Recommendations"],
    )
    def similar_movies_api(
        movie_id: int,
        limit: int = Query(default=20, ge=1, le=20),
        db=Depends(get_db),
    ):
        movie = db.execute(
            GET_MOVIE, {"movie_id": movie_id}
        ).mappings().first()
        if movie is None:
            raise HTTPException(
                status_code=404, detail="Khong tim thay phim."
            )

        recommendations = [
            dict(row)
            for row in db.execute(
                GET_SIMILAR_MOVIES,
                {"movie_id": movie_id, "limit": limit},
            ).mappings().all()
        ]

        all_ids = [movie_id] + [r["movie_id"] for r in recommendations]
        tags_map = fetch_tags(db, all_ids)

        movie_dict = dict(movie)
        movie_dict["tags"] = tags_map.get(movie_id, [])
        for rec in recommendations:
            rec["tags"] = tags_map.get(rec["movie_id"], [])

        return {
            "movie": movie_dict,
            "recommendations": recommendations,
        }

    @app.get("/health", include_in_schema=False)
    def health(db=Depends(get_db)):
        try:
            db.execute(text("SELECT 1"))
            tables = {}
            for t in ("movies", "movie_links", "movie_tags", "movie_similarities"):
                tables[t] = db.execute(
                    text(f"SELECT COUNT(*) FROM {t}")
                ).scalar()
            return {
                "status": "ok",
                "database": "connected",
                "tables": tables,
            }
        except Exception as exc:
            return {
                "status": "error",
                "database": "error",
                "detail": str(exc),
            }

    return app


# ============================================================================
# MODULE-LEVEL ASGI APP
# ============================================================================

app = create_app()


# ============================================================================
# ENTRYPOINT
# ============================================================================

def main() -> None:
    cmd = sys.argv[1] if len(sys.argv) > 1 else "serve"

    if cmd == "build":
        build_pipeline()
    elif cmd == "load":
        load_db()
    elif cmd == "setup":
        build_pipeline()
        load_db()
    elif cmd == "help":
        print_setup_help()
    elif cmd == "serve":
        import uvicorn
        app = create_app()
        print("MovieMatch running at http://localhost:8000")
        print("API docs at        http://localhost:8000/docs")
        print(f"Database URL:      {DATABASE_URL}")
        uvicorn.run(app, host="0.0.0.0", port=8000)
    else:
        print(__doc__)
        sys.exit(1)


if __name__ == "__main__":
    main()
