#!/usr/bin/env python3
"""Run the Data Plumber API (from project root, with src on PYTHONPATH)."""
import sys
from pathlib import Path

root = Path(__file__).resolve().parent
src = root / "src"
if str(src) not in sys.path:
    sys.path.insert(0, str(src))

if __name__ == "__main__":
    import uvicorn
    from dotenv import load_dotenv
    load_dotenv(root / ".env")
    uvicorn.run("data_plumber.api:app", host="0.0.0.0", port=8000, reload=True)
