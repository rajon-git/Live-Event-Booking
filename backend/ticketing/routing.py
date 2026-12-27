from django.urls import path
from ticketing.consumers import SeatMapConsumer

websocket_urlpatterns = [
    path("ws/events/<slug:event_slug>/seats/", SeatMapConsumer.as_asgi()),
]
