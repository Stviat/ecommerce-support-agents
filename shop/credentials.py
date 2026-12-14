"""Only the explicit --live mode reads the current process environment."""
import os


def get_key():
    """The public demo never reads a credential store, dotenv, or key file."""
    return os.environ.get("DEEPSEEK_API_KEY", "").strip()
