import datetime
import math

from django.core.files.base import ContentFile
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.documents.storage import new_storage_name
from apps.organization import access
from apps.organization.models import Employee

from .models import Shift, WorkSchedule

MAX_OPEN_HOURS = 16  # an open shift older than this is shown as «forgotten» and can be closed by HR


class Evidence:
    """What was sent with a press: the already re-encoded JPEG bytes and the position read at that moment (both optional)."""

    def __init__(self, photo=None, lat=None, lng=None, accuracy=None):
        self.photo, self.lat, self.lng, self.accuracy = photo, lat, lng, accuracy


def distance_m(lat1, lng1, lat2, lng2):
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return int(round(2 * r * math.asin(math.sqrt(a))))


def valid_position(lat, lng):
    return lat is not None and lng is not None and -90 <= lat <= 90 and -180 <= lng <= 180 and not (lat == 0 and lng == 0)


def _combine(day, t):
    return timezone.make_aware(datetime.datetime.combine(day, t))


def late_minutes(schedule, check_in):
    local = timezone.localtime(check_in)
    if local.weekday() >= 5:  # weekends have no schedule
        return 0
    return max(0, int((local - _combine(local.date(), schedule.start_time)).total_seconds() // 60))


def early_minutes(schedule, check_in, check_out):
    if check_out is None:
        return 0
    a, b = timezone.localtime(check_in), timezone.localtime(check_out)
    if b.weekday() >= 5 or a.date() != b.date():
        return 0
    return max(0, int((_combine(b.date(), schedule.end_time) - b).total_seconds() // 60))


def recompute(shift, schedule=None):
    schedule = schedule or WorkSchedule.get()
    shift.late_minutes = min(late_minutes(schedule, shift.check_in), 32000)
    shift.early_minutes = min(early_minutes(schedule, shift.check_in, shift.check_out), 32000)


def _apply_evidence(shift, side, ev, schedule):
    if ev is None:
        return
    if ev.photo:
        getattr(shift, f"{side}_photo").save(new_storage_name("jpg"), ContentFile(ev.photo), save=False)
    if valid_position(ev.lat, ev.lng):
        setattr(shift, f"{side}_lat", round(ev.lat, 6))
        setattr(shift, f"{side}_lng", round(ev.lng, 6))
        setattr(shift, f"{side}_accuracy", int(ev.accuracy) if ev.accuracy is not None and ev.accuracy >= 0 else None)
        if valid_position(schedule.zone_lat, schedule.zone_lng):
            d = distance_m(ev.lat, ev.lng, schedule.zone_lat, schedule.zone_lng)
            setattr(shift, f"{side}_distance", d)
            setattr(shift, f"{side}_outside", d > schedule.zone_radius_m)


def open_shift(employee):
    return Shift.objects.filter(employee=employee, check_out__isnull=True).first()


@transaction.atomic
def arrive(employee, evidence=None, now=None):
    """Start a shift. Returns (shift, created); pressing twice never creates two open shifts (database constraint + lock)."""
    now = now or timezone.now()
    Employee.objects.select_for_update().get(pk=employee.pk)
    current = open_shift(employee)
    if current:
        return current, False
    schedule = WorkSchedule.get()
    shift = Shift(employee=employee, check_in=now)
    recompute(shift, schedule)
    _apply_evidence(shift, "in", evidence, schedule)
    try:
        with transaction.atomic():
            shift.save()
    except IntegrityError:
        return open_shift(employee), False
    return shift, True


@transaction.atomic
def leave(employee, evidence=None, now=None):
    now = now or timezone.now()
    Employee.objects.select_for_update().get(pk=employee.pk)
    current = open_shift(employee)
    if not current:
        return None
    schedule = WorkSchedule.get()
    current.check_out = max(now, current.check_in)
    recompute(current, schedule)
    _apply_evidence(current, "out", evidence, schedule)
    current.save()
    return current


def purge_evidence(now=None):
    """Delete the photos and wipe the coordinates of presses older than the retention period; times and the inside/outside flags stay."""
    now = now or timezone.now()
    days = WorkSchedule.get().retention_days
    cutoff = now - datetime.timedelta(days=days)
    n = 0
    for s in Shift.objects.filter(check_in__lt=cutoff).exclude(in_photo="", out_photo="", in_lat__isnull=True, out_lat__isnull=True):
        for side in ("in", "out"):
            f = getattr(s, f"{side}_photo")
            if f:
                try:
                    f.storage.delete(f.name)
                except OSError:
                    pass
                setattr(s, f"{side}_photo", "")
            setattr(s, f"{side}_lat", None)
            setattr(s, f"{side}_lng", None)
            setattr(s, f"{side}_accuracy", None)
        s.save(update_fields=["in_photo", "out_photo", "in_lat", "in_lng", "in_accuracy", "out_lat", "out_lng", "out_accuracy"])
        n += 1
    return n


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
    """{employee: {day: seconds}} for the month; shifts crossing midnight are counted on the day they began."""
    start, end = month_bounds(year, month)
    rows = {e.pk: {} for e in employees}
    now = timezone.now()
    for s in Shift.objects.filter(employee__in=employees, check_in__gte=start, check_in__lt=end):
        day = timezone.localtime(s.check_in).day
        secs = int(((s.check_out or now) - s.check_in).total_seconds())
        rows[s.employee_id][day] = rows[s.employee_id].get(day, 0) + max(secs, 0)
    return rows


def discipline(employees, year, month):
    """{employee id: (late days, early-leave days, outside-zone presses)} for the month (grace minutes applied)."""
    start, end = month_bounds(year, month)
    grace = WorkSchedule.get().grace_minutes
    out = {e.pk: [0, 0, 0] for e in employees}
    for s in Shift.objects.filter(employee__in=employees, check_in__gte=start, check_in__lt=end):
        row = out[s.employee_id]
        row[0] += s.is_late(grace)
        row[1] += s.is_early(grace)
        row[2] += s.in_outside + s.out_outside
    return {k: tuple(v) for k, v in out.items()}


def fmt_hours(seconds):
    return f"{seconds // 3600}:{(seconds % 3600) // 60:02d}"


def fmt_minutes(m):
    return f"{m // 60}:{m % 60:02d}" if m >= 60 else f"{m} min"
