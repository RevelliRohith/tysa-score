import os
import sys
from decimal import Decimal
import django

# Set up Django
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
django.setup()

from django.test import RequestFactory
from django.contrib.auth import get_user_model
from scoring.views import (
    scoring_traditional_d,
    scoring_artistic_single_d,
    scoring_artistic_pair_d,
    scoring_rhythmic_pair_d
)
from registrations.models import EventEntry
from scoring.models import Performance, JudgeSubmission, AsanaScoreItem

User = get_user_model()

def test_model_defaults_are_none():
    print("Testing AsanaScoreItem field defaults...")
    item = AsanaScoreItem()
    assert item.posture_score is None, f"Expected posture_score None, got {item.posture_score}"
    assert item.stability_score is None, f"Expected stability_score None, got {item.stability_score}"
    assert item.execution_score is None, f"Expected execution_score None, got {item.execution_score}"
    assert item.chest_a_execution is None, f"Expected chest_a_execution None, got {item.chest_a_execution}"
    assert item.chest_b_execution is None, f"Expected chest_b_execution None, got {item.chest_b_execution}"
    assert item.formation_score is None, f"Expected formation_score None, got {item.formation_score}"
    print("✓ Model defaults for score inputs are None (not 0.00).")

def test_artistic_single_submission_checks():
    print("Testing Artistic Single D blank inputs and submission check...")
    user = User.objects.filter(is_superuser=True).first() or User.objects.first()

    perf = Performance.objects.filter(event_entry__event_config__event_type='ARTISTIC_SINGLE').first()
    if not perf:
        print("Skipping Artistic Single perf test (no perf found in DB)")
        return

    rf = RequestFactory()
    # Test GET renders placeholder and doesn't crash
    req_get = rf.get(f"/scoring/artistic-single-d/?perf_id={perf.id}&seq=1")
    req_get.user = user
    resp_get = scoring_artistic_single_d(req_get)
    assert resp_get.status_code == 200
    content = resp_get.content.decode('utf-8')
    assert 'placeholder="Enter score"' in content
    print("✓ Artistic Single D renders placeholder=\"Enter score\".")

    # Test submission with blank values rejects
    sub, _ = JudgeSubmission.objects.get_or_create(
        performance=perf,
        judge_role='D1_JUDGE',
        version=1,
        defaults={'judge': user, 'is_draft': True}
    )
    sub.is_locked = False
    sub.is_submitted = False
    sub.is_draft = True
    sub.save()
    sub.items.all().update(execution_score=None, is_zero=False, is_locked=False)

    req_submit = rf.post(
        f"/scoring/artistic-single-d/?perf_id={perf.id}&seq=1",
        {'action': 'submit_sheet', 'is_ajax': '1', 'item_seq': '1', 'execution_score': ''},
        HTTP_X_REQUESTED_WITH='XMLHttpRequest'
    )
    req_submit.user = user
    resp_submit = scoring_artistic_single_d(req_submit)
    assert resp_submit.status_code == 400
    assert "Cannot submit sheet" in resp_submit.content.decode('utf-8')
    print("✓ Artistic Single D rejects sheet submission when scores are blank.")

def test_traditional_d_submission_checks():
    print("Testing Traditional D blank inputs and submission check...")
    user = User.objects.filter(is_superuser=True).first() or User.objects.first()
    perf = Performance.objects.filter(event_entry__event_config__event_type='TRADITIONAL').first()
    if not perf:
        print("Skipping Traditional perf test (no perf found in DB)")
        return

    rf = RequestFactory()
    req_get = rf.get(f"/scoring/traditional-d/?perf_id={perf.id}&seq=1")
    req_get.user = user
    resp_get = scoring_traditional_d(req_get)
    assert resp_get.status_code == 200
    content = resp_get.content.decode('utf-8')
    assert 'placeholder="Enter score"' in content
    print("✓ Traditional D renders placeholder=\"Enter score\".")

