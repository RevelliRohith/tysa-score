import os
import sys
sys.path.insert(0, os.path.abspath('.'))
import django

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
django.setup()

from django.test import Client
from django.contrib.auth import get_user_model
from championships.models import Championship
from athletes.models import Athlete
from playwright.sync_api import sync_playwright

User = get_user_model()
admin = User.objects.get(email='admin@tysa.org')

client = Client()
client.force_login(admin)
# get session cookie
session_key = client.session.session_key
print(f"Admin session key: {session_key}")
