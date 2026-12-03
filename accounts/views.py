import datetime
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth import login, logout, authenticate, update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator, EmptyPage, PageNotAnInteger
from django.contrib import messages
from django.db.models import Count, Q
from django.http import JsonResponse, HttpResponse
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from .models import (
    User, ScopedRole, RoleChoices, Coach, Volunteer, Guest,
    DistrictAccount, DistrictTempPasswordStatus, DistrictProvisioningRun,
)
from .permissions import (
    is_system_admin, get_authorized_championships, get_active_championship,
    get_user_roles_for_request, get_user_workspaces, get_user_landing_url,
    is_safe_redirect_url, is_user_authorized_for_url,
    admin_required, role_required
)
from .district_provisioning import (
    provision_district_accounts_for_championship,
    consume_pending_credentials_for_accounts,
    reset_district_account_password,
    set_district_account_active,
)
from championships.models import Championship, ChampionshipStatus, DistrictQuota, IndianState, IndianDistrict
from championships.india_geo import get_district_names_for_championship
from athletes.models import Athlete
from registrations.models import ChampionshipRegistration, EventEntry
from judges.models import UniversalJudge, ApprovalStatus
from competition.models import JudgePanel, StageBatch
from scoring.models import Performance
from config.districts import TELANGANA_DISTRICTS
from audit.models import AuditLog
from django.views.decorators.csrf import ensure_csrf_cookie

@ensure_csrf_cookie
def login_view(request):
    """
    Role-aware Authentication & Destination Routing:
    - System Admin -> All Modules dashboard (/dashboard/)
    - CD -> assigned championship CD dashboard (/cd/dashboard/)
    - District User -> own-district dashboard (/district/approvals/)
    - Venue Desk -> Venue Verification (/venue/verification/)
    - Stage Manager -> assigned stage console (/competition/stage/)
    - D/Time/Artistry/Evaluator/Chief -> Judge Portal (/judges/portal/)
    - Jury -> Jury Review (/jury/)
    - Multiple valid roles -> authorized role/championship selection (/accounts/role-select/)
    - No assignment -> clear 'No active assignment' screen (/accounts/no-role/)
    - Pending judge -> own profile and approval status; no scoring access (/judges/portal/)
    - Approved judge without a panel -> Profile and Assigned Panels with 'No Panel Assigned' (/judges/portal/)

    Preserves safe internal next-page redirects ONLY when the destination is authorized.
    Rejects external redirect destinations.
    """
    if request.user.is_authenticated:
        landing = get_user_landing_url(request)
        return redirect(landing)

    if request.method == 'POST':
        login_input = (request.POST.get('email') or request.POST.get('username') or '').strip()
        password = request.POST.get('password', '')

        # Resolve email if user entered username or shorthand
        email = login_input
        if email and '@' not in email:
            dist_acct = DistrictAccount.objects.filter(username__iexact=email).select_related('user').first()
            if dist_acct:
                email = dist_acct.user.email
            else:
                candidate = User.objects.filter(email__iexact=f"{email}@tysa.org").first()
                if candidate:
                    email = candidate.email
                else:
                    candidate = User.objects.filter(email__istartswith=email).first()
                    if candidate:
                        email = candidate.email

        user = authenticate(request, email=email, password=password)
        if user is not None:
            if not user.is_active:
                messages.error(request, "This account has been deactivated. Please contact the administrator.")
                return redirect('login')

            dist_accounts = DistrictAccount.objects.filter(user=user)
            if dist_accounts.exists() and not user.is_superuser:
                active_dist_accounts = dist_accounts.filter(is_active=True, is_archived=False)
                if not active_dist_accounts.exists() and not user.scoped_roles.exclude(role=RoleChoices.DISTRICT_USER).exists():
                    messages.error(request, "This district account has been deactivated. Please contact the administrator.")
                    return redirect('login')

            login(request, user)

            if not user.is_superuser and DistrictAccount.objects.filter(
                user=user, is_active=True, is_archived=False, must_change_password=True
            ).exists():
                messages.info(request, "First login detected. Please set a new permanent password to continue.")
                return redirect('district_change_password')

            messages.success(request, f"Welcome back, {user.full_name or user.email}!")

            # Safe Next-page redirect check
            next_url = request.GET.get('next') or request.POST.get('next')
            if next_url and is_safe_redirect_url(next_url, request.get_host()):
                champ = get_active_championship(request, user=user)
                if is_user_authorized_for_url(user, next_url, champ):
                    return redirect(next_url)
                else:
                    messages.warning(
                        request,
                        "The requested page is outside your authorized role scope. Redirected to your workspace."
                    )

            landing = get_user_landing_url(request)
            return redirect(landing)
        else:
            messages.error(request, "Invalid email or password. Please try again.")

    return render(request, 'accounts/login.html', {
        'hide_navbar': True
    })

def logout_view(request):
    """Safe user logout."""
    logout(request)
    messages.info(request, "You have been safely signed out.")
    return redirect('login')


