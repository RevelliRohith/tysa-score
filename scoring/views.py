import datetime
import json
from decimal import Decimal, ROUND_HALF_UP
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.http import HttpResponse, JsonResponse
from django.utils import timezone
from django.db import transaction
from django.db.models import Q
from .models import (
    Performance, PerformanceStatus, JudgeSubmission, AsanaScoreItem,
    PerformanceArtistryScore, EvaluatorIncident, IncidentType,
    DisqualificationRecord, DisqualificationSource,
)
from .services import (
    calculate_performance_score,
    calculate_traditional_timing_contribution,
    calculate_tw_marks,
    quantize_score,
    calculate_artistic_pair_item,
    calculate_rhythmic_pair_item,
    build_time_judge_review,
    get_time_violation_map,
    calculate_cop_evaluator_penalty,
    apply_disqualification,
    reinstate_disqualification,
    evaluate_automatic_time_disqualification,
    serialize_dq_record,
)
from competition.models import (
    StageBatch, JudgePanel, MasterRoll, MasterRollEntry, MasterRollStatus,
    EvaluatorAsanaVerification, EvaluatorVerificationStatus
)
from registrations.models import EventEntry, AsanaSequenceItem
from catalogue.models import Asana
from accounts.models import RoleChoices, ScopedRole
from accounts.permissions import (
    role_required, get_active_championship, is_system_admin, get_user_assigned_seats,
    user_can_disqualify_performance, user_can_reinstate_performance,
)
from audit.models import AuditLog


def _check_performance_disqualified_guard(perf, is_ajax=False, request=None):
    """Returns a 403/redirect response if perf is actively DISQUALIFIED, preventing further normal scoring."""
    if perf and perf.status == PerformanceStatus.DISQUALIFIED:
        msg = (
            f"Competitor {perf.chest_number or perf.id} is DISQUALIFIED "
            f"({perf.disqualification_reason or 'Official DQ'}). Further normal scoring is locked."
        )
        if is_ajax:
            return JsonResponse({'status': 'error', 'is_disqualified': True, 'message': msg}, status=403)
        if request is not None:
            messages.error(request, msg)
            return redirect(request.get_full_path())
    return None

def get_traditional_compulsory_count(round_type: str) -> int:
    """
    Traditional Yogasana compulsory asana count:
    - Quarter-Final (Preliminary): 5 Compulsory (Items 1-5), 2 Optional (Items 6-7)
    - Semi-Final: 5 Compulsory (Items 1-5), 2 Optional (Items 6-7)
    - Final: 4 Compulsory (Items 1-4), 3 Optional (Items 5-7)
    """
    rt = (round_type or '').upper()
    if 'FINAL' in rt and 'SEMI' not in rt and 'QUARTER' not in rt:
        return 4
    return 5

def resolve_asana_compulsory_and_bv(entry, round_type, seq_num, pose_seq=None):
    if pose_seq is None and entry:
        pose_seq = AsanaSequenceItem.objects.filter(event_entry=entry, sequence_order=seq_num, round_type=round_type).first()
        if not pose_seq:
            pose_seq = AsanaSequenceItem.objects.filter(event_entry=entry, sequence_order=seq_num).first()

    cfg = getattr(entry, 'event_config', None)
    is_traditional = bool(cfg and 'TRADITIONAL' in getattr(cfg, 'event_type', '').upper())

    if is_traditional:
        comp_count = get_traditional_compulsory_count(round_type)
        is_comp = (seq_num <= comp_count)
    elif pose_seq and hasattr(pose_seq, 'is_compulsory') and pose_seq.is_compulsory is not None:
        is_comp = pose_seq.is_compulsory
    else:
        is_comp = False

    if is_comp:
        bv = Decimal('1.00')
    elif pose_seq and pose_seq.declared_bv:
        bv = pose_seq.declared_bv
    else:
        bv = Decimal('0.80')

    return is_comp, bv

def get_traditional_target_hold(round_type: str, is_compulsory: bool) -> Decimal:
    """
    Returns the target hold duration for Traditional Yogasana:
    - Quarter-Final / Preliminary Compulsory: 60 seconds
    - Semi-Final Compulsory: 45 seconds
    - Final Compulsory: 30 seconds
    - Optional Asanas (all rounds): 15 seconds
    """
    if not is_compulsory:
        return Decimal('15.00')

    rt = (round_type or '').upper()
    if 'FINAL' in rt and 'SEMI' not in rt:
        return Decimal('30.00')
    elif 'SEMI' in rt:
        return Decimal('45.00')
    else:
        # Quarter-final / Preliminary
        return Decimal('60.00')

def get_upcoming_athletes_in_queue(panel, exclude_entries=None):
    """
    Finds the upcoming athletes in the Master Roll for the panel who are present
    and have not yet completed on stage.
    """
    if not panel:
        return []
    try:
        from competition.models import MasterRoll, MasterRollEntry
        from scoring.models import Performance, PerformanceStatus

        roll = MasterRoll.objects.filter(
            championship=panel.championship,
            event_config=panel.event_config,
            age_category=panel.age_category,
            gender=panel.gender,
            round_type=panel.round_type
        ).first()
        if not roll:
            return []

        completed_entry_ids = set(Performance.objects.filter(
            event_entry__registration__championship=panel.championship,
            status__in=[PerformanceStatus.COMPLETED, PerformanceStatus.PROVISIONAL_RELEASED, PerformanceStatus.OFFICIAL_FINAL]
        ).values_list('event_entry_id', flat=True))

        q = MasterRollEntry.objects.filter(
            master_roll=roll,
            attendance_status='PRESENT'
        ).exclude(event_entry_id__in=completed_entry_ids)

        if exclude_entries:
            exclude_ids = [e.id if hasattr(e, 'id') else e for e in exclude_entries]
            q = q.exclude(event_entry_id__in=exclude_ids)

        return [m.event_entry for m in q.select_related('event_entry__registration__athlete', 'event_entry__registration__district')[:5]]
    except Exception:
        return []


def get_judge_panel_and_batch(request, seat_fields=None, round_type=None, event_type=None, judge_role=None):
    """
    Resolves the judge's assigned panel, seat label, and active pushed StageBatch.
    Returns: (panel, seat_label, batch_or_response)
    If no panel assigned: returns (None, None, HttpResponse to no_panel_assigned)
    If no pushed active batch: returns (panel, seat_label, HttpResponse to waiting_for_push)
    If current active batch is already submitted by this judge and next batch not yet pushed by Stage Manager:
        returns (panel, seat_label, HttpResponse to waiting_for_push with next athletes preview)
    If active batch ready for scoring: returns (panel, seat_label, batch)
    """
    championship = get_active_championship(request)
    panel_id = request.GET.get('panel_id')
    current_panel = None
    seat_label = None

    is_admin_or_cd = is_system_admin(request.user) or ScopedRole.objects.filter(
        user=request.user, championship=championship, role=RoleChoices.CD
    ).exists()

    if not is_admin_or_cd:
        # Non-admin / Non-CD MUST be assigned to an active panel
        assigned_seats = get_user_assigned_seats(request.user, championship=championship, is_active_only=True)
        if seat_fields:
            # Filter seats matching the requested seat_fields
            assigned_seats = [s for s in assigned_seats if any(f.startswith(s['role_group'].lower().replace('_judge', '')) or f == s['seat_code'].lower() for f in seat_fields)]
        
        if not assigned_seats:
            AuditLog.log(
                action='SECURITY_UNASSIGNED_PANEL_ACCESS',
                resource_type='JudgePanel',
                resource_id=panel_id or '',
                details={'path': request.path, 'user_id': request.user.id, 'reason': 'User has no assigned seat on any panel for this view'},
                user=request.user,
                ip_address=request.META.get('REMOTE_ADDR')
            )
            return None, None, render(request, '403.html', {
                'message': "Access Denied: You are not assigned to an active judge seat on this panel or desk.",
                'current_role': 'Unassigned Seat',
            }, status=403)

        if panel_id:
            # Verify the user is actually assigned to this requested panel
            matched_seat = next((s for s in assigned_seats if str(s['panel'].id) == str(panel_id)), None)
            if not matched_seat:
                AuditLog.log(
                    action='SECURITY_TAMPERED_PANEL_ID',
                    resource_type='JudgePanel',
                    resource_id=panel_id,
                    details={'path': request.path, 'attempted_panel_id': panel_id, 'user_id': request.user.id},
                    user=request.user,
                    ip_address=request.META.get('REMOTE_ADDR')
                )
                return None, None, render(request, '403.html', {
                    'message': f"Access Denied: You are not assigned to Panel #{panel_id}. You may only access your dedicated assigned panel.",
                    'current_role': 'Cross-Panel Access Blocked',
                }, status=403)
            current_panel = matched_seat['panel']
            seat_label = matched_seat['seat_label']
        else:
            # Default to the user's first assigned panel
            current_panel = assigned_seats[0]['panel']
            seat_label = assigned_seats[0]['seat_label']
    else:
        # Admin / CD preview
        if panel_id:
            current_panel = JudgePanel.objects.filter(id=panel_id, championship=championship, is_active=True).first()
        if not current_panel:
            panels = JudgePanel.objects.filter(championship=championship, is_active=True, is_closed=False)
            if event_type:
                panels = panels.filter(event_config__event_type__icontains=event_type)
            if round_type:
                panels = panels.filter(round_type=round_type)
            current_panel = panels.first()
        seat_label = 'Preview (CD/Admin)'

    if not current_panel:
        return None, None, render(request, 'scoring/no_panel_assigned.html', {'championship': championship})

    if not seat_label:
        for f in (seat_fields or JudgePanel.SEAT_FIELDS):
            if getattr(current_panel, f"{f}_id", None) == request.user.id:
                seat_label = JudgePanel.SEAT_LABELS.get(f, 'Judge')
                break
        if not seat_label:
            seat_label = 'Assigned Official'

    effective_role = judge_role
    if not effective_role or effective_role in ['TIME_JUDGE', 'ARTISTRY_JUDGE']:
        lbl_upper = (seat_label or '').upper()
        if 'D1' in lbl_upper: effective_role = 'D1_JUDGE'
        elif 'D2' in lbl_upper: effective_role = 'D2_JUDGE'
        elif 'D3' in lbl_upper: effective_role = 'D3_JUDGE'
        elif 'D4' in lbl_upper: effective_role = 'D4_JUDGE'
        elif 'D5' in lbl_upper: effective_role = 'D5_JUDGE'
        elif 'TIME' in lbl_upper:
            effective_role = 'TIME_JUDGE_2' if ('2' in lbl_upper or 'TWO' in lbl_upper) else 'TIME_JUDGE'
        elif 'EVAL' in lbl_upper: effective_role = 'EVALUATOR'
        elif 'ARTISTRY' in lbl_upper:
            effective_role = 'ARTISTRY_JUDGE_2' if ('2' in lbl_upper or 'TWO' in lbl_upper) else 'ARTISTRY_JUDGE'
        elif 'CHIEF' in lbl_upper: effective_role = 'CHIEF_JUDGE'

    batch = StageBatch.objects.filter(panel=current_panel, status='ACTIVE').first()
    if not batch and request.GET.get('review') == '1':
        batch = StageBatch.objects.filter(panel=current_panel).order_by('-id').first()
    if not batch or batch.entries.count() == 0:
        next_athletes = get_upcoming_athletes_in_queue(current_panel)
        return current_panel, seat_label, render(request, 'scoring/waiting_for_push.html', {
            'panel': current_panel,
            'seat_label': seat_label,
            'championship': championship,
            'next_athletes': next_athletes,
            'has_submitted_previous': False,
        })

    # Check if current judge has already submitted the current active batch
    is_review = (request.GET.get('review') == '1')
    if not is_review and effective_role:
        entries = batch.entries.all()
        subs = JudgeSubmission.objects.filter(
            performance__event_entry__in=entries,
            performance__round_type=current_panel.round_type,
            judge_role=effective_role
        )
        if subs.exists() and subs.filter(is_submitted=False).count() == 0:
            sub_entry_ids = set(subs.filter(is_submitted=True).values_list('performance__event_entry_id', flat=True))
            batch_entry_ids = set(entries.values_list('id', flat=True))
            if batch_entry_ids.issubset(sub_entry_ids) and batch_entry_ids:
                next_athletes = get_upcoming_athletes_in_queue(current_panel, exclude_entries=entries)
                return current_panel, seat_label, render(request, 'scoring/waiting_for_push.html', {
                    'panel': current_panel,
                    'seat_label': seat_label,
                    'championship': championship,
                    'batch': batch,
                    'next_athletes': next_athletes,
                    'has_submitted_previous': True,
                    'submitted_batch_number': batch.batch_number,
                })

    return current_panel, seat_label, batch

def snap_to_quarter_point(val: Decimal) -> Decimal:
    """
    Enforces scoring input strictly in multiples of 0.25 (e.g. 2.00, 2.25, 2.50, 2.75, 3.00).
    """
    return (val * 4).quantize(Decimal('1'), rounding=ROUND_HALF_UP) / Decimal('4.00')

def is_quarter_point(val: Decimal) -> bool:
    """
    Returns True if val is strictly a multiple of 0.25.
    """
    try:
        dec = Decimal(str(val))
        return (dec * Decimal('4')) % Decimal('1') == Decimal('0')
    except Exception:
        return False

@role_required(RoleChoices.ADMIN, RoleChoices.D_JUDGE, RoleChoices.CD, 'APPROVED_JUDGE')
def scoring_traditional_d(request):
    """
    Implements 17_Traditional_D_Judge.png:
    Traditional earlier-round batch: 1 to 5 athlete cards shown together.
    Each card: Chest number only, actual asana code/name/photo, posture input (max 6.0),
    stability input (max 2.0), read-only timing contribution, item total.
    7 items asana-wise submission workflow.
    """
    current_panel, seat_label, batch_or_resp = get_judge_panel_and_batch(
        request,
        seat_fields=['d1_judge', 'd2_judge', 'd3_judge', 'd4_judge', 'd5_judge', 'chief_judge'],
        event_type='TRADITIONAL',
        round_type='PRELIMINARY'
    )
    if isinstance(batch_or_resp, HttpResponse):
        return batch_or_resp

    batch = batch_or_resp
    entries = batch.entries.all()
    total_items = 7
    current_asana_seq = int(request.GET.get('seq', 1))
    if current_asana_seq < 1:
        current_asana_seq = 1
    if current_asana_seq > total_items:
        current_asana_seq = total_items

    round_type = current_panel.round_type if current_panel else 'PRELIMINARY'
    is_admin_or_cd = is_system_admin(request.user) or ScopedRole.objects.filter(
        user=request.user, championship=get_active_championship(request), role=RoleChoices.CD
    ).exists()

    if not is_admin_or_cd and current_panel:
        user_seat = next((s for s in get_user_assigned_seats(request.user, is_active_only=True) if s['panel'].id == current_panel.id and s['role_group'] == 'D_JUDGE'), None)
        if user_seat:
            judge_role = user_seat['seat_code']
            seat_label = user_seat['seat_label']
        else:
            return render(request, '403.html', {'message': "Access Denied: You do not hold an assigned D Judge seat on this panel."}, status=403)
    else:
        judge_role = seat_label.replace(' ', '_').upper()
        if judge_role not in ['D1_JUDGE', 'D2_JUDGE', 'D3_JUDGE', 'D4_JUDGE', 'D5_JUDGE']:
            judge_role = 'D1_JUDGE'

    # Optimize DB queries: get or create Performance and JudgeSubmission once per entry
    entry_subs = {}
    for e in entries:
        perf, _ = Performance.objects.get_or_create(
            event_entry=e,
            round_type=current_panel.round_type,
            defaults={'batch': batch, 'status': PerformanceStatus.IN_PROGRESS}
        )
        if perf.batch != batch:
            perf.batch = batch
            perf.save(update_fields=['batch'])
        sub, _ = JudgeSubmission.objects.get_or_create(
            performance=perf,
            judge_role=judge_role,
            version=1,
            defaults={'judge': request.user, 'is_draft': True, 'raw_total': Decimal('0.00')}
        )
        if not is_admin_or_cd and sub.judge != request.user:
            AuditLog.log(
                action='SECURITY_WORKSPACE_TAMPER',
                resource_type='JudgeSubmission',
                resource_id=sub.id,
                details={'user_id': request.user.id, 'owner_id': sub.judge_id if sub.judge else None},
                user=request.user,
                ip_address=request.META.get('REMOTE_ADDR')
            )
            return render(request, '403.html', {'message': "Access Denied: Cannot access another judge's workspace."}, status=403)
        entry_subs[e.id] = (perf, sub)

    # Bulk query locked items across all sequences for progress tabs
    sub_ids = [sub.id for perf, sub in entry_subs.values()]
    locked_items = set(AsanaScoreItem.objects.filter(
        submission_id__in=sub_ids,
        is_locked=True
    ).values_list('submission_id', 'sequence_order'))

    entry_count = len(entry_subs)
    sequence_tabs = []
    for seq_num in range(1, total_items + 1):
        seq_locked_count = sum(1 for sub_id in sub_ids if (sub_id, seq_num) in locked_items)
        sequence_tabs.append({
            'seq': seq_num,
            'is_current': seq_num == current_asana_seq,
            'is_locked': seq_locked_count == entry_count if entry_count else False,
            'is_partial': 0 < seq_locked_count < entry_count,
        })

    # Prepare submissions for current_asana_seq
    submissions = {}
    is_current_seq_locked = True if entries.exists() else False

    for e in entries:
        perf, sub = entry_subs[e.id]
        item, _ = AsanaScoreItem.objects.get_or_create(
            submission=sub,
            sequence_order=current_asana_seq,
            defaults={
                'posture_score': None,
                'stability_score': None,
                'timing_contribution': Decimal('0.00'),
                'effective_item_score': Decimal('0.00'),
                'is_draft': True,
                'is_locked': False
            }
        )
        if not item.is_locked:
            is_current_seq_locked = False

        pose_seq = AsanaSequenceItem.objects.filter(event_entry=e, sequence_order=current_asana_seq, round_type=round_type).first()
        if not pose_seq:
            pose_seq = AsanaSequenceItem.objects.filter(event_entry=e, sequence_order=current_asana_seq).first()
        is_compulsory, bv_val = resolve_asana_compulsory_and_bv(e, round_type, current_asana_seq, pose_seq)

        # Check Evaluator determination: Evaluator is the sole authority on asana validity
        eval_item = AsanaScoreItem.objects.filter(
            submission__performance=perf,
            submission__judge_role='EVALUATOR',
            sequence_order=current_asana_seq
        ).first()
        is_eval_invalid = bool(eval_item and not eval_item.is_valid)
        invalid_reason = eval_item.invalid_reason if is_eval_invalid else ""

        # Time judge timing contribution (from Annexure A/B)
        time_item = AsanaScoreItem.objects.filter(
            submission__performance=perf,
            submission__judge_role='TIME_JUDGE',
            sequence_order=current_asana_seq
        ).first()
        t_contrib = time_item.timing_contribution if (time_item and time_item.timing_contribution is not None) else Decimal('2.00')

        item.base_value = bv_val
        item.timing_contribution = t_contrib
        if item.posture_score is not None and item.stability_score is not None:
            raw_calc = (item.posture_score + item.stability_score + t_contrib) * bv_val
            item.raw_item_score = raw_calc
            if is_eval_invalid:
                item.is_valid = False
                item.invalid_reason = invalid_reason or "Evaluator Confirmed Invalid Asana"
                item.effective_item_score = Decimal('0.000')
            elif t_contrib <= Decimal('0.00'):
                item.is_valid = True
                item.invalid_reason = "Hold < 75% (0.0s time): Score is 0.000"
                item.effective_item_score = Decimal('0.000')
            else:
                item.is_valid = True
                item.invalid_reason = ""
                item.effective_item_score = raw_calc
        else:
            item.raw_item_score = Decimal('0.000')
            item.effective_item_score = Decimal('0.000')
        item.save(update_fields=['base_value', 'timing_contribution', 'is_valid', 'invalid_reason', 'raw_item_score', 'effective_item_score'])

        submissions[e.id] = {
            'entry': e,
            'performance': perf,
            'submission': sub,
            'item': item,
            'pose': pose_seq,
            'declared_code': pose_seq.declared_code if pose_seq else "ASANA",
            'declared_name': pose_seq.declared_name if pose_seq else "Declared Asana",
            'image_url': (pose_seq.image_url if pose_seq and hasattr(pose_seq, 'image_url') and pose_seq.image_url else (pose_seq.declared_asana.image_url if pose_seq and getattr(pose_seq, 'declared_asana', None) and hasattr(pose_seq.declared_asana, 'image_url') else None)),
            'is_invalid': is_eval_invalid,
            'invalid_reason': invalid_reason,
            'timing_contribution': t_contrib,
            'is_compulsory': is_compulsory,
            'base_value': bv_val,
        }

    # Handle POST
    if request.method == 'POST':
        action = request.POST.get('action') # 'save_draft', 'submit_item_next', 'submit_final_batch'

        # Check if any performance in this batch is on HOLD or STOPPED
        active_perfs = Performance.objects.filter(batch=active_batch) if active_batch else []
        held_list = [p for p in active_perfs if p.status == PerformanceStatus.HELD]
        stopped_list = [p for p in active_perfs if p.status == PerformanceStatus.STOPPED_PENDING_DECISION]

        if held_list:
            messages.warning(request, "Performance is currently ON HOLD by Stage Manager. Scoring actions are temporarily paused.")
            return redirect(request.get_full_path())

        if stopped_list:
            messages.error(request, "Performance has been STOPPED by Stage Manager. Scoring desks are locked pending official decision.")
            return redirect(request.get_full_path())

        # Strict 0.25 validation for all posted scores
        invalid_quarter_found = False
        for e in entries:
            raw_p = request.POST.get(f'posture_{e.id}')
            raw_s = request.POST.get(f'stability_{e.id}')
            if raw_p is not None and raw_p.strip() != '':
                try:
                    p_dec = Decimal(str(raw_p.strip()))
                    if not is_quarter_point(p_dec):
                        invalid_quarter_found = True
                        break
                except Exception:
                    invalid_quarter_found = True
                    break
            if raw_s is not None and raw_s.strip() != '':
                try:
                    s_dec = Decimal(str(raw_s.strip()))
                    if not is_quarter_point(s_dec):
                        invalid_quarter_found = True
                        break
                except Exception:
                    invalid_quarter_found = True
                    break

        if invalid_quarter_found:
            messages.error(request, "Invalid score entered. Scores must be in exact increments of 0.25 (e.g. 5.00, 5.25, 5.50, 5.75).")
            redirect_url = f"{request.path}?seq={current_asana_seq}"
            if request.GET.get('panel_id'):
                redirect_url += f"&panel_id={request.GET.get('panel_id')}"
            return redirect(redirect_url)

        # Enforce mandatory scores when locking item / submitting final batch
        if action in ['submit_item_next', 'submit_final_batch']:
            missing_scores = False
            for e in entries:
                perf_check = Performance.objects.filter(event_entry=e, round_type=current_panel.round_type).first()
                if perf_check and perf_check.status == PerformanceStatus.DISQUALIFIED:
                    continue
                raw_p = request.POST.get(f'posture_{e.id}')
                raw_s = request.POST.get(f'stability_{e.id}')
                if raw_p is None or raw_p.strip() == '' or raw_s is None or raw_s.strip() == '':
                    missing_scores = True
                    break
            if missing_scores:
                messages.error(request, "All score fields are mandatory before submission. Please enter valid scores.")
                redirect_url = f"{request.path}?seq={current_asana_seq}"
                if request.GET.get('panel_id'):
                    redirect_url += f"&panel_id={request.GET.get('panel_id')}"
                return redirect(redirect_url)

        # Reject if all active entries in this batch are disqualified
        non_dq_entries = [
            e for e in entries
            if not Performance.objects.filter(event_entry=e, round_type=current_panel.round_type, status=PerformanceStatus.DISQUALIFIED).exists()
        ]
        if entries and not non_dq_entries:
            messages.error(request, "Cannot score: all competitors in this batch are currently DISQUALIFIED.")
            return redirect(request.get_full_path())

        for e in entries:
            sub_id = request.POST.get(f'submission_{e.id}')
            sub = None
            if sub_id:
                sub = JudgeSubmission.objects.filter(id=sub_id).first()
            if not sub:
                perf = Performance.objects.filter(event_entry=e, round_type=current_panel.round_type).first()
                if perf:
                    sub = JudgeSubmission.objects.filter(performance=perf, judge_role=judge_role, version=1).first()
            if not sub:
                continue
            if sub.performance and sub.performance.status == PerformanceStatus.DISQUALIFIED:
                # Preserve existing score records; block modifications for disqualified entries
                continue
            if request.user.is_authenticated and sub.judge != request.user and not sub.is_locked:
                sub.judge = request.user
                sub.save(update_fields=['judge'])
            item, _ = AsanaScoreItem.objects.get_or_create(submission=sub, sequence_order=current_asana_seq)

            # Judges can navigate back and edit any asana until the entire batch is completed
            pass

            raw_p = request.POST.get(f'posture_{e.id}')
            raw_s = request.POST.get(f'stability_{e.id}')
            p_val = None
            if raw_p is not None and raw_p.strip() != '':
                try:
                    p_val = min(Decimal('6.00'), max(Decimal('0.00'), Decimal(raw_p.strip())))
                except Exception:
                    p_val = None

            s_val = None
            if raw_s is not None and raw_s.strip() != '':
                try:
                    s_val = min(Decimal('2.00'), max(Decimal('0.00'), Decimal(raw_s.strip())))
                except Exception:
                    s_val = None

            eval_item = AsanaScoreItem.objects.filter(
                submission__performance=sub.performance,
                submission__judge_role='EVALUATOR',
                sequence_order=current_asana_seq
            ).first()
            is_eval_invalid = bool(eval_item and not eval_item.is_valid)
            invalid_reason = eval_item.invalid_reason if is_eval_invalid else ""

            time_item = AsanaScoreItem.objects.filter(
                submission__performance=sub.performance,
                submission__judge_role='TIME_JUDGE',
                sequence_order=current_asana_seq
            ).first()
            t_val = time_item.timing_contribution if (time_item and time_item.timing_contribution is not None) else Decimal('2.00')

            pose_seq = AsanaSequenceItem.objects.filter(event_entry=e, sequence_order=current_asana_seq, round_type=round_type).first()
            if not pose_seq:
                pose_seq = AsanaSequenceItem.objects.filter(event_entry=e, sequence_order=current_asana_seq).first()
            is_compulsory, bv_val = resolve_asana_compulsory_and_bv(e, round_type, current_asana_seq, pose_seq)

            item.posture_score = p_val
            item.stability_score = s_val
            item.timing_contribution = t_val
            item.base_value = bv_val
            if p_val is not None and s_val is not None:
                raw_calc = (p_val + s_val + t_val) * bv_val
                item.raw_item_score = raw_calc
                if is_eval_invalid:
                    item.is_valid = False
                    item.invalid_reason = invalid_reason or "Evaluator Confirmed Invalid Asana"
                    item.effective_item_score = Decimal('0.000')
                elif t_val <= Decimal('0.00'):
                    item.is_valid = True
                    item.invalid_reason = "Hold < 75% (0.0s time): Score is 0.000"
                    item.effective_item_score = Decimal('0.000')
                else:
                    item.is_valid = True
                    item.invalid_reason = ""
                    item.effective_item_score = raw_calc
            else:
                item.raw_item_score = Decimal('0.000')
                item.effective_item_score = Decimal('0.000')

            if action in ['submit_item_next', 'submit_final_batch']:
                item.is_draft = False
                item.is_submitted = True
                item.is_locked = True
                item.submitted_at = timezone.now()
            else:
                item.is_draft = True
                item.is_submitted = False
                item.is_locked = False
            item.save()

        if action == 'save_draft':
            messages.info(request, f"Draft saved for Asana #{current_asana_seq}.")
            redirect_url = f"{request.path}?seq={current_asana_seq}"
            if request.GET.get('panel_id'):
                redirect_url += f"&panel_id={request.GET.get('panel_id')}"
            return redirect(redirect_url)

        elif action == 'submit_item_next':
            if current_asana_seq < total_items:
                next_seq = current_asana_seq + 1
                messages.success(request, f"Asana #{current_asana_seq} committed & locked. Opened Asana #{next_seq}.")
                redirect_url = f"{request.path}?seq={next_seq}"
                if request.GET.get('panel_id'):
                    redirect_url += f"&panel_id={request.GET.get('panel_id')}"
                return redirect(redirect_url)
            else:
                action = 'submit_final_batch'

        if action == 'submit_final_batch':
            for e in entries:
                sub_id = request.POST.get(f'submission_{e.id}')
                sub = None
                if sub_id:
                    sub = JudgeSubmission.objects.filter(id=sub_id).first()
                if not sub:
                    perf = Performance.objects.filter(event_entry=e, round_type=current_panel.round_type).first()
                    if perf:
                        sub = JudgeSubmission.objects.filter(performance=perf, judge_role=judge_role, version=1).first()
                if not sub:
                    continue
                if request.user.is_authenticated and sub.judge != request.user and not sub.is_locked:
                    sub.judge = request.user
                    sub.save(update_fields=['judge'])
                sub.items.all().update(is_draft=False, is_submitted=True, is_locked=True)
                total = sum(i.effective_item_score for i in sub.items.all())
                sub.raw_total = total
                sub.effective_total = total
                sub.is_draft = False
                sub.is_submitted = True
                sub.is_locked = True
                sub.submitted_at = timezone.now()
                sub.save()
                if sub.performance:
                    calculate_performance_score(sub.performance)

            messages.success(request, f"Official {seat_label} score sheet finalized and locked for all athletes in Batch #{batch.batch_number}!")
            return redirect(request.path)

    return render(request, 'scoring/traditional_d.html', {
        'panel': current_panel,
        'seat_label': seat_label,
        'batch': batch,
        'entries': entries,
        'current_seq': current_asana_seq,
        'total_items': total_items,
        'sequence_tabs': sequence_tabs,
        'submissions': submissions,
        'is_locked': is_current_seq_locked,
        'is_final': False,
    })

