import datetime
import json
import threading
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import Client, TestCase, TransactionTestCase
from django.urls import reverse

from accounts.models import RoleChoices, ScopedRole
from athletes.models import Athlete
from audit.models import AuditLog
from championships.models import AgeCategory, Championship, ChampionshipStatus, EventConfiguration, EventType
from competition.models import JudgePanel, MasterRoll, MasterRollEntry, StageBatch
from registrations.models import AsanaSequenceItem, ChampionshipRegistration, EventEntry, RegistrationStatus
from scoring.disqualification_service import (
    apply_disqualification,
    evaluate_automatic_time_disqualification,
    reinstate_disqualification,
)
from scoring.models import (
    AsanaScoreItem,
    DisqualificationRecord,
    DisqualificationSource,
    DisqualificationStatus,
    JudgeSubmission,
    Performance,
    PerformanceArtistryScore,
    PerformanceStatus,
)
from scoring.services import (
    calculate_event_division_standings,
    calculate_performance_score,
    calculate_round_progression,
    recalculate_performance_after_correction,
)
from corrections.services import finalize_performance_by_cd

User = get_user_model()


class DisqualificationFixtureMixin:
    @classmethod
    def _create_base_fixtures(cls):
        cls.admin = User.objects.create_superuser(email='admin@tysa.test', password='pw', full_name='System Admin')
        cls.cd = User.objects.create_user(email='cd@tysa.test', password='pw', full_name='Director Sharma')
        cls.chief = User.objects.create_user(email='chief@tysa.test', password='pw', full_name='Chief Judge Rao')
        cls.eval1 = User.objects.create_user(email='eval1@tysa.test', password='pw', full_name='Evaluator One')
        cls.eval2 = User.objects.create_user(email='eval2@tysa.test', password='pw', full_name='Evaluator Two')
        cls.other_eval = User.objects.create_user(email='othereval@tysa.test', password='pw', full_name='Other Panel Eval')
        cls.d1 = User.objects.create_user(email='d1@tysa.test', password='pw', full_name='D1 Judge')
        cls.d2 = User.objects.create_user(email='d2@tysa.test', password='pw', full_name='D2 Judge')
        cls.d3 = User.objects.create_user(email='d3@tysa.test', password='pw', full_name='D3 Judge')
        cls.d4 = User.objects.create_user(email='d4@tysa.test', password='pw', full_name='D4 Judge')
        cls.t1 = User.objects.create_user(email='t1@tysa.test', password='pw', full_name='Time Judge 1')
        cls.t2 = User.objects.create_user(email='t2@tysa.test', password='pw', full_name='Time Judge 2')
        cls.art1 = User.objects.create_user(email='art1@tysa.test', password='pw', full_name='Artistry Judge 1')
        cls.jury = User.objects.create_user(email='jury@tysa.test', password='pw', full_name='Jury Member')
        cls.district_user = User.objects.create_user(email='dist@tysa.test', password='pw', full_name='District Lead')

        today = datetime.date(2026, 5, 1)
        cls.champ = Championship.objects.create(
            name='Telangana State Yogasana Championship 2026',
            code='TSYC-DQ-2026',
            year=2026,
            start_date=today,
            end_date=today + datetime.timedelta(days=2),
            registration_start=today - datetime.timedelta(days=30),
            registration_end=today - datetime.timedelta(days=5),
            age_cutoff_date=datetime.date(2026, 1, 1),
            venue_name='Gachibowli Indoor Stadium',
            status=ChampionshipStatus.IN_PROGRESS,
            is_rules_preset_verified=True,
        )
        cls.age_cat = AgeCategory.objects.create(code='U18', name='Under 18', min_age=14, max_age=18)

        # Roles
        ScopedRole.objects.create(user=cls.cd, role=RoleChoices.CD, championship=cls.champ)
        ScopedRole.objects.create(user=cls.chief, role=RoleChoices.CHIEF_JUDGE, championship=cls.champ)
        ScopedRole.objects.create(user=cls.eval1, role=RoleChoices.EVALUATOR, championship=cls.champ)
        ScopedRole.objects.create(user=cls.eval2, role=RoleChoices.EVALUATOR, championship=cls.champ)
        ScopedRole.objects.create(user=cls.other_eval, role=RoleChoices.EVALUATOR, championship=cls.champ)
        for dj in (cls.d1, cls.d2, cls.d3, cls.d4):
            ScopedRole.objects.create(user=dj, role=RoleChoices.D_JUDGE, championship=cls.champ)
        for tj in (cls.t1, cls.t2):
            ScopedRole.objects.create(user=tj, role=RoleChoices.TIME_JUDGE, championship=cls.champ)
        ScopedRole.objects.create(user=cls.art1, role=RoleChoices.ARTISTRY_JUDGE, championship=cls.champ)
        ScopedRole.objects.create(user=cls.jury, role=RoleChoices.JURY, championship=cls.champ)
        ScopedRole.objects.create(user=cls.district_user, role=RoleChoices.DISTRICT_USER, championship=cls.champ, district='Hyderabad')

        # Event configs
        cls.ev_trad = EventConfiguration.objects.create(championship=cls.champ, event_type=EventType.TRADITIONAL, total_asanas=7)
        cls.ev_as = EventConfiguration.objects.create(championship=cls.champ, event_type=EventType.ARTISTIC_SINGLE, total_asanas=10)
        cls.ev_ap = EventConfiguration.objects.create(championship=cls.champ, event_type=EventType.ARTISTIC_PAIR, total_asanas=10)
        cls.ev_rp = EventConfiguration.objects.create(championship=cls.champ, event_type=EventType.RHYTHMIC_PAIR, total_asanas=10)

        # Panels
        cls.panel_as = JudgePanel.objects.create(
            championship=cls.champ, event_config=cls.ev_as, age_category=cls.age_cat, gender='F',
            round_type='FINAL', stage_name='Arena A',
            chief_judge=cls.chief, evaluator=cls.eval1, d1_judge=cls.d1, d2_judge=cls.d2,
            d3_judge=cls.d3, d4_judge=cls.d4, time_judge=cls.t1, time_judge_2=cls.t2,
            artistry_judge=cls.art1, jury_member=cls.jury, is_active=True,
        )
        cls.panel_ap = JudgePanel.objects.create(
            championship=cls.champ, event_config=cls.ev_ap, age_category=cls.age_cat, gender='F',
            round_type='FINAL', stage_name='Arena B',
            chief_judge=cls.chief, evaluator=cls.eval1, evaluator_2=cls.eval2,
            d1_judge=cls.d1, d2_judge=cls.d2, d3_judge=cls.d3, d4_judge=cls.d4,
            time_judge=cls.t1, artistry_judge=cls.art1, is_active=True,
        )
        cls.panel_rp = JudgePanel.objects.create(
            championship=cls.champ, event_config=cls.ev_rp, age_category=cls.age_cat, gender='F',
            round_type='FINAL', stage_name='Arena C',
            chief_judge=cls.chief, evaluator=cls.eval1,
            d1_judge=cls.d1, d2_judge=cls.d2, d3_judge=cls.d3, d4_judge=cls.d4,
            time_judge=cls.t1, artistry_judge=cls.art1, is_active=True,
        )
        cls.panel_trad = JudgePanel.objects.create(
            championship=cls.champ, event_config=cls.ev_trad, age_category=cls.age_cat, gender='F',
            round_type='PRELIMINARY', stage_name='Arena T',
            chief_judge=cls.chief, evaluator=cls.eval1,
            d1_judge=cls.d1, d2_judge=cls.d2, d3_judge=cls.d3, d4_judge=cls.d4,
            time_judge=cls.t1, is_active=True,
        )
        cls.panel_other = JudgePanel.objects.create(
            championship=cls.champ, event_config=cls.ev_as, age_category=cls.age_cat, gender='M',
            round_type='FINAL', stage_name='Arena Boys',
            chief_judge=cls.chief, evaluator=cls.other_eval,
            d1_judge=cls.d1, time_judge=cls.t1, is_active=True,
        )

        # Athletes & Entries
        cls.ath1 = cls._make_athlete('Ananya', 'Verma', '101', 'F', 'Hyderabad')
        cls.ath2 = cls._make_athlete('Kavya', 'Reddy', '102', 'F', 'Hyderabad')
        cls.ath3 = cls._make_athlete('Meera', 'Nair', '103', 'F', 'Warangal')
        cls.ath4 = cls._make_athlete('Sneha', 'Rao', '104', 'F', 'Warangal')

        cls.entry_as1 = cls._make_entry(cls.ath1, cls.ev_as, chest='101', round_type='FINAL')
        cls.entry_as2 = cls._make_entry(cls.ath2, cls.ev_as, chest='102', round_type='FINAL')
        cls.entry_trad1 = cls._make_entry(cls.ath1, cls.ev_trad, chest='101', round_type='PRELIMINARY')
        cls.entry_trad2 = cls._make_entry(cls.ath2, cls.ev_trad, chest='102', round_type='PRELIMINARY')
        cls.entry_ap1 = cls._make_entry(cls.ath1, cls.ev_ap, chest='201', partner=cls.ath2, is_pair=True, round_type='FINAL')
        cls.entry_ap2 = cls._make_entry(cls.ath3, cls.ev_ap, chest='202', partner=cls.ath4, is_pair=True, round_type='FINAL')
        cls.entry_rp1 = cls._make_entry(cls.ath1, cls.ev_rp, chest='301', partner=cls.ath2, is_pair=True, round_type='FINAL')

        cls.batch_as = StageBatch.objects.create(panel=cls.panel_as, batch_number=1, status='ACTIVE')
        cls.batch_as.entries.add(cls.entry_as1, cls.entry_as2)
        cls.batch_trad = StageBatch.objects.create(panel=cls.panel_trad, batch_number=1, status='ACTIVE')
        cls.batch_trad.entries.add(cls.entry_trad1, cls.entry_trad2)
        cls.batch_ap = StageBatch.objects.create(panel=cls.panel_ap, batch_number=1, status='ACTIVE')
        cls.batch_ap.entries.add(cls.entry_ap1, cls.entry_ap2)
        cls.batch_rp = StageBatch.objects.create(panel=cls.panel_rp, batch_number=1, status='ACTIVE')
        cls.batch_rp.entries.add(cls.entry_rp1)

        cls.perf_as1 = Performance.objects.create(event_entry=cls.entry_as1, batch=cls.batch_as, round_type='FINAL', status=PerformanceStatus.IN_PROGRESS)
        cls.perf_as2 = Performance.objects.create(event_entry=cls.entry_as2, batch=cls.batch_as, round_type='FINAL', status=PerformanceStatus.IN_PROGRESS)
        cls.perf_trad1 = Performance.objects.create(event_entry=cls.entry_trad1, batch=cls.batch_trad, round_type='PRELIMINARY', status=PerformanceStatus.IN_PROGRESS)
        cls.perf_trad2 = Performance.objects.create(event_entry=cls.entry_trad2, batch=cls.batch_trad, round_type='PRELIMINARY', status=PerformanceStatus.IN_PROGRESS)
        cls.perf_ap1 = Performance.objects.create(event_entry=cls.entry_ap1, batch=cls.batch_ap, round_type='FINAL', status=PerformanceStatus.IN_PROGRESS)
        cls.perf_ap2 = Performance.objects.create(event_entry=cls.entry_ap2, batch=cls.batch_ap, round_type='FINAL', status=PerformanceStatus.IN_PROGRESS)
        cls.perf_rp1 = Performance.objects.create(event_entry=cls.entry_rp1, batch=cls.batch_rp, round_type='FINAL', status=PerformanceStatus.IN_PROGRESS)

        # Seed MasterRoll + MasterRollEntry for AS1
        cls.mr_as = MasterRoll.objects.create(
            championship=cls.champ, event_config=cls.ev_as, age_category=cls.age_cat, gender='F',
            round_type='FINAL', panel=cls.panel_as, status='PUBLISHED',
        )
        MasterRollEntry.objects.create(master_roll=cls.mr_as, event_entry=cls.entry_as1, performance_order=1, attendance_status='PRESENT')

    @classmethod
    def _make_athlete(cls, first, last, pid_suffix, gender, district):
        ath = Athlete(
            public_athlete_id=f'TYSA-TST-{pid_suffix}',
            first_name=first,
            last_name=last,
            dob=datetime.date(2010, 5, 10),
            gender=gender,
            guardian_name='Guardian',
            district=district,
            mobile='9999999999',
        )
        ath.set_private_key('TYSA-TEST-KEY1-0001')
        ath.save()
        return ath

    @classmethod
    def _make_entry(cls, athlete, event_config, chest, partner=None, is_pair=False, round_type='FINAL'):
        reg, _ = ChampionshipRegistration.objects.get_or_create(
            athlete=athlete,
            championship=cls.champ,
            defaults={
                'registration_number': f'REG-{athlete.public_athlete_id}',
                'status': RegistrationStatus.VENUE_CLEARED,
                'venue_cleared': True,
            }
        )
        entry = EventEntry.objects.create(
            registration=reg,
            event_config=event_config,
            age_category=cls.age_cat,
            gender=athlete.gender,
            partner_athlete=partner,
            is_pair=is_pair,
            chest_number=chest,
        )
        total = event_config.total_asanas
        for seq in range(1, total + 1):
            AsanaSequenceItem.objects.create(
                event_entry=entry,
                round_type=round_type,
                sequence_order=seq,
                declared_code=f'CODE-{seq:02d}',
                declared_name=f'Hidden Name {seq}',
                declared_bv=Decimal('1.00'),
                is_compulsory=(seq <= 4),
            )
        return entry

    def _seed_full_valid_scores(self, perf, score_val=Decimal('8.00')):
        """Populate submitted D1-D4, Artistry, Time (175s, TA 10*0.5), Evaluator so calculation is ready."""
        for idx, judge in enumerate((self.d1, self.d2, self.d3, self.d4), start=1):
            sub = JudgeSubmission.objects.create(
                performance=perf, judge=judge, judge_role=f'D{idx}_JUDGE', version=1,
                is_submitted=True, is_locked=True, is_draft=False,
                raw_total=score_val * Decimal('10'), effective_total=score_val * Decimal('10'),
            )
            for s in range(1, perf.event_entry.event_config.total_asanas + 1):
                AsanaScoreItem.objects.create(
                    submission=sub, sequence_order=s,
                    posture_score=Decimal('6.00'), stability_score=Decimal('2.00'),
                    execution_score=score_val, base_value=Decimal('1.00'),
                    raw_item_score=score_val, effective_item_score=score_val,
                    is_submitted=True, is_locked=True, is_draft=False,
                )
        t_sub = JudgeSubmission.objects.create(
            performance=perf, judge=self.t1, judge_role='TIME_JUDGE', version=1,
            raw_total=Decimal('175.00'),
            is_submitted=True, is_locked=True, is_draft=False,
        )
        for s in range(1, 11):
            AsanaScoreItem.objects.create(
                submission=t_sub, sequence_order=s, hold_duration_seconds=Decimal('5.00'),
                timing_contribution=Decimal('0.50'), is_submitted=True, is_locked=True, is_draft=False,
            )
        art_sub = JudgeSubmission.objects.create(
            performance=perf, judge=self.art1, judge_role='ARTISTRY_JUDGE', version=1,
            raw_total=Decimal('16.00'), effective_total=Decimal('16.00'),
            is_submitted=True, is_locked=True, is_draft=False,
        )
        PerformanceArtistryScore.objects.create(
            submission=art_sub,
            costume=Decimal('1.00'),
            theme_music=Decimal('1.00'),
            character_expression=Decimal('3.00'),
            rhythm_artistic_steps=Decimal('7.00'),
            use_of_floor=Decimal('4.00'),
            total_artistry=Decimal('16.00'),
        )
        ev_sub = JudgeSubmission.objects.create(
            performance=perf, judge=self.eval1, judge_role='EVALUATOR', version=1,
            is_submitted=True, is_locked=True, is_draft=False,
        )
        for s in range(1, perf.event_entry.event_config.total_asanas + 1):
            AsanaScoreItem.objects.create(
                submission=ev_sub, sequence_order=s, is_valid=True,
                is_submitted=True, is_locked=True, is_draft=False,
            )


