import sys
import os

print(f"Python version: {sys.version}")
print(f"CWD: {os.getcwd()}")

try:
    import requests
    print("✅ requests imported")
except ImportError:
    print("❌ requests NOT found")

try:
    from google.cloud import firestore
    print("✅ google-cloud-firestore imported")
except ImportError:
    print("❌ google-cloud-firestore NOT found")

try:
    from dotenv import load_dotenv
    print("✅ python-dotenv imported")
except ImportError:
    print("❌ python-dotenv NOT found")

try:
    from quota_manager import QuotaManager
    print("✅ quota_manager imported")
except ImportError:
    print("❌ quota_manager NOT found")

import smart_watchdog
print("✅ smart_watchdog imported successfully")
