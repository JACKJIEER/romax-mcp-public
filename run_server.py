"""Start the local MCP from a source checkout, including its worker modules."""

import os
import sys
from pathlib import Path


def launch():
    src = str(Path(__file__).resolve().parent / "src")
    sys.path.insert(0, src)
    os.environ["PYTHONPATH"] = src
    from romax_mcp.server import main

    main()


if __name__ == "__main__":
    launch()