@never_cache
@login_required
def change_password_view(request):
    """
    Mandatory first-login (and admin-reset) password change view for District Users.
    """
    user = request.user
    dist_acct = DistrictAccount.objects.filter(user=user, is_active=True, is_archived=False).select_related('state', 'district', 'championship').first()

    if request.method == 'POST':
        current_password = request.POST.get('current_password', '')
        new_password = request.POST.get('new_password', '')
        confirm_password = request.POST.get('confirm_password', '')

        if not user.check_password(current_password):
            messages.error(request, "Current temporary password is incorrect.")
            return render(request, 'accounts/change_password.html', {'district_account': dist_acct, 'hide_navbar': True})

        if not new_password or new_password != confirm_password:
            messages.error(request, "New password and confirmation do not match.")
            return render(request, 'accounts/change_password.html', {'district_account': dist_acct, 'hide_navbar': True})

        if new_password == current_password:
            messages.error(request, "Your new password must be different from the temporary password.")
            return render(request, 'accounts/change_password.html', {'district_account': dist_acct, 'hide_navbar': True})

        try:
            validate_password(new_password, user=user)
        except ValidationError as exc:
            for err in exc.messages:
                messages.error(request, err)
            return render(request, 'accounts/change_password.html', {'district_account': dist_acct, 'hide_navbar': True})

        now = timezone.now()
        user.set_password(new_password)
        user.save(update_fields=['password'])
        update_session_auth_hash(request, user)

        for acct in DistrictAccount.objects.filter(user=user, is_active=True, is_archived=False):
            acct.must_change_password = False
            acct.first_login_completed = True
            if not acct.first_login_at:
                acct.first_login_at = now
            acct.password_changed_at = now
            acct.encrypted_one_time_password = None
            acct.temp_password_status = DistrictTempPasswordStatus.CHANGED
            acct.provisioning_finalized = True
            acct.save(update_fields=[
                'must_change_password',
                'first_login_completed',
                'first_login_at',
                'password_changed_at',
                'encrypted_one_time_password',
                'temp_password_status',
                'provisioning_finalized',
                'updated_at',
            ])

        AuditLog.log(
            action='DISTRICT_FIRST_LOGIN_PASSWORD_CHANGED',
            resource_type='User',
            resource_id=user.id,
            details={'email': user.email, 'username': dist_acct.username if dist_acct else user.email},
            user=user,
            ip_address=request.META.get('REMOTE_ADDR'),
        )

        messages.success(request, "Your permanent password has been saved. Welcome to TYSA Score!")
        return redirect(get_user_landing_url(request))

    return render(request, 'accounts/change_password.html', {
        'district_account': dist_acct,
        'hide_navbar': True,
    })

@login_required
def role_select_view(request):
    """
    Workspace selector for users who hold multiple valid roles across championships.
    Allows user to explicitly select which role and championship to activate.
    """
    workspaces = get_user_workspaces(request.user)

    if request.method == 'POST':
        ws_idx = request.POST.get('workspace_index')
        try:
            ws_idx = int(ws_idx)
            selected_ws = workspaces[ws_idx]
            if selected_ws['championship']:
                request.session['active_championship_id'] = selected_ws['championship'].id
            messages.success(request, f"Activated workspace: {selected_ws['role_display']} ({selected_ws['championship_name']})")
            return redirect(selected_ws['url'])
        except (ValueError, IndexError, KeyError):
            messages.error(request, "Invalid workspace selection.")

    return render(request, 'accounts/role_select.html', {
        'workspaces': workspaces,
    })

