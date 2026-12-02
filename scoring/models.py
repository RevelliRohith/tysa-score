from decimal import Decimal
from django.db import models
from django.conf import settings

class PerformanceStatus(models.TextChoices):
    PENDING = 'PENDING', 'Pending on Stage'
    IN_PROGRESS = 'IN_PROGRESS', 'Judging in Progress'
    HELD = 'HELD', 'Performance on Hold'
    STOPPED_PENDING_DECISION = 'STOPPED_PENDING_DECISION', 'Stopped Pending Decision'
    SUBMITTED = 'SUBMITTED', 'Judging Complete (Pending Chief Review)'
    CHIEF_REVIEWED = 'CHIEF_REVIEWED', 'Reviewed by Chief Judge'
    PROVISIONAL_RELEASED = 'PROVISIONAL_RELEASED', 'Provisional Score Released'
    CD_FINALIZED = 'CD_FINALIZED', 'Finalized & Locked by CD'
    DISQUALIFIED = 'DISQUALIFIED', 'Disqualified'

class Performance(models.Model):
    event_entry = models.ForeignKey('registrations.EventEntry', on_delete=models.CASCADE, related_name='performances')
    batch = models.ForeignKey('competition.StageBatch', on_delete=models.SET_NULL, null=True, blank=True, related_name='performances')
    round_type = models.CharField(max_length=20, default='PRELIMINARY', choices=[
        ('PRELIMINARY', 'Preliminary'),
        ('SEMI_FINAL', 'Semi-Final'),
        ('FINAL', 'Final')
    ])
    status = models.CharField(max_length=30, choices=PerformanceStatus.choices, default=PerformanceStatus.PENDING)
    disqualification_reason = models.TextField(blank=True)

    # Interruption and Attempt Tracking (Stage Manager Controlled)
    attempt_number = models.PositiveSmallIntegerField(default=1)
    attempt_id = models.CharField(max_length=64, blank=True)
    interruption_reason = models.CharField(max_length=100, blank=True)
    interruption_remarks = models.TextField(blank=True)
    interrupted_at = models.DateTimeField(null=True, blank=True)
    resumed_at = models.DateTimeField(null=True, blank=True)
    repush_authorized = models.BooleanField(default=False)
    repush_authorized_at = models.DateTimeField(null=True, blank=True)
    repush_authorized_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='authorized_repushes')
    
    provisional_score = models.DecimalField(max_digits=6, decimal_places=3, null=True, blank=True)
    final_score = models.DecimalField(max_digits=6, decimal_places=3, null=True, blank=True)
    rank = models.PositiveIntegerField(null=True, blank=True)
    
    chief_approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='chief_approved_performances')
    chief_approved_at = models.DateTimeField(null=True, blank=True)
    cd_finalized_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='cd_finalized_performances')
    cd_finalized_at = models.DateTimeField(null=True, blank=True)

    # Complete authoritative audit trace of calculation
    calculation_data = models.JSONField(default=dict, blank=True)
    
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ('event_entry', 'round_type')

    def __str__(self):
        return f"Performance: Chest {self.event_entry.chest_number} [{self.round_type}] - {self.get_status_display()}"

    @property
    def chest_number(self):
        return self.event_entry.chest_number

    @property
    def is_released(self):
        return self.status in (PerformanceStatus.PROVISIONAL_RELEASED, PerformanceStatus.CD_FINALIZED)

    @property
    def is_disqualified(self):
        return self.status == PerformanceStatus.DISQUALIFIED

    @property
    def active_disqualification(self):
        return self.disqualification_records.filter(is_active=True).order_by('-disqualified_at').first()

    @property
    def latest_disqualification(self):
        return self.disqualification_records.order_by('-disqualified_at').first()

    @property
    def is_reinstated(self):
        if self.status == PerformanceStatus.DISQUALIFIED:
            return False
        latest = self.latest_disqualification
        return bool(latest and latest.status == 'REINSTATED')

