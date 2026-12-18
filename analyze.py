"""Reproduce the KuaiSAR-small search/recommendation analysis."""
import argparse
import csv
import hashlib
import json
import shutil
import tempfile
import zipfile
from pathlib import Path

import duckdb


ARCHIVE_MD5 = "daea8cbf605db6bd5841740f0e4a12d9"
EXPECTED_COUNTS = (7_493_101, 3_171_231)
FILES = ("rec_inter", "src_inter", "item_features")


def unpack(archive_path, destination):
    checksum = hashlib.md5()
    with archive_path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(2**20), b""):
            checksum.update(chunk)
    if checksum.hexdigest() != ARCHIVE_MD5:
        raise ValueError("Use the official KuaiSAR.zip (the small release). MD5 mismatch.")
    with zipfile.ZipFile(archive_path) as archive:
        for stem in FILES:
            members = [
                member for member in archive.namelist()
                if Path(member).stem == stem and not member.startswith("__MACOSX/")
            ]
            if len(members) != 1:
                raise ValueError(f"Expected exactly one {stem} file, found {members}")
            with archive.open(members[0]) as source, (destination / f"{stem}.csv").open("wb") as out:
                shutil.copyfileobj(source, out, 2**20)


def query(con, sql):
    result = con.execute(sql)
    columns = [column[0] for column in result.description]
    return [dict(zip(columns, row)) for row in result.fetchall()]


def load(con, directory):
    for stem in FILES:
        source = (directory / f"{stem}.csv").as_posix().replace("'", "''")
        # all_varchar preserves the serialized millisecond and anonymized-query fields.
        con.execute(
            f"CREATE VIEW {stem} AS SELECT * FROM read_csv('{source}', "
            "header=true, all_varchar=true, sample_size=50000)"
        )

    rec_fields = {column[0] for column in con.execute("DESCRIBE rec_inter").fetchall()}
    related = next(
        field for field in ("search_item_related", "search_photo_related") if field in rec_fields
    )
    con.execute(f"""
        CREATE TABLE rec AS
        SELECT try_cast(user_id AS BIGINT) AS uid, try_cast(item_id AS BIGINT) AS item,
               try_cast("time" AS TIMESTAMP) AS event_time,
               try_cast(search AS UTINYINT) AS active_search,
               try_cast({related} AS UTINYINT) AS related_search
        FROM rec_inter
    """)
    con.execute("""
        CREATE TABLE events AS
        SELECT try_cast(user_id AS BIGINT) AS uid,
               try_cast(search_session_id AS BIGINT) AS sid,
               epoch_ms(try_cast(search_session_timestamp AS BIGINT)) + INTERVAL 8 HOUR AS event_time,
               nullif(trim(search_source), '') AS source,
               try_cast(click_cnt AS BIGINT) AS click_count, keyword
        FROM src_inter
    """)
    con.execute("""
        CREATE TABLE items AS
        SELECT try_cast(item_id AS BIGINT) AS item,
               nullif(trim(first_level_category_name), '') AS category,
               try_cast(first_level_category_id AS BIGINT) AS category_id
        FROM item_features
    """)