@admin_required
def admin_dashboard(request):
    """
    Operational Admin Dashboard:
    Displays running active championships, live competition metrics,
    direct operational control links, and recent audit activity.
    Redundant static module cards removed as requested.
    """
    from registrations.models import RegistrationStatus
    championship = get_active_championship(request)
    running_championships = Championship.objects.all().order_by('-year', '-start_date')

    if championship:
        base_regs = ChampionshipRegistration.objects.filter(championship=championship)
        total_athletes = Athlete.objects.filter(registrations__championship=championship).distinct().count()
        total_registrations = base_regs.count()
        total_entries = EventEntry.objects.filter(registration__championship=championship).count()
        
        # Unique athlete counts across pipeline
        dist_approved_athletes = Athlete.objects.filter(
            registrations__championship=championship,
            registrations__status__in=[RegistrationStatus.DISTRICT_APPROVED, RegistrationStatus.VENUE_CLEARED]
        ).distinct().count()

        pending_athletes = Athlete.objects.filter(
            registrations__championship=championship,
            registrations__status=RegistrationStatus.SUBMITTED
        ).distinct().count()

        awaiting_venue_clearance = Athlete.objects.filter(
            registrations__championship=championship,
            registrations__status=RegistrationStatus.DISTRICT_APPROVED,
            registrations__venue_cleared=False
        ).distinct().count()

        venue_cleared = Athlete.objects.filter(
            registrations__championship=championship
        ).filter(
            Q(registrations__status=RegistrationStatus.VENUE_CLEARED) | Q(registrations__venue_cleared=True)
        ).distinct().count()

        corrections_count = base_regs.filter(status=RegistrationStatus.DRAFT).count()
        rejected_count = base_regs.filter(status=RegistrationStatus.DISTRICT_REJECTED).count()

        active_panels = JudgePanel.objects.filter(championship=championship, is_active=True).count()
        scored_performances = Performance.objects.filter(
            event_entry__registration__championship=championship,
            status__in=['PROVISIONAL_RELEASED', 'CD_FINALIZED']
        ).count()

        dist_approved_list = list(base_regs.filter(
            status=RegistrationStatus.DISTRICT_APPROVED
        ).select_related('athlete', 'approved_by').prefetch_related('event_entries__event_config', 'event_entries__age_category').order_by('-approved_at', '-id')[:12])

        pending_athletes_list = list(base_regs.filter(
            status=RegistrationStatus.SUBMITTED
        ).select_related('athlete').prefetch_related('event_entries__event_config', 'event_entries__age_category').order_by('-created_at', '-id')[:12])
    else:
        base_regs = ChampionshipRegistration.objects.all()
        total_athletes = Athlete.objects.distinct().count()
        total_registrations = base_regs.count()
        total_entries = EventEntry.objects.count()
        dist_approved_athletes = Athlete.objects.filter(registrations__status__in=[RegistrationStatus.DISTRICT_APPROVED, RegistrationStatus.VENUE_CLEARED]).distinct().count()
        pending_athletes = Athlete.objects.filter(registrations__status=RegistrationStatus.SUBMITTED).distinct().count()
        awaiting_venue_clearance = Athlete.objects.filter(registrations__status=RegistrationStatus.DISTRICT_APPROVED, registrations__venue_cleared=False).distinct().count()
        venue_cleared = Athlete.objects.filter(Q(registrations__status=RegistrationStatus.VENUE_CLEARED) | Q(registrations__venue_cleared=True)).distinct().count()
        corrections_count = base_regs.filter(status=RegistrationStatus.DRAFT).count()
        rejected_count = base_regs.filter(status=RegistrationStatus.DISTRICT_REJECTED).count()
        active_panels = JudgePanel.objects.filter(is_active=True).count()
        scored_performances = Performance.objects.filter(status__in=['PROVISIONAL_RELEASED', 'CD_FINALIZED']).count()

        dist_approved_list = list(base_regs.filter(
            status=RegistrationStatus.DISTRICT_APPROVED
        ).select_related('athlete', 'approved_by').prefetch_related('event_entries__event_config', 'event_entries__age_category').order_by('-approved_at', '-id')[:12])

        pending_athletes_list = list(base_regs.filter(
            status=RegistrationStatus.SUBMITTED
        ).select_related('athlete').prefetch_related('event_entries__event_config', 'event_entries__age_category').order_by('-created_at', '-id')[:12])

    approved_judges = UniversalJudge.objects.filter(approval_status=ApprovalStatus.APPROVED).count()
    pending_judges = UniversalJudge.objects.filter(approval_status=ApprovalStatus.PENDING).count()
    dist_accounts_qs = DistrictAccount.objects.filter(championship=championship, is_archived=False) if championship else DistrictAccount.objects.filter(is_archived=False)
    district_accounts_count = dist_accounts_qs.count()
    pending_district_creds = dist_accounts_qs.filter(
        temp_password_status=DistrictTempPasswordStatus.PENDING_DELIVERY
    ).exclude(encrypted_one_time_password__isnull=True).exclude(encrypted_one_time_password='').count()
    
    from audit.models import AuditLog
    recent_logs = AuditLog.objects.select_related('user').order_by('-timestamp')[:8]

    return render(request, 'accounts/dashboard.html', {
        'championship': championship,
        'running_championships': running_championships,
        'recent_logs': recent_logs,
        'dist_approved_list': dist_approved_list,
        'pending_athletes_list': pending_athletes_list,
        'stats': {
            'total_athletes': total_athletes,
            'total_registrations': total_registrations,
            'total_entries': total_entries,
            'dist_approved_athletes': dist_approved_athletes,
            'pending_athletes': pending_athletes,
            'awaiting_venue_clearance': awaiting_venue_clearance,
            'venue_cleared': venue_cleared,
            'corrections_count': corrections_count,
            'rejected_count': rejected_count,
            'approved_judges': approved_judges,
            'active_panels': active_panels,
            'scored_performances': scored_performances,
            'pending_approvals': pending_athletes,
            'pending_judges': pending_judges,
            'district_accounts_count': district_accounts_count,
            'pending_district_creds': pending_district_creds,
        }
    })

@admin_required
def users_and_permissions(request, forced_tab=None):
    """
    Users & Scoped Permissions Management:
    Strictly restricted to System Admin.
    Manages management/operational staff only:
    - System Admin (Global)
    - Competition Director (CD) (Championship scope)
    - District User (Championship + District scope)
    - Venue Desk (Championship scope)
    - Stage Manager / Announcer (Championship + Stage scope)
    - Jury (Championship scope read-only reviewer)

    Judges are NOT listed or assigned duties here:
    Judges undergo separate Universal Registration and Admin Approval,
    and their scoring duties are derived exclusively from confirmed CD Judge Panel Assignments.
    """
    championship = get_active_championship(request)

    MANAGEMENT_ROLE_KEYS = [
        RoleChoices.ADMIN,
        RoleChoices.CD,
        RoleChoices.DISTRICT_USER,
        RoleChoices.VENUE_DESK,
    ]
    roles = [
        (RoleChoices.ADMIN, 'System Admin (Global)'),
        (RoleChoices.CD, 'Competition Director (CD)'),
        (RoleChoices.DISTRICT_USER, 'District User (Universal across Championships)'),
        (RoleChoices.VENUE_DESK, 'Venue Desk (Scoped)'),
    ]

    # Only show management staff (or superusers). Do not list pure judges in management screen.
    users = User.objects.filter(
        Q(is_superuser=True) | Q(scoped_roles__role__in=MANAGEMENT_ROLE_KEYS)
    ).distinct().prefetch_related('scoped_roles__championship').order_by('id')

    if request.method == 'POST':
        action = request.POST.get('action')
        if action == 'add_user':
            staff_user_id = request.POST.get('staff_user_id', '').strip()
            email = request.POST.get('email', '').strip()
            full_name = request.POST.get('full_name', '').strip()
            role = request.POST.get('role')
            district = request.POST.get('district', '').strip()
            champ_scope_id = request.POST.get('championship_id')

            if role not in MANAGEMENT_ROLE_KEYS:
                messages.error(request, "Invalid role. Judge duties, Jury and Stage Managers cannot be assigned from Users & Permissions.")
                return redirect('users_and_permissions')

            target_champ = None
            if role in [RoleChoices.ADMIN, RoleChoices.DISTRICT_USER]:
                target_champ = None
            elif champ_scope_id:
                target_champ = Championship.objects.filter(id=champ_scope_id).first()
            else:
                target_champ = championship

            if staff_user_id:
                user = get_object_or_404(User, id=staff_user_id)
            else:
                if not email:
                    messages.error(request, "Email address is required for new staff member.")
                    return redirect('users_and_permissions')
                user, created = User.objects.get_or_create(
                    email=email,
                    defaults={'full_name': full_name, 'is_staff': True}
                )
                if created:
                    user.set_password('tysa2026')
                    user.save()
                elif full_name and not user.full_name:
                    user.full_name = full_name
                    user.save(update_fields=['full_name'])

            role_obj, _ = ScopedRole.objects.get_or_create(
                user=user,
                role=role,
                championship=target_champ,
                district=district
            )

            # Audit logging
            AuditLog.log(
                action='ROLE_ASSIGNED',
                resource_type='ScopedRole',
                resource_id=role_obj.id,
                details={
                    'email': user.email,
                    'role': role_obj.get_role_display(),
                    'championship': target_champ.name if target_champ else 'Global/Universal',
                    'district': district or 'All Districts'
                },
                user=request.user,
                ip_address=request.META.get('REMOTE_ADDR')
            )

            messages.success(request, f"Operational staff user {user.email} assigned role {role_obj.get_role_display()}.")
            return redirect('/accounts/users-and-permissions/?tab=assignments')

        elif action == 'revoke_role':
            role_id = request.POST.get('role_id')
            role_obj = get_object_or_404(ScopedRole, id=role_id)
            user_email = role_obj.user.email
            role_name = role_obj.get_role_display()
            
            AuditLog.log(
                action='ROLE_REVOKED',
                resource_type='ScopedRole',
                resource_id=role_obj.id,
                details={'email': user_email, 'role': role_name},
                user=request.user,
                ip_address=request.META.get('REMOTE_ADDR')
            )

            role_obj.delete()
            messages.info(request, f"Role {role_name} revoked from {user_email}.")
            return redirect('/accounts/users-and-permissions/?tab=assignments')

    tab = forced_tab or request.GET.get('tab', 'staff')
    if tab not in ['staff', 'assignments', 'district_accounts', 'history']:
        tab = 'staff'

    all_scoped_roles = ScopedRole.objects.select_related('user', 'championship').all().order_by('-id')
    audit_logs = AuditLog.objects.select_related('user').all().order_by('-timestamp')[:100]
    all_staff_users = User.objects.all().order_by('full_name', 'email')
    all_championships = Championship.objects.all().order_by('-year', '-start_date')

    da_filter_ctx = _build_district_accounts_context(request, championship)

    return render(request, 'accounts/users_and_permissions.html', {
        'users': users,
        'roles': roles,
        'tab': tab,
        'all_scoped_roles': all_scoped_roles,
        'audit_logs': audit_logs,
        'all_staff_users': all_staff_users,
        'championship': championship,
        'all_championships': all_championships,
        'districts': get_district_names_for_championship(championship),
        **da_filter_ctx,
    })


