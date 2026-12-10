import os
import re
import threading
from contextlib import contextmanager
from functools import lru_cache

import psycopg
from psycopg_pool import ConnectionPool
try:
    import pyodbc
except ImportError:  # Supabase-only deployment
    pyodbc = None
import sqlglot
from dotenv import load_dotenv
from sqlglot.errors import SqlglotError

load_dotenv()

_DATEADD = re.compile(
    r"DATEADD\s*\(\s*(?P<unit>DAY|MONTH|MINUTE)\s*,\s*"
    r"(?P<amount>\?|[-+]?\d+)\s*,\s*"
    r"(?P<base>SYSUTCDATETIME\s*\(\s*\)|\?|[\w.]+)\s*\)",
    re.IGNORECASE,
)
_MAXRECURSION = re.compile(r"\s+OPTION\s*\(\s*MAXRECURSION\s+\d+\s*\)", re.IGNORECASE)
_SYSUTCDATETIME = re.compile(r"\bSYSUTCDATETIME\s*\(\s*\)", re.IGNORECASE)
_CURRENT_MONTH_START = re.compile(
    r"DATEFROMPARTS\s*\(\s*YEAR\s*\(\s*SYSUTCDATETIME\s*\(\s*\)\s*\)\s*,\s*"
    r"MONTH\s*\(\s*SYSUTCDATETIME\s*\(\s*\)\s*\)\s*,\s*1\s*\)",
    re.IGNORECASE,
)
_TOP_OUTPUT = re.compile(r"\bRETURNING\s+INSERTED\.", re.IGNORECASE)

_pool: ConnectionPool | None = None
_pool_url: str | None = None
_pool_lock = threading.Lock()


class DatabaseConfigurationError(RuntimeError):
    pass


class DatabaseDialectError(RuntimeError):
    pass


DB_ERROR_TYPES = tuple(t for t in (
    getattr(pyodbc, "Error", None), psycopg.Error, DatabaseConfigurationError) if t)
DB_INTEGRITY_ERROR_TYPES = tuple(t for t in (
    getattr(pyodbc, "IntegrityError", None), psycopg.IntegrityError) if t)


def database_backend() -> str:
    backend = os.getenv("DATABASE_BACKEND", "mssql").strip().lower()
    if backend not in {"mssql", "supabase"}:
        raise DatabaseConfigurationError(
            "DATABASE_BACKEND must be either 'mssql' or 'supabase'."
        )
    return backend


def _odbc_value(value: str) -> str:
    return "{" + value.replace("}", "}}") + "}"


