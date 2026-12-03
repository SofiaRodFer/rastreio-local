"""Import a snapshot of the Mac's SQLite data into the configured Cloudflare D1."""

import argparse
from contextlib import closing
from pathlib import Path
import sqlite3
import subprocess
import tempfile


CLOUD = Path(__file__).resolve().parent
DATA = Path.home() / "Library" / "Application Support" / "Rastreio Local"
PACKAGE_COLUMNS = "code, label, tracker_id, state, milestone, has_snapshot, last_error"
EVENT_COLUMNS = "code, event_key, description, location, occurred, pending"


def literal(value):
    if value is None:
        return "NULL"
    if isinstance(value, int):
        return str(value)
    # Hex literals preserve apostrophes, newlines, and all Unicode characters.
    return f"CAST(X'{value.encode().hex()}' AS TEXT)"


def export(source, target):
    with closing(sqlite3.connect(f"{source.resolve().as_uri()}?mode=ro", uri=True)) as db:
        db.execute("BEGIN")
        counts = []
        with target.open("w", encoding="utf-8") as out:
            for table, columns in (("packages", PACKAGE_COLUMNS), ("events", EVENT_COLUMNS)):
                rows = db.execute(f"SELECT {columns} FROM {table} ORDER BY rowid")
                count = 0
                for row in rows:
                    values = ", ".join(map(literal, row))
                    out.write(f"INSERT OR IGNORE INTO {table} ({columns}) VALUES ({values});\n")
                    count += 1
                counts.append(count)
            offset = db.execute(
                "SELECT MAX(value) FROM settings WHERE key LIKE 'telegram_offset:%'"
            ).fetchone()[0]
            if offset and offset > 0:
                out.write(f"INSERT OR IGNORE INTO processed_commands VALUES ({offset - 1});\n")
    return counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=DATA / "rastreio.sqlite3")
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--local", action="store_true")
    target.add_argument("--remote", action="store_true")
    parser.add_argument("--config", default="wrangler.deploy.jsonc")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as directory:
        sql = Path(directory) / "rastreio-import.sql"
        packages, events = export(args.source, sql)
        if sql.stat().st_size:
            subprocess.run(
                [str(CLOUD / "node_modules" / ".bin" / "wrangler"), "d1", "execute", "DB",
                 "--config", args.config, "--remote" if args.remote else "--local",
                 "--file", str(sql), "--yes"],
                cwd=CLOUD, check=True,
            )
    print(f"Registros da origem conferidos. Encomendas {packages}. Movimentações {events}.")


if __name__ == "__main__":
    main()
