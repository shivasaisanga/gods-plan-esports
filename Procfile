web: flask --app wsgi db upgrade && flask --app wsgi init-data && gunicorn -c gunicorn.conf.py wsgi:app