def _filtered_district_accounts(request, default_championship=None):
    """Shared filter builder for Generated District Accounts views & exports."""
    champ_param = request.GET.get('championship_id', '').strip()
    if not champ_param and default_championship:
        champ_param = str(default_championship.id)

    state_filter = request.GET.get('state', '').strip()
    district_filter = request.GET.get('district', '').strip()
    status_filter = request.GET.get('account_status', '').strip()
    first_login_filter = request.GET.get('first_login', '').strip()
    q = request.GET.get('q', '').strip()

    qs = DistrictAccount.objects.select_related(
        'championship', 'state', 'district', 'user',
        'last_password_reset_by', 'credentials_exported_by'
    ).all()

    selected_champ = None
    if champ_param and champ_param != 'all':
        if champ_param.isdigit():
            selected_champ = Championship.objects.filter(id=int(champ_param)).first()
            if selected_champ:
                qs = qs.filter(championship=selected_champ)
    else:
        champ_param = 'all'

    if state_filter:
        qs = qs.filter(state__name__iexact=state_filter)
    if district_filter:
        qs = qs.filter(district__name__iexact=district_filter)
    if status_filter == 'active':
        qs = qs.filter(is_active=True, is_archived=False)
    elif status_filter == 'inactive':
        qs = qs.filter(Q(is_active=False) | Q(is_archived=True))
    if first_login_filter == 'completed':
        qs = qs.filter(first_login_completed=True)
    elif first_login_filter == 'pending':
        qs = qs.filter(first_login_completed=False)
    if q:
        qs = qs.filter(
            Q(username__icontains=q)
            | Q(district__name__icontains=q)
            | Q(state__name__icontains=q)
            | Q(user__email__icontains=q)
            | Q(championship__code__icontains=q)
        )

    return qs.order_by('championship__name', 'state__name', 'district__name'), {
        'selected_champ': selected_champ,
        'da_champ_param': champ_param,
        'da_state_filter': state_filter,
        'da_district_filter': district_filter,
        'da_status_filter': status_filter,
        'da_first_login_filter': first_login_filter,
        'da_q': q,
    }


def _build_district_accounts_context(request, active_champ):
    qs, filters = _filtered_district_accounts(request, default_championship=active_champ)
    all_dist_total = DistrictAccount.objects.filter(is_archived=False).count()
    filtered_count = qs.count()
    pending_delivery_count = qs.filter(
        is_archived=False,
        temp_password_status=DistrictTempPasswordStatus.PENDING_DELIVERY,
    ).exclude(encrypted_one_time_password__isnull=True).exclude(encrypted_one_time_password='').count()
    active_count = qs.filter(is_active=True, is_archived=False).count()
    completed_login_count = qs.filter(first_login_completed=True).count()

    paginator = Paginator(qs, 25)
    page_num = request.GET.get('page', 1)
    try:
        da_page_obj = paginator.page(page_num)
    except (PageNotAnInteger, EmptyPage):
        da_page_obj = paginator.page(1)

    target_champ = filters['selected_champ'] or active_champ
    latest_prov_run = DistrictProvisioningRun.objects.filter(championship=target_champ).first() if target_champ else None

    available_states = list(
        DistrictAccount.objects.values_list('state__name', flat=True).distinct().order_by('state__name')
    )
    dist_options_qs = DistrictAccount.objects.all()
    if filters['selected_champ']:
        dist_options_qs = dist_options_qs.filter(championship=filters['selected_champ'])
    if filters['da_state_filter']:
        dist_options_qs = dist_options_qs.filter(state__name__iexact=filters['da_state_filter'])
    available_districts = list(
        dist_options_qs.values_list('district__name', flat=True).distinct().order_by('district__name')
    )

    return {
        'district_accounts_page': da_page_obj,
        'district_accounts_total': all_dist_total,
        'district_accounts_filtered_count': filtered_count,
        'da_pending_delivery_count': pending_delivery_count,
        'da_active_count': active_count,
        'da_completed_login_count': completed_login_count,
        'da_latest_prov_run': latest_prov_run,
        'da_available_states': available_states,
        'da_available_districts': available_districts,
        **filters,
    }


