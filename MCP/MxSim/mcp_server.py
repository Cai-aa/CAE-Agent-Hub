"""MxSim.Mechanical MCP server entry point."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "src"))

from mxsim_mcp.server import main

if __name__ == "__main__":
    main()
