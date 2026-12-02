from decimal import Decimal
from typing import Any, Dict, Optional

from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction
from django.utils import timezone


def serialize_dq_record(dq) -> Optional[Dict[str, Any]]:
    """Serializes a DisqualificationRecord into a JSON-safe dictionary for APIs and templates."""
    if not dq:
        return None
    ee = dq.event_entry
    athlete_name = ee.display_names if ee else ''
    return {
        'id': dq.id,
        'performance_id': dq.performance_id,
        'event_entry_id': dq.event_entry_id,
        'championship_id': dq.championship_id,
        'event': dq.event_config.get_event_type_display() if dq.event_config else '',
        'event_type': dq.event_config.event_type if dq.event_config else '',
        'age_category': dq.age_category.name if dq.age_category else '',
        'round_type': dq.round_type,
        'chest_number': dq.chest_number,
        'athlete_name': athlete_name,
        'reason': dq.reason,
        'rule_reference': dq.rule_reference,
        'source': dq.source,
        'source_display': dq.get_source_display(),
        'is_automatic': dq.source == 'AUTOMATIC_TIME_JUDGE',
        'disqualified_by_id': dq.disqualified_by_id,
        'actor_name': dq.actor_name_snapshot,
        'actor_role': dq.actor_role_snapshot,
        'disqualified_at': dq.disqualified_at.isoformat() if dq.disqualified_at else None,
        'status': dq.status,
        'status_display': dq.get_status_display(),
        'is_active': dq.is_active,
        'reinstated_by_id': dq.reinstated_by_id,
        'reinstated_by_name': dq.reinstated_by_name_snapshot,
        'reinstated_by_role': dq.reinstated_by_role_snapshot,
        'reinstatement_reason': dq.reinstatement_reason,
        'reinstated_at': dq.reinstated_at.isoformat() if dq.reinstated_at else None,
        'metadata': dq.metadata or {},
    }


def _actor_display_name(user) -> str:
    if not user:
        return 'Automatic Time Judge'
    return (getattr(user, 'full_name', '') or '').strip() or (getattr(user, 'email', '') or '').strip() or f'User #{user.id}'


def _resolve_master_roll_entries(perf):
    from competition.models import MasterRollEntry
    return MasterRollEntry.objects.filter(
        event_entry=perf.event_entry,
        master_roll__championship=perf.event_entry.registration.championship,
        master_roll__round_type=perf.round_type,
    )