def _env_bool(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    normalized = value.strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    raise ValueError(f"{name} must be a boolean value")


def _supabase_url() -> str:
    connection_string = os.getenv("SUPABASE_DB_URL", "").strip()
    if not connection_string:
        raise DatabaseConfigurationError(
            "SUPABASE_DB_URL must be set when DATABASE_BACKEND='supabase'."
        )
    if not connection_string.lower().startswith(("postgresql://", "postgres://")):
        raise DatabaseConfigurationError(
            "SUPABASE_DB_URL must be a PostgreSQL connection URI."
        )
    return connection_string


def _get_pool() -> ConnectionPool:
    global _pool, _pool_url
    url = _supabase_url()
    timeout = int(os.getenv("SUPABASE_DB_TIMEOUT", "30"))
    if timeout <= 0:
        raise ValueError("Connection timeout must be a positive integer")
    with _pool_lock:
        if _pool is None or _pool_url != url:
            if _pool is not None:
                _pool.close()
            _pool = ConnectionPool(
                url,
                min_size=2,
                max_size=10,
                max_idle=120,
                max_lifetime=1800,
                timeout=timeout,
                kwargs={
                    "sslmode": "require",
                    "prepare_threshold": None,
                    "autocommit": True,
                    "keepalives": 1,
                    "keepalives_idle": 30,
                    "keepalives_interval": 10,
                    "keepalives_count": 3,
                },
                open=True,
            )
            _pool_url = url
        return _pool


def close_pool() -> None:
    global _pool, _pool_url
    with _pool_lock:
        if _pool is not None:
            _pool.close()
            _pool = None
            _pool_url = None


def _acquire(backend: str):
    if backend == "supabase":
        return _get_pool().getconn()
    return get_connection(backend=backend)


def _release(conn, backend: str) -> None:
    if backend == "supabase":
        try:
            _get_pool().putconn(conn)
        except Exception:
            try:
                conn.close()
            except Exception:
                pass
    else:
        try:
            conn.close()
        except Exception:
            pass


def get_connection(timeout: int | None = None, *, backend: str | None = None):
    backend = backend or database_backend()
    timeout_variable = "SUPABASE_DB_TIMEOUT" if backend == "supabase" else "MSSQL_TIMEOUT"
    connection_timeout = (
        timeout if timeout is not None else int(os.getenv(timeout_variable, "30"))
    )
    if connection_timeout <= 0:
        raise ValueError("Connection timeout must be a positive integer")

    if backend == "supabase":
        connection_string = _supabase_url()
        return psycopg.connect(
            connection_string,
            connect_timeout=connection_timeout,
            sslmode="require",
            prepare_threshold=None,
        )
    if backend != "mssql":
        raise DatabaseConfigurationError(
            "The database backend must be either 'mssql' or 'supabase'."
        )

    if pyodbc is None:
        raise DatabaseConfigurationError("pyodbc is not installed; use DATABASE_BACKEND=supabase.")
    server = os.getenv("MSSQL_SERVER")
    database = os.getenv("MSSQL_DATABASE")
    if not server or not database:
        raise DatabaseConfigurationError(
            "MSSQL_SERVER and MSSQL_DATABASE must be configured"
        )

    driver = os.getenv("MSSQL_DRIVER", "ODBC Driver 18 for SQL Server")
    trusted_connection = _env_bool("MSSQL_TRUSTED_CONNECTION", True)
    encrypt = _env_bool("MSSQL_ENCRYPT", True)
    trust_server_certificate = _env_bool(
        "MSSQL_TRUST_SERVER_CERTIFICATE", False
    )
    parts = [
        f"DRIVER={_odbc_value(driver)}",
        f"SERVER={_odbc_value(server)}",
        f"DATABASE={_odbc_value(database)}",
    ]
    if trusted_connection:
        parts.append("Trusted_Connection=yes")
    else:
        username = os.getenv("MSSQL_USERNAME")
        password = os.getenv("MSSQL_PASSWORD")
        if not username or not password:
            raise DatabaseConfigurationError(
                "MSSQL_USERNAME and MSSQL_PASSWORD are required when "
                "MSSQL_TRUSTED_CONNECTION is disabled"
            )
        parts.extend(
            (
                f"UID={_odbc_value(username)}",
                f"PWD={_odbc_value(password)}",
            )
        )

    parts.extend(
        (
            f"Encrypt={'yes' if encrypt else 'no'}",
            f"TrustServerCertificate={'yes' if trust_server_certificate else 'no'}",
        )
    )
    return pyodbc.connect(";".join(parts), timeout=connection_timeout)


def _replace_question_marks(sql: str) -> str:
    output = []
    quote = None
    index = 0
    while index < len(sql):
        char = sql[index]
        if quote:
            output.append(char)
            if char == quote:
                if index + 1 < len(sql) and sql[index + 1] == quote:
                    output.append(sql[index + 1])
                    index += 1
                else:
                    quote = None
        elif char in {"'", '"'}:
            quote = char
            output.append(char)
        elif char == "?":
            output.append("%s")
        else:
            output.append(char)
        index += 1
    return "".join(output)


@lru_cache(maxsize=512)
def translate_sql_for_supabase(sql: str) -> str:
    recursive_month_series = (
        "month_series as" in sql.lower() and "from month_series" in sql.lower()
    )
    statement = _DATEADD.sub(
        lambda match: (
            f"({match.group('base')} + ({match.group('amount')}) "
            f"* INTERVAL '1 {match.group('unit').lower()}')"
        ),
        sql,
    )
    statement = _CURRENT_MONTH_START.sub(
        "DATE_TRUNC('month', SYSUTCDATETIME())",
        statement,
    )
    statement = _SYSUTCDATETIME.sub("timezone('UTC', CURRENT_TIMESTAMP)", statement)
    statement = _MAXRECURSION.sub("", statement)
    statement = statement.lstrip(";\r\n\t ")
    try:
        translated = sqlglot.transpile(
            statement,
            read="tsql",
            write="postgres",
            unsupported_level="RAISE",
        )
    except SqlglotError as exc:
        raise DatabaseDialectError(
            "A query could not be translated from SQL Server to PostgreSQL."
        ) from exc
    if len(translated) != 1:
        raise DatabaseDialectError("Expected one SQL statement for a database call.")
    result = _TOP_OUTPUT.sub("RETURNING ", _replace_question_marks(translated[0]))
    if recursive_month_series:
        # SQL Server infers recursive CTEs; PostgreSQL requires the keyword.
        result = re.sub(
            r"^\s*WITH\b",
            "WITH RECURSIVE",
            result,
            count=1,
            flags=re.IGNORECASE,
        )
    return result


class _Cursor:
    def __init__(self, cursor, backend: str):
        self._cursor = cursor
        self._backend = backend

    def execute(self, sql: str, *parameters):
        if self._backend == "supabase":
            sql = translate_sql_for_supabase(sql)
            if len(parameters) == 1 and isinstance(parameters[0], (tuple, list, dict)):
                bound = parameters[0]
            elif parameters:
                bound = parameters
            else:
                bound = None
            if bound is None:
                self._cursor.execute(sql)
            else:
                self._cursor.execute(sql, bound)
        elif parameters:
            self._cursor.execute(sql, *parameters)
        else:
            self._cursor.execute(sql)
        return self

    def __getattr__(self, name):
        return getattr(self._cursor, name)


def _rows(cursor) -> list[dict]:
    if cursor.description is None:
        return []
    cols = [
        column.name if hasattr(column, "name") else column[0]
        for column in cursor.description
    ]
    return [dict(zip(cols, row)) for row in cursor.fetchall()]


def query_all(sql: str, params: tuple = ()) -> list[dict]:
    backend = database_backend()
    attempts = 2 if backend == "supabase" else 1
    for attempt in range(attempts):
        conn = _acquire(backend)
        try:
            cur = _Cursor(conn.cursor(), backend)
            cur.execute(sql, params)
            return _rows(cur)
        except psycopg.OperationalError:
            try:
                conn.close()
            except Exception:
                pass
            if attempt + 1 >= attempts:
                raise
        finally:
            _release(conn, backend)


def query_one(sql: str, params: tuple = ()) -> dict | None:
    rows = query_all(sql, params)
    return rows[0] if rows else None


def execute(sql: str, params: tuple = ()) -> int:
    backend = database_backend()
    conn = _acquire(backend)
    try:
        cur = _Cursor(conn.cursor(), backend)
        cur.execute(sql, params)
        count = cur.rowcount
        if not getattr(conn, "autocommit", False):
            conn.commit()
        return count
    except Exception:
        if not getattr(conn, "autocommit", False):
            try:
                conn.rollback()
            except Exception:
                pass
        raise
    finally:
        _release(conn, backend)


@contextmanager
def transaction():
    """Yield a cursor and commit the transaction only after the block succeeds."""
    backend = database_backend()
    conn = _acquire(backend)
    previous_autocommit = getattr(conn, "autocommit", False)
    if backend == "supabase" and previous_autocommit:
        conn.autocommit = False
    try:
        cur = _Cursor(conn.cursor(), backend)
        yield cur
        conn.commit()
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
        raise
    finally:
        if backend == "supabase" and previous_autocommit:
            try:
                conn.autocommit = True
            except Exception:
                pass
        _release(conn, backend)