def audit(con):
    qa = query(con, """
        SELECT
          (SELECT count(*) FROM rec) AS recommendation_rows,
          (SELECT count(*) FROM events) AS search_result_rows,
          (SELECT count(DISTINCT uid) FROM rec) AS recommendation_users,
          (SELECT count(DISTINCT uid) FROM events) AS search_users,
          (SELECT count(*) FROM (
              SELECT uid FROM rec INTERSECT SELECT uid FROM events
          )) AS users_in_both_tables,
          (SELECT count(*) FROM rec WHERE uid IS NULL OR item IS NULL OR event_time IS NULL
                  OR active_search IS NULL OR active_search NOT IN (0, 1)
                  OR (active_search = 1 AND (related_search IS NULL OR related_search NOT IN (0, 1)))
          ) AS invalid_recommendation_rows,
          (SELECT count(*) FROM rec WHERE active_search = 1 AND related_search = 1)
            AS joint_search_flags,
          (SELECT count(*) FROM rec WHERE active_search = 0 AND related_search = 1)
            AS related_flag_without_active_search,
          (SELECT count(*) FROM events WHERE uid IS NULL OR sid IS NULL OR event_time IS NULL
                  OR click_count IS NULL OR click_count < 0
          ) AS invalid_search_rows,
          (SELECT count(*) FROM events WHERE click_count > 1) AS multiple_click_rows,
          (SELECT count(*) FROM events WHERE source IS NULL) AS missing_source_rows,
          (SELECT count(*) FROM (
              SELECT uid, sid FROM events GROUP BY uid, sid
              HAVING count(DISTINCT event_time) > 1 OR count(DISTINCT source) > 1
          )) AS conflicting_session_keys,
          (SELECT count(*) FROM (
              SELECT uid, sid FROM events GROUP BY uid, sid
              HAVING count(DISTINCT keyword) > 1
          )) AS conflicting_session_keywords,
          (SELECT count(*) FROM (
              SELECT item FROM items GROUP BY item
              HAVING count(DISTINCT category_id) > 1 OR count(DISTINCT category) > 1
          )) AS conflicting_category_keys,
          (SELECT count(*) FROM items) AS metadata_rows,
          (SELECT count(DISTINCT item) FROM items) AS metadata_distinct_items,
          (SELECT min(event_time)::VARCHAR FROM rec) AS recommendation_start,
          (SELECT max(event_time)::VARCHAR FROM rec) AS recommendation_end,
          (SELECT min(event_time)::VARCHAR FROM events) AS search_start,
          (SELECT max(event_time)::VARCHAR FROM events) AS search_end
    """)[0]
    if (qa["recommendation_rows"], qa["search_result_rows"]) != EXPECTED_COUNTS:
        raise ValueError(f"Raw counts did not reconcile: {qa}")
    invalid_keys = (
        "invalid_recommendation_rows", "invalid_search_rows",
        "conflicting_session_keys", "conflicting_category_keys",
    )
    if any(qa[key] for key in invalid_keys):
        raise ValueError(f"Invalid input grain or required fields: {qa}")
    return qa


def build_tables(con):
    con.execute("""
        CREATE TABLE rec_category AS
        WITH metadata AS (
            SELECT item, max(category) FILTER (WHERE category_id > 0) AS category
            FROM items GROUP BY item
        )
        SELECT rec.uid, CAST(rec.event_time AS DATE) AS day, metadata.category,
               rec.active_search = 1 AS active,
               rec.active_search = 1 AND rec.related_search = 1 AS related
        FROM rec LEFT JOIN metadata USING (item)
    """)
    con.execute("""
        CREATE TABLE sessions AS
        WITH unique_sessions AS (
            SELECT uid, sid, min(event_time) AS event_time, max(source) AS source,
                   (max(click_count) > 0)::INT AS clicked,
                   CASE WHEN count(DISTINCT keyword) = 1 THEN max(keyword) END AS keyword,
                   count(*) AS result_rows
            FROM events GROUP BY uid, sid
        ), sequenced AS (
            SELECT *, lead(event_time) OVER by_user AS next_time,
                   lead(keyword) OVER by_user AS next_keyword,
                   lag(event_time) OVER by_user AS previous_time,
                   lead(event_time, 2) OVER by_user AS next_next_time
            FROM unique_sessions
            WINDOW by_user AS (PARTITION BY uid ORDER BY event_time, sid)
        )
        SELECT *, event_time <> coalesce(next_time, TIMESTAMP '1970-01-01')
              AND event_time <> coalesce(previous_time, TIMESTAMP '1970-01-01') AS unique_time
        FROM sequenced
    """)
    # A fixed chronological split keeps the validation days out of category selection.
    # The sample starts and ends mid-day. Keep only complete dates for this comparison.
    con.execute("""
        CREATE VIEW rec_days AS SELECT *,
            CASE WHEN day < DATE '2023-05-28' THEN 'discovery' ELSE 'holdout' END AS period
        FROM rec_category WHERE day BETWEEN DATE '2023-05-23' AND DATE '2023-05-30'
    """)
    # Relatedness barely co-occurs with active search in this release.
    # Rank by the supported active-search flag with discovery-only thresholds.
    # All-traffic diagnostics retain unclassified recommendations.
    con.execute("""
        CREATE TABLE candidates AS
        SELECT category, count(*) AS records, count(*) FILTER (WHERE active) AS active_searches
        FROM rec_days WHERE period = 'discovery' AND category IS NOT NULL
        GROUP BY category HAVING records >= 50000 AND active_searches >= 100
        ORDER BY active_searches::DOUBLE / records DESC, records DESC, category
        LIMIT 3
    """)


