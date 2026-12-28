#!/bin/sh
set -e

# Apply migrations, then hand over to the CMD (gunicorn by default).
python manage.py migrate --noinput

exec "$@"
