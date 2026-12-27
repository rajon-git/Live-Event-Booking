from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncJsonWebsocketConsumer
from ticketing.models import Event


class SeatMapConsumer(AsyncJsonWebsocketConsumer):
    async def connect(self):
        user = self.scope.get("user")
        if not user or not user.is_authenticated:
            await self.close(code=4401)
            return

        event_slug = self.scope["url_route"]["kwargs"]["event_slug"]
        event_id = await self.get_event_id(event_slug)
        if event_id is None:
            await self.close(code=4404)
            return

        self.group_name = f"event_{event_id}"
        await self.channel_layer.group_add(self.group_name, self.channel_name)
        await self.accept()

    async def disconnect(self, close_code):
        if hasattr(self, "group_name"):
            await self.channel_layer.group_discard(self.group_name, self.channel_name)

    async def seat_update(self, event):
        await self.send_json({"type": "seat_update", "events": event["events"]})

    @database_sync_to_async
    def get_event_id(self, slug):
        return Event.objects.filter(slug=slug).values_list("id", flat=True).first()
