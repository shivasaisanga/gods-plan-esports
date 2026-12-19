import os
from app import create_app

app = create_app(os.getenv("FLASK_ENV"))
application = app  # some hosts look for "application"