@role_required(RoleChoices.ADMIN, RoleChoices.D_JUDGE, RoleChoices.CD, 'APPROVED_JUDGE')
def scoring_traditional_d_final(request):
    """
    Implements 35_Traditional_Final_Multiple_Athletes.png:
    Traditional Final batch view (maximum 3 simultaneous athletes on stage).
    """
    current_panel, seat_label, batch_or_resp = get_judge_panel_and_batch(
        request,
        seat_fields=['d1_judge', 'd2_judge', 'd3_judge', 'd4_judge', 'd5_judge', 'chief_judge'],
        event_type='TRADITIONAL',
        round_type='FINAL'
    )
    if isinstance(batch_or_resp, HttpResponse):
        return batch_or_resp

    batch = batch_or_resp
    entries = batch.entries.all()[:3]
    total_items = 7
    current_asana_seq = int(request.GET.get('seq', 1))
    if current_asana_seq < 1:
        current_asana_seq = 1
    if current_asana_seq > total_items:
        current_asana_seq = total_items

    round_type = current_panel.round_type if current_panel else 'PRELIMINARY'
    judge_role = seat_label.replace(' ', '_').upper()
    if judge_role not in ['D1_JUDGE', 'D2_JUDGE', 'D3_JUDGE', 'D4_JUDGE', 'D5_JUDGE']:
        judge_role = 'D1_JUDGE'

    # Optimize DB queries: get or create Performance and JudgeSubmission once per entry
    entry_subs = {}
    for e in entries:
        perf, _ = Performance.objects.get_or_create(
            event_entry=e,
            round_type='FINAL',
            defaults={'batch': batch, 'status': PerformanceStatus.IN_PROGRESS}
        )
        if perf.batch != batch:
            perf.batch = batch
            perf.save(update_fields=['batch'])
        sub, _ = JudgeSubmission.objects.get_or_create(
            performance=perf,
            judge_role=judge_role,
            version=1,
            defaults={'judge': request.user, 'is_draft': True, 'raw_total': Decimal('0.00')}
        )
        entry_subs[e.id] = (perf, sub)

    # Bulk query locked items across all sequences for progress tabs
    sub_ids = [sub.id for perf, sub in entry_subs.values()]
    locked_items = set(AsanaScoreItem.objects.filter(
        submission_id__in=sub_ids,
        is_locked=True
    ).values_list('submission_id', 'sequence_order'))

    entry_count = len(entry_subs)
    sequence_tabs = []
    for seq_num in range(1, total_items + 1):
        seq_locked_count = sum(1 for sub_id in sub_ids if (sub_id, seq_num) in locked_items)
        sequence_tabs.append({
            'seq': seq_num,
            'is_current': seq_num == current_asana_seq,
            'is_locked': seq_locked_count == entry_count if entry_count else False,
            'is_partial': 0 < seq_locked_count < entry_count,
        })

    # Prepare submissions for current_asana_seq
    submissions = {}
    is_current_seq_locked = True if entries.exists() else False

    for e in entries:
        perf, sub = entry_subs[e.id]
        item, _ = AsanaScoreItem.objects.get_or_create(
            submission=sub,
            sequence_order=current_asana_seq,
            defaults={
                'posture_score': None,
                'stability_score': None,
                'timing_contribution': Decimal('0.00'),
                'effective_item_score': Decimal('0.00'),
                'is_draft': True,
                'is_locked': False
            }
        )
        if not item.is_locked:
            is_current_seq_locked = False

        pose_seq = AsanaSequenceItem.objects.filter(event_entry=e, sequence_order=current_asana_seq, round_type=round_type).first()
        if not pose_seq:
            pose_seq = AsanaSequenceItem.objects.filter(event_entry=e, sequence_order=current_asana_seq).first()
        is_compulsory, bv_val = resolve_asana_compulsory_and_bv(e, round_type, current_asana_seq, pose_seq)

        # Check Evaluator determination: Evaluator is the sole authority on asana validity
        eval_item = AsanaScoreItem.objects.filter(
            submission__performance=perf,
            submission__judge_role='EVALUATOR',
            sequence_order=current_asana_seq
        ).first()
        is_eval_invalid = bool(eval_item and not eval_item.is_valid)
        invalid_reason = eval_item.invalid_reason if is_eval_invalid else ""

        # Time judge timing contribution (from Annexure A/B)
        time_item = AsanaScoreItem.objects.filter(
            submission__performance=perf,
            submission__judge_role='TIME_JUDGE',
            sequence_order=current_asana_seq
        ).first()
        t_contrib = time_item.timing_contribution if (time_item and time_item.timing_contribution is not None) else Decimal('2.00')

        item.base_value = bv_val
        item.timing_contribution = t_contrib
        if item.posture_score is not None and item.stability_score is not None:
            raw_calc = (item.posture_score + item.stability_score + t_contrib) * bv_val
            item.raw_item_score = raw_calc
            if is_eval_invalid:
                item.is_valid = False
                item.invalid_reason = invalid_reason or "Evaluator Confirmed Invalid Asana"
                item.effective_item_score = Decimal('0.000')
            elif t_contrib <= Decimal('0.00'):
                item.is_valid = True
                item.invalid_reason = "Hold < 75% (0.0s time): Score is 0.000"
                item.effective_item_score = Decimal('0.000')
            else:
                item.is_valid = True
                item.invalid_reason = ""
                item.effective_item_score = raw_calc
        else:
            item.raw_item_score = Decimal('0.000')
            item.effective_item_score = Decimal('0.000')
        item.save(update_fields=['base_value', 'timing_contribution', 'is_valid', 'invalid_reason', 'raw_item_score', 'effective_item_score'])

        submissions[e.id] = {
            'entry': e,
            'performance': perf,
            'submission': sub,
            'item': item,
            'pose': pose_seq,
            'declared_code': pose_seq.declared_code if pose_seq else "ASANA",
            'declared_name': pose_seq.declared_name if pose_seq else "Declared Asana",
            'image_url': (pose_seq.image_url if pose_seq and hasattr(pose_seq, 'image_url') and pose_seq.image_url else (pose_seq.declared_asana.image_url if pose_seq and getattr(pose_seq, 'declared_asana', None) and hasattr(pose_seq.declared_asana, 'image_url') else None)),
            'is_invalid': is_eval_invalid,
            'invalid_reason': invalid_reason,
            'timing_contribution': t_contrib,
            'is_compulsory': is_compulsory,
            'base_value': bv_val,
        }

    # Handle POST
    if request.method == 'POST':
        action = request.POST.get('action')

        # Strict 0.25 validation for all posted scores
        invalid_quarter_found = False
        for e in entries:
            raw_p = request.POST.get(f'posture_{e.id}')
            raw_s = request.POST.get(f'stability_{e.id}')
            if raw_p is not None and raw_p.strip() != '':
                try:
                    p_dec = Decimal(str(raw_p.strip()))
                    if not is_quarter_point(p_dec):
                        invalid_quarter_found = True
                        break
                except Exception:
                    invalid_quarter_found = True
                    break
            if raw_s is not None and raw_s.strip() != '':
                try:
                    s_dec = Decimal(str(raw_s.strip()))
                    if not is_quarter_point(s_dec):
                        invalid_quarter_found = True
                        break
                except Exception:
                    invalid_quarter_found = True
                    break

        if invalid_quarter_found:
            messages.error(request, "Invalid score entered. Scores must be in exact increments of 0.25 (e.g. 5.00, 5.25, 5.50, 5.75).")
            redirect_url = f"{request.path}?seq={current_asana_seq}"
            if request.GET.get('panel_id'):
                redirect_url += f"&panel_id={request.GET.get('panel_id')}"
            return redirect(redirect_url)

        # Enforce mandatory scores when locking item / submitting final batch
        if action in ['submit_item_next', 'submit_final_batch']:
            missing_scores = False
            for e in entries:
                perf_check = Performance.objects.filter(event_entry=e, round_type=current_panel.round_type).first()
                if perf_check and perf_check.status == PerformanceStatus.DISQUALIFIED:
                    continue
                raw_p = request.POST.get(f'posture_{e.id}')
                raw_s = request.POST.get(f'stability_{e.id}')
                if raw_p is None or raw_p.strip() == '' or raw_s is None or raw_s.strip() == '':
                    missing_scores = True
                    break
            if missing_scores:
                messages.error(request, "All score fields are mandatory before submission. Please enter valid scores.")
                redirect_url = f"{request.path}?seq={current_asana_seq}"
                if request.GET.get('panel_id'):
                    redirect_url += f"&panel_id={request.GET.get('panel_id')}"
                return redirect(redirect_url)

        # Reject if all active entries in this batch are disqualified
        non_dq_entries = [
            e for e in entries
            if not Performance.objects.filter(event_entry=e, round_type=current_panel.round_type, status=PerformanceStatus.DISQUALIFIED).exists()
        ]
        if entries and not non_dq_entries:
            messages.error(request, "Cannot score: all competitors in this batch are currently DISQUALIFIED.")
            return redirect(request.get_full_path())

        for e in entries:
            sub_id = request.POST.get(f'submission_{e.id}')
            sub = None
            if sub_id:
                sub = JudgeSubmission.objects.filter(id=sub_id).first()
            if not sub:
                perf = Performance.objects.filter(event_entry=e, round_type=current_panel.round_type).first()
                if perf:
                    sub = JudgeSubmission.objects.filter(performance=perf, judge_role=judge_role, version=1).first()
            if not sub:
                continue
            if sub.performance and sub.performance.status == PerformanceStatus.DISQUALIFIED:
                # Preserve existing score records; block modifications for disqualified entries
                continue
            if request.user.is_authenticated and sub.judge != request.user and not sub.is_locked:
                sub.judge = request.user
                sub.save(update_fields=['judge'])
            item, _ = AsanaScoreItem.objects.get_or_create(submission=sub, sequence_order=current_asana_seq)

            # Judges can navigate back and edit any asana until the entire batch is completed
            pass

            raw_p = request.POST.get(f'posture_{e.id}')
            raw_s = request.POST.get(f'stability_{e.id}')
            p_val = None
            if raw_p is not None and raw_p.strip() != '':
                try:
                    p_val = min(Decimal('6.00'), max(Decimal('0.00'), Decimal(raw_p.strip())))
                except Exception:
                    p_val = None

            s_val = None
            if raw_s is not None and raw_s.strip() != '':
                try:
                    s_val = min(Decimal('2.00'), max(Decimal('0.00'), Decimal(raw_s.strip())))
                except Exception:
                    s_val = None

            eval_item = AsanaScoreItem.objects.filter(
                submission__performance=sub.performance,
                submission__judge_role='EVALUATOR',
                sequence_order=current_asana_seq
            ).first()
            is_eval_invalid = bool(eval_item and not eval_item.is_valid)
            invalid_reason = eval_item.invalid_reason if is_eval_invalid else ""

            time_item = AsanaScoreItem.objects.filter(
                submission__performance=sub.performance,
                submission__judge_role='TIME_JUDGE',
                sequence_order=current_asana_seq
            ).first()
            t_val = time_item.timing_contribution if (time_item and time_item.timing_contribution is not None) else Decimal('2.00')

            pose_seq = AsanaSequenceItem.objects.filter(event_entry=e, sequence_order=current_asana_seq, round_type=round_type).first()
            if not pose_seq:
                pose_seq = AsanaSequenceItem.objects.filter(event_entry=e, sequence_order=current_asana_seq).first()
            is_compulsory, bv_val = resolve_asana_compulsory_and_bv(e, round_type, current_asana_seq, pose_seq)

            item.posture_score = p_val
            item.stability_score = s_val
            item.timing_contribution = t_val
            item.base_value = bv_val
            if p_val is not None and s_val is not None:
                raw_calc = (p_val + s_val + t_val) * bv_val
                item.raw_item_score = raw_calc
                if is_eval_invalid:
                    item.is_valid = False
                    item.invalid_reason = invalid_reason or "Evaluator Confirmed Invalid Asana"
                    item.effective_item_score = Decimal('0.000')
                elif t_val <= Decimal('0.00'):
                    item.is_valid = True
                    item.invalid_reason = "Hold < 75% (0.0s time): Score is 0.000"
                    item.effective_item_score = Decimal('0.000')
                else:
                    item.is_valid = True
                    item.invalid_reason = ""
                    item.effective_item_score = raw_calc
            else:
                item.raw_item_score = Decimal('0.000')
                item.effective_item_score = Decimal('0.000')

            if action in ['submit_item_next', 'submit_final_batch']:
                item.is_draft = False
                item.is_submitted = True
                item.is_locked = True
                item.submitted_at = timezone.now()
            else:
                item.is_draft = True
                item.is_submitted = False
                item.is_locked = False
            item.save()

        if action == 'save_draft':
            messages.info(request, f"Draft saved for Final Asana #{current_asana_seq}.")
            redirect_url = f"{request.path}?seq={current_asana_seq}"
            if request.GET.get('panel_id'):
                redirect_url += f"&panel_id={request.GET.get('panel_id')}"
            return redirect(redirect_url)

        elif action == 'submit_item_next':
            if current_asana_seq < total_items:
                next_seq = current_asana_seq + 1
                messages.success(request, f"Final Asana #{current_asana_seq} committed & locked. Opened Asana #{next_seq}.")
                redirect_url = f"{request.path}?seq={next_seq}"
                if request.GET.get('panel_id'):
                    redirect_url += f"&panel_id={request.GET.get('panel_id')}"
                return redirect(redirect_url)
            else:
                action = 'submit_final_batch'

        if action == 'submit_final_batch':
            for e in entries:
                sub_id = request.POST.get(f'submission_{e.id}')
                sub = None
                if sub_id:
                    sub = JudgeSubmission.objects.filter(id=sub_id).first()
                if not sub:
                    perf = Performance.objects.filter(event_entry=e, round_type=current_panel.round_type).first()
                    if perf:
                        sub = JudgeSubmission.objects.filter(performance=perf, judge_role=judge_role, version=1).first()
                if not sub:
                    continue
                if request.user.is_authenticated and sub.judge != request.user and not sub.is_locked:
                    sub.judge = request.user
                    sub.save(update_fields=['judge'])
                sub.items.all().update(is_draft=False, is_submitted=True, is_locked=True)
                total = sum(i.effective_item_score for i in sub.items.all())
                sub.raw_total = total
                sub.effective_total = total
                sub.is_draft = False
                sub.is_submitted = True
                sub.is_locked = True
                sub.submitted_at = timezone.now()
                sub.save()
                if sub.performance:
                    calculate_performance_score(sub.performance)

            messages.success(request, f"Traditional Final {seat_label} score sheet finalized and locked for all athletes in Batch #{batch.batch_number}!")
            return redirect(request.path)

    return render(request, 'scoring/traditional_d.html', {
        'panel': current_panel,
        'seat_label': seat_label,
        'batch': batch,
        'entries': entries,
        'current_seq': current_asana_seq,
        'total_items': total_items,
        'sequence_tabs': sequence_tabs,
        'submissions': submissions,
        'is_locked': is_current_seq_locked,
        'is_final': True,
    })

