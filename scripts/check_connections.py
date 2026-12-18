"""Cek koneksi MySQL (source) dan PostgreSQL (target). Hanya membaca, tidak mengubah apa pun.

Pemakaian:
    python -m scripts.check_connections              # keduanya
    python -m scripts.check_connections --mysql
    python -m scripts.check_connections --postgres

Exit code: 0 = semua OK, 1 = error koneksi/konfigurasi, 2 = koneksi OK tetapi belum memenuhi
syarat (MySQL belum terbukti read-only, atau privilege schema PostgreSQL kurang).
"""

import argparse
import sys

from config.settings import load_mysql_settings, load_pipeline_settings, load_postgres_settings
from database import mysql as mysql_db
from database import postgresql as postgres_db
from database.errors import DatabaseConnectionError
from utils.logger import setup_logging

EXIT_OK, EXIT_ERROR, EXIT_NOT_READY = 0, 1, 2


def _check_mysql() -> int:
    print("[MySQL] memeriksa...")
    result = mysql_db.run_connection_check(load_mysql_settings())
    report = result.privileges
    print(f"[MySQL] SELECT 1 : {'OK' if result.select_ok else 'GAGAL'}")
    print(f"[MySQL] database aktif sesuai konfigurasi: {result.active_database}")
    print(f"[MySQL] timeout query sisi server diterapkan: {result.query_timeout_applied}")
    print(f"[MySQL] status akun: {report.status.value}")
    if report.write_privileges:
        print(f"[MySQL] privilege write terdeteksi: {', '.join(report.write_privileges)}")
    if report.unrecognized_privileges:
        print(f"[MySQL] privilege tidak dikenali: {', '.join(report.unrecognized_privileges)}")
    for note in report.notes:
        print(f"[MySQL] catatan: {note}")
    if not result.ok:
        print("[MySQL] BERHENTI: akun belum terbukti read-only. Minta konfirmasi PIC sebelum menarik data.")
        return EXIT_NOT_READY
    return EXIT_OK


def _check_postgres() -> int:
    print("[PostgreSQL] memeriksa...")
    result = postgres_db.run_connection_check(load_postgres_settings())
    print(f"[PostgreSQL] SELECT 1 : {'OK' if result.select_ok else 'GAGAL'}")
    print(f"[PostgreSQL] database: {result.database}, schema: {result.schema}")
    print(f"[PostgreSQL] USAGE: {result.has_usage}, CREATE: {result.has_create}")
    print(f"[PostgreSQL] jumlah tabel di schema: {len(result.existing_tables)}")
    for name in result.existing_tables:
        print(f"[PostgreSQL]   - {name}")
    if not result.ok:
        print("[PostgreSQL] BERHENTI: privilege USAGE/CREATE pada schema belum lengkap.")
        return EXIT_NOT_READY
    return EXIT_OK


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--mysql", action="store_true", help="hanya cek MySQL")
    parser.add_argument("--postgres", action="store_true", help="hanya cek PostgreSQL")
    args = parser.parse_args(argv)
    run_mysql = args.mysql or not args.postgres
    run_postgres = args.postgres or not args.mysql

    try:
        pipeline = load_pipeline_settings()
        setup_logging(pipeline.log_dir, pipeline.log_level)
    except RuntimeError as exc:
        print(f"Konfigurasi error: {exc}")
        return EXIT_ERROR

    codes = []
    for enabled, label, check in (
        (run_mysql, "MySQL", _check_mysql),
        (run_postgres, "PostgreSQL", _check_postgres),
    ):
        if not enabled:
            continue
        try:
            codes.append(check())
        except DatabaseConnectionError as exc:
            print(f"[{label}] ERROR [{exc.category.value}]: {exc}")
            codes.append(EXIT_ERROR)
        except RuntimeError as exc:  # environment variable belum lengkap
            print(f"[{label}] Konfigurasi error: {exc}")
            codes.append(EXIT_ERROR)
    if EXIT_ERROR in codes:
        return EXIT_ERROR
    return max(codes, default=EXIT_OK)


if __name__ == "__main__":
    sys.exit(main())
