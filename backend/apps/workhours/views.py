import datetime
import io

from django.contrib import messages
from django.db import IntegrityError, transaction
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views import View
from openpyxl import Workbook
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter

from apps.core.mixins import PortalPermissionMixin
from apps.organization.models import Employee

from . import services
from .forms import ShiftForm
from .models import Shift


def _my_employee(user):
    return Employee.objects.filter(user=user).exclude(status=Employee.Status.ARCHIVED).first()


class TodayView(PortalPermissionMixin, View):
    permission_required = "workhours.use_workhours"

    def _context(self, request):
        emp = _my_employee(request.user)
        ctx = {"employee": emp}
        if emp:
            since = timezone.now() - datetime.timedelta(days=14)
            shifts = list(Shift.objects.filter(employee=emp, check_in__gte=since))
            current = next((s for s in shifts if s.check_out is None), None)
            today = timezone.localdate()
            secs = sum(int(s.duration.total_seconds()) for s in shifts if timezone.localtime(s.check_in).date() == today)
            ctx.update(shifts=shifts, current=current, today_total=services.fmt_hours(secs))
        return ctx

    def get(self, request):
        return render(request, "workhours/today.html", self._context(request))

    def post(self, request):
        emp = _my_employee(request.user)
        if emp is None:
            raise Http404
        action = request.POST.get("action")
        if action == "arrive":
            _s, created = services.arrive(emp)
            messages.success(request, _("Kelishingiz qayd etildi.") if created else _("Siz allaqachon ishdasiz."))
        elif action == "leave":
            messages.success(request, _("Ketishingiz qayd etildi.") if services.leave(emp) else _("Ochiq smena yo‘q: avval «Keldim» tugmasini bosing."))
        return redirect("workhours:today")


class TeamView(PortalPermissionMixin, View):
    permission_required = "workhours.view_team"

    def get(self, request):
        staff = list(services.covered_employees(request.user).order_by("last_name", "first_name"))
        q = (request.GET.get("q") or "").strip()[:60].lower()
        if q:
            staff = [e for e in staff if q in f"{e.last_name} {e.first_name}".lower()]
        today = timezone.localdate()
        start = timezone.make_aware(datetime.datetime.combine(today, datetime.time.min))
        shifts = Shift.objects.filter(employee__in=staff, check_in__gte=start - datetime.timedelta(days=1))
        info = {}
        for s in shifts:
            row = info.setdefault(s.employee_id, {"open": None, "first": None, "secs": 0})
            if s.check_out is None:
                row["open"] = s
            if timezone.localtime(s.check_in).date() == today:
                row["first"] = min(row["first"], s.check_in) if row["first"] else s.check_in
                row["secs"] += int(s.duration.total_seconds())
        rows = []
        for e in staff:
            r = info.get(e.pk, {})
            stale = bool(r.get("open") and (timezone.now() - r["open"].check_in).total_seconds() > services.MAX_OPEN_HOURS * 3600)
            rows.append({"e": e, "open": r.get("open"), "first": r.get("first"), "total": services.fmt_hours(r.get("secs", 0)), "stale": stale})
        return render(request, "workhours/team.html", {"rows": rows, "q": request.GET.get("q", ""), "at_work": sum(1 for r in rows if r["open"]), "total": len(rows),
                                                      "can_correct": request.user.has_perm("workhours.correct_shift")})


def _month(request):
    raw = request.GET.get("m") or ""
    try:
        y, m = (int(x) for x in raw.split("-"))
        if not (2000 <= y <= 2100 and 1 <= m <= 12):
            raise ValueError
    except ValueError:
        t = timezone.localdate()
        y, m = t.year, t.month
    return y, m


