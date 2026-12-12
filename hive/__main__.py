"""``python -m hive`` entry point; delegates to :func:`hive.cli.main`."""

from hive.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
