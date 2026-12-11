import os


def load_dotenv(*args, **kwargs):
    try:
        from dotenv import load_dotenv as dotenv_loader
    except ModuleNotFoundError as exc:
        if exc.name != "dotenv" or os.getenv("VERCEL") != "1":
            raise
        return False
    return dotenv_loader(*args, **kwargs)
