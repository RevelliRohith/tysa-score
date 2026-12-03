import datetime
from decimal import Decimal
from django.db import models, transaction
from django.core.exceptions import PermissionDenied, ValidationError
from django.utils import timezone
from .models import CDCorrectionGrant, GrantStatus
from scoring.models import Performance, PerformanceStatus, JudgeSubmission
from accounts.models import RoleChoices
from accounts.permissions import user_can_grant_correction
from audit.models import AuditLog

def build_submission_snapshot(sub):
    """
    Generates an immutable JSON-serializable snapshot of a submission, its items,
    time evaluations, artistry deductions, and evaluator penalties.
    """
    from scoring.models import EvaluatorIncident

    perf = sub.performance
    items_list = [
        {
            'sequence_order': itm.sequence_order,
            'hold_duration_seconds': str(itm.hold_duration_seconds),
            'timing_contribution': str(itm.timing_contribution),
            'timing_penalty': str(itm.timing_penalty),
            'timing_penalty_reason': itm.timing_penalty_reason or '',
            'attempt_number': itm.attempt_number,
            'raw_item_score': str(itm.raw_item_score),
            'effective_item_score': str(itm.effective_item_score),
            'execution_score': str(itm.execution_score),
            'posture_score': str(itm.posture_score),
            'stability_score': str(itm.stability_score),
            'chest_a_execution': str(itm.chest_a_execution),
            'chest_a_bv': str(itm.chest_a_bv),
            'chest_b_execution': str(itm.chest_b_execution),
            'chest_b_bv': str(itm.chest_b_bv),
            'formation_score': str(itm.formation_score),
            'base_value': str(itm.base_value),
            'is_valid': itm.is_valid,
            'invalid_reason': itm.invalid_reason or '',
        }
        for itm in sub.items.all().order_by('sequence_order')
    ]

    meta = dict(sub.calculation_metadata or {})
    incidents_snap = [
        {
            'id': inc.id,
            'incident_type': inc.incident_type,
            'incident_label': inc.get_incident_type_display(),
            'affected_item_numbers': inc.affected_item_numbers or '',
            'player_target': inc.player_target,
            'penalty_marks': str(inc.penalty_marks),
            'zeroes_item': inc.zeroes_item,
            'evidence_notes': inc.evidence_notes or '',
            'chief_decision': inc.chief_decision or '',
        }
        for inc in EvaluatorIncident.objects.filter(performance=perf).order_by('id')
    ]

    artistry_bd = getattr(sub, 'artistry_breakdown', None)
    artistry_snap = None
    if artistry_bd:
        artistry_snap = {
            'costume': str(artistry_bd.costume),
            'theme_music': str(artistry_bd.theme_music),
            'character_expression': str(artistry_bd.character_expression),
            'rhythm_artistic_steps': str(artistry_bd.rhythm_artistic_steps),
            'use_of_floor': str(artistry_bd.use_of_floor),
            'artistry_deductions': str(artistry_bd.artistry_deductions),
            'deductions': str(artistry_bd.deductions),
            'total_artistry': str(artistry_bd.total_artistry),
        }

    # Total penalty marks associated with this submission role
    penalty_total = Decimal('0.00')
    if sub.judge_role in ('EVALUATOR', 'EVALUATOR_1', 'EVALUATOR_2'):
        for inc in incidents_snap:
            if inc['chief_decision'] != 'REJECTED':
                penalty_total += Decimal(inc['penalty_marks'] or '0.00')
        for mp in meta.get('penalties', []):
            try:
                penalty_total += Decimal(str(mp.get('points', '0.00')))
            except Exception:
                pass
    elif sub.judge_role == 'TIME_JUDGE':
        for tp in meta.get('traditional_t_penalties', []):
            try:
                penalty_total += Decimal(str(tp.get('penalty_amount', '0.00')))
            except Exception:
                pass
        for itm in items_list:
            try:
                penalty_total += Decimal(itm['timing_penalty'] or '0.00')
            except Exception:
                pass
    elif artistry_bd:
        penalty_total = artistry_bd.artistry_deductions or artistry_bd.deductions or Decimal('0.00')

    return {
        'submission_id': sub.id,
        'judge_role': sub.judge_role,
        'judge_id': sub.judge_id,
        'judge_name': (sub.judge.full_name or sub.judge.email) if sub.judge else 'Unassigned',
        'raw_total': str(sub.raw_total),
        'effective_total': str(sub.effective_total),
        'penalty_total': str(penalty_total),
        'version': sub.version,
        'submitted_at': sub.submitted_at.isoformat() if sub.submitted_at else None,
        'calculation_metadata': meta,
        'artistry_snapshot': artistry_snap,
        'evaluator_incidents_snapshot': incidents_snap,
        'items': items_list,
    }

