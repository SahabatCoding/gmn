import pytest

from config import settings

MYSQL_VARS = {
    "MYSQL_HOST": "db.example.invalid",
    "MYSQL_PORT": "3307",
    "MYSQL_DATABASE": "somedb",
    "MYSQL_USER": "someuser",
    "MYSQL_PASSWORD": "s3cret-pass",
}
POSTGRES_VARS = {
    "POSTGRES_HOST": "pg.example.invalid",
    "POSTGRES_PORT": "5433",
    "POSTGRES_DB": "datamart_dev",
    "POSTGRES_USER": "pguser",
    "POSTGRES_PASSWORD": "pg-s3cret",
}
OPTIONAL_VARS = [
    "MYSQL_CONNECT_TIMEOUT", "MYSQL_QUERY_TIMEOUT", "MYSQL_SSL_CA", "MYSQL_SSL_DISABLED",
    "POSTGRES_CONNECT_TIMEOUT", "POSTGRES_SSLMODE",
]


@pytest.fixture
def clean_env(monkeypatch):
    for name in [*MYSQL_VARS, *POSTGRES_VARS, *OPTIONAL_VARS]:
        monkeypatch.delenv(name, raising=False)
    return monkeypatch


def test_mysql_settings_defaults_and_values(clean_env):
    for k, v in MYSQL_VARS.items():
        clean_env.setenv(k, v)
    s = settings.load_mysql_settings()
    assert (s.host, s.port, s.database, s.user) == ("db.example.invalid", 3307, "somedb", "someuser")
    assert s.connect_timeout == 10
    assert s.query_timeout == 60
    assert s.ssl_ca is None and s.ssl_disabled is False


def test_mysql_port_and_database_have_no_default(clean_env):
    for k, v in MYSQL_VARS.items():
        clean_env.setenv(k, v)
    clean_env.delenv("MYSQL_PORT")
    with pytest.raises(RuntimeError, match="MYSQL_PORT"):
        settings.load_mysql_settings()
    clean_env.setenv("MYSQL_PORT", "3307")
    clean_env.delenv("MYSQL_DATABASE")
    with pytest.raises(RuntimeError, match="MYSQL_DATABASE"):
        settings.load_mysql_settings()


def test_invalid_integer_does_not_echo_value(clean_env):
    for k, v in MYSQL_VARS.items():
        clean_env.setenv(k, v)
    clean_env.setenv("MYSQL_CONNECT_TIMEOUT", "abc-secret")
    with pytest.raises(RuntimeError) as err:
        settings.load_mysql_settings()
    assert "abc-secret" not in str(err.value)


def test_passwords_not_in_repr(clean_env):
    for k, v in {**MYSQL_VARS, **POSTGRES_VARS}.items():
        clean_env.setenv(k, v)
    assert "s3cret-pass" not in repr(settings.load_mysql_settings())
    assert "pg-s3cret" not in repr(settings.load_postgres_settings())


def test_postgres_settings(clean_env):
    for k, v in POSTGRES_VARS.items():
        clean_env.setenv(k, v)
    s = settings.load_postgres_settings()
    assert s.database == "datamart_dev"
    assert s.port == 5433
    assert s.connect_timeout == 10
    assert s.sslmode is None
