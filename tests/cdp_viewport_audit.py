import os
import sys
sys.path.insert(0, os.path.abspath('.'))
import django

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
django.setup()

from django.test import Client
from django.contrib.auth import get_user_model
import subprocess
import time
import json
import urllib.request
import asyncio
import websockets

User = get_user_model()
admin = User.objects.get(email='admin@tysa.org')
client = Client()
client.force_login(admin)
session_key = client.session.session_key

routes = [
    ("Traditional D", "http://127.0.0.1:8027/scoring/traditional-d/"),
    ("Artistic Single D", "http://127.0.0.1:8027/scoring/artistic-single-d/"),
    ("Artistic Pair D", "http://127.0.0.1:8027/scoring/artistic-pair-d/"),
    ("Rhythmic Pair D", "http://127.0.0.1:8027/scoring/rhythmic-pair-d/"),
    ("Evaluator Desk", "http://127.0.0.1:8027/scoring/evaluator/"),
]

EDGE_PATH = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
port = 9223

async def run_audit():
    proc = subprocess.Popen([
        EDGE_PATH,
        "--headless",
        "--disable-gpu",
        f"--remote-debugging-port={port}",
        "--window-size=1494,910",
        "--no-sandbox",
        "about:blank"
    ])
    await asyncio.sleep(2)
    
    try:
        req = urllib.request.urlopen(f"http://127.0.0.1:{port}/json")
        targets = json.loads(req.read().decode())
        page_target = [t for t in targets if t.get('type') == 'page'][0]
        ws_url = page_target['webSocketDebuggerUrl']
        
        async with websockets.connect(ws_url) as ws:
            msg_id = 1
            async def send_cmd(method, params=None):
                nonlocal msg_id
                cid = msg_id
                msg_id += 1
                payload = {"id": cid, "method": method, "params": params or {}}
                await ws.send(json.dumps(payload))
                while True:
                    resp = json.loads(await ws.recv())
                    if resp.get('id') == cid:
                        return resp.get('result', {})

            await send_cmd("Page.enable")
            await send_cmd("Network.enable")
            await send_cmd("Network.setCookie", {
                "name": "sessionid",
                "value": session_key,
                "domain": "127.0.0.1",
                "path": "/"
            })
            await send_cmd("Emulation.setDeviceMetricsOverride", {
                "width": 1494,
                "height": 910,
                "deviceScaleFactor": 1.0,
                "mobile": False
            })

            results = []
            for name, url in routes:
                await send_cmd("Page.navigate", {"url": url})
                await asyncio.sleep(1.5)
                
                # Evaluate dimensions
                eval_res = await send_cmd("Runtime.evaluate", {
                    "expression": """(() => {
                        const winH = window.innerHeight;
                        const winW = window.innerWidth;
                        const docH = document.documentElement.scrollHeight;
                        const docClientH = document.documentElement.clientHeight;
                        const bodyH = document.body.scrollHeight;
                        const main = document.querySelector('main');
                        const mainH = main ? main.scrollHeight : 0;
                        const mainClientH = main ? main.clientHeight : 0;
                        const isDocOverflowing = docH > winH;
                        return { winW, winH, docH, docClientH, bodyH, mainH, mainClientH, isDocOverflowing };
                    })()""",
                    "returnByValue": True
                })
                res = eval_res.get('value', {})
                results.append((name, res))

            print("\n================== VIEWPORT 1494x910 VERIFICATION REPORT ==================")
            for name, r in results:
                print(f"[{name}] Viewport: {r.get('winW')}x{r.get('winH')} | DocScroll: {r.get('docH')} (winH: {r.get('winH')}) | MainScroll: {r.get('mainH')} (client: {r.get('mainClientH')}) | PageOverflow: {r.get('isDocOverflowing')}")
            print("===========================================================================\n")
    finally:
        proc.terminate()

if __name__ == '__main__':
    asyncio.run(run_audit())
