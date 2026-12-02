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
import socket
import base64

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
port = 9225

def send_ws_frame(sock, data):
    payload = data.encode('utf-8')
    length = len(payload)
    frame = bytearray([0x81]) # text frame, FIN
    if length <= 125:
        frame.append(0x80 | length) # masked
    elif length <= 65535:
        frame.append(0x80 | 126)
        frame.extend(length.to_bytes(2, 'big'))
    else:
        frame.append(0x80 | 127)
        frame.extend(length.to_bytes(8, 'big'))
    
    mask = bytearray([0x12, 0x34, 0x56, 0x78])
    frame.extend(mask)
    masked_payload = bytearray([b ^ mask[i % 4] for i, b in enumerate(payload)])
    frame.extend(masked_payload)
    sock.sendall(frame)

def recv_ws_frame(sock):
    header = sock.recv(2)
    if not header:
        return ""
    length = header[1] & 0x7F
    if length == 126:
        ext = sock.recv(2)
        length = int.from_bytes(ext, 'big')
    elif length == 127:
        ext = sock.recv(8)
        length = int.from_bytes(ext, 'big')
    
    data = bytearray()
    while len(data) < length:
        chunk = sock.recv(length - len(data))
        if not chunk:
            break
        data.extend(chunk)
    return data.decode('utf-8', errors='ignore')

viewports = [
    ("1788x910 (Target Reference)", 1788, 910),
    ("1494x910", 1494, 910),
    ("1920x1080 (FHD)", 1920, 1080),
    ("1366x768 (Laptop)", 1366, 768),
]

def run():
    proc = subprocess.Popen([
        EDGE_PATH,
        "--headless",
        "--disable-gpu",
        f"--remote-debugging-port={port}",
        "--window-size=1788,910",
        "--no-sandbox",
        "about:blank"
    ])
    time.sleep(2)

    try:
        req = urllib.request.urlopen(f"http://127.0.0.1:{port}/json")
        targets = json.loads(req.read().decode())
        page_target = [t for t in targets if t.get('type') == 'page'][0]
        ws_url = page_target['webSocketDebuggerUrl']
        
        path = "/" + ws_url.split("/", 3)[-1]
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.connect(("127.0.0.1", port))
        
        upgrade_req = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: 127.0.0.1:{port}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            "Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n"
            "Sec-WebSocket-Version: 13\r\n\r\n"
        )
        s.sendall(upgrade_req.encode('utf-8'))
        resp = s.recv(4096).decode('utf-8', errors='ignore')
        assert "101" in resp, f"Upgrade failed: {resp}"
        
        msg_id = 1
        def call_cdp(method, params=None):
            nonlocal msg_id
            cid = msg_id
            msg_id += 1
            payload = json.dumps({"id": cid, "method": method, "params": params or {}})
            send_ws_frame(s, payload)
            while True:
                raw = recv_ws_frame(s)
                if not raw:
                    return {}
                try:
                    obj = json.loads(raw)
                    if obj.get('id') == cid:
                        return obj.get('result', {})
                except:
                    pass

        call_cdp("Page.enable")
        call_cdp("Network.enable")
        call_cdp("Network.setCookie", {
            "name": "sessionid",
            "value": session_key,
            "domain": "127.0.0.1",
            "path": "/"
        })

        for vp_label, vw, vh in viewports:
            print(f"\n================== AUDIT FOR VIEWPORT: {vp_label} ==================")
            call_cdp("Emulation.setDeviceMetricsOverride", {
                "width": vw,
                "height": vh,
                "deviceScaleFactor": 1.0,
                "mobile": False
            })

            for name, url in routes:
                call_cdp("Page.navigate", {"url": url})
                time.sleep(1.2)
                
                eval_res = call_cdp("Runtime.evaluate", {
                    "expression": """(() => {
                        const winH = window.innerHeight;
                        const winW = window.innerWidth;
                        const docH = document.documentElement.scrollHeight;
                        const docW = document.documentElement.scrollWidth;
                        const main = document.querySelector('main');
                        const mainH = main ? main.scrollHeight : 0;
                        const mainClientH = main ? main.clientHeight : 0;
                        const mainW = main ? main.scrollWidth : 0;
                        const mainClientW = main ? main.clientWidth : 0;
                        const isDocVOverflow = docH > winH;
                        const isDocHOverflow = docW > winW;
                        return { winW, winH, docH, docW, mainH, mainClientH, mainW, mainClientW, isDocVOverflow, isDocHOverflow };
                    })()""",
                    "returnByValue": True
                })
                r = eval_res.get('result', {}).get('value', {})
                print(f"[{name}] Win: {r.get('winW')}x{r.get('winH')} | MainW: {r.get('mainClientW')}px | DocScroll: {r.get('docW')}x{r.get('docH')} | V-Overflow: {r.get('isDocVOverflow')} | H-Overflow: {r.get('isDocHOverflow')}")

        s.close()
    finally:
        proc.terminate()

if __name__ == '__main__':
    run()
