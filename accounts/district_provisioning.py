import secrets
from django.db import transaction
from django.utils import timezone
from django.utils.text import slugify
from django.contrib.sessions.models import Session

from accounts.models import (
    User,
    ScopedRole,
    RoleChoices,
    DistrictAccount,
    DistrictTempPasswordStatus,
    DistrictProvisioningRun,
)
from audit.models import AuditLog
from championships.india_geo import get_state_and_districts
from championships.models import DistrictQuota
from judges.crypto import encrypt_temp_password, decrypt_temp_password


_UPPER_POOL = "ABCDEFGHJKLMNPQRSTUVWXYZ"
_LOWER_POOL = "abcdefghijkmnpqrstuvwxyz"
_DIGITS_POOL = "23456789"
_SPECIAL_POOL = "!@#$%&*+?"
_ALL_POOL = _UPPER_POOL + _LOWER_POOL + _DIGITS_POOL + _SPECIAL_POOL


def generate_district_temp_password(length: int = 12) -> str:
    """
    Generates a cryptographically random, unique temporary password per district user.
    Guarantees uppercase, lowercase, digits, and special characters without a fixed prefix.
    """
    length = max(10, length)
    chars = [
        secrets.choice(_UPPER_POOL),
        secrets.choice(_UPPER_POOL),
        secrets.choice(_LOWER_POOL),
        secrets.choice(_LOWER_POOL),
        secrets.choice(_DIGITS_POOL),
        secrets.choice(_DIGITS_POOL),
        secrets.choice(_SPECIAL_POOL),
        secrets.choice(_SPECIAL_POOL),
    ]
    chars.extend(secrets.choice(_ALL_POOL) for _ in range(length - len(chars)))
    secrets.SystemRandom().shuffle(chars)
    return "".join(chars)


def build_district_username(championship, district_name: str) -> str:
    """
    Generates globally unique predictable username in format:
    tysa.<championship-code>.<district-slug>
    """
    raw_code = (championship.code or f"champ-{championship.id}").strip().replace(".", "-").replace("_", "-")
    champ_slug = slugify(raw_code) or f"c{championship.id}"
    dist_slug = slugify((district_name or "district").replace(".", " ")) or "district"

    base = f"tysa.{champ_slug}.{dist_slug}"
    candidate = base
    counter = 2
    while (
        DistrictAccount.objects.filter(username__iexact=candidate).exists()
        or User.objects.filter(email__iexact=f"{candidate}@tysa.org").exists()
    ):
        candidate = f"{base}-{counter}"
        counter += 1
    return candidate


def revoke_user_sessions(user) -> None:
    """Terminates active Django sessions for the specified user."""
    if not user or not user.id:
        return
    try:
        user_id_str = str(user.id)
        for sess in Session.objects.filter(expire_date__gte=timezone.now()):
            if sess.get_decoded().get("_auth_user_id") == user_id_str:
                sess.delete()
    except Exception:
        pass


def _create_single_district_account(championship, state_obj, dist_obj, initiated_by=None) -> DistrictAccount:
    """
    Creates User, ScopedRole, DistrictAccount, and DistrictQuota for one district.
    Must be invoked inside an atomic transaction block.
    """
    username = build_district_username(championship, dist_obj.name)
    email = f"{username}@tysa.org"
    raw_password = generate_district_temp_password()

    user = User(
        email=email,
        full_name=f"{dist_obj.name} District Officer ({championship.code})",
        is_staff=True,
        is_active=True,
    )
    user.set_password(raw_password)
    user.save()

    scoped_role, _ = ScopedRole.objects.get_or_create(
        user=user,
        role=RoleChoices.DISTRICT_USER,
        championship=championship,
        district=dist_obj.name,
    )

    acct = DistrictAccount.objects.create(
        championship=championship,
        state=state_obj,
        district=dist_obj,
        user=user,
        scoped_role=scoped_role,
        username=username,
        must_change_password=True,
        first_login_completed=False,
        encrypted_one_time_password=encrypt_temp_password(raw_password),
        temp_password_status=DistrictTempPasswordStatus.PENDING_DELIVERY,
        is_active=True,
        is_archived=False,
    )

    DistrictQuota.objects.get_or_create(
        championship=championship,
        district_name=dist_obj.name,
        defaults={"quota_limit": 15, "quota_used": 0},
    )

    AuditLog.log(
        action="DISTRICT_ACCOUNT_PROVISIONED",
        resource_type="DistrictAccount",
        resource_id=acct.id,
        details={
            "championship": championship.code,
            "state": state_obj.name,
            "district": dist_obj.name,
            "username": username,
        },
        user=initiated_by,
    )
    return acct


