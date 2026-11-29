"""WSGI entry point for managed hosting. Store SQLite outside the website directory."""
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from service import ServiceAPI, application as build_application

database = Path(os.environ.get("FRIDGE_DB_PATH", Path.home() / "private" / "fridge" / "fridge.sqlite3"))
database.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
application = build_application(ServiceAPI(database, int(os.environ.get("FRIDGE_SESSION_DAYS", "30"))))