class JudgeSubmission(models.Model):
    performance = models.ForeignKey(Performance, on_delete=models.CASCADE, related_name='submissions')
    judge = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='submissions')
    judge_role = models.CharField(max_length=30, choices=[
        ('D1_JUDGE', 'D1 Judge'),
        ('D2_JUDGE', 'D2 Judge'),
        ('D3_JUDGE', 'D3 Judge'),
        ('D4_JUDGE', 'D4 Judge'),
        ('D5_JUDGE', 'D5 Judge'),
        ('TIME_JUDGE', 'Time Judge'),
        ('TIME_JUDGE_2', 'Time Judge 2'),
        ('EVALUATOR', 'Evaluator'),
        ('EVALUATOR_2', 'Evaluator 2'),
        ('ARTISTRY_JUDGE', 'Artistry Judge'),
        ('ARTISTRY_JUDGE_2', 'Artistry Judge 2'),
        ('CHIEF_JUDGE', 'Chief Judge'),
    ])
    is_draft = models.BooleanField(default=True)
    is_submitted = models.BooleanField(default=False)
    is_locked = models.BooleanField(default=False)
    is_zero = models.BooleanField(default=False, help_text="Explicit intentional zero recorded")
    version = models.PositiveIntegerField(default=1)
    
    raw_total = models.DecimalField(max_digits=6, decimal_places=3, default=Decimal('0.000'))
    effective_total = models.DecimalField(max_digits=6, decimal_places=3, default=Decimal('0.000'))
    
    calculation_metadata = models.JSONField(default=dict, blank=True)
    submitted_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ('performance', 'judge_role', 'version')

    def __str__(self):
        return f"{self.get_judge_role_display()} - Chest {self.performance.chest_number} (v{self.version}) [{ 'Submitted' if self.is_submitted else 'Draft' }]"

class AsanaScoreItem(models.Model):
    submission = models.ForeignKey(JudgeSubmission, on_delete=models.CASCADE, related_name='items')
    sequence_order = models.PositiveIntegerField()
    
    # Item-level workflow and lock states
    is_draft = models.BooleanField(default=True)
    is_submitted = models.BooleanField(default=False)
    is_locked = models.BooleanField(default=False)
    is_zero = models.BooleanField(default=False, help_text="Explicit intentional zero recorded")
    submitted_at = models.DateTimeField(null=True, blank=True)
    
    # Traditional inputs (Posture max 6.0, Stability max 2.0, Timing contrib read-only max 2.0)
    posture_score = models.DecimalField(max_digits=4, decimal_places=2, null=True, blank=True, default=None)
    stability_score = models.DecimalField(max_digits=4, decimal_places=2, null=True, blank=True, default=None)
    timing_contribution = models.DecimalField(max_digits=4, decimal_places=2, default=Decimal('0.00'))

    # Optional detailed execution fields for Traditional (Accuracy /4, Mounting /2, Stability /1, Grace /1)
    detailed_accuracy = models.DecimalField(max_digits=4, decimal_places=2, null=True, blank=True)
    detailed_mounting_dismounting = models.DecimalField(max_digits=4, decimal_places=2, null=True, blank=True)
    detailed_stability = models.DecimalField(max_digits=4, decimal_places=2, null=True, blank=True)
    detailed_grace = models.DecimalField(max_digits=4, decimal_places=2, null=True, blank=True)
    
    # Artistic Single & Rhythmic inputs
    execution_score = models.DecimalField(max_digits=4, decimal_places=2, null=True, blank=True, default=None)
    base_value = models.DecimalField(max_digits=4, decimal_places=2, default=Decimal('0.80'))
    
    # Artistic Pair inputs (Chest A, Chest B, Pair Formation)
    chest_a_execution = models.DecimalField(max_digits=4, decimal_places=2, null=True, blank=True, default=None)
    chest_a_bv = models.DecimalField(max_digits=4, decimal_places=2, default=Decimal('1.00'))
    chest_b_execution = models.DecimalField(max_digits=4, decimal_places=2, null=True, blank=True, default=None)
    chest_b_bv = models.DecimalField(max_digits=4, decimal_places=2, default=Decimal('1.00'))
    formation_score = models.DecimalField(max_digits=4, decimal_places=2, null=True, blank=True, default=None)
    
    # Time Judge inputs
    hold_duration_seconds = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal('0.00'))
    attempt_number = models.PositiveSmallIntegerField(default=1, help_text="Attempt 1 or 2 under COP second-attempt rules")
    timing_penalty = models.DecimalField(max_digits=4, decimal_places=2, default=Decimal('0.00'), help_text="Manual penalty amount from Traditional T penalty box")
    timing_penalty_reason = models.CharField(max_length=200, blank=True, help_text="Reason for T penalty box deduction")
    timing_penalty_scope = models.CharField(max_length=50, default='ITEM', choices=[('ITEM', 'Item Deduction'), ('PERFORMANCE', 'Performance Deduction')])
    
    # Evaluator inputs
    is_valid = models.BooleanField(default=True)
    invalid_reason = models.CharField(max_length=150, blank=True)
    observed_asana = models.ForeignKey('catalogue.Asana', on_delete=models.SET_NULL, null=True, blank=True)
    
    # Computed raw score before invalidation
    raw_item_score = models.DecimalField(max_digits=5, decimal_places=3, default=Decimal('0.000'))
    # Computed effective score for this item (after invalidity zeroing if applicable)
    effective_item_score = models.DecimalField(max_digits=5, decimal_places=3, default=Decimal('0.000'))

    class Meta:
        ordering = ['sequence_order']
        unique_together = ('submission', 'sequence_order')

    def __str__(self):
        return f"Seq #{self.sequence_order} for {self.submission}"

