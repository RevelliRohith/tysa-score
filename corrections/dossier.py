"""
Server-side Complete Dossier Builder for Competition Director (CD) Correction & Audit.
Reads directly from authoritative TYSA models and scoring calculation engine
without duplicating or modifying official scoring formulas.
"""

from decimal import Decimal
from typing import Any, Dict, List, Optional

from competition.models import JudgePanel, MasterRollEntry, PanelSeatAssignment
from corrections.models import CDCorrectionGrant, GrantStatus
from registrations.models import AsanaSequenceItem
from scoring.models import (
    AsanaScoreItem,
    EvaluatorIncident,
    JudgeSubmission,
    PerformanceStatus,
)
from scoring.services import (
    OVERTIME_DISQUALIFICATION_THRESHOLD,
    calculate_performance_score,
    quantize_score,
    to_decimal,
)
from scoring.views import get_traditional_compulsory_count, get_traditional_target_hold


ROLE_DISPLAY_LABELS = {
    'D1_JUDGE': 'D1 Judge',
    'D2_JUDGE': 'D2 Judge',
    'D3_JUDGE': 'D3 Judge',
    'D4_JUDGE': 'D4 Judge',
    'D5_JUDGE': 'D5 Judge',
    'TIME_JUDGE': 'Time Judge 1',
    'TIME_JUDGE_2': 'Time Judge 2',
    'ARTISTRY_JUDGE': 'Artistry Judge 1',
    'ARTISTRY_JUDGE_2': 'Artistry Judge 2',
    'EVALUATOR': 'Evaluator 1',
    'EVALUATOR_1': 'Evaluator 1',
    'EVALUATOR_2': 'Evaluator 2',
    'CHIEF_JUDGE': 'Chief Judge',
}


def _format_user_identity(user) -> Dict[str, str]:
    if not user:
        return {'name': 'Unassigned', 'id_code': '—', 'email': ''}
    judge_profile = getattr(user, 'judge_profile', None)
    id_code = judge_profile.judge_code if judge_profile else f"USR-{user.id}"
    return {
        'name': user.full_name or user.email,
        'id_code': id_code,
        'email': user.email,
    }


def _resolve_panel_user_for_role(panel: Optional[JudgePanel], role_code: str):
    if not panel:
        return None
    direct_map = {
        'D1_JUDGE': panel.d1_judge,
        'D2_JUDGE': panel.d2_judge,
        'D3_JUDGE': panel.d3_judge,
        'D4_JUDGE': panel.d4_judge,
        'D5_JUDGE': panel.d5_judge,
        'TIME_JUDGE': panel.time_judge,
        'TIME_JUDGE_2': panel.time_judge_2,
        'ARTISTRY_JUDGE': panel.artistry_judge,
        'ARTISTRY_JUDGE_2': panel.artistry_judge_2,
        'EVALUATOR': panel.evaluator,
        'EVALUATOR_1': panel.evaluator,
        'EVALUATOR_2': panel.evaluator_2,
        'CHIEF_JUDGE': panel.chief_judge,
    }
    user = direct_map.get(role_code)
    if user:
        return user
    seat = PanelSeatAssignment.objects.filter(
        panel=panel, seat_name=role_code, is_active=True
    ).select_related('judge').first()
    return seat.judge if seat else None


def _submission_status_info(sub: Optional[JudgeSubmission], has_open_grant: bool) -> Dict[str, str]:
    if not sub:
        return {'label': 'Pending', 'code': 'PENDING', 'tone': 'slate'}
    if has_open_grant:
        return {'label': 'Unlocked for Correction', 'code': 'UNLOCKED', 'tone': 'amber'}
    if sub.is_locked and sub.is_submitted:
        return {'label': 'Locked', 'code': 'LOCKED', 'tone': 'emerald'}
    if sub.is_submitted:
        return {'label': 'Submitted', 'code': 'SUBMITTED', 'tone': 'sky'}
    return {'label': 'Draft', 'code': 'DRAFT', 'tone': 'amber'}


def _raw_item_value(itm: Optional[AsanaScoreItem], is_traditional: bool) -> Decimal:
    if not itm:
        return Decimal('0.000')
    if itm.raw_item_score and itm.raw_item_score > Decimal('0.000'):
        return quantize_score(itm.raw_item_score)
    if is_traditional:
        if any(v is not None for v in [
            itm.detailed_accuracy,
            itm.detailed_mounting_dismounting,
            itm.detailed_stability,
            itm.detailed_grace,
        ]):
            exec_sum = (
                to_decimal(itm.detailed_accuracy)
                + to_decimal(itm.detailed_mounting_dismounting)
                + to_decimal(itm.detailed_stability)
                + to_decimal(itm.detailed_grace)
            )
        else:
            exec_sum = to_decimal(itm.posture_score) + to_decimal(itm.stability_score)
        return quantize_score((exec_sum + to_decimal(itm.timing_contribution)) * to_decimal(itm.base_value, '1.00'))
    if itm.chest_a_execution or itm.chest_b_execution:
        return quantize_score(itm.effective_item_score)
    return quantize_score(to_decimal(itm.execution_score) * to_decimal(itm.base_value, '0.80'))


def _component_summary(itm: Optional[AsanaScoreItem], event_type: str) -> str:
    if not itm:
        return 'No marks entered'
    et = (event_type or '').upper()
    if 'TRADITIONAL' in et:
        if any(v is not None for v in [
            itm.detailed_accuracy,
            itm.detailed_mounting_dismounting,
            itm.detailed_stability,
            itm.detailed_grace,
        ]):
            return (
                f"Acc {to_decimal(itm.detailed_accuracy):.2f} + "
                f"Mnt {to_decimal(itm.detailed_mounting_dismounting):.2f} + "
                f"Stb {to_decimal(itm.detailed_stability):.2f} + "
                f"Grc {to_decimal(itm.detailed_grace):.2f} + "
                f"T {to_decimal(itm.timing_contribution):.2f} (×{to_decimal(itm.base_value, '1.00'):.2f})"
            )
        return (
            f"P {to_decimal(itm.posture_score):.2f} + "
            f"S {to_decimal(itm.stability_score):.2f} + "
            f"T {to_decimal(itm.timing_contribution):.2f} (×{to_decimal(itm.base_value, '1.00'):.2f})"
        )
    if 'ARTISTIC_PAIR' in et:
        return (
            f"P1 {to_decimal(itm.chest_a_execution):.2f}×{to_decimal(itm.chest_a_bv, '1.00'):.2f} | "
            f"P2 {to_decimal(itm.chest_b_execution):.2f}×{to_decimal(itm.chest_b_bv, '1.00'):.2f} | "
            f"Form {to_decimal(itm.formation_score):.2f}"
        )
    if 'RHYTHMIC' in et:
        return (
            f"(({to_decimal(itm.chest_a_execution):.2f}+{to_decimal(itm.chest_b_execution):.2f})/2) "
            f"× BV {to_decimal(itm.base_value, '1.00'):.2f}"
        )
    return f"Exec {to_decimal(itm.execution_score):.2f} × BV {to_decimal(itm.base_value, '0.80'):.2f}"


