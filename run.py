import os

from app import create_app
from app.database import initialize_database


app = create_app()


def main():
    if (
        app.config.get("ENV") == "development"
        and os.environ.get("WERKZEUG_RUN_MAIN") != "true"
    ):
        initialize_database(app)
    try:
        port = int(os.environ.get("PORT", "5000"))
    except ValueError as error:
        raise RuntimeError("PORT must be a valid integer.") from error
    if not 1 <= port <= 65535:
        raise RuntimeError("PORT must be between 1 and 65535.")
    app.run(host=os.environ.get("HOST", "127.0.0.1"), port=port)


if __name__ == "__main__":
    main()