@role_required(RoleChoices.ADMIN, RoleChoices.D_JUDGE, RoleChoices.CD, 'APPROVED_JUDGE')
def scoring_artistic_single_d(request):
    """
    Implements Artistic Single D Judge Scoring Interface:
    Simultaneously displays all 10 asanas: 1 large active asana and 9 compact preview cards.
    Supports seamless instant navigation between all 10 asanas without page reload.
    Supports real-time execution score editing with auto-save and immediate effective score update.
    """
    import json
    perf_id = request.GET.get('perf_id')
    current_panel = None
    seat_label = "D1 Judge"
    batch = None
    
    # 1. Resolve panel & active batch if perf_id not explicitly given
    if perf_id:
        perf = get_object_or_404(Performance, id=perf_id)
        entry = perf.event_entry
        round_type = perf.round_type
        batch = perf.batch
        current_panel = batch.panel if batch else None
        
        # Verify user permission for this performance's panel
        is_admin_or_cd = is_system_admin(request.user) or ScopedRole.objects.filter(
            user=request.user, championship=get_active_championship(request), role=RoleChoices.CD
        ).exists()
        if not is_admin_or_cd:
            user_seats = get_user_assigned_seats(request.user, championship=perf.event_entry.registration.championship if hasattr(perf.event_entry, 'registration') else None)
            matched = next((s for s in user_seats if current_panel and s['panel'].id == current_panel.id and s['role_group'] == 'D_JUDGE'), None)
            if not matched:
                AuditLog.log(
                    action='SECURITY_UNAUTHORIZED_PERF_ACCESS',
                    resource_type='Performance',
                    resource_id=perf_id,
                    details={'path': request.path, 'user_id': request.user.id},
                    user=request.user,
                    ip_address=request.META.get('REMOTE_ADDR')
                )
                return render(request, '403.html', {'message': "Access Denied: You are not authorized to score this performance."}, status=403)
            seat_label = matched['seat_label']
    else:
        current_panel, seat_label, batch_or_resp = get_judge_panel_and_batch(
            request,
            seat_fields=['d1_judge', 'd2_judge', 'd3_judge', 'd4_judge', 'd5_judge', 'chief_judge'],
            event_type='ARTISTIC_SINGLE'
        )
        if isinstance(batch_or_resp, HttpResponse):
            return batch_or_resp

        batch = batch_or_resp
        entry_id = request.GET.get('entry_id')
        if entry_id and batch and batch.entries.filter(id=entry_id).exists():
            entry = batch.entries.filter(id=entry_id).first()
        elif batch and batch.entries.exists():
            entry = batch.entries.first()
        else:
            entry = EventEntry.objects.filter(event_config__event_type__icontains='ARTISTIC_SINGLE').first()

        round_type = current_panel.round_type if current_panel else 'PRELIMINARY'
        perf, _ = Performance.objects.get_or_create(
            event_entry=entry,
            round_type=round_type,
            defaults={'batch': batch, 'status': PerformanceStatus.IN_PROGRESS}
        ) if entry else (None, False)

    if not perf or not entry:
        messages.error(request, "No Artistic Single competitor found for this scoring session.")
        return render(request, 'scoring/artistic_single_d.html', {'error': 'No competitor found'})

    round_type = perf.round_type
    
    # Determine judge role strictly from authenticated user's assignment
    is_admin_or_cd = is_system_admin(request.user) or ScopedRole.objects.filter(
        user=request.user, championship=get_active_championship(request), role=RoleChoices.CD
    ).exists()
    
    if not is_admin_or_cd and current_panel:
        user_seat = next((s for s in get_user_assigned_seats(request.user, is_active_only=True) if s['panel'].id == current_panel.id and s['role_group'] == 'D_JUDGE'), None)
        if user_seat:
            judge_role = user_seat['seat_code']
            seat_label = user_seat['seat_label']
        else:
            return render(request, '403.html', {'message': "Access Denied: You do not hold an assigned D Judge seat on this panel."}, status=403)
    else:
        judge_role = seat_label.replace(' ', '_').upper() if seat_label else 'D1_JUDGE'
        if judge_role not in ['D1_JUDGE', 'D2_JUDGE', 'D3_JUDGE', 'D4_JUDGE', 'D5_JUDGE']:
            judge_role = 'D1_JUDGE'

    sub, _ = JudgeSubmission.objects.get_or_create(
        performance=perf,
        judge_role=judge_role,
        version=1,
        defaults={'judge': request.user, 'is_draft': True, 'raw_total': Decimal('0.000'), 'effective_total': Decimal('0.000')}
    )
    if request.user.is_authenticated and (is_admin_or_cd or sub.judge == request.user):
        if sub.judge != request.user and not sub.is_locked and not is_admin_or_cd:
            sub.judge = request.user
            sub.save(update_fields=['judge'])
    elif not is_admin_or_cd and sub.judge != request.user:
        AuditLog.log(
            action='SECURITY_WORKSPACE_TAMPER',
            resource_type='JudgeSubmission',
            resource_id=sub.id,
            details={'user_id': request.user.id, 'owner_id': sub.judge_id if sub.judge else None},
            user=request.user,
            ip_address=request.META.get('REMOTE_ADDR')
        )
        return render(request, '403.html', {'message': "Access Denied: Cannot access another judge's workspace."}, status=403)

    total_items = 10
    current_seq = int(request.GET.get('seq', 1))
    if current_seq < 1:
        current_seq = 1
    if current_seq > total_items:
        current_seq = total_items

    # Fetch Evaluator validity mappings for this athlete
    eval_items_map = {}
    eval_sub = JudgeSubmission.objects.filter(performance=perf, judge_role='EVALUATOR').first()
    if eval_sub:
        for itm in eval_sub.items.all():
            eval_items_map[itm.sequence_order] = itm

    # Ensure all 10 AsanaScoreItem records exist with correct base values and validity
    all_score_items = {}
    for item in sub.items.all():
        all_score_items[item.sequence_order] = item

    items_data = []
    for seq in range(1, total_items + 1):
        pose_seq = AsanaSequenceItem.objects.filter(event_entry=entry, sequence_order=seq, round_type=round_type).first()
        if not pose_seq:
            pose_seq = AsanaSequenceItem.objects.filter(event_entry=entry, sequence_order=seq).first()

        declared_bv = pose_seq.declared_bv if pose_seq and pose_seq.declared_bv else Decimal('0.80')
        declared_code = pose_seq.declared_code if pose_seq and pose_seq.declared_code else f"ASANA-{seq:02d}"

        # Image URL resolution
        img_url = None
        if pose_seq and pose_seq.image_url:
            img_url = pose_seq.image_url
        elif pose_seq and pose_seq.declared_asana and pose_seq.declared_asana.image_url:
            img_url = pose_seq.declared_asana.image_url

        eval_item = eval_items_map.get(seq)
        is_valid = eval_item.is_valid if eval_item else True
        invalid_reason = eval_item.invalid_reason if eval_item and not eval_item.is_valid else ""

        score_item = all_score_items.get(seq)
        if not score_item:
            score_item = AsanaScoreItem.objects.create(
                submission=sub,
                sequence_order=seq,
                execution_score=None,
                base_value=declared_bv,
                is_valid=is_valid,
                invalid_reason=invalid_reason,
                raw_item_score=Decimal('0.000'),
                effective_item_score=Decimal('0.000'),
                is_zero=False,
                is_draft=True,
                is_locked=False
            )
            all_score_items[seq] = score_item
        else:
            # Sync base_value and validity if changed by evaluator
            update_fields = []
            if score_item.base_value != declared_bv:
                score_item.base_value = declared_bv
                update_fields.append('base_value')
            if score_item.is_valid != is_valid or score_item.invalid_reason != invalid_reason:
                score_item.is_valid = is_valid
                score_item.invalid_reason = invalid_reason
                update_fields.extend(['is_valid', 'invalid_reason'])
            
            # Recalculate effective_item_score based on current validity
            if score_item.execution_score is not None:
                eff = Decimal('0.000') if not is_valid else round(score_item.execution_score * score_item.base_value, 3)
                raw = round(score_item.execution_score * score_item.base_value, 3)
            else:
                eff = Decimal('0.000')
                raw = Decimal('0.000')
            if score_item.raw_item_score != raw:
                score_item.raw_item_score = raw
                update_fields.append('raw_item_score')
            if score_item.effective_item_score != eff:
                score_item.effective_item_score = eff
                update_fields.append('effective_item_score')
            if update_fields:
                score_item.save(update_fields=update_fields)

        # Scored definition: has explicit score (including explicit zero), or is locked
        is_completed = (score_item.execution_score is not None or score_item.is_zero or score_item.is_locked)

        items_data.append({
            'seq': seq,
            'pose': pose_seq,
            'code': declared_code,
            'image_url': img_url,
            'score_item': score_item,
            'is_valid': is_valid,
            'invalid_reason': invalid_reason,
            'is_completed': is_completed,
            'is_zero': score_item.is_zero,
        })

    # Prepare JSON serializable list of all 10 asanas for client-side instant navigation & dynamic state
    time_violation_map = get_time_violation_map(perf)
    asanas_json_list = []
    for d in items_data:
        tv = time_violation_map.get(d['seq'])
        asanas_json_list.append({
            'seq': d['seq'],
            'code': d['code'],
            'bv': float(d['score_item'].base_value),
            'time_violation_label': tv['label'] if tv else '',
            'exec': float(d['score_item'].execution_score) if d['score_item'].execution_score is not None else None,
            'eff': float(d['score_item'].effective_item_score),
            'raw': float(d['score_item'].raw_item_score),
            'is_valid': d['is_valid'],
            'invalid_reason': d['invalid_reason'],
            'is_completed': d['is_completed'],
            'is_zero': d['score_item'].is_zero,
            'is_locked': d['score_item'].is_locked or sub.is_locked,
            'image_url': d['image_url'] or '',
        })
    asanas_json = json.dumps(asanas_json_list)

    # Current item under scoring
    current_item = items_data[current_seq - 1]

    # Handle POST
    if request.method == 'POST' and not sub.is_locked:
        is_ajax = (request.headers.get('x-requested-with') == 'XMLHttpRequest') or (request.POST.get('is_ajax') == '1')
        action = request.POST.get('action') # 'save_draft', 'save_item', 'navigate_prev', 'navigate_next', 'navigate_to', 'submit_sheet'

        dq_guard = _check_performance_disqualified_guard(perf, is_ajax=is_ajax, request=request)
        if dq_guard:
            return dq_guard

        if perf and perf.status == PerformanceStatus.HELD:
            msg = "Performance is currently ON HOLD by Stage Manager. Scoring actions are temporarily paused."
            if is_ajax:
                return JsonResponse({'status': 'error', 'message': msg}, status=403)
            messages.warning(request, msg)
            return redirect(request.get_full_path())

        if perf and perf.status == PerformanceStatus.STOPPED_PENDING_DECISION:
            msg = "Performance has been STOPPED by Stage Manager. Scoring desks are locked pending official decision."
            if is_ajax:
                return JsonResponse({'status': 'error', 'message': msg}, status=403)
            messages.error(request, msg)
            return redirect(request.get_full_path())
        target_seq = request.POST.get('target_seq')

        # Check if saving a specific seq via AJAX (item_seq + execution_score)
        item_seq = request.POST.get('item_seq')
        if item_seq:
            try:
                seq_idx = int(item_seq)
            except (ValueError, TypeError):
                seq_idx = current_seq
        else:
            seq_idx = current_seq

        current_raw_exec = request.POST.get('execution_score')
        client_timestamp = request.POST.get('client_timestamp')
        # Strict 0.25 validation for Artistic Single D execution marks
        if current_raw_exec is not None and current_raw_exec.strip() != '':
            try:
                dec_val = Decimal(str(current_raw_exec.strip()))
                if not is_quarter_point(dec_val):
                    msg = "Invalid execution score entered. Scores must be in exact increments of 0.25 (e.g. 7.00, 7.25, 7.50, 7.75)."
                    if is_ajax:
                        return JsonResponse({'status': 'error', 'message': msg}, status=400)
                    messages.error(request, msg)
                    return redirect(request.get_full_path())
            except Exception:
                msg = "Invalid execution score format."
                if is_ajax:
                    return JsonResponse({'status': 'error', 'message': msg}, status=400)
                messages.error(request, msg)
                return redirect(request.get_full_path())

        for seq in range(1, total_items + 1):
            seq_val = request.POST.get(f'exec_{seq}')
            if seq_val is not None and seq_val.strip() != '':
                try:
                    dec_val = Decimal(str(seq_val.strip()))
                    if not is_quarter_point(dec_val):
                        msg = f"Invalid execution score for Asana #{seq}. Scores must be in exact increments of 0.25."
                        if is_ajax:
                            return JsonResponse({'status': 'error', 'message': msg}, status=400)
                        messages.error(request, msg)
                        return redirect(request.get_full_path())
                except Exception:
                    msg = f"Invalid execution score format for Asana #{seq}."
                    if is_ajax:
                        return JsonResponse({'status': 'error', 'message': msg}, status=400)
                    messages.error(request, msg)
                    return redirect(request.get_full_path())

        if current_raw_exec is not None:
            if current_raw_exec.strip() != '':
                try:
                    e_val = min(Decimal('10.00'), max(Decimal('0.00'), Decimal(current_raw_exec.strip())))
                except Exception:
                    target_score_item = all_score_items.get(seq_idx)
                    e_val = target_score_item.execution_score if target_score_item else None
            else:
                e_val = None
            
            c_item = all_score_items.get(seq_idx)
            if c_item:
                c_bv = c_item.base_value
                c_valid = c_item.is_valid
                if e_val is not None:
                    eff = Decimal('0.000') if not c_valid else round(e_val * c_bv, 3)
                    raw_s = round(e_val * c_bv, 3)
                    is_z = (e_val == Decimal('0.00'))
                else:
                    eff = Decimal('0.000')
                    raw_s = Decimal('0.000')
                    is_z = False
                c_item.execution_score = e_val
                c_item.raw_item_score = raw_s
                c_item.effective_item_score = eff
                c_item.is_zero = is_z
                c_item.is_draft = True
                c_item.save(update_fields=['execution_score', 'raw_item_score', 'effective_item_score', 'is_zero', 'is_draft'])

        # Also support saving all 10 asanas if submitted in batch form
        for seq in range(1, total_items + 1):
            seq_val = request.POST.get(f'exec_{seq}')
            if seq_val is not None and seq_val.strip() != '':
                try:
                    e_val = min(Decimal('10.00'), max(Decimal('0.00'), Decimal(seq_val)))
                except Exception:
                    continue
                s_item = all_score_items.get(seq)
                if s_item:
                    eff = Decimal('0.000') if not s_item.is_valid else round(e_val * s_item.base_value, 3)
                    s_item.execution_score = e_val
                    s_item.raw_item_score = round(e_val * s_item.base_value, 3)
                    s_item.effective_item_score = eff
                    s_item.is_zero = (e_val == Decimal('0.00'))
                    s_item.save(update_fields=['execution_score', 'raw_item_score', 'effective_item_score', 'is_zero'])

        # Recompute submission total
        total_eff = sum(it.effective_item_score for it in sub.items.all())
        total_raw = sum(it.raw_item_score for it in sub.items.all())
        sub.raw_total = total_raw
        sub.effective_total = total_eff
        sub.save(update_fields=['raw_total', 'effective_total'])

        # If AJAX request, return JsonResponse immediately without page reload
        if is_ajax:
            if action == 'submit_sheet':
                # Enforce mandatory scoring requirement: all 10 asanas must have a score entered
                unscored_items = [it.sequence_order for it in sub.items.all() if it.execution_score is None and not it.is_zero and not it.is_locked]
                if unscored_items:
                    msg = f"Cannot submit sheet: Scores are missing for asana(s): {', '.join(str(s) for s in sorted(unscored_items))}. All scores are mandatory."
                    return JsonResponse({'status': 'error', 'message': msg}, status=400)

                sub.items.all().update(is_draft=False, is_submitted=True, is_locked=True, submitted_at=timezone.now())
                sub.is_draft = False
                sub.is_submitted = True
                sub.is_locked = True
                sub.submitted_at = timezone.now()
                sub.save()
                if sub.performance:
                    calculate_performance_score(sub.performance)
                return JsonResponse({
                    'status': 'success',
                    'action': 'submit_sheet',
                    'message': f"Artistic Single D scores submitted and locked! Total: {total_eff:.3f}",
                    'total_effective': float(total_eff),
                    'is_locked': True,
                })
            else:
                saved_item = all_score_items.get(seq_idx)
                completed_count_now = sum(1 for it in sub.items.all() if it.execution_score is not None or it.is_zero or it.is_locked)
                return JsonResponse({
                    'status': 'success',
                    'action': action or 'save_item',
                    'seq': seq_idx,
                    'execution_score': float(saved_item.execution_score) if (saved_item and saved_item.execution_score is not None) else None,
                    'effective_item_score': float(saved_item.effective_item_score) if saved_item else 0.0,
                    'is_completed': (saved_item.execution_score is not None or saved_item.is_zero or saved_item.is_locked) if saved_item else False,
                    'is_zero': saved_item.is_zero if saved_item else False,
                    'total_effective': float(total_eff),
                    'completed_count': completed_count_now,
                    'client_timestamp': client_timestamp,
                })

        # Standard non-AJAX POST navigation / submission handling
        def make_url(seq_no):
            base = f"{request.path}?seq={seq_no}"
            if request.GET.get('perf_id'):
                base += f"&perf_id={request.GET.get('perf_id')}"
            if request.GET.get('panel_id'):
                base += f"&panel_id={request.GET.get('panel_id')}"
            if request.GET.get('entry_id'):
                base += f"&entry_id={request.GET.get('entry_id')}"
            return base

        if action == 'save_draft':
            sub.is_draft = True
            sub.save(update_fields=['raw_total', 'effective_total', 'is_draft'])
            messages.info(request, f"Asana #{seq_idx} marks saved. Total: {total_eff:.3f}")
            return redirect(make_url(seq_idx))

        elif action == 'navigate_prev':
            sub.save(update_fields=['raw_total', 'effective_total'])
            prev_seq = max(1, current_seq - 1)
            return redirect(make_url(prev_seq))

        elif action == 'navigate_next':
            sub.save(update_fields=['raw_total', 'effective_total'])
            next_seq = min(total_items, current_seq + 1)
            return redirect(make_url(next_seq))

        elif action == 'navigate_to':
            sub.save(update_fields=['raw_total', 'effective_total'])
            try:
                dest = int(target_seq)
                dest = max(1, min(total_items, dest))
            except (ValueError, TypeError):
                dest = current_seq
            return redirect(make_url(dest))

        elif action == 'submit_sheet':
            sub.items.all().update(is_draft=False, is_submitted=True, is_locked=True, submitted_at=timezone.now())
            sub.is_draft = False
            sub.is_submitted = True
            sub.is_locked = True
            sub.submitted_at = timezone.now()
            sub.save()
            if sub.performance:
                calculate_performance_score(sub.performance)
            messages.success(request, f"Artistic Single D scores submitted and locked! Total: {total_eff:.3f}")
            return redirect(make_url(current_seq))

    # Calculate overall total score
    total_effective = sum(d['score_item'].effective_item_score for d in items_data)
    completed_count = sum(1 for d in items_data if d['is_completed'])

    return render(request, 'scoring/artistic_single_d.html', {
        'panel': current_panel,
        'seat_label': seat_label,
        'batch': batch,
        'entry': entry,
        'perf': perf,
        'sub': sub,
        'current_seq': current_seq,
        'total_items': total_items,
        'items_data': items_data,
        'asanas_json': asanas_json,
        'current_item': current_item,
        'total_effective': total_effective,
        'completed_count': completed_count,
        'is_locked': sub.is_locked,
    })


@role_required(RoleChoices.ADMIN, RoleChoices.D_JUDGE, RoleChoices.CD, 'APPROVED_JUDGE')
def scoring_artistic_pair_d(request):
    """
    Implements 19_Artistic_Pair_D_Judge.png:
    Artistic Pair D Judge Scoring Interface:
    Simultaneously displays all 10 asana navigation items at the top with quick jump,
    real-time calculation ((P1*BV1 + P2*BV2)/2 + Formation)/2, auto-saving without page reload,
    and preserves entries across all 10 asanas.
    """
    import json
    perf_id = request.GET.get('perf_id')
    current_seq = int(request.GET.get('seq', 1))

    current_panel, seat_label, batch_or_resp = get_judge_panel_and_batch(
        request,
        seat_fields=['d1_judge', 'd2_judge', 'd3_judge', 'd4_judge', 'd5_judge', 'chief_judge'],
        event_type='ARTISTIC_PAIR'
    )
    if isinstance(batch_or_resp, HttpResponse):
        return batch_or_resp

    batch = batch_or_resp

    if perf_id:
        perf = get_object_or_404(Performance, id=perf_id)
        entry = perf.event_entry
    else:
        entry = batch.entries.first() if batch and batch.entries.exists() else None
        if not entry and current_panel:
            entry = EventEntry.objects.filter(event_config=current_panel.event_config, age_category=current_panel.age_category, gender=current_panel.gender).first()
        if not entry:
            entry = EventEntry.objects.filter(event_config__event_type='ARTISTIC_PAIR').first()
        perf, _ = Performance.objects.get_or_create(
            event_entry=entry,
            round_type=current_panel.round_type if current_panel else 'PRELIMINARY',
            defaults={'batch': batch, 'status': PerformanceStatus.IN_PROGRESS}
        ) if entry else (None, False)

    if not perf or not entry:
        messages.error(request, 'No Artistic Pair competitor found for this scoring session.')
        return render(request, 'scoring/artistic_pair_d.html', {'error': 'No competitor found'})

    is_admin_or_cd = is_system_admin(request.user) or ScopedRole.objects.filter(
        user=request.user, championship=get_active_championship(request), role=RoleChoices.CD
    ).exists()

    if not is_admin_or_cd and current_panel:
        user_seat = next((s for s in get_user_assigned_seats(request.user, is_active_only=True) if s['panel'].id == current_panel.id and s['role_group'] == 'D_JUDGE'), None)
        if user_seat:
            judge_role = user_seat['seat_code']
        else:
            return render(request, '403.html', {'message': "Access Denied: You do not hold an assigned D Judge seat on this panel."}, status=403)
    else:
        judge_role = seat_label.replace(' ', '_').upper() if seat_label else 'D1_JUDGE'
        if judge_role not in ['D1_JUDGE', 'D2_JUDGE', 'D3_JUDGE', 'D4_JUDGE', 'D5_JUDGE']:
            judge_role = 'D1_JUDGE'

    sub, _ = JudgeSubmission.objects.get_or_create(
        performance=perf,
        judge_role=judge_role,
        version=1,
        defaults={'judge': request.user, 'is_draft': True, 'raw_total': Decimal('0.000'), 'effective_total': Decimal('0.000')}
    )
    if request.user.is_authenticated and (is_admin_or_cd or sub.judge == request.user):
        if sub.judge != request.user and not sub.is_locked and not is_admin_or_cd:
            sub.judge = request.user
            sub.save(update_fields=['judge'])
    elif not is_admin_or_cd and sub.judge != request.user:
        AuditLog.log(
            action='SECURITY_WORKSPACE_TAMPER',
            resource_type='JudgeSubmission',
            resource_id=sub.id,
            details={'user_id': request.user.id, 'owner_id': sub.judge_id if sub.judge else None},
            user=request.user,
            ip_address=request.META.get('REMOTE_ADDR')
        )
        return render(request, '403.html', {'message': "Access Denied: Cannot access another judge's workspace."}, status=403)

    total_items = 10
    if current_seq < 1:
        current_seq = 1
    if current_seq > total_items:
        current_seq = total_items

    # Fetch Evaluator validity mappings for this athlete
    eval_items_map = {}
    eval_sub = JudgeSubmission.objects.filter(performance=perf, judge_role='EVALUATOR').first()
    if eval_sub:
        for itm in eval_sub.items.all():
            eval_items_map[itm.sequence_order] = itm

    # Ensure all 10 AsanaScoreItem records exist
    all_score_items = {}
    for item in sub.items.all():
        all_score_items[item.sequence_order] = item

    items_data = []
    for seq in range(1, total_items + 1):
        pose_seq = AsanaSequenceItem.objects.filter(event_entry=entry, sequence_order=seq).first()
        declared_bv = pose_seq.declared_bv if pose_seq and pose_seq.declared_bv else Decimal('0.80')
        declared_code = pose_seq.declared_code if pose_seq and pose_seq.declared_code else f"ASANA-{seq:02d}"
        declared_name = pose_seq.declared_name if pose_seq and pose_seq.declared_name else f"Asana #{seq}"

        img_url = None
        if pose_seq and pose_seq.image_url:
            img_url = pose_seq.image_url
        elif pose_seq and pose_seq.declared_asana and pose_seq.declared_asana.image_url:
            img_url = pose_seq.declared_asana.image_url

        eval_item = eval_items_map.get(seq)
        is_valid = eval_item.is_valid if eval_item else True
        invalid_reason = eval_item.invalid_reason if eval_item and not eval_item.is_valid else ""

        score_item = all_score_items.get(seq)
        if not score_item:
            score_item = AsanaScoreItem.objects.create(
                submission=sub,
                sequence_order=seq,
                chest_a_execution=None,
                chest_a_bv=declared_bv,
                chest_b_execution=None,
                chest_b_bv=declared_bv,
                formation_score=None,
                execution_score=Decimal('0.00'),
                base_value=declared_bv,
                is_valid=is_valid,
                invalid_reason=invalid_reason,
                raw_item_score=Decimal('0.000'),
                effective_item_score=Decimal('0.000'),
                is_zero=False,
                is_draft=True,
                is_locked=False
            )
            all_score_items[seq] = score_item
        else:
            update_fields = []
            if score_item.is_valid != is_valid or score_item.invalid_reason != invalid_reason:
                score_item.is_valid = is_valid
                score_item.invalid_reason = invalid_reason
                update_fields.extend(['is_valid', 'invalid_reason'])
                if score_item.chest_a_execution is not None and score_item.chest_b_execution is not None:
                    calc_res = calculate_artistic_pair_item(
                        execution_1=score_item.chest_a_execution,
                        bv_1=score_item.chest_a_bv,
                        execution_2=score_item.chest_b_execution,
                        bv_2=score_item.chest_b_bv,
                        formation=score_item.formation_score or Decimal('0.00'),
                        is_invalid=not is_valid
                    )
                    score_item.effective_item_score = calc_res['effective_item_score']
                    update_fields.append('effective_item_score')
            if update_fields:
                score_item.save(update_fields=update_fields)

        is_completed = (
            score_item.chest_a_execution is not None and score_item.chest_b_execution is not None
        ) or score_item.is_zero or score_item.is_locked

        items_data.append({
            'seq': seq,
            'pose': pose_seq,
            'code': declared_code,
            'name': declared_name,
            'image_url': img_url,
            'score_item': score_item,
            'is_valid': is_valid,
            'invalid_reason': invalid_reason,
            'is_completed': is_completed,
            'is_zero': score_item.is_zero,
        })

    time_violation_map = get_time_violation_map(perf)
    asanas_json_list = []
    for d in items_data:
        tv = time_violation_map.get(d['seq'])
        asanas_json_list.append({
            'seq': d['seq'],
            'code': d['code'],
            'name': d['name'],
            'bv': float(d['score_item'].base_value),
            'p1': float(d['score_item'].chest_a_execution) if d['score_item'].chest_a_execution is not None else None,
            'p2': float(d['score_item'].chest_b_execution) if d['score_item'].chest_b_execution is not None else None,
            'form': float(d['score_item'].formation_score) if d['score_item'].formation_score is not None else None,
            'eff': float(d['score_item'].effective_item_score),
            'raw': float(d['score_item'].raw_item_score),
            'is_valid': d['is_valid'],
            'invalid_reason': d['invalid_reason'],
            'time_violation_label': tv['label'] if tv else '',
            'is_completed': d['is_completed'],
            'is_zero': d['score_item'].is_zero,
            'is_locked': d['score_item'].is_locked or sub.is_locked,
            'image_url': d['image_url'] or '',
        })
    asanas_json = json.dumps(asanas_json_list)

    score_item = all_score_items.get(current_seq)
    pose_a = AsanaSequenceItem.objects.filter(event_entry=entry, sequence_order=current_seq).first()
    pose_b = pose_a

    if request.method == 'POST' and sub and not sub.is_locked:
        is_ajax = (request.headers.get('x-requested-with') == 'XMLHttpRequest') or (request.POST.get('is_ajax') == '1')
        action = request.POST.get('action')

        dq_guard = _check_performance_disqualified_guard(perf, is_ajax=is_ajax, request=request)
        if dq_guard:
            return dq_guard

        item_seq = request.POST.get('item_seq')
        if item_seq:
            try:
                seq_idx = int(item_seq)
            except (ValueError, TypeError):
                seq_idx = current_seq
        else:
            seq_idx = current_seq

        raw_a = request.POST.get('chest_a_exec')
        raw_b = request.POST.get('chest_b_exec')
        raw_form = request.POST.get('formation_exec')

        # Strict 0.25 validation for Artistic Pair D scores
        pair_inputs_to_check = [
            ('chest_a_exec', raw_a, f"Player 1 execution score"),
            ('chest_b_exec', raw_b, f"Player 2 execution score"),
            ('formation_exec', raw_form, f"Formation execution score"),
        ]
        for field_name, raw_val, label in pair_inputs_to_check:
            if raw_val is not None and str(raw_val).strip() != '':
                try:
                    dec_val = Decimal(str(raw_val).strip())
                    if not is_quarter_point(dec_val):
                        msg = f"Invalid {label} entered. Scores must be in exact increments of 0.25 (e.g. 7.00, 7.25, 7.50, 7.75)."
                        if is_ajax:
                            return JsonResponse({'status': 'error', 'message': msg}, status=400)
                        messages.error(request, msg)
                        return redirect(f"/scoring/artistic-pair-d/?perf_id={perf.id}&seq={current_seq}")
                except Exception:
                    msg = f"Invalid format for {label}."
                    if is_ajax:
                        return JsonResponse({'status': 'error', 'message': msg}, status=400)
                    messages.error(request, msg)
                    return redirect(f"/scoring/artistic-pair-d/?perf_id={perf.id}&seq={current_seq}")

        for seq in range(1, total_items + 1):
            val_a = request.POST.get(f'p1_{seq}')
            val_b = request.POST.get(f'p2_{seq}')
            val_f = request.POST.get(f'form_{seq}')
            for val, label in [(val_a, f"Player 1 score for Asana #{seq}"), (val_b, f"Player 2 score for Asana #{seq}"), (val_f, f"Formation score for Asana #{seq}")]:
                if val is not None and str(val).strip() != '':
                    try:
                        dec_val = Decimal(str(val).strip())
                        if not is_quarter_point(dec_val):
                            msg = f"Invalid {label}. Scores must be in exact increments of 0.25."
                            if is_ajax:
                                return JsonResponse({'status': 'error', 'message': msg}, status=400)
                            messages.error(request, msg)
                            return redirect(f"/scoring/artistic-pair-d/?perf_id={perf.id}&seq={current_seq}")
                    except Exception:
                        pass

        target_item = all_score_items.get(seq_idx)
        if target_item and (raw_a is not None or raw_b is not None or raw_form is not None):
            a_exec = Decimal(raw_a) if raw_a is not None else target_item.chest_a_execution
            b_exec = Decimal(raw_b) if raw_b is not None else target_item.chest_b_execution
            form_exec = Decimal(raw_form) if raw_form is not None else target_item.formation_score

            a_exec = min(Decimal('10.00'), max(Decimal('0.00'), a_exec))
            b_exec = min(Decimal('10.00'), max(Decimal('0.00'), b_exec))
            form_exec = min(Decimal('10.00'), max(Decimal('0.00'), form_exec))

            calc_res = calculate_artistic_pair_item(
                execution_1=a_exec,
                bv_1=target_item.chest_a_bv,
                execution_2=b_exec,
                bv_2=target_item.chest_b_bv,
                formation=form_exec,
                is_invalid=not target_item.is_valid
            )
            target_item.chest_a_execution = a_exec
            target_item.chest_b_execution = b_exec
            target_item.formation_score = form_exec
            target_item.execution_score = calc_res['players_average']
            target_item.raw_item_score = calc_res['raw_item_score']
            target_item.effective_item_score = calc_res['effective_item_score']
            target_item.is_zero = (a_exec == Decimal('0.00') and b_exec == Decimal('0.00'))
            target_item.is_draft = True
            target_item.save(update_fields=['chest_a_execution', 'chest_b_execution', 'formation_score', 'execution_score', 'raw_item_score', 'effective_item_score', 'is_zero', 'is_draft'])

        # Support saving all 10 asanas if submitted in batch form
        for seq in range(1, total_items + 1):
            val_a = request.POST.get(f'p1_{seq}')
            val_b = request.POST.get(f'p2_{seq}')
            val_f = request.POST.get(f'form_{seq}')
            if val_a is not None and val_b is not None:
                s_item = all_score_items.get(seq)
                if s_item:
                    try:
                        ea = min(Decimal('10.00'), max(Decimal('0.00'), Decimal(val_a)))
                        eb = min(Decimal('10.00'), max(Decimal('0.00'), Decimal(val_b)))
                        ef = min(Decimal('10.00'), max(Decimal('0.00'), Decimal(val_f))) if val_f else s_item.formation_score
                    except Exception:
                        continue
                    calc_res = calculate_artistic_pair_item(
                        execution_1=ea,
                        bv_1=s_item.chest_a_bv,
                        execution_2=eb,
                        bv_2=s_item.chest_b_bv,
                        formation=ef,
                        is_invalid=not s_item.is_valid
                    )
                    s_item.chest_a_execution = ea
                    s_item.chest_b_execution = eb
                    s_item.formation_score = ef
                    s_item.execution_score = calc_res['players_average']
                    s_item.raw_item_score = calc_res['raw_item_score']
                    s_item.effective_item_score = calc_res['effective_item_score']
                    s_item.save(update_fields=['chest_a_execution', 'chest_b_execution', 'formation_score', 'execution_score', 'raw_item_score', 'effective_item_score'])

        # Recompute total
        total_eff = sum(item.effective_item_score for item in sub.items.all())
        total_raw = sum(item.raw_item_score for item in sub.items.all())
        sub.raw_total = total_raw
        sub.effective_total = total_eff
        sub.save(update_fields=['raw_total', 'effective_total'])

        if is_ajax:
            if action == 'submit_sheet':
                # Enforce mandatory scoring requirement: all 10 asanas must have scores entered for both players
                unscored_items = [
                    it.sequence_order for it in sub.items.all()
                    if (it.chest_a_execution is None or it.chest_b_execution is None) and not it.is_zero and not it.is_locked
                ]
                if unscored_items:
                    msg = f"Cannot submit sheet: Scores are missing for asana(s): {', '.join(str(s) for s in sorted(unscored_items))}. All scores are mandatory."
                    return JsonResponse({'status': 'error', 'message': msg}, status=400)

                sub.items.all().update(is_draft=False, is_submitted=True, is_locked=True, submitted_at=timezone.now())
                sub.is_draft = False
                sub.is_submitted = True
                sub.is_locked = True
                sub.submitted_at = timezone.now()
                sub.save()
                if sub.performance:
                    calculate_performance_score(sub.performance)
                return JsonResponse({
                    'status': 'success',
                    'action': 'submit_sheet',
                    'message': f"Artistic Pair D marks submitted and locked! Total: {total_eff:.3f}",
                    'total_effective': float(total_eff),
                    'is_locked': True,
                })
            else:
                saved_item = all_score_items.get(seq_idx)
                completed_count_now = sum(
                    1 for it in sub.items.all()
                    if (it.chest_a_execution is not None and it.chest_b_execution is not None) or it.is_zero or it.is_locked
                )
                return JsonResponse({
                    'status': 'success',
                    'action': 'save_item',
                    'seq': seq_idx,
                    'p1': float(saved_item.chest_a_execution) if (saved_item and saved_item.chest_a_execution is not None) else None,
                    'p2': float(saved_item.chest_b_execution) if (saved_item and saved_item.chest_b_execution is not None) else None,
                    'form': float(saved_item.formation_score) if (saved_item and saved_item.formation_score is not None) else None,
                    'effective_item_score': float(saved_item.effective_item_score) if saved_item else 0.0,
                    'raw_item_score': float(saved_item.raw_item_score) if saved_item else 0.0,
                    'total_effective': float(total_eff),
                    'is_completed': True if (saved_item and (saved_item.chest_a_execution is not None or saved_item.is_zero)) else False,
                    'completed_count': completed_count_now,
                })

        if action == 'submit_sheet':
            unscored_items = [
                it.sequence_order for it in sub.items.all()
                if (it.chest_a_execution is None or it.chest_b_execution is None) and not it.is_zero and not it.is_locked
            ]
            if unscored_items:
                messages.error(request, f"Cannot submit sheet: Scores are missing for asana(s): {', '.join(str(s) for s in sorted(unscored_items))}.")
                return redirect(f"/scoring/artistic-pair-d/?perf_id={perf.id}&seq={current_seq}")

            sub.items.all().update(is_draft=False, is_submitted=True, is_locked=True, submitted_at=timezone.now())
            sub.is_draft = False
            sub.is_submitted = True
            sub.is_locked = True
            sub.submitted_at = timezone.now()
            sub.save()
            if sub.performance:
                calculate_performance_score(sub.performance)
            messages.success(request, f"Artistic Pair D marks submitted and locked! Total: {total_eff:.3f}")
            return redirect(f"/scoring/artistic-pair-d/?perf_id={perf.id}&seq={current_seq}")
        else:
            messages.success(request, f"Artistic Pair marks saved for Item #{current_seq}.")
            next_seq = min(10, current_seq + 1)
            return redirect(f"/scoring/artistic-pair-d/?seq={next_seq}&perf_id={perf.id if perf else ''}")

    return render(request, 'scoring/artistic_pair_d.html', {
        'batch': batch,
        'entry': entry,
        'perf': perf,
        'sub': sub,
        'current_seq': current_seq,
        'score_item': score_item,
        'pose_a': pose_a,
        'pose_b': pose_b,
        'items_data': items_data,
        'asanas_json': asanas_json,
    })

