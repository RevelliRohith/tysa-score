import os
import sys

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

import django
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
os.environ["DJANGO_ALLOW_ASYNC_UNSAFE"] = "true"
django.setup()

from django.test import RequestFactory
from django.contrib.auth import get_user_model
from competition.models import JudgePanel
from registrations.models import EventEntry
from scoring.models import Performance, JudgeSubmission
from scoring.views import scoring_rhythmic_pair_d

User = get_user_model()

def test_rhythmic_pair_ui():
    print("=== TESTING RHYTHMIC PAIR UI RENDERING ===")

    panel = JudgePanel.objects.filter(event_config__event_type='RHYTHMIC_PAIR', is_active=True).first()
    assert panel is not None, "Rhythmic Pair panel must exist"
    judge = panel.d1_judge
    assert judge is not None, "D1 judge must exist on panel"

    perf = Performance.objects.filter(event_entry__event_config__event_type='RHYTHMIC_PAIR').first()
    assert perf is not None, "Rhythmic Pair performance must exist"

    factory = RequestFactory()
    req = factory.get(f'/scoring/rhythmic-pair-d/?perf_id={perf.id}&panel_id={panel.id}&review=1')
    req.user = judge

    resp = scoring_rhythmic_pair_d(req)
    assert resp.status_code == 200, f"Expected 200, got {resp.status_code}"

    content = resp.content.decode('utf-8')

    # 1. Check removed sections:
    assert "Evaluator Status" not in content, "'Evaluator Status' card must be completely removed"
    assert "Pair Performance" not in content, "'Pair Performance' card must be completely removed"
    assert "cardPerfStatusTitle" not in content, "cardPerfStatusTitle element must be removed"
    print("✓ 'Performed Asana (Evaluator Status)' and 'Pair Performance' cards are completely removed")

    # 2. Check enlarged image container & Declared Asana focus
    assert 'id="poseImgContainer"' in content, "poseImgContainer must exist"
    assert 'id="poseMainImage"' in content or 'id="poseEmoji"' in content, "pose image/emoji element must exist"
    assert 'w-full md:w-80 h-72 sm:h-80' in content or 'object-contain' in content, "Large container and object-contain styling must exist"
    assert 'cardDeclaredCode' in content, "cardDeclaredCode must exist"
    assert 'cardDeclaredName' in content, "cardDeclaredName must exist"
    assert 'Shared Base Value (BV)' in content, "Shared Base Value (BV) must be clearly visible"
    print("✓ Declared Asana section is prominent with enlarged image and clear details")

    # 3. Check Player 1 and Player 2 execution scores remain intact
    assert 'inputP1Exec' in content, "Player 1 execution input must exist"
    assert 'inputP2Exec' in content, "Player 2 execution input must exist"
    assert 'Player 1' in content, "Player 1 label must exist"
    assert 'Player 2' in content, "Player 2 label must exist"
    assert 'Shared BV Formula' in content or 'shared BV' in content, "Shared BV formula must exist"
    print("✓ Player 1 and Player 2 execution score sections and Shared BV calculation remain fully intact")

    # 4. Check 10-asana navigation
    for seq in range(1, 11):
        assert f'pill-btn-{seq}' in content, f"Navigation pill for asana {seq} must exist"
    print("✓ All 10 asana navigation pills are present and functional")

    print("\nALL RHYTHMIC PAIR UI CHECKS PASSED!")

if __name__ == '__main__':
    test_rhythmic_pair_ui()
