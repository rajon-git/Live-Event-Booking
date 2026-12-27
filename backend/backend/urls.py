from django.contrib import admin
from django.contrib.staticfiles.urls import staticfiles_urlpatterns
from django.http import JsonResponse
from django.urls import include, path
from ticketing.views import payment_webhook_view

urlpatterns = [
    path("admin/", admin.site.urls),
    path("webhooks/payment", payment_webhook_view),
    path("api/", include("ticketing.urls")),
]

urlpatterns += staticfiles_urlpatterns()
