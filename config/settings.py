"""Konfigurasi aplikasi. Semua nilai sensitif dibaca dari environment variable."""

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
TABLES_CONFIG_PATH = BASE_DIR / "config" / "tables.yaml"

load_dotenv(BASE_DIR / ".env")


def _required(name: str) -> str:
    value = os.getenv(name)
    if not value:
        raise RuntimeError(f"Environment variable wajib belum diisi: {name}")
    return value


@dataclass(frozen=True)
class MySQLSettings:
    host: str
    port: int
    database: str
    user: str
    password: str = field(repr=False)  # tidak ikut tercetak


@dataclass(frozen=True)
class PostgresSettings:
    host: str
    port: int
    database: str
    schema: str
    user: str
    password: str = field(repr=False)


@dataclass(frozen=True)
class PipelineSettings:
    batch_size: int
    query_timeout_seconds: int
    retry_max_attempts: int
    retry_wait_seconds: int
    log_level: str
    log_dir: Path


def load_mysql_settings() -> MySQLSettings:
    return MySQLSettings(
        host=_required("MYSQL_HOST"),
        port=int(os.getenv("MYSQL_PORT", "3306")),
        database=_required("MYSQL_DATABASE"),
        user=_required("MYSQL_USER"),
        password=_required("MYSQL_PASSWORD"),
    )


def load_postgres_settings() -> PostgresSettings:
    return PostgresSettings(
        host=_required("PG_HOST"),
        port=int(os.getenv("PG_PORT", "5432")),
        database=os.getenv("PG_DATABASE", "datamart_dev"),
        schema=os.getenv("PG_SCHEMA", "bronze_promas"),
        user=_required("PG_USER"),
        password=_required("PG_PASSWORD"),
    )


def load_pipeline_settings() -> PipelineSettings:
    return PipelineSettings(
        batch_size=int(os.getenv("BATCH_SIZE", "50000")),
        query_timeout_seconds=int(os.getenv("QUERY_TIMEOUT_SECONDS", "60")),
        retry_max_attempts=int(os.getenv("RETRY_MAX_ATTEMPTS", "3")),
        retry_wait_seconds=int(os.getenv("RETRY_WAIT_SECONDS", "300")),
        log_level=os.getenv("LOG_LEVEL", "INFO"),
        log_dir=BASE_DIR / os.getenv("LOG_DIR", "logs"),
    )
