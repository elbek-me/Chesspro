"""Sozlamalar: maxfiy qiymatlar .env faylidan olinadi."""
import os
from dotenv import load_dotenv

load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN", "")
OWNER = int(os.getenv("OWNER_ID") or 0)
DB_PATH = os.getenv("DB_PATH", "bot.db")
APP_URL = "https://chessproarena.lovable.app"
CLOCK = 600  # 10 daqiqa
