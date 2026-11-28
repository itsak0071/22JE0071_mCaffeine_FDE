"""Create the tables and the four users. Safe to run again.

Run from the project folder:  python -m scripts.setup_db
Passwords are typed at hidden prompts, so none are stored in the code.
Running it again sets the passwords again. It does not alter existing tables.
"""

import os
import sys
from getpass import getpass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_engine
from app.models import Base, User
from app.security import hash_password

USERS = [
    # username, is_creator, is_approver
    ("creator1", True, False),
    ("creator2", True, False),
    ("approver1", False, True),
    ("lead1", True, True),
]


def ask_password(username: str) -> str:
    while True:
        first = getpass(f"New password for {username} (hidden): ")
        if len(first) < 8:
            print("Use at least 8 characters.")
        elif getpass("Type it again: ") != first:
            print("The two entries differ. Try again.")
        else:
            return first


def main() -> None:
    if not os.environ.get("DATABASE_URL"):
        os.environ["DATABASE_URL"] = getpass("Paste DATABASE_URL (hidden): ").strip()

    engine = get_engine()
    Base.metadata.create_all(engine)
    print("Tables are ready.")

    with Session(engine) as session:
        for username, is_creator, is_approver in USERS:
            password = ask_password(username)
            user = session.scalar(select(User).where(User.username == username))
            if user is None:
                user = User(username=username)
                session.add(user)
            user.password_hash = hash_password(password)
            user.is_creator = is_creator
            user.is_approver = is_approver
        session.commit()
    print("Saved 4 users.")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit("\nStopped. No users were saved.")
    except Exception as exc:
        # Only the error type: the full message could include the connection string.
        sys.exit(f"Setup failed: {type(exc).__name__}")
