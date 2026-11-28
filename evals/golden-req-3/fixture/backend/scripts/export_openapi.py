"""Write the app's OpenAPI document to openapi.json at the project root.

Run from the project root: ``uv run python scripts/export_openapi.py``.
The committed openapi.json is the contract the frontend member generates
its client from, so it must be re-exported whenever the API surface changes.
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.main import app

OUTPUT = Path(__file__).resolve().parents[1] / "openapi.json"

OUTPUT.write_text(json.dumps(app.openapi(), indent=2, sort_keys=True) + "\n", encoding="utf-8")
print(f"wrote {OUTPUT}")
