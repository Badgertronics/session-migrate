"""Allow ``python -m session_migrate.gui``."""

from session_migrate.gui.server import main

if __name__ == "__main__":
    raise SystemExit(main())
