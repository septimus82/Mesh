"""``python -m mesh_cli.docs_pages``: writes (or, with ``--verify``, checks) the command pages in ``docs/generated``."""

from __future__ import annotations

import sys

from engine.tooling import docs_command

from .main import create_parser

if __name__ == "__main__":
    raise SystemExit(docs_command.main(sys.argv[1:], create_parser()))
