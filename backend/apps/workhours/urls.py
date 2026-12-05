from django.urls import path

from .views import EvidencePhotoView, NoticeView, ScheduleView, ShiftEditView, TeamView, TimesheetView, TodayView

app_name = "workhours"

urlpatterns = [
    path("", TodayView.as_view(), name="today"),
    path("notice/", NoticeView.as_view(), name="notice"),
    path("schedule/", ScheduleView.as_view(), name="schedule"),
    path("photo/<uuid:pk>/<str:which>/", EvidencePhotoView.as_view(), name="photo"),
    path("team/", TeamView.as_view(), name="team"),
    path("timesheet/", TimesheetView.as_view(), name="timesheet"),
    path("shift/new/", ShiftEditView.as_view(), name="shift_new"),
    path("shift/<uuid:pk>/edit/", ShiftEditView.as_view(), name="shift_edit"),
]