def _snapshot_time_summary(snap: Optional[Dict[str, Any]], judge_role: str) -> str:
    if not snap:
        return '—'
    if judge_role in ('TIME_JUDGE', 'TIME_JUDGE_2'):
        items = snap.get('items', [])
        holds = [f"#{i.get('sequence_order')}:{i.get('hold_duration_seconds')}s" for i in items[:4]]
        more = f" (+{len(items) - 4} more)" if len(items) > 4 else ''
        tw = snap.get('raw_total', '0.000')
        eff = snap.get('effective_total', '0.000')
        return f"Routine/Total: {tw} | Effective: {eff}" + (f" [{', '.join(holds)}{more}]" if holds else '')
    # Non-time judge: show item timing contribution if present (Traditional)
    items = snap.get('items', [])
    contribs = [i.get('timing_contribution') for i in items if i.get('timing_contribution') not in (None, '', '0', '0.00', '0.000')]
    if contribs:
        return f"{len(contribs)} item(s) w/ timing contrib"
    return 'N/A'


def _snapshot_penalty_summary(snap: Optional[Dict[str, Any]], judge_role: str) -> str:
    if not snap:
        return '—'
    pen_total = snap.get('penalty_total')
    incidents = snap.get('evaluator_incidents_snapshot') or []
    if judge_role in ('EVALUATOR', 'EVALUATOR_1', 'EVALUATOR_2'):
        invalid_cnt = sum(1 for i in snap.get('items', []) if not i.get('is_valid', True))
        return f"Deduction: {pen_total or '0.00'} | Incidents: {len(incidents)} | Invalid Asanas: {invalid_cnt}"
    if pen_total and to_decimal(pen_total) > Decimal('0.00'):
        return f"Penalty: -{to_decimal(pen_total):.2f}"
    return '0.00'