def reconcile_state_change_accounts(championship, new_state_obj, initiated_by=None) -> dict:
    """
    Safely reconciles DistrictAccount records when a championship's state changes.
    Never silently deletes existing User or DistrictAccount rows or registration records.
    """
    from registrations.models import ChampionshipRegistration

    other_state_accounts = DistrictAccount.objects.filter(
        championship=championship
    ).exclude(state=new_state_obj).select_related("user", "district", "state")

    if not other_state_accounts.exists():
        return {"archived_count": 0, "finalized_blocked": False, "note": ""}

    has_finalized = (
        DistrictAccount.objects.filter(championship=championship, provisioning_finalized=True).exists()
        or DistrictAccount.objects.filter(championship=championship, first_login_completed=True).exists()
        or ChampionshipRegistration.objects.filter(championship=championship).exists()
    )

    if has_finalized:
        return {
            "archived_count": 0,
            "finalized_blocked": True,
            "note": (
                "Existing district provisioning already has finalized credentials, user logins, or registrations. "
                "Previous district accounts were preserved without deletion alongside new state districts."
            ),
        }

    archived_count = 0
    with transaction.atomic():
        for acct in other_state_accounts.filter(is_archived=False):
            acct.is_archived = True
            acct.is_active = False
            acct.encrypted_one_time_password = None
            acct.temp_password_status = DistrictTempPasswordStatus.UNAVAILABLE
            acct.save(
                update_fields=[
                    "is_archived",
                    "is_active",
                    "encrypted_one_time_password",
                    "temp_password_status",
                    "updated_at",
                ]
            )
            if acct.user.is_active:
                acct.user.is_active = False
                acct.user.save(update_fields=["is_active"])
            revoke_user_sessions(acct.user)
            archived_count += 1

            AuditLog.log(
                action="DISTRICT_ACCOUNT_RECONCILED_ARCHIVED",
                resource_type="DistrictAccount",
                resource_id=acct.id,
                details={
                    "championship": championship.code,
                    "old_state": acct.state.name,
                    "new_state": new_state_obj.name,
                    "district": acct.district.name,
                    "username": acct.username,
                },
                user=initiated_by,
            )

        # Remove only completely unused quotas (quota_used=0) from previous state so UI stays clean
        new_district_names = set(
            new_state_obj.districts.filter(is_active=True).values_list("name", flat=True)
        )
        DistrictQuota.objects.filter(
            championship=championship, quota_used=0
        ).exclude(district_name__in=new_district_names).delete()

    return {
        "archived_count": archived_count,
        "finalized_blocked": False,
        "note": f"Safely archived {archived_count} unfinalized district account(s) from previous state without deletion.",
    }