def grant_correction_access(user, performance_id, submission_id, reason, championship, remarks=""):
    """
    Transactional service to grant correction access:
    - Scopes performance and submission strictly to authorized championship.
    - Requires active CD role on championship (Admin without CD role denied).
    - Rejects if performance is CD_FINALIZED.
    - Rejects duplicate/stale grants (if OPEN grant already exists).
    - Requires non-empty documented reason.
    - Captures immutable pre-correction snapshot of the judge submission.
    - Atomically creates CDCorrectionGrant and unlocks submission.
    - Emits immutable AuditLog entry.
    """
    if not user_can_grant_correction(user, championship):
        raise PermissionDenied("Only an officially assigned Competition Director (CD) on this championship can grant correction access.")

    reason = (reason or '').strip()
    if not reason:
        raise ValidationError("A documented justification reason is required to grant correction access.")

    remarks = (remarks or '').strip()

    with transaction.atomic():
        perf = Performance.objects.select_for_update().filter(
            id=performance_id,
            event_entry__registration__championship=championship
        ).first()
        if not perf:
            raise ValidationError(f"Performance #{performance_id} not found in championship '{championship.name}'.")

        if perf.status == PerformanceStatus.CD_FINALIZED:
            raise ValidationError("Cannot grant correction on an already finalized performance.")

        sub = JudgeSubmission.objects.select_for_update().filter(
            id=submission_id,
            performance=perf
        ).first()
        if not sub:
            raise ValidationError(f"Submission #{submission_id} does not belong to Performance #{performance_id}.")

        # Check for duplicate / existing open grant
        existing_open = CDCorrectionGrant.objects.filter(
            judge_submission=sub,
            status=GrantStatus.OPEN
        ).exists()
        if existing_open:
            raise ValidationError(f"An open correction grant already exists for {sub.get_judge_role_display()}.")

        snapshot = build_submission_snapshot(sub)

        grant = CDCorrectionGrant.objects.create(
            performance=perf,
            judge_submission=sub,
            granted_by=user,
            reason=reason,
            remarks=remarks,
            status=GrantStatus.OPEN,
            original_snapshot=snapshot
        )

        sub.is_locked = False
        sub.is_draft = True
        sub.save(update_fields=['is_locked', 'is_draft'])

        AuditLog.log(
            action='CORRECTION_GRANT_OPENED',
            resource_type='CDCorrectionGrant',
            resource_id=str(grant.id),
            details={
                'championship': championship.name,
                'event': perf.event_entry.event_config.get_event_type_display(),
                'chest_number': perf.chest_number,
                'performance_id': perf.id,
                'attempt_id': perf.attempt_id or f"ATT-{perf.id}-{perf.attempt_number or 1}",
                'judge_role': sub.judge_role,
                'judge_id': sub.judge_id,
                'reason': reason,
                'remarks': remarks,
                'granted_by': user.full_name or user.email,
                'original_snapshot': snapshot,
            },
            user=user
        )

        return grant

