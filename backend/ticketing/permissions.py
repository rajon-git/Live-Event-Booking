from rest_framework.permissions import BasePermission
from rest_framework.throttling import UserRateThrottle
from ticketing.models import User


class IsOrganizer(BasePermission):
    def has_permission(self, request, view):
        return bool(
            request.user
            and request.user.is_authenticated
            and request.user.role == User.Role.ORGANIZER
        )


class HoldCreateThrottle(UserRateThrottle):
    scope = "hold_create"
