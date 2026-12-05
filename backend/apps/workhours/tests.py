"""Work hours: arrive/leave without location, one open shift at most, scoped team view, corrections with a reason, timesheet export."""
import datetime
import unittest

from django.apps import apps
from django.contrib.auth.models import Group
from django.core.management import call_command
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

if not apps.is_installed("apps.workhours"):
    raise unittest.SkipTest("the arrival/departure section is switched off (set ENABLE_WORKHOURS=1 to run these tests)")

from apps.access.models import RoleAssignment  # noqa: E402
from apps.accounts.testing import login_with_two_factor, make_user
from apps.organization.models import Department, Employee

from . import services
from .models import Shift, WorkNoticeAcceptance, WorkSchedule


class Base(TestCase):
    def setUp(self):
        call_command("seed_roles", verbosity=0)
        sch = WorkSchedule.get()
        sch.require_photo = sch.require_location = False  # most tests are about the rules, not about the camera
        sch.save()
        self.dept = Department.objects.create(name="A")
        self.other = Department.objects.create(name="B")

    def person(self, name, dept=None, role="employee", scope="own", head_of=None):
        user = make_user(name, role="employee")
        if role != "employee":
            RoleAssignment.objects.create(user=user, role=Group.objects.get(name=role), scope=scope, department=head_of)
        emp = Employee.objects.create(last_name=name.title(), first_name="X", department=dept or self.dept, user=user, status="active")
        c = Client()
        login_with_two_factor(c, user)
        WorkNoticeAcceptance.objects.get_or_create(user=user)
        return user, emp, c


class SelfServiceTests(Base):
    def test_arrive_and_leave(self):
        _u, emp, c = self.person("worker")
        self.assertEqual(c.get(reverse("workhours:today")).status_code, 200)
        c.post(reverse("workhours:today"), {"action": "arrive"})
        self.assertEqual(Shift.objects.filter(employee=emp, check_out__isnull=True).count(), 1)
        c.post(reverse("workhours:today"), {"action": "arrive"})  # pressing twice never makes a second open shift
        self.assertEqual(Shift.objects.filter(employee=emp).count(), 1)
        c.post(reverse("workhours:today"), {"action": "leave"})
        shift = Shift.objects.get()
        self.assertIsNotNone(shift.check_out)
        self.assertGreaterEqual(shift.check_out, shift.check_in)

    def test_leave_without_open_shift_does_nothing(self):
        _u, emp, c = self.person("worker")
        c.post(reverse("workhours:today"), {"action": "leave"})
        self.assertEqual(Shift.objects.count(), 0)

    def test_no_location_fields_exist(self):
        names = {f.name for f in Shift._meta.get_fields()}
        self.assertFalse({"latitude", "longitude", "lat", "lng", "ip", "location"} & names)

    def test_user_without_card_gets_a_message_not_an_error(self):
        user = make_user("nocard", role="employee")
        WorkNoticeAcceptance.objects.get_or_create(user=user)
        c = Client()
        login_with_two_factor(c, user)
        self.assertEqual(c.get(reverse("workhours:today")).status_code, 200)
        self.assertEqual(c.post(reverse("workhours:today"), {"action": "arrive"}).status_code, 404)

    def test_anonymous_is_sent_to_sign_in(self):
        self.assertEqual(Client().get(reverse("workhours:today")).status_code, 302)


class TeamTests(Base):
    def test_head_sees_only_own_department(self):
        _hu, _he, head = self.person("headman", role="department_head", scope="department", head_of=self.dept)
        _u1, mine, _c1 = self.person("insider")
        _u2, theirs, _c2 = self.person("outsider", dept=self.other)
        page = head.get(reverse("workhours:team")).content.decode()
        self.assertIn("Insider", page)
        self.assertNotIn("Outsider", page)

    def test_hr_sees_everybody_and_plain_employee_is_refused(self):
        _hr, _e, hr = self.person("kadr", role="hr", scope="all")
        self.person("one")
        self.person("two", dept=self.other)
        page = hr.get(reverse("workhours:team")).content.decode()
        self.assertIn("One", page)
        self.assertIn("Two", page)
        _u, _e2, plain = self.person("plain")
        self.assertEqual(plain.get(reverse("workhours:team")).status_code, 403)
        self.assertEqual(plain.get(reverse("workhours:timesheet")).status_code, 403)


