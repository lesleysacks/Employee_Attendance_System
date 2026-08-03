from django.urls import path

from .views import (
    ClockingPanelView,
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
    path("tokens/<int:pk>/qr/", TokenQRView.as_view(), name="token_qr"),
    path(
        "tokens/<int:pk>/qr-image/",
        TokenQRImageView.as_view(),
        name="token_qr_image",
    ),
]
