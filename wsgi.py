"""Production WSGI entry point for Gunicorn and WSGI-compliant servers."""

from ims import create_app

app = create_app()
