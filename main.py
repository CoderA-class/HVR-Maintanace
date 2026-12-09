import os

from waitress import serve

from app import create_app

app = create_app()

if __name__ == "__main__":
    serve(app, host="0.0.0.0", port=int(os.getenv("PORT", "5222")), threads=8)