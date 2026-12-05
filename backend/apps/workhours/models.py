import datetime

from django.conf import settings
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from apps.core.models import UUIDModel


class Shift(UUIDModel):
    """One stretch of work: from «Keldim» (arrived) to «Ketdim» (left). No location is ever stored.

    An open shift (check_out empty) means the person is at work now. HR/administrators may correct a record; the reason is mandatory and kept."""

    employee = models.ForeignKey("organization.Employee", on_delete=models.CASCADE, related_name="shifts")
    check_in = models.DateTimeField(_("keldi"))
    check_out = models.DateTimeField(_("ketdi"), null=True, blank=True)
    note = models.CharField(_("izoh"), max_length=250, blank=True)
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
