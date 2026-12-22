"""
	This file is part of LOUIS
	LOUIS is free software: you can redistribute it and/or modify it under the terms of the GNU Affero General Public License as published by the Free Software Foundation, either version 3 of the License, or (at your option) any later version.
	LOUIS is distributed in the hope that it will be useful, but WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the GNU Affero General Public License for more details
	
	You should have received a copy of the GNU Affero General Public License along with LOUIS. If not, see <https://www.gnu.org/licenses/>.
"""

import argparse
import hashlib
import os
import shutil
import sqlite3
from collections import Counter
from datetime import datetime

from Graph import (
    REQUIRED_NODE_COLUMNS,
    REQUIRED_RELATION_COLUMNS,
    normalize_relation,
    relation_is_negated_name,
)


def default_db_path() -> str:
    """Return the default graph database path."""
    xdg_data_home = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    return os.path.join(xdg_data_home, "louis", "graph.sqlite")


def checksum(path: str) -> str:
    """Return the SHA-256 checksum of a file."""
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def backup_graph(db_path: str) -> str:
    """Copy the graph database into a timestamped backup directory."""
    if not os.path.exists(db_path):
        raise FileNotFoundError(f"Graph database not found: {db_path}")

    data_dir = os.path.dirname(db_path)
    stamp = datetime.now().strftime("%Y%m%d_%H%M")
    backup_dir = os.path.join(data_dir, f"backup_{stamp}")
    os.makedirs(backup_dir, exist_ok=True)

    target = os.path.join(backup_dir, os.path.basename(db_path))
    shutil.copy2(db_path, target)

    checksum_path = os.path.join(backup_dir, "SHA256SUMS")
    with open(checksum_path, "w", encoding="utf-8") as handle:
        handle.write(f"{checksum(target)}  {os.path.basename(target)}\n")
    return backup_dir


def verify_backup(backup_dir: str) -> bool:
    """Verify checksums recorded for a backup directory."""
    checksum_path = os.path.join(backup_dir, "SHA256SUMS")
    if not os.path.exists(checksum_path):
        return False
    with open(checksum_path, "r", encoding="utf-8") as handle:
        for line in handle:
            expected, name = line.split(maxsplit=1)
            path = os.path.join(backup_dir, name.strip())
            if not os.path.exists(path) or checksum(path) != expected:
                return False
    return True


def table_columns(cursor, table: str) -> set[str]:
    """Return column names for a table."""
    return {row[1] for row in cursor.execute(f"PRAGMA table_info({table});").fetchall()}


def migration_needed(db_path: str) -> bool:
    """Return True when an existing database still has the v1 graph schema."""
    if not os.path.isfile(db_path):
        return False

    connection = sqlite3.connect(db_path)
    try:
        cursor = connection.cursor()
        tables = {
            row[0] for row in cursor.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table';"
            ).fetchall()
        }
        if "nodes" not in tables or "relations" not in tables:
            return False

        missing_relations = REQUIRED_RELATION_COLUMNS - table_columns(cursor, "relations")
        missing_nodes = REQUIRED_NODE_COLUMNS - table_columns(cursor, "nodes")
        return bool(missing_relations or missing_nodes)
    finally:
        connection.close()


def add_missing_columns(cursor) -> list[str]:
    """Add all v2 columns idempotently and return the executed statements."""
    applied = []
    relation_columns = table_columns(cursor, "relations")
    node_columns = table_columns(cursor, "nodes")

    if "type" not in relation_columns:
        cursor.execute(
            "ALTER TABLE relations ADD COLUMN type VARCHAR(30) NOT NULL DEFAULT 'relates_to';"
        )
        applied.append("relations.type")
    if "negated" not in relation_columns:
        cursor.execute(
            "ALTER TABLE relations ADD COLUMN negated BOOLEAN NOT NULL DEFAULT 0;"
        )
        applied.append("relations.negated")
    if "value_type" not in relation_columns:
        cursor.execute("ALTER TABLE relations ADD COLUMN value_type VARCHAR(20);")
        applied.append("relations.value_type")
    if "value_text" not in relation_columns:
        cursor.execute("ALTER TABLE relations ADD COLUMN value_text TEXT;")
        applied.append("relations.value_text")
    if "unit" not in relation_columns:
        cursor.execute("ALTER TABLE relations ADD COLUMN unit VARCHAR(20);")
        applied.append("relations.unit")
    if "value_type" not in node_columns:
        cursor.execute("ALTER TABLE nodes ADD COLUMN value_type VARCHAR(20);")
        applied.append("nodes.value_type")
    if "value_text" not in node_columns:
        cursor.execute("ALTER TABLE nodes ADD COLUMN value_text TEXT;")
        applied.append("nodes.value_text")
    if "unit" not in node_columns:
        cursor.execute("ALTER TABLE nodes ADD COLUMN unit VARCHAR(20);")
        applied.append("nodes.unit")
    return applied