def apply_disqualification(
    performance,
    reason: str,
    source: str,
    acting_user=None,
    acting_role: Optional[str] = None,
    is_automatic: bool = False,
    rule_reference: str = '',
    metadata: Optional[Dict[str, Any]] = None,
    ip_address: Optional[str] = None,
    check_permission: bool = True,
) -> Dict[str, Any]:
    """
    Central backend Disqualification Service for Evaluator, Chief Judge, and Automatic Time Judge.
    - Enforces authentication & panel/event authorization for manual actions.
    - Rejects empty / whitespace-only reasons.
    - Uses atomic transaction + row lock + conditional unique constraint to prevent duplicate active records.
    - Updates Performance status & calculation_data while preserving all previous JudgeSubmissions & scores.
    - Emits permanent AuditLog record.
    """
    from .models import (
        Performance,
        PerformanceStatus,
        DisqualificationRecord,
        DisqualificationSource,
        DisqualificationStatus,
    )
    from accounts.permissions import user_can_disqualify_performance
    from audit.models import AuditLog

    clean_reason = (reason or '').strip()
    if not clean_reason:
        return {'status': 'error', 'http_status': 400, 'message': 'A mandatory disqualification reason is required.'}

    if source not in DisqualificationSource.values:
        return {'status': 'error', 'http_status': 400, 'message': f'Invalid disqualification source: {source}'}

    if not performance or not getattr(performance, 'id', None):
        return {'status': 'error', 'http_status': 404, 'message': 'Performance entry not found.'}

    # Authoritative server-side permission validation (never trust frontend-supplied user/role)
    resolved_role = acting_role
    if not is_automatic and check_permission:
        if not acting_user or not acting_user.is_authenticated:
            raise PermissionDenied('Authentication is required to disqualify an athlete.')
        req_source_hint = source if source in (DisqualificationSource.EVALUATOR, DisqualificationSource.CHIEF_JUDGE) else None
        allowed, resolved_role = user_can_disqualify_performance(acting_user, performance, requested_source=req_source_hint)
        if not allowed:
            AuditLog.log(
                action='SECURITY_UNAUTHORIZED_DISQUALIFY',
                resource_type='Performance',
                resource_id=str(performance.id),
                details={
                    'user_id': getattr(acting_user, 'id', None),
                    'requested_source': source,
                },
                user=acting_user,
                ip_address=ip_address,
            )
            raise PermissionDenied('You are not authorized to disqualify this athlete/pair on this panel.')

    if is_automatic and not resolved_role:
        resolved_role = 'AUTOMATIC_TIME_JUDGE'

    if is_automatic:
        actor_name = 'Automatic Time Judge'
        db_user = None
    else:
        actor_name = _actor_display_name(acting_user)
        db_user = acting_user

    try:
        with transaction.atomic():
            perf = Performance.objects.select_for_update().get(id=performance.id)
            # Load related entry metadata separately (nullable FKs cannot be combined with FOR UPDATE in PostgreSQL)
            ee = perf.event_entry
            _ = ee.registration.championship
            _ = ee.registration.athlete
            _ = ee.event_config
            _ = ee.age_category

            if perf.status == PerformanceStatus.DISQUALIFIED or DisqualificationRecord.objects.filter(
                performance=perf, is_active=True
            ).exists():
                existing = DisqualificationRecord.objects.filter(performance=perf, is_active=True).first()
                return {
                    'status': 'already_disqualified',
                    'http_status': 409,
                    'message': 'Athlete/Pair is already marked DISQUALIFIED.',
                    'record': serialize_dq_record(existing),
                }

            ee = perf.event_entry
            champ = ee.registration.championship
            prev_status = perf.status

            # Capture MasterRollEntry previous attendance status if present and mark DISQUALIFIED
            roll_entries = list(_resolve_master_roll_entries(perf))
            prev_attendance = roll_entries[0].attendance_status if roll_entries else 'PRESENT'
            meta_payload = dict(metadata or {})
            meta_payload['previous_attendance_status'] = prev_attendance
            meta_payload['athlete_names'] = ee.display_names
            meta_payload['is_pair'] = ee.is_pair

            dq_obj = DisqualificationRecord.objects.create(
                performance=perf,
                event_entry=ee,
                championship=champ,
                event_config=ee.event_config,
                age_category=ee.age_category,
                round_type=perf.round_type,
                chest_number=ee.chest_number or '',
                reason=clean_reason,
                rule_reference=rule_reference or '',
                source=source,
                disqualified_by=db_user,
                actor_name_snapshot=actor_name,
                actor_role_snapshot=resolved_role or source,
                previous_performance_status=prev_status,
                status=DisqualificationStatus.ACTIVE,
                is_active=True,
                metadata=meta_payload,
            )

            audit_snapshot = {
                'dq_record_id': dq_obj.id,
                'type': 'AUTOMATIC' if is_automatic else 'MANUAL',
                'source': source,
                'source_display': dq_obj.get_source_display(),
                'reason': clean_reason,
                'rule_reference': rule_reference or '',
                'applied_by_id': getattr(db_user, 'id', None),
                'applied_by': actor_name,
                'applied_role': resolved_role or source,
                'applied_at': dq_obj.disqualified_at.isoformat() if dq_obj.disqualified_at else timezone.now().isoformat(),
                'previous_status': prev_status,
                'event_type': ee.event_config.event_type if ee.event_config else '',
                'chest_number': ee.chest_number or '',
                'event_entry_id': ee.id,
            }

            calc_data = perf.calculation_data if isinstance(perf.calculation_data, dict) else {}
            dq_history = list(calc_data.get('disqualification_history', []))
            dq_history.append(audit_snapshot)
            calc_data['disqualification_audit'] = audit_snapshot
            calc_data['disqualification_history'] = dq_history

            perf.status = PerformanceStatus.DISQUALIFIED
            perf.disqualification_reason = clean_reason
            perf.final_score = Decimal('0.000')
            perf.rank = None
            perf.calculation_data = calc_data
            perf.save(update_fields=['status', 'disqualification_reason', 'final_score', 'rank', 'calculation_data'])

            # Sync MasterRollEntry attendance status for Stage Manager visibility
            for re_obj in roll_entries:
                re_obj.attendance_status = 'DISQUALIFIED'
                re_obj.disqualification_reason = clean_reason
                re_obj.dq_type = 'SPORTING'
                re_obj.dq_authorized_by = f"{actor_name} ({resolved_role or source})"
                re_obj.disqualified_by = db_user
                re_obj.disqualified_at = dq_obj.disqualified_at or timezone.now()
                re_obj.save(update_fields=[
                    'attendance_status', 'disqualification_reason', 'dq_type',
                    'dq_authorized_by', 'disqualified_by', 'disqualified_at'
                ])

            AuditLog.log(
                action='PERFORMANCE_DISQUALIFIED',
                resource_type='Performance',
                resource_id=str(perf.id),
                details=audit_snapshot,
                user=acting_user if (acting_user and getattr(acting_user, 'is_authenticated', False)) else None,
                ip_address=ip_address,
            )

            # Refresh in-memory passed performance instance
            performance.status = perf.status
            performance.disqualification_reason = perf.disqualification_reason
            performance.final_score = perf.final_score
            performance.rank = perf.rank
            performance.calculation_data = perf.calculation_data

            return {
                'status': 'success',
                'http_status': 200,
                'message': f"Chest {ee.chest_number or ee.id} marked DISQUALIFIED: {clean_reason}",
                'record': serialize_dq_record(dq_obj),
                'dq_obj': dq_obj,
            }
    except IntegrityError:
        existing = DisqualificationRecord.objects.filter(performance_id=performance.id, is_active=True).first()
        return {
            'status': 'already_disqualified',
            'http_status': 409,
            'message': 'Athlete/Pair is already marked DISQUALIFIED.',
            'record': serialize_dq_record(existing),
        }