def provision_district_accounts_for_championship(
    championship,
    initiated_by=None,
    district_ids=None,
    reconcile_state_change=True,
    per_district_creator=None,
) -> DistrictProvisioningRun:
    """
    Idempotently provisions one District User account per active district of
    the championship's selected Indian State / UT from the centralized India Geography Master.
    Uses atomic transactions per district so partial failures never create incomplete accounts.
    """
    state_obj, district_objs = get_state_and_districts(championship.state)
    if not state_obj:
        run = DistrictProvisioningRun.objects.create(
            championship=championship,
            state=None,
            initiated_by=initiated_by,
            total_districts=0,
            created_count=0,
            skipped_count=0,
            failed_count=1,
            failed_districts=[{"district_id": None, "district_name": championship.state or "", "error": "Invalid or unmapped state."}],
            notes=f"Could not locate state '{championship.state}' in India Geography Master.",
        )
        return run

    if championship.state_ref_id != state_obj.id or championship.state != state_obj.name:
        championship.state_ref = state_obj
        championship.state = state_obj.name
        championship.save(update_fields=["state_ref", "state"])

    reconciled_count = 0
    reconcile_note = ""
    if reconcile_state_change:
        rec = reconcile_state_change_accounts(championship, state_obj, initiated_by=initiated_by)
        reconciled_count = rec["archived_count"]
        reconcile_note = rec["note"]

    target_districts = district_objs
    if district_ids is not None:
        id_set = {int(d) for d in district_ids}
        target_districts = [d for d in district_objs if d.id in id_set]

    created_count = 0
    skipped_count = 0
    failed_districts = []
    creator_fn = per_district_creator or _create_single_district_account

    for dist_obj in target_districts:
        try:
            with transaction.atomic():
                existing = (
                    DistrictAccount.objects.select_for_update()
                    .filter(championship=championship, district=dist_obj)
                    .select_related("user")
                    .first()
                )
                if existing:
                    if existing.is_archived:
                        existing.is_archived = False
                        existing.is_active = True
                        existing.user.is_active = True
                        update_user_fields = ["is_active"]
                        update_acct_fields = ["is_archived", "is_active", "updated_at"]
                        if not existing.first_login_completed:
                            raw_pwd = generate_district_temp_password()
                            existing.user.set_password(raw_pwd)
                            existing.must_change_password = True
                            existing.encrypted_one_time_password = encrypt_temp_password(raw_pwd)
                            existing.temp_password_status = DistrictTempPasswordStatus.PENDING_DELIVERY
                            update_user_fields.append("password")
                            update_acct_fields.extend([
                                "must_change_password",
                                "encrypted_one_time_password",
                                "temp_password_status",
                            ])
                        existing.user.save(update_fields=update_user_fields)
                        existing.save(update_fields=update_acct_fields)
                        DistrictQuota.objects.get_or_create(
                            championship=championship,
                            district_name=dist_obj.name,
                            defaults={"quota_limit": 15, "quota_used": 0},
                        )
                        created_count += 1
                    else:
                        DistrictQuota.objects.get_or_create(
                            championship=championship,
                            district_name=dist_obj.name,
                            defaults={"quota_limit": 15, "quota_used": 0},
                        )
                        skipped_count += 1
                else:
                    creator_fn(championship, state_obj, dist_obj, initiated_by)
                    created_count += 1
        except Exception as exc:
            failed_districts.append(
                {
                    "district_id": dist_obj.id,
                    "district_name": dist_obj.name,
                    "error": str(exc),
                }
            )

    run = DistrictProvisioningRun.objects.create(
        championship=championship,
        state=state_obj,
        initiated_by=initiated_by,
        total_districts=len(target_districts),
        created_count=created_count,
        skipped_count=skipped_count,
        failed_count=len(failed_districts),
        reconciled_count=reconciled_count,
        failed_districts=failed_districts,
        notes=reconcile_note,
    )

    AuditLog.log(
        action="DISTRICT_PROVISIONING_SUMMARY",
        resource_type="Championship",
        resource_id=championship.id,
        details={
            "championship": championship.code,
            "state": state_obj.name,
            "total_districts": run.total_districts,
            "created": created_count,
            "skipped": skipped_count,
            "failed": len(failed_districts),
            "reconciled": reconciled_count,
        },
        user=initiated_by,
    )
    return run