def revoke_correction_access(user, grant_id, championship):
    """
    Transactional service to revoke open correction access:
    - Scopes grant strictly to authorized championship.
    - Requires active CD role on championship.
    - Rejects stale/non-open grants.
    - Atomically updates grant status to REVOKED and relocks submission.
    - Emits immutable AuditLog entry.
    """
    if not user_can_grant_correction(user, championship):
        raise PermissionDenied("Only an officially assigned Competition Director (CD) on this championship can revoke correction access.")

    with transaction.atomic():
        grant = CDCorrectionGrant.objects.select_for_update().filter(
            id=grant_id,
            performance__event_entry__registration__championship=championship
        ).select_related('judge_submission', 'performance').first()

        if not grant:
            raise ValidationError(f"Correction grant #{grant_id} not found in championship '{championship.name}'.")

        if grant.status != GrantStatus.OPEN:
            raise ValidationError(f"Grant #{grant_id} is already '{grant.get_status_display()}' and cannot be revoked.")

        now = timezone.now()
        grant.status = GrantStatus.REVOKED
        grant.revoked_at = now
        grant.revoked_by = user
        grant.save(update_fields=['status', 'revoked_at', 'revoked_by'])

        sub = grant.judge_submission
        sub.is_locked = True
        sub.save(update_fields=['is_locked'])

        AuditLog.log(
            action='CORRECTION_GRANT_REVOKED',
            resource_type='CDCorrectionGrant',
            resource_id=str(grant.id),
            details={
                'grant_id': grant.id,
                'performance_id': grant.performance_id,
                'chest_number': grant.performance.chest_number,
                'judge_role': sub.judge_role,
                'revoked_by': user.full_name or user.email,
            },
            user=user
        )

        return grant

def resubmit_judge_correction(user, grant_id, championship):
    """
    Transactional service to resubmit corrected score sheet:
    - STRICT ENFORCEMENT: ONLY the original assigned judge may resubmit their own sheet!
      Admin/CD cannot impersonate the judge or mark another judge's sheet as resubmitted.
    - Scopes grant and submission strictly to authorized championship.
    - Rejects if grant is not OPEN.
    - Preserves immutable revision (increments version).
    - Captures post-correction snapshot in grant.
    - Automatically relocks the submission and marks grant RESUBMITTED.
    - Recalculates performance composite score and timing results.
    - Emits immutable AuditLog entry.
    """
    with transaction.atomic():
        grant = CDCorrectionGrant.objects.select_for_update().filter(
            id=grant_id,
            performance__event_entry__registration__championship=championship
        ).select_related('judge_submission', 'performance').first()

        if not grant:
            raise ValidationError(f"Correction grant #{grant_id} not found in championship '{championship.name}'.")

        if grant.status != GrantStatus.OPEN:
            raise ValidationError(f"Correction grant #{grant_id} is not open for resubmission.")

        sub = grant.judge_submission

        # Security check: only the actual judge may resubmit their submission!
        if sub.judge_id != user.id:
            raise PermissionDenied(
                f"Unauthorized: Only the assigned judge ({sub.judge.full_name or sub.judge.email}) "
                f"can resubmit their corrected score sheet. CD/Admin cannot impersonate judge resubmissions."
            )

        now = timezone.now()

        # Update submission with immutable incremented version
        sub.version += 1
        sub.is_draft = False
        sub.is_submitted = True
        sub.is_locked = True
        sub.submitted_at = now

        # Recalculate raw and effective total from items
        items = sub.items.all()
        if items.exists():
            total = sum(item.effective_item_score for item in items)
            sub.raw_total = total
            sub.effective_total = total

        sub.save()

        # Build corrected snapshot
        corrected_snap = build_submission_snapshot(sub)

        # Mark grant as resubmitted
        grant.status = GrantStatus.RESUBMITTED
        grant.resubmitted_at = now
        grant.resubmitted_by = user
        grant.corrected_snapshot = corrected_snap
        grant.save(update_fields=['status', 'resubmitted_at', 'resubmitted_by', 'corrected_snapshot'])

        # Recalculate performance with authoritative calculation engine
        from scoring.services import recalculate_performance_after_correction
        recalc_result = recalculate_performance_after_correction(grant.performance)

        AuditLog.log(
            action='CORRECTION_RESUBMITTED_AND_LOCKED',
            resource_type='CDCorrectionGrant',
            resource_id=str(grant.id),
            details={
                'grant_id': grant.id,
                'performance_id': grant.performance.id,
                'attempt_id': grant.performance.attempt_id or f"ATT-{grant.performance.id}-{grant.performance.attempt_number or 1}",
                'chest_number': grant.performance.chest_number,
                'judge_role': sub.judge_role,
                'judge_id': user.id,
                'new_version': sub.version,
                'original_snapshot': grant.original_snapshot,
                'corrected_snapshot': corrected_snap,
                'recalculation_result': {
                    'timing_score': str(recalc_result.get('timing_score', '0.00')),
                    'final_score': str(recalc_result.get('final_total', '0.00')),
                }
            },
            user=user
        )

        return grant, sub

