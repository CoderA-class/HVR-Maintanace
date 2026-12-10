import atexit
import os

from waitress import serve

from app import create_app
from app.db import _get_pool, close_pool, database_backend

app = create_app()

if __name__ == "__main__":
    if database_backend() == "supabase":
        _get_pool()
        atexit.register(close_pool)
    serve(app, host="0.0.0.0", port=int(os.getenv("PORT", "5222")), threads=8)