@admin_required
def generated_district_accounts(request):
    """Dedicated Administrator module view for Generated District Accounts & Credentials."""
    return users_and_permissions(request, forced_tab='district_accounts')


@admin_required
def district_accounts_action(request):
    """Handles administrative actions on Generated District Accounts."""
    if request.method != 'POST':
        return redirect(f"{reverse('users_and_permissions')}?tab=district_accounts")

    action = request.POST.get('action', '').strip()
    next_url = request.POST.get('next') or f"{reverse('users_and_permissions')}?tab=district_accounts"

    if action == 'reset_password':
        acct = get_object_or_404(DistrictAccount, id=request.POST.get('account_id'))
        reset_district_account_password(acct, request.user)
        if request.headers.get('x-requested-with') == 'XMLHttpRequest':
            return JsonResponse({
                'success': True,
                'account_id': acct.id,
                'username': acct.username,
                'message': f"Temporary password regenerated for {acct.district.name}. Use View Once or Export to deliver."
            })
        messages.success(
            request,
            f"Generated new one-time temporary password for {acct.username} ({acct.district.name}). "
            f"Use 'View Once' or 'Export Credentials' to deliver it once."
        )
        return redirect(next_url)

    elif action == 'toggle_active':
        acct = get_object_or_404(DistrictAccount, id=request.POST.get('account_id'))
        new_state = not acct.is_active
        set_district_account_active(acct, new_state, request.user)
        messages.success(
            request,
            f"District account {acct.username} ({acct.district.name}) is now {'Active' if new_state else 'Deactivated'}."
        )
        return redirect(next_url)

    elif action == 'provision_sync':
        champ_id = request.POST.get('championship_id')
        champ = get_object_or_404(Championship, id=champ_id) if champ_id else get_active_championship(request)
        if not champ:
            messages.error(request, "No championship selected for district provisioning.")
            return redirect(next_url)
        prov_run = provision_district_accounts_for_championship(
            champ,
            initiated_by=request.user,
            reconcile_state_change=True,
        )
        messages.success(
            request,
            f"Provisioning summary for {champ.name} ({champ.state}): "
            f"{prov_run.created_count} created, {prov_run.skipped_count} skipped, {prov_run.failed_count} failed."
        )
        return redirect(next_url)

    elif action == 'retry_failed':
        champ_id = request.POST.get('championship_id')
        champ = get_object_or_404(Championship, id=champ_id) if champ_id else get_active_championship(request)
        if not champ:
            messages.error(request, "No championship selected.")
            return redirect(next_url)
        last_run = DistrictProvisioningRun.objects.filter(championship=champ).first()
        retry_ids = [
            f['district_id']
            for f in (last_run.failed_districts if last_run and last_run.failed_districts else [])
            if f.get('district_id')
        ]
        prov_run = provision_district_accounts_for_championship(
            champ,
            initiated_by=request.user,
            district_ids=retry_ids if retry_ids else None,
            reconcile_state_change=False,
        )
        messages.info(
            request,
            f"Retry summary for {champ.name}: {prov_run.created_count} created, {prov_run.skipped_count} skipped, {prov_run.failed_count} failed."
        )
        return redirect(next_url)

    return redirect(next_url)


@never_cache
@admin_required
def district_account_reveal_once(request, account_id):
    """
    One-time credential reveal endpoint for a single DistrictAccount.
    Decrypts pending temporary password ONCE and immediately purges it from DB.
    """
    if request.method != 'POST':
        return JsonResponse({'error': 'POST required'}, status=405)

    acct = get_object_or_404(DistrictAccount.objects.select_related('district', 'state', 'championship', 'user'), id=account_id)
    revealed_map = consume_pending_credentials_for_accounts([acct.id], request.user)
    plain = revealed_map.get(acct.id)
    if not plain:
        resp = JsonResponse({
            'error': 'Temporary password has already been delivered or changed. Reset the password to generate a new one-time credential.'
        }, status=410)
        resp['Cache-Control'] = 'no-store, no-cache, must-revalidate, private'
        return resp

    AuditLog.log(
        action='DISTRICT_CREDENTIAL_REVEALED_ONCE',
        resource_type='DistrictAccount',
        resource_id=acct.id,
        details={'username': acct.username, 'district': acct.district.name, 'championship': acct.championship.code},
        user=request.user,
        ip_address=request.META.get('REMOTE_ADDR'),
    )

    resp = JsonResponse({
        'success': True,
        'account_id': acct.id,
        'username': acct.username,
        'email': acct.user.email,
        'district': acct.district.name,
        'state': acct.state.name,
        'championship': acct.championship.code,
        'temp_password': plain,
    })
    resp['Cache-Control'] = 'no-store, no-cache, must-revalidate, private'
    resp['Pragma'] = 'no-cache'
    return resp


