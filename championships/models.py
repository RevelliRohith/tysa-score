from decimal import Decimal
from django.db import models
from django.utils import timezone

class IndianState(models.Model):
    name = models.CharField(max_length=100, unique=True)
    code = models.CharField(max_length=10, unique=True)
    is_ut = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ['name']

    def __str__(self):
        return f"{self.name} ({self.code})"


class IndianDistrict(models.Model):
    state = models.ForeignKey(IndianState, on_delete=models.CASCADE, related_name='districts')
    name = models.CharField(max_length=100)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ['name']
        unique_together = ('state', 'name')

    def __str__(self):
        return f"{self.name} ({self.state.code})"


class ChampionshipStatus(models.TextChoices):
    DRAFT = 'DRAFT', 'Draft'
    PUBLISHED = 'PUBLISHED', 'Published'
    IN_PROGRESS = 'IN_PROGRESS', 'In Progress'
    COMPLETED = 'COMPLETED', 'Completed'

class EventType(models.TextChoices):
    TRADITIONAL = 'TRADITIONAL', 'Traditional Yogasana'
    ARTISTIC_SINGLE = 'ARTISTIC_SINGLE', 'Artistic Yogasana Single'
    ARTISTIC_PAIR = 'ARTISTIC_PAIR', 'Artistic Yogasana Pair'
    RHYTHMIC_PAIR = 'RHYTHMIC_PAIR', 'Rhythmic Yogasana Pair'

class AgeCategory(models.Model):
    code = models.CharField(max_length=20, unique=True)
    name = models.CharField(max_length=100)
    min_age = models.IntegerField(help_text="Minimum age inclusive")
    max_age = models.IntegerField(help_text="Maximum age inclusive")
    display_order = models.PositiveIntegerField(default=1)

    class Meta:
        ordering = ['display_order']

    def __str__(self):
        return f"{self.name} ({self.min_age}–{self.max_age} yrs)"

class Championship(models.Model):
    name = models.CharField(max_length=200)
    code = models.CharField(max_length=50, unique=True, help_text="e.g. TYSA-STATE-2026")
    state = models.CharField(max_length=100, default='Telangana', help_text="State / Union Territory")
    state_ref = models.ForeignKey(IndianState, on_delete=models.SET_NULL, null=True, blank=True, related_name='championships')
    year = models.PositiveIntegerField(default=2026)
    start_date = models.DateField()
    end_date = models.DateField()
    registration_start = models.DateField()
    registration_end = models.DateField()
    age_cutoff_date = models.DateField(help_text="Official reference date for calculating competitor age")
    
    venue_name = models.CharField(max_length=200)
    venue_city = models.CharField(max_length=100, default="Hyderabad")
    venue_address = models.TextField(blank=True)
    
    rules_edition = models.CharField(max_length=150, default="Yogasana Bharat COP & Circular 2024–2026")
    is_rules_preset_verified = models.BooleanField(
        default=False, 
        help_text="Official score publication is blocked until rules preset is independently certified and verified against COP"
    )
    status = models.CharField(max_length=20, choices=ChampionshipStatus.choices, default=ChampionshipStatus.DRAFT)
    logo = models.ImageField(upload_to='championships/logos/', blank=True, null=True)
    header_snippet = models.ImageField(upload_to='championships/headers/', blank=True, null=True, help_text="Optional custom official header banner image")

    def save(self, *args, **kwargs):
        if self.state_ref_id:
            self.state = self.state_ref.name
        elif self.state:
            matched = IndianState.objects.filter(name__iexact=self.state.strip(), is_active=True).first()
            if matched:
                self.state_ref = matched
                self.state = matched.name
        super().save(*args, **kwargs)
    
    # Authorized Signatories for Master Rolls and Results
    master_roll_signatory_1 = models.CharField(max_length=150, default="Competition Director", blank=True)
    master_roll_signatory_2 = models.CharField(max_length=150, default="Stage Manager", blank=True)
    master_roll_signatory_3 = models.CharField(max_length=150, default="Chief Judge", blank=True)
    master_roll_signatory_4 = models.CharField(max_length=150, default="General Secretary / President", blank=True)
    results_signatory_1 = models.CharField(max_length=150, default="Chief Judge", blank=True)
    results_signatory_2 = models.CharField(max_length=150, default="Competition Director", blank=True)
    results_signatory_3 = models.CharField(max_length=150, default="Observer / Federation Rep", blank=True)
    results_signatory_4 = models.CharField(max_length=150, default="General Secretary", blank=True)
    
    # Adjustable branding and layout configuration
    branding_layout = models.JSONField(default=dict, blank=True, help_text="Versioned branding layout config")
    branding_version = models.PositiveIntegerField(default=1, help_text="Version of the branding configuration")
    
    # Official Appeal Fee (COP Page 18: configurable in settings, defaults to Rs. 1,000)
    appeal_fee = models.DecimalField(max_digits=8, decimal_places=2, default=Decimal('1000.00'), help_text="Official State Championship appeal fee (INR)")
    chest_prefix = models.CharField(max_length=20, default='CH-', help_text="Chest number prefix (e.g. TYSA or CH-)")
    chest_start_number = models.PositiveIntegerField(default=101, help_text="Starting serial number")
    chest_digits = models.PositiveIntegerField(default=3, help_text="Zero-padded serial digit length")
    
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.name} ({self.year})"

