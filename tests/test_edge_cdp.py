import subprocess
import time
import json
import urllib.request
import os

EDGE_PATH = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
if not os.path.exists(EDGE_PATH):
    EDGE_PATH = r"C:\Program Files\Google\Chrome\Application\chrome.exe"

print(f"Using browser: {EDGE_PATH}")

# Launch browser with remote debugging port and window-size
port = 9222
cmd = [
    EDGE_PATH,
    "--headless",
    "--disable-gpu",
    f"--remote-debugging-port={port}",
    "--window-size=1494,910",
    "--no-sandbox",
    "about:blank"
]
proc = subprocess.Popen(cmd)
time.sleep(2)

try:
    # Query DevTools HTTP endpoint for targets
    req = urllib.request.urlopen(f"http://127.0.0.1:{port}/json")
    targets = json.loads(req.read().decode())
    print("DevTools targets:", len(targets))
finally:
    proc.terminate()
