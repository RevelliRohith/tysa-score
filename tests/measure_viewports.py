import os
import sys
sys.path.insert(0, os.path.abspath('.'))
import asyncio
if sys.platform == 'win32':
    asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())
import django

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
django.setup()

from django.test import Client
from django.contrib.auth import get_user_model
from playwright.sync_api import sync_playwright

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

with sync_playwright() as p:
    browser = p.chromium.launch(headless=True)
    # Target resolution: 1494 x 910
    context = browser.new_context(viewport={'width': 1494, 'height': 910})
    context.add_cookies([{
        'name': 'sessionid',
        'value': session_key,
        'domain': '127.0.0.1',
        'path': '/',
    }])
    page = context.new_page()

    for name, url in routes:
        page.goto(url, wait_until='networkidle')
        # Measure document height vs viewport height
        scroll_height = page.evaluate("() => document.documentElement.scrollHeight")
        client_height = page.evaluate("() => document.documentElement.clientHeight")
        body_scroll_height = page.evaluate("() => document.body.scrollHeight")
        main_scroll_height = page.evaluate("() => { const m = document.querySelector('main'); return m ? m.scrollHeight : 0; }")
        main_client_height = page.evaluate("() => { const m = document.querySelector('main'); return m ? m.clientHeight : 0; }")
        
        print(f"[{name}] Viewport: 1494x910 | docScroll: {scroll_height} (client: {client_height}) | mainScroll: {main_scroll_height} (client: {main_client_height})")

    browser.close()
