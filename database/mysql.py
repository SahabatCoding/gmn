"""Koneksi MySQL PROMAS (source production, read-only).

Modul ini hanya menjalankan perintah baca: SELECT 1, SELECT DATABASE(), SHOW GRANTS,
dan SET SESSION untuk batas waktu query. Tidak ada INSERT/UPDATE/DELETE/DDL/lock.
Error dari driver diubah menjadi DatabaseConnectionError tanpa membawa pesan asli,
karena pesan asli dapat memuat username atau host.
"""

import re
import ssl
from contextlib import contextmanager
from dataclasses import dataclass
from enum import Enum
from typing import Iterator, List, Sequence, Tuple

import mysql.connector

from config.settings import MySQLSettings
from database.errors import DatabaseConnectionError, ErrorCategory, ReadOnlyNotConfirmedError
from utils.logger import get_logger

logger = get_logger(__name__)

# --- Klasifikasi error ---------------------------------------------------------------
_ERRNO_DB_NOT_FOUND = {1049}
_ERRNO_PRIVILEGE = {1044, 1142, 1143, 1227, 1370}
_ERRNO_AUTH = {1045, 1251, 1698, 1862}
_ERRNO_TLS = {2026, 3159}
_ERRNO_NETWORK = {2002, 2003, 2005, 2006, 2013}


def classify_mysql_error(exc: BaseException) -> DatabaseConnectionError:
    errno = getattr(exc, "errno", None)
    code = str(errno) if errno else None
    text = str(exc).lower()

    if errno in _ERRNO_DB_NOT_FOUND:
        category = ErrorCategory.DATABASE_NOT_FOUND
    elif errno in _ERRNO_PRIVILEGE:
        category = ErrorCategory.INSUFFICIENT_PRIVILEGE
    elif errno in _ERRNO_AUTH:
        category = ErrorCategory.AUTHENTICATION
    elif errno in _ERRNO_TLS:
        category = ErrorCategory.TLS
    elif isinstance(exc, TimeoutError) or "timed out" in text:
        category = ErrorCategory.NETWORK_TIMEOUT
    elif isinstance(exc, ssl.SSLError) or any(k in text for k in ("ssl", "tls", "certificate")):
        category = ErrorCategory.TLS
    elif errno in _ERRNO_NETWORK or isinstance(exc, OSError):
        category = ErrorCategory.NETWORK_ERROR
    else:
        category = ErrorCategory.UNKNOWN
    return DatabaseConnectionError(category, code)


_DRIVER_ERRORS = (mysql.connector.Error, OSError)


# --- Koneksi ---------------------------------------------------------------------------
def open_connection(settings: MySQLSettings):
    """Buka koneksi ke MySQL. Raise DatabaseConnectionError jika gagal."""
    kwargs = {
        "host": settings.host,
        "port": settings.port,
        "database": settings.database,
        "user": settings.user,
        "password": settings.password,
        "connection_timeout": settings.connect_timeout,
        "read_timeout": settings.query_timeout,
    }
    if settings.ssl_disabled:
        kwargs["ssl_disabled"] = True
    elif settings.ssl_ca:
        kwargs["ssl_ca"] = settings.ssl_ca
    try:
        return mysql.connector.connect(**kwargs)
    except _DRIVER_ERRORS as exc:
        raise classify_mysql_error(exc) from None


def close_connection(conn) -> None:
    """Tutup koneksi. Error saat menutup tidak boleh menutupi error utama."""
    if conn is None:
        return
    try:
        conn.close()
    except _DRIVER_ERRORS:
        logger.warning("Gagal menutup koneksi MySQL dengan bersih")


@contextmanager
def mysql_connection(settings: MySQLSettings) -> Iterator:
    conn = open_connection(settings)
    try:
        yield conn
    finally:
        close_connection(conn)


def _query_all(conn, sql: str) -> List[tuple]:
    cursor = None
    try:
        cursor = conn.cursor()
        cursor.execute(sql)
        return cursor.fetchall()
    except _DRIVER_ERRORS as exc:
        raise classify_mysql_error(exc) from None
    finally:
        if cursor is not None:
            try:
                cursor.close()
            except _DRIVER_ERRORS:
                pass


# --- Pemeriksaan koneksi ---------------------------------------------------------------
def ping(conn) -> bool:
    """SELECT 1. True jika server menjawab 1."""
    rows = _query_all(conn, "SELECT 1")
    return bool(rows) and rows[0][0] == 1


def verify_active_database(conn, expected: str) -> str:
    """Pastikan database aktif sesuai konfigurasi. Mengembalikan nama database aktif."""
    rows = _query_all(conn, "SELECT DATABASE()")
    active = rows[0][0] if rows else None
    if active != expected:
        raise DatabaseConnectionError(ErrorCategory.DATABASE_NOT_FOUND, detail="Database aktif tidak sesuai konfigurasi.")
    return active


def apply_query_timeout(conn, seconds: int) -> bool:
    """Set batas waktu query di sisi server (MAX_EXECUTION_TIME, hanya berlaku untuk SELECT).

    Return False jika server tidak mendukung. Timeout sisi klien tetap berlaku lewat read_timeout.
    """
    try:
        _query_all_no_fetch(conn, f"SET SESSION MAX_EXECUTION_TIME = {int(seconds) * 1000}")
        return True
    except DatabaseConnectionError as exc:
        logger.warning("MAX_EXECUTION_TIME tidak dapat diterapkan di server (%s)", exc.code)
        return False


def _query_all_no_fetch(conn, sql: str) -> None:
    cursor = None
    try:
        cursor = conn.cursor()
        cursor.execute(sql)
    except _DRIVER_ERRORS as exc:
        raise classify_mysql_error(exc) from None
    finally:
        if cursor is not None:
            try:
                cursor.close()
            except _DRIVER_ERRORS:
                pass


