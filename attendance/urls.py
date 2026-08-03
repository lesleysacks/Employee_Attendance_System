from django.urls import path

from .views import (
    AttendanceActionView,
    ClockingPanelView,
    ClockOutConfirmationView,
    EmployeeAttendanceHistoryView,
    EmployeeVerifyView,
    FactoryEntryView,
    TokenQRImageView,
    TokenQRView,
)

app_name = "attendance"

urlpatterns = [
    path("entry/<uuid:token>/", FactoryEntryView.as_view(), name="entry"),
    path("verify/<uuid:token>/", EmployeeVerifyView.as_view(), name="verify"),
    path("clocking/", ClockingPanelView.as_view(), name="clocking"),
    path(
        "clocking/confirmation/",
        ClockOutConfirmationView.as_view(),
        name="clock_out_confirmation",
    ),
    path(
        "action/<str:action>/",
        AttendanceActionView.as_view(),
        name="action",
    ),
    path(
        "employees/<int:pk>/history/",
        EmployeeAttendanceHistoryView.as_view(),
        name="employee_history",
    ),
    path("tokens/<int:pk>/qr/", TokenQRView.as_view(), name="token_qr"),
    path(
        "tokens/<int:pk>/qr-image/",
        TokenQRImageView.as_view(),
        name="token_qr_image",
    ),
]