class DisqualificationSystemTests(DisqualificationFixtureMixin, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls._create_base_fixtures()

    def setUp(self):
        self.client = Client()
        for obj in (
            self.panel_as, self.perf_as1, self.perf_as2,
            self.perf_trad1, self.perf_trad2, self.perf_ap1, self.perf_ap2, self.perf_rp1,
        ):
            obj.refresh_from_db()

    def _api_dq(self, user, perf_id, reason, source='EVALUATOR'):
        self.client.force_login(user)
        return self.client.post(
            reverse('api_disqualify_performance'),
            data=json.dumps({'performance_id': perf_id, 'reason': reason, 'source': source}),
            content_type='application/json',
        )

    def _api_reinstate(self, user, perf_id, reason):
        self.client.force_login(user)
        return self.client.post(
            reverse('api_reinstate_performance'),
            data=json.dumps({'performance_id': perf_id, 'reason': reason}),
            content_type='application/json',
        )

    # 1. Evaluator can disqualify an athlete
    def test_01_evaluator_disqualify_via_api(self):
        resp = self._api_dq(self.eval1, self.perf_as1.id, 'Improper attire violation', source='EVALUATOR')
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data['status'], 'success')
        self.assertEqual(data['performance_status'], PerformanceStatus.DISQUALIFIED)

        self.perf_as1.refresh_from_db()
        self.assertEqual(self.perf_as1.status, PerformanceStatus.DISQUALIFIED)
        rec = DisqualificationRecord.objects.get(performance=self.perf_as1, is_active=True)
        self.assertEqual(rec.source, DisqualificationSource.EVALUATOR)
        self.assertEqual(rec.disqualified_by, self.eval1)
        self.assertEqual(rec.actor_name_snapshot, 'Evaluator One')
        self.assertEqual(rec.reason, 'Improper attire violation')

    # 2. Chief Judge can disqualify an athlete
    def test_02_chief_judge_disqualify_via_api(self):
        resp = self._api_dq(self.chief, self.perf_as1.id, 'Unsportsmanlike conduct', source='CHIEF_JUDGE')
        self.assertEqual(resp.status_code, 200)
        self.perf_as1.refresh_from_db()
        self.assertEqual(self.perf_as1.status, PerformanceStatus.DISQUALIFIED)
        rec = DisqualificationRecord.objects.get(performance=self.perf_as1, is_active=True)
        self.assertEqual(rec.source, DisqualificationSource.CHIEF_JUDGE)
        self.assertEqual(rec.disqualified_by, self.chief)
        self.assertEqual(rec.actor_role_snapshot, RoleChoices.CHIEF_JUDGE)

    # 3. Disqualification without reason fails validation
    def test_03_disqualification_empty_or_whitespace_reason_rejected(self):
        for bad_reason in ('', '   ', '\n\t  '):
            resp = self._api_dq(self.eval1, self.perf_as1.id, bad_reason, source='EVALUATOR')
            self.assertEqual(resp.status_code, 400)
            self.assertEqual(DisqualificationRecord.objects.filter(performance=self.perf_as1).count(), 0)
            self.perf_as1.refresh_from_db()
            self.assertNotEqual(self.perf_as1.status, PerformanceStatus.DISQUALIFIED)

    # 4. Unauthorized user cannot disqualify
    def test_04_unauthorized_roles_and_cross_panel_blocked(self):
        # Anonymous blocked
        anon_resp = Client().post(
            reverse('api_disqualify_performance'),
            data=json.dumps({'performance_id': self.perf_as1.id, 'reason': 'Test'}),
            content_type='application/json',
        )
        self.assertIn(anon_resp.status_code, (302, 401, 403))

        # D Judge, District User, and Evaluator assigned to another panel blocked with 403
        for user in (self.d1, self.district_user, self.other_eval):
            resp = self._api_dq(user, self.perf_as1.id, 'Unauthorized attempt', source='EVALUATOR')
            self.assertEqual(resp.status_code, 403, f"Expected 403 for {user.email}")

        # Evaluator cannot spoof CHIEF_JUDGE source
        spoof_resp = self._api_dq(self.eval1, self.perf_as1.id, 'Spoof source', source='CHIEF_JUDGE')
        self.assertEqual(spoof_resp.status_code, 403)
        self.assertEqual(DisqualificationRecord.objects.filter(performance=self.perf_as1).count(), 0)

    # 5. Duplicate disqualification is prevented safely
    def test_05_duplicate_active_disqualification_prevented(self):
        r1 = self._api_dq(self.eval1, self.perf_as1.id, 'First violation', source='EVALUATOR')
        self.assertEqual(r1.status_code, 200)
        r2 = self._api_dq(self.chief, self.perf_as1.id, 'Second attempt', source='CHIEF_JUDGE')
        self.assertEqual(r2.status_code, 409)
        self.assertEqual(r2.json()['status'], 'already_disqualified')
        self.assertEqual(DisqualificationRecord.objects.filter(performance=self.perf_as1, is_active=True).count(), 1)

    # 6. Disqualified entry cannot receive further scoring or normal submissions
    def test_06_disqualified_blocks_all_normal_scoring_endpoints(self):
        self._seed_full_valid_scores(self.perf_as1)
        apply_disqualification(self.perf_as1, 'Sequence violation', DisqualificationSource.EVALUATOR, self.eval1)

        # D-Judge scoring blocked (even on an unlocked sheet)
        JudgeSubmission.objects.filter(performance=self.perf_as1, judge_role='D1_JUDGE').update(is_locked=False)
        self.client.force_login(self.d1)
        d_resp = self.client.post(
            f"{reverse('scoring_artistic_single_d')}?perf_id={self.perf_as1.id}&panel_id={self.panel_as.id}",
            data={'action': 'submit_sheet', 'posture_1': '5.00', 'stability_1': '1.00'},
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(d_resp.status_code, 403)
        self.assertTrue(d_resp.json().get('is_disqualified'))

        # Time Judge AJAX blocked
        self.client.force_login(self.t1)
        t_resp = self.client.post(
            f"{reverse('scoring_music_time')}?perf_id={self.perf_as1.id}&panel_id={self.panel_as.id}",
            data={'action': 'submit_sheet', 'routine_duration': '175'},
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(t_resp.status_code, 403)

        # Artistry Judge blocked
        self.client.force_login(self.art1)
        a_resp = self.client.post(
            f"{reverse('scoring_artistry')}?perf_id={self.perf_as1.id}&panel_id={self.panel_as.id}",
            data={'action': 'submit_sheet', 'sync_score': '4.00'},
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(a_resp.status_code, 403)

        # Evaluator normal save/submit blocked
        self.client.force_login(self.eval1)
        ev_resp = self.client.post(
            f"{reverse('scoring_evaluator')}?perf_id={self.perf_as1.id}&panel_id={self.panel_as.id}",
            data={'action': 'submit_sheet', 'valid_1': 'true'},
        )
        self.assertEqual(ev_resp.status_code, 302)

    # 7. Disqualified entry shows DISQUALIFIED across panels & status endpoint
    def test_07_consistent_disqualified_visibility_across_panels(self):
        apply_disqualification(self.perf_as1, 'Prohibited prop used', DisqualificationSource.CHIEF_JUDGE, self.chief)
        self.client.force_login(self.eval1)
        status_resp = self.client.get(reverse('api_disqualification_status', args=[self.perf_as1.id]))
        self.assertEqual(status_resp.status_code, 200)
        sjson = status_resp.json()
        self.assertTrue(sjson['is_disqualified'])
        self.assertEqual(sjson['active_disqualification']['reason'], 'Prohibited prop used')
        self.assertEqual(sjson['active_disqualification']['source_display'], 'Chief Judge')

        # Check rendered screens show DISQUALIFIED & reason
        for user, url in (
            (self.eval1, f"{reverse('scoring_evaluator')}?perf_id={self.perf_as1.id}&panel_id={self.panel_as.id}"),
            (self.chief, f"{reverse('scoring_chief_judge')}?perf_id={self.perf_as1.id}&panel_id={self.panel_as.id}"),
            (self.t1, f"{reverse('scoring_music_time')}?perf_id={self.perf_as1.id}&panel_id={self.panel_as.id}"),
            (self.cd, f"{reverse('cd_corrections')}?perf_id={self.perf_as1.id}"),
            (self.jury, reverse('jury_view')),
            (self.cd, reverse('cd_dashboard')),
        ):
            self.client.force_login(user)
            resp = self.client.get(url)
            self.assertEqual(resp.status_code, 200, f"GET {url} failed")
            html = resp.content.decode('utf-8')
            self.assertIn('DISQUALIFIED', html, f"DISQUALIFIED missing on {url}")
            self.assertIn('Prohibited prop used', html, f"DQ reason missing on {url}")

    # 8. Chief Judge cannot release provisional score on disqualified entry
    def test_08_chief_judge_provisional_release_and_cd_finalise_blocked(self):
        self._seed_full_valid_scores(self.perf_as1)
        apply_disqualification(self.perf_as1, 'Late disqualification', DisqualificationSource.CHIEF_JUDGE, self.chief)

        self.client.force_login(self.chief)
        resp = self.client.post(
            f"{reverse('scoring_chief_judge')}?perf_id={self.perf_as1.id}&panel_id={self.panel_as.id}",
            data={'action': 'provisional_release', 'performance_id': self.perf_as1.id},
        )
        self.perf_as1.refresh_from_db()
        self.assertEqual(self.perf_as1.status, PerformanceStatus.DISQUALIFIED)

        with self.assertRaises(ValidationError) as ctx:
            finalize_performance_by_cd(self.cd, self.perf_as1.id, self.champ)
        self.assertIn('DISQUALIFIED', str(ctx.exception))

    # 9, 10, 11. Time Judge automatic disqualification thresholds + T1/T2 + duplicate safety
    def test_09_time_judge_180_to_195_thresholds_and_dual_t1_t2(self):
        # Configure panel with only T1 for clean boundary checks
        self.panel_as.time_judge_2 = None
        self.panel_as.save()

        def submit_t1(perf, duration):
            self.client.force_login(self.t1)
            data = {'action': 'submit_sheet', 'judge_role': 'TIME_JUDGE', 'routine_duration': str(duration)}
            for s in range(1, 11):
                data[f'hold_{s}'] = '5'
            return self.client.post(
                f"{reverse('scoring_music_time')}?perf_id={perf.id}&panel_id={self.panel_as.id}",
                data=data,
                HTTP_X_REQUESTED_WITH='XMLHttpRequest',
            )

        # 180s -> normal
        r180 = submit_t1(self.perf_as2, 180)
        self.assertEqual(r180.status_code, 200)
        self.assertFalse(r180.json()['auto_disqualified'])
        self.perf_as2.refresh_from_db()
        self.assertNotEqual(self.perf_as2.status, PerformanceStatus.DISQUALIFIED)

        # Reset submission lock for boundary checks 181, 189, 190
        for dur in (181, 189, 190):
            JudgeSubmission.objects.filter(performance=self.perf_as2, judge_role='TIME_JUDGE').update(is_locked=False, is_submitted=False)
            r = submit_t1(self.perf_as2, dur)
            self.assertEqual(r.status_code, 200)
            self.assertFalse(r.json()['auto_disqualified'], f"{dur}s should NOT auto-DQ")
            self.perf_as2.refresh_from_db()
            self.assertNotEqual(self.perf_as2.status, PerformanceStatus.DISQUALIFIED)

        # Check 190s overtime deduction is 5.00 without DQ
        calc_190 = calculate_performance_score(self.perf_as2)
        self.assertEqual(calc_190['overtime_deduction'], Decimal('5.00'))

        # 191s -> automatic DQ!
        JudgeSubmission.objects.filter(performance=self.perf_as2, judge_role='TIME_JUDGE').update(is_locked=False, is_submitted=False)
        r191 = submit_t1(self.perf_as2, 191)
        self.assertEqual(r191.status_code, 200)
        self.assertTrue(r191.json()['auto_disqualified'])
        self.perf_as2.refresh_from_db()
        self.assertEqual(self.perf_as2.status, PerformanceStatus.DISQUALIFIED)
        dq = DisqualificationRecord.objects.get(performance=self.perf_as2, is_active=True)
        self.assertEqual(dq.source, DisqualificationSource.AUTOMATIC_TIME_JUDGE)
        self.assertEqual(dq.reason, 'Exceeded permitted performance time')

    def test_10_dual_t1_t2_reconciliation_and_pair_events(self):
        # Panel AS has BOTH t1 & t2 configured
        self.client.force_login(self.t1)
        d_t1 = {'action': 'submit_sheet', 'judge_role': 'TIME_JUDGE', 'routine_duration': '195'}
        for s in range(1, 11):
            d_t1[f'hold_{s}'] = '5'
        r1 = self.client.post(
            f"{reverse('scoring_music_time')}?perf_id={self.perf_as1.id}&panel_id={self.panel_as.id}",
            data=d_t1, HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(r1.status_code, 200)
        self.assertFalse(r1.json()['auto_disqualified'], "Must wait for T2 when two Time Judges are configured")
        self.perf_as1.refresh_from_db()
        self.assertNotEqual(self.perf_as1.status, PerformanceStatus.DISQUALIFIED)

        # Now T2 submits 195s -> triggers Automatic Time Judge DQ!
        self.client.force_login(self.t2)
        d_t2 = {'action': 'submit_sheet', 'judge_role': 'TIME_JUDGE_2', 'routine_duration': '195'}
        for s in range(1, 11):
            d_t2[f'hold_{s}'] = '5'
        r2 = self.client.post(
            f"{reverse('scoring_music_time')}?perf_id={self.perf_as1.id}&panel_id={self.panel_as.id}&judge_role=TIME_JUDGE_2",
            data=d_t2, HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(r2.status_code, 200)
        self.assertTrue(r2.json()['auto_disqualified'])
        self.perf_as1.refresh_from_db()
        self.assertEqual(self.perf_as1.status, PerformanceStatus.DISQUALIFIED)

        # Idempotency check calling evaluate_automatic_time_disqualification again
        res_dup = evaluate_automatic_time_disqualification(self.perf_as1, triggered_by_user=self.t2)
        self.assertFalse(res_dup['triggered'])
        self.assertEqual(DisqualificationRecord.objects.filter(performance=self.perf_as1, is_active=True).count(), 1)

        # Artistic Pair and Rhythmic Pair 195s trigger Automatic DQ cleanly
        for pair_perf, panel_obj in ((self.perf_ap1, self.panel_ap), (self.perf_rp1, self.panel_rp)):
            self.client.force_login(self.t1)
            dp = {'action': 'submit_sheet', 'judge_role': 'TIME_JUDGE', 'routine_duration': '196'}
            for s in range(1, 11):
                dp[f'hold_{s}'] = '5'
            rp_resp = self.client.post(
                f"{reverse('scoring_music_time')}?perf_id={pair_perf.id}&panel_id={panel_obj.id}",
                data=dp, HTTP_X_REQUESTED_WITH='XMLHttpRequest',
            )
            self.assertTrue(rp_resp.json()['auto_disqualified'])
            pair_perf.refresh_from_db()
            self.assertEqual(pair_perf.status, PerformanceStatus.DISQUALIFIED)

    def test_11_traditional_not_auto_dq_on_time_and_reinstated_not_overwritten(self):
        # Traditional does NOT auto-DQ even with duration > 190
        JudgeSubmission.objects.create(
            performance=self.perf_trad1, judge=self.t1, judge_role='TIME_JUDGE', version=1,
            raw_total=Decimal('210.00'), is_submitted=True,
        )
        res_trad = evaluate_automatic_time_disqualification(self.perf_trad1, triggered_by_user=self.t1)
        self.assertFalse(res_trad['triggered'])
        self.perf_trad1.refresh_from_db()
        self.assertNotEqual(self.perf_trad1.status, PerformanceStatus.DISQUALIFIED)

        # Reinstated performance not automatically overwritten without new time submission
        JudgeSubmission.objects.create(
            performance=self.perf_as1, judge=self.t1, judge_role='TIME_JUDGE', version=1,
            raw_total=Decimal('195.00'), is_submitted=True,
        )
        JudgeSubmission.objects.create(
            performance=self.perf_as1, judge=self.t2, judge_role='TIME_JUDGE_2', version=1,
            raw_total=Decimal('195.00'), is_submitted=True,
        )
        first_auto = evaluate_automatic_time_disqualification(self.perf_as1, triggered_by_user=self.t2)
        self.assertTrue(first_auto['triggered'])
        reinstate_disqualification(self.perf_as1, 'Stopwatch calibration verified', self.cd)
        res_guard = evaluate_automatic_time_disqualification(self.perf_as1, triggered_by_user=self.t1)
        self.assertFalse(res_guard['triggered'])
        self.assertTrue(res_guard.get('previously_reinstated'))

    # 12. CoP Evaluator rule trigger on Artistic Single
    def test_12_cop_evaluator_sequence_dq_triggers_central_service(self):
        self.client.force_login(self.eval1)
        post = {'action': 'submit_sheet', 'seq_penalty': 'DQ', 'other_penalty': '0'}
        for s in range(1, 11):
            post[f'valid_{s}'] = 'true'
            post[f'reason_{s}'] = ''
        resp = self.client.post(
            f"{reverse('scoring_evaluator')}?perf_id={self.perf_as1.id}&panel_id={self.panel_as.id}",
            data=post,
        )
        self.assertEqual(resp.status_code, 302)
        self.perf_as1.refresh_from_db()
        self.assertEqual(self.perf_as1.status, PerformanceStatus.DISQUALIFIED)
        rec = DisqualificationRecord.objects.get(performance=self.perf_as1, is_active=True)
        self.assertEqual(rec.source, DisqualificationSource.EVALUATOR)

    # 13, 14, 15, 16, 17. Reinstatement RBAC, audit preservation, UI & scoring restoration without fabricating scores
    def test_13_reinstatement_permissions_audit_and_no_score_fabrication(self):
        # Give partial D1 score (leave D2-D4 unentered!)
        sub_d1 = JudgeSubmission.objects.create(
            performance=self.perf_as1, judge=self.d1, judge_role='D1_JUDGE', version=1,
            is_submitted=True, is_locked=True, raw_total=Decimal('75.000'), effective_total=Decimal('75.000'),
        )
        AsanaScoreItem.objects.create(
            submission=sub_d1, sequence_order=1, posture_score=Decimal('5.50'),
            stability_score=Decimal('2.00'), execution_score=Decimal('7.50'),
            raw_item_score=Decimal('7.500'), effective_item_score=Decimal('7.500'),
        )

        self._api_dq(self.eval1, self.perf_as1.id, 'Incorrect dress code', source='EVALUATOR')

        # Evaluator & Chief Judge & District User must receive 403 on reinstate
        for denied_user in (self.eval1, self.chief, self.district_user):
            resp_denied = self._api_reinstate(denied_user, self.perf_as1.id, 'Trying unauthorized reinstate')
            self.assertEqual(resp_denied.status_code, 403, f"Expected 403 for {denied_user.email}")

        # Empty reason rejected with 400 even for CD
        bad_reinstate = self._api_reinstate(self.cd, self.perf_as1.id, '   ')
        self.assertEqual(bad_reinstate.status_code, 400)

        # CD succeeds with valid reason
        ok_reinstate = self._api_reinstate(self.cd, self.perf_as1.id, 'CD approved attire exemption per Jury ruling')
        self.assertEqual(ok_reinstate.status_code, 200)
        rdata = ok_reinstate.json()
        self.assertEqual(rdata['status'], 'success')

        self.perf_as1.refresh_from_db()
        self.assertNotEqual(self.perf_as1.status, PerformanceStatus.DISQUALIFIED)
        self.assertTrue(self.perf_as1.is_reinstated)
        self.assertIsNone(self.perf_as1.active_disqualification)

        # Original DQ record permanently preserved as REINSTATED
        rec = DisqualificationRecord.objects.get(performance=self.perf_as1)
        self.assertEqual(rec.status, DisqualificationStatus.REINSTATED)
        self.assertFalse(rec.is_active)
        self.assertEqual(rec.reason, 'Incorrect dress code')
        self.assertEqual(rec.reinstatement_reason, 'CD approved attire exemption per Jury ruling')
        self.assertEqual(rec.reinstated_by, self.cd)

        # AuditLog preserves both DQ and reinstatement
        self.assertTrue(AuditLog.objects.filter(action='PERFORMANCE_DISQUALIFIED', resource_id=str(self.perf_as1.id)).exists())
        self.assertTrue(AuditLog.objects.filter(action='PERFORMANCE_REINSTATED', resource_id=str(self.perf_as1.id)).exists())

        # Scores: D1 item remains intact; D2-D4 were NOT fabricated!
        self.assertEqual(JudgeSubmission.objects.get(performance=self.perf_as1, judge_role='D1_JUDGE').items.get(sequence_order=1).posture_score, Decimal('5.50'))
        self.assertFalse(JudgeSubmission.objects.filter(performance=self.perf_as1, judge_role='D2_JUDGE').exists())

        # REINSTATED visible across Chief Judge, Evaluator, CD Corrections
        for u, url in (
            (self.chief, f"{reverse('scoring_chief_judge')}?perf_id={self.perf_as1.id}&panel_id={self.panel_as.id}"),
            (self.eval1, f"{reverse('scoring_evaluator')}?perf_id={self.perf_as1.id}&panel_id={self.panel_as.id}"),
            (self.cd, f"{reverse('cd_corrections')}?perf_id={self.perf_as1.id}"),
        ):
            self.client.force_login(u)
            html = self.client.get(url).content.decode('utf-8')
            self.assertIn('REINSTATED', html)
            self.assertIn('Incorrect dress code', html)

    # 18, 19. Pair isolation & scoring/standings/progression/certificates exclusion
    def test_14_pair_isolation_and_standings_progression_certificates_exclusion(self):
        self._seed_full_valid_scores(self.perf_ap1, score_val=Decimal('9.50'))
        self._seed_full_valid_scores(self.perf_ap2, score_val=Decimal('8.00'))

        # Disqualify Pair 1 only
        self._api_dq(self.eval1, self.perf_ap1.id, 'Partner withdrew during routine', source='EVALUATOR')

        # Pair 1 score records preserved, but final_total = 0 and disqualified flag set
        calc1 = calculate_performance_score(self.perf_ap1)
        self.assertTrue(calc1['is_disqualified'])
        self.assertEqual(calc1['final_total'], Decimal('0.000'))
        self.assertFalse(calc1['can_release'])
        self.assertGreater(JudgeSubmission.objects.filter(performance=self.perf_ap1).count(), 0)

        # Pair 2 completely unaffected
        self.perf_ap2.refresh_from_db()
        self.assertNotEqual(self.perf_ap2.status, PerformanceStatus.DISQUALIFIED)
        calc2 = calculate_performance_score(self.perf_ap2)
        self.assertFalse(calc2['is_disqualified'])
        self.assertGreater(calc2['final_total'], Decimal('0.000'))

        # Finalize Pair 2, check standings & progression exclude Pair 1
        self.perf_ap2.status = PerformanceStatus.PROVISIONAL_RELEASED
        self.perf_ap2.provisional_score = calc2['final_total']
        self.perf_ap2.save()
        standings = calculate_event_division_standings(self.champ, self.ev_ap, self.age_cat, 'F', 'FINAL')
        ranked_chests = [x['event_entry'].chest_number for x in standings if not x.get('is_dq')]
        dq_chests = [x['event_entry'].chest_number for x in standings if x.get('is_dq')]
        self.assertIn('202', ranked_chests)
        self.assertNotIn('201', ranked_chests)
        self.assertIn('201', dq_chests)

        prog = calculate_round_progression(self.champ, self.ev_ap, self.age_cat, 'F', from_round='FINAL')
        self.assertEqual([x['event_entry'].chest_number for x in prog['qualifiers']], ['202'])
        self.assertNotIn('201', [x['event_entry'].chest_number for x in prog['qualifiers']])
        self.assertNotIn('201', [x['event_entry'].chest_number for x in prog['eliminated']])

        # Correction recalculation preserves DQ lock (0.000 final score, rank=None)
        recalculate_performance_after_correction(self.perf_ap1)
        self.perf_ap1.refresh_from_db()
        self.assertEqual(self.perf_ap1.status, PerformanceStatus.DISQUALIFIED)
        self.assertEqual(self.perf_ap1.final_score, Decimal('0.000'))
        self.assertIsNone(self.perf_ap1.rank)

    # 20, 21. Frontend UI Modal & Button presence checks (Traditional batch + Single + Chief Judge + CD)
    def test_15_ui_buttons_and_modals_rendered_correctly(self):
        # Evaluator Non-Traditional screen has DISQUALIFY button & modal fields
        self.client.force_login(self.eval1)
        ev_html = self.client.get(f"{reverse('scoring_evaluator')}?perf_id={self.perf_as1.id}&panel_id={self.panel_as.id}").content.decode('utf-8')
        self.assertIn('evaluatorDisqualifyBtn', ev_html)
        self.assertIn('Confirm Athlete Disqualification', ev_html)
        self.assertIn('dqModalAthleteName', ev_html)
        self.assertIn('dqModalChestNumber', ev_html)
        self.assertIn('dqModalEvent', ev_html)
        self.assertIn('dqModalAgeCategory', ev_html)
        self.assertIn('dqModalRound', ev_html)
        self.assertIn('dqModalReason', ev_html)

        # Traditional Evaluator batch screen shows DISQUALIFY per competitor without breaking unaffected athlete
        trad_html = self.client.get(f"{reverse('scoring_evaluator')}?panel_id={self.panel_trad.id}").content.decode('utf-8')
        self.assertIn(f'evaluator-trad-{self.perf_trad1.id}', trad_html)
        self.assertIn(f'evaluator-trad-{self.perf_trad2.id}', trad_html)

        # Chief Judge shows DISQUALIFY when active; DOES NOT show REINSTATE button
        self.client.force_login(self.chief)
        cj_active_html = self.client.get(f"{reverse('scoring_chief_judge')}?perf_id={self.perf_as1.id}&panel_id={self.panel_as.id}").content.decode('utf-8')
        self.assertIn('chiefDisqualifyBtn', cj_active_html)
        self.assertNotIn('chiefReinstateBtn', cj_active_html)

        # Once disqualified: Chief Judge hides REINSTATE (since Chief doesn't have reinstate authority), CD sees REINSTATE!
        apply_disqualification(self.perf_as1, 'Test UI flow', DisqualificationSource.CHIEF_JUDGE, self.chief)
        cj_dq_html = self.client.get(f"{reverse('scoring_chief_judge')}?perf_id={self.perf_as1.id}&panel_id={self.panel_as.id}").content.decode('utf-8')
        self.assertNotIn('chiefReinstateBtn', cj_dq_html)
        self.assertIn('Release Blocked (DISQUALIFIED)', cj_dq_html)

        self.client.force_login(self.cd)
        cd_dq_html = self.client.get(f"{reverse('cd_corrections')}?perf_id={self.perf_as1.id}").content.decode('utf-8')
        self.assertIn('cdReinstateBtn', cd_dq_html)
        self.assertIn('REMOVE DISQUALIFICATION / REINSTATE ATHLETE', cd_dq_html)

    # 23. Multiple Evaluator penalties (COP multi-select + multiple custom penalties + live/saved total)
    def test_17_evaluator_multiple_penalties_selection_and_total(self):
        self.client.force_login(self.eval1)
        post_data = {
            'action': 'save_draft',
            'has_multi_cop_ui': '1',
            'seq_penalty': '2',
            'seq_change_asana_items': ['#2 (CODE-02)'],
            'seq_change_positions': ['4'],
            'cop_selected_EXTRA_ASANA': '1',
            'cop_count_EXTRA_ASANA': '1',
            'cop_selected_MISSING_SUBCATEGORY': '1',
            'cop_count_MISSING_SUBCATEGORY': '2',
            'other_penalty': '1.50',
            'other_reason': 'Jewelry infraction',
            'extra_other_penalty': ['2.00', '0.50'],
            'extra_other_reason': ['Dress code', 'Delayed entry'],
        }
        for s in range(1, 11):
            post_data[f'valid_{s}'] = 'true'
            post_data[f'reason_{s}'] = ''

        resp = self.client.post(
            f"{reverse('scoring_evaluator')}?perf_id={self.perf_as1.id}&panel_id={self.panel_as.id}",
            data=post_data,
        )
        self.assertEqual(resp.status_code, 302)

        calc = calculate_performance_score(self.perf_as1, persist=False)
        # 2 (Seq) + 5 (Extra Asana) + 10 (2 Missing Subcat) + 1.50 + 2.00 + 0.50 = 21.000
        self.assertEqual(calc['evaluator_penalties'], Decimal('21.000'))

        html = self.client.get(f"{reverse('scoring_evaluator')}?perf_id={self.perf_as1.id}&panel_id={self.panel_as.id}").content.decode('utf-8')
        self.assertIn('Total Penalty: -21.00', html)
        self.assertIn('#2 (CODE-02) @ Pos 4', html)
        self.assertIn('Jewelry infraction', html)
        self.assertIn('Dress code', html)
        self.assertIn('Delayed entry', html)

        # Uncheck Extra Asana & remove extra custom rows -> updates cleanly to 2 + 10 + 1.50 = 13.500
        post_data2 = {
            'action': 'save_draft',
            'has_multi_cop_ui': '1',
            'seq_penalty': '2',
            'cop_selected_MISSING_SUBCATEGORY': '1',
            'cop_count_MISSING_SUBCATEGORY': '2',
            'other_penalty': '1.50',
            'other_reason': 'Jewelry infraction',
        }
        for s in range(1, 11):
            post_data2[f'valid_{s}'] = 'true'
            post_data2[f'reason_{s}'] = ''
        self.client.post(
            f"{reverse('scoring_evaluator')}?perf_id={self.perf_as1.id}&panel_id={self.panel_as.id}",
            data=post_data2,
        )
        calc2 = calculate_performance_score(self.perf_as1, persist=False)
        self.assertEqual(calc2['evaluator_penalties'], Decimal('13.500'))

        # Traditional batch multi-penalty per competitor
        trad_post = {
            'action': 'save_draft',
            f'valid_{self.entry_trad1.id}': 'true',
            f'seq_penalty_{self.entry_trad1.id}': '4',
            f'seq_change_asana_items_{self.entry_trad1.id}': ['#2 (CODE-02)', '#5 (CODE-05)'],
            f'seq_change_positions_{self.entry_trad1.id}': ['5', '2'],
            f'other_penalty_{self.entry_trad1.id}': '1.25',
            f'other_reason_{self.entry_trad1.id}': 'Dress pin',
            f'extra_other_penalty_{self.entry_trad1.id}': ['0.75'],
            f'extra_other_reason_{self.entry_trad1.id}': ['Balance step'],
            f'valid_{self.entry_trad2.id}': 'true',
            f'seq_penalty_{self.entry_trad2.id}': '0',
            f'other_penalty_{self.entry_trad2.id}': '0.00',
        }
        t_resp = self.client.post(f"{reverse('scoring_evaluator')}?panel_id={self.panel_trad.id}", data=trad_post)
        self.assertEqual(t_resp.status_code, 302)
        t_calc1 = calculate_performance_score(self.perf_trad1, persist=False)
        t_calc2 = calculate_performance_score(self.perf_trad2, persist=False)
        self.assertEqual(t_calc1['evaluator_penalties'], Decimal('6.000'))
        self.assertEqual(t_calc2['evaluator_penalties'], Decimal('0.000'))
        trad_html = self.client.get(f"{reverse('scoring_evaluator')}?panel_id={self.panel_trad.id}").content.decode('utf-8')
        self.assertIn('#2 (CODE-02)', trad_html)
        self.assertIn('#5 (CODE-05)', trad_html)


class DisqualificationConcurrencyTests(DisqualificationFixtureMixin, TransactionTestCase):
    def setUp(self):
        self._create_base_fixtures()

    # 22. Concurrency protection prevents duplicate active DQ records
    def test_16_concurrent_disqualifications_allow_only_single_active_record(self):
        from django.db import connections

        results = []
        lock = threading.Lock()
        barrier = threading.Barrier(2)

        def worker(user, source):
            try:
                connections.close_all()
                barrier.wait()
                perf = Performance.objects.get(id=self.perf_as1.id)
                res = apply_disqualification(perf, f'Concurrent DQ from {source}', source, user)
                with lock:
                    results.append(res['status'])
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(worker, self.eval1, DisqualificationSource.EVALUATOR)
            f2 = pool.submit(worker, self.chief, DisqualificationSource.CHIEF_JUDGE)
            f1.result()
            f2.result()

        self.assertEqual(sorted(results), ['already_disqualified', 'success'])
        self.assertEqual(DisqualificationRecord.objects.filter(performance=self.perf_as1, is_active=True).count(), 1)