@never_cache
@admin_required
def district_accounts_export_excel(request):
    """
    One-time Excel export for Generated District Accounts.
    Includes newly generated/reset temporary passwords ONLY for accounts currently pending
    one-time delivery, then permanently purges those temporary secrets immediately.
    """
    import openpyxl
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
    from openpyxl.utils import get_column_letter

    active_champ = get_active_championship(request)
    qs, filters = _filtered_district_accounts(request, default_championship=active_champ)
    accounts = list(qs)
    revealed_map = consume_pending_credentials_for_accounts([a.id for a in accounts], request.user)

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "District Credentials"

    champ_label = filters['selected_champ'].code if filters['selected_champ'] else "ALL"
    ws.merge_cells('A1:K1')
    title_cell = ws['A1']
    title_cell.value = f"TYSA SCORE — GENERATED DISTRICT CREDENTIALS ({champ_label})"
    title_cell.font = Font(name='Arial', size=13, bold=True, color='FFFFFF')
    title_cell.fill = PatternFill(start_color='00838F', end_color='00838F', fill_type='solid')
    title_cell.alignment = Alignment(horizontal='center', vertical='center')
    ws.row_dimensions[1].height = 28

    headers = [
        'S.No', 'Championship', 'State / UT', 'District', 'Username',
        'Login Email', 'One-Time Temporary Password', 'Temp Password Status',
        'Account Status', 'First Login Status', 'Last Login'
    ]
    ws.append(headers)
    ws.row_dimensions[2].height = 22

    header_font = Font(name='Arial', size=10, bold=True, color='FFFFFF')
    header_fill = PatternFill(start_color='1A365D', end_color='1A365D', fill_type='solid')
    thin_border = Border(
        left=Side(style='thin', color='CBD5E1'), right=Side(style='thin', color='CBD5E1'),
        top=Side(style='thin', color='CBD5E1'), bottom=Side(style='thin', color='CBD5E1')
    )
    for col_idx in range(1, len(headers) + 1):
        c = ws.cell(row=2, column=col_idx)
        c.font = header_font
        c.fill = header_fill
        c.alignment = Alignment(horizontal='center', vertical='center')

    delivered_now = 0
    for idx, acct in enumerate(accounts, start=1):
        one_time_pwd = revealed_map.get(acct.id)
        if one_time_pwd:
            delivered_now += 1
            pwd_cell_val = one_time_pwd
            pwd_status_label = "Delivered in this Export (Now Cleared)"
        else:
            pwd_cell_val = "[HIDDEN — Already Delivered / Reset Required]"
            pwd_status_label = acct.get_temp_password_status_display()

        acct_status = "Archived" if acct.is_archived else ("Active" if acct.is_active else "Deactivated")
        first_login_str = "Completed" if acct.first_login_completed else "Pending First Login"
        last_login_str = acct.user.last_login.strftime('%Y-%m-%d %H:%M') if acct.user.last_login else "Never"

        ws.append([
            idx,
            f"{acct.championship.code} ({acct.championship.year})",
            acct.state.name,
            acct.district.name,
            acct.username,
            acct.user.email,
            pwd_cell_val,
            pwd_status_label,
            acct_status,
            first_login_str,
            last_login_str,
        ])
        row_num = idx + 2
        for col_idx in range(1, len(headers) + 1):
            cell = ws.cell(row=row_num, column=col_idx)
            cell.border = thin_border
            cell.font = Font(name='Arial', size=9)

    for col_idx in range(1, len(headers) + 1):
        ws.column_dimensions[get_column_letter(col_idx)].width = 24 if col_idx in (5, 6, 7, 8) else 18

    AuditLog.log(
        action='DISTRICT_CREDENTIALS_EXPORTED_EXCEL',
        resource_type='Championship',
        resource_id=filters['selected_champ'].id if filters['selected_champ'] else 0,
        details={'total_rows': len(accounts), 'one_time_passwords_delivered': delivered_now},
        user=request.user,
        ip_address=request.META.get('REMOTE_ADDR'),
    )

    response = HttpResponse(content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    response['Content-Disposition'] = f'attachment; filename="TYSA_District_Credentials_{champ_label}.xlsx"'
    response['Cache-Control'] = 'no-store, no-cache, must-revalidate, private'
    response['Pragma'] = 'no-cache'
    wb.save(response)
    return response


@never_cache
@admin_required
def district_accounts_print(request):
    """
    One-time printable district-wise credential slips (HTML print view or downloadable PDF).
    Purges pending encrypted temporary passwords immediately after generating the single delivery.
    """
    active_champ = get_active_championship(request)
    qs, filters = _filtered_district_accounts(request, default_championship=active_champ)
    accounts = list(qs)
    revealed_map = consume_pending_credentials_for_accounts([a.id for a in accounts], request.user)

    slips = []
    delivered_now = 0
    for acct in accounts:
        pwd = revealed_map.get(acct.id)
        if pwd:
            delivered_now += 1
        slips.append({
            'account': acct,
            'one_time_password': pwd,
            'was_exposed_now': bool(pwd),
        })

    AuditLog.log(
        action='DISTRICT_CREDENTIALS_PRINTED',
        resource_type='Championship',
        resource_id=filters['selected_champ'].id if filters['selected_champ'] else 0,
        details={'total_slips': len(slips), 'one_time_passwords_delivered': delivered_now},
        user=request.user,
        ip_address=request.META.get('REMOTE_ADDR'),
    )

    if request.GET.get('format', '').lower() == 'pdf':
        import io
        from reportlab.lib.pagesizes import A4
        from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle
        from reportlab.lib.styles import getSampleStyleSheet
        from reportlab.lib import colors

        buffer = io.BytesIO()
        doc = SimpleDocTemplate(buffer, pagesize=A4, leftMargin=28, rightMargin=28, topMargin=28, bottomMargin=28)
        styles = getSampleStyleSheet()
        elements = []
        champ_title = filters['selected_champ'].name if filters['selected_champ'] else "All Championships"
        elements.append(Paragraph(f"<b>TYSA Score — District User Credentials ({champ_title})</b>", styles['Title']))
        elements.append(Paragraph(
            "Confidential One-Time Credential Handover Sheet. District officers must change their temporary password on first login.",
            styles['Normal']
        ))
        elements.append(Spacer(1, 12))

        table_data = [['#', 'State', 'District', 'Username', 'Temporary Password', 'Status']]
        for idx, s in enumerate(slips, start=1):
            a = s['account']
            pwd_text = s['one_time_password'] or "[HIDDEN — Already Delivered]"
            st_text = "Archived" if a.is_archived else ("Active" if a.is_active else "Inactive")
            table_data.append([str(idx), a.state.name, a.district.name, a.username, pwd_text, st_text])

        t = Table(table_data, colWidths=[24, 90, 105, 130, 130, 55], repeatRows=1)
        t.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#1A365D')),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.whitesmoke),
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
            ('FONTSIZE', (0, 0), (-1, -1), 8),
            ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#CBD5E1')),
            ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.HexColor('#F8FAFC')]),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('TOPPADDING', (0, 0), (-1, -1), 5),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 5),
        ]))
        elements.append(t)
        doc.build(elements)
        buffer.seek(0)

        resp = HttpResponse(buffer.getvalue(), content_type='application/pdf')
        champ_code = filters['selected_champ'].code if filters['selected_champ'] else "ALL"
        resp['Content-Disposition'] = f'attachment; filename="TYSA_District_Credentials_{champ_code}.pdf"'
        resp['Cache-Control'] = 'no-store, no-cache, must-revalidate, private'
        return resp

    resp = render(request, 'accounts/district_credentials_print.html', {
        'slips': slips,
        'selected_champ': filters['selected_champ'],
        'delivered_now': delivered_now,
        'championship': filters['selected_champ'] or active_champ,
        'hide_navbar': True,
    })
    resp['Cache-Control'] = 'no-store, no-cache, must-revalidate, private'
    resp['Pragma'] = 'no-cache'
    return resp

