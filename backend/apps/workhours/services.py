import datetime

from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.organization import access
from apps.organization.models import Employee

from .models import Shift

MAX_OPEN_HOURS = 16  # an open shift older than this is shown as «forgotten» and can be closed by HR


def open_shift(employee):
    return Shift.objects.filter(employee=employee, check_out__isnull=True).first()


@transaction.atomic
def arrive(employee, now=None):
    """Start a shift. Returns (shift, created); pressing twice never creates two open shifts (database constraint + lock)."""
    now = now or timezone.now()
    Employee.objects.select_for_update().get(pk=employee.pk)
    current = open_shift(employee)
    if current:
        return current, False
    try:
        with transaction.atomic():
            return Shift.objects.create(employee=employee, check_in=now), True
    except IntegrityError:
        return open_shift(employee), False


@transaction.atomic
def leave(employee, now=None):
    now = now or timezone.now()
    Employee.objects.select_for_update().get(pk=employee.pk)
    current = open_shift(employee)
    if not current:
        return None
    current.check_out = max(now, current.check_in)
    current.save(update_fields=["check_out"])
    return current


def covered_employees(user):
    """Staff whose work hours the user may see: everybody for administrators/HR, the covered departments for a head. None of the archived."""
    if not user.has_perm("workhours.view_team"):
        return Employee.objects.none()
    covered = access.covered_departments_for(user, "workhours.view_team")
    qs = Employee.objects.exclude(status=Employee.Status.ARCHIVED).select_related("department", "position", "institution")
    return qs if covered is None else qs.filter(department_id__in=covered)


def month_bounds(year, month):
    tz = timezone.get_current_timezone()
    start = datetime.datetime(year, month, 1, tzinfo=tz)
    end = datetime.datetime(year + (month == 12), (month % 12) + 1, 1, tzinfo=tz)
    return start, end


def timesheet(employees, year, month):
    """{employee: {day: seconds}} for the month, plus the day count; shifts crossing midnight are counted on the day they began."""
    start, end = month_bounds(year, month)
    rows = {e.pk: {} for e in employees}
    now = timezone.now()
    for s in Shift.objects.filter(employee__in=employees, check_in__gte=start, check_in__lt=end):
        day = timezone.localtime(s.check_in).day
        secs = int(((s.check_out or now) - s.check_in).total_seconds())
        rows[s.employee_id][day] = rows[s.employee_id].get(day, 0) + max(secs, 0)
    return rows


def fmt_hours(seconds):
    return f"{seconds // 3600}:{(seconds % 3600) // 60:02d}"
