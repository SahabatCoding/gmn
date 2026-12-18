"""Konfigurasi aplikasi. Semua nilai sensitif dibaca dari environment variable."""

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
TABLES_CONFIG_PATH = BASE_DIR / "config" / "tables.yaml"

# Target PostgreSQL tetap sesuai scope project. Pipeline tidak boleh menyentuh selain ini.
TARGET_DATABASE = "datamart_dev"
TARGET_SCHEMA = "bronze_promas"

load_dotenv(BASE_DIR / ".env")


def _required(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise RuntimeError(f"Environment variable wajib belum diisi: {name}")
    return value


def _required_int(name: str) -> int:
    return _to_int(name, _required(name))


def _int_with_default(name: str, default: int) -> int:
    raw = os.getenv(name, "").strip()
    return _to_int(name, raw) if raw else default


def _to_int(name: str, raw: str) -> int:
    try:
        return int(raw)
    except ValueError:
        # Nilai tidak ditampilkan agar tidak ada kebocoran konfigurasi.
        raise RuntimeError(f"Environment variable {name} harus berupa bilangan bulat") from None


def _optional(name: str) -> Optional[str]:
    value = os.getenv(name, "").strip()
    return value or None


def _bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name, "").strip().lower()
    if not raw:
        return default
    return raw in ("1", "true", "yes", "y")


@dataclass(frozen=True)
class MySQLSettings:
    host: str
    port: int
    database: str
    user: str
    password: str = field(repr=False)  # tidak ikut tercetak
    connect_timeout: int = 10
    query_timeout: int = 60
    ssl_ca: Optional[str] = None  # path CA bila TLS memakai CA tertentu
    ssl_disabled: bool = False  # hanya True jika TLS memang tidak dipakai


@dataclass(frozen=True)
class PostgresSettings:
    host: str
    port: int
    database: str
    user: str
    password: str = field(repr=False)
    connect_timeout: int = 10
    sslmode: Optional[str] = None  # None = default libpq


@dataclass(frozen=True)
class PipelineSettings:
    batch_size: int
    retry_max_attempts: int
    retry_wait_seconds: int
    log_level: str
    log_dir: Path


def load_mysql_settings() -> MySQLSettings:
    # Host, port, dan database sengaja tanpa default. Nilainya harus dikonfirmasi PIC.
    return MySQLSettings(
        host=_required("MYSQL_HOST"),
        port=_required_int("MYSQL_PORT"),
        database=_required("MYSQL_DATABASE"),
        user=_required("MYSQL_USER"),
        password=_required("MYSQL_PASSWORD"),
        connect_timeout=_int_with_default("MYSQL_CONNECT_TIMEOUT", 10),
        query_timeout=_int_with_default("MYSQL_QUERY_TIMEOUT", 60),
        ssl_ca=_optional("MYSQL_SSL_CA"),
        ssl_disabled=_bool("MYSQL_SSL_DISABLED"),
    )


def load_postgres_settings() -> PostgresSettings:
    return PostgresSettings(
        host=_required("POSTGRES_HOST"),
        port=_required_int("POSTGRES_PORT"),
        database=_required("POSTGRES_DB"),
        user=_required("POSTGRES_USER"),
        password=_required("POSTGRES_PASSWORD"),
        connect_timeout=_int_with_default("POSTGRES_CONNECT_TIMEOUT", 10),
        sslmode=_optional("POSTGRES_SSLMODE"),
    )


def load_pipeline_settings() -> PipelineSettings:
    return PipelineSettings(
        batch_size=_int_with_default("BATCH_SIZE", 50000),
        retry_max_attempts=_int_with_default("RETRY_MAX_ATTEMPTS", 3),
        retry_wait_seconds=_int_with_default("RETRY_WAIT_SECONDS", 300),
        log_level=os.getenv("LOG_LEVEL", "INFO"),
        log_dir=BASE_DIR / os.getenv("LOG_DIR", "logs"),
    )
