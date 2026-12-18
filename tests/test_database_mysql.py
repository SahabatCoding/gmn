import ssl
from unittest import mock

import mysql.connector
import pytest
from mysql.connector import errors

from config.settings import MySQLSettings
from database import mysql as mdb
from database.errors import DatabaseConnectionError, ErrorCategory, ReadOnlyNotConfirmedError
from database.mysql import ReadOnlyStatus, analyze_grants

SETTINGS = MySQLSettings(
    host="db.example.invalid", port=3307, database="somedb",
    user="secretuser", password="secretpass", connect_timeout=5, query_timeout=30,
)


# --- Fake connection --------------------------------------------------------------------
class FakeCursor:
    def __init__(self, conn):
        self.conn = conn

    def execute(self, sql):
        self.conn.executed.append(sql)
        for prefix, outcome in self.conn.responses.items():
            if sql.startswith(prefix):
                if isinstance(outcome, BaseException):
                    raise outcome
                self.rows = outcome
                return
        self.rows = []

    def fetchall(self):
        return self.rows

    def close(self):
        pass


class FakeConn:
    def __init__(self, responses=None):
        self.responses = responses or {}
        self.executed = []
        self.closed = False

    def cursor(self):
        return FakeCursor(self)

    def close(self):
        self.closed = True


def good_responses(grants=("GRANT SELECT ON `somedb`.* TO `u`@`%`", "GRANT USAGE ON *.* TO `u`@`%`")):
    return {
        "SELECT 1": [(1,)],
        "SELECT DATABASE()": [("somedb",)],
        "SET SESSION": [],
        "SHOW GRANTS": [(g,) for g in grants],
    }


# --- analyze_grants ---------------------------------------------------------------------
def test_read_only_account():
    r = analyze_grants(["GRANT USAGE ON *.* TO `u`@`%`", "GRANT SELECT, SHOW VIEW ON `db`.* TO `u`@`%`"])
    assert r.status is ReadOnlyStatus.READ_ONLY
    assert r.write_privileges == ()


@pytest.mark.parametrize("line,expected", [
    ("GRANT SELECT, INSERT ON `db`.* TO `u`@`%`", "INSERT"),
    ("GRANT ALL PRIVILEGES ON `db`.* TO `u`@`%`", "ALL PRIVILEGES"),
    ("GRANT SELECT, LOCK TABLES ON `db`.* TO `u`@`%`", "LOCK TABLES"),
    ("GRANT SELECT (a, b), UPDATE (c) ON `db`.`t` TO `u`@`%`", "UPDATE"),
    ("GRANT SELECT ON `db`.* TO `u`@`%` WITH GRANT OPTION", "GRANT OPTION"),
    ("GRANT CREATE TEMPORARY TABLES, SELECT ON `db`.* TO `u`@`%`", "CREATE TEMPORARY TABLES"),
])
def test_write_privileges_detected(line, expected):
    r = analyze_grants([line])
    assert r.status is ReadOnlyStatus.HAS_WRITE
    assert expected in r.write_privileges


def test_column_level_select_is_not_write():
    r = analyze_grants(["GRANT SELECT (a, b) ON `db`.`t` TO `u`@`%`"])
    assert r.status is ReadOnlyStatus.READ_ONLY


def test_unknown_privilege_is_undetermined():
    r = analyze_grants(["GRANT SELECT, EXECUTE ON `db`.* TO `u`@`%`"])
    assert r.status is ReadOnlyStatus.UNDETERMINED
    assert r.unrecognized_privileges == ("EXECUTE",)


def test_role_grant_is_undetermined():
    r = analyze_grants(["GRANT USAGE ON *.* TO `u`@`%`", "GRANT `reader`@`%` TO `u`@`%`"])
    assert r.status is ReadOnlyStatus.UNDETERMINED
    assert r.notes


def test_empty_grants_is_undetermined():
    assert analyze_grants([]).status is ReadOnlyStatus.UNDETERMINED


def test_write_wins_over_undetermined():
    r = analyze_grants(["GRANT EXECUTE, DELETE ON `db`.* TO `u`@`%`"])
    assert r.status is ReadOnlyStatus.HAS_WRITE


@pytest.mark.parametrize("grants", [
    ["GRANT INSERT ON `db`.* TO `u`@`%`"],
    ["GRANT EXECUTE ON `db`.* TO `u`@`%`"],
    [],
])
def test_ensure_read_only_blocks(grants):
    with pytest.raises(ReadOnlyNotConfirmedError):
        mdb.ensure_read_only(analyze_grants(grants))


def test_ensure_read_only_passes():
    mdb.ensure_read_only(analyze_grants(["GRANT SELECT ON `db`.* TO `u`@`%`"]))


# --- Klasifikasi error ------------------------------------------------------------------
def _err(errno, msg):
    return errors.Error(msg=msg, errno=errno)