def reinstate_disqualification(
    performance,
    reason: str,
    acting_user,
    acting_role: Optional[str] = None,
    ip_address: Optional[str] = None,
    check_permission: bool = True,
) -> Dict[str, Any]:
    """
    Central backend Reinstatement Service.
    - Strictly checks user_can_reinstate_performance (NOT automatically granted to every Evaluator or Chief Judge).
    - Requires mandatory non-empty, non-whitespace reason.
    - Never deletes original DisqualificationRecord; updates status to REINSTATED while preserving all original fields.
    - Restores Performance progression status without inventing scores.
    - Emits permanent AuditLog entry.
    """
    from .models import (
        Performance,
        PerformanceStatus,
        DisqualificationRecord,
        DisqualificationStatus,
    )
    from accounts.permissions import user_can_reinstate_performance
    from audit.models import AuditLog

    clean_reason = (reason or '').strip()
    if not clean_reason:
        return {'status': 'error', 'http_status': 400, 'message': 'A mandatory reinstatement reason is required.'}

    if not performance or not getattr(performance, 'id', None):
        return {'status': 'error', 'http_status': 404, 'message': 'Performance entry not found.'}

    resolved_role = acting_role
    if check_permission:
        if not acting_user or not acting_user.is_authenticated:
            raise PermissionDenied('Authentication is required to reinstate a disqualified athlete.')
        allowed, resolved_role = user_can_reinstate_performance(acting_user, performance)
        if not allowed:
            AuditLog.log(
                action='SECURITY_UNAUTHORIZED_REINSTATE',
                resource_type='Performance',
                resource_id=str(performance.id),
                details={'user_id': getattr(acting_user, 'id', None)},
                user=acting_user,
                ip_address=ip_address,
            )
            raise PermissionDenied('You do not have permission to reinstate a disqualified athlete.')

    actor_name = _actor_display_name(acting_user)

    with transaction.atomic():
        perf = Performance.objects.select_for_update().get(id=performance.id)
        _ = perf.event_entry.registration.championship
        _ = perf.event_entry.event_config
        _ = perf.event_entry.age_category

        if perf.status != PerformanceStatus.DISQUALIFIED:
            return {
                'status': 'not_disqualified',
                'http_status': 400,
                'message': 'Competitor is not currently disqualified.',
            }

        dq_obj = DisqualificationRecord.objects.select_for_update().filter(
            performance=perf, is_active=True
        ).order_by('-disqualified_at').first()

        now = timezone.now()
        prev_status = perf.status

        # Determine restored competition progression status cleanly without inventing scores
        if dq_obj and dq_obj.previous_performance_status in (
            PerformanceStatus.PENDING,
            PerformanceStatus.IN_PROGRESS,
            PerformanceStatus.SUBMITTED,
            PerformanceStatus.CHIEF_REVIEWED,
        ):
            restored_status = dq_obj.previous_performance_status
        elif perf.chief_approved_by_id:
            restored_status = PerformanceStatus.CHIEF_REVIEWED
        elif perf.submissions.filter(is_submitted=True).exists():
            restored_status = PerformanceStatus.SUBMITTED
        else:
            restored_status = PerformanceStatus.IN_PROGRESS

        orig_reason = dq_obj.reason if dq_obj else (perf.disqualification_reason or 'Disqualification')

        if dq_obj:
            dq_obj.status = DisqualificationStatus.REINSTATED
            dq_obj.is_active = False
            dq_obj.reinstated_by = acting_user
            dq_obj.reinstated_by_name_snapshot = actor_name
            dq_obj.reinstated_by_role_snapshot = resolved_role or 'AUTHORIZED'
            dq_obj.reinstatement_reason = clean_reason
            dq_obj.reinstated_at = now
            dq_obj.save(update_fields=[
                'status', 'is_active', 'reinstated_by', 'reinstated_by_name_snapshot',
                'reinstated_by_role_snapshot', 'reinstatement_reason', 'reinstated_at'
            ])

        reinst_entry = {
            'dq_record_id': dq_obj.id if dq_obj else None,
            'original_reason': orig_reason,
            'removed_by_id': getattr(acting_user, 'id', None),
            'removed_by': actor_name,
            'removed_role': resolved_role or 'AUTHORIZED',
            'removal_reason': clean_reason,
            'removed_at': now.isoformat(),
            'previous_status': prev_status,
            'new_status': restored_status,
        }

        calc_data = perf.calculation_data if isinstance(perf.calculation_data, dict) else {}
        history = list(calc_data.get('reinstatement_history', []))
        history.append(reinst_entry)
        calc_data['reinstatement_history'] = history
        calc_data['reinstated'] = True
        calc_data['latest_reinstatement'] = reinst_entry

        perf.status = restored_status
        perf.final_score = None
        perf.rank = None
        perf.calculation_data = calc_data
        perf.save(update_fields=['status', 'final_score', 'rank', 'calculation_data'])

        # Restore MasterRollEntry operational state if it was set to DISQUALIFIED
        prev_att = (dq_obj.metadata or {}).get('previous_attendance_status', 'PRESENT') if dq_obj else 'PRESENT'
        if prev_att == 'DISQUALIFIED':
            prev_att = 'PRESENT'
        for re_obj in _resolve_master_roll_entries(perf):
            if re_obj.attendance_status == 'DISQUALIFIED':
                re_obj.attendance_status = prev_att
                re_obj.save(update_fields=['attendance_status'])

        AuditLog.log(
            action='PERFORMANCE_REINSTATED',
            resource_type='Performance',
            resource_id=str(perf.id),
            details=reinst_entry,
            user=acting_user,
            ip_address=ip_address,
        )

        # Refresh caller reference
        performance.status = perf.status
        performance.final_score = perf.final_score
        performance.rank = perf.rank
        performance.calculation_data = perf.calculation_data

        return {
            'status': 'success',
            'http_status': 200,
            'message': f"Competitor {perf.event_entry.chest_number or perf.id} REINSTATED: {clean_reason}",
            'record': serialize_dq_record(dq_obj) if dq_obj else reinst_entry,
            'dq_obj': dq_obj,
        }