# --- Pemeriksaan privilege -------------------------------------------------------------
class ReadOnlyStatus(str, Enum):
    READ_ONLY = "read_only"
    HAS_WRITE = "has_write"
    UNDETERMINED = "undetermined"


# Privilege yang dikenal aman (tidak mengubah data/struktur).
_SAFE_PRIVILEGES = {"SELECT", "USAGE", "SHOW VIEW", "SHOW DATABASES", "PROCESS", "REPLICATION CLIENT"}

# Privilege yang dapat mengubah data, struktur, lock, atau konfigurasi server.
_WRITE_PRIVILEGES = {
    "ALL", "ALL PRIVILEGES", "INSERT", "UPDATE", "DELETE", "CREATE", "DROP", "ALTER", "INDEX",
    "LOCK TABLES", "CREATE VIEW", "CREATE ROUTINE", "ALTER ROUTINE", "CREATE TEMPORARY TABLES",
    "TRIGGER", "EVENT", "REFERENCES", "GRANT OPTION", "FILE", "SUPER", "CREATE USER",
    "SHUTDOWN", "RELOAD", "CREATE TABLESPACE", "REPLICATION SLAVE",
}

_GRANT_RE = re.compile(r"^\s*GRANT\s+(?P<privs>.+?)\s+ON\s+(?P<scope>.+?)\s+TO\s", re.IGNORECASE | re.DOTALL)


@dataclass(frozen=True)
class PrivilegeReport:
    status: ReadOnlyStatus
    write_privileges: Tuple[str, ...] = ()
    unrecognized_privileges: Tuple[str, ...] = ()
    notes: Tuple[str, ...] = ()


def _split_privileges(text: str) -> List[str]:
    """Pisah daftar privilege dengan koma, mengabaikan koma di dalam kurung (daftar kolom)."""
    parts: List[str] = []
    current: List[str] = []
    depth = 0
    for ch in text:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        if ch == "," and depth == 0:
            parts.append("".join(current))
            current = []
        else:
            current.append(ch)
    parts.append("".join(current))
    names = []
    for part in parts:
        name = re.sub(r"\s*\(.*\)\s*$", "", part, flags=re.DOTALL).strip().upper()
        if name:
            names.append(name)
    return names


def analyze_grants(grants: Sequence[str]) -> PrivilegeReport:
    """Analisis hasil SHOW GRANTS. Konservatif: yang tidak dikenal dianggap belum pasti."""
    write, unknown, notes = set(), set(), []

    if not grants:
        return PrivilegeReport(ReadOnlyStatus.UNDETERMINED, notes=("SHOW GRANTS tidak mengembalikan data.",))

    for line in grants:
        match = _GRANT_RE.match(line)
        if not match:
            notes.append("Ada pernyataan GRANT yang tidak dapat diparse (mungkin role).")
            continue
        for name in _split_privileges(match.group("privs")):
            if name in _WRITE_PRIVILEGES:
                write.add(name)
            elif name not in _SAFE_PRIVILEGES:
                unknown.add(name)
        if re.search(r"WITH\s+GRANT\s+OPTION\s*$", line.strip(), re.IGNORECASE):
            write.add("GRANT OPTION")

    if write:
        status = ReadOnlyStatus.HAS_WRITE
    elif unknown or notes:
        status = ReadOnlyStatus.UNDETERMINED
    else:
        status = ReadOnlyStatus.READ_ONLY
    return PrivilegeReport(status, tuple(sorted(write)), tuple(sorted(unknown)), tuple(dict.fromkeys(notes)))


def fetch_grants(conn) -> List[str]:
    rows = _query_all(conn, "SHOW GRANTS FOR CURRENT_USER()")
    return [r[0].decode() if isinstance(r[0], (bytes, bytearray)) else str(r[0]) for r in rows]


def check_read_only(conn) -> PrivilegeReport:
    """Periksa privilege akun sendiri lewat SHOW GRANTS. Tidak mencoba menulis apa pun."""
    return analyze_grants(fetch_grants(conn))


def ensure_read_only(report: PrivilegeReport) -> None:
    """Gerbang sebelum penarikan data. Raise jika akun belum terbukti read-only."""
    if report.status is ReadOnlyStatus.READ_ONLY:
        return
    if report.status is ReadOnlyStatus.HAS_WRITE:
        detail = "Akun memiliki privilege write: " + ", ".join(report.write_privileges)
    else:
        detail = "Hak akses belum dapat dipastikan read-only."
    raise ReadOnlyNotConfirmedError(f"{detail} Penarikan dihentikan sampai PIC mengonfirmasi akun read-only.")


# --- Pemeriksaan gabungan --------------------------------------------------------------
@dataclass(frozen=True)
class MySQLCheckResult:
    select_ok: bool
    active_database: str
    query_timeout_applied: bool
    privileges: PrivilegeReport

    @property
    def ok(self) -> bool:
        return self.select_ok and self.privileges.status is ReadOnlyStatus.READ_ONLY


def run_connection_check(settings: MySQLSettings) -> MySQLCheckResult:
    """Buka koneksi, jalankan semua pemeriksaan, lalu tutup koneksi."""
    with mysql_connection(settings) as conn:
        select_ok = ping(conn)
        active = verify_active_database(conn, settings.database)
        timeout_applied = apply_query_timeout(conn, settings.query_timeout)
        report = check_read_only(conn)
    logger.info(
        "Cek MySQL selesai: select_ok=%s read_only_status=%s query_timeout_applied=%s",
        select_ok, report.status.value, timeout_applied,
    )
    return MySQLCheckResult(select_ok, active, timeout_applied, report)