@role_required(RoleChoices.ADMIN, RoleChoices.D_JUDGE, RoleChoices.CD, 'APPROVED_JUDGE')
def scoring_rhythmic_pair_d(request):
    """
    Implements 20_Rhythmic_Pair_D_Judge.png:
    Ten-item rhythmic pair scoring with shared BV calculation and compact result.
    Features:
    - All 10 asanas clickable with active & scored status pills
    - Instant client-side switching between asanas 1-10 without page reloads
    - Shared Base Value (BV) calculation: Average Execution ((P1 + P2)/2) * shared BV
    - Real-time debounced AJAX auto-saving and full sheet final submission
    - Preserves scores across all 10 asanas
    """
    import json
    perf_id = request.GET.get('perf_id')
    current_seq = int(request.GET.get('seq', 1))

    current_panel, seat_label, batch_or_resp = get_judge_panel_and_batch(
        request,
        seat_fields=['d1_judge', 'd2_judge', 'd3_judge', 'd4_judge', 'd5_judge', 'chief_judge'],
        event_type='RHYTHMIC_PAIR'
    )
    if isinstance(batch_or_resp, HttpResponse):
        return batch_or_resp

    batch = batch_or_resp

    if perf_id:
        perf = get_object_or_404(Performance, id=perf_id)
        entry = perf.event_entry
    else:
        entry = batch.entries.first() if batch and batch.entries.exists() else None
        if not entry and current_panel:
            entry = EventEntry.objects.filter(event_config=current_panel.event_config, age_category=current_panel.age_category, gender=current_panel.gender).first()
        if not entry:
            entry = EventEntry.objects.filter(event_config__event_type='RHYTHMIC_PAIR').first()
        perf, _ = Performance.objects.get_or_create(
            event_entry=entry,
            round_type=current_panel.round_type if current_panel else 'PRELIMINARY',
            defaults={'batch': batch, 'status': PerformanceStatus.IN_PROGRESS}
        ) if entry else (None, False)

    if not perf or not entry:
        messages.error(request, 'No Rhythmic Pair competitor found for this scoring session.')
        return render(request, 'scoring/rhythmic_pair_d.html', {'error': 'No competitor found'})

    is_admin_or_cd = is_system_admin(request.user) or ScopedRole.objects.filter(
        user=request.user, championship=get_active_championship(request), role=RoleChoices.CD
    ).exists()

    if not is_admin_or_cd and current_panel:
        user_seat = next((s for s in get_user_assigned_seats(request.user, is_active_only=True) if s['panel'].id == current_panel.id and s['role_group'] == 'D_JUDGE'), None)
        if user_seat:
            judge_role = user_seat['seat_code']
        else:
            return render(request, '403.html', {'message': "Access Denied: You do not hold an assigned D Judge seat on this panel."}, status=403)
    else:
        judge_role = seat_label.replace(' ', '_').upper() if seat_label else 'D1_JUDGE'
        if judge_role not in ['D1_JUDGE', 'D2_JUDGE', 'D3_JUDGE', 'D4_JUDGE', 'D5_JUDGE']:
            judge_role = 'D1_JUDGE'

    sub, _ = JudgeSubmission.objects.get_or_create(
        performance=perf,
        judge_role=judge_role,
        version=1,
        defaults={'judge': request.user, 'is_draft': True, 'raw_total': Decimal('0.000'), 'effective_total': Decimal('0.000')}
    )
    if request.user.is_authenticated and (is_admin_or_cd or sub.judge == request.user):
        if sub.judge != request.user and not sub.is_locked and not is_admin_or_cd:
            sub.judge = request.user
            sub.save(update_fields=['judge'])
    elif not is_admin_or_cd and sub.judge != request.user:
        AuditLog.log(
            action='SECURITY_WORKSPACE_TAMPER',
            resource_type='JudgeSubmission',
            resource_id=sub.id,
            details={'user_id': request.user.id, 'owner_id': sub.judge_id if sub.judge else None},
            user=request.user,
            ip_address=request.META.get('REMOTE_ADDR')
        )
        return render(request, '403.html', {'message': "Access Denied: Cannot access another judge's workspace."}, status=403)

    total_items = 10
    if current_seq < 1:
        current_seq = 1
    if current_seq > total_items:
        current_seq = total_items

    # Fetch Evaluator validity mappings for this entry
    eval_items_map = {}
    eval_sub = JudgeSubmission.objects.filter(performance=perf, judge_role='EVALUATOR').first()
    if eval_sub:
        for itm in eval_sub.items.all():
            eval_items_map[itm.sequence_order] = itm

    # Ensure all 10 AsanaScoreItem records exist
    all_score_items = {}
    for item in sub.items.all():
        all_score_items[item.sequence_order] = item

    items_data = []
    for seq in range(1, total_items + 1):
        pose_seq = AsanaSequenceItem.objects.filter(event_entry=entry, sequence_order=seq).first()
        declared_bv = pose_seq.declared_bv if pose_seq and pose_seq.declared_bv else Decimal('0.80')
        declared_code = pose_seq.declared_code if pose_seq and pose_seq.declared_code else f"ASANA-{seq:02d}"
        declared_name = pose_seq.declared_name if pose_seq and pose_seq.declared_name else f"Asana #{seq}"

        img_url = None
        if pose_seq and pose_seq.image_url:
            img_url = pose_seq.image_url
        elif pose_seq and pose_seq.declared_asana and pose_seq.declared_asana.image_url:
            img_url = pose_seq.declared_asana.image_url

        eval_item = eval_items_map.get(seq)
        is_valid = eval_item.is_valid if eval_item else True
        invalid_reason = eval_item.invalid_reason if eval_item and not eval_item.is_valid else ""

        score_item = all_score_items.get(seq)
        if not score_item:
            score_item = AsanaScoreItem.objects.create(
                submission=sub,
                sequence_order=seq,
                chest_a_execution=None,
                chest_a_bv=declared_bv,
                chest_b_execution=None,
                chest_b_bv=declared_bv,
                execution_score=Decimal('0.00'),
                base_value=declared_bv,
                formation_score=Decimal('0.00'),
                is_valid=is_valid,
                invalid_reason=invalid_reason,
                raw_item_score=Decimal('0.000'),
                effective_item_score=Decimal('0.000'),
                is_zero=False,
                is_draft=True,
                is_locked=False
            )
            all_score_items[seq] = score_item
        else:
            update_fields = []
            if score_item.base_value != declared_bv:
                score_item.base_value = declared_bv
                score_item.chest_a_bv = declared_bv
                score_item.chest_b_bv = declared_bv
                update_fields.extend(['base_value', 'chest_a_bv', 'chest_b_bv'])
            if score_item.is_valid != is_valid or score_item.invalid_reason != invalid_reason:
                score_item.is_valid = is_valid
                score_item.invalid_reason = invalid_reason
                update_fields.extend(['is_valid', 'invalid_reason'])

            if score_item.chest_a_execution is not None and score_item.chest_b_execution is not None:
                avg_exec = (score_item.chest_a_execution + score_item.chest_b_execution) / Decimal('2.0')
                raw = round(avg_exec * score_item.base_value, 3)
                eff = Decimal('0.000') if not is_valid else raw
            else:
                avg_exec = Decimal('0.00')
                raw = Decimal('0.000')
                eff = Decimal('0.000')

            if score_item.execution_score != avg_exec:
                score_item.execution_score = avg_exec
                update_fields.append('execution_score')
            if score_item.raw_item_score != raw:
                score_item.raw_item_score = raw
                update_fields.append('raw_item_score')
            if score_item.effective_item_score != eff:
                score_item.effective_item_score = eff
                update_fields.append('effective_item_score')
            if update_fields:
                score_item.save(update_fields=update_fields)

        is_completed = (
            score_item.chest_a_execution is not None and score_item.chest_b_execution is not None
        ) or score_item.is_zero or score_item.is_locked

        items_data.append({
            'seq': seq,
            'pose': pose_seq,
            'code': declared_code,
            'name': declared_name,
            'image_url': img_url,
            'score_item': score_item,
            'is_valid': is_valid,
            'invalid_reason': invalid_reason,
            'is_completed': is_completed,
            'is_zero': score_item.is_zero,
        })

    time_violation_map = get_time_violation_map(perf)
    asanas_json_list = []
    for d in items_data:
        tv = time_violation_map.get(d['seq'])
        asanas_json_list.append({
            'seq': d['seq'],
            'code': d['code'],
            'name': d['name'],
            'bv': float(d['score_item'].base_value),
            'time_violation_label': tv['label'] if tv else '',
            'p1': float(d['score_item'].chest_a_execution) if d['score_item'].chest_a_execution is not None else None,
            'p2': float(d['score_item'].chest_b_execution) if d['score_item'].chest_b_execution is not None else None,
            'avg_exec': float(d['score_item'].execution_score) if d['score_item'].execution_score is not None else None,
            'eff': float(d['score_item'].effective_item_score),
            'raw': float(d['score_item'].raw_item_score),
            'is_valid': d['is_valid'],
            'invalid_reason': d['invalid_reason'],
            'is_completed': d['is_completed'],
            'is_zero': d['score_item'].is_zero,
            'is_locked': d['score_item'].is_locked or sub.is_locked,
            'image_url': d['image_url'] or '',
        })
    asanas_json = json.dumps(asanas_json_list)

    score_item = all_score_items.get(current_seq)
    pose = AsanaSequenceItem.objects.filter(event_entry=entry, sequence_order=current_seq).first()

    if request.method == 'POST' and sub and not sub.is_locked:
        is_ajax = (request.headers.get('x-requested-with') == 'XMLHttpRequest') or (request.POST.get('is_ajax') == '1')
        action = request.POST.get('action')

        dq_guard = _check_performance_disqualified_guard(perf, is_ajax=is_ajax, request=request)
        if dq_guard:
            return dq_guard

        item_seq = request.POST.get('item_seq')
        if item_seq:
            try:
                seq_idx = int(item_seq)
            except (ValueError, TypeError):
                seq_idx = current_seq
        else:
            seq_idx = current_seq

        raw_p1 = request.POST.get('chest_a_exec')
        raw_p2 = request.POST.get('chest_b_exec')
        raw_bv = request.POST.get('bv_score')

        # Strict 0.25 validation for Rhythmic Pair D execution scores
        for raw_val, label in [(raw_p1, "Player 1 execution score"), (raw_p2, "Player 2 execution score")]:
            if raw_val is not None and str(raw_val).strip() != '':
                try:
                    dec_val = Decimal(str(raw_val).strip())
                    if not is_quarter_point(dec_val):
                        msg = f"Invalid {label} entered. Scores must be in exact increments of 0.25 (e.g. 7.00, 7.25, 7.50, 7.75)."
                        if is_ajax:
                            return JsonResponse({'status': 'error', 'message': msg}, status=400)
                        messages.error(request, msg)
                        return redirect(f"/scoring/rhythmic-pair-d/?perf_id={perf.id}&seq={current_seq}")
                except Exception:
                    msg = f"Invalid format for {label}."
                    if is_ajax:
                        return JsonResponse({'status': 'error', 'message': msg}, status=400)
                    messages.error(request, msg)
                    return redirect(f"/scoring/rhythmic-pair-d/?perf_id={perf.id}&seq={current_seq}")

        # Check mandatory scoring on submit_sheet
        if action == 'submit_sheet':
            unentered = [it for it in sub.items.all() if (it.chest_a_execution is None or it.chest_b_execution is None) and not it.is_zero and not it.is_locked]
            if unentered:
                msg = f"Cannot submit sheet: {len(unentered)} asana(s) have unentered scores. Every asana must be scored before submission."
                if is_ajax:
                    return JsonResponse({'status': 'error', 'message': msg}, status=400)
                messages.error(request, msg)
                return redirect(f"/scoring/rhythmic-pair-d/?perf_id={perf.id}&seq={current_seq}")

        c_item = all_score_items.get(seq_idx)
        if c_item and (raw_p1 is not None or raw_p2 is not None):
            p1_val = None
            if raw_p1 is not None and str(raw_p1).strip() != '':
                try:
                    p1_val = min(Decimal('10.00'), max(Decimal('0.00'), Decimal(str(raw_p1).strip())))
                except Exception:
                    p1_val = c_item.chest_a_execution
            elif raw_p1 is not None and str(raw_p1).strip() == '':
                p1_val = None
            else:
                p1_val = c_item.chest_a_execution

            p2_val = None
            if raw_p2 is not None and str(raw_p2).strip() != '':
                try:
                    p2_val = min(Decimal('10.00'), max(Decimal('0.00'), Decimal(str(raw_p2).strip())))
                except Exception:
                    p2_val = c_item.chest_b_execution
            elif raw_p2 is not None and str(raw_p2).strip() == '':
                p2_val = None
            else:
                p2_val = c_item.chest_b_execution

            if raw_bv is not None:
                try:
                    bv_val = Decimal(raw_bv)
                except Exception:
                    bv_val = c_item.base_value
            else:
                bv_val = c_item.base_value

            if p1_val is not None and p2_val is not None:
                avg_exec = (p1_val + p2_val) / Decimal('2.0')
                raw_score = round(avg_exec * bv_val, 3)
                eff_score = Decimal('0.000') if not c_item.is_valid else raw_score
                is_zero_val = (p1_val == Decimal('0.00') and p2_val == Decimal('0.00'))
            else:
                avg_exec = None
                raw_score = Decimal('0.000')
                eff_score = Decimal('0.000')
                is_zero_val = False

            c_item.chest_a_execution = p1_val
            c_item.chest_a_bv = bv_val
            c_item.chest_b_execution = p2_val
            c_item.chest_b_bv = bv_val
            c_item.execution_score = avg_exec
            c_item.base_value = bv_val
            c_item.raw_item_score = raw_score
            c_item.effective_item_score = eff_score
            c_item.is_zero = is_zero_val
            c_item.save()

        # Recalculate submission totals
        total_raw = sum(it.raw_item_score for it in sub.items.all())
        total_eff = sum(it.effective_item_score for it in sub.items.all())
        sub.raw_total = total_raw
        sub.effective_total = total_eff
        sub.save(update_fields=['raw_total', 'effective_total'])

        if is_ajax:
            if action == 'submit_sheet':
                sub.items.all().update(is_draft=False, is_submitted=True, is_locked=True, submitted_at=timezone.now())
                sub.is_draft = False
                sub.is_submitted = True
                sub.is_locked = True
                sub.submitted_at = timezone.now()
                sub.save()
                if sub.performance:
                    calculate_performance_score(sub.performance)
                return JsonResponse({
                    'status': 'success',
                    'action': 'submit_sheet',
                    'message': f"Rhythmic Pair D marks submitted and locked! Total: {total_eff:.3f}",
                    'total_effective': float(total_eff),
                    'is_locked': True,
                })
            else:
                saved_item = all_score_items.get(seq_idx)
                completed_count_now = sum(1 for it in sub.items.all() if (it.chest_a_execution is not None and it.chest_b_execution is not None) or it.is_zero or it.is_locked)
                is_item_done = bool(saved_item and ((saved_item.chest_a_execution is not None and saved_item.chest_b_execution is not None) or saved_item.is_zero or saved_item.is_locked))
                return JsonResponse({
                    'status': 'success',
                    'action': 'save_item',
                    'seq': seq_idx,
                    'p1': float(saved_item.chest_a_execution) if (saved_item and saved_item.chest_a_execution is not None) else None,
                    'p2': float(saved_item.chest_b_execution) if (saved_item and saved_item.chest_b_execution is not None) else None,
                    'avg_exec': float(saved_item.execution_score) if (saved_item and saved_item.execution_score is not None) else None,
                    'bv': float(saved_item.base_value) if (saved_item and saved_item.base_value is not None) else 0.0,
                    'effective_item_score': float(saved_item.effective_item_score) if saved_item else 0.0,
                    'raw_item_score': float(saved_item.raw_item_score) if saved_item else 0.0,
                    'total_effective': float(total_eff),
                    'is_completed': is_item_done,
                    'completed_count': completed_count_now,
                })

        if action == 'submit_sheet':
            sub.items.all().update(is_draft=False, is_submitted=True, is_locked=True, submitted_at=timezone.now())
            sub.is_draft = False
            sub.is_submitted = True
            sub.is_locked = True
            sub.submitted_at = timezone.now()
            sub.save()
            if sub.performance:
                calculate_performance_score(sub.performance)
            messages.success(request, f"Rhythmic Pair D marks submitted and locked! Total: {total_eff:.3f}")
            return redirect(f"/scoring/rhythmic-pair-d/?perf_id={perf.id}&seq={current_seq}")
        else:
            messages.success(request, f"Rhythmic Pair marks saved for Item #{current_seq}.")
            next_seq = min(10, current_seq + 1)
            return redirect(f"/scoring/rhythmic-pair-d/?seq={next_seq}&perf_id={perf.id if perf else ''}")

    # Calculate totals for rendering
    total_effective = sum(d['score_item'].effective_item_score for d in items_data)
    completed_count = sum(1 for d in items_data if d['is_completed'])

    return render(request, 'scoring/rhythmic_pair_d.html', {
        'batch': batch,
        'entry': entry,
        'perf': perf,
        'sub': sub,
        'current_seq': current_seq,
        'total_items': total_items,
        'score_item': score_item,
        'pose': pose,
        'items_data': items_data,
        'asanas_json': asanas_json,
        'total_effective': total_effective,
        'completed_count': completed_count,
        'is_locked': sub.is_locked,
    })

@role_required(RoleChoices.ADMIN, RoleChoices.TIME_JUDGE, RoleChoices.CD, 'APPROVED_JUDGE')
def scoring_traditional_time(request):
    """
    Implements 33_Traditional_Time_Judge.png:
    Independent batch timers (up to 5 athletes earlier rounds, 3 in final),
    with 7-item timing log, manual entry, attempts, and COP Annexure A & B timing tables.
    """
    current_panel, seat_label, batch_or_resp = get_judge_panel_and_batch(
        request,
        seat_fields=['time_judge', 'time_judge_2'],
        event_type='TRADITIONAL',
        judge_role='TIME_JUDGE'
    )
    if isinstance(batch_or_resp, HttpResponse):
        return batch_or_resp

    batch = batch_or_resp
    entries = list(batch.entries.all()[:5])
    try:
        current_seq = int(request.GET.get('seq', 1))
    except:
        current_seq = 1
    current_seq = max(1, min(7, current_seq))

    round_type = batch.panel.round_type if (batch and batch.panel) else 'PRELIMINARY'
    comp_count = get_traditional_compulsory_count(round_type)
    is_compulsory = (current_seq <= comp_count)
    target_hold = get_traditional_target_hold(round_type, is_compulsory)

    submissions = {}
    entry_subs = {}
    for e in entries:
        perf, _ = Performance.objects.get_or_create(
            event_entry=e,
            round_type=round_type,
            defaults={'batch': batch, 'status': PerformanceStatus.IN_PROGRESS}
        )
        sub, _ = JudgeSubmission.objects.get_or_create(
            performance=perf,
            judge_role='TIME_JUDGE',
            version=1,
            defaults={'judge': request.user, 'is_draft': True}
        )
        entry_subs[e.id] = (perf, sub)
        pose_seq = AsanaSequenceItem.objects.filter(event_entry=e, sequence_order=current_seq, round_type=round_type).first()
        if not pose_seq:
            pose_seq = AsanaSequenceItem.objects.filter(event_entry=e, sequence_order=current_seq).first()
        is_comp, bv_val = resolve_asana_compulsory_and_bv(e, round_type, current_seq, pose_seq)
        entry_target_hold = get_traditional_target_hold(round_type, is_comp)
        item, _ = AsanaScoreItem.objects.get_or_create(
            submission=sub,
            sequence_order=current_seq,
            defaults={'hold_duration_seconds': entry_target_hold, 'timing_contribution': Decimal('2.00')}
        )
        submissions[e.id] = {
            'entry': e,
            'perf': perf,
            'sub': sub,
            'item': item,
            'pose': pose_seq,
            'declared_code': pose_seq.declared_code if pose_seq else "ASANA",
            'declared_name': pose_seq.declared_name if pose_seq else "Declared Asana",
            'is_compulsory': is_comp,
            'base_value': bv_val
        }

    # Sequence progress tabs tracking committed/locked items
    sub_ids = [sub.id for perf, sub in entry_subs.values()]
    locked_items = set(AsanaScoreItem.objects.filter(
        submission_id__in=sub_ids,
        is_locked=True
    ).values_list('submission_id', 'sequence_order'))

    entry_count = len(entries)
    sequence_tabs = []
    for seq_num in range(1, 8):
        seq_locked_count = sum(1 for sub_id in sub_ids if (sub_id, seq_num) in locked_items)
        sequence_tabs.append({
            'seq': seq_num,
            'is_current': seq_num == current_seq,
            'is_locked': seq_locked_count == entry_count if entry_count else False,
            'is_partial': 0 < seq_locked_count < entry_count,
        })

    if request.method == 'POST':
        action = request.POST.get('action')
        non_dq_entries = [
            e for e in entries
            if submissions[e.id]['perf'].status != PerformanceStatus.DISQUALIFIED
        ]
        if entries and not non_dq_entries:
            messages.error(request, "Cannot score timing: all competitors in this batch are currently DISQUALIFIED.")
            return redirect(request.get_full_path())

        for e in entries:
            if submissions[e.id]['perf'].status == PerformanceStatus.DISQUALIFIED:
                continue
            hold_raw = request.POST.get(f'hold_{e.id}', '0').strip()
            try:
                hold_secs = Decimal(str(int(round(float(hold_raw))))) if hold_raw else Decimal('0.00')
            except Exception:
                hold_secs = Decimal('0.00')
            hold_secs = max(Decimal('0.00'), hold_secs)
            try:
                attempt_num = int(request.POST.get(f'attempt_{e.id}', '1'))
            except:
                attempt_num = 1

            pose_seq = AsanaSequenceItem.objects.filter(event_entry=e, sequence_order=current_seq).first()
            is_comp, _ = resolve_asana_compulsory_and_bv(e, round_type, current_seq, pose_seq)
            e_target = get_traditional_target_hold(round_type, is_comp)
            if not is_comp and pose_seq and getattr(pose_seq, 'declared_hold_time', None):
                e_target = pose_seq.declared_hold_time

            contrib = calculate_traditional_timing_contribution(hold_secs, e_target, attempt=attempt_num)
            sub = submissions[e.id]['sub']
            is_item_locked = (action in ['submit_item_next', 'submit_final_batch'])
            time_item, _ = AsanaScoreItem.objects.update_or_create(
                submission=sub,
                sequence_order=current_seq,
                defaults={
                    'hold_duration_seconds': hold_secs,
                    'attempt_number': attempt_num,
                    'timing_contribution': contrib,
                    'effective_item_score': contrib,
                    'is_draft': not is_item_locked,
                    'is_submitted': is_item_locked,
                    'is_locked': is_item_locked,
                }
            )

            # Synchronize timing contribution to D-Judges for this athlete
            d_items = AsanaScoreItem.objects.filter(
                submission__performance=sub.performance,
                submission__judge_role__startswith='D',
                sequence_order=current_seq
            )
            for d_item in d_items:
                d_item.timing_contribution = contrib
                if d_item.posture_score is not None and d_item.stability_score is not None:
                    raw_calc = (d_item.posture_score + d_item.stability_score + contrib) * d_item.base_value
                    d_item.raw_item_score = raw_calc
                    if not d_item.is_valid:
                        d_item.effective_item_score = Decimal('0.000')
                    elif contrib <= Decimal('0.00'):
                        d_item.effective_item_score = Decimal('0.000')
                    else:
                        d_item.effective_item_score = raw_calc
                else:
                    d_item.raw_item_score = Decimal('0.000')
                    d_item.effective_item_score = Decimal('0.000')
                d_item.save(update_fields=['timing_contribution', 'raw_item_score', 'effective_item_score'])

        if action == 'submit_final_batch':
            for e in entries:
                sub = submissions[e.id]['sub']
                sub.is_draft = False
                sub.is_submitted = True
                sub.is_locked = True
                sub.submitted_at = timezone.now()
                total = sum(i.timing_contribution for i in sub.items.all())
                sub.raw_total = total
                sub.effective_total = total
                sub.save()
                if sub.performance:
                    calculate_performance_score(sub.performance)
            messages.success(request, f"Traditional Time score sheet finalized and locked for Batch #{batch.batch_number}!")
            return redirect(f"{request.path}?review=1")
        elif action == 'submit_item_next':
            messages.success(request, f"Timing saved for Asana #{current_seq}.")
            next_seq = min(7, current_seq + 1)
            redirect_url = f"{request.path}?seq={next_seq}"
            if request.GET.get('panel_id'):
                redirect_url += f"&panel_id={request.GET.get('panel_id')}"
            return redirect(redirect_url)
        else:
            messages.success(request, f"Timing draft saved for Asana #{current_seq}.")
            redirect_url = f"{request.path}?seq={current_seq}"
            if request.GET.get('panel_id'):
                redirect_url += f"&panel_id={request.GET.get('panel_id')}"
            return redirect(redirect_url)

    return render(request, 'scoring/traditional_time.html', {
        'batch': batch,
        'entries': entries,
        'current_seq': current_seq,
        'sequence_tabs': sequence_tabs,
        'submissions': submissions,
        'is_compulsory': is_compulsory,
        'target_hold': target_hold,
    })

