"""Reset a user's password. Run from the project root:

    python -m scripts.reset_user_password sample-admin

The new password is typed at a hidden prompt and only its hash is stored.
"""

import argparse
import atexit
import getpass
import sys

from werkzeug.security import generate_password_hash

from app.db import close_pool, execute, query_one

MIN_LENGTH = 10
MAX_LENGTH = 1024


def main() -> int:
    parser = argparse.ArgumentParser(description="Reset an HVR user's password")
    parser.add_argument("username")
    args = parser.parse_args()

    user = query_one(
        "SELECT user_id FROM dbo.users WHERE LOWER(username) = LOWER(?)",
        (args.username,),
    )
    if user is None:
        print("That username does not exist.")
        return 1

    password = getpass.getpass("New password: ")
    if len(password) < MIN_LENGTH:
        print(f"Password must be at least {MIN_LENGTH} characters.")
        return 1
    if len(password) > MAX_LENGTH:
        print(f"Password must be {MAX_LENGTH} characters or fewer.")
        return 1
    if password != getpass.getpass("Repeat password: "):
        print("Passwords do not match.")
        return 1

    execute(
        """
        UPDATE dbo.users
        SET password_hash = ?, failed_attempts = 0, locked_until = NULL,
            session_version = session_version + 1, updated_at = SYSUTCDATETIME()
        WHERE user_id = ?
        """,
        (generate_password_hash(password), user["user_id"]),
    )
    print(
        f"Password reset for '{args.username}'. "
        "The account's role and activation status were unchanged."
    )
    return 0


if __name__ == "__main__":
    atexit.register(close_pool)
    sys.exit(main())