def consume_pending_credentials_for_accounts(account_ids, admin_user) -> dict:
    """
    One-time secure credential delivery/export helper.
    Decrypts pending encrypted_one_time_password ONLY once and immediately purges
    the encrypted secret from the database so existing passwords cannot be exposed again later.
    Returns {account_id: plaintext_password_or_None}.
    """
    revealed_map = {}
    now = timezone.now()
    with transaction.atomic():
        accounts = DistrictAccount.objects.select_for_update().filter(id__in=list(account_ids))
        for acct in accounts:
            if (
                acct.encrypted_one_time_password
                and acct.temp_password_status == DistrictTempPasswordStatus.PENDING_DELIVERY
            ):
                plain = decrypt_temp_password(acct.encrypted_one_time_password)
                revealed_map[acct.id] = plain or None
                acct.encrypted_one_time_password = None
                acct.temp_password_status = DistrictTempPasswordStatus.DELIVERED
                acct.credentials_exported_at = now
                acct.credentials_exported_by = admin_user
                acct.provisioning_finalized = True
                acct.save(
                    update_fields=[
                        "encrypted_one_time_password",
                        "temp_password_status",
                        "credentials_exported_at",
                        "credentials_exported_by",
                        "provisioning_finalized",
                        "updated_at",
                    ]
                )
            else:
                revealed_map[acct.id] = None
    return revealed_map


def reset_district_account_password(acct: DistrictAccount, admin_user) -> DistrictAccount:
    """
    Generates a fresh unique temporary password for a DistrictAccount, hashes it via Django User,
    revokes existing sessions, enforces first-login password change, and stages one-time delivery.
    """
    new_pwd = generate_district_temp_password()
    now = timezone.now()
    with transaction.atomic():
        locked = DistrictAccount.objects.select_for_update().select_related("user", "district", "championship").get(id=acct.id)
        locked.user.set_password(new_pwd)
        locked.user.save(update_fields=["password"])

        locked.must_change_password = True
        locked.encrypted_one_time_password = encrypt_temp_password(new_pwd)
        locked.temp_password_status = DistrictTempPasswordStatus.PENDING_DELIVERY
        locked.last_password_reset_at = now
        locked.last_password_reset_by = admin_user
        locked.save(
            update_fields=[
                "must_change_password",
                "encrypted_one_time_password",
                "temp_password_status",
                "last_password_reset_at",
                "last_password_reset_by",
                "updated_at",
            ]
        )
    revoke_user_sessions(locked.user)

    AuditLog.log(
        action="DISTRICT_PASSWORD_RESET",
        resource_type="DistrictAccount",
        resource_id=locked.id,
        details={
            "username": locked.username,
            "district": locked.district.name,
            "championship": locked.championship.code,
            "reset_by": admin_user.email if admin_user else "System",
        },
        user=admin_user,
    )
    return locked


def set_district_account_active(acct: DistrictAccount, active: bool, admin_user) -> DistrictAccount:
    """Activates or deactivates a District User account cleanly with audit logging."""
    with transaction.atomic():
        locked = DistrictAccount.objects.select_for_update().select_related("user", "district", "championship").get(id=acct.id)
        locked.is_active = active
        if active and locked.is_archived:
            locked.is_archived = False
        locked.user.is_active = active
        locked.user.save(update_fields=["is_active"])
        locked.save(update_fields=["is_active", "is_archived", "updated_at"])

    if not active:
        revoke_user_sessions(locked.user)

    AuditLog.log(
        action="DISTRICT_ACCOUNT_ACTIVATED" if active else "DISTRICT_ACCOUNT_DEACTIVATED",
        resource_type="DistrictAccount",
        resource_id=locked.id,
        details={
            "username": locked.username,
            "district": locked.district.name,
            "championship": locked.championship.code,
            "is_active": active,
        },
        user=admin_user,
    )
    return locked