@role_required(RoleChoices.ADMIN, RoleChoices.TIME_JUDGE, RoleChoices.CD, 'APPROVED_JUDGE')
def scoring_music_time(request):
    """
    Implements Artistic Single Pair Time Judge Desk:
    - Displays all 10 asanas on a single screen with actual reference photographs, asana codes, manual duration entry, TA marks, and status badges.
    - Manual individual hold-time entry only (no individual stopwatches).
    - Automatically calculates TA marks: >= 5.0s -> 0.50 marks; < 5.0s -> 0.00 marks.
    - Holds < 5.0s flag the item for invalidity across D Judges in composite scoring.
    - Universal whole-performance stopwatch (TW) positioned at the bottom of the interface.
    - COP TW brackets: <150s = 0, 150-160s = 3, 161-170s = 4, 171-180s = 5; >180s = 0.50 marks/sec overtime deduction.
    - Two Time Judge reconciliation (T1 & T2) preserved separately.
    - AJAX auto-save and manual Save Draft / Submit Sheet actions.
    """
    perf_id = request.GET.get('perf_id')
    panel_id_param = request.GET.get('panel_id')
    role_param = request.GET.get('judge_role', '').strip().upper()
    current_panel = None
    seat_label = None
    batch = None

    if panel_id_param:
        current_panel = JudgePanel.objects.filter(id=panel_id_param).first()
    
    # 1. Resolve panel & active batch if perf_id not explicitly given
    if perf_id:
        perf = get_object_or_404(Performance, id=perf_id)
        entry = perf.event_entry
        round_type = perf.round_type
        batch = perf.batch
        if not current_panel and batch:
            current_panel = batch.panel
    else:
        current_panel, seat_label, batch_or_resp = get_judge_panel_and_batch(
            request,
            seat_fields=['time_judge', 'time_judge_2'],
            judge_role=role_param if role_param in ['TIME_JUDGE', 'TIME_JUDGE_2'] else None
        )
        if isinstance(batch_or_resp, HttpResponse):
            return batch_or_resp

        batch = batch_or_resp
        entry_id = request.GET.get('entry_id')
        if entry_id and batch and batch.entries.filter(id=entry_id).exists():
            entry = batch.entries.filter(id=entry_id).first()
        elif batch and batch.entries.exists():
            entry = batch.entries.first()
        else:
            entry = EventEntry.objects.filter(event_config__event_type__icontains='ARTISTIC').first()

        round_type = current_panel.round_type if current_panel else 'PRELIMINARY'
        perf, _ = Performance.objects.get_or_create(
            event_entry=entry,
            round_type=round_type,
            defaults={'batch': batch, 'status': PerformanceStatus.IN_PROGRESS}
        ) if entry else (None, False)

    if not perf or not entry:
        messages.error(request, 'No active competitor found for this timing session.')
        return render(request, 'scoring/music_time.html', {'error': 'No competitor found'})

    round_type = perf.round_type

    # Precise role resolution for Time Judge 1 vs Time Judge 2
    is_admin_or_cd = is_system_admin(request.user) or ScopedRole.objects.filter(
        user=request.user, championship=get_active_championship(request), role=RoleChoices.CD
    ).exists()

    if not is_admin_or_cd and current_panel:
        user_seat = next((s for s in get_user_assigned_seats(request.user, is_active_only=True) if s['panel'].id == current_panel.id and s['role_group'] == 'TIME_JUDGE'), None)
        if user_seat:
            judge_role = user_seat['seat_code']
            seat_label = user_seat['seat_label']
        else:
            return render(request, '403.html', {'message': "Access Denied: You do not hold an assigned Time Judge seat on this panel."}, status=403)
    elif role_param in ['TIME_JUDGE', 'TIME_JUDGE_2']:
        judge_role = role_param
        seat_label = 'Time Judge 2' if judge_role == 'TIME_JUDGE_2' else 'Time Judge 1'
    elif current_panel and current_panel.time_judge_2_id == request.user.id:
        judge_role = 'TIME_JUDGE_2'
        seat_label = 'Time Judge 2'
    elif current_panel and current_panel.time_judge_id == request.user.id:
        judge_role = 'TIME_JUDGE'
        seat_label = 'Time Judge 1'
    elif seat_label and ('2' in seat_label or 'TWO' in seat_label.upper()):
        judge_role = 'TIME_JUDGE_2'
        seat_label = 'Time Judge 2'
    else:
        judge_role = 'TIME_JUDGE'
        seat_label = 'Time Judge 1'

    sub, _ = JudgeSubmission.objects.get_or_create(
        performance=perf,
        judge_role=judge_role,
        version=1,
        defaults={'judge': request.user, 'is_draft': True, 'raw_total': Decimal('0.00'), 'effective_total': Decimal('0.000')}
    )
    if request.user.is_authenticated and (is_admin_or_cd or sub.judge == request.user):
        if sub.judge != request.user and not sub.is_locked and not is_admin_or_cd:
            sub.judge = request.user
            sub.save(update_fields=['judge'])
    elif not is_admin_or_cd and sub.judge != request.user:
        AuditLog.log(
            action='SECURITY_WORKSPACE_TAMPER',
            resource_type='JudgeSubmission',
            resource_id=sub.id,
            details={'user_id': request.user.id, 'owner_id': sub.judge_id if sub.judge else None},
            user=request.user,
            ip_address=request.META.get('REMOTE_ADDR')
        )
        return render(request, '403.html', {'message': "Access Denied: Cannot access another judge's workspace."}, status=403)

    # Check for active CD Correction Grant on this submission
    from corrections.models import CDCorrectionGrant, GrantStatus
    active_correction_grant = CDCorrectionGrant.objects.filter(
        judge_submission=sub,
        status=GrantStatus.OPEN
    ).select_related('granted_by').first()

    total_items = 10

    # Fetch sequence items (all 10 asanas) for this event entry
    seq_items = list(AsanaSequenceItem.objects.filter(
        event_entry=entry,
        round_type=round_type
    ).order_by('sequence_order'))
    if not seq_items:
        seq_items = list(AsanaSequenceItem.objects.filter(
            event_entry=entry
        ).order_by('sequence_order'))

    seq_map = {item.sequence_order: item for item in seq_items}

    # Fetch or create all 10 AsanaScoreItem objects for this submission
    score_items_map = {}
    for item in sub.items.all():
        score_items_map[item.sequence_order] = item

    items_data = []
    ta_valid_count = 0
    completed_holds_count = 0

    for seq in range(1, total_items + 1):
        score_item = score_items_map.get(seq)
        if not score_item:
            score_item, _ = AsanaScoreItem.objects.get_or_create(
                submission=sub,
                sequence_order=seq,
                defaults={'hold_duration_seconds': Decimal('0.00'), 'timing_contribution': Decimal('0.00')}
            )
            score_items_map[seq] = score_item

        pose = seq_map.get(seq)
        hold_secs = score_item.hold_duration_seconds or Decimal('0.00')
        is_completed = (hold_secs > Decimal('0.00') or score_item.is_zero)
        is_valid = (hold_secs >= Decimal('5.00'))
        
        if is_completed:
            completed_holds_count += 1
        if is_valid:
            ta_valid_count += 1

        items_data.append({
            'seq': seq,
            'score_item': score_item,
            'pose': pose,
            'hold_duration': float(hold_secs),
            'is_valid': is_valid,
            'is_completed': is_completed,
            'ta_marks': 0.50 if is_valid else 0.00,
        })

    # Handle POST submission (both standard form submission and AJAX auto-save)
    if request.method == 'POST' and sub:
        action = request.POST.get('action') # 'auto_save', 'save_draft', 'submit_sheet'
        is_ajax = (request.headers.get('X-Requested-With') == 'XMLHttpRequest' or action == 'auto_save')

        dq_guard = _check_performance_disqualified_guard(perf, is_ajax=is_ajax, request=request)
        if dq_guard:
            return dq_guard

        if perf and perf.status == PerformanceStatus.HELD:
            msg = "Performance is currently ON HOLD by Stage Manager. Timing actions are temporarily paused."
            if is_ajax:
                return JsonResponse({'status': 'error', 'message': msg}, status=403)
            messages.warning(request, msg)
            return redirect(request.get_full_path())

        if perf and perf.status == PerformanceStatus.STOPPED_PENDING_DECISION:
            msg = "Performance has been STOPPED by Stage Manager. Timing desks are locked pending official decision."
            if is_ajax:
                return JsonResponse({'status': 'error', 'message': msg}, status=403)
            messages.error(request, msg)
            return redirect(request.get_full_path())

        # 1. Update whole performance duration (TW) - Whole seconds only (no milliseconds/decimals)
        raw_dur = request.POST.get('routine_duration', '').strip()
        try:
            routine_duration = Decimal(str(int(round(float(raw_dur))))) if raw_dur else Decimal(str(int(round(float(sub.raw_total or 0)))))
        except Exception:
            routine_duration = Decimal(str(int(round(float(sub.raw_total or 0)))))
        routine_duration = max(Decimal('0.00'), routine_duration)

        # 2. Update hold durations for all 10 asanas - Whole seconds only (no milliseconds/decimals)
        updated_seq = None
        for itm_info in items_data:
            s_num = itm_info['seq']
            h_key = f'hold_{s_num}'
            if h_key in request.POST:
                h_val_raw = request.POST.get(h_key, '').strip()
                try:
                    h_val = Decimal(str(int(round(float(h_val_raw))))) if h_val_raw else Decimal('0.00')
                except Exception:
                    h_val = Decimal(str(int(round(float(itm_info['hold_duration'])))))
                
                h_val = max(Decimal('0.00'), min(Decimal('120.00'), h_val))
                score_item = itm_info['score_item']
                score_item.hold_duration_seconds = h_val
                is_val = (h_val >= Decimal('5.00'))
                score_item.timing_contribution = Decimal('0.50') if is_val else Decimal('0.00')
                score_item.is_valid = is_val
                if h_val == Decimal('0.00') and h_val_raw == '0':
                    score_item.is_zero = True
                elif h_val > Decimal('0.00'):
                    score_item.is_zero = False
                
                if action == 'submit_sheet':
                    score_item.is_draft = False
                    score_item.is_submitted = True
                    score_item.is_locked = True
                else:
                    score_item.is_draft = True

                score_item.save(update_fields=['hold_duration_seconds', 'timing_contribution', 'is_valid', 'is_zero', 'is_draft', 'is_submitted', 'is_locked'])
                updated_seq = s_num

        # Recalculate marks under COP
        tw_marks = calculate_tw_marks(routine_duration)
        ot_secs = max(0, int(round(routine_duration)) - 180)
        ot_deduction = Decimal(str(ot_secs)) * Decimal('0.500')

        # Recount valid holds from saved items
        all_hold_items = AsanaScoreItem.objects.filter(submission=sub)
        final_ta_valid = all_hold_items.filter(hold_duration_seconds__gte=Decimal('5.00')).count()
        ta_marks = min(Decimal('5.000'), Decimal(str(final_ta_valid)) * Decimal('0.500'))
        total_timing_score = max(Decimal('0.000'), tw_marks + ta_marks - ot_deduction)

        sub.raw_total = routine_duration
        sub.effective_total = total_timing_score

        if action == 'submit_sheet':
            sub.is_draft = False
            sub.is_submitted = True
            sub.is_locked = True
            sub.submitted_at = timezone.now()

            # Handle CD correction grant closure if resubmitted under grant
            if active_correction_grant and active_correction_grant.status == GrantStatus.OPEN:
                from corrections.services import build_submission_snapshot
                sub.version += 1
                corrected_snap = build_submission_snapshot(sub)
                active_correction_grant.status = GrantStatus.RESUBMITTED
                active_correction_grant.resubmitted_at = timezone.now()
                active_correction_grant.resubmitted_by = request.user
                active_correction_grant.corrected_snapshot = corrected_snap
                active_correction_grant.save(update_fields=['status', 'resubmitted_at', 'resubmitted_by', 'corrected_snapshot'])

                AuditLog.log(
                    action='CORRECTION_RESUBMITTED_AND_LOCKED',
                    resource_type='CDCorrectionGrant',
                    resource_id=str(active_correction_grant.id),
                    details={
                        'grant_id': active_correction_grant.id,
                        'performance_id': sub.performance_id,
                        'chest_number': sub.performance.chest_number,
                        'judge_role': sub.judge_role,
                        'judge_user': request.user.username,
                        'version': sub.version,
                    },
                    user=request.user
                )

            sub.save(update_fields=['raw_total', 'effective_total', 'is_draft', 'is_submitted', 'is_locked', 'submitted_at', 'version'])
            auto_dq_info = {'auto_disqualified': False}
            if sub.performance:
                calculate_performance_score(sub.performance)
                auto_dq_res = evaluate_automatic_time_disqualification(
                    sub.performance,
                    triggered_by_user=request.user,
                    ip_address=request.META.get('REMOTE_ADDR'),
                )
                if auto_dq_res.get('triggered'):
                    sub.performance.refresh_from_db()
                    calculate_performance_score(sub.performance)
                    auto_dq_info = {
                        'auto_disqualified': True,
                        'dq_reason': 'Exceeded permitted performance time',
                        'dq_source': 'Automatic Time Judge',
                        'reconciled_tw_seconds': auto_dq_res.get('reconciled_tw_seconds'),
                    }

            if is_ajax:
                payload = {
                    'status': 'success',
                    'action': 'submit_sheet',
                    'message': f'Timing sheet submitted and locked! TW: {tw_marks:.2f}, TA: {ta_marks:.2f}, Net: {total_timing_score:.2f}',
                    'is_locked': True,
                    'tw_marks': float(tw_marks),
                    'ta_marks': float(ta_marks),
                    'ot_deduction': float(ot_deduction),
                    'total_timing_score': float(total_timing_score),
                }
                payload.update(auto_dq_info)
                return JsonResponse(payload)
            if auto_dq_info.get('auto_disqualified'):
                messages.warning(
                    request,
                    f"AUTOMATIC DISQUALIFICATION triggered by Time Judge: Exceeded permitted performance time "
                    f"({auto_dq_info.get('reconciled_tw_seconds')}s > 190s cutoff)."
                )
            else:
                messages.success(request, f'Timing sheet submitted and locked! TW: {tw_marks:.2f}, TA: {ta_marks:.2f}, Net: {total_timing_score:.2f}')
            redirect_url = request.path
            params = []
            if perf_id:
                params.append(f'perf_id={perf_id}')
            elif request.GET.get('panel_id'):
                params.append(f"panel_id={request.GET.get('panel_id')}")
            if judge_role:
                params.append(f'judge_role={judge_role}')
            if params:
                redirect_url += '?' + '&'.join(params)
            return redirect(redirect_url)

        else: # auto_save or save_draft
            sub.save(update_fields=['raw_total', 'effective_total', 'is_draft'])
            if sub.performance:
                calculate_performance_score(sub.performance)

            if is_ajax:
                return JsonResponse({
                    'status': 'success',
                    'action': action,
                    'routine_duration': float(routine_duration),
                    'tw_marks': float(tw_marks),
                    'ta_marks': float(ta_marks),
                    'ta_valid_count': final_ta_valid,
                    'ot_seconds': ot_secs,
                    'ot_deduction': float(ot_deduction),
                    'total_timing_score': float(total_timing_score),
                    'updated_seq': updated_seq,
                })
            messages.info(request, f'Timing draft saved. Whole duration: {routine_duration}s.')
            redirect_url = request.path
            params = []
            if perf_id:
                params.append(f'perf_id={perf_id}')
            elif request.GET.get('panel_id'):
                params.append(f"panel_id={request.GET.get('panel_id')}")
            if judge_role:
                params.append(f'judge_role={judge_role}')
            if params:
                redirect_url += '?' + '&'.join(params)
            return redirect(redirect_url)

    # Blind Judging Isolation:
    # Neither Time Judge (T1 or T2) may view the other judge's readings, scores, or reconciliation.
    # T1 sees only T1; T2 sees only T2.
    # Reconciled timing data is exclusively visible to authorized supervisory staff (Chief Judge, CD, Admin).
    time_judge_1 = JudgeSubmission.objects.filter(performance=perf, judge_role='TIME_JUDGE').first()
    time_judge_2 = JudgeSubmission.objects.filter(performance=perf, judge_role='TIME_JUDGE_2').first()
    reconciliation_info = None
    
    championship = get_active_championship(request)
    can_view_reconciliation = (
        request.user.is_authenticated and (
            is_system_admin(request.user) or
            ScopedRole.objects.filter(user=request.user, championship=championship, role__in=[RoleChoices.CD, RoleChoices.CHIEF_JUDGE]).exists() or
            (current_panel and current_panel.chief_judge_id == request.user.id)
        )
    )

    if can_view_reconciliation and time_judge_1 and time_judge_2 and (time_judge_1.raw_total or time_judge_2.raw_total):
        from .services import reconcile_music_timing
        t1_holds = [itm.hold_duration_seconds for itm in time_judge_1.items.all().order_by('sequence_order')]
        t2_holds = [itm.hold_duration_seconds for itm in time_judge_2.items.all().order_by('sequence_order')]
        t1_tw = time_judge_1.raw_total or Decimal('0.00')
        t2_tw = time_judge_2.raw_total or Decimal('0.00')
        reconciliation_info = reconcile_music_timing(t1_tw, t2_tw, t1_holds, t2_holds)

    # Calculate live COP preview for display
    current_tw = sub.raw_total or Decimal('0.00')
    tw_marks_preview = calculate_tw_marks(current_tw)
    ot_secs_preview = max(0, int(round(current_tw)) - 180)
    ot_ded_preview = Decimal(str(ot_secs_preview)) * Decimal('0.500')
    ta_marks_preview = min(Decimal('5.000'), Decimal(str(ta_valid_count)) * Decimal('0.500'))
    total_preview = max(Decimal('0.000'), tw_marks_preview + ta_marks_preview - ot_ded_preview)

    # In Artistic Single / Artistic Pair / Rhythmic Pair, only 1 performer performs at a time
    is_traditional = (current_panel.event_config.event_type == 'TRADITIONAL') if (current_panel and current_panel.event_config) else False
    batch_entries = list(batch.entries.all()) if (batch and is_traditional) else [entry]

    return render(request, 'scoring/music_time.html', {
        'panel': current_panel,
        'seat_label': seat_label,
        'judge_role': judge_role,
        'batch': batch,
        'entry': entry,
        'perf': perf,
        'sub': sub,
        'batch_entries': batch_entries,
        'items': items_data,
        'total_items': total_items,
        'completed_holds_count': completed_holds_count,
        'ta_valid_count': ta_valid_count,
        'tw_marks': tw_marks_preview,
        'ta_marks': ta_marks_preview,
        'ot_seconds': ot_secs_preview,
        'ot_deduction': ot_ded_preview,
        'total_timing_score': total_preview,
        'is_locked': sub.is_locked,
        'active_correction_grant': active_correction_grant,
        'can_view_reconciliation': can_view_reconciliation,
        'reconciliation_info': reconciliation_info,
        'time_judge_1': time_judge_1 if can_view_reconciliation else (sub if judge_role == 'TIME_JUDGE' else None),
        'time_judge_2': time_judge_2 if can_view_reconciliation else (sub if judge_role == 'TIME_JUDGE_2' else None),
    })


@role_required(RoleChoices.ADMIN, RoleChoices.ARTISTRY_JUDGE, RoleChoices.CD, 'APPROVED_JUDGE')
def scoring_artistry(request):
    """
    Implements Artistry Judge Score Sheet (COP 20-Point Breakdown):
    5 Scoring Components:
    1. Costume (Base 1)
    2. Theme & Music (Base 1)
    3. Character & Expression (Base 3)
    4. Rhythm & Artistic Steps (Base 10, with penalty field)
    5. Use of Floor (Base 5, with penalty field)
    Other Penalties section with type, amount, reason, remarks.
    Supports independent records for Artistry Judge 1 and Artistry Judge 2.
    """
    import json
    perf_id = request.GET.get('perf_id')
    current_panel = None
    seat_label = "Artistry Judge"
    batch = None

    if perf_id:
        perf = get_object_or_404(Performance, id=perf_id)
        entry = perf.event_entry
        round_type = perf.round_type
        batch = perf.batch
    else:
        current_panel, seat_label, batch_or_resp = get_judge_panel_and_batch(
            request,
            seat_fields=['artistry_judge', 'artistry_judge_2'],
            judge_role='ARTISTRY_JUDGE'
        )
        if isinstance(batch_or_resp, HttpResponse):
            return batch_or_resp

        batch = batch_or_resp
        entry_id = request.GET.get('entry_id')
        if entry_id and batch and batch.entries.filter(id=entry_id).exists():
            entry = batch.entries.filter(id=entry_id).first()
        elif batch and batch.entries.exists():
            entry = batch.entries.first()
        else:
            entry = EventEntry.objects.filter(event_config__event_type__icontains='ARTISTIC').first()

        round_type = current_panel.round_type if current_panel else 'PRELIMINARY'
        perf, _ = Performance.objects.get_or_create(
            event_entry=entry,
            round_type=round_type,
            defaults={'batch': batch, 'status': PerformanceStatus.IN_PROGRESS}
        ) if entry else (None, False)

    if not perf or not entry:
        messages.error(request, 'No active competitor found for this artistry scoring session.')
        return render(request, 'scoring/artistry.html', {'error': 'No competitor found'})

    round_type = perf.round_type
    # Support Artistry Judge 1 vs Artistry Judge 2
    is_admin_or_cd = is_system_admin(request.user) or ScopedRole.objects.filter(
        user=request.user, championship=get_active_championship(request), role=RoleChoices.CD
    ).exists()

    role_param = request.GET.get('judge_role', '').strip().upper()
    if not is_admin_or_cd and current_panel:
        user_seat = next((s for s in get_user_assigned_seats(request.user, is_active_only=True) if s['panel'].id == current_panel.id and s['role_group'] == 'ARTISTRY_JUDGE'), None)
        if user_seat:
            judge_role = user_seat['seat_code']
            seat_label = user_seat['seat_label']
        else:
            return render(request, '403.html', {'message': "Access Denied: You do not hold an assigned Artistry Judge seat on this panel."}, status=403)
    elif role_param in ['ARTISTRY_JUDGE', 'ARTISTRY_JUDGE_2']:
        judge_role = role_param
    elif '2' in (seat_label or '') or 'TWO' in (seat_label or '').upper():
        judge_role = 'ARTISTRY_JUDGE_2'
    else:
        judge_role = 'ARTISTRY_JUDGE'

    sub, _ = JudgeSubmission.objects.get_or_create(
        performance=perf,
        judge_role=judge_role,
        version=1,
        defaults={'judge': request.user, 'is_draft': True, 'raw_total': Decimal('0.00'), 'effective_total': Decimal('0.00')}
    )
    if request.user.is_authenticated and (is_admin_or_cd or sub.judge == request.user):
        if sub.judge != request.user and not sub.is_locked and not is_admin_or_cd:
            sub.judge = request.user
            sub.save(update_fields=['judge'])
    elif not is_admin_or_cd and sub.judge != request.user:
        AuditLog.log(
            action='SECURITY_WORKSPACE_TAMPER',
            resource_type='JudgeSubmission',
            resource_id=sub.id,
            details={'user_id': request.user.id, 'owner_id': sub.judge_id if sub.judge else None},
            user=request.user,
            ip_address=request.META.get('REMOTE_ADDR')
        )
        return render(request, '403.html', {'message': "Access Denied: Cannot access another judge's workspace."}, status=403)

    art_score, _ = PerformanceArtistryScore.objects.get_or_create(
        submission=sub,
        defaults={
            'costume': Decimal('0.00'),
            'theme_music': Decimal('0.00'),
            'character_expression': Decimal('0.00'),
            'rhythm_artistic_steps': Decimal('0.00'),
            'use_of_floor': Decimal('0.00'),
            'artistry_deductions': Decimal('0.00'),
            'total_artistry': Decimal('0.00')
        }
    )

    # Calculation metadata stores detailed component breakdown & other penalties
    meta = sub.calculation_metadata or {}
    other_penalties = meta.get('other_penalties', [])
    rhythm_penalty = Decimal(str(meta.get('rhythm_penalty', '0.00')))
    floor_penalty = Decimal(str(meta.get('floor_penalty', '0.00')))

    if request.method == 'POST' and sub:
        action = request.POST.get('action') # 'auto_save', 'save_draft', 'submit_sheet'
        is_ajax = (request.headers.get('X-Requested-With') == 'XMLHttpRequest' or action == 'auto_save')

        dq_guard = _check_performance_disqualified_guard(perf, is_ajax=is_ajax, request=request)
        if dq_guard:
            return dq_guard

        if not sub.is_locked:
            # 1. Parse Component Execution Values
            def parse_dec(val_str, max_limit):
                try:
                    d = snap_to_quarter_point(Decimal(str(float(val_str))))
                    return max(Decimal('0.00'), min(Decimal(str(max_limit)), d))
                except Exception:
                    return Decimal('0.00')

            def parse_pen(val_str):
                try:
                    d = snap_to_quarter_point(Decimal(str(float(val_str))))
                    return max(Decimal('0.00'), d)
                except Exception:
                    return Decimal('0.00')

            costume_exec = parse_dec(request.POST.get('costume', art_score.costume), 1.00)
            theme_music_exec = parse_dec(request.POST.get('theme_music', art_score.theme_music), 1.00)
            char_expr_exec = parse_dec(request.POST.get('character_expression', art_score.character_expression), 3.00)
            rhythm_steps_exec = parse_dec(request.POST.get('rhythm_artistic_steps', art_score.rhythm_artistic_steps), 10.00)
            use_floor_exec = parse_dec(request.POST.get('use_of_floor', art_score.use_of_floor), 5.00)

            # 2. Parse Criterion Penalties
            rhythm_pen = parse_pen(request.POST.get('rhythm_penalty', rhythm_penalty))
            floor_pen = parse_pen(request.POST.get('floor_penalty', floor_penalty))
            criterion_penalties_total = rhythm_pen + floor_pen

            # 3. Parse Other Penalties list (JSON or individual fields)
            raw_other_penalties = request.POST.get('other_penalties_json')
            if raw_other_penalties:
                try:
                    parsed_other = json.loads(raw_other_penalties)
                    other_penalties = []
                    for item in parsed_other:
                        p_amt = parse_pen(item.get('amount', 0))
                        p_type = str(item.get('type', 'General Infraction')).strip()
                        p_reason = str(item.get('reason', '')).strip()
                        p_remarks = str(item.get('remarks', '')).strip()
                        p_approved = bool(item.get('is_approved', True))
                        if p_amt > Decimal('0.00') or p_reason:
                            other_penalties.append({
                                'type': p_type,
                                'amount': str(p_amt),
                                'reason': p_reason,
                                'remarks': p_remarks,
                                'is_approved': p_approved
                            })
                except Exception:
                    pass

            # Approved other penalties sum
            other_approved_total = sum(Decimal(p['amount']) for p in other_penalties if p.get('is_approved', True))
            total_penalties = criterion_penalties_total + other_approved_total

            # 4. Totals and Net Calculation
            exec_total = costume_exec + theme_music_exec + char_expr_exec + rhythm_steps_exec + use_floor_exec
            final_net_score = max(Decimal('0.00'), exec_total - total_penalties)

            # Save model fields
            art_score.costume = costume_exec
            art_score.theme_music = theme_music_exec
            art_score.character_expression = char_expr_exec
            art_score.rhythm_artistic_steps = rhythm_steps_exec
            art_score.use_of_floor = use_floor_exec
            art_score.artistry_deductions = total_penalties
            art_score.total_artistry = final_net_score
            art_score.save()

            meta['rhythm_penalty'] = str(rhythm_pen)
            meta['floor_penalty'] = str(floor_pen)
            meta['criterion_penalties'] = str(criterion_penalties_total)
            meta['other_penalties'] = other_penalties
            meta['other_approved_total'] = str(other_approved_total)
            meta['execution_total'] = str(exec_total)
            meta['total_penalties'] = str(total_penalties)
            meta['final_artistry_score'] = str(final_net_score)

            sub.raw_total = exec_total
            sub.effective_total = final_net_score
            sub.calculation_metadata = meta

            if action == 'submit_sheet':
                sub.is_draft = False
                sub.is_submitted = True
                sub.is_locked = True
                sub.submitted_at = timezone.now()
                sub.save()
                if sub.performance:
                    calculate_performance_score(sub.performance)

                if is_ajax:
                    return JsonResponse({
                        'status': 'success',
                        'message': f"Artistry scores submitted and locked! Final Score: {final_net_score:.2f} / 20.00",
                        'is_locked': True,
                        'execution_total': float(exec_total),
                        'penalty_total': float(total_penalties),
                        'final_score': float(final_net_score)
                    })
                messages.success(request, f"Artistry scores submitted and locked! Final Score: {final_net_score:.2f} / 20.00")
                return redirect(request.path)
            else:
                sub.save()
                if is_ajax:
                    return JsonResponse({
                        'status': 'success',
                        'message': 'Artistry draft saved successfully.',
                        'is_locked': False,
                        'execution_total': float(exec_total),
                        'penalty_total': float(total_penalties),
                        'final_score': float(final_net_score)
                    })
                messages.success(request, f"Artistry draft saved! Final Score: {final_net_score:.2f} / 20.00")

    # In Artistic Single / Artistic Pair / Rhythmic Pair, only 1 performer performs at a time
    is_traditional = (current_panel.event_config.event_type == 'TRADITIONAL') if (current_panel and current_panel.event_config) else False
    batch_entries = list(batch.entries.all()) if (batch and is_traditional) else ([entry] if entry else [])

    # Get sister judge score if exists for composite preview
    other_role = 'ARTISTRY_JUDGE_2' if judge_role == 'ARTISTRY_JUDGE' else 'ARTISTRY_JUDGE'
    other_sub = JudgeSubmission.objects.filter(performance=perf, judge_role=other_role).first()
    # Desk Isolation: Artistry judges work independently in their own workspace without viewing the other judge's score or panel average
    other_score = None
    panel_average = None

    return render(request, 'scoring/artistry.html', {
        'batch': batch,
        'batch_entries': batch_entries,
        'entry': entry,
        'perf': perf,
        'sub': sub,
        'art_score': art_score,
        'judge_role': judge_role,
        'seat_label': "Artistry Judge 2" if judge_role == 'ARTISTRY_JUDGE_2' else "Artistry Judge 1",
        'rhythm_penalty': rhythm_penalty,
        'floor_penalty': floor_penalty,
        'other_penalties': other_penalties,
        'other_approved_total': Decimal(str(meta.get('other_approved_total', '0.00'))),
        'other_sub': other_sub,
        'panel_average': panel_average,
    })


