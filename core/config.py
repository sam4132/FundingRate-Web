import os
from dotenv import load_dotenv

load_dotenv() # 自動讀取 .env 檔案

class Config:
    PORT = int(os.environ.get("PORT", 5000))
    API_SECRET = os.environ.get("API_SECRET", "123")
    UPLOAD_URL = os.environ.get("UPLOAD_URL", "http://localhost:5000/api/upload_data")
    MAX_WORKERS = int(os.environ.get("MAX_WORKERS", 8))
    UPDATE_INTERVAL = int(os.environ.get("UPDATE_INTERVAL", 120))
    ACTIVE_EXCHANGES = os.environ.get("ACTIVE_EXCHANGES", "ALL").split(",")
    RUN_STANDALONE=False
    # Exchange Secrets
    BITRUE_KEY = os.environ.get("BITRUE_API_KEY", "")
    BITRUE_SECRET = os.environ.get("BITRUE_API_SECRET", "")