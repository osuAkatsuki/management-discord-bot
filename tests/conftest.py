import os
from pathlib import Path

# app.common.settings reads these when it's imported
for line in Path(__file__).parent.parent.joinpath(".env.example").read_text().split():
    name, separator, value = line.partition("=")
    if separator:
        is_discord_id = name.endswith(("_ID", "_IDS")) and not name.startswith("AWS_")
        os.environ[name] = value or ("1" if is_discord_id else "")
