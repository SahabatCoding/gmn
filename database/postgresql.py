"""Koneksi PostgreSQL tujuan (datamart_dev, schema bronze_promas).

Modul ini hanya menjalankan SELECT. Tidak membuat database, schema, atau tabel.
Pembacaan katalog dibatasi pada schema target. Error driver diubah menjadi
DatabaseConnectionError tanpa membawa pesan asli.
"""

from contextlib import contextmanager
from dataclasses import dataclass
from typing import Iterator, Tuple

import psycopg

from config.settings import TARGET_DATABASE, TARGET_SCHEMA, PostgresSettings
from database.errors import DatabaseConnectionError, ErrorCategory
from utils.logger import get_logger

logger = get_logger(__name__)

_SQLSTATE_AUTH = {"28000", "28P01"}
_SQLSTATE_DB_NOT_FOUND = {"3D000"}
_SQLSTATE_PRIVILEGE = {"42501"}


def classify_postgres_error(exc: BaseException) -> DatabaseConnectionError:
    sqlstate = getattr(exc, "sqlstate", None)
    text = str(exc).lower()

    if sqlstate in _SQLSTATE_PRIVILEGE:
        category = ErrorCategory.INSUFFICIENT_PRIVILEGE
    elif sqlstate in _SQLSTATE_DB_NOT_FOUND or ("database" in text and "does not exist" in text):
        category = ErrorCategory.DATABASE_NOT_FOUND
    elif isinstance(exc, TimeoutError) or "timeout expired" in text or "timed out" in text:
        category = ErrorCategory.NETWORK_TIMEOUT
    elif any(k in text for k in ("ssl", "tls", "certificate", "no encryption")):
        # Dicek sebelum autentikasi: pesan pg_hba "no encryption" juga menyebut entri host.
        category = ErrorCategory.TLS
    elif sqlstate in _SQLSTATE_AUTH or "authentication failed" in text or "no pg_hba.conf entry" in text:
        category = ErrorCategory.AUTHENTICATION
    elif any(k in text for k in (
        "connection refused", "could not translate host", "name or service not known",
        "network is unreachable", "no route to host", "connection failed",
        "server closed the connection", "could not connect",
    )) or isinstance(exc, (psycopg.OperationalError, OSError)):
        category = ErrorCategory.NETWORK_ERROR
    else:
        category = ErrorCategory.UNKNOWN
    return DatabaseConnectionError(category, sqlstate)


_DRIVER_ERRORS = (psycopg.Error, OSError)


def open_connection(settings: PostgresSettings):
    """Buka koneksi ke PostgreSQL. Hanya database datamart_dev yang diizinkan."""
    if settings.database != TARGET_DATABASE:
        raise DatabaseConnectionError(
            ErrorCategory.DATABASE_NOT_FOUND,
            detail=f"POSTGRES_DB harus {TARGET_DATABASE}.",
        )
    kwargs = {
        "host": settings.host,
        "port": settings.port,
        "dbname": settings.database,
        "user": settings.user,
        "password": settings.password,
        "connect_timeout": settings.connect_timeout,
    }
    if settings.sslmode:
        kwargs["sslmode"] = settings.sslmode
    try:
        return psycopg.connect(**kwargs)
    except _DRIVER_ERRORS as exc:
        raise classify_postgres_error(exc) from None


def close_connection(conn) -> None:
    """Tutup koneksi (rollback otomatis untuk transaksi yang masih terbuka)."""
    if conn is None:
        return
    try:
        conn.close()
    except _DRIVER_ERRORS:
        logger.warning("Gagal menutup koneksi PostgreSQL dengan bersih")


@contextmanager
def postgres_connection(settings: PostgresSettings) -> Iterator:
    conn = open_connection(settings)
    try:
        yield conn
    finally:
        close_connection(conn)


def _query(conn, sql: str, params: tuple = ()) -> list:
    try:
        with conn.cursor() as cursor:
            cursor.execute(sql, params)
            return cursor.fetchall()
    except _DRIVER_ERRORS as exc:
        raise classify_postgres_error(exc) from None


def ping(conn) -> bool:
    """SELECT 1. True jika server menjawab 1."""
    rows = _query(conn, "SELECT 1")
    return bool(rows) and rows[0][0] == 1


def verify_database(conn) -> str:
    """Pastikan koneksi aktif ke datamart_dev."""
    rows = _query(conn, "SELECT current_database()")
    active = rows[0][0] if rows else None
    if active != TARGET_DATABASE:
        raise DatabaseConnectionError(ErrorCategory.DATABASE_NOT_FOUND, detail=f"Database aktif bukan {TARGET_DATABASE}.")
    return active


def verify_schema(conn) -> str:
    """Pastikan schema bronze_promas sudah ada. Tidak membuatnya."""
    rows = _query(conn, "SELECT nspname FROM pg_catalog.pg_namespace WHERE nspname = %s", (TARGET_SCHEMA,))
    if not rows:
        raise DatabaseConnectionError(ErrorCategory.SCHEMA_NOT_FOUND, detail=f"Schema {TARGET_SCHEMA} tidak ada.")
    return rows[0][0]


def check_schema_privileges(conn) -> Tuple[bool, bool]:
    """Return (has_usage, has_create) untuk user saat ini pada schema target."""
    rows = _query(
        conn,
        "SELECT has_schema_privilege(current_user, %s, 'USAGE'), "
        "has_schema_privilege(current_user, %s, 'CREATE')",
        (TARGET_SCHEMA, TARGET_SCHEMA),
    )
    return bool(rows[0][0]), bool(rows[0][1])


def list_existing_tables(conn) -> Tuple[str, ...]:
    """Daftar tabel yang sudah ada di schema target (hanya nama, tanpa isi)."""
    rows = _query(
        conn,
        "SELECT tablename FROM pg_catalog.pg_tables WHERE schemaname = %s ORDER BY tablename",
        (TARGET_SCHEMA,),
    )
    return tuple(r[0] for r in rows)


@dataclass(frozen=True)
class PostgresCheckResult:
    select_ok: bool
    database: str
    schema: str
    has_usage: bool
    has_create: bool
    existing_tables: Tuple[str, ...]

    @property
    def ok(self) -> bool:
        return self.select_ok and self.has_usage and self.has_create


def run_connection_check(settings: PostgresSettings) -> PostgresCheckResult:
    """Buka koneksi, jalankan semua pemeriksaan (read-only), lalu tutup koneksi."""
    with postgres_connection(settings) as conn:
        select_ok = ping(conn)
        database = verify_database(conn)
        schema = verify_schema(conn)
        has_usage, has_create = check_schema_privileges(conn)
        # Tabel hanya dibaca jika USAGE ada; tanpa USAGE hasilnya tidak bermakna.
        tables = list_existing_tables(conn) if has_usage else ()
        conn.rollback()
    logger.info(
        "Cek PostgreSQL selesai: select_ok=%s usage=%s create=%s jumlah_tabel=%d",
        select_ok, has_usage, has_create, len(tables),
    )
    return PostgresCheckResult(select_ok, database, schema, has_usage, has_create, tables)
