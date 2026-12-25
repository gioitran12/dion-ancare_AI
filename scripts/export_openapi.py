import json
from pathlib import Path

from ancare.api.main import app

target = Path("docs/openapi.json")
target.parent.mkdir(exist_ok=True)
target.write_text(json.dumps(app.openapi(), ensure_ascii=False, indent=2) + "\n")
