import datetime

from django.conf import settings
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from apps.core.models import UUIDModel
from apps.documents.storage import PrivateStorage


class WorkSchedule(models.Model):
    """The one working-time rule of the department (a single row, edited by HR/administrators) and what proof a press needs."""

    start_time = models.TimeField(_("ish boshlanishi"), default=datetime.time(9, 0))
    end_time = models.TimeField(_("ish tugashi"), default=datetime.time(17, 0))
    grace_minutes = models.PositiveSmallIntegerField(_("kechikishga ruxsat (daqiqa)"), default=10)
    zone_lat = models.FloatField(_("ish hududi: kenglik"), null=True, blank=True)
    zone_lng = models.FloatField(_("ish hududi: uzunlik"), null=True, blank=True)
    zone_radius_m = models.PositiveIntegerField(_("hudud radiusi (metr)"), default=300)
    require_photo = models.BooleanField(_("belgilashda foto majburiy"), default=True)
    require_location = models.BooleanField(_("belgilashda joylashuv majburiy"), default=True)
    retention_days = models.PositiveSmallIntegerField(_("foto va koordinatalarni saqlash muddati (kun)"), default=90)

    class Meta:
        verbose_name = _("ish jadvali")

    @classmethod
    def get(cls):
        obj = cls.objects.first()
        return obj or cls.objects.create()


class WorkNoticeAcceptance(models.Model):
    """The person has read the notice about the photo and the position taken at the press (asked once, again after the text changes)."""

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    accepted_at = models.DateTimeField(auto_now=True)


class Shift(UUIDModel):
    """One stretch of work: from «Keldim» (arrived) to «Ketdim» (left). No location is ever stored.

    An open shift (check_out empty) means the person is at work now. HR/administrators may correct a record; the reason is mandatory and kept."""

    employee = models.ForeignKey("organization.Employee", on_delete=models.CASCADE, related_name="shifts")
    check_in = models.DateTimeField(_("keldi"))
    check_out = models.DateTimeField(_("ketdi"), null=True, blank=True)
    note = models.CharField(_("izoh"), max_length=250, blank=True)
    late_minutes = models.PositiveSmallIntegerField(default=0)
    early_minutes = models.PositiveSmallIntegerField(default=0)
    in_photo = models.FileField(storage=PrivateStorage(), max_length=120, blank=True)
    in_lat = models.FloatField(null=True, blank=True)
    in_lng = models.FloatField(null=True, blank=True)
    in_accuracy = models.PositiveIntegerField(null=True, blank=True)
    in_distance = models.PositiveIntegerField(null=True, blank=True)
    in_outside = models.BooleanField(default=False)
    out_photo = models.FileField(storage=PrivateStorage(), max_length=120, blank=True)
    out_lat = models.FloatField(null=True, blank=True)
    out_lng = models.FloatField(null=True, blank=True)
    out_accuracy = models.PositiveIntegerField(null=True, blank=True)
    out_distance = models.PositiveIntegerField(null=True, blank=True)
    out_outside = models.BooleanField(default=False)
    corrected_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    corrected_at = models.DateTimeField(null=True, blank=True)
    correction_reason = models.CharField(_("tuzatish sababi"), max_length=250, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-check_in"]
        verbose_name = _("ish smenasi")
        verbose_name_plural = _("ish smenalari")
        indexes = [models.Index(fields=["employee", "-check_in"]), models.Index(fields=["check_out"])]
        constraints = [models.UniqueConstraint(fields=["employee"], condition=models.Q(check_out__isnull=True), name="one_open_shift_per_employee")]
        permissions = [("use_workhours", "Can mark own arrival and departure"), ("view_team", "Can see who is at work and the timesheet of the covered staff"),
                       ("correct_shift", "Can correct a work record")]

    def __str__(self):
        return f"{self.employee} {self.check_in:%d.%m.%Y %H:%M}"

    @property
    def duration(self):
        end = self.check_out or timezone.now()
        return max(end - self.check_in, datetime.timedelta(0))

    @property
    def duration_text(self):
        secs = int(self.duration.total_seconds())
        return f"{secs // 3600}:{(secs % 3600) // 60:02d}"

    def is_late(self, grace):
        return self.late_minutes > grace

    def is_early(self, grace):
        return self.early_minutes > grace
