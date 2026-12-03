from django.db import models
from django.conf import settings
from django.contrib.auth.models import AbstractUser, BaseUserManager
from django.utils.translation import gettext_lazy as _

class UserManager(BaseUserManager):
    def create_user(self, email, password=None, **extra_fields):
        if not email:
            raise ValueError(_('The Email must be set'))
        email = self.normalize_email(email)
        user = self.model(email=email, **extra_fields)
        if password:
            user.set_password(password)
        else:
            user.set_unusable_password()
        user.save(using=self._db)
        return user

    def create_superuser(self, email, password=None, **extra_fields):
        extra_fields.setdefault('is_staff', True)
        extra_fields.setdefault('is_superuser', True)
        extra_fields.setdefault('is_active', True)
        return self.create_user(email, password, **extra_fields)

    async def acreate_user(self, email, password=None, **extra_fields):
        from asgiref.sync import sync_to_async
        return await sync_to_async(self.create_user)(email, password=password, **extra_fields)

    async def acreate_superuser(self, email, password=None, **extra_fields):
        from asgiref.sync import sync_to_async
        return await sync_to_async(self.create_superuser)(email, password=password, **extra_fields)

class User(AbstractUser):
    username = None
    email = models.EmailField(_('email address'), unique=True)
    full_name = models.CharField(max_length=150, blank=True)
    mobile = models.CharField(max_length=20, blank=True)
    
    USERNAME_FIELD = 'email'
    REQUIRED_FIELDS = ['full_name']

    objects = UserManager()

    def __str__(self):
        return f"{self.full_name or self.email} ({self.email})"

class RoleChoices(models.TextChoices):
    ADMIN = 'ADMIN', 'System Admin'
    CD = 'CD', 'Competition Director'
    DISTRICT_USER = 'DISTRICT_USER', 'District User'
    VENUE_DESK = 'VENUE_DESK', 'Venue Desk'
    STAGE_MANAGER = 'STAGE_MANAGER', 'Stage Manager / Announcer'
    D_JUDGE = 'D_JUDGE', 'D Judge'
    TIME_JUDGE = 'TIME_JUDGE', 'Time Judge'
    ARTISTRY_JUDGE = 'ARTISTRY_JUDGE', 'Artistry Judge'
    EVALUATOR = 'EVALUATOR', 'Evaluator'
    CHIEF_JUDGE = 'CHIEF_JUDGE', 'Chief Judge'
    JURY = 'JURY', 'Jury'

class ScopedRole(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='scoped_roles')
    role = models.CharField(max_length=30, choices=RoleChoices.choices)
    championship = models.ForeignKey('championships.Championship', on_delete=models.CASCADE, null=True, blank=True, related_name='scoped_roles')
    district = models.CharField(max_length=100, blank=True, help_text="District scope if applicable")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('user', 'role', 'championship', 'district')

    def __str__(self):
        scope = f" [{self.district}]" if self.district else ""
        champ = f" ({self.championship.name})" if self.championship else " (Global)"
        return f"{self.user.email} - {self.get_role_display()}{scope}{champ}"

class Coach(models.Model):
    championship = models.ForeignKey('championships.Championship', on_delete=models.CASCADE, related_name='coaches')
    name = models.CharField(max_length=150)
    mobile = models.CharField(max_length=20)
    district = models.CharField(max_length=100)
    academy_org = models.CharField(max_length=200, blank=True, verbose_name="Academy / Organization")
    qualification = models.CharField(max_length=200, blank=True)
    attendance_status = models.CharField(max_length=20, default='REGISTERED', choices=[
        ('REGISTERED', 'Registered'),
        ('PRESENT', 'Present'),
        ('ABSENT', 'Absent')
    ])
    certificate_issued = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.name} - {self.district}"

class Volunteer(models.Model):
    championship = models.ForeignKey('championships.Championship', on_delete=models.CASCADE, related_name='volunteers')
    name = models.CharField(max_length=150)
    mobile = models.CharField(max_length=20)
    district = models.CharField(max_length=100)
    role_assigned = models.CharField(max_length=150, help_text="e.g. Stage Logistics, Marshall, Reception")
    attendance_status = models.CharField(max_length=20, default='REGISTERED', choices=[
        ('REGISTERED', 'Registered'),
        ('PRESENT', 'Present'),
        ('ABSENT', 'Absent')
    ])
    certificate_issued = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.name} ({self.role_assigned})"

class Guest(models.Model):
    championship = models.ForeignKey('championships.Championship', on_delete=models.CASCADE, related_name='guests')
    name = models.CharField(max_length=150)
    designation = models.CharField(max_length=150)
    organization = models.CharField(max_length=200, blank=True)
    attendance_status = models.CharField(max_length=20, default='INVITED', choices=[
        ('INVITED', 'Invited'),
        ('PRESENT', 'Present'),
        ('ABSENT', 'Absent')
    ])
    certificate_issued = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.name} - {self.designation}"

class PersonType(models.TextChoices):
    VOLUNTEER = 'VOLUNTEER', 'Volunteer'
    STAFF = 'STAFF', 'Staff / Official'
    COACH = 'COACH', 'Coach'
    GUEST = 'GUEST', 'Guest / Dignitary'

class DutyStatus(models.TextChoices):
    ASSIGNED = 'ASSIGNED', 'Assigned'
    PRESENT = 'PRESENT', 'Present & On Duty'
    COMPLETED = 'COMPLETED', 'Duty Completed'
    ABSENT = 'ABSENT', 'Absent'

