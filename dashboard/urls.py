from django.urls import path

from .views import (
    DailyRegisterCSVView,
    DailyRegisterView,
    DashboardView,
    SessionDetailView,
)

app_name = "dashboard"

urlpatterns = [
    path("", DashboardView.as_view(), name="home"),
    path("dashboard/register/", DailyRegisterView.as_view(), name="register"),
    path(
        "dashboard/register/export.csv",
        DailyRegisterCSVView.as_view(),
        name="register_export",
    ),
    path(
        "dashboard/sessions/<int:pk>/",
        SessionDetailView.as_view(),
        name="session_detail",
    ),
]
