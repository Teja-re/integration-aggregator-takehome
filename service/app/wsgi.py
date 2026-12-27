from .main import create_app

# Fail fast at startup when required OpenBao settings are missing.
app = create_app()
