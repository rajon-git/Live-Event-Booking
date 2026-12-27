from django.contrib import admin
from ticketing.models import Booking, Event, Promotion, Seat, Section, User, Venue

admin.site.register(User)
admin.site.register(Venue)
admin.site.register(Event)
admin.site.register(Section)
admin.site.register(Seat)
admin.site.register(Promotion)
admin.site.register(Booking)
