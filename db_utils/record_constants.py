"""Constants belong to archive records. The shared chart is the legacy fallback."""

CONSTANT_COLUMNS = {
    "constant_region": "TEXT",
    "constant_source": "TEXT",
    "constant_version": "TEXT",
    "catalog_revision": "TEXT",
    "stable_song_id": "TEXT",
    "imported_constant": "TEXT",
    "manual_constant": "TEXT",
    "constant_cn": "REAL",
    "constant_jp": "REAL",
    "constant_cn_version": "TEXT",
    "constant_jp_version": "TEXT",
}


def effective_constant(record, chart_value=None):
    if record.get("manual_constant") is not None:
        return record["manual_constant"]
    if record.get("constant_source") or record.get("constant_region") or record.get("imported_constant") is not None:
        return record.get("imported_constant")
    return chart_value


def add_constant_columns(conn):
    existing = {row[1] for row in conn.execute("PRAGMA table_info(records)")}
    if not CONSTANT_COLUMNS.keys() <= existing:
        # Another Streamlit process may have upgraded the same file since the first read.
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            existing = {row[1] for row in conn.execute("PRAGMA table_info(records)")}
            for name, kind in CONSTANT_COLUMNS.items():
                if name not in existing:
                    conn.execute(f"ALTER TABLE records ADD COLUMN {name} {kind}")
