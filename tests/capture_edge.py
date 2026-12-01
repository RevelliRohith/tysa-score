import os
import sys
import subprocess
import time
import json
import base64
import urllib.request

# Use Edge headless with --screenshot and window-size
EDGE_PATH = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
OUT_DIR = os.path.abspath("tests/screenshots_1494x910")
os.makedirs(OUT_DIR, exist_ok=True)

# Cookie string
import django
sys.path.insert(0, os.path.abspath('.'))
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
django.setup()
from django.test import Client
from django.contrib.auth import get_user_model
User = get_user_model()
admin = User.objects.get(email='admin@tysa.org')
c = Client()
c.force_login(admin)
session_key = c.session.session_key

routes = [
    ("Traditional_D", "http://127.0.0.1:8027/scoring/traditional-d/"),
    ("Artistic_Single_D", "http://127.0.0.1:8027/scoring/artistic-single-d/"),
    ("Artistic_Pair_D", "http://127.0.0.1:8027/scoring/artistic-pair-d/"),
    ("Rhythmic_Pair_D", "http://127.0.0.1:8027/scoring/rhythmic-pair-d/"),
    ("Evaluator_Desk", "http://127.0.0.1:8027/scoring/evaluator/"),
]

print(f"Session key: {session_key}")

for name, url in routes:
    out_file = os.path.join(OUT_DIR, f"{name}.png")
    # Launch Edge directly with --screenshot
    cmd = [
        EDGE_PATH,
        "--headless",
        "--disable-gpu",
        "--window-size=1494,910",
        f"--user-data-dir={os.path.join(OUT_DIR, 'profile_' + name)}",
        f"--screenshot={out_file}",
        url
    ]
    # To include session cookie, we can use the CDP or Python simple script.
    # Let's run Edge headless
    subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if os.path.exists(out_file):
        print(f"Captured {name}: {os.path.getsize(out_file)} bytes")
    else:
        print(f"Failed to capture {name}")
