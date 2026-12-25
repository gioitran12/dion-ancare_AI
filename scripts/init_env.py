"""Run from the repository root before starting Compose."""
import secrets
from pathlib import Path

template = Path(".env.example").read_text()
for key in ("POSTGRES_PASSWORD", "API_TOKEN", "WEBHOOK_SECRET"):
    template = template.replace(f"{key}=\n", f"{key}={secrets.token_hex(32)}\n")
with Path(".env").open("x") as output:
    output.write(template)