class PerformanceArtistryScore(models.Model):
    submission = models.OneToOneField(JudgeSubmission, on_delete=models.CASCADE, related_name='artistry_breakdown')
    
    # COP 5 Official Criteria (Total max 20.0)
    costume = models.DecimalField(max_digits=4, decimal_places=2, default=Decimal('0.00'), help_text="Costume (max 1.0)")
    theme_music = models.DecimalField(max_digits=4, decimal_places=2, default=Decimal('0.00'), help_text="Theme and Music (max 1.0)")
    character_expression = models.DecimalField(max_digits=4, decimal_places=2, default=Decimal('0.00'), help_text="Character and Expression (max 3.0)")
    rhythm_artistic_steps = models.DecimalField(max_digits=4, decimal_places=2, default=Decimal('0.00'), help_text="Rhythm & Artistic Steps / Synchronisation (max 10.0)")
    use_of_floor = models.DecimalField(max_digits=4, decimal_places=2, default=Decimal('0.00'), help_text="Use of Floor (max 5.0)")
    artistry_deductions = models.DecimalField(max_digits=4, decimal_places=2, default=Decimal('0.00'), help_text="Applicable Artistry Deductions")

    # Legacy fields maintained for backward compatibility
    presentation = models.DecimalField(max_digits=4, decimal_places=2, default=Decimal('0.00'))
    synchronization = models.DecimalField(max_digits=4, decimal_places=2, default=Decimal('0.00'))
    choreography = models.DecimalField(max_digits=4, decimal_places=2, default=Decimal('0.00'))
    transition_flow = models.DecimalField(max_digits=4, decimal_places=2, default=Decimal('0.00'))
    costume_grace = models.DecimalField(max_digits=4, decimal_places=2, default=Decimal('0.00'))
    deductions = models.DecimalField(max_digits=4, decimal_places=2, default=Decimal('0.00'))
    
    total_artistry = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal('0.00'))

    def calculate_total(self):
        # Check if official COP criteria fields are provided
        cop_sum = self.costume + self.theme_music + self.character_expression + self.rhythm_artistic_steps + self.use_of_floor
        if cop_sum > Decimal('0.00') or self.artistry_deductions > Decimal('0.00'):
            self.total_artistry = max(Decimal('0.00'), cop_sum - self.artistry_deductions)
        else:
            legacy_subtotal = self.presentation + self.synchronization + self.choreography + self.transition_flow + self.costume_grace
            self.total_artistry = max(Decimal('0.00'), legacy_subtotal - self.deductions)
        return self.total_artistry