def finalize_performance_by_cd(user, performance_id, championship):
    """
    Transactional service for CD Finalization:
    - Requires active CD role on championship.
    - Scopes performance strictly to authorized championship.
    - Validates business rules before finalization:
      1. Rejects if any active/open correction grants exist for this performance.
      2. Rejects if any required judge submissions are missing or unsubmitted/in-draft.
      3. Rejects if performance is not in an admissible state.
    - Atomically sets CD_FINALIZED, stamps cd_finalized_by and cd_finalized_at.
    """
    if not user_can_grant_correction(user, championship):
        raise PermissionDenied("Only an officially assigned Competition Director (CD) on this championship can finalize performance results.")

    with transaction.atomic():
        perf = Performance.objects.select_for_update().filter(
            id=performance_id,
            event_entry__registration__championship=championship
        ).first()

        if not perf:
            raise ValidationError(f"Performance #{performance_id} not found in championship '{championship.name}'.")

        if perf.status == PerformanceStatus.DISQUALIFIED:
            raise ValidationError(
                f"Cannot finalize score for Chest {perf.chest_number}: Competitor is currently DISQUALIFIED "
                f"({perf.disqualification_reason or 'Official DQ'}). Reinstate first if eligible."
            )

        # 1. Check open correction grants
        open_grants_count = perf.correction_grants.filter(status=GrantStatus.OPEN).count()
        if open_grants_count > 0:
            raise ValidationError(f"Cannot finalize Performance for Chest {perf.chest_number}: {open_grants_count} correction grant(s) are still OPEN.")

        # 2. Check for incomplete or draft judge submissions
        submissions = perf.submissions.all()
        if not submissions.exists():
            raise ValidationError(f"Cannot finalize Performance for Chest {perf.chest_number}: No judge submissions recorded.")

        incomplete_submissions = submissions.filter(models.Q(is_draft=True) | models.Q(is_submitted=False) | models.Q(is_locked=False))
        if incomplete_submissions.exists():
            roles = [s.get_judge_role_display() for s in incomplete_submissions]
            raise ValidationError(f"Cannot finalize Performance for Chest {perf.chest_number}: Incomplete/unlocked submissions present for: {', '.join(roles)}.")

        now = timezone.now()
        perf.status = PerformanceStatus.CD_FINALIZED
        perf.cd_finalized_by = user
        perf.cd_finalized_at = now

        # Recalculate with authoritative scoring calculation engine
        from scoring.services import recalculate_performance_after_correction
        recalc_res = recalculate_performance_after_correction(perf)
        perf.final_score = recalc_res.get('final_total', perf.provisional_score or Decimal('0.000'))

        perf.save(update_fields=['status', 'cd_finalized_by', 'cd_finalized_at', 'final_score', 'calculation_data'])

        return perf