@role_required(RoleChoices.ADMIN, RoleChoices.CD)
def registers_view(request):
    """
    Volunteers, Coaches & Guests Registry:
    Admin-maintained records only. A registry record does not create
    an account or system permissions. No coach-to-athlete access.
    """
    championship = get_active_championship(request)
    tab = request.GET.get('tab', 'coaches')

    if request.method == 'POST':
        entity_type = request.POST.get('entity_type')
        name = request.POST.get('name')
        mobile = request.POST.get('mobile')
        district = request.POST.get('district')

        if entity_type == 'coach':
            academy = request.POST.get('academy_org', '')
            qualification = request.POST.get('qualification', '')
            Coach.objects.create(
                championship=championship,
                name=name,
                mobile=mobile,
                district=district,
                academy_org=academy,
                qualification=qualification
            )
            messages.success(request, f"Coach {name} added to official registry.")
            return redirect('/registers/?tab=coaches')
        elif entity_type == 'volunteer':
            role_assigned = request.POST.get('role_assigned', 'Logistics')
            Volunteer.objects.create(
                championship=championship,
                name=name,
                mobile=mobile,
                district=district,
                role_assigned=role_assigned
            )
            messages.success(request, f"Volunteer {name} added to official registry.")
            return redirect('/registers/?tab=volunteers')
        elif entity_type == 'guest':
            designation = request.POST.get('designation', 'Guest')
            org = request.POST.get('organization', '')
            Guest.objects.create(
                championship=championship,
                name=name,
                designation=designation,
                organization=org
            )
            messages.success(request, f"Guest {name} added to official registry.")
            return redirect('/registers/?tab=guests')

    coaches = Coach.objects.filter(championship=championship) if championship else Coach.objects.none()
    volunteers = Volunteer.objects.filter(championship=championship) if championship else Volunteer.objects.none()
    guests = Guest.objects.filter(championship=championship) if championship else Guest.objects.none()

    return render(request, 'accounts/registers.html', {
        'championship': championship,
        'tab': tab,
        'coaches': coaches,
        'volunteers': volunteers,
        'guests': guests,
    })