class IncidentType(models.TextChoices):
    SEQUENCE_CHANGE = 'SEQUENCE_CHANGE', 'Sequence Change (COP: 1st=2, 2nd=4, 3rd=6, >3=DQ)'
    EXTRA_ASANA = 'EXTRA_ASANA', 'Music Extra Asana (COP: 1st=5, 2nd=DQ)'
    MISSING_SUBCATEGORY = 'MISSING_SUBCATEGORY', 'Missing Subcategory (Single/Rhythmic COP: 1/2/3=5/10/15, >3=DQ)'
    MAJOR_CATEGORY_DEFICIT = 'MAJOR_CATEGORY_DEFICIT', 'Major Category Deficit (Artistic Pair: 2 each, 5/occurrence, >3=DQ)'
    INVALID_ASANA = 'INVALID_ASANA', 'Confirmed Invalid Asana (Zeroes complete D item across all D judges)'
    FORMATION_INFRACTION = 'FORMATION_INFRACTION', 'Artistic Pair Formation / Support Infraction'
    OTHER_RULE = 'OTHER_RULE', 'Other Technical Rule Infraction'


class EvaluatorIncident(models.Model):
    """
    Implements Page 17 (Evaluator decisions and sequence records):
    Performance/chest number; declared position/code/BV; observed position/code;
    P1/P2/both; incident type; affected item numbers; evidence note/time;
    reporting evaluator; Chief decision.
    """
    performance = models.ForeignKey(Performance, on_delete=models.CASCADE, related_name='evaluator_incidents')
    chest_number = models.CharField(max_length=50)
    reporting_evaluator = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)
    evaluator_seat = models.CharField(max_length=30, default='EVALUATOR', choices=[
        ('EVALUATOR', 'Evaluator (Solo/Rhythmic/Traditional)'),
        ('EVALUATOR_1', 'Evaluator 1 (P1 Specialist)'),
        ('EVALUATOR_2', 'Evaluator 2 (P2 Specialist)')
    ])
    player_target = models.CharField(max_length=20, default='SOLO', choices=[
        ('SOLO', 'Solo Athlete'),
        ('P1', 'Player 1'),
        ('P2', 'Player 2'),
        ('BOTH', 'Both Players (Shared/Pair)')
    ])
    incident_type = models.CharField(max_length=40, choices=IncidentType.choices, default=IncidentType.INVALID_ASANA)
    
    # Sequence / Asana Details
    declared_position = models.PositiveSmallIntegerField(null=True, blank=True, help_text="Declared item sequence (1-10)")
    declared_code = models.CharField(max_length=50, blank=True)
    declared_bv = models.DecimalField(max_digits=4, decimal_places=2, default=Decimal('0.80'))
    observed_position = models.PositiveSmallIntegerField(null=True, blank=True, help_text="Observed performed sequence (1-10)")
    observed_code = models.CharField(max_length=50, blank=True)
    affected_item_numbers = models.CharField(max_length=100, blank=True, help_text="e.g. 2, 3 or linked swap")
    
    # Penalties & Invalidation
    penalty_marks = models.DecimalField(max_digits=4, decimal_places=2, default=Decimal('0.00'), help_text="Numeric Penalty Marks deducted once from composite score")
    zeroes_item = models.BooleanField(default=False, help_text="Confirmed Invalid Asana zeroes that complete item across all D judges")
    
    # Notes & Evidence
    evidence_notes = models.TextField(blank=True, help_text="Details, video time, or infraction observation notes")
    evidence_time = models.CharField(max_length=50, blank=True, help_text="Routine timestamp e.g. 01:23")
    
    # Chief Decision
    chief_decision = models.CharField(max_length=30, default='PENDING', choices=[
        ('PENDING', 'Pending Chief Decision'),
        ('APPROVED', 'Approved by Chief'),
        ('REJECTED', 'Rejected by Chief')
    ])
    chief_decision_notes = models.TextField(blank=True)
    chief_decided_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['created_at']

    def __str__(self):
        return f"{self.get_incident_type_display()} on Chest {self.chest_number} ({self.chief_decision})"



class InterruptionAction(models.TextChoices):
    HOLD = 'HOLD', 'Hold Performance'
    RESUME = 'RESUME', 'Resume Performance'
    STOP = 'STOP', 'Stop Performance'
    AUTHORIZE_REPUSH = 'AUTHORIZE_REPUSH', 'Authorize Repush / New Attempt'
    REPUSH = 'REPUSH', 'Push New Attempt'


