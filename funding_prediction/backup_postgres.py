"""Create a compressed PostgreSQL backup with pg_dump."""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit


def create_backup(directory: Path, keep: int = 4) -> Path:
    database_url = os.environ.get("BACKUP_DATABASE_URL") or os.environ.get("DATABASE_URL")
    if not database_url:
        raise RuntimeError("請設定 BACKUP_DATABASE_URL（Neon direct/unpooled connection string）")
    parsed = urlsplit(database_url)
    if not parsed.hostname:
        raise RuntimeError("PostgreSQL connection string 格式無效")
    if "pooler" in parsed.hostname.lower():
        raise RuntimeError("pg_dump 請使用 Neon direct/unpooled connection string，不可使用 pooled URL")

    pg_dump = shutil.which("pg_dump")
    if not pg_dump:
        raise RuntimeError("找不到 pg_dump；請安裝 PostgreSQL command-line tools")
    if keep < 1:
        raise ValueError("--keep 必須至少為 1")

    directory.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    destination = directory / f"funding_prediction_{stamp}.dump"
    command = [
        pg_dump,
        "--format=custom",
        "--no-owner",
        f"--file={destination}",
        f"--dbname={database_url}",
    ]
    try:
        subprocess.run(command, check=True)
    except Exception:
        destination.unlink(missing_ok=True)
        raise

    old_backups = sorted(
        directory.glob("funding_prediction_*.dump"),
        key=lambda path: path.name,
        reverse=True,
    )
    for old_backup in old_backups[keep:]:
        old_backup.unlink()
    return destination


def main() -> int:
    parser = argparse.ArgumentParser(description="建立 Neon/PostgreSQL 壓縮備份")
    parser.add_argument(
        "--directory",
        default=os.environ.get("FUNDING_BACKUP_DIR", str(Path.home() / "funding_prediction_backups")),
        help="備份目錄（預設放在使用者家目錄，不放進 Git 專案）",
    )
    parser.add_argument("--keep", type=int, default=4, help="保留最近幾份備份，預設 4")
    args = parser.parse_args()
    try:
        backup_path = create_backup(Path(args.directory).expanduser(), args.keep)
    except (RuntimeError, ValueError, subprocess.CalledProcessError) as exc:
        print(f"備份失敗：{exc}", file=sys.stderr)
        return 1
    print(f"備份完成：{backup_path}")
    print("請將備份複製到手機以外的位置；只留在手機無法防止手機遺失或損壞。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