def analyze(con):
    outputs = {}
    outputs["overall"] = query(con, """
        SELECT count(*) AS rec_rows, count(*) FILTER (WHERE active) AS active_searches,
               count(*) FILTER (WHERE related) AS related_searches,
               count(*) FILTER (WHERE category IS NULL) AS unclassified_rows,
               (SELECT count(*) FROM sessions) AS search_sessions,
               (SELECT sum(clicked) FROM sessions) AS clicked_sessions,
               (SELECT sum(result_rows) FROM sessions) AS reconciled_search_rows,
               (SELECT count(*) FROM sessions WHERE NOT unique_time) AS tied_sessions
        FROM rec_category
    """)
    outputs["categories"] = query(con, """
        SELECT period, coalesce(rec_days.category, '未分类') AS category,
               count(*) AS records, count(*) FILTER (WHERE active) AS active_searches,
               count(*) FILTER (WHERE related) AS related_searches,
               count(DISTINCT uid) AS users,
               1000.0 * count(*) FILTER (WHERE active) / count(*) AS per_thousand,
               candidates.category IS NOT NULL AS shortlisted
        FROM rec_days LEFT JOIN candidates USING (category)
        GROUP BY ALL ORDER BY period, records DESC
    """)
    outputs["holdout"] = query(con, """
        SELECT CASE
                 WHEN candidates.category IS NOT NULL THEN 'shortlist'
                 WHEN rec_days.category IS NULL THEN 'unclassified'
                 ELSE 'other_classified'
               END AS cohort,
               count(*) AS records, count(*) FILTER (WHERE active) AS active_searches,
               1000.0 * count(*) FILTER (WHERE active) / count(*) AS per_thousand
        FROM rec_days LEFT JOIN candidates USING (category)
        WHERE period = 'holdout' GROUP BY 1 ORDER BY 1
    """)
    outputs["holdout_by_date"] = query(con, """
        SELECT day::VARCHAR AS day,
               CASE WHEN candidates.category IS NOT NULL THEN 'shortlist'
                    ELSE 'other_classified' END AS cohort,
               count(*) AS records, count(*) FILTER (WHERE active) AS active_searches,
               1000.0 * count(*) FILTER (WHERE active) / count(*) AS per_thousand
        FROM rec_days LEFT JOIN candidates USING (category)
        WHERE period = 'holdout' AND rec_days.category IS NOT NULL GROUP BY 1, 2 ORDER BY 1, 2
    """)
    outputs["holdout_uncertainty"] = query(con, """
        WITH per_user AS (
            SELECT uid, count(*) FILTER (WHERE candidates.category IS NOT NULL) AS n_a,
                   count(*) FILTER (WHERE candidates.category IS NOT NULL AND active) AS y_a,
                   count(*) FILTER (WHERE candidates.category IS NULL) AS n_b,
                   count(*) FILTER (WHERE candidates.category IS NULL AND active) AS y_b
            FROM rec_days LEFT JOIN candidates USING (category)
            WHERE period = 'holdout' AND rec_days.category IS NOT NULL GROUP BY uid
        ), rates AS (
            SELECT sum(y_a)::DOUBLE / nullif(sum(n_a), 0) AS a,
                   sum(y_b)::DOUBLE / nullif(sum(n_b), 0) AS b,
                   avg(n_a) AS mean_n_a, avg(n_b) AS mean_n_b FROM per_user
        ), variance AS (
            SELECT 1000 * any_value(a - b) AS difference_per_thousand,
                   1000 * stddev_samp((y_a - a*n_a) / mean_n_a - (y_b - b*n_b) / mean_n_b)
                       / sqrt(count(*)) AS standard_error, count(*) AS users
            FROM per_user CROSS JOIN rates
        )
        SELECT *, difference_per_thousand - 1.96 * standard_error AS low_95,
                  difference_per_thousand + 1.96 * standard_error AS high_95 FROM variance
    """)
    outputs["sources"] = query(con, """
        WITH eligibility AS (
            SELECT *,
                unique_time AND event_time <= max(event_time) OVER () - INTERVAL 10 MINUTE
                  AND coalesce(next_time > event_time, true) AS repeat_eligible
            FROM sessions
        )
        SELECT coalesce(source, 'UNKNOWN') AS source,
               count(*) AS sessions,
               count(DISTINCT uid) AS users,
               sum(clicked) AS clicked_sessions,
               avg(clicked) AS click_rate,
               count(*) FILTER (WHERE repeat_eligible) AS repeat_denominator,
               avg((coalesce(next_time <= event_time + INTERVAL 3 MINUTE, false))::INT)
                   FILTER (WHERE repeat_eligible) AS repeat_3m,
               avg((coalesce(next_time <= event_time + INTERVAL 5 MINUTE, false))::INT)
                   FILTER (WHERE repeat_eligible) AS repeat_5m,
               avg((coalesce(next_time <= event_time + INTERVAL 10 MINUTE, false))::INT)
                   FILTER (WHERE repeat_eligible) AS repeat_10m,
               avg((coalesce(next_time <= event_time + INTERVAL 5 MINUTE, false)
                    AND next_keyword = keyword)::INT)
                   FILTER (WHERE repeat_eligible AND keyword IS NOT NULL
                           AND (next_time IS NULL OR next_time > event_time + INTERVAL 5 MINUTE
                                OR (next_keyword IS NOT NULL
                                    AND next_time IS DISTINCT FROM next_next_time))) AS same_query_5m
        FROM eligibility GROUP BY 1 ORDER BY sessions DESC, source
    """)
    return outputs