class InterruptionReason(models.TextChoices):
    INJURY = 'ATHLETE_INJURY', 'Athlete injury or medical issue'
    DISCOMFORT = 'ATHLETE_DISCOMFORT', 'Athlete discomfort'
    COSTUME = 'COSTUME_ISSUE', 'Costume issue'
    EQUIPMENT = 'EQUIPMENT_ISSUE', 'Equipment / stage issue'
    TECHNICAL = 'TECHNICAL_PROBLEM', 'Technical problem'
    OTHER = 'OTHER_VALID_REASON', 'Other valid reason'


class PerformanceInterruptionLog(models.Model):
    performance = models.ForeignKey(Performance, on_delete=models.CASCADE, related_name='interruption_logs')
    action = models.CharField(max_length=50, choices=InterruptionAction.choices)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='interruption_actions')
    timestamp = models.DateTimeField(auto_now_add=True)
    reason = models.CharField(max_length=100, blank=True)
    remarks = models.TextField(blank=True)
    previous_status = models.CharField(max_length=50, blank=True)
    new_status = models.CharField(max_length=50, blank=True)
    attempt_number = models.PositiveSmallIntegerField(default=1)
    attempt_id = models.CharField(max_length=64, blank=True)

    class Meta:
        ordering = ['-timestamp']

    def __str__(self):
        return f"{self.action} on Chest {self.performance.chest_number} (Att #{self.attempt_number}) by {self.user}"


class DisqualificationSource(models.TextChoices):
    EVALUATOR = 'EVALUATOR', 'Evaluator'
    CHIEF_JUDGE = 'CHIEF_JUDGE', 'Chief Judge'
    AUTOMATIC_TIME_JUDGE = 'AUTOMATIC_TIME_JUDGE', 'Automatic Time Judge'


class DisqualificationStatus(models.TextChoices):
    ACTIVE = 'ACTIVE', 'Active Disqualification'
    REINSTATED = 'REINSTATED', 'Reinstated'


class DisqualificationRecord(models.Model):
    """
    Central, auditable disqualification and reinstatement record.
    Never deleted; original disqualification data and identity snapshots are permanently preserved.
    Partial unique constraint guarantees at most one active disqualification per Performance.
    """
    performance = models.ForeignKey(Performance, on_delete=models.CASCADE, related_name='disqualification_records')
    event_entry = models.ForeignKey('registrations.EventEntry', on_delete=models.CASCADE, related_name='disqualification_records')
    championship = models.ForeignKey('championships.Championship', on_delete=models.CASCADE, related_name='disqualification_records')
    event_config = models.ForeignKey('championships.EventConfiguration', on_delete=models.CASCADE, related_name='disqualification_records')
    age_category = models.ForeignKey('championships.AgeCategory', on_delete=models.CASCADE, related_name='disqualification_records')
    round_type = models.CharField(max_length=20)
    chest_number = models.CharField(max_length=20, blank=True, db_index=True)

    reason = models.TextField()
    rule_reference = models.CharField(max_length=150, blank=True)
    source = models.CharField(max_length=30, choices=DisqualificationSource.choices)

    # Disqualifying official snapshot (NULL for fully automated rules unless triggered in user session)
    disqualified_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='issued_disqualifications'
    )
    actor_name_snapshot = models.CharField(max_length=200, blank=True)
    actor_role_snapshot = models.CharField(max_length=60, blank=True)
    disqualified_at = models.DateTimeField(auto_now_add=True)

    previous_performance_status = models.CharField(max_length=30, blank=True)
    status = models.CharField(max_length=20, choices=DisqualificationStatus.choices, default=DisqualificationStatus.ACTIVE, db_index=True)
    is_active = models.BooleanField(default=True, db_index=True)

    # Reinstatement fields (original DQ fields above remain untouched)
    reinstated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='reinstated_disqualifications'
    )
    reinstated_by_name_snapshot = models.CharField(max_length=200, blank=True)
    reinstated_by_role_snapshot = models.CharField(max_length=60, blank=True)
    reinstatement_reason = models.TextField(blank=True)
    reinstated_at = models.DateTimeField(null=True, blank=True)

    metadata = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ['-disqualified_at', '-id']
        constraints = [
            models.UniqueConstraint(
                fields=['performance'],
                condition=models.Q(is_active=True),
                name='unique_active_dq_per_performance'
            )
        ]

    def __str__(self):
        return f"DQ #{self.id} [Chest {self.chest_number}] ({self.get_source_display()} - {self.status})"
