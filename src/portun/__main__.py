"""Allow ``python -m portun``; behaves exactly like the ``portun`` console script."""

from __future__ import annotations

from portun.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