class EventConfiguration(models.Model):
    championship = models.ForeignKey(Championship, on_delete=models.CASCADE, related_name='event_configurations')
    event_type = models.CharField(max_length=30, choices=EventType.choices)
    is_enabled = models.BooleanField(default=True)
    
    # Division configuration (Male, Female - strictly no mixed pairs per sporting rules)
    allow_male = models.BooleanField(default=True)
    allow_female = models.BooleanField(default=True)
    
    # Independent age categories for this specific event
    age_categories = models.ManyToManyField(AgeCategory, related_name='event_configs')
    
    # Competition rounds enabled for this event
    has_preliminary = models.BooleanField(default=True, verbose_name="Preliminary Round")
    has_semi_final = models.BooleanField(default=True, verbose_name="Semi-Final Round")
    has_final = models.BooleanField(default=True, verbose_name="Final Round")
    
    total_asanas = models.PositiveIntegerField(default=7, help_text="7 for Traditional, 10 for Artistic/Rhythmic")
    max_batch_size = models.PositiveIntegerField(default=5, help_text="Simultaneous athletes on stage: 1-5 prelims, 1-3 finals for Traditional")
    
    prelim_compulsory_count = models.PositiveIntegerField(default=5)
    prelim_optional_count = models.PositiveIntegerField(default=2)
    final_compulsory_count = models.PositiveIntegerField(default=4)
    final_optional_count = models.PositiveIntegerField(default=3)
    
    rule_preset_version = models.CharField(max_length=50, default="v1.0-official")

    class Meta:
        unique_together = ('championship', 'event_type')

    def __str__(self):
        return f"{self.championship.name} - {self.get_event_type_display()}"

    @property
    def is_pair(self):
        return self.event_type in (EventType.ARTISTIC_PAIR, EventType.RHYTHMIC_PAIR)

    @property
    def enabled_rounds_display(self):
        r = []
        if self.has_preliminary: r.append("Preliminary")
        if self.has_semi_final: r.append("Semi-Final")
        if self.has_final: r.append("Final")
        return ", ".join(r) if r else "None"

class BrandingLogoType(models.TextChoices):
    STATE_ASSOCIATION = 'STATE', 'State Association Logo'
    ORGANIZING_DISTRICT = 'DISTRICT', 'Organizing District Logo'
    FEDERATION = 'FEDERATION', 'National / Federation Logo'
    SPONSOR = 'SPONSOR', 'Sponsor / Partner Logo'
    OTHER = 'OTHER', 'Other Partner / Supporting Logo'

class ChampionshipLogo(models.Model):
    championship = models.ForeignKey(Championship, on_delete=models.CASCADE, related_name='branding_logos')
    logo_type = models.CharField(max_length=20, choices=BrandingLogoType.choices, default=BrandingLogoType.SPONSOR)
    title = models.CharField(max_length=150, help_text="e.g. Telangana Yogasana, Mancherial Dist Yogasana, Sponsor Name")
    image = models.ImageField(upload_to='championships/branding_logos/')
    display_order = models.PositiveIntegerField(default=1)
    is_active = models.BooleanField(default=True)
    show_on_prints = models.BooleanField(default=True, help_text="Render on printable master rolls, results, and ID cards")
    
    # Adjustable Positioning & Sizing Coordinates
    pos_x = models.FloatField(default=0.0, help_text="X position percentage (0-100)")
    pos_y = models.FloatField(default=0.0, help_text="Y position percentage (0-100)")
    width = models.FloatField(default=120.0, help_text="Width in pixels")
    height = models.FloatField(default=80.0, help_text="Height in pixels")
    lock_aspect_ratio = models.BooleanField(default=True)
    z_index = models.IntegerField(default=1)
    alignment = models.CharField(max_length=20, default='center', choices=[
        ('left', 'Left'),
        ('center', 'Center'),
        ('right', 'Right')
    ])

    class Meta:
        ordering = ['display_order', 'id']

    def __str__(self):
        return f"{self.get_logo_type_display()}: {self.title} ({self.championship.code})"

class DistrictQuota(models.Model):
    championship = models.ForeignKey(Championship, on_delete=models.CASCADE, related_name='district_quotas')
    district_name = models.CharField(max_length=100)
    quota_limit = models.PositiveIntegerField(default=20)
    quota_used = models.PositiveIntegerField(default=0)

    class Meta:
        unique_together = ('championship', 'district_name')

    def __str__(self):
        return f"{self.district_name}: {self.quota_used}/{self.quota_limit} in {self.championship.code}"


class TraditionalCompulsoryAsanaConfig(models.Model):
    """
    Admin-configured common compulsory asanas for Traditional Yogasana
    per Championship, Age Category, and Round (Quarter Final=5, Semi Final=5, Final=4).
    """
    ROUND_CHOICES = [
        ('PRELIMINARY', 'Quarter Final / Preliminary (5 Compulsory)'),
        ('SEMI_FINAL', 'Semi Final (5 Compulsory)'),
        ('FINAL', 'Final (4 Compulsory)'),
    ]
    championship = models.ForeignKey(Championship, on_delete=models.CASCADE, related_name='traditional_compulsory_configs')
    age_category = models.ForeignKey(AgeCategory, on_delete=models.CASCADE, related_name='traditional_compulsory_configs')
    round_type = models.CharField(max_length=20, choices=ROUND_CHOICES)
    sequence_order = models.PositiveIntegerField()
    asana = models.ForeignKey('catalogue.Asana', on_delete=models.CASCADE)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['round_type', 'sequence_order']
        unique_together = ('championship', 'age_category', 'round_type', 'sequence_order')

    def __str__(self):
        return f"{self.championship.code} | {self.age_category.name} | {self.round_type} #{self.sequence_order}: {self.asana.code}"