class CorrectionTests(Base):
    def test_hr_corrects_with_a_reason_and_it_is_recorded(self):
        hr_user, _e, hr = self.person("kadr", role="hr", scope="all")
        _u, emp, _c = self.person("worker")
        now = timezone.now()
        shift = Shift.objects.create(employee=emp, check_in=now - datetime.timedelta(hours=9))
        url = reverse("workhours:shift_edit", args=[shift.pk])
        bad = hr.post(url, {"check_in": (now - datetime.timedelta(hours=9)).astimezone(timezone.get_current_timezone()).strftime("%Y-%m-%dT%H:%M"), "check_out": "", "note": "", "correction_reason": ""})
        self.assertEqual(bad.status_code, 200)  # reason is mandatory
        local = lambda dt: dt.astimezone(timezone.get_current_timezone()).strftime("%Y-%m-%dT%H:%M")  # noqa: E731
        ok = hr.post(url, {"check_in": local(now - datetime.timedelta(hours=9)), "check_out": local(now - datetime.timedelta(hours=1)), "note": "", "correction_reason": "Unutdi"})
        self.assertEqual(ok.status_code, 302)
        shift.refresh_from_db()
        self.assertIsNotNone(shift.check_out)
        self.assertEqual((shift.correction_reason, shift.corrected_by), ("Unutdi", hr_user))

    def test_departure_before_arrival_is_refused(self):
        _hr, _e, hr = self.person("kadr", role="hr", scope="all")
        _u, emp, _c = self.person("worker")
        r = hr.post(reverse("workhours:shift_new") + f"?employee={emp.pk}", {"check_in": "2026-01-02T10:00", "check_out": "2026-01-02T09:00", "note": "", "correction_reason": "x"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(Shift.objects.count(), 0)

    def test_head_cannot_correct_and_hr_cannot_reach_nobody_elses_scope_is_all(self):
        _hu, _he, head = self.person("headman", role="department_head", scope="department", head_of=self.dept)
        _u, emp, _c = self.person("worker")
        shift = Shift.objects.create(employee=emp, check_in=timezone.now())
        self.assertEqual(head.get(reverse("workhours:shift_edit", args=[shift.pk])).status_code, 403)


class TimesheetTests(Base):
    def test_hours_are_summed_per_day_and_exported(self):
        _hr, _e, hr = self.person("kadr", role="hr", scope="all")
        _u, emp, _c = self.person("worker")
        tz = timezone.get_current_timezone()
        day = datetime.datetime(2026, 3, 4, 9, 0, tzinfo=tz)
        Shift.objects.create(employee=emp, check_in=day, check_out=day + datetime.timedelta(hours=3))
        Shift.objects.create(employee=emp, check_in=day + datetime.timedelta(hours=4), check_out=day + datetime.timedelta(hours=9))
        self.assertEqual(services.timesheet([emp], 2026, 3)[emp.pk], {4: 8 * 3600})
        page = hr.get(reverse("workhours:timesheet"), {"m": "2026-03"}).content.decode()
        self.assertIn("8:00", page)
        r = hr.get(reverse("workhours:timesheet"), {"m": "2026-03", "export": "xlsx"})
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.content.startswith(b"PK"))

    def test_garbage_month_falls_back_to_current(self):
        _hr, _e, hr = self.person("kadr", role="hr", scope="all")
        self.assertEqual(hr.get(reverse("workhours:timesheet"), {"m": "zz-99"}).status_code, 200)


def _png():
    import io

    from PIL import Image

    out = io.BytesIO()
    Image.new("RGB", (64, 48), (120, 160, 200)).save(out, "PNG")
    return out.getvalue()


PNG = _png()


def tzdt(y, mo, d, h, mi):
    return datetime.datetime(y, mo, d, h, mi, tzinfo=timezone.get_current_timezone())


class LatenessTests(Base):
    def test_late_and_early_minutes_follow_the_schedule(self):
        sch = WorkSchedule.get()
        mon = tzdt(2026, 3, 2, 9, 30)  # a Monday
        self.assertEqual(services.late_minutes(sch, mon), 30)
        self.assertEqual(services.late_minutes(sch, tzdt(2026, 3, 2, 8, 50)), 0)
        self.assertEqual(services.early_minutes(sch, mon, tzdt(2026, 3, 2, 14, 0)), 180)
        self.assertEqual(services.early_minutes(sch, mon, tzdt(2026, 3, 2, 17, 20)), 0)

    def test_weekends_have_no_schedule(self):
        sch = WorkSchedule.get()
        sat = tzdt(2026, 3, 7, 11, 0)
        self.assertEqual(services.late_minutes(sch, sat), 0)
        self.assertEqual(services.early_minutes(sch, sat, tzdt(2026, 3, 7, 12, 0)), 0)

    def test_grace_minutes_decide_the_flag(self):
        _u, emp, _c = self.person("worker")
        s = Shift(employee=emp, check_in=tzdt(2026, 3, 2, 9, 8))
        services.recompute(s)
        self.assertEqual(s.late_minutes, 8)
        self.assertFalse(s.is_late(10))
        self.assertTrue(s.is_late(5))

    def test_arrive_stores_the_lateness(self):
        _u, emp, _c = self.person("worker")
        shift, _created = services.arrive(emp, now=tzdt(2026, 3, 2, 9, 45))
        self.assertEqual(shift.late_minutes, 45)
        out = services.leave(emp, now=tzdt(2026, 3, 2, 14, 0))
        self.assertEqual(out.early_minutes, 180)

    def test_team_page_marks_late_people(self):
        _hr, _e, hr = self.person("kadr", role="hr", scope="all")
        _u, emp, _c = self.person("late")
        sch = WorkSchedule.get()
        local = timezone.localtime()
        if local.weekday() >= 5:
            self.skipTest("weekend")
        arrived = timezone.make_aware(datetime.datetime.combine(local.date(), datetime.time(9, 0))) + datetime.timedelta(minutes=sch.grace_minutes + 25)
        if arrived > timezone.now():
            self.skipTest("too early in the day to have been late")
        s = Shift(employee=emp, check_in=arrived)
        services.recompute(s)
        s.save()
        self.assertContains(hr.get(reverse("workhours:team")), "+35 min")


class EvidenceTests(Base):
    def setUp(self):
        super().setUp()
        sch = WorkSchedule.get()
        sch.require_photo = sch.require_location = True
        sch.zone_lat, sch.zone_lng, sch.zone_radius_m = 40.5240, 68.7604, 300
        sch.save()

    def photo(self):
        from django.core.files.uploadedfile import SimpleUploadedFile

        return SimpleUploadedFile("p.png", PNG, content_type="image/png")

    def press(self, c, **extra):
        data = {"action": "arrive", "lat": "40.5241", "lng": "68.7605", "acc": "12", "photo": self.photo()}
        data.update(extra)
        return c.post(reverse("workhours:today"), {k: v for k, v in data.items() if v is not None}, HTTP_X_REQUESTED_WITH="fetch")

    def test_photo_and_position_are_required(self):
        _u, emp, c = self.person("worker")
        self.assertEqual(self.press(c, photo=None).status_code, 400)
        self.assertEqual(self.press(c, lat=None, lng=None).status_code, 400)
        self.assertEqual(self.press(c, lat="999", lng="0").status_code, 400)
        self.assertEqual(Shift.objects.count(), 0)

    def test_good_press_inside_the_zone(self):
        _u, emp, c = self.person("worker")
        r = self.press(c)
        self.assertEqual(r.status_code, 200, r.content)
        s = Shift.objects.get()
        self.assertTrue(s.in_photo)
        self.assertFalse(s.in_outside)
        self.assertLess(s.in_distance, 50)
        self.assertEqual(s.in_accuracy, 12)

    def test_press_far_from_the_zone_is_flagged(self):
        _u, emp, c = self.person("worker")
        self.press(c, lat="40.60", lng="68.90")
        s = Shift.objects.get()
        self.assertTrue(s.in_outside)
        self.assertGreater(s.in_distance, 1000)

    def test_not_an_image_is_refused(self):
        from django.core.files.uploadedfile import SimpleUploadedFile

        _u, emp, c = self.person("worker")
        r = self.press(c, photo=SimpleUploadedFile("p.png", b"not a picture at all", content_type="image/png"))
        self.assertEqual(r.status_code, 400)
        self.assertEqual(Shift.objects.count(), 0)

    def test_notice_must_be_accepted_first(self):
        user = make_user("fresh", role="employee")
        Employee.objects.create(last_name="Fresh", first_name="X", department=self.dept, user=user, status="active")
        c = Client()
        login_with_two_factor(c, user)
        self.assertRedirects(c.get(reverse("workhours:today")), reverse("workhours:notice"))
        self.assertEqual(self.press(c).status_code, 403)
        c.post(reverse("workhours:notice"), {"agree": "1"})
        self.assertEqual(c.get(reverse("workhours:today")).status_code, 200)

    def test_photo_is_visible_only_to_people_who_may_see_that_person(self):
        _u, emp, c = self.person("worker")
        self.press(c)
        shift = Shift.objects.get()
        url = reverse("workhours:photo", args=[shift.pk, "in"])
        _hr, _e, hr = self.person("kadr", role="hr", scope="all")
        r = hr.get(url)
        self.assertEqual(r.status_code, 200)
        self.assertIn("no-store", r["Cache-Control"])
        _hu, _he, head = self.person("headman", role="department_head", scope="department", head_of=self.other, dept=self.other)
        self.assertEqual(head.get(url).status_code, 404)  # a head of ANOTHER department
        self.assertEqual(c.get(url).status_code, 403)  # the person themselves has no team permission
        self.assertEqual(Client().get(url).status_code, 302)
        self.assertEqual(hr.get(reverse("workhours:photo", args=[shift.pk, "side"])).status_code, 404)

    def test_camera_and_position_are_allowed_only_on_the_clock_page(self):
        _u, emp, c = self.person("worker")
        self.assertIn("camera=(self)", c.get(reverse("workhours:today"))["Permissions-Policy"])
        self.assertIn("geolocation=(self)", c.get(reverse("workhours:today"))["Permissions-Policy"])
        self.assertIn("camera=()", c.get(reverse("workhours:team"))["Permissions-Policy"])
        self.assertIn("geolocation=()", c.get("/")["Permissions-Policy"])

    def test_old_evidence_is_purged_but_times_and_flags_stay(self):
        _u, emp, c = self.person("worker")
        self.press(c, lat="40.60", lng="68.90")
        shift = Shift.objects.get()
        Shift.objects.filter(pk=shift.pk).update(check_in=timezone.now() - datetime.timedelta(days=200))
        self.assertEqual(services.purge_evidence(), 1)
        shift.refresh_from_db()
        self.assertFalse(shift.in_photo)
        self.assertIsNone(shift.in_lat)
        self.assertTrue(shift.in_outside)
        self.assertEqual(services.purge_evidence(), 0)

    def test_recent_evidence_is_kept(self):
        _u, emp, c = self.person("worker")
        self.press(c)
        self.assertEqual(services.purge_evidence(), 0)
        self.assertTrue(Shift.objects.get().in_photo)


class ScheduleTests(Base):
    def test_hr_edits_the_schedule_others_cannot(self):
        _hr, _e, hr = self.person("kadr", role="hr", scope="all")
        base = {"start_time": "08:30", "end_time": "17:30", "grace_minutes": 5, "zone_lat": "40.5", "zone_lng": "68.7", "zone_radius_m": 200, "retention_days": 60, "require_photo": "on"}
        self.assertEqual(hr.post(reverse("workhours:schedule"), base).status_code, 302)
        sch = WorkSchedule.get()
        self.assertEqual((sch.grace_minutes, sch.zone_radius_m, sch.require_location), (5, 200, False))
        bad = hr.post(reverse("workhours:schedule"), {**base, "end_time": "08:00"})
        self.assertEqual(bad.status_code, 200)
        self.assertEqual(hr.post(reverse("workhours:schedule"), {**base, "zone_lng": ""}).status_code, 200)
        self.assertEqual(hr.post(reverse("workhours:schedule"), {**base, "retention_days": 1}).status_code, 200)
        _u, _e2, plain = self.person("plain")
        self.assertEqual(plain.get(reverse("workhours:schedule")).status_code, 403)
        _hu, _he, head = self.person("headman", role="department_head", scope="department", head_of=self.dept)
        self.assertEqual(head.get(reverse("workhours:schedule")).status_code, 403)


class DistanceTests(TestCase):
    def test_haversine(self):
        self.assertEqual(services.distance_m(40.0, 68.0, 40.0, 68.0), 0)
        self.assertAlmostEqual(services.distance_m(40.0, 68.0, 40.01, 68.0), 1112, delta=5)
        self.assertFalse(services.valid_position(0, 0))
        self.assertFalse(services.valid_position(91, 10))
        self.assertTrue(services.valid_position(40.5, 68.7))
