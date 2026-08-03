from django.urls import path

from .views import (
    EmployeeCreateView,
    EmployeeDetailView,
    EmployeeListView,
    EmployeePinResetView,
    EmployeeStatusView,
    EmployeeUpdateView,
)

app_name = "employees"

urlpatterns = [
    path("", EmployeeListView.as_view(), name="list"),
    path("add/", EmployeeCreateView.as_view(), name="add"),
    path("<int:pk>/", EmployeeDetailView.as_view(), name="detail"),
    path("<int:pk>/edit/", EmployeeUpdateView.as_view(), name="edit"),
    path(
        "<int:pk>/deactivate/",
        EmployeeStatusView.as_view(target_is_active=False),
        name="deactivate",
    ),
    path(
        "<int:pk>/activate/",
        EmployeeStatusView.as_view(target_is_active=True),
        name="activate",
    ),
    path(
        "<int:pk>/reset-pin/",
        EmployeePinResetView.as_view(),
        name="reset_pin",
    ),
]
