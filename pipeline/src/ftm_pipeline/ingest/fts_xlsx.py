"""Financial Transparency System (FTS) 2021-2025 XLSX downloader, Polars/calamine reader & Parquet cache."""

from __future__ import annotations

from collections import defaultdict
from pathlib import Path
from typing import Any

import httpx
import polars as pl

from ftm_pipeline.config_loader import PolicyLensesConfig
from ftm_pipeline.resolution.normalize import (
    normalize_country,
    normalize_name,
    normalize_vat,
    split_bilingual_name,
)

FTS_YEARS = (2021, 2022, 2023, 2024, 2025)
FTS_URL_TEMPLATE = "https://ec.europa.eu/budget/financial-transparency-system/download/{year}_FTS_dataset_en.xlsx"
USER_AGENT = "eu-follow-the-money/0.1 (+https://github.com/JohnSweat/eu-follow-the-money)"


def download_fts_year(year: int, raw_dir: Path, force: bool = False) -> Path | None:
    raw_dir.mkdir(parents=True, exist_ok=True)
    dest = raw_dir / f"fts_{year}.xlsx"
    if dest.exists() and dest.stat().st_size > 500_000 and not force:
        return dest
    url = FTS_URL_TEMPLATE.format(year=year)
    try:
        with httpx.stream("GET", url, follow_redirects=True, timeout=180.0, headers={"User-Agent": USER_AGENT}) as resp:
            if resp.status_code == 404:
                return None
            resp.raise_for_status()
            tmp = dest.with_suffix(".xlsx.tmp")
            with open(tmp, "wb") as out:
                for chunk in resp.iter_bytes(chunk_size=1024 * 128):
                    out.write(chunk)
            tmp.replace(dest)
        return dest
    except httpx.HTTPError:
        return dest if dest.exists() else None


def _pick_col(columns: list[str], *needles: str) -> str | None:
    for needle in needles:
        n_low = needle.lower()
        for col in columns:
            c_norm = col.lower().replace("\u2019", "'")
            if n_low in c_norm:
                return col
    return None


def load_fts_year_df(year: int, raw_dir: Path, parquet_dir: Path, force_refresh: bool = False) -> pl.DataFrame | None:
    """Read FTS yearly XLSX via Rust calamine engine and persist immutable Parquet cache."""
    parquet_dir.mkdir(parents=True, exist_ok=True)
    pq_path = parquet_dir / f"fts_{year}.parquet"
    if pq_path.exists() and not force_refresh:
        return pl.read_parquet(pq_path)

    xlsx_path = download_fts_year(year, raw_dir, force=force_refresh)
    if xlsx_path is None or not xlsx_path.exists():
        return None

    df = pl.read_excel(str(xlsx_path), engine="calamine")
    cols = df.columns

    c_name = _pick_col(cols, "name of beneficiary")
    c_vat = _pick_col(cols, "vat number")
    c_country = _pick_col(cols, "beneficiary country", "country")
    c_city = _pick_col(cols, "city")
    c_postal = _pick_col(cols, "postal code")
    c_type = _pick_col(cols, "beneficiary type")
    c_ngo = _pick_col(cols, "non-governmental")
    c_nfpo = _pick_col(cols, "not-for-profit")
    c_prog = _pick_col(cols, "programme name")
    c_dept = _pick_col(cols, "responsible department")
    c_proj_id = _pick_col(cols, "project id")
    c_proj_acr = _pick_col(cols, "project acronym")
    c_amt = _pick_col(
        cols,
        "beneficiary's contracted amount",
        "beneficiary's estimated contracted amount",
        "amount",
    )

    if not c_name or not c_amt:
        raise ValueError(f"FTS {year}: missing required name/amount columns in {cols}")

    def safe_str(col: str | None, alias: str) -> pl.Expr:
        if col is None:
            return pl.lit("").alias(alias)
        return pl.col(col).cast(pl.Utf8).fill_null("").alias(alias)

    amt_expr = (
        pl.col(c_amt)
        .cast(pl.Utf8)
        .str.replace_all(",", ".")
        .str.strip_chars()
        .cast(pl.Float64, strict=False)
        .fill_null(0.0)
        .alias("amount_eur")
    )

    clean = df.select(
        pl.lit(year).cast(pl.Int32).alias("year"),
        safe_str(c_name, "raw_name"),
        safe_str(c_vat, "raw_vat"),
        safe_str(c_country, "raw_country"),
        safe_str(c_city, "city"),
        safe_str(c_postal, "postcode"),
        safe_str(c_type, "beneficiary_type"),
        safe_str(c_ngo, "is_ngo"),
        safe_str(c_nfpo, "is_nfpo"),
        safe_str(c_prog, "programme"),
        safe_str(c_dept, "department"),
        safe_str(c_proj_id, "project_id"),
        safe_str(c_proj_acr, "project_acronym"),
        amt_expr,
    )

    # Filter out EU internal self-bookings (Phase 0 quirk: €1.47B Commission internal rows)
    clean = clean.filter(
        ~pl.col("beneficiary_type").str.to_lowercase().str.contains("eu institution")
        & ~pl.col("raw_name").str.to_uppercase().str.contains("COMMISSION EUROPEENNE")
        & (pl.col("amount_eur") > 0)
    )

    clean.write_parquet(pq_path)
    return clean


