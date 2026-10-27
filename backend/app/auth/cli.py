"""Account administration from the server's shell (recovery when no admin can sign in).

    cd backend
    .venv/bin/python -m app.auth.cli list
    .venv/bin/python -m app.auth.cli create-admin admin@example.com "Pat Admin"
    .venv/bin/python -m app.auth.cli reset-password pat@example.com

Passwords are read from the terminal (or ``--password`` for scripts); ``reset-password``
without ``--password`` prints a temporary one. Uses the same ``DATABASE_URL`` / ``DATA_DIR``
settings as the server.
"""
from __future__ import annotations

import argparse
import getpass
import sys

from app import db
from app.auth import passwords, service
from app.services import history_admin
from app.services.errors import ServiceError


def _ask_password(given: str | None) -> str:
    if given:
        return given
    first = getpass.getpass("New password: ")
    if first != getpass.getpass("Repeat it: "):
        raise SystemExit("The passwords don't match.")
    return first


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.auth.cli", description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("list", help="list accounts")
    create = sub.add_parser("create-admin", help="create an admin account")
    create.add_argument("email")
    create.add_argument("name")
    create.add_argument("--password")
    reset = sub.add_parser("reset-password", help="set a new password, unlock and reactivate an account")
    reset.add_argument("email")
    reset.add_argument("--password", help="omit to generate a temporary password")
    args = parser.parse_args(argv)

    db.init_db()
    with db.new_session() as session:
        try:
            if args.command == "list":
                for u in service.list_users(session):
                    state = "active" if u.active else "deactivated"
                    print(f"{u.email:40} {u.role:10} {state:12} {u.name}")
                return 0
            if args.command == "create-admin":
                user = service.create_user(
                    session, email=args.email, name=args.name, role="admin", password=_ask_password(args.password)
                )
                history_admin.record_user_create(session, user, temporary=False,
                                                 actor=history_admin.SERVER_COMMAND_LINE,
                                                 how="a password set on the server's command line")
                session.commit()
                print(f"Created admin {user.email}")
                return 0
            user = service.find_user(session, args.email)
            if user is None:
                print(f"No account for {args.email}", file=sys.stderr)
                return 1
            before = history_admin.user_state(user)
            new = args.password or passwords.temporary_password()
            service.reset_password(session, user, new)
            user.active = True
            history_admin.record_user_update(session, user, before, password_reset=True,
                                             temporary=not args.password, actor=history_admin.SERVER_COMMAND_LINE)
            session.commit()
            print(f"Password reset for {user.email}" + ("" if args.password else f". Temporary password: {new}"))
            return 0
        except ServiceError as exc:
            print(exc.detail, file=sys.stderr)
            return 1


if __name__ == "__main__":
    raise SystemExit(main())
