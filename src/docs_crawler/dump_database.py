"""Write the whole database to one file for the submission, without its login secrets.

    uv run python -m docs_crawler.dump_database [--out docs-crawler.dump]

Run on your PC with the services up: it calls `docker compose`. Inside the postgres
container it restores the database into an empty scratch database, which also proves that
the dump restores. There it removes the login secrets, dumps the copy with `pg_dump -Fc`,
and copies the file out. The real database is only read.

The secrets: the users' password hashes are replaced by a value no password matches, and
the refresh tokens (sessions) are deleted. When the API starts on a restored database it
sets the admin's and viewer's passwords from `.env` again (seed_users).
"""

import argparse
import subprocess
from collections.abc import Sequence
from pathlib import Path
from typing import Final

SCRUB_STATEMENTS: Final = (
    "UPDATE users SET password_hash = 'removed from the dump'",
    "DELETE FROM refresh_tokens",
)
CONTAINER_FILE: Final = "/tmp/docs-crawler.dump"
COPY_DATABASE: Final = "dump_copy"

# Runs in the postgres container, whose environment holds POSTGRES_USER and POSTGRES_DB;
# local connections there need no password. The trap cleans up on success and on failure.
CONTAINER_SCRIPT: Final = f"""set -eu
full=/tmp/full.dump
trap 'rm -f "$full"; dropdb --if-exists -U "$POSTGRES_USER" {COPY_DATABASE}' EXIT
dropdb --if-exists -U "$POSTGRES_USER" {COPY_DATABASE}
createdb -U "$POSTGRES_USER" {COPY_DATABASE}
echo "dumping $POSTGRES_DB"
pg_dump -Fc -U "$POSTGRES_USER" -d "$POSTGRES_DB" -f "$full"
echo "restoring it into the empty database {COPY_DATABASE}"
pg_restore --no-owner --exit-on-error -U "$POSTGRES_USER" -d {COPY_DATABASE} "$full"
echo "removing the login secrets from the copy"
psql -q -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d {COPY_DATABASE} <<'SQL'
{";\n".join(SCRUB_STATEMENTS)};
SQL
echo "dumping the copy"
pg_dump -Fc -U "$POSTGRES_USER" -d {COPY_DATABASE} -f {CONTAINER_FILE}
"""


def compose(*args: str, script: str | None = None) -> None:
    """Run `docker compose <args>`; stops the program with a message if it fails."""
    command = ["docker", "compose", *args]
    # Bytes, not text: on Windows text mode would turn the script's newlines into CRLF.
    stdin = None if script is None else script.encode()
    try:
        subprocess.run(command, input=stdin, check=True)
    except FileNotFoundError:
        raise SystemExit("docker was not found: install Docker Desktop and start it") from None
    except subprocess.CalledProcessError as error:
        raise SystemExit(
            f"{' '.join(command)} failed (exit {error.returncode}); see the output above. "
            "Are the services up (docker compose up -d)?"
        ) from None


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="python -m docs_crawler.dump_database",
        description="Dump the database, without login secrets, to one pg_restore file.",
    )
    parser.add_argument(
        "--out", type=Path, default=Path("docs-crawler.dump"), help="(default docs-crawler.dump)"
    )
    args = parser.parse_args(argv)
    compose("exec", "-T", "postgres", "sh", "-s", script=CONTAINER_SCRIPT)
    try:
        compose("cp", f"postgres:{CONTAINER_FILE}", str(args.out))
    finally:
        compose("exec", "-T", "postgres", "rm", "-f", CONTAINER_FILE)
    print(f"{args.out}: {args.out.stat().st_size / 1_000_000:.0f} MB")


if __name__ == "__main__":
    main()
