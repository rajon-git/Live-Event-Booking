from django.urls import path
from ticketing import reports, views

urlpatterns = [
    path("auth/login", views.auth_login),
    path("auth/refresh", views.auth_refresh),
    path("auth/logout", views.auth_logout),
    path("auth/me", views.auth_me),
    path("events/<slug:event_slug>/seat-map", views.event_seat_map),
    path("events/<slug:event_slug>/price-preview", views.price_preview),
    path("holds", views.holds_create),
    path("bookings", views.my_bookings_list),
    path("bookings/<uuid:booking_id>", views.booking_detail),
    path("bookings/<uuid:booking_id>/cancel", views.booking_cancel),
    path("gateway/<uuid:booking_id>/pay", views.fake_gateway_action),
    path("organizer/events", reports.organizer_events_list),
    path("organizer/events/<slug:event_slug>/reports/daily", reports.report_daily_revenue),
    path("organizer/events/<slug:event_slug>/reports/occupancy", reports.report_section_occupancy),
    path("organizer/events/<slug:event_slug>/reports/bookings", reports.report_bookings_list),
]
