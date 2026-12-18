"""Kategori error koneksi database.

Pesan error sengaja dibuat tetap (tidak menyalin pesan driver) karena pesan driver
dapat memuat username, host, atau detail credential lain.
"""

from enum import Enum
from typing import Optional


class ErrorCategory(str, Enum):
    NETWORK_TIMEOUT = "network_timeout"
    NETWORK_ERROR = "network_error"
    AUTHENTICATION = "authentication_failure"
    TLS = "tls_failure"
    DATABASE_NOT_FOUND = "database_not_found"
    SCHEMA_NOT_FOUND = "schema_not_found"
    INSUFFICIENT_PRIVILEGE = "insufficient_privilege"
    UNKNOWN = "unknown"


_MESSAGES = {
    ErrorCategory.NETWORK_TIMEOUT: "Koneksi timeout. Periksa jaringan, firewall, atau whitelist IP server MW.",
    ErrorCategory.NETWORK_ERROR: "Server tidak dapat dijangkau (host/port salah, ditolak, atau jaringan terputus).",
    ErrorCategory.AUTHENTICATION: "Autentikasi gagal. Periksa username dan password.",
    ErrorCategory.TLS: "Negosiasi TLS/SSL gagal. Periksa konfigurasi TLS dan sertifikat.",
    ErrorCategory.DATABASE_NOT_FOUND: "Database tidak ditemukan atau tidak sesuai target.",
    ErrorCategory.SCHEMA_NOT_FOUND: "Schema target tidak ditemukan.",
    ErrorCategory.INSUFFICIENT_PRIVILEGE: "Privilege akun tidak mencukupi.",
    ErrorCategory.UNKNOWN: "Error database tidak dikenali.",
}


class DatabaseConnectionError(Exception):
    """Error database yang sudah disanitasi. Aman untuk dicatat ke log."""

    def __init__(self, category: ErrorCategory, code: Optional[str] = None, detail: Optional[str] = None):
        self.category = category
        self.code = code
        message = _MESSAGES[category]
        if detail:
            message = f"{message} {detail}"
        if code:
            message = f"{message} (kode: {code})"
        super().__init__(message)


class ReadOnlyNotConfirmedError(Exception):
    """Akun MySQL tidak terbukti read-only. Penarikan data harus dihentikan."""
