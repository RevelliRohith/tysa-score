import os
import sys
from decimal import Decimal

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

import django
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
os.environ["DJANGO_ALLOW_ASYNC_UNSAFE"] = "true"
django.setup()

from django.test import RequestFactory
from django.contrib.auth import get_user_model
from django.contrib.messages.storage.fallback import FallbackStorage
from competition.models import JudgePanel
from registrations.models import EventEntry, AsanaSequenceItem
from scoring.models import JudgeSubmission, Performance, AsanaScoreItem, EvaluatorIncident, IncidentType
from scoring.services import calculate_performance_score
from scoring.views import scoring_evaluator

User = get_user_model()

def run_test():
    print("=== TESTING ARTISTIC PAIR DUAL EVALUATOR WORKFLOW ===")

    # 1. Fetch an Artistic Pair panel & performance
    panel = JudgePanel.objects.filter(event_config__event_type='ARTISTIC_PAIR', is_active=True).first()
    assert panel is not None, "Artistic Pair panel must exist"
    assert panel.evaluator is not None, "Evaluator 1 must exist on panel"
    assert panel.evaluator_2 is not None, "Evaluator 2 must exist on panel"
    print(f"Panel ID: {panel.id}, Event: {panel.event_config.event_type}")
    print(f"  Evaluator 1: {panel.evaluator.username} ({panel.evaluator.full_name})")
    print(f"  Evaluator 2: {panel.evaluator_2.username} ({panel.evaluator_2.full_name})")

    perf = Performance.objects.filter(event_entry__event_config__event_type='ARTISTIC_PAIR').first()
    assert perf is not None, "Artistic Pair performance must exist"
    entry = perf.event_entry
    print(f"Performance ID: {perf.id}, Entry: {entry}, P1: {entry.registration.athlete.full_name}, P2: {entry.partner_athlete.full_name}")

    factory = RequestFactory()

    # 2. Test Evaluator 1 GET request
    req1 = factory.get(f'/scoring/evaluator/?perf_id={perf.id}&panel_id={panel.id}&review=1')
    req1.user = panel.evaluator
    resp1 = scoring_evaluator(req1, perf_id=perf.id)
    assert resp1.status_code == 200, f"Evaluator 1 GET failed with status {resp1.status_code}"
    content1 = resp1.content.decode('utf-8')
    assert "Evaluator 1" in content1, "Evaluator 1 title/badge must be present"
    assert "Player 1" in content1, "Player 1 target must be present"
    assert "Red" in content1, "Red Band indicator must be present"
    print("✓ Evaluator 1 GET panel rendered successfully with Player 1 (Red Band)")

    # 3. Test Evaluator 2 GET request
    req2 = factory.get(f'/scoring/evaluator/?perf_id={perf.id}&panel_id={panel.id}&review=1')
    req2.user = panel.evaluator_2
    resp2 = scoring_evaluator(req2, perf_id=perf.id)
    assert resp2.status_code == 200, f"Evaluator 2 GET failed with status {resp2.status_code}"
    content2 = resp2.content.decode('utf-8')
    assert "Evaluator 2" in content2, "Evaluator 2 title/badge must be present"
    assert "Player 2" in content2, "Player 2 target must be present"
    assert "Blue" in content2, "Blue Band indicator must be present"
    print("✓ Evaluator 2 GET panel rendered successfully with Player 2 (Blue Band)")

    # 4. Test Workspace Isolation: Cross-access rejection
    unassigned_judge = User.objects.filter(is_superuser=False, email__startswith='judge').exclude(id__in=[panel.evaluator_id, panel.evaluator_2_id]).first()
    if unassigned_judge:
        req_unassigned = factory.get(f'/scoring/evaluator/?perf_id={perf.id}&panel_id={panel.id}')
        req_unassigned.user = unassigned_judge
        resp_unassigned = scoring_evaluator(req_unassigned, perf_id=perf.id)
        assert resp_unassigned.status_code == 403, "Unassigned evaluator must receive 403 Access Denied"
        print("✓ Unassigned judge correctly blocked with 403 Access Denied")

    # 5. Test Evaluator 1 Independent POST (mark Seq 2 invalid for Player 1)
    post_data_e1 = {
        'action': 'save_draft',
        'seq_penalty': '2',
        'other_penalty': '0.00',
        'other_reason': '',
    }
    for s in range(1, 11):
        post_data_e1[f'valid_{s}'] = 'false' if s == 2 else 'true'
        post_data_e1[f'reason_{s}'] = 'P1 incomplete hold' if s == 2 else ''

    req_post_e1 = factory.post(f'/scoring/evaluator/?perf_id={perf.id}&panel_id={panel.id}&review=1', data=post_data_e1)
    req_post_e1.user = panel.evaluator
    setattr(req_post_e1, 'session', {})
    setattr(req_post_e1, '_messages', FallbackStorage(req_post_e1))
    resp_post_e1 = scoring_evaluator(req_post_e1, perf_id=perf.id)
    assert resp_post_e1.status_code in [200, 302], f"Evaluator 1 POST failed with status {resp_post_e1.status_code}"

    # Verify Evaluator 1 submission record
    sub1 = JudgeSubmission.objects.get(performance=perf, judge_role='EVALUATOR')
    item1_s2 = sub1.items.get(sequence_order=2)
    assert item1_s2.is_valid is False, "Seq 2 for Evaluator 1 must be marked invalid"
    assert item1_s2.invalid_reason == 'P1 incomplete hold'
    print("✓ Evaluator 1 successfully saved draft with Player 1 Seq 2 invalid")

    # 6. Test Evaluator 2 Independent POST (mark Seq 4 invalid for Player 2)
    post_data_e2 = {
        'action': 'save_draft',
        'seq_penalty': '0',
        'other_penalty': '1.00',
        'other_reason': 'P2 foot touch deduction',
    }
    for s in range(1, 11):
        post_data_e2[f'valid_{s}'] = 'false' if s == 4 else 'true'
        post_data_e2[f'reason_{s}'] = 'P2 posture break' if s == 4 else ''

    req_post_e2 = factory.post(f'/scoring/evaluator/?perf_id={perf.id}&panel_id={panel.id}&review=1', data=post_data_e2)
    req_post_e2.user = panel.evaluator_2
    setattr(req_post_e2, 'session', {})
    setattr(req_post_e2, '_messages', FallbackStorage(req_post_e2))
    resp_post_e2 = scoring_evaluator(req_post_e2, perf_id=perf.id)
    assert resp_post_e2.status_code in [200, 302], f"Evaluator 2 POST failed with status {resp_post_e2.status_code}"

    # Verify Evaluator 2 submission record
    sub2 = JudgeSubmission.objects.get(performance=perf, judge_role='EVALUATOR_2')
    item2_s4 = sub2.items.get(sequence_order=4)
    item2_s2 = sub2.items.get(sequence_order=2)
    assert item2_s4.is_valid is False, "Seq 4 for Evaluator 2 must be marked invalid"
    assert item2_s2.is_valid is True, "Seq 2 for Evaluator 2 must remain valid (not overwritten by Evaluator 1)"
    print("✓ Evaluator 2 successfully saved draft with Player 2 Seq 4 invalid and Seq 2 unaffected")

    # 7. Check calculate_performance_score combines both evaluators
    calc_res = calculate_performance_score(perf, persist=False)
    assert 'EVALUATOR' in [s['role_code'] for s in calc_res['seat_status']], "Evaluator 1 must be in seat status"
    assert 'EVALUATOR_2' in [s['role_code'] for s in calc_res['seat_status']], "Evaluator 2 must be in seat status"

    # Both Seq 2 (from E1) and Seq 4 (from E2) must be treated as invalid items
    assert 2 in calc_res['invalid_items'], "Seq 2 must be in invalid item sequences"
    assert 4 in calc_res['invalid_items'], "Seq 4 must be in invalid item sequences"
    print("✓ Scoring engine properly includes both Evaluator 1 (P1) and Evaluator 2 (P2) decisions")

    # 8. Check Incomplete Submissions
    # Mark E1 submitted but E2 not submitted
    sub1.is_submitted = True
    sub1.is_draft = False
    sub1.save()

    sub2.is_submitted = False
    sub2.is_draft = True
    sub2.save()

    calc_incomplete = calculate_performance_score(perf, persist=False)
    assert 'EVALUATOR_2' in calc_incomplete['missing_seats'], "EVALUATOR_2 must be in missing_seats when incomplete"
    assert calc_incomplete['can_release'] is False, "Performance release must be blocked when Evaluator 2 is pending"
    print("✓ Incomplete evaluation (E1 submitted, E2 draft) correctly blocks release and flags EVALUATOR_2 missing")

    # Mark both submitted
    sub2.is_submitted = True
    sub2.is_draft = False
    sub2.save()

    calc_complete = calculate_performance_score(perf, persist=False)
    assert 'EVALUATOR' not in calc_complete['missing_seats'], "EVALUATOR must not be missing when submitted"
    assert 'EVALUATOR_2' not in calc_complete['missing_seats'], "EVALUATOR_2 must not be missing when submitted"
    print("✓ Both evaluators submitted: both cleared from missing seats")

    # 9. Clean up test data adjustments
    item1_s2.is_valid = True
    item1_s2.invalid_reason = ''
    item1_s2.save()
    item2_s4.is_valid = True
    item2_s4.invalid_reason = ''
    item2_s4.save()
    EvaluatorIncident.objects.filter(performance=perf).delete()
    calculate_performance_score(perf, persist=True)
    print("✓ Restored performance cleanly")

    print("\nALL DUAL EVALUATOR TESTS PASSED SUCCESSFULLY!")

if __name__ == '__main__':
    run_test()
