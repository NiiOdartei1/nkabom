from app import create_app


application = create_app({"ENV": "production"})
app = application