def evaluate_automatic_time_disqualification(
    performance,
    triggered_by_user=None,
    ip_address: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Evaluates Yogasana Bharat COP automatic performance-time disqualification
    for Music events ONLY:
    - ARTISTIC_SINGLE
    - ARTISTIC_PAIR
    - RHYTHMIC_PAIR
    Does NOT apply to TRADITIONAL.

    Rules:
    - 180s: Maximum normal time
    - 181-189s: 0.5-mark deduction per additional second
    - 190s: Overtime penalty; NO automatic disqualification
    - 191s or more (> 190s): Automatic disqualification ("Exceeded permitted performance time", source AUTOMATIC_TIME_JUDGE)
    """
    from .models import JudgeSubmission, DisqualificationRecord, DisqualificationSource, DisqualificationStatus, PerformanceStatus
    from .services import reconcile_music_timing, OVERTIME_DISQUALIFICATION_THRESHOLD
    from accounts.permissions import _matching_panels_for_performance

    if not performance or not performance.event_entry or not performance.event_entry.event_config:
        return {'triggered': False, 'reason': 'Missing event configuration'}

    ev_type = (performance.event_entry.event_config.event_type or '').upper()
    if ev_type not in ('ARTISTIC_SINGLE', 'ARTISTIC_PAIR', 'RHYTHMIC_PAIR'):
        return {'triggered': False, 'reason': 'Not a music discipline'}

    t1 = JudgeSubmission.objects.filter(performance=performance, judge_role='TIME_JUDGE').first()
    t2 = JudgeSubmission.objects.filter(performance=performance, judge_role='TIME_JUDGE_2').first()

    panel = _matching_panels_for_performance(performance).first()
    expects_two_judges = bool((panel and panel.time_judge_2_id) or (t1 and t2))

    if expects_two_judges:
        if not (t1 and t1.is_submitted and t2 and t2.is_submitted):
            return {'triggered': False, 'reason': 'Awaiting confirmation from both Time Judges (T1 & T2)'}
        t1_holds = [itm.hold_duration_seconds for itm in t1.items.all().order_by('sequence_order')]
        t2_holds = [itm.hold_duration_seconds for itm in t2.items.all().order_by('sequence_order')]
        t1_tw = t1.raw_total or Decimal('0.00')
        t2_tw = t2.raw_total or Decimal('0.00')
    else:
        sole = t1 if (t1 and t1.is_submitted) else (t2 if (t2 and t2.is_submitted) else None)
        if not sole:
            return {'triggered': False, 'reason': 'Time Judge submission not yet confirmed'}
        holds = [itm.hold_duration_seconds for itm in sole.items.all().order_by('sequence_order')]
        t1_holds = holds
        t2_holds = holds
        t1_tw = sole.raw_total or Decimal('0.00')
        t2_tw = t1_tw

    reconciled = reconcile_music_timing(t1_tw, t2_tw, t1_holds, t2_holds)
    reconciled_tw_int = int(reconciled.get('reconciled_tw_seconds', 0))

    if reconciled_tw_int <= OVERTIME_DISQUALIFICATION_THRESHOLD:
        return {
            'triggered': False,
            'reconciled_tw_seconds': reconciled_tw_int,
            'overtime_deduction': reconciled.get('overtime_deduction'),
        }

    # Prevent duplicate active DQ
    if performance.status == PerformanceStatus.DISQUALIFIED or DisqualificationRecord.objects.filter(
        performance=performance, is_active=True
    ).exists():
        return {'triggered': False, 'already_disqualified': True, 'reconciled_tw_seconds': reconciled_tw_int}

    # Respect prior reinstatement for the exact same confirmed time reading (so reinstatement is not immediately overwritten)
    prior_reinstated = DisqualificationRecord.objects.filter(
        performance=performance,
        source=DisqualificationSource.AUTOMATIC_TIME_JUDGE,
        status=DisqualificationStatus.REINSTATED,
    ).order_by('-disqualified_at').first()
    if prior_reinstated:
        p_meta = prior_reinstated.metadata or {}
        if (
            p_meta.get('t1_tw_seconds') == reconciled.get('t1_tw_seconds')
            and p_meta.get('t2_tw_seconds') == reconciled.get('t2_tw_seconds')
            and p_meta.get('reconciled_tw_seconds') == reconciled_tw_int
        ):
            return {'triggered': False, 'previously_reinstated': True, 'reconciled_tw_seconds': reconciled_tw_int}

    res = apply_disqualification(
        performance=performance,
        reason='Exceeded permitted performance time',
        source=DisqualificationSource.AUTOMATIC_TIME_JUDGE,
        acting_user=None,
        acting_role='AUTOMATIC_TIME_JUDGE',
        is_automatic=True,
        rule_reference='COP 2025-26: Music routine duration >= 191s (> 190s threshold)',
        metadata={
            't1_tw_seconds': reconciled.get('t1_tw_seconds'),
            't2_tw_seconds': reconciled.get('t2_tw_seconds'),
            'reconciled_tw_seconds': reconciled_tw_int,
            'overtime_seconds': reconciled.get('overtime_seconds'),
            'triggered_by_user_id': getattr(triggered_by_user, 'id', None),
        },
        ip_address=ip_address,
        check_permission=False,
    )
    return {
        'triggered': res.get('status') == 'success',
        'reconciled_tw_seconds': reconciled_tw_int,
        'result': res,
    }