class TimesheetView(PortalPermissionMixin, View):
    permission_required = "workhours.view_team"

    def get(self, request):
        y, m = _month(request)
        staff = list(services.covered_employees(request.user).order_by("last_name", "first_name"))
        sheet = services.timesheet(staff, y, m)
        days = (services.month_bounds(y, m)[1] - services.month_bounds(y, m)[0]).days
        rows = [{"e": e, "cells": [sheet[e.pk].get(d) for d in range(1, days + 1)], "shown": [services.fmt_hours(sheet[e.pk][d]) if d in sheet[e.pk] else "" for d in range(1, days + 1)], "days": len(sheet[e.pk]), "total": services.fmt_hours(sum(sheet[e.pk].values()))} for e in staff]
        if request.GET.get("export") == "xlsx":
            return self._xlsx(rows, y, m, days)
        prev = (datetime.date(y, m, 1) - datetime.timedelta(days=1))
        nxt = datetime.date(y + (m == 12), (m % 12) + 1, 1)
        return render(request, "workhours/timesheet.html", {"rows": rows, "y": y, "m": m, "days": list(range(1, days + 1)), "prev": f"{prev.year}-{prev.month:02d}", "next": f"{nxt.year}-{nxt.month:02d}"})

    def _xlsx(self, rows, y, m, days):
        wb = Workbook()
        ws = wb.active
        ws.title = f"{y}-{m:02d}"
        head = [_("F.I.Sh."), _("Bo‘lim")] + list(range(1, days + 1)) + [_("Ish kunlari"), _("Jami soat")]
        ws.append(head)
        for c in ws[1]:
            c.font = Font(bold=True)
        for r in rows:
            ws.append([f"{r['e'].last_name} {r['e'].first_name}", r["e"].department.name] + [services.fmt_hours(c) if c else "" for c in r["cells"]] + [r["days"], r["total"]])
        ws.column_dimensions["A"].width = 30
        ws.column_dimensions["B"].width = 22
        for i in range(3, days + 5):
            ws.column_dimensions[get_column_letter(i)].width = 8
        buf = io.BytesIO()
        wb.save(buf)
        resp = HttpResponse(buf.getvalue(), content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        resp["Content-Disposition"] = f'attachment; filename="tabel-{y}-{m:02d}.xlsx"'
        return resp


class ShiftEditView(PortalPermissionMixin, View):
    permission_required = "workhours.correct_shift"

    def _scope_check(self, request, employee):
        if not services.covered_employees(request.user).filter(pk=employee.pk).exists():
            raise Http404

    def get(self, request, pk=None):
        if pk:
            shift = get_object_or_404(Shift, pk=pk)
            self._scope_check(request, shift.employee)
            return render(request, "workhours/shift_form.html", {"form": ShiftForm(instance=shift), "shift": shift, "employee": shift.employee})
        employee = get_object_or_404(Employee, pk=request.GET.get("employee") or None) if request.GET.get("employee") else None
        if employee is None:
            raise Http404
        self._scope_check(request, employee)
        return render(request, "workhours/shift_form.html", {"form": ShiftForm(), "shift": None, "employee": employee})

    def post(self, request, pk=None):
        if pk:
            shift = get_object_or_404(Shift, pk=pk)
            employee = shift.employee
        else:
            employee = get_object_or_404(Employee, pk=request.GET.get("employee") or None) if request.GET.get("employee") else None
            if employee is None:
                raise Http404
            shift = None
        self._scope_check(request, employee)
        form = ShiftForm(request.POST, instance=shift)
        if form.is_valid():
            obj = form.save(commit=False)
            obj.employee = employee
            obj.corrected_by, obj.corrected_at = request.user, timezone.now()
            try:
                with transaction.atomic():
                    obj.save()
            except IntegrityError:  # a second open shift violates the database constraint
                form.add_error("check_out", _("Bu xodimda allaqachon ochiq smena bor."))
                return render(request, "workhours/shift_form.html", {"form": form, "shift": shift, "employee": employee})
            messages.success(request, _("Yozuv saqlandi."))
            return redirect("workhours:team")
        return render(request, "workhours/shift_form.html", {"form": form, "shift": shift, "employee": employee})
