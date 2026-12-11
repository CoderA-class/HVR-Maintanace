import os

from app import create_app
from app.db import _get_pool, close_pool, database_backend

app = create_app()

if __name__ == "__main__":
    import atexit

    from waitress import serve

    if database_backend() == "supabase":
        _get_pool()
        atexit.register(close_pool)
    serve(app, host="0.0.0.0", port=int(os.getenv("PORT", "5222")), threads=8)