def inspect_rows(cursor) -> dict:
    """Compute migration counts without changing relation data."""
    relation_columns = table_columns(cursor, "relations")
    name_column = "name" if "name" in relation_columns else "type"
    rows = cursor.execute(
        f"SELECT {name_column} FROM relations;"
    ).fetchall()

    type_counts = Counter()
    negation_count = 0
    for (legacy_name,) in rows:
        negation_count += int(relation_is_negated_name(legacy_name))
        type_counts[normalize_relation(
            legacy_name, strip_negation=relation_is_negated_name(legacy_name)
        ).value] += 1

    return {
        "row_count": len(rows),
        "type_counts": dict(sorted(type_counts.items())),
        "negation_count": negation_count,
    }


def apply_row_mapping(cursor) -> None:
    """Backfill canonical types and unambiguous negation flags."""
    relation_columns = table_columns(cursor, "relations")
    name_column = "name" if "name" in relation_columns else "type"
    rows = cursor.execute(
        f"SELECT id, {name_column} FROM relations;"
    ).fetchall()

    for relation_id, legacy_name in rows:
        negated = relation_is_negated_name(legacy_name)
        relation_type = normalize_relation(
            legacy_name, strip_negation=negated
        )
        cursor.execute(
            "UPDATE relations SET type = ?, negated = ? WHERE id = ?;",
            (relation_type.value, int(negated), relation_id),
        )


def print_report(db_path: str, backup_dir: str, applied: list[str],
                 report: dict, execute: bool) -> None:
    """Print the dry-run or execution report."""
    mode = "EXECUTE" if execute else "DRY-RUN"
    print(f"Migration mode: {mode}")
    print(f"Database: {db_path}")
    print(f"Backup: {backup_dir}")
    print(f"Columns added: {', '.join(applied) if applied else 'none'}")
    print(f"Relation rows: {report['row_count']}")
    print("Rows by canonical type:")
    for relation_type, count in report["type_counts"].items():
        print(f"  {relation_type}: {count}")
    print(f"Rows with derived negation: {report['negation_count']}")
    print("Value backfill: none (legacy triples remain value-free)")


def migrate(db_path: str | None = None, execute: bool = False) -> int:
    """Run backup, dry-run report, and optional schema execution."""
    db_path = db_path or default_db_path()
    if not os.path.isfile(db_path):
        print(f"Database not found, skipping migration: {db_path}")
        return 0
    if not migration_needed(db_path):
        print(f"Database schema is current, skipping migration: {db_path}")
        return 0

    backup_dir = backup_graph(db_path)
    if not verify_backup(backup_dir):
        raise RuntimeError(f"Backup verification failed: {backup_dir}")

    connection = sqlite3.connect(db_path)
    connection.row_factory = sqlite3.Row
    try:
        cursor = connection.cursor()
        before = inspect_rows(cursor)
        if not execute:
            print_report(db_path, backup_dir, [], before, False)
            return 0

        applied = add_missing_columns(cursor)
        apply_row_mapping(cursor)
        connection.commit()
        after = inspect_rows(cursor)

        relation_columns_after = table_columns(cursor, "relations")
        missing_relations = REQUIRED_RELATION_COLUMNS - relation_columns_after
        missing_nodes = REQUIRED_NODE_COLUMNS - table_columns(cursor, "nodes")
        if missing_relations or missing_nodes:
            raise RuntimeError("Migration did not produce the required v2 schema.")

        print_report(db_path, backup_dir, applied, after, True)
        return 0
    finally:
        connection.close()


def main() -> None:
    """CLI entry point for graph migration."""
    parser = argparse.ArgumentParser(description="Migrate LOUIS graph DB to v2 schema")
    parser.add_argument("--db", default=None, help="Optional path to graph.sqlite")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--dry-run", action="store_true", help="Print migration counts only")
    group.add_argument("--execute", action="store_true", help="Apply schema and row migration")
    args = parser.parse_args()

    migrate(args.db, execute=args.execute)


if __name__ == "__main__":
    main()