def build_cd_performance_dossier(
    performance,
    championship,
    score_calc: Optional[Dict[str, Any]] = None,
    assigned_panel: Optional[JudgePanel] = None,
) -> Dict[str, Any]:
    """
    Constructs complete judge-wise, asana-wise, time-wise, evaluator-penalty,
    final-score, and correction-history dossier for a single performance.
    """
    if score_calc is None:
        score_calc = calculate_performance_score(performance, persist=False)

    event_entry = performance.event_entry
    event_config = event_entry.event_config
    event_type = (event_config.event_type if event_config else 'TRADITIONAL').upper()
    is_traditional = 'TRADITIONAL' in event_type
    is_artistic_pair = 'ARTISTIC_PAIR' in event_type
    round_type = performance.round_type
    sequence_count = 7 if is_traditional else 10

    if not assigned_panel:
        if performance.batch and performance.batch.panel:
            assigned_panel = performance.batch.panel
        else:
            assigned_panel = JudgePanel.objects.filter(
                championship=championship,
                event_config=event_config,
                age_category=event_entry.age_category,
                gender=event_entry.gender,
                round_type=round_type,
                is_active=True,
            ).first()

    all_submissions = list(
        JudgeSubmission.objects.filter(performance=performance)
        .select_related('judge', 'judge__judge_profile', 'artistry_breakdown')
        .prefetch_related('items', 'correction_grants')
        .order_by('judge_role', '-version')
    )

    # Latest version per judge_role
    latest_sub_by_role: Dict[str, JudgeSubmission] = {}
    for s in all_submissions:
        if s.judge_role not in latest_sub_by_role or s.version > latest_sub_by_role[s.judge_role].version:
            latest_sub_by_role[s.judge_role] = s

    # Grants mapped by submission & chronological list
    all_grants = list(
        CDCorrectionGrant.objects.filter(performance=performance)
        .select_related('judge_submission__judge', 'granted_by', 'resubmitted_by', 'revoked_by')
        .order_by('granted_at', 'id')
    )
    open_grant_sub_ids = {g.judge_submission_id for g in all_grants if g.status == GrantStatus.OPEN}
    earliest_orig_snap_by_sub_id: Dict[int, Dict[str, Any]] = {}
    for g in all_grants:
        if g.judge_submission_id not in earliest_orig_snap_by_sub_id and g.original_snapshot:
            earliest_orig_snap_by_sub_id[g.judge_submission_id] = g.original_snapshot

    # Dynamic judge discovery
    confirmed_d_count = score_calc.get('confirmed_d_count', 5 if is_traditional else 4)
    highest_d_in_subs = max(
        [int(r[1]) for r in latest_sub_by_role if r.startswith('D') and r.endswith('_JUDGE') and r[1].isdigit()] or [0]
    )
    dynamic_d_count = max(confirmed_d_count, highest_d_in_subs)
    d_roles = [f"D{i}_JUDGE" for i in range(1, dynamic_d_count + 1)]

    # Dynamic full role list (every relevant official on this performance)
    ordered_roles = list(d_roles) + ['TIME_JUDGE']
    if not is_traditional or 'TIME_JUDGE_2' in latest_sub_by_role or (assigned_panel and assigned_panel.time_judge_2_id):
        ordered_roles.append('TIME_JUDGE_2')
    if not is_traditional:
        ordered_roles.extend(['ARTISTRY_JUDGE', 'ARTISTRY_JUDGE_2'])
    if 'EVALUATOR_1' in latest_sub_by_role and 'EVALUATOR' not in latest_sub_by_role:
        ordered_roles.append('EVALUATOR_1')
    else:
        ordered_roles.append('EVALUATOR')
    if is_artistic_pair or 'EVALUATOR_2' in latest_sub_by_role or (assigned_panel and assigned_panel.evaluator_2_id):
        ordered_roles.append('EVALUATOR_2')
    if 'CHIEF_JUDGE' in latest_sub_by_role or (assigned_panel and assigned_panel.chief_judge_id):
        ordered_roles.append('CHIEF_JUDGE')

    # Panel trimming info by role
    trim_details = score_calc.get('panel_trim_details') or {}
    discarded_by_role = {
        d.get('role'): d.get('reason', 'Trimmed')
        for d in trim_details.get('discarded_scores', [])
        if isinstance(d, dict) and d.get('role')
    }

    # Build D-judge columns for Asana Matrix
    d_judge_columns: List[Dict[str, Any]] = []
    for d_role in d_roles:
        sub = latest_sub_by_role.get(d_role)
        judge_user = (sub.judge if sub and sub.judge else None) or _resolve_panel_user_for_role(assigned_panel, d_role)
        ident = _format_user_identity(judge_user)
        has_open = bool(sub and sub.id in open_grant_sub_ids)
        st = _submission_status_info(sub, has_open)
        trim_reason = discarded_by_role.get(d_role)
        raw_tot = quantize_score(sub.raw_total) if sub else Decimal('0.000')
        eff_tot = quantize_score(sub.effective_total) if sub else Decimal('0.000')

        d_judge_columns.append({
            'role_code': d_role,
            'short_label': d_role.replace('_JUDGE', ''),
            'role_label': ROLE_DISPLAY_LABELS.get(d_role, d_role),
            'judge_name': ident['name'],
            'judge_id_code': ident['id_code'],
            'submission': sub,
            'status_label': st['label'],
            'status_code': st['code'],
            'status_tone': st['tone'],
            'version': sub.version if sub else None,
            'is_trimmed': bool(trim_reason),
            'trim_reason': trim_reason or ('Retained in Panel Avg' if sub and sub.is_submitted else 'Pending'),
            'raw_total': raw_tot,
            'effective_total': eff_tot,
            'invalidated_loss': max(Decimal('0.000'), quantize_score(raw_tot - eff_tot)),
        })

    # Pre-index items, declared sequence, and evaluator incidents
    declared_seqs = {
        asi.sequence_order: asi
        for asi in AsanaSequenceItem.objects.filter(event_entry=event_entry, round_type=round_type)
    }
    if not declared_seqs:
        declared_seqs = {
            asi.sequence_order: asi
            for asi in AsanaSequenceItem.objects.filter(event_entry=event_entry)
        }

    items_by_role_seq: Dict[tuple, AsanaScoreItem] = {}
    for role_name, sub in latest_sub_by_role.items():
        for itm in sub.items.all():
            items_by_role_seq[(role_name, itm.sequence_order)] = itm

    db_incidents = list(
        EvaluatorIncident.objects.filter(performance=performance)
        .select_related('reporting_evaluator', 'reporting_evaluator__judge_profile')
        .order_by('id')
    )

    incidents_by_seq: Dict[int, List[Dict[str, Any]]] = {}
    for inc in db_incidents:
        ev_ident = _format_user_identity(inc.reporting_evaluator)
        inc_dict = {
            'id': inc.id,
            'category': inc.get_incident_type_display(),
            'category_code': inc.incident_type,
            'penalty_marks': quantize_score(inc.penalty_marks),
            'reason': inc.evidence_notes or inc.get_incident_type_display(),
            'chief_decision': inc.chief_decision or 'PENDING',
            'zeroes_item': inc.zeroes_item,
            'is_dq': (inc.evidence_notes or '').strip().upper() == 'DQ',
            'player_target': inc.player_target,
            'judge_name': ev_ident['name'],
            'judge_id_code': ev_ident['id_code'],
            'evaluator_seat': inc.evaluator_seat,
            'affected_raw': inc.affected_item_numbers or '',
        }
        affected_seqs = []
        if inc.affected_item_numbers:
            for part in inc.affected_item_numbers.split(','):
                part = part.strip()
                if part.isdigit():
                    affected_seqs.append(int(part))
        elif inc.declared_position:
            affected_seqs.append(int(inc.declared_position))
        for seq_num in affected_seqs:
            incidents_by_seq.setdefault(seq_num, []).append(inc_dict)

    # Evaluator identity & metadata
    eval1_sub = latest_sub_by_role.get('EVALUATOR') or latest_sub_by_role.get('EVALUATOR_1')
    eval2_sub = latest_sub_by_role.get('EVALUATOR_2')
    eval1_user = (eval1_sub.judge if eval1_sub else None) or _resolve_panel_user_for_role(assigned_panel, 'EVALUATOR')
    eval1_ident = _format_user_identity(eval1_user)
    eval1_status = _submission_status_info(eval1_sub, bool(eval1_sub and eval1_sub.id in open_grant_sub_ids))

    t1_sub = latest_sub_by_role.get('TIME_JUDGE')
    t2_sub = latest_sub_by_role.get('TIME_JUDGE_2')
    t1_user = (t1_sub.judge if t1_sub else None) or _resolve_panel_user_for_role(assigned_panel, 'TIME_JUDGE')
    t2_user = (t2_sub.judge if t2_sub else None) or _resolve_panel_user_for_role(assigned_panel, 'TIME_JUDGE_2')
    t1_ident = _format_user_identity(t1_user)
    t2_ident = _format_user_identity(t2_user)
    t1_status = _submission_status_info(t1_sub, bool(t1_sub and t1_sub.id in open_grant_sub_ids))
    t2_status = _submission_status_info(t2_sub, bool(t2_sub and t2_sub.id in open_grant_sub_ids))

    reconciled_timing = score_calc.get('reconciled_timing') or {}
    reconciled_holds_by_seq = {
        h.get('sequence_order'): h for h in reconciled_timing.get('reconciled_holds', [])
    }

    # Traditional T-box penalties (metadata + item timing_penalty)
    trad_t_penalties = []
    if is_traditional and t1_sub and t1_sub.calculation_metadata:
        for tp in t1_sub.calculation_metadata.get('traditional_t_penalties', []):
            trad_t_penalties.append(tp)

    d_matrix_by_seq = {row['seq']: row for row in score_calc.get('d_matrix', [])}
    trad_comp_count = get_traditional_compulsory_count(round_type) if is_traditional else 0

    asana_matrix_rows: List[Dict[str, Any]] = []
    asana_time_rows: List[Dict[str, Any]] = []

    for seq in range(1, sequence_count + 1):
        decl = declared_seqs.get(seq)
        m_row = d_matrix_by_seq.get(seq, {})
        code = m_row.get('code') or (decl.declared_code if decl and decl.declared_code else f"A{seq}")
        name = m_row.get('name') or (decl.declared_name if decl and decl.declared_name else f"Asana {seq}")
        bv = m_row.get('bv') or (decl.declared_bv if decl and decl.declared_bv else Decimal('1.00' if is_traditional else '0.80'))
        if is_traditional:
            is_comp = (
                decl.is_compulsory
                if (decl and hasattr(decl, 'is_compulsory') and decl.is_compulsory is not None)
                else (seq <= trad_comp_count)
            )
            category_type = 'COMPULSORY' if is_comp else 'OPTIONAL'
        else:
            is_comp = False
            category_type = getattr(decl, 'category_type', '') or 'MUSIC'

        # Judge cells aligned 1:1 with d_judge_columns
        judge_cells = []
        for col in d_judge_columns:
            sub = col['submission']
            itm = items_by_role_seq.get((col['role_code'], seq))
            raw_val = _raw_item_value(itm, is_traditional)
            eff_val = quantize_score(itm.effective_item_score) if itm else Decimal('0.000')
            orig_val = raw_val
            was_corrected = False
            if sub and sub.id in earliest_orig_snap_by_sub_id:
                snap_items = earliest_orig_snap_by_sub_id[sub.id].get('items', [])
                snap_itm = next((si for si in snap_items if si.get('sequence_order') == seq), None)
                if snap_itm:
                    orig_val = quantize_score(to_decimal(snap_itm.get('raw_item_score', raw_val)))
                    was_corrected = (orig_val != raw_val)

            judge_cells.append({
                'role_code': col['role_code'],
                'judge_name': col['judge_name'],
                'judge_id_code': col['judge_id_code'],
                'submission_status': col['status_label'],
                'original_score': orig_val,
                'current_raw_score': raw_val,
                'effective_score': eff_val,
                'component_summary': _component_summary(itm, event_type),
                'is_trimmed_panel': col['is_trimmed'],
                'was_corrected': was_corrected,
                'has_entry': itm is not None,
            })

        # Time eval per asana
        t1_itm = items_by_role_seq.get(('TIME_JUDGE', seq))
        t2_itm = items_by_role_seq.get(('TIME_JUDGE_2', seq))

        if is_traditional:
            expected_hold = get_traditional_target_hold(round_type, is_comp)
            if not is_comp and decl and getattr(decl, 'declared_hold_time', None):
                expected_hold = to_decimal(decl.declared_hold_time)
            rec_hold = to_decimal(t1_itm.hold_duration_seconds) if t1_itm else None
            time_diff = quantize_score(rec_hold - expected_hold, 2) if rec_hold is not None else None
            cutoff_75 = quantize_score(expected_hold * Decimal('0.75'), 2)
            met_75 = (rec_hold is not None and rec_hold >= cutoff_75) if rec_hold is not None else None
            t_contrib = to_decimal(t1_itm.timing_contribution) if t1_itm else Decimal('0.000')
            t_attempt = t1_itm.attempt_number if t1_itm else 1
            t_pen_val = to_decimal(t1_itm.timing_penalty) if t1_itm else Decimal('0.00')
            t_pen_reason = (t1_itm.timing_penalty_reason or '') if t1_itm else ''

            if rec_hold is None:
                t_calc_note = 'No timing reading submitted'
            elif t_contrib <= Decimal('0.000'):
                t_calc_note = f"Below 75% cutoff ({cutoff_75:.0f}s): Timing = 0.000 & Asana Score = 0.000"
            elif rec_hold >= expected_hold:
                t_calc_note = f"Target hold achieved (Attempt {t_attempt}: +{quantize_score(t_contrib):.3f})"
            else:
                t_calc_note = f"Annexure {'B' if t_attempt == 2 else 'A'} partial hold (Attempt {t_attempt}: +{quantize_score(t_contrib):.3f})"

            time_eval_row = {
                'seq': seq,
                'code': code,
                'name': name,
                'is_traditional': True,
                'recorded_hold': rec_hold,
                'expected_hold': expected_hold,
                'cutoff_75': cutoff_75,
                'met_75': met_75,
                'time_diff': time_diff,
                'attempt_number': t_attempt,
                'timing_contrib': quantize_score(t_contrib),
                't_penalty': quantize_score(t_pen_val),
                't_penalty_reason': t_pen_reason,
                'calc_note': t_calc_note,
                'status_label': t1_status['label'],
            }
        else:
            rec_h = reconciled_holds_by_seq.get(seq, {})
            h1 = rec_h.get('t1_raw') if rec_h else (int(round(t1_itm.hold_duration_seconds)) if t1_itm else None)
            h2 = rec_h.get('t2_raw') if rec_h else (int(round(t2_itm.hold_duration_seconds)) if t2_itm else None)
            acc_h = rec_h.get('accepted_hold') if rec_h else (h1 if h1 is not None else h2)
            ta_val = to_decimal(rec_h.get('ta_marks')) if rec_h else (
                Decimal('0.500') if (acc_h is not None and acc_h >= 5) else Decimal('0.000')
            )
            disc_status = rec_h.get('discrepancy_status', 'PENDING' if acc_h is None else ('AGREED' if h1 == h2 else 'SINGLE_READING'))
            is_valid_hold = rec_h.get('is_valid', (acc_h is not None and acc_h >= 5))
            expected_min = Decimal('5')
            diff_h1 = (Decimal(str(h1)) - expected_min) if h1 is not None else None
            diff_h2 = (Decimal(str(h2)) - expected_min) if h2 is not None else None
            if acc_h is None:
                t_calc_note = 'No hold time recorded yet'
            elif is_valid_hold:
                t_calc_note = f"Accepted hold {acc_h}s (>= 5s) -> +0.500 TA marks"
            else:
                t_calc_note = f"Accepted hold {acc_h}s (< 5s / {disc_status}) -> 0.000 TA & D score zeroed"

            time_eval_row = {
                'seq': seq,
                'code': code,
                'name': name,
                'is_traditional': False,
                't1_hold': h1,
                't2_hold': h2,
                'accepted_hold': acc_h,
                'expected_min_hold': 5,
                'diff_t1': diff_h1,
                'diff_t2': diff_h2,
                'discrepancy_status': disc_status,
                'is_valid_hold': is_valid_hold,
                'ta_marks': quantize_score(ta_val),
                'calc_note': t_calc_note,
                't1_status': t1_status['label'],
                't2_status': t2_status['label'],
            }
        asana_time_rows.append(time_eval_row)

        # Evaluator evaluation & penalties on this seq
        eval_itm = items_by_role_seq.get(('EVALUATOR', seq)) or items_by_role_seq.get(('EVALUATOR_1', seq))
        seq_incidents = incidents_by_seq.get(seq, [])
        seq_pen_total = sum(
            (i['penalty_marks'] for i in seq_incidents if i['chief_decision'] != 'REJECTED'),
            Decimal('0.000'),
        )
        is_eval_valid = eval_itm.is_valid if eval_itm else m_row.get('is_eval_valid', True)
        eval_invalid_reason = (
            (eval_itm.invalid_reason if (eval_itm and not eval_itm.is_valid) else '')
            or m_row.get('eval_reason', '')
        )
        observed_code = (
            eval_itm.observed_asana.code
            if (eval_itm and eval_itm.observed_asana)
            else ''
        )

        asana_matrix_rows.append({
            'seq': seq,
            'code': code,
            'name': name,
            'category_type': category_type,
            'bv': bv,
            'judge_cells': judge_cells,
            'time_eval': time_eval_row,
            'evaluator_eval': {
                'evaluator_name': eval1_ident['name'],
                'evaluator_id_code': eval1_ident['id_code'],
                'status_label': eval1_status['label'],
                'is_valid': is_eval_valid,
                'invalid_reason': eval_invalid_reason,
                'observed_code': observed_code,
                'incidents': seq_incidents,
                'penalty_total': quantize_score(seq_pen_total),
            },
            'd_trimmed_mean': m_row.get('trimmed_mean', Decimal('0.000')),
            'final_asana_score': m_row.get('net_item_score', Decimal('0.000')),
            'is_invalid': m_row.get('is_invalid', False),
            'invalid_reason': m_row.get('invalid_reason', ''),
        })

    # Routine Time Evaluation summary (especially Music events TW + TA + Overtime)
    routine_time_summary = None
    if not is_traditional:
        t1_tw = int(round(to_decimal(t1_sub.raw_total))) if (t1_sub and t1_sub.raw_total is not None) else None
        t2_tw = int(round(to_decimal(t2_sub.raw_total))) if (t2_sub and t2_sub.raw_total is not None) else None
        rec_tw = reconciled_timing.get('reconciled_tw_seconds')
        ot_secs = reconciled_timing.get('overtime_seconds', 0)
        ot_ded = quantize_score(score_calc.get('overtime_deduction', Decimal('0.000')))
        is_t_dq = bool(reconciled_timing.get('is_disqualified', False))
        if rec_tw is not None:
            if is_t_dq:
                ot_formula = f"Reconciled TW {rec_tw}s >= {OVERTIME_DISQUALIFICATION_THRESHOLD}s cutoff -> Automatic Disqualification"
            elif ot_secs > 0:
                ot_formula = f"({rec_tw}s - 180s) = {ot_secs}s × 0.50 = -{ot_ded:.3f} marks"
            elif rec_tw < 150:
                ot_formula = f"Duration {rec_tw}s < 150s minimum -> 0.000 TW marks, 0.000 overtime penalty"
            else:
                ot_formula = f"Duration {rec_tw}s within 150s–180s permitted window -> 0.000 overtime penalty"
        else:
            ot_formula = "Awaiting Time Judge submission"

        routine_time_summary = {
            't1_tw_seconds': t1_tw,
            't2_tw_seconds': t2_tw,
            'reconciled_tw_seconds': rec_tw,
            'expected_window': '150s – 180s (Max normal: 180s)',
            'diff_vs_180': (rec_tw - 180) if rec_tw is not None else None,
            'diff_vs_150': (rec_tw - 150) if rec_tw is not None else None,
            'tw_marks': quantize_score(reconciled_timing.get('tw_marks', Decimal('0.000'))),
            'ta_marks': quantize_score(reconciled_timing.get('ta_marks', Decimal('0.000'))),
            'timing_total_before_ot': quantize_score(score_calc.get('timing_score', Decimal('0.000'))),
            'overtime_seconds': ot_secs,
            'overtime_deduction': ot_ded,
            'overtime_formula': ot_formula,
            'final_timing_after_ot': quantize_score(reconciled_timing.get('final_timing_contribution', Decimal('0.000'))),
            'tw_margin_applied': bool(reconciled_timing.get('tw_margin_applied', False)),
            'tw_review_required': bool(reconciled_timing.get('tw_review_required', False)),
            'tw_review_reason': reconciled_timing.get('tw_review_reason', ''),
            'is_timing_dq': is_t_dq,
            'dq_reason': reconciled_timing.get('disqualification_reason', ''),
        }

    # Build separate Evaluator Penalty Details with running score waterfall
    retained_d = quantize_score(score_calc.get('retained_d', Decimal('0.000')))
    artistry_total = quantize_score(score_calc.get('artistry_total', Decimal('0.000')))
    timing_score = quantize_score(score_calc.get('timing_score', Decimal('0.000')))
    overtime_deduction = quantize_score(score_calc.get('overtime_deduction', Decimal('0.000')))
    gross_score = retained_d if is_traditional else quantize_score(retained_d + artistry_total + timing_score)
    score_after_time_ot = max(Decimal('0.000'), quantize_score(gross_score - overtime_deduction))

    penalty_rows: List[Dict[str, Any]] = []
    running_score = score_after_time_ot
    seen_inc_keys = set()

    for inc in db_incidents:
        ev_ident = _format_user_identity(inc.reporting_evaluator)
        inc_key = (inc.incident_type, inc.affected_item_numbers, inc.declared_code)
        is_dedup_duplicate = inc_key in seen_inc_keys
        is_rejected = (inc.chief_decision == 'REJECTED')
        if not is_rejected and not is_dedup_duplicate:
            seen_inc_keys.add(inc_key)

        before_score = running_score
        p_val = quantize_score(inc.penalty_marks)
        if not is_rejected and not is_dedup_duplicate:
            running_score = max(Decimal('0.000'), quantize_score(before_score - p_val))
        after_score = running_score

        if inc.affected_item_numbers:
            affected_label = f"Asana #{inc.affected_item_numbers}"
            if inc.declared_code:
                affected_label += f" ({inc.declared_code})"
        elif inc.declared_position:
            affected_label = f"Asana #{inc.declared_position} ({inc.declared_code or 'Declared'})"
        else:
            affected_label = "Entire Performance"

        penalty_rows.append({
            'category': inc.get_incident_type_display(),
            'category_code': inc.incident_type,
            'asana_affected': affected_label,
            'player_target': inc.get_player_target_display(),
            'judge_name': ev_ident['name'],
            'judge_id_code': ev_ident['id_code'],
            'evaluator_seat': inc.evaluator_seat,
            'penalty_value': p_val,
            'reason': inc.evidence_notes or inc.get_incident_type_display(),
            'chief_decision': inc.get_chief_decision_display(),
            'chief_decision_code': inc.chief_decision,
            'original_score': before_score,
            'score_after_deduction': after_score,
            'zeroes_item': inc.zeroes_item,
            'is_dq': (inc.evidence_notes or '').strip().upper() == 'DQ',
            'dedup_note': 'Shared E1/E2 incident (deduplicated; not charged twice)' if is_dedup_duplicate else '',
        })

    # Also surface metadata-based penalties (if recorded without EvaluatorIncident rows)
    existing_ids = {inc.id for inc in db_incidents}
    for ev_sub in [eval1_sub, eval2_sub]:
        if not ev_sub or not ev_sub.calculation_metadata:
            continue
        ev_ident = _format_user_identity(ev_sub.judge)
        for mp in ev_sub.calculation_metadata.get('penalties', []):
            if mp.get('id') in existing_ids:
                continue
            pts = quantize_score(to_decimal(mp.get('points', 0)))
            before_score = running_score
            running_score = max(Decimal('0.000'), quantize_score(before_score - pts))
            penalty_rows.append({
                'category': mp.get('category') or mp.get('type') or 'Evaluator Penalty',
                'category_code': 'METADATA_PENALTY',
                'asana_affected': mp.get('asana') or 'Performance',
                'player_target': mp.get('player', 'SOLO'),
                'judge_name': ev_ident['name'],
                'judge_id_code': ev_ident['id_code'],
                'evaluator_seat': ev_sub.judge_role,
                'penalty_value': pts,
                'reason': mp.get('reason') or 'Recorded evaluator deduction',
                'chief_decision': 'Approved',
                'chief_decision_code': 'APPROVED',
                'original_score': before_score,
                'score_after_deduction': running_score,
                'zeroes_item': False,
                'is_dq': False,
                'dedup_note': '',
            })

    # Traditional T-Box Penalties
    for tp in trad_t_penalties:
        pts = quantize_score(to_decimal(tp.get('penalty_amount', 0)))
        if pts <= Decimal('0.000'):
            continue
        before_score = running_score
        running_score = max(Decimal('0.000'), quantize_score(before_score - pts))
        penalty_rows.append({
            'category': 'Traditional Time Judge Penalty Box',
            'category_code': 'TRADITIONAL_T_PENALTY',
            'asana_affected': tp.get('asana') or 'Routine / Hold',
            'player_target': 'Solo Athlete',
            'judge_name': t1_ident['name'],
            'judge_id_code': t1_ident['id_code'],
            'evaluator_seat': 'TIME_JUDGE',
            'penalty_value': pts,
            'reason': tp.get('reason') or 'Time judge penalty box deduction',
            'chief_decision': 'Applied',
            'chief_decision_code': 'APPROVED',
            'original_score': before_score,
            'score_after_deduction': running_score,
            'zeroes_item': False,
            'is_dq': False,
            'dedup_note': '',
        })

    # Invalid Asana summary from evaluator items even when penalty_marks == 0
    for row in asana_matrix_rows:
        if not row['evaluator_eval']['is_valid'] and not any(
            i.affected_item_numbers == str(row['seq']) and i.zeroes_item for i in db_incidents
        ):
            penalty_rows.append({
                'category': 'Invalid Asana (Item Zeroed)',
                'category_code': 'INVALID_ASANA',
                'asana_affected': f"Asana #{row['seq']} ({row['code']})",
                'player_target': 'All D Judges',
                'judge_name': eval1_ident['name'],
                'judge_id_code': eval1_ident['id_code'],
                'evaluator_seat': 'EVALUATOR',
                'penalty_value': quantize_score(row['d_trimmed_mean']),
                'reason': row['evaluator_eval']['invalid_reason'] or 'Evaluator marked asana invalid',
                'chief_decision': 'Applied on Item',
                'chief_decision_code': 'APPROVED',
                'original_score': quantize_score(row['d_trimmed_mean']),
                'score_after_deduction': Decimal('0.000'),
                'zeroes_item': True,
                'is_dq': False,
                'dedup_note': 'Item-level invalidation (reflected in D score 0.000)',
            })

    # Disqualification record summary (Performance + MasterRollEntry + Timing DQ)
    roll_dq_entries = list(
        MasterRollEntry.objects.filter(
            event_entry=event_entry, attendance_status='DISQUALIFIED'
        ).select_related('disqualified_by')
    )
    is_disqualified = (
        performance.status == PerformanceStatus.DISQUALIFIED
        or bool(reconciled_timing.get('is_disqualified', False))
        or bool(roll_dq_entries)
        or any(p['is_dq'] for p in penalty_rows)
    )
    dq_reason = performance.disqualification_reason or reconciled_timing.get('disqualification_reason', '')
    if not dq_reason and roll_dq_entries:
        dq_reason = roll_dq_entries[0].disqualification_reason

    # Build Complete Judge-Wise Breakdown (every dynamic judge role)
    eval_penalty_total = quantize_score(score_calc.get('evaluator_penalties', Decimal('0.000')))
    judge_breakdown_rows: List[Dict[str, Any]] = []
    for role_code in ordered_roles:
        sub = latest_sub_by_role.get(role_code)
        judge_user = (sub.judge if sub and sub.judge else None) or _resolve_panel_user_for_role(assigned_panel, role_code)
        ident = _format_user_identity(judge_user)
        has_open = bool(sub and sub.id in open_grant_sub_ids)
        st = _submission_status_info(sub, has_open)
        role_label = ROLE_DISPLAY_LABELS.get(role_code, role_code)

        if role_code in d_roles:
            raw_val = quantize_score(sub.raw_total) if sub else None
            eff_val = quantize_score(sub.effective_total) if sub else None
            lost = max(Decimal('0.000'), quantize_score(raw_val - eff_val)) if (raw_val is not None and eff_val is not None) else Decimal('0.000')
            trim_note = discarded_by_role.get(role_code)
            asana_score_display = f"{raw_val:.3f}" if raw_val is not None else "Pending"
            if is_traditional and sub:
                t_sum = sum((to_decimal(i.timing_contribution) for i in sub.items.all()), Decimal('0.000'))
                time_eval_display = f"Hold contrib +{quantize_score(t_sum):.3f}"
            else:
                time_eval_display = "N/A"
            time_pen_display = "0.000"
            eval_pen_display = f"-{lost:.3f} (invalid items)" if lost > Decimal('0.000') else "0.000"
            final_display = f"{eff_val:.3f}" if eff_val is not None else "Pending"
            if trim_note and eff_val is not None:
                final_display += f" ({trim_note})"
        elif role_code in ('TIME_JUDGE', 'TIME_JUDGE_2'):
            asana_score_display = "N/A"
            if is_traditional:
                holds_cnt = sub.items.count() if sub else 0
                t_sum = quantize_score(sub.effective_total) if sub else None
                time_eval_display = f"{holds_cnt} holds -> +{t_sum:.3f}" if t_sum is not None else "Pending"
                tbox_sum = sum((to_decimal(tp.get('penalty_amount', 0)) for tp in trad_t_penalties), Decimal('0.000'))
                time_pen_display = f"-{tbox_sum:.3f}" if tbox_sum > Decimal('0.000') else "0.000"
                eval_pen_display = "0.000"
                final_display = f"{t_sum:.3f}" if t_sum is not None else "Pending"
            else:
                tw_s = int(round(to_decimal(sub.raw_total))) if (sub and sub.raw_total is not None) else None
                time_eval_display = f"TW: {tw_s}s ({sub.items.filter(hold_duration_seconds__gte=5).count()}/10 holds >=5s)" if (sub and tw_s is not None) else "Pending"
                time_pen_display = f"-{overtime_deduction:.3f}" if overtime_deduction > Decimal('0.000') else "0.000"
                eval_pen_display = "0.000"
                final_display = f"{quantize_score(sub.effective_total):.3f}" if sub else "Pending"
        elif role_code in ('ARTISTRY_JUDGE', 'ARTISTRY_JUDGE_2'):
            art_bd = getattr(sub, 'artistry_breakdown', None) if sub else None
            art_ded = quantize_score(art_bd.artistry_deductions or art_bd.deductions) if art_bd else Decimal('0.000')
            asana_score_display = f"{quantize_score(sub.raw_total):.3f}" if sub else "Pending"
            time_eval_display = "N/A"
            time_pen_display = "0.000"
            eval_pen_display = f"-{art_ded:.3f} (artistry)" if art_ded > Decimal('0.000') else "0.000"
            final_display = f"{quantize_score(sub.effective_total):.3f}" if sub else "Pending"
        elif role_code in ('EVALUATOR', 'EVALUATOR_1', 'EVALUATOR_2'):
            inv_cnt = sub.items.filter(is_valid=False).count() if sub else 0
            asana_score_display = f"{inv_cnt} invalid asana(s)" if sub else "Pending"
            time_eval_display = "N/A"
            time_pen_display = "0.000"
            eval_pen_display = f"-{eval_penalty_total:.3f}" if eval_penalty_total > Decimal('0.000') else "0.000"
            final_display = f"-{eval_penalty_total:.3f} deduction" if eval_penalty_total > Decimal('0.000') else "0.000"
        else:
            asana_score_display = f"{quantize_score(sub.raw_total):.3f}" if sub else "—"
            time_eval_display = "Review / Oversight"
            time_pen_display = "—"
            eval_pen_display = "—"
            final_display = f"{quantize_score(sub.effective_total):.3f}" if sub else "—"

        judge_breakdown_rows.append({
            'role_code': role_code,
            'role_label': role_label,
            'judge_name': ident['name'],
            'judge_id_code': ident['id_code'],
            'asana_score': asana_score_display,
            'time_evaluation': time_eval_display,
            'time_penalty': time_pen_display,
            'evaluator_penalty': eval_pen_display,
            'final_judge_score': final_display,
            'submission_status': st['label'],
            'status_code': st['code'],
            'status_tone': st['tone'],
            'version': sub.version if sub else None,
            'submitted_at': sub.submitted_at if sub else None,
            'submission_id': sub.id if sub else None,
        })

    # Correction History Rows (Original vs Corrected values for scores, time, penalties)
    correction_history_rows: List[Dict[str, Any]] = []
    for g in reversed(all_grants):
        orig = g.original_snapshot or {}
        corr = g.corrected_snapshot or {}
        sub = g.judge_submission
        role_code = sub.judge_role
        ident = _format_user_identity(sub.judge)

        orig_raw = to_decimal(orig.get('raw_total')) if orig else None
        orig_eff = to_decimal(orig.get('effective_total')) if orig else None
        corr_raw = to_decimal(corr.get('raw_total')) if corr else (sub.raw_total if g.status == GrantStatus.RESUBMITTED else None)
        corr_eff = to_decimal(corr.get('effective_total')) if corr else (sub.effective_total if g.status == GrantStatus.RESUBMITTED else None)
        delta_eff = quantize_score(corr_eff - orig_eff) if (corr_eff is not None and orig_eff is not None) else None

        # Per-asana diffs between original and corrected snapshots
        orig_items_map = {i.get('sequence_order'): i for i in orig.get('items', [])}
        corr_items_map = {i.get('sequence_order'): i for i in corr.get('items', [])}
        item_diffs = []
        for seq_num in sorted(set(orig_items_map.keys()) | set(corr_items_map.keys())):
            oi = orig_items_map.get(seq_num, {})
            ci = corr_items_map.get(seq_num, {})
            if not ci:
                continue
            if (
                oi.get('effective_item_score') != ci.get('effective_item_score')
                or oi.get('hold_duration_seconds') != ci.get('hold_duration_seconds')
                or oi.get('is_valid') != ci.get('is_valid')
            ):
                item_diffs.append({
                    'seq': seq_num,
                    'orig_score': oi.get('effective_item_score', '0.000'),
                    'corr_score': ci.get('effective_item_score', '0.000'),
                    'orig_hold': oi.get('hold_duration_seconds', '0.00'),
                    'corr_hold': ci.get('hold_duration_seconds', '0.00'),
                    'orig_valid': oi.get('is_valid', True),
                    'corr_valid': ci.get('is_valid', True),
                })

        correction_history_rows.append({
            'grant_id': g.id,
            'status': g.status,
            'status_display': g.get_status_display(),
            'judge_role_display': ROLE_DISPLAY_LABELS.get(role_code, sub.get_judge_role_display()),
            'judge_name': orig.get('judge_name') or ident['name'],
            'judge_id_code': ident['id_code'],
            'reason': g.reason,
            'remarks': g.remarks,
            'granted_by_name': (g.granted_by.full_name or g.granted_by.email) if g.granted_by else 'System',
            'granted_at': g.granted_at,
            'resubmitted_by_name': (g.resubmitted_by.full_name or g.resubmitted_by.email) if g.resubmitted_by else None,
            'resubmitted_at': g.resubmitted_at,
            'revoked_by_name': (g.revoked_by.full_name or g.revoked_by.email) if g.revoked_by else None,
            'revoked_at': g.revoked_at,
            'orig_raw': quantize_score(orig_raw) if orig_raw is not None else None,
            'orig_eff': quantize_score(orig_eff) if orig_eff is not None else None,
            'corr_raw': quantize_score(corr_raw) if corr_raw is not None else None,
            'corr_eff': quantize_score(corr_eff) if corr_eff is not None else None,
            'delta_eff': delta_eff,
            'orig_time_eval': _snapshot_time_summary(orig, role_code),
            'corr_time_eval': _snapshot_time_summary(corr, role_code) if corr else 'Pending resubmission',
            'orig_penalty': _snapshot_penalty_summary(orig, role_code),
            'corr_penalty': _snapshot_penalty_summary(corr, role_code) if corr else 'Pending resubmission',
            'item_diffs': item_diffs,
        })

    # Final Score Summary
    is_read_only_locked = performance.status in (PerformanceStatus.CD_FINALIZED, PerformanceStatus.DISQUALIFIED)
    official_final = performance.final_score if performance.final_score is not None else score_calc.get('final_total', Decimal('0.000'))
    final_score_summary = {
        'is_traditional': is_traditional,
        'retained_d': retained_d,
        'compulsory_retained_d': quantize_score(score_calc.get('compulsory_retained_d', Decimal('0.000'))),
        'artistry_total': artistry_total,
        'artistry_breakdown': score_calc.get('artistry_breakdown', []),
        'timing_score': timing_score,
        'gross_before_deductions': gross_score,
        'overtime_deduction': overtime_deduction,
        'evaluator_penalties': eval_penalty_total,
        'total_deductions': quantize_score(overtime_deduction + eval_penalty_total),
        'final_aggregated_score': quantize_score(score_calc.get('final_total', Decimal('0.000'))),
        'provisional_score': quantize_score(performance.provisional_score) if performance.provisional_score is not None else None,
        'official_final_score': quantize_score(official_final),
        'status_code': performance.status,
        'status_display': performance.get_status_display(),
        'rank': performance.rank,
        'rank_label': 'Disqualified (DQ)' if is_disqualified else (f"Rank #{performance.rank}" if performance.rank else 'Pending Final Ranking'),
        'is_disqualified': is_disqualified,
        'disqualification_reason': dq_reason,
        'panel_trim_formula': trim_details.get('formula_display', ''),
        'can_release': score_calc.get('can_release', False),
        'block_reasons': score_calc.get('block_reasons', []),
        'is_read_only_locked': is_read_only_locked,
    }

    return {
        'd_judge_columns': d_judge_columns,
        'asana_matrix_rows': asana_matrix_rows,
        'time_evaluation_details': {
            'is_traditional': is_traditional,
            't1_judge': {'name': t1_ident['name'], 'id_code': t1_ident['id_code'], 'status': t1_status['label']},
            't2_judge': {'name': t2_ident['name'], 'id_code': t2_ident['id_code'], 'status': t2_status['label']} if not is_traditional else None,
            'routine_summary': routine_time_summary,
            'asana_time_rows': asana_time_rows,
            't_box_penalties': trad_t_penalties,
        },
        'evaluator_penalty_details': {
            'evaluator_1': {'name': eval1_ident['name'], 'id_code': eval1_ident['id_code'], 'status': eval1_status['label']},
            'penalties': penalty_rows,
            'total_evaluator_penalty': eval_penalty_total,
            'is_disqualified': is_disqualified,
            'disqualification_reason': dq_reason,
            'roll_dq_entries': roll_dq_entries,
        },
        'judge_breakdown_rows': judge_breakdown_rows,
        'final_score_summary': final_score_summary,
        'correction_history_rows': correction_history_rows,
        'is_read_only_locked': is_read_only_locked,
    }
