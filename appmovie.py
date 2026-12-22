"""
MovieMatch — single-file complete application.

Reads 4 MovieLens source CSVs (movies/ratings/links/tags).
If *_ready.csv exists → uses them (fast path).
If not → loads source CSVs and computes similarities on-the-fly in pure Python.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from collections import defaultdict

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
# Pure-Python similarity cap (avoid slow startup on huge datasets)
PURE_PYTHON_MAX_RATINGS = 300_000

DEFAULT_DATABASE_URL = (
    "postgresql+psycopg://postgres:postgres@localhost:5432/moviematch"
)

RENDER_DATABASE_URL_FALLBACK = (
    "postgresql+psycopg://moviematch_htgl_user:"
    "rleNhRmd7K5hUf7P5EVOsAvQleR46dNA@"
    "dpg-dckvf4bl550s73fpvsgg-a/moviematch_htgl"
)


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
# BUILD (offline, needs pandas/scipy/sklearn)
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

            for t in ("movies", "movie_links", "movie_tags", "movie_similarities"):
                cur.execute(f"ANALYZE {t};")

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
# HELP
# ============================================================================

def print_setup_help() -> None:
    is_windows = os.name == "nt"
    shell = os.environ.get("COMSPEC", "")
    is_powershell = is_windows and "powershell" in shell.lower()

    print("MovieMatch — setup guide for your OS")
    print("=" * 70)

    if is_windows:
        if is_powershell:
            print("Detected: Windows PowerShell\n")
            print("  createdb moviematch")
            print(f"  $env:DATABASE_URL = '{DEFAULT_DATABASE_URL}'")
        else:
            print("Detected: Windows CMD\n")
            print("  createdb moviematch")
            print(f"  set DATABASE_URL={DEFAULT_DATABASE_URL}")
    else:
        print("Detected: Linux / macOS\n")
        print("  createdb moviematch")
        print(f"  export DATABASE_URL='{DEFAULT_DATABASE_URL}'")

    print("  python moviematch.py build")
    print("  python moviematch.py load")
    print("  python moviematch.py serve")
    print()
    print("Render.com deploy:")
    print("  1) Create PostgreSQL on Render, copy Internal Database URL")
    print("  2) Web Service → Environment → DATABASE_URL = <that URL>")
    print("  3) Commit the 4 *_ready.csv files to the repo")
    print("  4) In Render Shell: python moviematch.py load")
    print("  5) Open https://<your-app>.onrender.com/health")


# ============================================================================
# PURE-PYTHON SIMILARITY COMPUTATION
# Used by fallback when similarities_ready.csv does not exist.
# User-centric approach: O(u × r_u²) instead of O(m²).
# ============================================================================

def compute_similarities_pure_python(
    movies_by_id: dict[int, dict],
    ratings_pairs: list[tuple[int, int, float]],
) -> dict[int, list[dict]]:
    """Compute item-item adjusted cosine + significance weighting.

    Args:
        movies_by_id: {movie_id: {...}}
        ratings_pairs: list of (user_id, movie_id, rating)

    Returns:
        {movie_id: [{movie_id, similar_movie_id, similarity,
                     common_raters, rank}, ...]}
    """
    if not ratings_pairs:
        return {}

    # Build user -> {movie: rating} and movie counts
    user_ratings: dict[int, dict[int, float]] = defaultdict(dict)
    movie_counts: dict[int, int] = defaultdict(int)

    for uid, mid, rating in ratings_pairs:
        if mid not in movies_by_id:
            continue
        user_ratings[uid][mid] = rating
        movie_counts[mid] += 1

    if not user_ratings:
        return {}

    # Compute user means
    user_means = {
        uid: sum(r.values()) / len(r.values())
        for uid, r in user_ratings.items() if r
    }

    # Filter movies with >= MIN_RATINGS_PER_MOVIE
    valid_movies = {mid for mid, cnt in movie_counts.items()
                    if cnt >= MIN_RATINGS_PER_MOVIE}

    if len(valid_movies) < 2:
        return {}

    # Centered ratings per movie (only for valid movies)
    # and norms
    norms: dict[int, float] = {}
    for uid, ratings in user_ratings.items():
        mean = user_means[uid]
        for mid, rating in ratings.items():
            if mid not in valid_movies:
                continue
            # store centered rating inside a per-movie dict built later
            # for norm computation we accumulate here:
            pass

    # Build per-movie centered ratings: {mid: {uid: centered}}
    centered: dict[int, dict[int, float]] = {mid: {} for mid in valid_movies}
    for uid, ratings in user_ratings.items():
        mean = user_means[uid]
        for mid, rating in ratings.items():
            if mid in valid_movies:
                centered[mid][uid] = rating - mean

    # Compute norms
    for mid, r in centered.items():
        sq = sum(v * v for v in r.values())
        norms[mid] = sq ** 0.5 if sq > 0 else 0.0

    # User-centric pair accumulation: for each user,
    # for each pair of movies they rated → accumulate dot + count
    dot_products: dict[tuple[int, int], float] = defaultdict(float)
    common_counts: dict[tuple[int, int], int] = defaultdict(int)

    for uid, ratings in user_ratings.items():
        mean = user_means[uid]
        valid_rated = [
            (mid, rating - mean)
            for mid, rating in ratings.items()
            if mid in valid_movies
        ]
        n = len(valid_rated)
        for i in range(n):
            mid1, r1 = valid_rated[i]
            for j in range(i + 1, n):
                mid2, r2 = valid_rated[j]
                key = (mid1, mid2) if mid1 < mid2 else (mid2, mid1)
                dot_products[key] += r1 * r2
                common_counts[key] += 1

    # Build similarity lists
    similarities: dict[int, list[tuple[int, float, int]]] = defaultdict(list)
    for (mid1, mid2), dot in dot_products.items():
        common = common_counts[(mid1, mid2)]
        if common < MIN_COMMON_RATERS:
            continue
        n1, n2 = norms[mid1], norms[mid2]
        if n1 == 0 or n2 == 0:
            continue
        cosine = dot / (n1 * n2)
        weight = min(common / SIGNIFICANCE_THRESHOLD, 1.0)
        final = cosine * weight
        if final <= 0:
            continue
        similarities[mid1].append((mid2, final, common))
        similarities[mid2].append((mid1, final, common))

    # Sort, take top FINAL_K, attach rank
    result: dict[int, list[dict]] = {}
    for mid, lst in similarities.items():
        lst.sort(key=lambda x: (x[1], x[2]), reverse=True)
        result[mid] = [
            {
                "movie_id": mid,
                "similar_movie_id": m2,
                "similarity": round(s, 6),
                "common_raters": c,
                "rank": rank,
            }
            for rank, (m2, s, c) in enumerate(lst[:FINAL_K], start=1)
        ]

    return result


# ============================================================================
# FALLBACK STORE — reads ready CSVs, source CSVs, or demo data
# ============================================================================

def build_fallback_store() -> dict:
    """Load data into memory in priority order:
        1. *_ready.csv (pre-computed; fastest)
        2. Source MovieLens CSVs → compute similarities in pure Python
        3. Built-in demo set (last resort)
    """
    import csv
    import time

    movies_by_id: dict[int, dict] = {}
    links_by_id: dict[int, dict] = {}
    tags_by_id: dict[int, list[str]] = {}
    similar_by_id: dict[int, list[dict]] = {}

    # ------------------------------------------------------------------
    # Phase 1 — ready CSVs (preferred)
    # ------------------------------------------------------------------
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

        if movies_by_id:
            print(f"[MovieMatch] INFO: Fallback loaded from ready CSVs: "
                  f"{len(movies_by_id):,} movies, {len(similar_by_id):,} "
                  f"movies with similarities.")
    except Exception as exc:
        print(f"[MovieMatch] WARN: ready-CSV fallback load failed: {exc}")

    # ------------------------------------------------------------------
    # Phase 2 — source CSVs (movies + ratings + links + tags)
    # ------------------------------------------------------------------
    ratings_pairs: list[tuple[int, int, float]] = []

    if not movies_by_id and MOVIES_SOURCE.exists():
        try:
            with MOVIES_SOURCE.open("r", encoding="utf-8", newline="") as f:
                for row in csv.DictReader(f):
                    try:
                        mid = int(row["movieId"])
                    except Exception:
                        continue
                    movies_by_id[mid] = {
                        "movie_id": mid,
                        "title": row.get("title") or "",
                        "genres": row.get("genres") or "",
                        "average_rating": 0.0,
                        "rating_count": 0,
                    }

            if RATINGS_SOURCE.exists():
                sums: dict[int, float] = {}
                counts: dict[int, int] = {}
                with RATINGS_SOURCE.open("r", encoding="utf-8", newline="") as f:
                    for row in csv.DictReader(f):
                        try:
                            uid = int(row["userId"])
                            mid = int(row["movieId"])
                            rating = float(row["rating"])
                        except Exception:
                            continue
                        if mid not in movies_by_id:
                            continue
                        sums[mid] = sums.get(mid, 0.0) + rating
                        counts[mid] = counts.get(mid, 0) + 1
                        ratings_pairs.append((uid, mid, rating))

                for mid, cnt in counts.items():
                    if mid in movies_by_id and cnt > 0:
                        movies_by_id[mid]["rating_count"] = cnt
                        movies_by_id[mid]["average_rating"] = round(sums[mid] / cnt, 4)

            print(f"[MovieMatch] INFO: Loaded {len(movies_by_id):,} movies, "
                  f"{len(ratings_pairs):,} ratings from source CSVs.")
        except Exception as exc:
            print(f"[MovieMatch] WARN: source movies/ratings load failed: {exc}")

    # links from source
    if not links_by_id and LINKS_SOURCE.exists():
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
                    links_by_id[mid] = {"imdb_id": imdb, "tmdb_id": tmdb}
            print(f"[MovieMatch] INFO: Loaded {len(links_by_id):,} links.")
        except Exception as exc:
            print(f"[MovieMatch] WARN: source links load failed: {exc}")

    # tags from source
    if not tags_by_id and TAGS_SOURCE.exists():
        try:
            tag_counts: dict[int, dict[str, int]] = {}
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
                tags_by_id[mid] = [t for t, _ in top]
            print(f"[MovieMatch] INFO: Loaded tags for {len(tags_by_id):,} movies.")
        except Exception as exc:
            print(f"[MovieMatch] WARN: source tags load failed: {exc}")

    # ------------------------------------------------------------------
    # Phase 2.5 — compute similarities from ratings (pure Python)
    # ------------------------------------------------------------------
    if (not similar_by_id
            and ratings_pairs
            and movies_by_id
            and len(ratings_pairs) <= PURE_PYTHON_MAX_RATINGS):
        try:
            t0 = time.time()
            print(f"[MovieMatch] INFO: Computing similarities for "
                  f"{len(ratings_pairs):,} ratings (pure Python)...")
            computed = compute_similarities_pure_python(
                movies_by_id, ratings_pairs
            )
            similar_by_id = computed
            elapsed = time.time() - t0
            print(f"[MovieMatch] INFO: Computed similarities for "
                  f"{len(computed):,} movies in {elapsed:.1f}s.")
        except Exception as exc:
            print(f"[MovieMatch] WARN: pure-Python similarity computation failed: {exc}")
    elif (not similar_by_id
          and ratings_pairs
          and len(ratings_pairs) > PURE_PYTHON_MAX_RATINGS):
        print(f"[MovieMatch] WARN: {len(ratings_pairs):,} ratings exceeds "
              f"pure-Python cap ({PURE_PYTHON_MAX_RATINGS:,}); "
              f"skipping similarity computation. Run `python moviematch.py build` "
              f"locally and commit similarities_ready.csv.")

    # ------------------------------------------------------------------
    # Phase 3 — demo data (last resort)
    # ------------------------------------------------------------------
    if not movies_by_id:
        print("[MovieMatch] WARN: no CSV data found; using built-in demo set.")
        demo_movies = [
            (1, "Toy Story (1995)", "Adventure|Animation|Children|Comedy|Fantasy", 3.92, 215),
            (2, "Jumanji (1995)", "Adventure|Children|Fantasy", 3.39, 110),
            (3, "Grumpier Old Men (1995)", "Comedy|Romance", 3.25, 52),
            (6, "Heat (1995)", "Action|Crime|Thriller", 3.95, 120),
            (10, "GoldenEye (1995)", "Action|Adventure|Thriller", 3.55, 88),
            (260, "Star Wars: Episode IV - A New Hope (1977)", "Action|Adventure|Sci-Fi", 4.23, 250),
            (296, "Pulp Fiction (1994)", "Comedy|Crime|Drama|Thriller", 4.19, 300),
            (318, "Shawshank Redemption, The (1994)", "Crime|Drama", 4.43, 317),
            (356, "Forrest Gump (1994)", "Comedy|Drama|Romance|War", 4.08, 250),
            (589, "Terminator 2: Judgment Day (1991)", "Action|Sci-Fi|Thriller", 4.02, 210),
            (858, "Godfather, The (1972)", "Crime|Drama", 4.29, 180),
            (1036, "Jurassic Park (1993)", "Action|Adventure|Sci-Fi|Thriller", 3.77, 160),
            (1198, "Raiders of the Lost Ark (1981)", "Action|Adventure", 4.16, 190),
            (1214, "Alien (1979)", "Horror|Sci-Fi", 4.12, 170),
            (2571, "Matrix, The (1999)", "Action|Sci-Fi|Thriller", 4.19, 280),
        ]
        demo_links = {
            1: ("0114709", 862), 2: ("0113497", 8844), 3: ("0113228", 15602),
            6: ("0113277", 949), 10: ("0113189", 710), 260: ("0076759", 11),
            296: ("0110912", 680), 318: ("0111161", 278), 356: ("0109830", 13),
            589: ("0103064", 280), 858: ("0068646", 238), 1036: ("0107290", 329),
            1198: ("0082971", 85), 1214: ("0078748", 348), 2571: ("0133093", 603),
        }
        demo_tags = {
            1: ["pixar", "toys", "funny"],
            260: ["sci-fi", "classic", "space"],
            296: ["pulp", "crime", "tarantino"],
            318: ["prison", "drama", "hope"],
            2571: ["cyberpunk", "action", "sci-fi"],
        }
        for mid, title, genres, avg, cnt in demo_movies:
            movies_by_id[mid] = {
                "movie_id": mid, "title": title, "genres": genres,
                "average_rating": avg, "rating_count": cnt,
            }
            imdb, tmdb = demo_links.get(mid, (None, None))
            links_by_id[mid] = {"imdb_id": imdb, "tmdb_id": tmdb}
            tags_by_id[mid] = demo_tags.get(mid, [])

        demo_similar = {
            1: [(2, 0.45, 40, 1), (1036, 0.38, 35, 2), (260, 0.35, 30, 3)],
            260: [(2571, 0.52, 60, 1), (1198, 0.48, 55, 2), (1214, 0.41, 42, 3)],
            296: [(858, 0.50, 70, 1), (318, 0.44, 50, 2), (6, 0.39, 38, 3)],
            2571: [(260, 0.52, 60, 1), (589, 0.47, 45, 2), (1214, 0.40, 36, 3)],
        }
        for mid, lst in demo_similar.items():
            similar_by_id[mid] = [
                {"movie_id": mid, "similar_movie_id": smid,
                 "similarity": sim, "common_raters": common, "rank": rank}
                for smid, sim, common, rank in lst
            ]
            for smid, sim, common, rank in lst:
                if smid not in similar_by_id:
                    similar_by_id[smid] = [{
                        "movie_id": smid, "similar_movie_id": mid,
                        "similarity": sim, "common_raters": common, "rank": 1,
                    }]

    return {
        "movies": movies_by_id,
        "links": links_by_id,
        "tags": tags_by_id,
        "similarities": similar_by_id,
    }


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

    try:
        with engine.begin() as conn:
            for statement in SCHEMA_SQL.split(";"):
                statement = statement.strip()
                if statement:
                    conn.execute(text(statement))
    except Exception as exc:
        print(f"[MovieMatch] WARN: schema init failed: {exc}")
        print("[MovieMatch] HINT: check DATABASE_URL env variable.")

    fallback = build_fallback_store()

    def normalize_movie_row(row) -> dict:
        d = dict(row)
        d["average_rating"] = float(d.get("average_rating") or 0.0)
        d["rating_count"] = int(float(d.get("rating_count") or 0))
        if "similarity" in d:
            d["similarity"] = float(d.get("similarity") or 0.0)
        if "common_raters" in d:
            d["common_raters"] = int(float(d.get("common_raters") or 0))
        if "rank" in d:
            d["rank"] = int(float(d.get("rank") or 0))
        return d

    def fallback_search(query: str, limit: int = 20) -> list[dict]:
        q = query.lower().strip()
        found = [
            normalize_movie_row(m)
            for m in fallback["movies"].values()
            if q in (m.get("title") or "").lower()
        ]
        found.sort(
            key=lambda m: (m["rating_count"], m["average_rating"]),
            reverse=True,
        )
        return found[:limit]

    def fallback_get_movie(movie_id: int) -> dict | None:
        m = fallback["movies"].get(movie_id)
        if not m:
            return None
        l = fallback["links"].get(movie_id, {})
        return normalize_movie_row({
            **m,
            "imdb_id": l.get("imdb_id"),
            "tmdb_id": l.get("tmdb_id"),
        })

    def fallback_get_similar(movie_id: int, limit: int = 20) -> list[dict]:
        sims = fallback["similarities"].get(movie_id, [])[:limit]
        out = []
        for s in sims:
            target = fallback_get_movie(s["similar_movie_id"])
            if target:
                out.append(normalize_movie_row({
                    **target,
                    "similarity": s["similarity"],
                    "common_raters": s["common_raters"],
                    "rank": s["rank"],
                }))
        return out

    def fallback_fetch_tags(movie_ids: list[int]) -> dict[int, list[str]]:
        return {mid: fallback["tags"].get(mid, []) for mid in movie_ids}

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
    button:hover { opacity: .94; }
    .chips {
      display: flex; flex-wrap: wrap; align-items: center;
      gap: 8px; margin-top: 14px; font-size: .85rem; color: var(--muted);
    }
    .chip {
      display: inline-block; padding: 5px 12px;
      border-radius: 999px; border: 1px solid #d7d0ff;
      background: #fff; color: var(--accent);
      text-decoration: none; font-weight: 600;
      font-size: .82rem;
    }
    .chip:hover { background: #f3f0ff; }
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
    .card:hover { border-color: #cfc6ff; }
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
  <form class="search" method="get" action="/"
        onsubmit="const v=(this.q.value||'').trim(); if(!v){this.q.focus(); return false;} this.querySelector('button').textContent='Dang tim...'; return true;">
    <input name="q" value="{{ query }}" placeholder="Vi du: Toy Story" required minlength="1">
    <button type="submit">Tim phim</button>
  </form>
  <div class="chips">
    <span>Goi y nhanh:</span>
    <a class="chip" href="/?q=Toy+Story">Toy Story</a>
    <a class="chip" href="/?q=Matrix">Matrix</a>
    <a class="chip" href="/?q=Star+Wars">Star Wars</a>
    <a class="chip" href="/?q=Pulp+Fiction">Pulp Fiction</a>
    <a class="chip" href="/?q=Forrest+Gump">Forrest Gump</a>
  </div>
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
          {{ "%.2f" | format(movie.average_rating or 0) }}/5 /
          {{ movie.rating_count or 0 }} luot
        </small>
      </a>
      {% endfor %}
    </div>
  {% else %}
    <p>Khong tim thay phim phu hop. Thu tim voi tu khoa khac nhu <em>Toy Story</em>, <em>Matrix</em>, <em>Star Wars</em>.</p>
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
    {{ "%.2f" | format(movie.average_rating or 0) }}/5 /
    {{ movie.rating_count or 0 }} luot danh gia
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
        Tuong dong {{ "%.3f" | format(item.similarity or 0) }} /
        {{ item.common_raters or 0 }} nguoi danh gia chung /
        {{ "%.2f" | format(item.average_rating or 0) }}/5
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
            try:
                rows = db.execute(
                    SEARCH_MOVIES,
                    {"pattern": f"%{clean_query}%", "limit": 20},
                ).mappings().all()
                movies = [normalize_movie_row(row) for row in rows]
                if not movies and fallback["movies"]:
                    movies = fallback_search(clean_query, 20)
            except Exception as exc:
                print(f"[MovieMatch] WARN: search fell back to local data: {exc}")
                movies = fallback_search(clean_query, 20)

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
        try:
            movie = db.execute(
                GET_MOVIE, {"movie_id": movie_id}
            ).mappings().first()
            if movie is None:
                raise HTTPException(
                    status_code=404, detail="Khong tim thay phim."
                )

            recommendations = [
                normalize_movie_row(row)
                for row in db.execute(
                    GET_SIMILAR_MOVIES,
                    {"movie_id": movie_id, "limit": 20},
                ).mappings().all()
            ]

            all_ids = [movie_id] + [r["movie_id"] for r in recommendations]
            tags_map = fetch_tags(db, all_ids)

            movie_dict = normalize_movie_row(movie)
            movie_dict["tags"] = tags_map.get(movie_id, [])
            for rec in recommendations:
                rec["tags"] = tags_map.get(rec["movie_id"], [])
        except HTTPException:
            raise
        except Exception as exc:
            print(f"[MovieMatch] WARN: recommendations fell back to local data: {exc}")
            movie_dict = fallback_get_movie(movie_id)
            if movie_dict is None:
                raise HTTPException(
                    status_code=404, detail="Khong tim thay phim."
                )
            recommendations = fallback_get_similar(movie_id, 20)
            all_ids = [movie_id] + [r["movie_id"] for r in recommendations]
            tags_map = fallback_fetch_tags(all_ids)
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
        try:
            rows = db.execute(
                SEARCH_MOVIES,
                {"pattern": f"%{q.strip()}%", "limit": limit},
            ).mappings().all()
            return [normalize_movie_row(row) for row in rows]
        except Exception:
            return fallback_search(q, limit)

    @app.get(
        "/api/movies/{movie_id}/similar",
        tags=["Recommendations"],
    )
    def similar_movies_api(
        movie_id: int,
        limit: int = Query(default=20, ge=1, le=20),
        db=Depends(get_db),
    ):
        try:
            movie = db.execute(
                GET_MOVIE, {"movie_id": movie_id}
            ).mappings().first()
            if movie is None:
                raise HTTPException(
                    status_code=404, detail="Khong tim thay phim."
                )

            recommendations = [
                normalize_movie_row(row)
                for row in db.execute(
                    GET_SIMILAR_MOVIES,
                    {"movie_id": movie_id, "limit": limit},
                ).mappings().all()
            ]

            all_ids = [movie_id] + [r["movie_id"] for r in recommendations]
            tags_map = fetch_tags(db, all_ids)

            movie_dict = normalize_movie_row(movie)
            movie_dict["tags"] = tags_map.get(movie_id, [])
            for rec in recommendations:
                rec["tags"] = tags_map.get(rec["movie_id"], [])
        except HTTPException:
            raise
        except Exception:
            movie_dict = fallback_get_movie(movie_id)
            if movie_dict is None:
                raise HTTPException(
                    status_code=404, detail="Khong tim thay phim."
                )
            recommendations = fallback_get_similar(movie_id, limit)
            all_ids = [movie_id] + [r["movie_id"] for r in recommendations]
            tags_map = fallback_fetch_tags(all_ids)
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
                "fallback_movies": len(fallback["movies"]),
                "fallback_similarities": len(fallback["similarities"]),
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
