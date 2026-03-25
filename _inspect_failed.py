from __future__ import annotations

import sqlite3
from pathlib import Path


def main() -> None:
    db = Path(r"H:\d_video_data\data\tasks.db")
    if not db.exists():
        print("db_not_found")
        return
    conn = sqlite3.connect(str(db))
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()
    rows = cur.execute(
        """
        SELECT id, task_name, title, platform, status, progress, status_text, error_message, source, created_time
        FROM download_tasks
        WHERE status='failed'
        ORDER BY created_time DESC
        """
    ).fetchall()
    print(f"failed_count={len(rows)}")
    for row in rows[:100]:
        payload = dict(row)
        print(payload)
    conn.close()


if __name__ == "__main__":
    main()
