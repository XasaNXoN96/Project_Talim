from django import forms
from django.utils.translation import gettext_lazy as _

from .models import Shift, WorkSchedule

DT = "%Y-%m-%dT%H:%M"


class ShiftForm(forms.ModelForm):
    class Meta:
        model = Shift
        fields = ["check_in", "check_out", "note", "correction_reason"]
        widgets = {
            "check_in": forms.DateTimeInput(attrs={"class": "input", "type": "datetime-local"}, format=DT),
            "check_out": forms.DateTimeInput(attrs={"class": "input", "type": "datetime-local"}, format=DT),
            "note": forms.TextInput(attrs={"class": "input"}),
            "correction_reason": forms.TextInput(attrs={"class": "input"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for f in ("check_in", "check_out"):
            self.fields[f].input_formats = [DT, "%Y-%m-%dT%H:%M:%S"]
        self.fields["correction_reason"].required = True
        self.fields["correction_reason"].label = _("Tuzatish sababi (majburiy)")

    def clean(self):
        data = super().clean()
        a, b = data.get("check_in"), data.get("check_out")
        if a and b and b < a:
            self.add_error("check_out", _("Ketish vaqti kelish vaqtidan oldin bo‘lishi mumkin emas."))
        if a and b and (b - a).total_seconds() > 24 * 3600:
            self.add_error("check_out", _("Bitta smena 24 soatdan oshmasligi kerak."))
        return data


class ScheduleForm(forms.ModelForm):
    class Meta:
        model = WorkSchedule
        fields = ["start_time", "end_time", "grace_minutes", "zone_lat", "zone_lng", "zone_radius_m", "require_photo", "require_location", "retention_days"]
        widgets = {"start_time": forms.TimeInput(attrs={"class": "input", "type": "time"}, format="%H:%M"), "end_time": forms.TimeInput(attrs={"class": "input", "type": "time"}, format="%H:%M")}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for f in self.fields.values():
            if not isinstance(f.widget, (forms.CheckboxInput, forms.TimeInput)):
                f.widget.attrs.setdefault("class", "input")

    def clean(self):
        d = super().clean()
        if d.get("start_time") and d.get("end_time") and d["end_time"] <= d["start_time"]:
            self.add_error("end_time", _("Ish tugashi boshlanishidan keyin bo‘lishi kerak."))
        lat, lng = d.get("zone_lat"), d.get("zone_lng")
        if (lat is None) != (lng is None):
            self.add_error("zone_lng", _("Kenglik va uzunlikni birga kiriting."))
        if lat is not None and not (-90 <= lat <= 90) or lng is not None and not (-180 <= lng <= 180):
            self.add_error("zone_lat", _("Koordinatalar noto‘g‘ri."))
        if d.get("retention_days") is not None and not (7 <= d["retention_days"] <= 365):
            self.add_error("retention_days", _("Saqlash muddati 7 dan 365 kungacha bo‘lsin."))
        return d
