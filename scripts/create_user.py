"""Create a user. Run from the project root:

    python -m scripts.create_user sample-admin --role ADMIN --name "Administrator"

The password is typed at a hidden prompt and only its hash is stored.
"""

import argparse
import atexit
import getpass
import sys

from werkzeug.security import generate_password_hash

from app.db import close_pool, execute, query_one

MIN_LENGTH = 10


def main() -> int:
    p = argparse.ArgumentParser(description="Create an HVR user")
    p.add_argument("username")
    p.add_argument("--role", default="STAFF", help="role code, e.g. ADMIN, STAFF, VIEWER")
    p.add_argument("--name", default=None, help="full name")
    args = p.parse_args()

    role = query_one("SELECT role_id FROM dbo.roles WHERE code = ?", (args.role.upper(),))
    if role is None:
        print(f"Unknown role: {args.role}")
        return 1
    if query_one(
        "SELECT 1 AS x FROM dbo.users WHERE LOWER(username) = LOWER(?)",
        (args.username,),
    ):
        print("That username already exists.")
        return 1

    password = getpass.getpass("Password: ")
    if len(password) < MIN_LENGTH:
        print(f"Password must be at least {MIN_LENGTH} characters.")
        return 1
    if password != getpass.getpass("Repeat password: "):
        print("Passwords do not match.")
        return 1

    execute(
        "INSERT INTO dbo.users (username, password_hash, full_name, role_id) VALUES (?, ?, ?, ?)",
        (args.username, generate_password_hash(password), args.name, role["role_id"]),
    )
    print(f"User '{args.username}' created.")
    return 0


if __name__ == "__main__":
    atexit.register(close_pool)
    sys.exit(main())