@pytest.mark.parametrize("exc,category", [
    (_err(1045, "Access denied for user 'secretuser'@'10.1.2.3' (using password: YES)"), ErrorCategory.AUTHENTICATION),
    (_err(1049, "Unknown database 'somedb'"), ErrorCategory.DATABASE_NOT_FOUND),
    (_err(1044, "Access denied for user 'secretuser'@'%' to database 'somedb'"), ErrorCategory.INSUFFICIENT_PRIVILEGE),
    (_err(1142, "SELECT command denied to user 'secretuser'@'h' for table 't'"), ErrorCategory.INSUFFICIENT_PRIVILEGE),
    (_err(2003, "Can't connect to MySQL server on 'db.example.invalid:3307' (timed out)"), ErrorCategory.NETWORK_TIMEOUT),
    (TimeoutError("timed out"), ErrorCategory.NETWORK_TIMEOUT),
    (_err(2003, "Can't connect to MySQL server on 'db.example.invalid:3307' (111)"), ErrorCategory.NETWORK_ERROR),
    (_err(2026, "SSL connection error: certificate verify failed"), ErrorCategory.TLS),
    (ssl.SSLError("handshake failure"), ErrorCategory.TLS),
    (_err(9999, "weird"), ErrorCategory.UNKNOWN),
])
def test_classify_mysql_error(exc, category):
    err = mdb.classify_mysql_error(exc)
    assert err.category is category
    text = str(err)
    for secret in ("secretuser", "secretpass", "db.example.invalid", "10.1.2.3"):
        assert secret not in text


# --- open_connection --------------------------------------------------------------------
def test_open_connection_passes_settings_without_ssl_by_default():
    with mock.patch.object(mysql.connector, "connect", return_value="conn") as connect:
        assert mdb.open_connection(SETTINGS) == "conn"
    kwargs = connect.call_args.kwargs
    assert kwargs["host"] == "db.example.invalid" and kwargs["port"] == 3307
    assert kwargs["connection_timeout"] == 5 and kwargs["read_timeout"] == 30
    assert "ssl_ca" not in kwargs and "ssl_disabled" not in kwargs


def test_open_connection_ssl_options():
    with mock.patch.object(mysql.connector, "connect") as connect:
        mdb.open_connection(MySQLSettings(**{**SETTINGS.__dict__, "ssl_ca": "/tmp/ca.pem"}))
        assert connect.call_args.kwargs["ssl_ca"] == "/tmp/ca.pem"
        mdb.open_connection(MySQLSettings(**{**SETTINGS.__dict__, "ssl_disabled": True}))
        assert connect.call_args.kwargs["ssl_disabled"] is True


def test_open_connection_error_is_sanitized():
    boom = _err(1045, "Access denied for user 'secretuser'@'10.1.2.3' (using password: YES)")
    with mock.patch.object(mysql.connector, "connect", side_effect=boom):
        with pytest.raises(DatabaseConnectionError) as info:
            mdb.open_connection(SETTINGS)
    assert info.value.category is ErrorCategory.AUTHENTICATION
    assert "secretuser" not in str(info.value)
    assert info.value.__suppress_context__  # tidak menampilkan traceback driver


# --- Pemeriksaan ------------------------------------------------------------------------
def test_ping():
    assert mdb.ping(FakeConn({"SELECT 1": [(1,)]})) is True
    assert mdb.ping(FakeConn({"SELECT 1": [(0,)]})) is False


def test_verify_active_database():
    assert mdb.verify_active_database(FakeConn({"SELECT DATABASE()": [("somedb",)]}), "somedb") == "somedb"
    with pytest.raises(DatabaseConnectionError) as info:
        mdb.verify_active_database(FakeConn({"SELECT DATABASE()": [(None,)]}), "somedb")
    assert info.value.category is ErrorCategory.DATABASE_NOT_FOUND


def test_apply_query_timeout():
    conn = FakeConn({"SET SESSION": []})
    assert mdb.apply_query_timeout(conn, 60) is True
    assert conn.executed == ["SET SESSION MAX_EXECUTION_TIME = 60000"]
    unsupported = FakeConn({"SET SESSION": _err(1193, "Unknown system variable")})
    assert mdb.apply_query_timeout(unsupported, 60) is False


def test_fetch_grants_decodes_bytes():
    conn = FakeConn({"SHOW GRANTS": [(b"GRANT SELECT ON `db`.* TO `u`@`%`",)]})
    assert mdb.fetch_grants(conn) == ["GRANT SELECT ON `db`.* TO `u`@`%`"]


def test_show_grants_denied_is_privilege_error():
    conn = FakeConn({"SHOW GRANTS": _err(1227, "Access denied; you need privilege")})
    with pytest.raises(DatabaseConnectionError) as info:
        mdb.fetch_grants(conn)
    assert info.value.category is ErrorCategory.INSUFFICIENT_PRIVILEGE


def test_run_connection_check_read_only_ok_and_never_writes():
    conn = FakeConn(good_responses())
    with mock.patch.object(mdb, "open_connection", return_value=conn):
        result = mdb.run_connection_check(SETTINGS)
    assert result.ok and result.active_database == "somedb" and result.query_timeout_applied
    assert conn.closed
    assert all(s.split()[0].upper() in {"SELECT", "SHOW", "SET"} for s in conn.executed)
    assert not any(s.upper().startswith("LOCK") for s in conn.executed)


def test_run_connection_check_flags_write_account():
    conn = FakeConn(good_responses(grants=("GRANT SELECT, INSERT ON `somedb`.* TO `u`@`%`",)))
    with mock.patch.object(mdb, "open_connection", return_value=conn):
        result = mdb.run_connection_check(SETTINGS)
    assert not result.ok
    assert result.privileges.status is ReadOnlyStatus.HAS_WRITE
    assert conn.closed


def test_connection_closed_when_check_fails():
    conn = FakeConn({"SELECT 1": _err(2013, "Lost connection")})
    with mock.patch.object(mdb, "open_connection", return_value=conn):
        with pytest.raises(DatabaseConnectionError):
            mdb.run_connection_check(SETTINGS)
    assert conn.closed