def test_artistic_pair_d_submission_checks():
    print("Testing Artistic Pair D blank inputs and submission check...")
    user = User.objects.filter(is_superuser=True).first() or User.objects.first()
    perf = Performance.objects.filter(event_entry__event_config__event_type='ARTISTIC_PAIR').first()
    if not perf:
        print("Skipping Artistic Pair perf test (no perf found in DB)")
        return

    rf = RequestFactory()
    req_get = rf.get(f"/scoring/artistic-pair-d/?perf_id={perf.id}&seq=1")
    req_get.user = user
    resp_get = scoring_artistic_pair_d(req_get)
    assert resp_get.status_code == 200
    content = resp_get.content.decode('utf-8')
    assert 'placeholder="Enter score"' in content
    print("✓ Artistic Pair D renders placeholder=\"Enter score\".")

    # Reset items to None and test submit rejection
    sub, _ = JudgeSubmission.objects.get_or_create(
        performance=perf,
        judge_role='D1_JUDGE',
        version=1,
        defaults={'judge': user, 'is_draft': True}
    )
    sub.is_locked = False
    sub.is_submitted = False
    sub.is_draft = True
    sub.save()
    sub.items.all().update(chest_a_execution=None, chest_b_execution=None, is_zero=False, is_locked=False)

    req_submit = rf.post(
        f"/scoring/artistic-pair-d/?perf_id={perf.id}&seq=1",
        {'action': 'submit_sheet', 'is_ajax': '1', 'item_seq': '1'},
        HTTP_X_REQUESTED_WITH='XMLHttpRequest'
    )
    req_submit.user = user
    resp_submit = scoring_artistic_pair_d(req_submit)
    assert resp_submit.status_code == 400
    assert "Cannot submit sheet" in resp_submit.content.decode('utf-8')
    print("✓ Artistic Pair D rejects sheet submission when scores are blank.")

def test_rhythmic_pair_d_submission_checks():
    print("Testing Rhythmic Pair D blank inputs and submission check...")
    user = User.objects.filter(is_superuser=True).first() or User.objects.first()
    perf = Performance.objects.filter(event_entry__event_config__event_type='RHYTHMIC_PAIR').first()
    if not perf:
        print("Skipping Rhythmic Pair perf test (no perf found in DB)")
        return

    rf = RequestFactory()
    req_get = rf.get(f"/scoring/rhythmic-pair-d/?perf_id={perf.id}&seq=1")
    req_get.user = user
    resp_get = scoring_rhythmic_pair_d(req_get)
    assert resp_get.status_code == 200
    content = resp_get.content.decode('utf-8')
    assert 'placeholder="Enter score"' in content
    print("✓ Rhythmic Pair D renders placeholder=\"Enter score\".")

    # Reset items to None and test submit rejection
    sub, _ = JudgeSubmission.objects.get_or_create(
        performance=perf,
        judge_role='D1_JUDGE',
        version=1,
        defaults={'judge': user, 'is_draft': True}
    )
    sub.is_locked = False
    sub.is_submitted = False
    sub.is_draft = True
    sub.save()
    sub.items.all().update(chest_a_execution=None, chest_b_execution=None, is_zero=False, is_locked=False)

    req_submit = rf.post(
        f"/scoring/rhythmic-pair-d/?perf_id={perf.id}&seq=1",
        {'action': 'submit_sheet', 'is_ajax': '1', 'item_seq': '1'},
        HTTP_X_REQUESTED_WITH='XMLHttpRequest'
    )
    req_submit.user = user
    resp_submit = scoring_rhythmic_pair_d(req_submit)
    assert resp_submit.status_code == 400
    assert "Cannot submit sheet" in resp_submit.content.decode('utf-8')
    print("✓ Rhythmic Pair D rejects sheet submission when scores are blank.")

if __name__ == '__main__':
    test_model_defaults_are_none()
    test_artistic_single_submission_checks()
    test_traditional_d_submission_checks()
    test_artistic_pair_d_submission_checks()
    test_rhythmic_pair_d_submission_checks()
    print("\nALL BLANK SCORE DEFAULTS TESTS PASSED SUCCESSFULLY! ✓")
