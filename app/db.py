import os
from contextlib import closing, contextmanager

import pyodbc
from dotenv import load_dotenv

load_dotenv()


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


def get_connection(timeout: int | None = None) -> pyodbc.Connection:
    server = os.getenv("MSSQL_SERVER")
    database = os.getenv("MSSQL_DATABASE")
    if not server or not database:
        raise RuntimeError("MSSQL_SERVER and MSSQL_DATABASE must be configured")

    driver = os.getenv("MSSQL_DRIVER", "ODBC Driver 18 for SQL Server")
    trusted_connection = _env_bool("MSSQL_TRUSTED_CONNECTION", True)
    encrypt = _env_bool("MSSQL_ENCRYPT", True)
    trust_server_certificate = _env_bool(
        "MSSQL_TRUST_SERVER_CERTIFICATE", False
    )
    connection_timeout = (
        timeout if timeout is not None else int(os.getenv("MSSQL_TIMEOUT", "30"))
    )
    if connection_timeout <= 0:
        raise ValueError("Connection timeout must be a positive integer")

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
            raise RuntimeError(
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


def _rows(cursor) -> list[dict]:
    if cursor.description is None:
        return []
    cols = [c[0] for c in cursor.description]
    return [dict(zip(cols, row)) for row in cursor.fetchall()]


def query_all(sql: str, params: tuple = ()) -> list[dict]:
    with closing(get_connection()) as conn:
        cur = conn.cursor()
        cur.execute(sql, params)
        return _rows(cur)


def query_one(sql: str, params: tuple = ()) -> dict | None:
    rows = query_all(sql, params)
    return rows[0] if rows else None


def execute(sql: str, params: tuple = ()) -> int:
    with closing(get_connection()) as conn:
        cur = conn.cursor()
        cur.execute(sql, params)
        count = cur.rowcount
        conn.commit()
        return count


@contextmanager
def transaction():
    """One connection, several statements, all-or-nothing.

        with transaction() as cur:
            cur.execute("INSERT ... OUTPUT INSERTED.check_id VALUES (?)", (x,))
            new_id = cur.fetchone()[0]
            cur.execute("INSERT ...", (new_id,))

    Commits when the block ends, rolls back if it raises.
    """
    conn = get_connection()
    try:
        cur = conn.cursor()
        yield cur
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