def _classify_fts_lenses(programme: str, department: str, lenses_cfg: PolicyLensesConfig) -> list[str]:
    prog_low = programme.lower()
    dept_up = department.upper()
    dept_code = dept_up.split("-", 1)[0].strip()
    matched: list[str] = []
    for lens_id, lcfg in lenses_cfg.lenses.items():
        if any(kw in prog_low for kw in lcfg.fts_programme_keywords) or dept_code in lcfg.fts_department_prefixes:
            matched.append(lens_id)
    return matched


def ingest_fts(
    raw_dir: Path,
    parquet_dir: Path,
    lenses_cfg: PolicyLensesConfig,
    years: tuple[int, ...] = FTS_YEARS,
    force_refresh_latest: bool = False,
) -> tuple[list[dict[str, Any]], list[int]]:
    """Aggregate FTS beneficiaries across 2021-2025, separating Horizon vs non-Horizon cleanly."""
    frames: list[pl.DataFrame] = []
    loaded_years: list[int] = []
    latest_year = max(years)
    for y in years:
        df = load_fts_year_df(y, raw_dir, parquet_dir, force_refresh=(force_refresh_latest and y == latest_year))
        if df is not None and df.height > 0:
            frames.append(df)
            loaded_years.append(y)

    if not frames:
        return [], []

    all_df = pl.concat(frames, how="vertical")
    num_years = max(len(loaded_years), 1)

    # Group by (vat OR norm_name+country) in Python dict for clean bilingual name & yearly breakdown
    agg: dict[str, dict[str, Any]] = {}

    for row in all_df.iter_rows(named=True):
        raw_name = row["raw_name"].strip()
        if not raw_name:
            continue
        name_variants = split_bilingual_name(raw_name)
        display_name = name_variants[0]
        norm_variants = [normalize_name(v) for v in name_variants if normalize_name(v)]
        primary_norm = norm_variants[0] if norm_variants else normalize_name(raw_name)
        if not primary_norm:
            continue

        vat = normalize_vat(row["raw_vat"])
        country = normalize_country(row["raw_country"])
        key = f"vat:{vat}" if vat else f"name:{primary_norm}|{country}"

        entry = agg.get(key)
        if entry is None:
            entry = {
                "fts_key": key,
                "name": display_name,
                "alt_names": set(name_variants[1:]),
                "norm_name": primary_norm,
                "alt_norm_names": set(norm_variants[1:]),
                "vat": vat,
                "country": country,
                "city": row["city"].strip(),
                "postcode": row["postcode"].strip(),
                "beneficiary_type": row["beneficiary_type"].strip(),
                "is_ngo": row["is_ngo"].strip().lower() == "yes",
                "total_eur": 0.0,
                "horizon_eur": 0.0,
                "non_horizon_eur": 0.0,
                "by_year": defaultdict(float),
                "by_programme": defaultdict(float),
                "by_department": defaultdict(float),
                "project_ids": set(),
                "lenses": set(),
                "row_count": 0,
            }
            agg[key] = entry
        else:
            if name_variants[1:]:
                entry["alt_names"].update(name_variants[1:])
            if norm_variants[1:]:
                entry["alt_norm_names"].update(norm_variants[1:])
            if not entry["city"]:
                entry["city"] = row["city"].strip()
            if not entry["postcode"]:
                entry["postcode"] = row["postcode"].strip()

        amt = float(row["amount_eur"])
        prog = row["programme"].strip()
        dept = row["department"].strip()
        pid = row["project_id"].strip()
        is_horizon = "horizon" in prog.lower()

        entry["total_eur"] += amt
        if is_horizon:
            entry["horizon_eur"] += amt
        else:
            entry["non_horizon_eur"] += amt
        entry["by_year"][int(row["year"])] += amt
        if prog:
            entry["by_programme"][prog] += amt
        if dept:
            entry["by_department"][dept] += amt
        if pid and pid not in {"-", "N/A - Not applicable"}:
            entry["project_ids"].add(pid)
        if not is_horizon:
            # Horizon FTS rows are mapped to lenses via CORDIS Project IDs (Blueprint v3 rule 6!)
            for lid in _classify_fts_lenses(prog, dept, lenses_cfg):
                entry["lenses"].add(lid)
        entry["row_count"] += 1

    records: list[dict[str, Any]] = []
    for entry in agg.values():
        top_progs = sorted(entry["by_programme"].items(), key=lambda kv: -kv[1])[:8]
        top_depts = sorted(entry["by_department"].items(), key=lambda kv: -kv[1])[:8]
        records.append(
            {
                "fts_key": entry["fts_key"],
                "name": entry["name"],
                "alt_names": sorted(entry["alt_names"])[:4],
                "norm_name": entry["norm_name"],
                "alt_norm_names": sorted(entry["alt_norm_names"])[:4],
                "vat": entry["vat"],
                "country": entry["country"],
                "city": entry["city"],
                "postcode": entry["postcode"],
                "beneficiary_type": entry["beneficiary_type"],
                "is_ngo": entry["is_ngo"],
                "total_eur": round(entry["total_eur"], 2),
                "annual_avg_eur": round(entry["total_eur"] / num_years, 2),
                "horizon_eur": round(entry["horizon_eur"], 2),
                "non_horizon_eur": round(entry["non_horizon_eur"], 2),
                "by_year": {str(y): round(v, 2) for y, v in sorted(entry["by_year"].items())},
                "top_programmes": [{"name": k, "amount_eur": round(v, 2)} for k, v in top_progs],
                "top_departments": [{"name": k, "amount_eur": round(v, 2)} for k, v in top_depts],
                "project_ids": sorted(entry["project_ids"]),
                "lenses": sorted(entry["lenses"]),
                "row_count": entry["row_count"],
            }
        )

    return records, loaded_years