def _build_seq_change_summary(asanas_list, places_list, fallback_text=''):
    """Format multi-change sequence records as a readable string + concise summary."""
    pairs = []
    max_len = max(len(asanas_list), len(places_list))
    for i in range(max_len):
        a = (asanas_list[i] if i < len(asanas_list) else '').strip()
        p = (places_list[i] if i < len(places_list) else '').strip()
        if a or p:
            pairs.append((a, p))
    if pairs:
        parts = []
        for idx, (a, p) in enumerate(pairs, start=1):
            if a and p:
                parts.append(f"#{idx}: {a} @ Pos {p}")
            elif a:
                parts.append(f"#{idx}: {a}")
            else:
                parts.append(f"#{idx}: Pos {p}")
        return "; ".join(parts)
    return (fallback_text or '').strip()


def _parse_seq_change_summary(seq_inc, is_traditional=False):
    """Extract [{'asana': str, 'position': str}, ...] from an EvaluatorIncident."""
    import re
    if not seq_inc:
        return []
    notes = seq_inc.evidence_notes or ''
    raw_block = ''
    m = re.search(r'\[([^\]]+)\]', notes)
    if m:
        raw_block = m.group(1)
    elif is_traditional and seq_inc.observed_code:
        raw_block = seq_inc.observed_code
    elif not is_traditional and seq_inc.affected_item_numbers:
        raw_block = seq_inc.affected_item_numbers
    if not raw_block:
        return []

    rows = []
    for chunk in raw_block.split(';'):
        chunk = chunk.strip()
        if not chunk:
            continue
        chunk_clean = re.sub(r'^#\d+:\s*', '', chunk)
        if '@ Pos ' in chunk_clean:
            a_part, p_part = chunk_clean.split('@ Pos ', 1)
            rows.append({'asana': a_part.strip(), 'position': p_part.strip()})
        elif chunk_clean.startswith('Pos '):
            rows.append({'asana': '', 'position': chunk_clean[4:].strip()})
        else:
            rows.append({'asana': chunk_clean, 'position': ''})
    return rows


