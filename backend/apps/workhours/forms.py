from django import forms
from django.utils.translation import gettext_lazy as _

from .models import Shift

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
