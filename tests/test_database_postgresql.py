from unittest import mock

import psycopg
import pytest
from psycopg import errors

from config.settings import PostgresSettings
from database import postgresql as pdb
from database.errors import DatabaseConnectionError, ErrorCategory

SETTINGS = PostgresSettings(
    host="pg.example.invalid", port=5433, database="datamart_dev",
    user="secretuser", password="secretpass", connect_timeout=5,
)


# --- Fake connection --------------------------------------------------------------------
class FakeCursor:
    def __init__(self, conn):
        self.conn = conn

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params=()):
        self.conn.executed.append((sql, params))
        for marker, outcome in self.conn.responses.items():
            if marker in sql:
                if isinstance(outcome, BaseException):
                    raise outcome
                self.rows = outcome
                return
        self.rows = []

    def fetchall(self):
        return self.rows


class FakeConn:
    def __init__(self, responses=None):
        self.responses = responses or {}
        self.executed = []
        self.closed = False
        self.rolled_back = False

    def cursor(self):
        return FakeCursor(self)

    def rollback(self):
        self.rolled_back = True

    def close(self):
        self.closed = True


def good_responses(usage=True, create=True, tables=("t1", "t2")):
    return {
        "SELECT 1": [(1,)],
        "current_database()": [("datamart_dev",)],
        "pg_namespace": [("bronze_promas",)],
        "has_schema_privilege": [(usage, create)],
        "pg_tables": [(t,) for t in tables],
    }


# --- Klasifikasi error ------------------------------------------------------------------
@pytest.mark.parametrize("exc,category", [
    (psycopg.OperationalError('connection failed: FATAL: password authentication failed for user "secretuser"'),
     ErrorCategory.AUTHENTICATION),
    (psycopg.OperationalError("connection failed: connection to server at \"10.1.2.3\", port 5433 failed: timeout expired"),
     ErrorCategory.NETWORK_TIMEOUT),
    (psycopg.OperationalError('connection failed: FATAL: database "secretdb" does not exist'),
     ErrorCategory.DATABASE_NOT_FOUND),
    (psycopg.OperationalError("connection failed: server does not support SSL, but SSL was required"),
     ErrorCategory.TLS),
    (psycopg.OperationalError("connection failed: Connection refused Is the server running on host \"10.1.2.3\"?"),
     ErrorCategory.NETWORK_ERROR),
    (errors.InsufficientPrivilege("permission denied for schema secretschema"),
     ErrorCategory.INSUFFICIENT_PRIVILEGE),
    (ValueError("???"), ErrorCategory.UNKNOWN),
])
def test_classify_postgres_error(exc, category):
    err = pdb.classify_postgres_error(exc)
    assert err.category is category
    text = str(err)
    for secret in ("secretuser", "secretpass", "10.1.2.3", "secretdb", "secretschema", "pg.example.invalid"):
        assert secret not in text


# --- open_connection --------------------------------------------------------------------
def test_open_connection_rejects_other_database_without_connecting():
    other = PostgresSettings(**{**SETTINGS.__dict__, "database": "postgres"})
    with mock.patch.object(psycopg, "connect") as connect:
        with pytest.raises(DatabaseConnectionError) as info:
            pdb.open_connection(other)
    assert info.value.category is ErrorCategory.DATABASE_NOT_FOUND
    connect.assert_not_called()


def test_open_connection_passes_settings():
    with mock.patch.object(psycopg, "connect", return_value="conn") as connect:
        assert pdb.open_connection(SETTINGS) == "conn"
    kwargs = connect.call_args.kwargs
    assert kwargs["dbname"] == "datamart_dev" and kwargs["port"] == 5433
    assert kwargs["connect_timeout"] == 5
    assert "sslmode" not in kwargs


def test_open_connection_sslmode_and_error_sanitized():
    with mock.patch.object(psycopg, "connect", return_value="conn") as connect:
        pdb.open_connection(PostgresSettings(**{**SETTINGS.__dict__, "sslmode": "require"}))
    assert connect.call_args.kwargs["sslmode"] == "require"

    boom = psycopg.OperationalError('FATAL: password authentication failed for user "secretuser"')
    with mock.patch.object(psycopg, "connect", side_effect=boom):
        with pytest.raises(DatabaseConnectionError) as info:
            pdb.open_connection(SETTINGS)
    assert info.value.category is ErrorCategory.AUTHENTICATION
    assert "secretuser" not in str(info.value)


# --- Pemeriksaan ------------------------------------------------------------------------
def test_ping_and_verify_database():
    assert pdb.ping(FakeConn({"SELECT 1": [(1,)]})) is True
    assert pdb.verify_database(FakeConn({"current_database()": [("datamart_dev",)]})) == "datamart_dev"
    with pytest.raises(DatabaseConnectionError) as info:
        pdb.verify_database(FakeConn({"current_database()": [("postgres",)]}))
    assert info.value.category is ErrorCategory.DATABASE_NOT_FOUND


def test_verify_schema_missing():
    with pytest.raises(DatabaseConnectionError) as info:
        pdb.verify_schema(FakeConn({"pg_namespace": []}))
    assert info.value.category is ErrorCategory.SCHEMA_NOT_FOUND


def test_schema_privileges_and_tables_are_scoped_to_target_schema():
    conn = FakeConn(good_responses(usage=True, create=False))
    assert pdb.check_schema_privileges(conn) == (True, False)
    assert pdb.list_existing_tables(conn) == ("t1", "t2")
    for _sql, params in conn.executed:
        assert set(params) == {"bronze_promas"}


def test_run_connection_check_ok():
    conn = FakeConn(good_responses())
    with mock.patch.object(pdb, "open_connection", return_value=conn):
        result = pdb.run_connection_check(SETTINGS)
    assert result.ok
    assert result.existing_tables == ("t1", "t2")
    assert conn.closed and conn.rolled_back
    assert all(sql.lstrip().upper().startswith("SELECT") for sql, _ in conn.executed)


def test_run_connection_check_missing_create_is_not_ok():
    conn = FakeConn(good_responses(create=False))
    with mock.patch.object(pdb, "open_connection", return_value=conn):
        result = pdb.run_connection_check(SETTINGS)
    assert result.has_usage and not result.has_create and not result.ok


def test_run_connection_check_without_usage_skips_table_listing():
    conn = FakeConn(good_responses(usage=False, create=False))
    with mock.patch.object(pdb, "open_connection", return_value=conn):
        result = pdb.run_connection_check(SETTINGS)
    assert result.existing_tables == ()
    assert not any("pg_tables" in sql for sql, _ in conn.executed)


def test_connection_closed_when_check_fails():
    conn = FakeConn({"SELECT 1": errors.InsufficientPrivilege("denied")})
    with mock.patch.object(pdb, "open_connection", return_value=conn):
        with pytest.raises(DatabaseConnectionError) as info:
            pdb.run_connection_check(SETTINGS)
    assert info.value.category is ErrorCategory.INSUFFICIENT_PRIVILEGE
    assert conn.closed