def write_outputs(output_dir, result):
    output_dir.mkdir(exist_ok=True, parents=True)
    for name, rows in result.items():
        if not rows:
            raise ValueError(f"No results for {name}")
        with (output_dir / f"{name}.csv").open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=rows[0].keys())
            writer.writeheader()
            writer.writerows(rows)
    (output_dir / "metrics.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8"
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path, help="Official KuaiSAR.zip small release")
    parser.add_argument("--output", type=Path, default=Path("results"))
    args = parser.parse_args()

    with tempfile.TemporaryDirectory(prefix="kuaisar-", dir=Path.cwd()) as temp:
        directory = Path(temp)
        unpack(args.archive, directory)
        with duckdb.connect(str(directory / "analysis.duckdb")) as con:
            con.execute("SET threads = 4; SET memory_limit = '2GB'")
            load(con, directory)
            qa = audit(con)
            build_tables(con)
            results = analyze(con)
        results["audit"] = [qa]
        if results["overall"][0]["reconciled_search_rows"] != EXPECTED_COUNTS[1]:
            raise ValueError("Aggregation lost search result rows")
        if len([row for row in results["categories"]
                if row["period"] == "holdout" and row["shortlisted"]]) != 3:
            raise ValueError("Expected all three discovery categories in the holdout")
        write_outputs(args.output, results)
    print(f"Verified and exported {len(results)} tables to {args.output.resolve()}")


if __name__ == "__main__":
    main()
