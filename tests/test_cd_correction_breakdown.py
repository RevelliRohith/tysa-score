import datetime
from decimal import Decimal
from django.test import TestCase, Client

from accounts.models import User, RoleChoices, ScopedRole
from athletes.models import Athlete
from championships.models import (
    Championship,
    ChampionshipStatus,
    EventConfiguration,
    EventType,
    AgeCategory,
)
from competition.models import JudgePanel, MasterRoll, MasterRollEntry, StageBatch
from corrections.models import CDCorrectionGrant
from corrections.services import (
    finalize_performance_by_cd,
    grant_correction_access,
    resubmit_judge_correction,
)
from judges.models import ApprovalStatus, UniversalJudge
from registrations.models import (
    AsanaSequenceItem,
    ChampionshipRegistration,
    EventEntry,
    RegistrationStatus,
)
from scoring.models import (
    AsanaScoreItem,
    EvaluatorIncident,
    IncidentType,
    JudgeSubmission,
    Performance,
    PerformanceArtistryScore,
    PerformanceStatus,
)
from scoring.services import calculate_performance_score


class CDCondensedBreakdownTestCase(TestCase):
    """Comprehensive verification of CD Score Correction Complete Scoring, Time & Evaluator Breakdown."""

    def setUp(self):
        self.client = Client()
        self.champ = Championship.objects.create(
            name="Telangana State Yogasana Championship 2026",
            code="TS-CD-26",
            state="Telangana",
            year=2026,
            start_date=datetime.date(2026, 11, 15),
            end_date=datetime.date(2026, 11, 17),
            registration_start=datetime.date(2026, 10, 1),
            registration_end=datetime.date(2026, 11, 10),
            age_cutoff_date=datetime.date(2026, 12, 31),
            status=ChampionshipStatus.IN_PROGRESS,
        )
        self.cat = AgeCategory.objects.create(
            code="U18", name="Under 18", min_age=14, max_age=18, display_order=1
        )

        # CD user scoped to championship
        self.cd_user = User.objects.create_user(
            email="cd_breakdown@tysa.org",
            password="pwd",
            full_name="Competition Director Kumar",
            is_staff=True,
        )
        ScopedRole.objects.create(user=self.cd_user, role=RoleChoices.CD, championship=self.champ)

        # Officials
        self.d_judges = []
        for idx in range(1, 6):
            u = User.objects.create_user(
                email=f"d{idx}_bd@tysa.org",
                password="pwd",
                full_name=f"Judge D{idx} Rao",
                is_staff=True,
            )
            ScopedRole.objects.create(user=u, role=RoleChoices.D_JUDGE, championship=self.champ)
            UniversalJudge.objects.create(user=u, district="Hyderabad", approval_status=ApprovalStatus.APPROVED)
            self.d_judges.append(u)

        self.t1 = User.objects.create_user(email="t1_bd@tysa.org", password="pwd", full_name="Time Judge One", is_staff=True)
        self.t2 = User.objects.create_user(email="t2_bd@tysa.org", password="pwd", full_name="Time Judge Two", is_staff=True)
        self.a1 = User.objects.create_user(email="a1_bd@tysa.org", password="pwd", full_name="Artistry Judge One", is_staff=True)
        self.a2 = User.objects.create_user(email="a2_bd@tysa.org", password="pwd", full_name="Artistry Judge Two", is_staff=True)
        self.e1 = User.objects.create_user(email="e1_bd@tysa.org", password="pwd", full_name="Evaluator One", is_staff=True)
        self.e2 = User.objects.create_user(email="e2_bd@tysa.org", password="pwd", full_name="Evaluator Two", is_staff=True)
        self.chief = User.objects.create_user(email="cj_bd@tysa.org", password="pwd", full_name="Chief Judge Sharma", is_staff=True)

        for u, r in [
            (self.t1, RoleChoices.TIME_JUDGE),
            (self.t2, RoleChoices.TIME_JUDGE),
            (self.a1, RoleChoices.ARTISTRY_JUDGE),
            (self.a2, RoleChoices.ARTISTRY_JUDGE),
            (self.e1, RoleChoices.EVALUATOR),
            (self.e2, RoleChoices.EVALUATOR),
            (self.chief, RoleChoices.CHIEF_JUDGE),
        ]:
            ScopedRole.objects.create(user=u, role=r, championship=self.champ)
            UniversalJudge.objects.create(user=u, district="Hyderabad", approval_status=ApprovalStatus.APPROVED)

        self.client.force_login(self.cd_user)

    def _create_athlete_entry(self, idx, chest, ev_cfg, is_pair=False, total_asanas=7):
        ath1 = Athlete.objects.create(
            first_name=f"Athlete{idx}",
            last_name="Sharma",
            dob=datetime.date(2010, 5, 1),
            gender="F",
            district="Hyderabad",
        )
        ath2 = None
        if is_pair:
            ath2 = Athlete.objects.create(
                first_name=f"Partner{idx}",
                last_name="Verma",
                dob=datetime.date(2010, 6, 2),
                gender="F",
                district="Hyderabad",
            )
        reg = ChampionshipRegistration.objects.create(
            athlete=ath1,
            championship=self.champ,
            registration_number=f"REG-{chest}",
            status=RegistrationStatus.VENUE_CLEARED,
        )
        entry = EventEntry.objects.create(
            registration=reg,
            event_config=ev_cfg,
            age_category=self.cat,
            gender="F",
            partner_athlete=ath2,
            chest_number=chest,
            is_pair=is_pair,
        )
        for s in range(1, total_asanas + 1):
            is_comp = ev_cfg.event_type == EventType.TRADITIONAL and s <= 5
            AsanaSequenceItem.objects.create(
                event_entry=entry,
                round_type="PRELIMINARY",
                sequence_order=s,
                declared_code=f"AS-{ev_cfg.event_type[:2]}-{s:02d}",
                declared_name=f"Asana Pose {s}",
                is_compulsory=is_comp,
                declared_bv=Decimal("0.80") if s <= 5 else Decimal("0.90"),
            )
        return entry

    def test_traditional_5_judge_time_tbox_penalty_and_breakdown(self):
        ev_cfg = EventConfiguration.objects.create(
            championship=self.champ,
            event_type=EventType.TRADITIONAL,
            total_asanas=7,
            max_batch_size=5,
            is_enabled=True,
        )
        panel = JudgePanel.objects.create(
            championship=self.champ,
            event_config=ev_cfg,
            age_category=self.cat,
            gender="F",
            round_type="PRELIMINARY",
            stage_name="Stage Trad",
            d_judges_count=5,
            d1_judge=self.d_judges[0],
            d2_judge=self.d_judges[1],
            d3_judge=self.d_judges[2],
            d4_judge=self.d_judges[3],
            d5_judge=self.d_judges[4],
            time_judge=self.t1,
            evaluator=self.e1,
            chief_judge=self.chief,
            is_active=True,
        )
        entry = self._create_athlete_entry(1, "101", ev_cfg, is_pair=False, total_asanas=7)
        batch = StageBatch.objects.create(panel=panel, batch_number=1, status="SUBMITTED")
        batch.entries.add(entry)
        perf = Performance.objects.create(
            event_entry=entry,
            batch=batch,
            round_type="PRELIMINARY",
            status=PerformanceStatus.SUBMITTED,
        )

        # D1..D5 posture + stability + timing scores on 7 asanas (different values to ensure middle-3 trimming)
        d_postures = [Decimal("4.00"), Decimal("4.50"), Decimal("4.70"), Decimal("4.90"), Decimal("5.50")]
        for d_idx, p_val in enumerate(d_postures):
            role = f"D{d_idx + 1}_JUDGE"
            sub = JudgeSubmission.objects.create(
                performance=perf,
                judge=self.d_judges[d_idx],
                judge_role=role,
                is_draft=False,
                is_submitted=True,
                is_locked=True,
                raw_total=Decimal("0.000"),
                effective_total=Decimal("0.000"),
            )
            running = Decimal("0.000")
            for seq in range(1, 8):
                stab = Decimal("2.00")
                t_c = Decimal("1.00") if seq < 7 else Decimal("0.00")
                score_val = (p_val + stab + t_c).quantize(Decimal("0.001"))
                running += score_val
                AsanaScoreItem.objects.create(
                    submission=sub,
                    sequence_order=seq,
                    posture_score=p_val,
                    stability_score=stab,
                    timing_contribution=t_c,
                    execution_score=(p_val + stab),
                    base_value=Decimal("1.00"),
                    raw_item_score=score_val,
                    effective_item_score=score_val,
                    is_valid=True,
                )
            sub.raw_total = running
            sub.effective_total = running
            sub.save()

        # Time Judge: compulsory 60s target hold, optional 30s; seq 7 = 15s (<75% of 30s -> 0 contrib) + T-box penalty
        t_sub = JudgeSubmission.objects.create(
            performance=perf,
            judge=self.t1,
            judge_role="TIME_JUDGE",
            is_draft=False,
            is_submitted=True,
            is_locked=True,
            raw_total=Decimal("6.000"),
            effective_total=Decimal("5.500"),
            calculation_metadata={
                "target_hold": 60,
                "penalties": [
                    {"reason": "Dress code belt adjustment", "penalty_amount": "0.500", "asana": "Asana #2"}
                ],
            },
        )
        for seq in range(1, 8):
            hold = Decimal("60.00") if seq <= 5 else (Decimal("30.00") if seq == 6 else Decimal("15.00"))
            AsanaScoreItem.objects.create(
                submission=t_sub,
                sequence_order=seq,
                hold_duration_seconds=hold,
                raw_item_score=Decimal("1.000") if seq < 7 else Decimal("0.000"),
                effective_item_score=Decimal("1.000") if seq < 7 else Decimal("0.000"),
                timing_contribution=Decimal("1.000") if seq < 7 else Decimal("0.000"),
                is_valid=True,
            )

        # Evaluator submission + approved EvaluatorIncident on Asana #3 + invalidate Asana #6
        ev_sub = JudgeSubmission.objects.create(
            performance=perf,
            judge=self.e1,
            judge_role="EVALUATOR",
            is_draft=False,
            is_submitted=True,
            is_locked=True,
            raw_total=Decimal("0.000"),
            effective_total=Decimal("0.000"),
        )
        for seq in range(1, 8):
            AsanaScoreItem.objects.create(
                submission=ev_sub,
                sequence_order=seq,
                is_valid=(seq != 6),
                invalid_reason="Incorrect posture extension" if seq == 6 else "",
            )
        EvaluatorIncident.objects.create(
            performance=perf,
            reporting_evaluator=self.e1,
            evaluator_seat="E1",
            incident_type=IncidentType.SEQUENCE_CHANGE,
            affected_item_numbers="3",
            declared_position=3,
            declared_code="AS-TR-03",
            penalty_marks=Decimal("2.000"),
            chief_decision="APPROVED",
            evidence_notes="Sequence swapped at Pose 3",
        )

        calc = calculate_performance_score(perf, persist=True)
        perf.refresh_from_db()

        resp = self.client.get("/cd/corrections/?chest=101")
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode("utf-8")

        # Dynamic 5 D judges + Time + Evaluator + Chief
        for d_idx in range(1, 6):
            self.assertIn(f"Judge D{d_idx} Rao", html)
        self.assertIn("Asana Pose 1", html)
        self.assertIn("Asana Pose 7", html)
        # Traditional Time Evaluation & No Music 180s overtime formula card leaked
        self.assertIn("Target hold achieved", html)
        self.assertIn("Below 75% cutoff", html)
        self.assertIn("60s", html)
        self.assertNotIn("Routine Duration Window", html)
        # T-box penalty & Evaluator Incident & Invalid Asana shown
        self.assertIn("Dress code belt adjustment", html)
        self.assertIn("Sequence swapped at Pose 3", html)
        self.assertIn("Incorrect posture extension", html)
        # Aggregated final score matches scoring engine
        self.assertIn(f"{calc['final_total']:.3f}", html)

    def test_artistic_single_music_overtime_artistry_and_matrix(self):
        ev_cfg = EventConfiguration.objects.create(
            championship=self.champ,
            event_type=EventType.ARTISTIC_SINGLE,
            total_asanas=10,
            max_batch_size=5,
            is_enabled=True,
        )
        panel = JudgePanel.objects.create(
            championship=self.champ,
            event_config=ev_cfg,
            age_category=self.cat,
            gender="F",
            round_type="PRELIMINARY",
            stage_name="Stage Art Single",
            d_judges_count=4,
            d1_judge=self.d_judges[0],
            d2_judge=self.d_judges[1],
            d3_judge=self.d_judges[2],
            d4_judge=self.d_judges[3],
            time_judge=self.t1,
            time_judge_2=self.t2,
            artistry_judge=self.a1,
            artistry_judge_2=self.a2,
            evaluator=self.e1,
            chief_judge=self.chief,
            is_active=True,
        )
        entry = self._create_athlete_entry(2, "201", ev_cfg, is_pair=False, total_asanas=10)
        batch = StageBatch.objects.create(panel=panel, batch_number=1, status="SUBMITTED")
        batch.entries.add(entry)
        perf = Performance.objects.create(
            event_entry=entry,
            batch=batch,
            round_type="PRELIMINARY",
            status=PerformanceStatus.PROVISIONAL_RELEASED,
        )

        # D1..D4 (4 judges)
        d_execs = [Decimal("8.00"), Decimal("8.50"), Decimal("8.60"), Decimal("9.10")]
        for d_idx, raw_exec in enumerate(d_execs):
            sub = JudgeSubmission.objects.create(
                performance=perf,
                judge=self.d_judges[d_idx],
                judge_role=f"D{d_idx + 1}_JUDGE",
                is_submitted=True,
                is_locked=True,
            )
            running = Decimal("0.000")
            for seq in range(1, 11):
                bv = Decimal("0.80")
                sc = (raw_exec * bv).quantize(Decimal("0.001"))
                running += sc
                AsanaScoreItem.objects.create(
                    submission=sub,
                    sequence_order=seq,
                    execution_score=raw_exec,
                    base_value=bv,
                    raw_item_score=sc,
                    effective_item_score=sc,
                    is_valid=True,
                )
            sub.raw_total = running
            sub.effective_total = running
            sub.save()

        # T1 & T2: TW = 184s (overtime 4s => 4 * 0.50 = 2.000 deduction), TA = 10/10 holds >= 5s
        for tj, role in [(self.t1, "TIME_JUDGE"), (self.t2, "TIME_JUDGE_2")]:
            tsub = JudgeSubmission.objects.create(
                performance=perf,
                judge=tj,
                judge_role=role,
                is_submitted=True,
                is_locked=True,
                raw_total=Decimal("184.000"),
                effective_total=Decimal("5.000"),
            )
            for seq in range(1, 11):
                AsanaScoreItem.objects.create(
                    submission=tsub,
                    sequence_order=seq,
                    hold_duration_seconds=Decimal("5.20"),
                    raw_item_score=Decimal("0.250"),
                    effective_item_score=Decimal("0.250"),
                    is_valid=True,
                )

        # A1 & A2 Artistry submissions
        for aj, role in [(self.a1, "ARTISTRY_JUDGE"), (self.a2, "ARTISTRY_JUDGE_2")]:
            asub = JudgeSubmission.objects.create(
                performance=perf,
                judge=aj,
                judge_role=role,
                is_submitted=True,
                is_locked=True,
                raw_total=Decimal("8.500"),
                effective_total=Decimal("8.000"),
            )
            PerformanceArtistryScore.objects.create(
                submission=asub,
                costume=Decimal("2.00"),
                theme_music=Decimal("2.00"),
                character_expression=Decimal("1.50"),
                rhythm_artistic_steps=Decimal("1.50"),
                use_of_floor=Decimal("1.50"),
                artistry_deductions=Decimal("0.50"),
                deductions=Decimal("0.50"),
                total_artistry=Decimal("8.000"),
            )

        ev_sub = JudgeSubmission.objects.create(
            performance=perf,
            judge=self.e1,
            judge_role="EVALUATOR",
            is_submitted=True,
            is_locked=True,
        )
        for seq in range(1, 11):
            AsanaScoreItem.objects.create(submission=ev_sub, sequence_order=seq, is_valid=True)

        EvaluatorIncident.objects.create(
            performance=perf,
            reporting_evaluator=self.e1,
            evaluator_seat="E1",
            incident_type=IncidentType.OTHER_RULE,
            affected_item_numbers="4",
            declared_position=4,
            penalty_marks=Decimal("0.500"),
            chief_decision="APPROVED",
            evidence_notes="Hand touched mat on transition 4",
        )

        calc = calculate_performance_score(perf, persist=True)
        resp = self.client.get("/cd/corrections/?chest=201")
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode("utf-8")

        self.assertIn("184s", html)
        self.assertIn("150s", html)
        self.assertIn("2.000", html)
        self.assertIn("Hand touched mat on transition 4", html)
        self.assertIn("Artistry Judge One", html)
        self.assertIn(f"{calc['final_total']:.3f}", html)

    def test_artistic_pair_and_rhythmic_pair_formulas_and_e1_e2_dedup(self):
        for idx, (ev_type, chest) in enumerate(
            [(EventType.ARTISTIC_PAIR, "301"), (EventType.RHYTHMIC_PAIR, "401")], start=3
        ):
            ev_cfg = EventConfiguration.objects.create(
                championship=self.champ,
                event_type=ev_type,
                total_asanas=10,
                max_batch_size=5,
                is_enabled=True,
            )
            panel = JudgePanel.objects.create(
                championship=self.champ,
                event_config=ev_cfg,
                age_category=self.cat,
                gender="F",
                round_type="PRELIMINARY",
                stage_name=f"Stage {ev_type}",
                d_judges_count=4,
                d1_judge=self.d_judges[0],
                d2_judge=self.d_judges[1],
                d3_judge=self.d_judges[2],
                d4_judge=self.d_judges[3],
                time_judge=self.t1,
                time_judge_2=self.t2,
                artistry_judge=self.a1,
                evaluator=self.e1,
                evaluator_2=self.e2,
                is_active=True,
            )
            entry = self._create_athlete_entry(idx, chest, ev_cfg, is_pair=True, total_asanas=10)
            batch = StageBatch.objects.create(panel=panel, batch_number=1, status="SUBMITTED")
            batch.entries.add(entry)
            perf = Performance.objects.create(
                event_entry=entry,
                batch=batch,
                round_type="PRELIMINARY",
                status=PerformanceStatus.SUBMITTED,
            )

            for d_idx in range(4):
                sub = JudgeSubmission.objects.create(
                    performance=perf,
                    judge=self.d_judges[d_idx],
                    judge_role=f"D{d_idx + 1}_JUDGE",
                    is_submitted=True,
                    is_locked=True,
                )
                running = Decimal("0.000")
                for seq in range(1, 11):
                    if ev_type == EventType.ARTISTIC_PAIR:
                        p1, bv1 = Decimal("7.50"), Decimal("0.50")
                        p2, bv2 = Decimal("8.00"), Decimal("0.50")
                        form = Decimal("2.00")
                        sc = (p1 * bv1 + p2 * bv2 + form).quantize(Decimal("0.001"))
                        running += sc
                        AsanaScoreItem.objects.create(
                            submission=sub,
                            sequence_order=seq,
                            chest_a_execution=p1,
                            chest_a_bv=bv1,
                            chest_b_execution=p2,
                            chest_b_bv=bv2,
                            formation_score=form,
                            base_value=Decimal("1.00"),
                            raw_item_score=sc,
                            effective_item_score=sc,
                            is_valid=True,
                        )
                    else:
                        p1 = Decimal("8.00")
                        p2 = Decimal("8.50")
                        sbv = Decimal("0.90")
                        sc = (((p1 + p2) / Decimal("2")) * sbv).quantize(Decimal("0.001"))
                        running += sc
                        AsanaScoreItem.objects.create(
                            submission=sub,
                            sequence_order=seq,
                            chest_a_execution=p1,
                            chest_b_execution=p2,
                            base_value=sbv,
                            raw_item_score=sc,
                            effective_item_score=sc,
                            is_valid=True,
                        )
                sub.raw_total = running
                sub.effective_total = running
                sub.save()

            # T1 = 165s (in window -> 0 overtime)
            tsub = JudgeSubmission.objects.create(
                performance=perf,
                judge=self.t1,
                judge_role="TIME_JUDGE",
                is_submitted=True,
                is_locked=True,
                raw_total=Decimal("165.000"),
                effective_total=Decimal("5.000"),
            )
            for seq in range(1, 11):
                AsanaScoreItem.objects.create(
                    submission=tsub,
                    sequence_order=seq,
                    hold_duration_seconds=Decimal("5.00"),
                    raw_item_score=Decimal("0.250"),
                    effective_item_score=Decimal("0.250"),
                    is_valid=True,
                )

            asub = JudgeSubmission.objects.create(
                performance=perf,
                judge=self.a1,
                judge_role="ARTISTRY_JUDGE",
                is_submitted=True,
                is_locked=True,
                raw_total=Decimal("9.000"),
                effective_total=Decimal("9.000"),
            )
            PerformanceArtistryScore.objects.create(
                submission=asub,
                presentation=Decimal("2.00"),
                synchronization=Decimal("2.00"),
                choreography=Decimal("2.00"),
                transition_flow=Decimal("1.50"),
                costume_grace=Decimal("1.50"),
                deductions=Decimal("0.00"),
                artistry_deductions=Decimal("0.00"),
                total_artistry=Decimal("9.000"),
            )

            for ev_u, role in [(self.e1, "EVALUATOR"), (self.e2, "EVALUATOR_2")]:
                esub = JudgeSubmission.objects.create(
                    performance=perf, judge=ev_u, judge_role=role, is_submitted=True, is_locked=True
                )
                for seq in range(1, 11):
                    AsanaScoreItem.objects.create(submission=esub, sequence_order=seq, is_valid=True)

            # Duplicate incident reported by E1 & E2 on Asana #5 -> deduplicated!
            EvaluatorIncident.objects.create(
                performance=perf,
                reporting_evaluator=self.e1,
                evaluator_seat="E1",
                incident_type=IncidentType.FORMATION_INFRACTION,
                affected_item_numbers="5",
                declared_code="AS-PR-05",
                penalty_marks=Decimal("0.500"),
                chief_decision="APPROVED",
                evidence_notes="Stepped out of mat boundary",
            )
            EvaluatorIncident.objects.create(
                performance=perf,
                reporting_evaluator=self.e2,
                evaluator_seat="E2",
                incident_type=IncidentType.FORMATION_INFRACTION,
                affected_item_numbers="5",
                declared_code="AS-PR-05",
                penalty_marks=Decimal("0.500"),
                chief_decision="APPROVED",
                evidence_notes="Stepped out of mat boundary",
            )

            calc = calculate_performance_score(perf, persist=True)
            resp = self.client.get(f"/cd/corrections/?chest={chest}")
            self.assertEqual(resp.status_code, 200)
            html = resp.content.decode("utf-8")

            self.assertIn("Shared E1/E2 incident (deduplicated; not charged twice)", html)
            self.assertEqual(calc["evaluator_penalties"], Decimal("0.500"))
            self.assertIn(f"{calc['final_total']:.3f}", html)

    def test_correction_history_immutable_original_and_read_only_locked_records(self):
        ev_cfg = EventConfiguration.objects.create(
            championship=self.champ,
            event_type=EventType.TRADITIONAL,
            total_asanas=7,
            max_batch_size=5,
            is_enabled=True,
        )
        panel = JudgePanel.objects.create(
            championship=self.champ,
            event_config=ev_cfg,
            age_category=self.cat,
            gender="F",
            round_type="PRELIMINARY",
            stage_name="Stage Lock",
            d_judges_count=4,
            d1_judge=self.d_judges[0],
            d2_judge=self.d_judges[1],
            d3_judge=self.d_judges[2],
            d4_judge=self.d_judges[3],
            time_judge=self.t1,
            evaluator=self.e1,
            is_active=True,
        )
        entry = self._create_athlete_entry(5, "501", ev_cfg, is_pair=False, total_asanas=7)
        batch = StageBatch.objects.create(panel=panel, batch_number=1, status="SUBMITTED")
        batch.entries.add(entry)
        perf = Performance.objects.create(
            event_entry=entry,
            batch=batch,
            round_type="PRELIMINARY",
            status=PerformanceStatus.SUBMITTED,
        )

        subs = {}
        for d_idx in range(4):
            sub = JudgeSubmission.objects.create(
                performance=perf,
                judge=self.d_judges[d_idx],
                judge_role=f"D{d_idx + 1}_JUDGE",
                is_draft=False,
                is_submitted=True,
                is_locked=True,
            )
            running = Decimal("0.000")
            for seq in range(1, 8):
                sc = Decimal("6.000")
                running += sc
                AsanaScoreItem.objects.create(
                    submission=sub,
                    sequence_order=seq,
                    posture_score=Decimal("3.50"),
                    stability_score=Decimal("1.50"),
                    timing_contribution=Decimal("1.00"),
                    execution_score=Decimal("7.50"),
                    base_value=Decimal("0.80"),
                    raw_item_score=sc,
                    effective_item_score=sc,
                    is_valid=True,
                )
            sub.raw_total = running
            sub.effective_total = running
            sub.save()
            subs[f"D{d_idx + 1}"] = sub

        tsub = JudgeSubmission.objects.create(
            performance=perf,
            judge=self.t1,
            judge_role="TIME_JUDGE",
            is_draft=False,
            is_submitted=True,
            is_locked=True,
            raw_total=Decimal("6.000"),
            effective_total=Decimal("6.000"),
            calculation_metadata={"target_hold": 60, "penalties": []},
        )
        for seq in range(1, 8):
            hold = Decimal("60.00") if seq <= 5 else (Decimal("30.00") if seq == 6 else Decimal("15.00"))
            AsanaScoreItem.objects.create(
                submission=tsub,
                sequence_order=seq,
                hold_duration_seconds=hold,
                raw_item_score=Decimal("0.000") if seq == 7 else Decimal("1.000"),
                effective_item_score=Decimal("0.000") if seq == 7 else Decimal("1.000"),
                timing_contribution=Decimal("0.000") if seq == 7 else Decimal("1.000"),
                is_valid=True,
            )

        # Grant correction access on D1 and Time Judge
        grant_d1 = grant_correction_access(
            self.cd_user, perf.id, subs["D1"].id, "Transcription error on Pose 1", self.champ, remarks="Check tally sheet"
        )
        grant_t1 = grant_correction_access(
            self.cd_user, perf.id, tsub.id, "Stopwatch misread on Pose 7", self.champ
        )

        orig_d1_total = grant_d1.original_snapshot["effective_total"]
        self.assertEqual(orig_d1_total, "42.000")

        # Simulate Judge D1 correcting seq 1 from 6.000 (3.50+1.50+1.00) to 6.800 (4.30+1.50+1.00) (+0.800)
        d1_item1 = subs["D1"].items.get(sequence_order=1)
        d1_item1.posture_score = Decimal("4.30")
        d1_item1.raw_item_score = Decimal("6.800")
        d1_item1.effective_item_score = Decimal("6.800")
        d1_item1.save()
        subs["D1"].raw_total = Decimal("42.800")
        subs["D1"].effective_total = Decimal("42.800")
        subs["D1"].save()
        resubmit_judge_correction(self.d_judges[0], grant_d1.id, self.champ)

        # Simulate Time Judge correcting seq 7 hold from 15.00s to 30.00s
        t_item7 = tsub.items.get(sequence_order=7)
        t_item7.hold_duration_seconds = Decimal("30.00")
        t_item7.raw_item_score = Decimal("1.000")
        t_item7.effective_item_score = Decimal("1.000")
        t_item7.timing_contribution = Decimal("1.000")
        t_item7.save()
        tsub.raw_total = Decimal("7.000")
        tsub.effective_total = Decimal("7.000")
        tsub.save()
        resubmit_judge_correction(self.t1, grant_t1.id, self.champ)

        # Finalize performance (Locked / Read-Only)
        finalize_performance_by_cd(self.cd_user, perf.id, self.champ)
        perf.refresh_from_db()
        self.assertEqual(perf.status, PerformanceStatus.CD_FINALIZED)

        # Verify CD sees immutable original + corrected snapshots + deltas + full read-only dossier
        resp = self.client.get("/cd/corrections/?chest=501")
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode("utf-8")

        self.assertIn("Locked", html)
        self.assertIn("Transcription error on Pose 1", html)
        self.assertIn("Stopwatch misread on Pose 7", html)
        self.assertIn("42.000", html)
        self.assertIn("42.800", html)
        self.assertIn("+0.800", html)
        self.assertIn("15.00s", html)
        self.assertIn("30.00s", html)
        # Ensure grant_d1 original snapshot remained untouched
        grant_d1.refresh_from_db()
        self.assertEqual(grant_d1.original_snapshot["effective_total"], "42.000")
        self.assertEqual(grant_d1.corrected_snapshot["effective_total"], "42.800")

        # Attempting to grant correction after CD_FINALIZED should be rejected
        post_resp = self.client.post(
            "/cd/corrections/",
            {
                "action": "grant_correction",
                "performance_id": perf.id,
                "submission_id": subs["D2"].id,
                "reason": "Should fail when locked",
            },
        )
        self.assertEqual(post_resp.status_code, 302)
        self.assertEqual(CDCorrectionGrant.objects.filter(submission=subs["D2"]).count(), 0)

        # Also test DISQUALIFIED record full read-only visibility
        dq_entry = self._create_athlete_entry(6, "601", ev_cfg, is_pair=False, total_asanas=7)
        mr = MasterRoll.objects.create(
            championship=self.champ,
            event_config=ev_cfg,
            age_category=self.cat,
            gender="F",
            round_type="PRELIMINARY",
            panel=panel,
        )
        MasterRollEntry.objects.create(
            master_roll=mr,
            event_entry=dq_entry,
            performance_order=1,
            attendance_status="DISQUALIFIED",
            disqualification_reason="Exceeded stage exit threshold",
            dq_type="RULES",
            disqualified_by=self.chief,
        )
        Performance.objects.create(
            event_entry=dq_entry,
            batch=batch,
            round_type="PRELIMINARY",
            status=PerformanceStatus.DISQUALIFIED,
            disqualification_reason="Exceeded stage exit threshold",
        )
        dq_resp = self.client.get("/cd/corrections/?chest=601")
        self.assertEqual(dq_resp.status_code, 200)
        dq_html = dq_resp.content.decode("utf-8")
        self.assertIn("Disqualified", dq_html)
        self.assertIn("Exceeded stage exit threshold", dq_html)