@role_required(RoleChoices.ADMIN, RoleChoices.EVALUATOR, RoleChoices.CD, 'APPROVED_JUDGE')
def scoring_evaluator(request, perf_id=None):
    if not perf_id:
        perf_id = request.GET.get('perf_id')
    """
    Evaluator Desk for Traditional Yogasana (multi-athlete batch 3-5 players)
    and Single/Pair events.
    The Evaluator is the sole authority on asana validity.
    When Evaluator marks an asana invalid, all D-judges for that athlete & sequence
    automatically have effective_item_score = 0.000 and is_valid = False.
    When Evaluator marks it valid, all D-judges have is_valid = True
    and positive calculated score.
    """
    current_panel, seat_label, batch_or_resp = get_judge_panel_and_batch(
        request,
        seat_fields=['evaluator', 'evaluator_2'],
        judge_role='EVALUATOR'
    )
    if isinstance(batch_or_resp, HttpResponse):
        return batch_or_resp

    batch = batch_or_resp
    panel = current_panel
    round_type = panel.round_type if panel else 'PRELIMINARY'
    is_traditional = bool(panel and 'TRADITIONAL' in panel.event_config.event_type.upper()) if panel else True

    if is_traditional:
        entries = list(batch.entries.all()[:5])
        total_items = 7
        try:
            current_seq = int(request.GET.get('seq', 1))
        except:
            current_seq = 1
        current_seq = max(1, min(total_items, current_seq))

        athletes = []
        entry_subs = {}
        for e in entries:
            perf, _ = Performance.objects.get_or_create(
                event_entry=e,
                round_type=round_type,
                defaults={'batch': batch, 'status': PerformanceStatus.IN_PROGRESS}
            )
            sub, _ = JudgeSubmission.objects.get_or_create(
                performance=perf,
                judge_role='EVALUATOR',
                version=1,
                defaults={'judge': request.user, 'is_draft': True}
            )
            entry_subs[e.id] = (perf, sub)

        sub_ids = [sub.id for perf, sub in entry_subs.values()]
        locked_items = set(AsanaScoreItem.objects.filter(
            submission_id__in=sub_ids,
            is_locked=True
        ).values_list('submission_id', 'sequence_order'))

        entry_count = len(entries)
        sequence_tabs = []
        for s in range(1, total_items + 1):
            seq_locked_count = sum(1 for sub_id in sub_ids if (sub_id, s) in locked_items)
            sequence_tabs.append({
                'seq': s,
                'is_current': (s == current_seq),
                'is_locked': seq_locked_count == entry_count if entry_count else False,
                'is_partial': 0 < seq_locked_count < entry_count,
            })

        for e in entries:
            perf, sub = entry_subs[e.id]
            score_item, _ = AsanaScoreItem.objects.get_or_create(
                submission=sub,
                sequence_order=current_seq,
                defaults={'is_valid': True, 'invalid_reason': ''}
            )
            pose = AsanaSequenceItem.objects.filter(event_entry=e, sequence_order=current_seq, round_type=round_type).first()
            if not pose:
                pose = AsanaSequenceItem.objects.filter(event_entry=e, sequence_order=current_seq).first()
            is_compulsory, declared_bv = resolve_asana_compulsory_and_bv(e, round_type, current_seq, pose)

            seq_inc = EvaluatorIncident.objects.filter(
                performance=perf,
                incident_type=IncidentType.SEQUENCE_CHANGE,
                affected_item_numbers=str(current_seq)
            ).first()
            seq_penalty = int(seq_inc.penalty_marks) if seq_inc else 0
            seq_notes_up = ((seq_inc.evidence_notes if seq_inc else '') or '').strip().upper()
            is_dq = bool(seq_inc and (seq_notes_up == 'DQ' or seq_notes_up.startswith('DQ:')))
            seq_change_asana = (seq_inc.observed_code or '') if seq_inc else ''
            seq_change_rows = _parse_seq_change_summary(seq_inc, is_traditional=True)
            routine_pose_qs = AsanaSequenceItem.objects.filter(event_entry=e, round_type=round_type).order_by('sequence_order')
            if not routine_pose_qs.exists():
                routine_pose_qs = AsanaSequenceItem.objects.filter(event_entry=e).order_by('sequence_order')
            routine_poses = [
                {'seq': rp.sequence_order, 'code': rp.declared_code or f'A{rp.sequence_order}'}
                for rp in routine_pose_qs
            ]

            other_inc = EvaluatorIncident.objects.filter(
                performance=perf,
                incident_type=IncidentType.OTHER_RULE,
                affected_item_numbers=str(current_seq)
            ).first()
            other_penalty = other_inc.penalty_marks if other_inc else Decimal('0.00')
            other_reason = other_inc.evidence_notes if other_inc else ''
            extra_other_rows = list(
                EvaluatorIncident.objects.filter(
                    performance=perf,
                    incident_type=IncidentType.OTHER_RULE,
                    affected_item_numbers__startswith=f"{current_seq}-EX"
                ).order_by('id')
            )
            trad_total_penalty = sum(
                (
                    i.penalty_marks
                    for i in EvaluatorIncident.objects.filter(performance=perf).exclude(chief_decision='REJECTED')
                ),
                Decimal('0.00'),
            )

            athletes.append({
                'entry': e,
                'perf': perf,
                'sub': sub,
                'score_item': score_item,
                'pose': pose,
                'is_compulsory': is_compulsory,
                'declared_bv': declared_bv,
                'seq_penalty': seq_penalty,
                'is_dq': is_dq or (perf.status == PerformanceStatus.DISQUALIFIED),
                'seq_change_asana': seq_change_asana,
                'seq_change_rows': seq_change_rows,
                'routine_poses': routine_poses,
                'active_dq': perf.active_disqualification,
                'latest_dq': perf.latest_disqualification,
                'can_disqualify': user_can_disqualify_performance(request.user, perf, requested_source=DisqualificationSource.EVALUATOR)[0],
                'other_penalty': other_penalty,
                'other_reason': other_reason,
                'extra_other_rows': extra_other_rows,
                'total_penalty': trad_total_penalty,
            })

        if request.method == 'POST':
            action = request.POST.get('action') # 'save_draft', 'save_next', 'submit_sheet', 'disqualify_performance'

            if action == 'disqualify_performance':
                p_id = request.POST.get('performance_id')
                target_perf = get_object_or_404(Performance, id=p_id)
                dq_reason = (request.POST.get('reason') or '').strip()
                try:
                    res = apply_disqualification(
                        target_perf,
                        reason=dq_reason,
                        source=DisqualificationSource.EVALUATOR,
                        acting_user=request.user,
                        ip_address=request.META.get('REMOTE_ADDR'),
                    )
                    if res['status'] == 'success':
                        messages.warning(request, res['message'])
                    elif res['status'] == 'already_disqualified':
                        messages.warning(request, res['message'])
                    else:
                        messages.error(request, res['message'])
                except PermissionDenied as pd_err:
                    messages.error(request, str(pd_err))
                redirect_url = f"{request.path}?seq={current_seq}"
                if request.GET.get('panel_id'):
                    redirect_url += f"&panel_id={request.GET.get('panel_id')}"
                return redirect(redirect_url)

            non_dq_athletes = [a for a in athletes if a['perf'].status != PerformanceStatus.DISQUALIFIED]
            if athletes and not non_dq_athletes:
                messages.error(request, "Cannot evaluate normal scores: all competitors in this batch are DISQUALIFIED.")
                return redirect(request.get_full_path())

            for a in athletes:
                e = a['entry']
                perf = a['perf']
                sub = a['sub']
                score_item = a['score_item']
                if perf.status == PerformanceStatus.DISQUALIFIED:
                    continue

                # 1. Validity
                valid_str = request.POST.get(f'valid_{e.id}', 'true').strip().lower()
                is_valid_val = (valid_str == 'true')
                reason_val = request.POST.get(f'reason_{e.id}', '').strip()

                score_item.is_valid = is_valid_val
                score_item.invalid_reason = reason_val if not is_valid_val else ''
                if action in ['save_next', 'submit_sheet']:
                    score_item.is_draft = False
                    score_item.is_submitted = True
                    score_item.is_locked = True
                else:
                    score_item.is_draft = True
                score_item.save()

                # 2. Synchronize to all D-Judges for this athlete & sequence
                d_items = AsanaScoreItem.objects.filter(
                    submission__performance=perf,
                    submission__judge_role__startswith='D',
                    sequence_order=current_seq
                )
                for d_item in d_items:
                    if not is_valid_val:
                        d_item.is_valid = False
                        d_item.invalid_reason = reason_val or "Evaluator Confirmed Invalid Asana"
                        d_item.effective_item_score = Decimal('0.000')
                    else:
                        d_item.is_valid = True
                        d_item.invalid_reason = ""
                        time_item = AsanaScoreItem.objects.filter(
                            submission__performance=perf,
                            submission__judge_role='TIME_JUDGE',
                            sequence_order=current_seq
                        ).first()
                        t_val = time_item.timing_contribution if (time_item and time_item.timing_contribution > Decimal('0.00')) else Decimal('2.00')
                        pose_seq = AsanaSequenceItem.objects.filter(event_entry=e, sequence_order=current_seq, round_type=round_type).first()
                        if not pose_seq:
                            pose_seq = AsanaSequenceItem.objects.filter(event_entry=e, sequence_order=current_seq).first()
                        is_comp, bv = resolve_asana_compulsory_and_bv(e, round_type, current_seq, pose_seq)
                        d_item.timing_contribution = t_val
                        d_item.base_value = bv
                        if d_item.posture_score is not None and d_item.stability_score is not None:
                            raw_calc = (d_item.posture_score + d_item.stability_score + t_val) * bv
                            d_item.raw_item_score = raw_calc
                            d_item.effective_item_score = raw_calc
                        else:
                            d_item.raw_item_score = Decimal('0.000')
                            d_item.effective_item_score = Decimal('0.000')
                    d_item.save(update_fields=['is_valid', 'invalid_reason', 'timing_contribution', 'base_value', 'raw_item_score', 'effective_item_score'])

                # 3. Sequence Change Penalty
                seq_pen_val = request.POST.get(f'seq_penalty_{e.id}', '0')
                trad_seq_summary = _build_seq_change_summary(
                    request.POST.getlist(f'seq_change_asana_items_{e.id}'),
                    request.POST.getlist(f'seq_change_positions_{e.id}'),
                    fallback_text=request.POST.get(f'seq_change_asana_{e.id}', ''),
                )
                if seq_pen_val == 'DQ':
                    EvaluatorIncident.objects.update_or_create(
                        performance=perf,
                        incident_type=IncidentType.SEQUENCE_CHANGE,
                        affected_item_numbers=str(current_seq),
                        defaults={
                            'chest_number': e.chest_number or str(e.id),
                            'reporting_evaluator': request.user,
                            'observed_code': trad_seq_summary[:50],
                            'penalty_marks': Decimal('0.00'),
                            'evidence_notes': f"DQ: Sequence Changes [{trad_seq_summary}]" if trad_seq_summary else 'DQ',
                            'chief_decision': 'APPROVED',
                        }
                    )
                    if action == 'submit_sheet' and perf.status != PerformanceStatus.DISQUALIFIED:
                        try:
                            apply_disqualification(
                                perf,
                                reason='COP Rule: More than 3 sequence changes in routine',
                                source=DisqualificationSource.EVALUATOR,
                                acting_user=request.user,
                                rule_reference='COP 2025-26: Sequence Changes > 3',
                                ip_address=request.META.get('REMOTE_ADDR'),
                            )
                        except PermissionDenied:
                            pass
                else:
                    try:
                        pen_marks = Decimal(seq_pen_val)
                    except:
                        pen_marks = Decimal('0.00')
                    if pen_marks > Decimal('0.00'):
                        seq_note = f'-{pen_marks} marks sequence change penalty on Asana #{current_seq}'
                        if trad_seq_summary:
                            seq_note += f' [{trad_seq_summary}]'
                        EvaluatorIncident.objects.update_or_create(
                            performance=perf,
                            incident_type=IncidentType.SEQUENCE_CHANGE,
                            affected_item_numbers=str(current_seq),
                            defaults={
                                'chest_number': e.chest_number or str(e.id),
                                'reporting_evaluator': request.user,
                                'observed_code': trad_seq_summary[:50],
                                'penalty_marks': pen_marks,
                                'evidence_notes': seq_note,
                                'chief_decision': 'APPROVED',
                            }
                        )
                    else:
                        EvaluatorIncident.objects.filter(
                            performance=perf,
                            incident_type=IncidentType.SEQUENCE_CHANGE,
                            affected_item_numbers=str(current_seq)
                        ).delete()

                # 4. Other Penalties
                other_pen_str = request.POST.get(f'other_penalty_{e.id}', '0.00')
                other_reason_str = request.POST.get(f'other_reason_{e.id}', '').strip()
                try:
                    other_marks = Decimal(other_pen_str)
                except:
                    other_marks = Decimal('0.00')
                if other_marks > Decimal('0.00'):
                    EvaluatorIncident.objects.update_or_create(
                        performance=perf,
                        incident_type=IncidentType.OTHER_RULE,
                        affected_item_numbers=str(current_seq),
                        defaults={
                            'chest_number': e.chest_number or str(e.id),
                            'reporting_evaluator': request.user,
                            'penalty_marks': other_marks,
                            'evidence_notes': other_reason_str or f'Other technical penalty on Asana #{current_seq}',
                            'chief_decision': 'APPROVED',
                        }
                    )
                else:
                    EvaluatorIncident.objects.filter(
                        performance=perf,
                        incident_type=IncidentType.OTHER_RULE,
                        affected_item_numbers=str(current_seq)
                    ).delete()

                # Extra custom penalties for this athlete in Traditional batch
                EvaluatorIncident.objects.filter(
                    performance=perf,
                    incident_type=IncidentType.OTHER_RULE,
                    affected_item_numbers__startswith=f"{current_seq}-EX"
                ).delete()
                extra_marks_list = request.POST.getlist(f'extra_other_penalty_{e.id}')
                extra_reasons_list = request.POST.getlist(f'extra_other_reason_{e.id}')
                for ex_idx, ex_raw in enumerate(extra_marks_list, start=1):
                    try:
                        ex_val = Decimal(str(ex_raw or '0').strip())
                    except Exception:
                        ex_val = Decimal('0.00')
                    ex_reason = (extra_reasons_list[ex_idx - 1] if ex_idx - 1 < len(extra_reasons_list) else '').strip()
                    if ex_val > Decimal('0.00'):
                        EvaluatorIncident.objects.create(
                            performance=perf,
                            incident_type=IncidentType.OTHER_RULE,
                            affected_item_numbers=f"{current_seq}-EX{ex_idx}",
                            chest_number=e.chest_number or str(e.id),
                            reporting_evaluator=request.user,
                            penalty_marks=ex_val,
                            evidence_notes=ex_reason or f'Additional penalty #{ex_idx} on Asana #{current_seq}',
                            chief_decision='APPROVED',
                        )

                if action == 'submit_sheet':
                    sub.is_draft = False
                    sub.is_submitted = True
                    sub.is_locked = True
                    sub.submitted_at = timezone.now()
                    sub.save()
                else:
                    sub.is_draft = True
                    sub.save()

                calculate_performance_score(perf)

            if action == 'save_draft':
                messages.info(request, f"Evaluator decisions saved for Asana #{current_seq}.")
                redirect_url = f"{request.path}?seq={current_seq}"
                if request.GET.get('panel_id'):
                    redirect_url += f"&panel_id={request.GET.get('panel_id')}"
                return redirect(redirect_url)
            elif action == 'save_next':
                if current_seq < total_items:
                    next_seq = current_seq + 1
                    messages.success(request, f"Asana #{current_seq} evaluated. Opened Asana #{next_seq}.")
                    redirect_url = f"{request.path}?seq={next_seq}"
                    if request.GET.get('panel_id'):
                        redirect_url += f"&panel_id={request.GET.get('panel_id')}"
                    return redirect(redirect_url)
                else:
                    messages.success(request, "All asana sequences evaluated for batch!")
                    redirect_url = request.path
                    if request.GET.get('panel_id'):
                        redirect_url += f"?panel_id={request.GET.get('panel_id')}"
                    return redirect(redirect_url)
            elif action == 'submit_sheet':
                messages.success(request, f"Evaluator sheet finalized and locked for Batch #{batch.batch_number if batch else '1'}!")
                redirect_url = request.path
                if request.GET.get('panel_id'):
                    redirect_url += f"?panel_id={request.GET.get('panel_id')}"
                return redirect(redirect_url)

        all_sub_objs = [a['sub'] for a in athletes]
        is_batch_submitted = bool(all_sub_objs and all(s.is_submitted for s in all_sub_objs))
        trad_seq_data = {
            str(a['entry'].id): {
                'poses': a['routine_poses'],
                'saved': a['seq_change_rows'],
            }
            for a in athletes
        }

        return render(request, 'scoring/evaluator.html', {
            'is_traditional': True,
            'batch': batch,
            'athletes': athletes,
            'trad_seq_data': trad_seq_data,
            'round_type': round_type,
            'current_seq': current_seq,
            'total_items': total_items,
            'sequence_tabs': sequence_tabs,
            'is_batch_submitted': is_batch_submitted,
        })
    else:
        # Non-traditional (Artistic / Rhythmic) routine view
        entry_id_param = request.GET.get('entry_id')
        if perf_id:
            perf = get_object_or_404(Performance, id=perf_id)
            entry = perf.event_entry
            round_type = perf.round_type
        else:
            if entry_id_param and batch and batch.entries.filter(id=entry_id_param).exists():
                entry = batch.entries.filter(id=entry_id_param).first()
            elif batch and batch.entries.exists():
                entry = batch.entries.first()
            else:
                entry = EventEntry.objects.filter(event_config__event_type__icontains='ARTISTIC').first()

            round_type = panel.round_type if panel else 'PRELIMINARY'
            perf, _ = Performance.objects.get_or_create(
                event_entry=entry,
                round_type=round_type,
                defaults={'batch': batch, 'status': PerformanceStatus.IN_PROGRESS}
            ) if entry else (None, False)

        is_admin_or_cd = is_system_admin(request.user) or ScopedRole.objects.filter(
            user=request.user, championship=get_active_championship(request), role=RoleChoices.CD
        ).exists()

        role_param = request.GET.get('judge_role', '').strip().upper()
        if not is_admin_or_cd and panel:
            user_seat = next((s for s in get_user_assigned_seats(request.user, is_active_only=True) if s['panel'].id == panel.id and s['role_group'] == 'EVALUATOR'), None)
            if user_seat:
                eval_role = user_seat['seat_code']
                seat_label = user_seat['seat_label']
            else:
                return render(request, '403.html', {'message': "Access Denied: You do not hold an assigned Evaluator seat on this panel."}, status=403)
        else:
            eval_role = 'EVALUATOR_2' if (role_param == 'EVALUATOR_2' or (panel and panel.evaluator_2_id == request.user.id) or ('2' in (seat_label or ''))) else 'EVALUATOR'

        sub, _ = JudgeSubmission.objects.get_or_create(
            performance=perf,
            judge_role=eval_role,
            version=1,
            defaults={'judge': request.user, 'is_draft': True}
        ) if perf else (None, False)

        if sub and request.user.is_authenticated and (is_admin_or_cd or sub.judge == request.user):
            if sub.judge != request.user and not sub.is_locked and not is_admin_or_cd:
                sub.judge = request.user
                sub.save(update_fields=['judge'])
        elif sub and not is_admin_or_cd and sub.judge != request.user:
            AuditLog.log(
                action='SECURITY_WORKSPACE_TAMPER',
                resource_type='JudgeSubmission',
                resource_id=sub.id,
                details={'user_id': request.user.id, 'owner_id': sub.judge_id if sub.judge else None},
                user=request.user,
                ip_address=request.META.get('REMOTE_ADDR')
            )
            return render(request, '403.html', {'message': "Access Denied: Cannot access another evaluator's workspace."}, status=403)

        # Determine if artistic pair event
        is_artistic_pair = bool(entry and entry.event_config and entry.event_config.event_type == 'ARTISTIC_PAIR')
        is_rhythmic_pair = bool(entry and entry.event_config and entry.event_config.event_type == 'RHYTHMIC_PAIR')
        is_pair = is_artistic_pair or is_rhythmic_pair

        item_count = 10
        items = []
        if sub and entry:
            for seq in range(1, item_count + 1):
                pose_seq = AsanaSequenceItem.objects.filter(event_entry=entry, sequence_order=seq, round_type=round_type).first()
                if not pose_seq:
                    pose_seq = AsanaSequenceItem.objects.filter(event_entry=entry, sequence_order=seq).first()
                score_item, _ = AsanaScoreItem.objects.get_or_create(
                    submission=sub,
                    sequence_order=seq,
                    defaults={'is_valid': True, 'invalid_reason': ''}
                )
                # Resolve image_url
                img_url = ''
                if pose_seq:
                    if hasattr(pose_seq, 'image_url') and pose_seq.image_url:
                        img_url = pose_seq.image_url
                    elif getattr(pose_seq, 'declared_asana', None) and pose_seq.declared_asana.image_url:
                        img_url = pose_seq.declared_asana.image_url
                
                # Check sequence incident for this asana
                seq_inc_filter = {
                    'performance': perf,
                    'incident_type': IncidentType.SEQUENCE_CHANGE,
                    'affected_item_numbers': str(seq),
                }
                if is_artistic_pair:
                    target_player = 'P2' if eval_role == 'EVALUATOR_2' else 'P1'
                    seq_inc_filter['player_target__in'] = [target_player, 'BOTH']
                seq_inc = EvaluatorIncident.objects.filter(**seq_inc_filter).first()
                seq_pen = int(seq_inc.penalty_marks) if seq_inc else 0
                is_dq = bool(seq_inc and seq_inc.evidence_notes == 'DQ')

                items.append({
                    'score_item': score_item,
                    'pose': pose_seq,
                    'seq': seq,
                    'code': pose_seq.declared_code if pose_seq else f'A{seq}',
                    'image_url': img_url,
                    'bv': pose_seq.declared_bv if pose_seq else Decimal('0.80'),
                    'seq_penalty': seq_pen,
                    'is_dq': is_dq,
                })

        # Routine-level sequence and other penalties for this evaluator
        target_player = ('P2' if eval_role == 'EVALUATOR_2' else 'P1') if is_artistic_pair else 'SOLO'
        routine_seq_inc = EvaluatorIncident.objects.filter(
            performance=perf,
            evaluator_seat=eval_role,
            incident_type=IncidentType.SEQUENCE_CHANGE
        ).first()
        if not routine_seq_inc:
            routine_seq_inc = EvaluatorIncident.objects.filter(
                performance=perf,
                reporting_evaluator=request.user,
                incident_type=IncidentType.SEQUENCE_CHANGE
            ).first()
        if not routine_seq_inc and is_artistic_pair:
            routine_seq_inc = EvaluatorIncident.objects.filter(
                performance=perf,
                player_target=target_player,
                incident_type=IncidentType.SEQUENCE_CHANGE
            ).first()
        seq_penalty = int(routine_seq_inc.penalty_marks) if routine_seq_inc else 0
        seq_notes_up = ((routine_seq_inc.evidence_notes if routine_seq_inc else '') or '').strip().upper()
        seq_is_dq = bool(routine_seq_inc and (seq_notes_up == 'DQ' or seq_notes_up.startswith('DQ:')))
        seq_change_asana = (routine_seq_inc.affected_item_numbers or '') if routine_seq_inc else ''
        seq_change_rows = _parse_seq_change_summary(routine_seq_inc, is_traditional=False)

        seat_other_qs = EvaluatorIncident.objects.filter(
            performance=perf,
            evaluator_seat=eval_role,
            incident_type=IncidentType.OTHER_RULE
        ).order_by('id')
        if not seat_other_qs.exists():
            seat_other_qs = EvaluatorIncident.objects.filter(
                performance=perf,
                reporting_evaluator=request.user,
                incident_type=IncidentType.OTHER_RULE
            ).order_by('id')
        if not seat_other_qs.exists() and is_artistic_pair:
            seat_other_qs = EvaluatorIncident.objects.filter(
                performance=perf,
                player_target=target_player,
                incident_type=IncidentType.OTHER_RULE
            ).order_by('id')
        seat_other_list = list(seat_other_qs)
        primary_other = next((x for x in seat_other_list if not (x.affected_item_numbers or '').startswith('CUSTOM-')), None)
        other_penalty = primary_other.penalty_marks if primary_other else Decimal('0.00')
        other_reason = primary_other.evidence_notes if primary_other else ''
        extra_other_rows = [x for x in seat_other_list if primary_other is None or x.id != primary_other.id]

        # Preload existing multi-COP selections for this seat
        import re as _re
        cop_state = {}
        for c_inc in EvaluatorIncident.objects.filter(
            performance=perf,
            evaluator_seat=eval_role,
            incident_type__in=['EXTRA_ASANA', 'MISSING_SUBCATEGORY', 'MAJOR_CATEGORY_DEFICIT', 'FORMATION_INFRACTION', 'INVALID_ASANA']
        ).order_by('id'):
            m_cnt = _re.search(r'count=(\d+)', c_inc.evidence_notes or '')
            cnt_val = int(m_cnt.group(1)) if m_cnt else (2 if c_inc.evidence_notes == 'DQ' else 1)
            if not m_cnt and c_inc.penalty_marks > Decimal('0.00') and c_inc.incident_type in ('MISSING_SUBCATEGORY', 'MAJOR_CATEGORY_DEFICIT'):
                cnt_val = max(1, int(c_inc.penalty_marks // Decimal('5')))
            cop_state[c_inc.incident_type] = {
                'selected': True,
                'count': cnt_val,
                'item': c_inc.affected_item_numbers or '',
                'marks': c_inc.penalty_marks,
                'is_dq': (c_inc.evidence_notes == 'DQ'),
            }

        if request.method == 'POST' and sub:
            action = request.POST.get('action')

            if action == 'disqualify_performance':
                dq_reason = (request.POST.get('reason') or '').strip()
                try:
                    res = apply_disqualification(
                        perf,
                        reason=dq_reason,
                        source=DisqualificationSource.EVALUATOR,
                        acting_user=request.user,
                        ip_address=request.META.get('REMOTE_ADDR'),
                    )
                    if res['status'] == 'success':
                        messages.warning(request, res['message'])
                    elif res['status'] == 'already_disqualified':
                        messages.warning(request, res['message'])
                    else:
                        messages.error(request, res['message'])
                except PermissionDenied as pd_err:
                    messages.error(request, str(pd_err))
                redirect_url = request.path
                params = []
                if perf_id:
                    params.append(f"perf_id={perf_id}")
                elif request.GET.get('panel_id'):
                    params.append(f"panel_id={request.GET.get('panel_id')}")
                if params:
                    redirect_url += '?' + '&'.join(params)
                return redirect(redirect_url)

            dq_guard = _check_performance_disqualified_guard(perf, is_ajax=False, request=request)
            if dq_guard:
                return dq_guard

            invalid_count = 0
            for seq in range(1, item_count + 1):
                is_valid_val = (request.POST.get(f'valid_{seq}') == 'true')
                reason_val = request.POST.get(f'reason_{seq}', '').strip()
                if not is_valid_val:
                    invalid_count += 1

                item_defaults = {
                    'is_valid': is_valid_val,
                    'invalid_reason': reason_val,
                    'is_draft': (action != 'submit_sheet'),
                    'is_submitted': (action == 'submit_sheet'),
                    'is_locked': (action == 'submit_sheet'),
                }
                AsanaScoreItem.objects.update_or_create(
                    submission=sub,
                    sequence_order=seq,
                    defaults=item_defaults
                )

            # Sequence change penalty
            post_seq_pen = request.POST.get('seq_penalty', '0')
            seq_change_summary = _build_seq_change_summary(
                request.POST.getlist('seq_change_asana_items'),
                request.POST.getlist('seq_change_positions'),
                fallback_text=request.POST.get('seq_change_asana', ''),
            )
            if post_seq_pen == 'DQ':
                EvaluatorIncident.objects.update_or_create(
                    performance=perf,
                    incident_type=IncidentType.SEQUENCE_CHANGE,
                    evaluator_seat=eval_role,
                    defaults={
                        'chest_number': entry.chest_number if entry else str(perf.id),
                        'reporting_evaluator': request.user,
                        'player_target': target_player,
                        'affected_item_numbers': seq_change_summary[:100],
                        'penalty_marks': Decimal('0.00'),
                        'evidence_notes': f"DQ: Sequence Changes [{seq_change_summary}]" if seq_change_summary else 'DQ',
                        'chief_decision': 'APPROVED',
                    }
                )
            else:
                try:
                    seq_pen_val = Decimal(post_seq_pen)
                except Exception:
                    seq_pen_val = Decimal('0.00')
                if seq_pen_val > Decimal('0.00'):
                    seq_note = f'-{seq_pen_val} marks sequence change penalty'
                    if seq_change_summary:
                        seq_note += f' [{seq_change_summary}]'
                    EvaluatorIncident.objects.update_or_create(
                        performance=perf,
                        incident_type=IncidentType.SEQUENCE_CHANGE,
                        evaluator_seat=eval_role,
                        defaults={
                            'chest_number': entry.chest_number if entry else str(perf.id),
                            'reporting_evaluator': request.user,
                            'player_target': target_player,
                            'affected_item_numbers': seq_change_summary[:100],
                            'penalty_marks': seq_pen_val,
                            'evidence_notes': seq_note,
                            'chief_decision': 'APPROVED',
                        }
                    )
                else:
                    EvaluatorIncident.objects.filter(
                        performance=perf,
                        incident_type=IncidentType.SEQUENCE_CHANGE,
                        evaluator_seat=eval_role
                    ).delete()

            # Other technical penalties (Primary + multiple custom rows)
            other_pen_str = request.POST.get('other_penalty', '0.00').strip()
            other_reason_str = request.POST.get('other_reason', '').strip()
            try:
                other_marks = Decimal(other_pen_str)
            except Exception:
                other_marks = Decimal('0.00')

            EvaluatorIncident.objects.filter(
                performance=perf,
                incident_type=IncidentType.OTHER_RULE,
                evaluator_seat=eval_role,
                affected_item_numbers__startswith='CUSTOM-'
            ).delete()

            if other_marks > Decimal('0.00'):
                EvaluatorIncident.objects.update_or_create(
                    performance=perf,
                    incident_type=IncidentType.OTHER_RULE,
                    evaluator_seat=eval_role,
                    affected_item_numbers='',
                    defaults={
                        'chest_number': entry.chest_number if entry else str(perf.id),
                        'reporting_evaluator': request.user,
                        'player_target': target_player,
                        'penalty_marks': other_marks,
                        'evidence_notes': other_reason_str or 'Other technical penalty',
                        'chief_decision': 'APPROVED',
                    }
                )
            else:
                EvaluatorIncident.objects.filter(
                    performance=perf,
                    incident_type=IncidentType.OTHER_RULE,
                    evaluator_seat=eval_role,
                    affected_item_numbers=''
                ).delete()

            extra_other_marks_list = request.POST.getlist('extra_other_penalty')
            extra_other_reasons_list = request.POST.getlist('extra_other_reason')
            for ex_idx, ex_raw in enumerate(extra_other_marks_list, start=1):
                try:
                    ex_val = Decimal(str(ex_raw or '0').strip())
                except Exception:
                    ex_val = Decimal('0.00')
                ex_reason = (extra_other_reasons_list[ex_idx - 1] if ex_idx - 1 < len(extra_other_reasons_list) else '').strip()
                if ex_val > Decimal('0.00'):
                    EvaluatorIncident.objects.create(
                        performance=perf,
                        incident_type=IncidentType.OTHER_RULE,
                        evaluator_seat=eval_role,
                        affected_item_numbers=f'CUSTOM-{ex_idx}',
                        chest_number=entry.chest_number if entry else str(perf.id),
                        reporting_evaluator=request.user,
                        player_target=target_player,
                        penalty_marks=ex_val,
                        evidence_notes=ex_reason or f'Additional penalty #{ex_idx}',
                        chief_decision='APPROVED',
                    )

            # 3. Multiple COP 2025-26 Violation Penalties (Multi-Select + Legacy Fallback)
            ev_type = entry.event_config.event_type if (entry and entry.event_config) else ''
            has_multi_cop_ui = (request.POST.get('has_multi_cop_ui') == '1')
            triggered_cop_dq_types = []

            if has_multi_cop_ui:
                multi_cop_keys = ['EXTRA_ASANA', 'MISSING_SUBCATEGORY', 'MAJOR_CATEGORY_DEFICIT', 'FORMATION_INFRACTION', 'INVALID_ASANA']
                for ctype in multi_cop_keys:
                    if request.POST.get(f'cop_selected_{ctype}') == '1':
                        raw_cnt = (request.POST.get(f'cop_count_{ctype}') or '1').strip()
                        raw_itm = (request.POST.get(f'cop_item_{ctype}') or '').strip()
                        try:
                            c_cnt = max(1, int(raw_cnt))
                        except (ValueError, TypeError):
                            c_cnt = 1
                        cop_res = calculate_cop_evaluator_penalty(ev_type, ctype, occurrence_index=c_cnt, category_count=c_cnt)
                        if cop_res['outcome'] != 'NONE':
                            EvaluatorIncident.objects.update_or_create(
                                performance=perf,
                                incident_type=ctype,
                                evaluator_seat=eval_role,
                                defaults={
                                    'chest_number': entry.chest_number if entry else str(perf.id),
                                    'reporting_evaluator': request.user,
                                    'player_target': target_player,
                                    'affected_item_numbers': raw_itm,
                                    'penalty_marks': cop_res['penalty_marks'],
                                    'zeroes_item': cop_res['zeroes_item'],
                                    'evidence_notes': 'DQ' if cop_res['is_dq'] else f"COP {ctype.replace('_', ' ').title()} (count={c_cnt})",
                                    'chief_decision': 'APPROVED',
                                }
                            )
                            if cop_res.get('is_dq'):
                                triggered_cop_dq_types.append(ctype)
                    else:
                        EvaluatorIncident.objects.filter(
                            performance=perf,
                            incident_type=ctype,
                            evaluator_seat=eval_role
                        ).delete()
            else:
                cop_type = request.POST.get('cop_incident_type', '').strip()
                cop_count_str = request.POST.get('cop_count', '1').strip()
                cop_item_str = request.POST.get('cop_affected_item', '').strip()
                try:
                    cop_count = max(1, int(cop_count_str))
                except (ValueError, TypeError):
                    cop_count = 1
                if cop_type:
                    cop_res = calculate_cop_evaluator_penalty(
                        ev_type,
                        cop_type,
                        occurrence_index=cop_count,
                        category_count=cop_count,
                    )
                    if cop_res['outcome'] != 'NONE':
                        EvaluatorIncident.objects.update_or_create(
                            performance=perf,
                            incident_type=cop_type,
                            evaluator_seat=eval_role,
                            defaults={
                                'chest_number': entry.chest_number if entry else str(perf.id),
                                'reporting_evaluator': request.user,
                                'player_target': target_player,
                                'affected_item_numbers': cop_item_str,
                                'penalty_marks': cop_res['penalty_marks'],
                                'zeroes_item': cop_res['zeroes_item'],
                                'evidence_notes': 'DQ' if cop_res['is_dq'] else f"Auto COP ({cop_res['outcome']}): {cop_type} (count={cop_count})",
                                'chief_decision': 'APPROVED',
                            }
                        )
                        if cop_res.get('is_dq'):
                            triggered_cop_dq_types.append(cop_type)

            # Calculate and save evaluator totals
            sub.raw_total = Decimal(str(invalid_count))
            sub.effective_total = Decimal(str(invalid_count * 2))
            if action == 'submit_sheet':
                sub.is_draft = False
                sub.is_submitted = True
                sub.is_locked = True
                sub.submitted_at = timezone.now()
                sub.save()

                # Trigger central DQ for confirmed COP evaluator DQ violations on sheet submission
                if post_seq_pen == 'DQ' and perf.status != PerformanceStatus.DISQUALIFIED:
                    try:
                        apply_disqualification(
                            perf,
                            reason='COP Rule: More than 3 sequence changes in routine',
                            source=DisqualificationSource.EVALUATOR,
                            acting_user=request.user,
                            rule_reference='COP 2025-26: Sequence Changes > 3',
                            ip_address=request.META.get('REMOTE_ADDR'),
                        )
                    except PermissionDenied:
                        pass
                elif triggered_cop_dq_types and perf.status != PerformanceStatus.DISQUALIFIED:
                    cop_reason_map = {
                        'EXTRA_ASANA': 'COP Rule: Second extra asana/formation performed beyond permitted 10 items',
                        'MISSING_SUBCATEGORY': 'COP Rule: Missing more than 3 asana subcategories',
                        'MAJOR_CATEGORY_DEFICIT': 'COP Rule: Missing more than 3 major asana categories in Artistic Pair',
                        'SEQUENCE_CHANGE': 'COP Rule: More than 3 sequence changes in routine',
                    }
                    first_dq_type = triggered_cop_dq_types[0]
                    try:
                        apply_disqualification(
                            perf,
                            reason=cop_reason_map.get(first_dq_type, f'COP Rule Disqualification: {first_dq_type}'),
                            source=DisqualificationSource.EVALUATOR,
                            acting_user=request.user,
                            rule_reference=f'COP 2025-26: {first_dq_type}',
                            ip_address=request.META.get('REMOTE_ADDR'),
                        )
                    except PermissionDenied:
                        pass

                if sub.performance:
                    calculate_performance_score(sub.performance)
                messages.success(request, f"{'Evaluator 2 (Player 2)' if eval_role == 'EVALUATOR_2' else ('Evaluator 1 (Player 1)' if is_artistic_pair else 'Evaluator')} sheet submitted and locked! Invalid items flagged: {invalid_count}")
                redirect_url = request.path
                params = []
                if perf_id:
                    params.append(f"perf_id={perf_id}")
                elif request.GET.get('panel_id'):
                    params.append(f"panel_id={request.GET.get('panel_id')}")
                if params:
                    redirect_url += '?' + '&'.join(params)
                return redirect(redirect_url)
            else:
                sub.is_draft = True
                sub.save()
                if sub.performance:
                    calculate_performance_score(sub.performance)
                messages.success(request, f"Evaluator draft saved. Invalid items: {invalid_count}")
                redirect_url = request.path
                params = []
                if perf_id:
                    params.append(f"perf_id={perf_id}")
                elif request.GET.get('panel_id'):
                    params.append(f"panel_id={request.GET.get('panel_id')}")
                if params:
                    redirect_url += '?' + '&'.join(params)
                return redirect(redirect_url)

        # Context athlete data for display
        player_badge = None
        assigned_athlete = None
        if is_artistic_pair:
            if eval_role == 'EVALUATOR_2':
                assigned_athlete = entry.partner_athlete if entry else None
                player_badge = {
                    'role_name': 'Evaluator 2',
                    'player_label': 'Player 2',
                    'band_color': 'Blue',
                    'band_class': 'bg-blue-600 text-white border-blue-700',
                    'badge_bg': 'bg-blue-50 text-blue-900 border-blue-200',
                    'athlete_name': assigned_athlete.full_name if assigned_athlete else 'Partner Athlete',
                    'athlete_id': assigned_athlete.public_athlete_id if assigned_athlete else '--',
                    'chest_number': entry.chest_number if entry else '--',
                }
            else:
                assigned_athlete = entry.registration.athlete if (entry and entry.registration) else None
                player_badge = {
                    'role_name': 'Evaluator 1',
                    'player_label': 'Player 1',
                    'band_color': 'Red',
                    'band_class': 'bg-red-600 text-white border-red-700',
                    'badge_bg': 'bg-red-50 text-red-900 border-red-200',
                    'athlete_name': assigned_athlete.full_name if assigned_athlete else 'Player 1',
                    'athlete_id': assigned_athlete.public_athlete_id if assigned_athlete else '--',
                    'chest_number': entry.chest_number if entry else '--',
                }

        awarded_penalties = EvaluatorIncident.objects.filter(performance=perf).select_related('reporting_evaluator').order_by('-id')
        score_calc_summary = calculate_performance_score(perf, persist=False) if perf else {'evaluator_penalties': Decimal('0.00')}
        total_awarded_penalty = score_calc_summary.get('evaluator_penalties', Decimal('0.00'))
        calc_data = perf.calculation_data if (perf and isinstance(perf.calculation_data, dict)) else {}
        dq_audit = calc_data.get('disqualification_audit')
        reinst_history = calc_data.get('reinstatement_history', [])
        is_reinstated = bool(perf and perf.is_reinstated)
        active_dq = perf.active_disqualification if perf else None
        latest_dq = perf.latest_disqualification if perf else None
        dq_history = list(perf.disqualification_records.all().order_by('-disqualified_at')) if perf else []
        can_disqualify = user_can_disqualify_performance(request.user, perf, requested_source=DisqualificationSource.EVALUATOR)[0] if perf else False
        event_type_code = (entry.event_config.event_type if (entry and entry.event_config) else '').upper()

        return render(request, 'scoring/evaluator.html', {
            'is_traditional': False,
            'panel': panel,
            'batch': batch,
            'entry': entry,
            'perf': perf,
            'sub': sub,
            'items': items,
            'item_count': item_count,
            'eval_role': eval_role,
            'event_type_code': event_type_code,
            'is_artistic_pair': is_artistic_pair,
            'player_badge': player_badge,
            'seq_penalty': seq_penalty,
            'seq_is_dq': seq_is_dq,
            'seq_change_asana': seq_change_asana,
            'seq_change_rows': seq_change_rows,
            'other_penalty': other_penalty,
            'other_reason': other_reason,
            'extra_other_rows': extra_other_rows,
            'cop_state': cop_state,
            'awarded_penalties': awarded_penalties,
            'total_awarded_penalty': total_awarded_penalty,
            'dq_audit': dq_audit,
            'reinst_history': reinst_history,
            'is_reinstated': is_reinstated,
            'active_dq': active_dq,
            'latest_dq': latest_dq,
            'dq_history': dq_history,
            'can_disqualify': can_disqualify,
        })

@role_required(RoleChoices.ADMIN, RoleChoices.EVALUATOR, RoleChoices.CD, 'APPROVED_JUDGE')
def evaluator_reference_list(request):
    """
    Dedicated Evaluator Asana Reference Desk:
    - Lists published Master Rolls and their athletes' declared asanas.
    - Allows the Evaluator to manually compare, copy, and verify declared asanas against official Master Roll.
    - Provides:
      * Verification status (Not Reviewed, In Progress, Verified, Discrepancy Found)
      * Discrepancy reporting (Missing, Extra, Incorrect Order, BV Discrepancy, Code/Pose mismatch)
      * One-click 'Copy to Evaluator Desk' or discrepancy synchronization.
    - Evaluator CANNOT modify original Master Roll.
    """
    championship = get_active_championship(request)
    if not championship:
        messages.error(request, "No active championship selected.")
        return redirect('admin_dashboard')

    # Available published or locked master rolls in this championship
    master_rolls = MasterRoll.objects.filter(
        championship=championship,
        status__in=[MasterRollStatus.PUBLISHED, MasterRollStatus.LOCKED]
    ).select_related('event_config', 'age_category', 'panel').order_by('-published_at', '-created_at')

    # If CD or admin, also show draft rolls
    is_cd_or_admin = (is_system_admin(request.user) or (hasattr(request.user, 'role') and request.user.role == RoleChoices.CD) or
                      ScopedRole.objects.filter(user=request.user, championship=championship, role=RoleChoices.CD).exists())

    if is_cd_or_admin:
        master_rolls = MasterRoll.objects.filter(
            championship=championship
        ).select_related('event_config', 'age_category', 'panel').order_by('-published_at', '-created_at')

    selected_roll_id = request.GET.get('roll_id')
    selected_roll = None
    if selected_roll_id:
        selected_roll = master_rolls.filter(id=selected_roll_id).first()
    if not selected_roll and master_rolls.exists():
        selected_roll = master_rolls.first()

    # Search filter
    search_q = request.GET.get('q', '').strip()

    # Handle Evaluator Verification POST actions
    if request.method == 'POST':
        action = request.POST.get('action')
        
        if action == 'update_verification':
            verif_id = request.POST.get('verif_id')
            v = get_object_or_404(EvaluatorAsanaVerification, id=verif_id)
            
            # Evaluator can update verification status and discrepancies, but cannot alter Master Roll itself
            status_val = request.POST.get('status', EvaluatorVerificationStatus.NOT_REVIEWED)
            is_verified = (status_val == EvaluatorVerificationStatus.VERIFIED or request.POST.get('is_verified') == 'true')
            has_disc = (status_val == EvaluatorVerificationStatus.DISCREPANCY_FOUND or request.POST.get('has_discrepancy') == 'true')
            disc_type = request.POST.get('discrepancy_type', 'NONE') if has_disc else 'NONE'
            disc_remarks = request.POST.get('discrepancy_remarks', '').strip()
            obs_code = request.POST.get('observed_code', '').strip()
            obs_bv_str = request.POST.get('observed_bv', '').strip()
            obs_bv = Decimal(obs_bv_str) if obs_bv_str else None

            v.status = status_val
            v.is_verified = is_verified
            v.has_discrepancy = has_disc
            v.discrepancy_type = disc_type
            v.discrepancy_remarks = disc_remarks
            v.observed_code = obs_code
            v.observed_bv = obs_bv
            v.evaluator = request.user
            v.reviewed_at = timezone.now()
            v.save()

            messages.success(request, f"Updated verification for Chest #{v.event_entry.chest_number} Seq #{v.sequence_order} ({v.declared_code}).")
            redirect_url = f"{request.path}?roll_id={selected_roll.id if selected_roll else ''}"
            if request.GET.get('chest_number'):
                redirect_url += f"&chest_number={request.GET.get('chest_number')}"
            return redirect(redirect_url)

        elif action == 'verify_all_athlete':
            entry_id = request.POST.get('event_entry_id')
            if selected_roll and entry_id:
                verifs = EvaluatorAsanaVerification.objects.filter(master_roll=selected_roll, event_entry_id=entry_id)
                verifs.update(
                    status=EvaluatorVerificationStatus.VERIFIED,
                    is_verified=True,
                    has_discrepancy=False,
                    discrepancy_type='NONE',
                    evaluator=request.user,
                    reviewed_at=timezone.now()
                )
                messages.success(request, f"Marked all asanas as Verified for athlete entry.")
            return redirect(f"{request.path}?roll_id={selected_roll.id if selected_roll else ''}&chest_number={request.POST.get('chest_number', '')}")

    # Ensure verifications exist for the selected roll
    if selected_roll:
        from competition.views import ensure_evaluator_verifications
        ensure_evaluator_verifications(selected_roll)

    # Get athletes & their verifications in this roll
    athletes_data = []
    if selected_roll:
        roll_entries = selected_roll.roll_entries.select_related(
            'event_entry__registration__athlete',
            'event_entry__partner_athlete'
        ).order_by('performance_order')

        all_verifs = list(EvaluatorAsanaVerification.objects.filter(
            master_roll=selected_roll
        ).select_related('event_entry').order_by('event_entry_id', 'sequence_order'))

        verifs_by_entry = {}
        for v in all_verifs:
            verifs_by_entry.setdefault(v.event_entry_id, []).append(v)

        # Filter by search if provided
        for r in roll_entries:
            ee = r.event_entry
            ath = ee.registration.athlete
            name_match = (search_q.lower() in ath.full_name.lower()) if search_q else True
            chest_match = (search_q.lower() in str(ee.chest_number or '').lower()) if search_q else True
            if search_q and not (name_match or chest_match):
                continue

            v_list = verifs_by_entry.get(ee.id, [])
            # Also get asana images & details from AsanaSequenceItem
            seq_items = {
                asi.sequence_order: asi
                for asi in AsanaSequenceItem.objects.filter(event_entry=ee, round_type=selected_roll.round_type)
            }
            if not seq_items:
                seq_items = {
                    asi.sequence_order: asi
                    for asi in AsanaSequenceItem.objects.filter(event_entry=ee)
                }

            items_enriched = []
            for v in v_list:
                asi = seq_items.get(v.sequence_order)
                img = (asi.image_url if asi and hasattr(asi, 'image_url') and asi.image_url else
                       (asi.declared_asana.image_url if asi and getattr(asi, 'declared_asana', None) and hasattr(asi.declared_asana, 'image_url') else None))
                name = asi.declared_name if asi else ''
                items_enriched.append({
                    'verif': v,
                    'seq': v.sequence_order,
                    'code': v.declared_code,
                    'name': name,
                    'bv': v.declared_bv,
                    'is_compulsory': v.is_compulsory,
                    'status': v.status,
                    'is_verified': v.is_verified,
                    'has_discrepancy': v.has_discrepancy,
                    'discrepancy_type': v.discrepancy_type,
                    'discrepancy_remarks': v.discrepancy_remarks,
                    'observed_code': v.observed_code,
                    'observed_bv': v.observed_bv,
                    'image_url': img,
                })

            total_count = len(items_enriched)
            verified_count = sum(1 for x in items_enriched if x['is_verified'])
            disc_count = sum(1 for x in items_enriched if x['has_discrepancy'])

            if total_count > 0 and verified_count == total_count:
                overall_status = 'VERIFIED'
            elif disc_count > 0:
                overall_status = 'DISCREPANCY_FOUND'
            elif verified_count > 0:
                overall_status = 'IN_PROGRESS'
            else:
                overall_status = 'NOT_REVIEWED'

            athletes_data.append({
                'roll_entry': r,
                'entry': ee,
                'athlete': ath,
                'partner': ee.partner_athlete,
                'chest_number': ee.chest_number or f"{r.performance_order:03d}",
                'items': items_enriched,
                'total_count': total_count,
                'verified_count': verified_count,
                'disc_count': disc_count,
                'overall_status': overall_status,
            })

    # Filter by specific selected athlete if chest_number is clicked
    selected_chest = request.GET.get('chest_number')
    selected_athlete_data = None
    if selected_chest:
        selected_athlete_data = next((a for a in athletes_data if str(a['chest_number']) == str(selected_chest)), None)

    return render(request, 'scoring/evaluator_reference.html', {
        'championship': championship,
        'master_rolls': master_rolls,
        'selected_roll': selected_roll,
        'athletes_data': athletes_data,
        'selected_athlete_data': selected_athlete_data,
        'selected_chest': selected_chest,
        'search_q': search_q,
        'is_cd_or_admin': is_cd_or_admin,
    })

@role_required(RoleChoices.ADMIN, RoleChoices.CHIEF_JUDGE, RoleChoices.CD, 'APPROVED_JUDGE')
def scoring_chief_judge(request):
    """
    Dedicated Chief Judge Review Desk:
    - Scoped strictly to the active panel assigned to this Chief Judge.
    - Displays ONLY the competitors pushed by the Stage Manager for this panel.
    - Provides a full breakdown of scores for all 7 asanas across D1-D5, Time Judge, and Evaluator.
    """
    championship = get_active_championship(request)
    
    # 1. Identify current panel for this Chief Judge
    panel_qs = JudgePanel.objects.filter(championship=championship).select_related(
        'championship', 'event_config', 'age_category',
        'chief_judge', 'd1_judge', 'd2_judge', 'd3_judge', 'd4_judge', 'd5_judge',
        'time_judge', 'time_judge_2', 'evaluator', 'evaluator_2',
        'artistry_judge', 'artistry_judge_2', 'stage_manager'
    )
    is_admin_or_cd = is_system_admin(request.user) or ScopedRole.objects.filter(
        user=request.user, championship=championship, role=RoleChoices.CD
    ).exists()

    panel_id = request.GET.get('panel_id')
    assigned_panel = None

    if not is_admin_or_cd:
        # Non-admin/CD MUST be the assigned chief_judge for their panel
        user_chief_panels = panel_qs.filter(chief_judge=request.user, is_active=True)
        if not user_chief_panels.exists():
            AuditLog.log(
                action='SECURITY_UNASSIGNED_CHIEF_ACCESS',
                resource_type='JudgePanel',
                resource_id=panel_id or '',
                details={'path': request.path, 'user_id': request.user.id},
                user=request.user,
                ip_address=request.META.get('REMOTE_ADDR')
            )
            return render(request, '403.html', {'message': "Access Denied: You are not assigned as Chief Judge to any active panel in this championship."}, status=403)
        
        if panel_id:
            # Prevent accessing another panel's chief judge console
            matched_panel = user_chief_panels.filter(id=panel_id).first()
            if not matched_panel:
                AuditLog.log(
                    action='SECURITY_CROSS_PANEL_CHIEF_TAMPER',
                    resource_type='JudgePanel',
                    resource_id=panel_id,
                    details={'path': request.path, 'user_id': request.user.id, 'attempted_panel_id': panel_id},
                    user=request.user,
                    ip_address=request.META.get('REMOTE_ADDR')
                )
                return render(request, '403.html', {'message': f"Access Denied: You are not authorized to view or manage Panel #{panel_id} Chief Judge Console."}, status=403)
            assigned_panel = matched_panel
        else:
            assigned_panel = user_chief_panels.first()
    else:
        # Admin / CD can view requested panel or fallback to first
        if panel_id:
            assigned_panel = panel_qs.filter(id=panel_id).first()
        if not assigned_panel:
            assigned_panel = panel_qs.filter(is_active=True).first()

    if not assigned_panel:
        return render(request, 'scoring/no_panel_assigned.html', {'championship': championship})

    # 2. Get active batch and only pushed athletes for this panel
    active_batch = StageBatch.objects.filter(panel=assigned_panel, status='ACTIVE').first()
    batch_entries = active_batch.entries.all() if active_batch else []

    # Get performances ONLY for pushed athletes in this active batch
    if active_batch and batch_entries.exists():
        entry_id_list = list(batch_entries.values_list('id', flat=True))
        order_map = {eid: idx for idx, eid in enumerate(entry_id_list)}
        performances = list(Performance.objects.filter(
            event_entry__in=batch_entries,
            round_type=assigned_panel.round_type
        ).select_related(
            'event_entry__registration__championship',
            'event_entry__registration__athlete',
            'event_entry__event_config',
            'event_entry__age_category'
        ))
        performances.sort(key=lambda p: order_map.get(p.event_entry_id, 9999))
    else:
        performances = []

    current_event = assigned_panel.event_config
    current_cat = assigned_panel.age_category
    gender = assigned_panel.gender
    round_type = assigned_panel.round_type
    event_configs = [current_event] if current_event else []
    categories = [current_cat] if current_cat else []

    perf_id = request.GET.get('perf_id')
    selected_perf = None
    if performances:
        if perf_id:
            try:
                p_id_int = int(perf_id)
                selected_perf = next((p for p in performances if p.id == p_id_int), None)
                if not selected_perf:
                    messages.warning(request, f"Requested competitor (Performance #{perf_id}) is not active in the current batch on {assigned_panel.stage_name}.")
            except (ValueError, TypeError):
                messages.warning(request, "Invalid performance ID requested.")
        else:
            selected_perf = performances[0]

    score_calc = None
    time_judge_review = None
    if selected_perf:
        score_calc = calculate_performance_score(selected_perf, persist=False)
        time_judge_review = build_time_judge_review(selected_perf, score_calc=score_calc)
        is_artistic_pair_event = bool(selected_perf and selected_perf.event_entry and selected_perf.event_entry.event_config and selected_perf.event_entry.event_config.event_type == 'ARTISTIC_PAIR')
        p1_label = f"Evaluator 1 (Player 1 - Red Band)" if is_artistic_pair_event else "Evaluator 1 (Rules/Sequence)"
        p2_label = f"Evaluator 2 (Player 2 - Blue Band)" if is_artistic_pair_event else "Evaluator 2 (Pair Sync)"

        # Enrich seat_status with official assigned judge names and friendly role labels
        seat_judge_map = {
            'D1_JUDGE': ('D1 Judge (Difficulty)', getattr(assigned_panel.d1_judge, 'full_name', 'D1 Official')),
            'D2_JUDGE': ('D2 Judge (Difficulty)', getattr(assigned_panel.d2_judge, 'full_name', 'D2 Official')),
            'D3_JUDGE': ('D3 Judge (Difficulty)', getattr(assigned_panel.d3_judge, 'full_name', 'D3 Official')),
            'D4_JUDGE': ('D4 Judge (Difficulty)', getattr(assigned_panel.d4_judge, 'full_name', 'D4 Official')),
            'D5_JUDGE': ('D5 Judge (Difficulty)', getattr(assigned_panel.d5_judge, 'full_name', 'D5 Official')),
            'TIME_JUDGE': ('Time Judge 1 (Hold Timer)', getattr(assigned_panel.time_judge, 'full_name', 'Time Official')),
            'TIME_JUDGE_2': ('Time Judge 2 (Routine)', getattr(assigned_panel.time_judge_2, 'full_name', 'Time Official 2')),
            'EVALUATOR': (p1_label, getattr(assigned_panel.evaluator, 'full_name', 'Evaluator 1')),
            'EVALUATOR_2': (p2_label, getattr(assigned_panel.evaluator_2, 'full_name', 'Evaluator 2')),
            'ARTISTRY_JUDGE': ('Artistry Judge 1', getattr(assigned_panel.artistry_judge, 'full_name', 'Artistry Official')),
            'ARTISTRY_JUDGE_2': ('Artistry Judge 2', getattr(assigned_panel.artistry_judge_2, 'full_name', 'Artistry Official 2')),
        }
        for seat in score_calc.get('seat_status', []):
            rc = seat.get('role_code')
            info = seat_judge_map.get(rc, (rc.replace('_', ' ').title(), 'Official'))
            seat['role_label'] = info[0]
            seat['judge_name'] = info[1]
            if seat.get('is_submitted'):
                seat['badge_class'] = 'bg-emerald-100 text-emerald-800 border-emerald-200'
            else:
                seat['badge_class'] = 'bg-amber-100 text-amber-800 border-amber-200'

    if request.method == 'POST':
        action = request.POST.get('action')
        p_id = request.POST.get('performance_id')
        perf = get_object_or_404(Performance, id=p_id)

        if action == 'provisional_release':
            if perf.status == PerformanceStatus.DISQUALIFIED:
                messages.error(request, f"Release Blocked: Competitor {perf.chest_number} is DISQUALIFIED.")
                return redirect(f"/scoring/chief-judge/?perf_id={perf.id}&event_id={current_event.id if current_event else ''}&cat_id={current_cat.id if current_cat else ''}&gender={gender}&round_type={round_type}")
            calc = calculate_performance_score(perf)
            if not calc['can_release']:
                for r in calc['block_reasons']:
                    messages.error(request, f"Release Blocked: {r}")
                return redirect(f"/scoring/chief-judge/?perf_id={perf.id}&event_id={current_event.id if current_event else ''}&cat_id={current_cat.id if current_cat else ''}&gender={gender}&round_type={round_type}")

            perf.status = PerformanceStatus.PROVISIONAL_RELEASED
            perf.provisional_score = calc['provisional_total']
            perf.final_score = calc['provisional_total']
            perf.chief_approved_by = request.user
            perf.chief_approved_at = datetime.datetime.now()
            perf.save()

            AuditLog.log(
                action='CHIEF_PROVISIONAL_RELEASE',
                resource_type='Performance',
                resource_id=str(perf.id),
                details={
                    'chest_number': perf.chest_number,
                    'provisional_score': str(calc['provisional_total']),
                    'retained_d': str(calc['retained_d']),
                    'penalties': str(calc['penalties']),
                    'seat_count': len(calc['seat_status'])
                },
                user=request.user,
                ip_address=request.META.get('REMOTE_ADDR')
            )
            messages.success(request, f"Provisional score of {calc['provisional_total']} released for Chest {perf.chest_number}! Broadcast to Live Public Screen.")
            return redirect(f"/scoring/chief-judge/?perf_id={perf.id}&event_id={current_event.id if current_event else ''}&cat_id={current_cat.id if current_cat else ''}&gender={gender}&round_type={round_type}")

        elif action == 'approve_incident':
            inc_id = request.POST.get('incident_id')
            inc = get_object_or_404(EvaluatorIncident, id=inc_id, performance=perf)
            inc.chief_decision = 'APPROVED'
            inc.chief_decided_at = timezone.now()
            inc.save(update_fields=['chief_decision', 'chief_decided_at'])
            messages.success(request, f"Incident #{inc.id} ({inc.get_incident_type_display()}) penalty confirmed by Chief Judge.")
            return redirect(f"/scoring/chief-judge/?perf_id={perf.id}&event_id={current_event.id if current_event else ''}&cat_id={current_cat.id if current_cat else ''}&gender={gender}&round_type={round_type}")

        elif action == 'reject_incident':
            inc_id = request.POST.get('incident_id')
            inc = get_object_or_404(EvaluatorIncident, id=inc_id, performance=perf)
            inc.chief_decision = 'REJECTED'
            inc.chief_decided_at = timezone.now()
            inc.save(update_fields=['chief_decision', 'chief_decided_at'])
            messages.info(request, f"Incident #{inc.id} penalty dismissed/rejected by Chief Judge.")
            return redirect(f"/scoring/chief-judge/?perf_id={perf.id}&event_id={current_event.id if current_event else ''}&cat_id={current_cat.id if current_cat else ''}&gender={gender}&round_type={round_type}")

        elif action == 'disqualify_performance':
            dq_reason = (request.POST.get('reason') or '').strip()
            try:
                res = apply_disqualification(
                    perf,
                    reason=dq_reason,
                    source=DisqualificationSource.CHIEF_JUDGE,
                    acting_user=request.user,
                    is_automatic=False,
                    ip_address=request.META.get('REMOTE_ADDR'),
                )
                if res['status'] == 'error':
                    messages.error(request, res['message'])
                elif res['status'] == 'already_disqualified':
                    messages.warning(request, res['message'])
                else:
                    messages.warning(request, res['message'])
            except PermissionDenied as pd_err:
                messages.error(request, str(pd_err))
            return redirect(f"/scoring/chief-judge/?perf_id={perf.id}&event_id={current_event.id if current_event else ''}&cat_id={current_cat.id if current_cat else ''}&gender={gender}&round_type={round_type}")

        elif action == 'reinstate_performance':
            rem_reason = (request.POST.get('reason') or '').strip()
            try:
                res = reinstate_disqualification(
                    perf,
                    reason=rem_reason,
                    acting_user=request.user,
                    ip_address=request.META.get('REMOTE_ADDR'),
                )
                if res['status'] == 'error':
                    messages.error(request, res['message'])
                elif res['status'] == 'not_disqualified':
                    messages.info(request, res['message'])
                else:
                    messages.success(request, res['message'])
            except PermissionDenied as pd_err:
                messages.error(request, str(pd_err))
            return redirect(f"/scoring/chief-judge/?perf_id={perf.id}&event_id={current_event.id if current_event else ''}&cat_id={current_cat.id if current_cat else ''}&gender={gender}&round_type={round_type}")

        elif action == 'hold_performance':
            if perf.status == PerformanceStatus.DISQUALIFIED:
                messages.error(request, f"Cannot hold: Competitor {perf.chest_number} is currently DISQUALIFIED.")
                return redirect(f"/scoring/chief-judge/?perf_id={perf.id}&panel_id={assigned_panel.id}")
            reason = request.POST.get('reason', 'Competition pause requested by Chief Judge').strip()
            remarks = request.POST.get('remarks', '').strip()
            perf.status = PerformanceStatus.HELD
            perf.interruption_reason = reason
            perf.interruption_remarks = remarks
            perf.interrupted_at = timezone.now()
            perf.interrupted_by = request.user
            perf.save(update_fields=['status', 'interruption_reason', 'interruption_remarks', 'interrupted_at', 'interrupted_by'])

            PerformanceInterruptionLog.objects.create(
                performance=perf,
                action='HOLD',
                attempt_number=perf.attempt_number or 1,
                reason=reason,
                remarks=remarks,
                user=request.user
            )
            messages.warning(request, f"Performance for Chest {perf.chest_number} placed on HOLD by Chief Judge.")
            return redirect(f"/scoring/chief-judge/?perf_id={perf.id}&panel_id={assigned_panel.id}")

        elif action == 'resume_performance':
            if perf.status == PerformanceStatus.DISQUALIFIED:
                messages.error(request, f"Cannot resume: Competitor {perf.chest_number} is currently DISQUALIFIED.")
                return redirect(f"/scoring/chief-judge/?perf_id={perf.id}&panel_id={assigned_panel.id}")
            remarks = request.POST.get('remarks', 'Resumed by Chief Judge').strip()
            perf.status = PerformanceStatus.IN_PROGRESS
            perf.save(update_fields=['status'])

            PerformanceInterruptionLog.objects.create(
                performance=perf,
                action='RESUME',
                attempt_number=perf.attempt_number or 1,
                reason="Performance resumed",
                remarks=remarks,
                user=request.user
            )
            messages.success(request, f"Performance for Chest {perf.chest_number} resumed.")
            return redirect(f"/scoring/chief-judge/?perf_id={perf.id}&panel_id={assigned_panel.id}")

        elif action == 'request_correction':
            return redirect(f"/corrections/cd-undo/?perf_id={perf.id}")

    # Sequence items for active performer
    sequence_items = []
    if selected_perf:
        sequence_items = AsanaSequenceItem.objects.filter(
            event_entry=selected_perf.event_entry,
            round_type=selected_perf.round_type
        ).order_by('sequence_order')

    incidents = EvaluatorIncident.objects.filter(performance=selected_perf).order_by('-created_at') if selected_perf else []

    # Calculate previous and next performance for navigation
    prev_perf = None
    next_perf = None
    if selected_perf and performances and len(performances) > 1:
        try:
            curr_idx = next(i for i, p in enumerate(performances) if p.id == selected_perf.id)
            if curr_idx > 0:
                prev_perf = performances[curr_idx - 1]
            if curr_idx < len(performances) - 1:
                next_perf = performances[curr_idx + 1]
        except StopIteration:
            pass

    active_dq = selected_perf.active_disqualification if selected_perf else None
    latest_dq = selected_perf.latest_disqualification if selected_perf else None
    dq_history = list(selected_perf.disqualification_records.all().order_by('-disqualified_at')) if selected_perf else []
    can_disqualify = user_can_disqualify_performance(request.user, selected_perf, requested_source=DisqualificationSource.CHIEF_JUDGE)[0] if selected_perf else False
    can_reinstate = user_can_reinstate_performance(request.user, selected_perf)[0] if selected_perf else False

    return render(request, 'scoring/chief_judge.html', {
        'panel': assigned_panel,
        'batch': active_batch,
        'performances': performances,
        'selected_perf': selected_perf,
        'prev_perf': prev_perf,
        'next_perf': next_perf,
        'score_calc': score_calc,
        'time_judge_review': time_judge_review,
        'sequence_items': sequence_items,
        'incidents': incidents,
        'perf': selected_perf,
        'interruption_logs': selected_perf.interruption_logs.all() if selected_perf else [],
        'championship': championship,
        'event_configs': event_configs,
        'current_event': current_event,
        'categories': categories,
        'current_cat': current_cat,
        'gender': gender,
        'round_type': round_type,
        'active_dq': active_dq,
        'latest_dq': latest_dq,
        'dq_history': dq_history,
        'can_disqualify': can_disqualify,
        'can_reinstate': can_reinstate,
    })

@login_required
def judge_my_scores(request):
    """
    Judge Submitted Scores & Verdict History Module:
    Allows any judge to inspect the scores and judgements they have entered across
    all competitors, batches, and panels.
    - Read-only review with asana-wise breakdown (posture, stability, timing, invalidities, deductions).
    - Grouped by batch and athlete for fast review.
    """
    championship = get_active_championship(request)
    user = request.user

    # Fetch all submissions made by this judge or where this judge is assigned
    submissions_qs = JudgeSubmission.objects.filter(
        judge=user
    ).select_related(
        'performance__event_entry__event_config',
        'performance__event_entry__age_category',
        'performance__batch__panel',
    ).prefetch_related('items').order_by('-submitted_at', '-id')

    if championship:
        submissions_qs = submissions_qs.filter(
            Q(performance__event_entry__event_config__championship=championship) |
            Q(performance__batch__panel__championship=championship)
        )

    # Also include EvaluatorIncident reports filed by this evaluator
    evaluator_incidents = list(EvaluatorIncident.objects.filter(
        reporting_evaluator=user
    ).select_related('performance__event_entry').order_by('-created_at'))

    from registrations.models import AsanaSequenceItem

    # Group submissions by batch
    batch_map = {}
    total_evaluations = 0

    for s in submissions_qs:
        perf = s.performance
        batch = perf.batch if perf else None
        batch_id = batch.id if batch else 0
        panel = batch.panel if batch else None

        if batch_id not in batch_map:
            batch_map[batch_id] = {
                'batch': batch,
                'batch_number': batch.batch_number if batch else None,
                'panel': panel,
                'event_config': perf.event_entry.event_config if (perf and perf.event_entry) else (panel.event_config if panel else None),
                'age_category': perf.event_entry.age_category if (perf and perf.event_entry) else (panel.age_category if panel else None),
                'gender': perf.event_entry.gender if (perf and perf.event_entry) else (panel.gender if panel else 'M'),
                'round_type': perf.round_type if perf else (panel.round_type if panel else 'PRELIMINARY'),
                'stage_name': panel.stage_name if panel else 'Arena',
                'submissions': []
            }

        # Check if pair event
        evt_type = perf.event_entry.event_config.event_type if (perf and perf.event_entry and perf.event_entry.event_config) else ''
        is_artistic_pair = (evt_type == 'ARTISTIC_PAIR')
        is_rhythmic_pair = (evt_type == 'RHYTHMIC_PAIR')
        is_pair = is_artistic_pair or is_rhythmic_pair

        p1_name = "Player 1"
        p2_name = "Player 2"
        if is_pair and perf and perf.event_entry:
            ee = perf.event_entry
            if ee.registration and ee.registration.athlete:
                p1_name = ee.registration.athlete.full_name
            if ee.partner_athlete:
                p2_name = ee.partner_athlete.full_name

        # Pre-resolve asana codes and names for each item
        items_detail = []
        for itm in s.items.all().order_by('sequence_order'):
            pose = None
            if perf and perf.event_entry:
                pose = AsanaSequenceItem.objects.filter(
                    event_entry=perf.event_entry,
                    sequence_order=itm.sequence_order
                ).first()

            items_detail.append({
                'item': itm,
                'seq': itm.sequence_order,
                'code': pose.declared_code if pose else f"A{itm.sequence_order}",
                'name': pose.declared_name if pose else f"Asana #{itm.sequence_order}",
                'is_compulsory': getattr(pose, 'is_compulsory', None),
                'posture': itm.posture_score,
                'stability': itm.stability_score,
                'p1_exec': itm.chest_a_execution,
                'p2_exec': itm.chest_b_execution,
                'formation_score': itm.formation_score,
                'timing_contrib': itm.timing_contrib if hasattr(itm, 'timing_contrib') else itm.timing_contribution,
                'hold_duration': itm.hold_duration_seconds,
                'base_value': itm.base_value,
                'net_score': itm.effective_item_score,
                'is_valid': itm.is_valid,
                'invalid_reason': itm.invalid_reason,
            })

        batch_map[batch_id]['submissions'].append({
            'sub': s,
            'perf': perf,
            'entry': perf.event_entry if perf else None,
            'chest_number': perf.chest_number if perf else '--',
            'athlete_name': perf.event_entry.display_names if (perf and perf.event_entry) else 'Athlete',
            'is_pair': is_pair,
            'is_artistic_pair': is_artistic_pair,
            'is_rhythmic_pair': is_rhythmic_pair,
            'p1_name': p1_name,
            'p2_name': p2_name,
            'time_judge_review': build_time_judge_review(perf) if perf else None,
            'role_label': s.get_judge_role_display() if hasattr(s, 'get_judge_role_display') else s.judge_role,
            'items': items_detail,
            'effective_total': s.effective_total,
            'is_submitted': s.is_submitted,
            'submitted_at': s.submitted_at,
        })
        total_evaluations += 1

    batches_list = list(batch_map.values())

    return render(request, 'scoring/judge_my_scores.html', {
        'championship': championship,
        'batches': batches_list,
        'total_evaluations': total_evaluations,
        'evaluator_incidents': evaluator_incidents,
        'judge_user': user,
    })


def _parse_api_payload(request):
    """Safely extracts JSON body or POST form payload."""
    if request.content_type and 'application/json' in request.content_type:
        try:
            body = request.body.decode('utf-8') or '{}'
            data = json.loads(body)
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}
    return request.POST


@login_required
def api_disqualify_performance(request):
    """
    Central JSON API endpoint for Evaluator & Chief Judge manual disqualification.
    Never trusts frontend-supplied user IDs, names, or roles; resolves acting user & role strictly from backend auth.
    """
    if request.method != 'POST':
        return JsonResponse({'status': 'error', 'message': 'Method not allowed. Use POST.'}, status=405)

    data = _parse_api_payload(request)
    perf_id = data.get('performance_id')
    reason = data.get('reason', '')
    requested_source = (data.get('source') or '').strip().upper()
    rule_reference = (data.get('rule_reference') or '').strip()

    if not perf_id:
        return JsonResponse({'status': 'error', 'message': 'performance_id is required.'}, status=400)

    perf = Performance.objects.select_related(
        'event_entry__registration__championship',
        'event_entry__registration__athlete',
        'event_entry__partner_athlete',
        'event_entry__event_config',
        'event_entry__age_category',
    ).filter(id=perf_id).first()
    if not perf:
        return JsonResponse({'status': 'error', 'message': 'Performance record not found.'}, status=404)

    if requested_source not in (DisqualificationSource.EVALUATOR, DisqualificationSource.CHIEF_JUDGE):
        # Infer source strictly from backend panel/role relationship
        allowed_eval, _ = user_can_disqualify_performance(request.user, perf, requested_source=DisqualificationSource.EVALUATOR)
        allowed_chief, _ = user_can_disqualify_performance(request.user, perf, requested_source=DisqualificationSource.CHIEF_JUDGE)
        if allowed_chief and not allowed_eval:
            requested_source = DisqualificationSource.CHIEF_JUDGE
        elif allowed_eval:
            requested_source = DisqualificationSource.EVALUATOR
        else:
            requested_source = DisqualificationSource.CHIEF_JUDGE

    try:
        res = apply_disqualification(
            perf,
            reason=reason,
            source=requested_source,
            acting_user=request.user,
            is_automatic=False,
            rule_reference=rule_reference,
            ip_address=request.META.get('REMOTE_ADDR'),
            check_permission=True,
        )
    except PermissionDenied as pd_err:
        return JsonResponse({'status': 'error', 'message': str(pd_err)}, status=403)

    http_status = res.get('http_status', 200 if res.get('status') == 'success' else 400)
    return JsonResponse({
        'status': res.get('status'),
        'message': res.get('message'),
        'performance_status': perf.status,
        'record': res.get('record'),
    }, status=http_status)


@login_required
def api_reinstate_performance(request):
    """
    Central JSON API endpoint for controlled REMOVE DISQUALIFICATION / REINSTATE ATHLETE.
    Strictly limited to explicitly authorized roles (CD / System Admin / explicit permission).
    """
    if request.method != 'POST':
        return JsonResponse({'status': 'error', 'message': 'Method not allowed. Use POST.'}, status=405)

    data = _parse_api_payload(request)
    perf_id = data.get('performance_id')
    reason = data.get('reason', '')

    if not perf_id:
        return JsonResponse({'status': 'error', 'message': 'performance_id is required.'}, status=400)

    perf = Performance.objects.select_related(
        'event_entry__registration__championship',
        'event_entry__registration__athlete',
        'event_entry__partner_athlete',
        'event_entry__event_config',
        'event_entry__age_category',
    ).filter(id=perf_id).first()
    if not perf:
        return JsonResponse({'status': 'error', 'message': 'Performance record not found.'}, status=404)

    try:
        res = reinstate_disqualification(
            perf,
            reason=reason,
            acting_user=request.user,
            ip_address=request.META.get('REMOTE_ADDR'),
            check_permission=True,
        )
    except PermissionDenied as pd_err:
        return JsonResponse({'status': 'error', 'message': str(pd_err)}, status=403)

    http_status = res.get('http_status', 200 if res.get('status') == 'success' else 400)
    return JsonResponse({
        'status': res.get('status'),
        'message': res.get('message'),
        'performance_status': perf.status,
        'record': res.get('record'),
    }, status=http_status)


@login_required
def api_disqualification_status(request, perf_id):
    """Read-only JSON status & audit history check for live panel synchronization."""
    perf = get_object_or_404(Performance, id=perf_id)
    active_dq = perf.active_disqualification
    latest_dq = perf.latest_disqualification
    history = [serialize_dq_record(r) for r in perf.disqualification_records.all().order_by('-disqualified_at')]
    return JsonResponse({
        'performance_id': perf.id,
        'performance_status': perf.status,
        'is_disqualified': perf.status == PerformanceStatus.DISQUALIFIED,
        'is_reinstated': perf.is_reinstated,
        'active_disqualification': serialize_dq_record(active_dq),
        'latest_disqualification': serialize_dq_record(latest_dq),
        'history': history,
    })

