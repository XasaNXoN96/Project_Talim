"""Work hours: arrive/leave without location, one open shift at most, scoped team view, corrections with a reason, timesheet export."""
import datetime

from django.contrib.auth.models import Group
from django.core.management import call_command
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from apps.access.models import RoleAssignment
from apps.accounts.testing import login_with_two_factor, make_user
from apps.organization.models import Department, Employee

from . import services
from .models import Shift


class Base(TestCase):
    def setUp(self):
        call_command("seed_roles", verbosity=0)
        self.dept = Department.objects.create(name="A")
        self.other = Department.objects.create(name="B")

    def person(self, name, dept=None, role="employee", scope="own", head_of=None):
        user = make_user(name, role="employee")
        if role != "employee":
            RoleAssignment.objects.create(user=user, role=Group.objects.get(name=role), scope=scope, department=head_of)
        emp = Employee.objects.create(last_name=name.title(), first_name="X", department=dept or self.dept, user=user, status="active")
        c = Client()
        login_with_two_factor(c, user)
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