@role_required(RoleChoices.ADMIN, RoleChoices.CD)
def attendance_and_duties(request):
    """
    Dedicated Attendance & Duty Management Module:
    Manages operational duties, ceremony staffing, stage coordinators, volunteers, and officials.
    Provides attendance marking, duty completion tracking, service certificate eligibility,
    filters, search, pagination, and Excel export.
    """
    from .models import DutyAssignment, PersonType, DutyStatus
    from django.core.paginator import Paginator, EmptyPage, PageNotAnInteger

    championship = get_active_championship(request)
    if not championship:
        messages.error(request, "No active championship selected.")
        return redirect('admin_dashboard')

    if request.method == 'POST':
        action = request.POST.get('action')
        if action == 'create_assignment':
            person_name = request.POST.get('person_name', '').strip()
            person_type = request.POST.get('person_type', PersonType.VOLUNTEER)
            contact = request.POST.get('contact_number', '').strip() or request.POST.get('mobile', '').strip()
            duty_title = request.POST.get('duty_title', '').strip()
            stage = request.POST.get('stage_assigned', '').strip() or request.POST.get('assigned_stage', '').strip()
            ceremony = request.POST.get('ceremony_assigned', '').strip() or request.POST.get('assigned_ceremony', '').strip()
            supervisor = request.POST.get('supervisor_name', '').strip() or request.POST.get('supervisor', '').strip()
            duty_date = request.POST.get('duty_date')
            start_time = request.POST.get('start_time') or None
            end_time = request.POST.get('end_time') or None

            DutyAssignment.objects.create(
                championship=championship,
                person_name=person_name,
                person_type=person_type,
                mobile=contact,
                duty_title=duty_title,
                assigned_stage=stage,
                assigned_ceremony=ceremony,
                supervisor=supervisor,
                duty_date=duty_date or datetime.date.today(),
                start_time=start_time,
                end_time=end_time
            )
            messages.success(request, f"Duty assignment created for {person_name} ({duty_title}).")
            return redirect('attendance_and_duties')

        elif action == 'update_status':
            duty_id = request.POST.get('duty_id')
            duty = get_object_or_404(DutyAssignment, id=duty_id, championship=championship)
            att_status = request.POST.get('status') or request.POST.get('attendance_status')
            cert_ok = request.POST.get('is_certificate_eligible') == '1' or request.POST.get('service_certificate_eligible') == '1'

            if att_status in DutyStatus.values:
                duty.status = att_status
            duty.service_certificate_eligible = cert_ok
            duty.save()

            messages.success(request, f"Updated attendance and duty status for {duty.person_name}.")
            return redirect(request.get_full_path())

    q = request.GET.get('q', '').strip()
    type_filter = request.GET.get('person_type', '').strip()
    status_filter = request.GET.get('status', '').strip()
    cert_filter = request.GET.get('cert_eligible', '').strip()

    duties_qs = DutyAssignment.objects.filter(championship=championship).order_by('-duty_date', 'person_type', 'person_name')

    if q:
        duties_qs = duties_qs.filter(
            Q(person_name__icontains=q) |
            Q(mobile__icontains=q) |
            Q(duty_title__icontains=q) |
            Q(supervisor__icontains=q) |
            Q(assigned_stage__icontains=q) |
            Q(assigned_ceremony__icontains=q)
        )

    if type_filter:
        duties_qs = duties_qs.filter(person_type=type_filter)

    if status_filter:
        duties_qs = duties_qs.filter(status=status_filter)

    if cert_filter == 'yes':
        duties_qs = duties_qs.filter(service_certificate_eligible=True)
    elif cert_filter == 'no':
        duties_qs = duties_qs.filter(service_certificate_eligible=False)

    total_count = duties_qs.count()
    present_count = DutyAssignment.objects.filter(championship=championship, status__in=[DutyStatus.PRESENT, DutyStatus.COMPLETED]).count()
    completed_count = DutyAssignment.objects.filter(championship=championship, status=DutyStatus.COMPLETED).count()
    eligible_count = DutyAssignment.objects.filter(championship=championship, service_certificate_eligible=True).count()

    # Excel export
    if request.GET.get('export') == 'excel':
        import openpyxl
        from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
        from django.http import HttpResponse

        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Attendance & Duties"

        ws.merge_cells('A1:J1')
        title_cell = ws['A1']
        title_cell.value = f"TELANGANA YOGASANA SPORTS ASSOCIATION — {championship.name.upper()} ATTENDANCE REGISTER"
        title_cell.font = Font(name='Arial', size=13, bold=True, color='FFFFFF')
        title_cell.fill = PatternFill(start_color='00838F', end_color='00838F', fill_type='solid')
        title_cell.alignment = Alignment(horizontal='center', vertical='center')
        ws.row_dimensions[1].height = 28

        headers = ['S.No', 'Person Name', 'Role Type', 'Contact', 'Duty Title', 'Stage / Ceremony', 'Supervisor', 'Attendance Status', 'Certificate Eligible']
        ws.append(headers)
        ws.row_dimensions[2].height = 22

        header_font = Font(name='Arial', size=10, bold=True, color='FFFFFF')
        header_fill = PatternFill(start_color='1A365D', end_color='1A365D', fill_type='solid')
        for col_idx in range(1, len(headers) + 1):
            c = ws.cell(row=2, column=col_idx)
            c.font = header_font
            c.fill = header_fill
            c.alignment = Alignment(horizontal='center', vertical='center')

        for idx, d in enumerate(duties_qs, start=1):
            row_data = [
                idx,
                d.person_name,
                d.get_person_type_display(),
                d.mobile or "—",
                d.duty_title,
                f"{d.assigned_stage or ''} {d.assigned_ceremony or ''}".strip() or "General",
                d.supervisor or "—",
                d.get_status_display(),
                "Eligible" if d.service_certificate_eligible else "Not Eligible"
            ]
            ws.append(row_data)

        from openpyxl.utils import get_column_letter
        for col_idx in range(1, len(headers) + 1):
            ws.column_dimensions[get_column_letter(col_idx)].width = 18

        response = HttpResponse(content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
        response['Content-Disposition'] = f'attachment; filename="Attendance_and_Duties_{championship.code}.xlsx"'
        wb.save(response)
        return response

    paginator = Paginator(duties_qs, 20)
    page_num = request.GET.get('page', 1)
    try:
        duties = paginator.page(page_num)
    except (EmptyPage, PageNotAnInteger):
        duties = paginator.page(1)

    return render(request, 'accounts/attendance_duties.html', {
        'championship': championship,
        'duties': duties,
        'total_count': total_count,
        'present_count': present_count,
        'completed_count': completed_count,
        'eligible_count': eligible_count,
        'q': q,
        'type_filter': type_filter,
        'status_filter': status_filter,
        'cert_filter': cert_filter,
        'person_types': PersonType.choices,
        'duty_statuses': DutyStatus.choices,
    })

@login_required
def no_role_assigned(request):
    """Clear fallback landing screen for users with no active role in the selected championship."""
    landing = get_user_landing_url(request)
    if landing and landing != 'no_role_assigned':
        return redirect(landing)
    return render(request, 'accounts/no_role.html')
