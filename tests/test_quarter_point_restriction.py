import os
import sys

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

import django
from decimal import Decimal

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
django.setup()

from scoring.views import is_quarter_point
from django.test import RequestFactory
from django.contrib.auth import get_user_model
from scoring.views import (
    scoring_traditional_d,
    scoring_artistic_single_d,
    scoring_artistic_pair_d,
    scoring_rhythmic_pair_d
)
from registrations.models import EventEntry
from scoring.models import Performance, JudgeSubmission

User = get_user_model()

def test_is_quarter_point():
    print("Testing is_quarter_point helper...")
    valid_values = ['0.00', '0.25', '0.50', '0.75', '1.00', '6.00', '6.25', '6.50', '6.75', '7.00', '7.25', '7.50', '10.00']
    for v in valid_values:
        assert is_quarter_point(Decimal(v)) is True, f"Failed for valid value: {v}"

    invalid_values = ['6.10', '6.20', '6.30', '6.40', '6.60', '7.15', '7.33', '8.125', '0.1', '9.99']
    for v in invalid_values:
        assert is_quarter_point(Decimal(v)) is False, f"Failed for invalid value: {v}"

    print("✓ is_quarter_point passed all validation tests.")

def test_backend_rejections():
    print("\nTesting backend rejections for invalid multiples of 0.25...")
    rf = RequestFactory()
    
    # Check Artistic Single
    perf = Performance.objects.filter(event_entry__event_config__event_type='ARTISTIC_SINGLE').first()
    if perf:
        judge = User.objects.filter(is_superuser=True).first() or User.objects.first()
        sub = JudgeSubmission.objects.filter(performance=perf, judge_role='D1_JUDGE').first()
        if sub:
            sub.is_locked = False
            sub.save(update_fields=['is_locked'])

        # Post invalid score: 6.10
        req = rf.post(f'/scoring/artistic-single-d/?perf_id={perf.id}&seq=1', {
            'is_ajax': '1',
            'action': 'save_item',
            'item_seq': '1',
            'execution_score': '6.10'
        }, HTTP_X_REQUESTED_WITH='XMLHttpRequest')
        req.user = judge
        resp = scoring_artistic_single_d(req)
        assert resp.status_code == 400, f"Expected 400 rejection for 6.10, got {resp.status_code}"
        assert b"must be in exact increments of 0.25" in resp.content
        print("✓ Artistic Single D correctly rejected invalid score 6.10 with HTTP 400.")

        # Post valid score: 6.25
        req_valid = rf.post(f'/scoring/artistic-single-d/?perf_id={perf.id}&seq=1', {
            'is_ajax': '1',
            'action': 'save_item',
            'item_seq': '1',
            'execution_score': '6.25'
        }, HTTP_X_REQUESTED_WITH='XMLHttpRequest')
        req_valid.user = judge
        resp_valid = scoring_artistic_single_d(req_valid)
        assert resp_valid.status_code == 200, f"Expected 200 for 6.25, got {resp_valid.status_code}"
        print("✓ Artistic Single D successfully accepted valid score 6.25.")

    # Check Artistic Pair
    perf_ap = Performance.objects.filter(event_entry__event_config__event_type='ARTISTIC_PAIR').first()
    if perf_ap:
        judge = User.objects.filter(is_superuser=True).first() or User.objects.first()
        sub_ap = JudgeSubmission.objects.filter(performance=perf_ap, judge_role='D1_JUDGE').first()
        if sub_ap:
            sub_ap.is_locked = False
            sub_ap.save(update_fields=['is_locked'])

        # Post invalid score: 7.30
        req = rf.post(f'/scoring/artistic-pair-d/?perf_id={perf_ap.id}&seq=1', {
            'is_ajax': '1',
            'action': 'save_item',
            'item_seq': '1',
            'chest_a_exec': '7.30',
            'chest_b_exec': '8.00',
            'formation_exec': '8.00'
        }, HTTP_X_REQUESTED_WITH='XMLHttpRequest')
        req.user = judge
        resp = scoring_artistic_pair_d(req)
        assert resp.status_code == 400, f"Expected 400 rejection for 7.30, got {resp.status_code}"
        assert b"must be in exact increments of 0.25" in resp.content
        print("✓ Artistic Pair D correctly rejected invalid score 7.30 with HTTP 400.")

        # Post valid score: 7.25
        req_valid = rf.post(f'/scoring/artistic-pair-d/?perf_id={perf_ap.id}&seq=1', {
            'is_ajax': '1',
            'action': 'save_item',
            'item_seq': '1',
            'chest_a_exec': '7.25',
            'chest_b_exec': '8.00',
            'formation_exec': '8.25'
        }, HTTP_X_REQUESTED_WITH='XMLHttpRequest')
        req_valid.user = judge
        resp_valid = scoring_artistic_pair_d(req_valid)
        assert resp_valid.status_code == 200, f"Expected 200 for 7.25, got {resp_valid.status_code}"
        print("✓ Artistic Pair D successfully accepted valid score 7.25.")

    # Check Rhythmic Pair
    perf_rp = Performance.objects.filter(event_entry__event_config__event_type='RHYTHMIC_PAIR').first()
    if perf_rp:
        judge = User.objects.filter(is_superuser=True).first() or User.objects.first()
        sub_rp = JudgeSubmission.objects.filter(performance=perf_rp, judge_role='D1_JUDGE').first()
        if sub_rp:
            sub_rp.is_locked = False
            sub_rp.save(update_fields=['is_locked'])

        # Post invalid score: 8.60
        req = rf.post(f'/scoring/rhythmic-pair-d/?perf_id={perf_rp.id}&seq=1', {
            'is_ajax': '1',
            'action': 'save_item',
            'item_seq': '1',
            'chest_a_exec': '8.60',
            'chest_b_exec': '8.50'
        }, HTTP_X_REQUESTED_WITH='XMLHttpRequest')
        req.user = judge
        resp = scoring_rhythmic_pair_d(req)
        assert resp.status_code == 400, f"Expected 400 rejection for 8.60, got {resp.status_code}"
        assert b"must be in exact increments of 0.25" in resp.content
        print("✓ Rhythmic Pair D correctly rejected invalid score 8.60 with HTTP 400.")

        # Post valid score: 8.75
        req_valid = rf.post(f'/scoring/rhythmic-pair-d/?perf_id={perf_rp.id}&seq=1', {
            'is_ajax': '1',
            'action': 'save_item',
            'item_seq': '1',
            'chest_a_exec': '8.75',
            'chest_b_exec': '8.50'
        }, HTTP_X_REQUESTED_WITH='XMLHttpRequest')
        req_valid.user = judge
        resp_valid = scoring_rhythmic_pair_d(req_valid)
        assert resp_valid.status_code == 200, f"Expected 200 for 8.75, got {resp_valid.status_code}"
        print("✓ Rhythmic Pair D successfully accepted valid score 8.75.")

if __name__ == '__main__':
    test_is_quarter_point()
    test_backend_rejections()
    print("\nALL QUARTER POINT RESTRICTION TESTS PASSED SUCCESSFULLY!")