class DutyAssignment(models.Model):
    championship = models.ForeignKey('championships.Championship', on_delete=models.CASCADE, related_name='duty_assignments')
    person_name = models.CharField(max_length=150)
    person_type = models.CharField(max_length=20, choices=PersonType.choices, default=PersonType.VOLUNTEER)
    mobile = models.CharField(max_length=20, blank=True)
    district = models.CharField(max_length=100, blank=True)
    
    duty_title = models.CharField(max_length=150, help_text="e.g. Stage 1 Marshall, Warmup Area Coordinator, VIP Reception")
    assigned_stage = models.CharField(max_length=100, blank=True, help_text="e.g. Stage 1, Stage 2, Main Arena, Registration Desk")
    assigned_ceremony = models.CharField(max_length=100, blank=True, help_text="e.g. Opening Ceremony, Victory Ceremony, Closing")
    
    duty_date = models.DateField(null=True, blank=True)
    start_time = models.TimeField(null=True, blank=True)
    end_time = models.TimeField(null=True, blank=True)
    supervisor = models.CharField(max_length=150, blank=True, help_text="Name of reporting officer / supervisor")
    
    status = models.CharField(max_length=20, choices=DutyStatus.choices, default=DutyStatus.ASSIGNED)
    notes = models.TextField(blank=True)
    service_certificate_eligible = models.BooleanField(default=True, help_text="Eligible for Official Certificate of Service / Appreciation")
    
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['duty_date', 'start_time', 'person_name']

    def __str__(self):
        return f"{self.person_name} - {self.duty_title} [{self.status}]"


class DistrictTempPasswordStatus(models.TextChoices):
    PENDING_DELIVERY = 'PENDING_DELIVERY', 'Pending One-Time Delivery'
    DELIVERED = 'DELIVERED', 'Delivered / Exported (Hidden)'
    CHANGED = 'CHANGED', 'Password Changed'
    UNAVAILABLE = 'UNAVAILABLE', 'Cleared / Reset Required'


class DistrictAccount(models.Model):
    """
    Auto-provisioned Championship + State + District User Account.
    Stores no plaintext passwords: User.password stores Django's salted hash, and
    encrypted_one_time_password holds only an authenticated Fernet token until
    single one-time credential export/delivery (then permanently purged).
    """
    championship = models.ForeignKey(
        'championships.Championship',
        on_delete=models.CASCADE,
        related_name='district_accounts'
    )
    state = models.ForeignKey(
        'championships.IndianState',
        on_delete=models.PROTECT,
        related_name='district_accounts'
    )
    district = models.ForeignKey(
        'championships.IndianDistrict',
        on_delete=models.PROTECT,
        related_name='district_accounts'
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='district_accounts'
    )
    scoped_role = models.ForeignKey(
        ScopedRole,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='district_account_links'
    )
    username = models.CharField(max_length=150, unique=True)

    must_change_password = models.BooleanField(default=True)
    first_login_completed = models.BooleanField(default=False)
    first_login_at = models.DateTimeField(null=True, blank=True)
    password_changed_at = models.DateTimeField(null=True, blank=True)
    last_password_reset_at = models.DateTimeField(null=True, blank=True)
    last_password_reset_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='reset_district_accounts'
    )

    encrypted_one_time_password = models.TextField(
        null=True,
        blank=True,
        help_text="Ephemeral Fernet-encrypted token for single one-time delivery/export only; purged immediately on export/view or password change."
    )
    temp_password_status = models.CharField(
        max_length=30,
        choices=DistrictTempPasswordStatus.choices,
        default=DistrictTempPasswordStatus.PENDING_DELIVERY
    )
    credentials_exported_at = models.DateTimeField(null=True, blank=True)
    credentials_exported_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='exported_district_credentials'
    )

    is_active = models.BooleanField(default=True)
    is_archived = models.BooleanField(default=False)
    provisioning_finalized = models.BooleanField(default=False)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['state__name', 'district__name', 'id']
        constraints = [
            models.UniqueConstraint(
                fields=['championship', 'district'],
                name='unique_championship_district_account'
            ),
        ]

    def __str__(self):
        return f"{self.username} ({self.district.name}, {self.state.name} - {self.championship.code})"

    @property
    def has_pending_temp_password(self):
        return bool(
            self.encrypted_one_time_password
            and self.temp_password_status == DistrictTempPasswordStatus.PENDING_DELIVERY
        )


class DistrictProvisioningRun(models.Model):
    """
    Records the summary of each district provisioning / retry / state reconciliation run
    for a championship, including any failed districts eligible for retry.
    """
    championship = models.ForeignKey(
        'championships.Championship',
        on_delete=models.CASCADE,
        related_name='district_provisioning_runs'
    )
    state = models.ForeignKey(
        'championships.IndianState',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='district_provisioning_runs'
    )
    initiated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='initiated_provisioning_runs'
    )
    total_districts = models.PositiveIntegerField(default=0)
    created_count = models.PositiveIntegerField(default=0)
    skipped_count = models.PositiveIntegerField(default=0)
    failed_count = models.PositiveIntegerField(default=0)
    reconciled_count = models.PositiveIntegerField(default=0)
    failed_districts = models.JSONField(default=list, blank=True)
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"Provisioning Run #{self.id} for {self.championship.code} (created={self.created_count}, skipped={self.skipped_count}, failed={self.failed_count})"
