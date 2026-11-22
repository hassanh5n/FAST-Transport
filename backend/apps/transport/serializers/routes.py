import re
from rest_framework import serializers
from django.contrib.auth.models import User, Group
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.utils import timezone
from ..models import (
    Contractor,
    Challan,
    StudentProfile,
    Semester,
    Route,
    RoutePlan,
    Stop,
    RouteStop,
    Bus,
    Driver,
    RouteAssignment,
    SemesterRegistration,
    SeatAllocation,
    Waitlist,
    FeeVerification,
    Complaint,
    RouteChangeRequest,
    MaintenanceSchedule,
    Notification,
    TransportRegistration,
    BusLocationPing,
    Incident,
    CrimeRiskZone,
)

class CrimeRiskZoneSerializer(serializers.ModelSerializer):
    """Public, aggregated representation; raw external crime events stay server-side."""

    class Meta:
        model = CrimeRiskZone
        fields = [
            "zone_id", "geometry", "current_score", "current_level",
            "confidence", "source_updated_at", "algorithm_version",
        ]


class ContractorSerializer(serializers.ModelSerializer):
    # Counts come from ContractorViewSet's annotations. A row that was just created
    # or saved has not been read back through them, so it reports 0 until the next list.
    bus_count = serializers.SerializerMethodField()
    active_bus_count = serializers.SerializerMethodField()
    driver_count = serializers.SerializerMethodField()
    route_count = serializers.SerializerMethodField()

    class Meta:
        model = Contractor
        fields = ["id", "name", "phone", "bus_count", "active_bus_count", "driver_count", "route_count"]

    def get_bus_count(self, obj):
        return getattr(obj, "bus_count", 0)

    def get_active_bus_count(self, obj):
        return getattr(obj, "active_bus_count", 0)

    def get_driver_count(self, obj):
        return getattr(obj, "driver_count", 0)

    def get_route_count(self, obj):
        return getattr(obj, "route_count", 0)

    def validate_name(self, value):
        value = value.strip()
        if not value:
            raise serializers.ValidationError("Name is required.")
        clash = Contractor.objects.filter(name__iexact=value)
        if self.instance:
            clash = clash.exclude(pk=self.instance.pk)
        if clash.exists():
            raise serializers.ValidationError("A contractor with this name already exists.")
        return value

    def validate_phone(self, value):
        value = (value or "").strip()
        if value and not re.fullmatch(r"\+?[0-9][0-9 \-]{6,18}", value):
            raise serializers.ValidationError("Enter a valid phone number, e.g. 0300-1234567 or +92 300 1234567.")
        return value


class RouteSerializer(serializers.ModelSerializer):
    class Meta:
        model = Route
        fields = '__all__'
        read_only_fields = ['created_at', 'updated_at']
        # The road line (~4 KB a route) is drawn from /routes/map/ and /map-detail/; leaving
        # it out here keeps route lists, assignments and registrations small, and lets their
        # queries skip loading it with .defer("route__geometry").
        extra_kwargs = {"geometry": {"write_only": True}}


class StopSerializer(serializers.ModelSerializer):
    class Meta:
        model = Stop
        fields = '__all__'
        read_only_fields = ['created_at']

    def validate(self, attrs):
        """Reject unusable active stop coordinates while preserving old inactive data."""
        latitude = attrs.get("latitude", getattr(self.instance, "latitude", None))
        longitude = attrs.get("longitude", getattr(self.instance, "longitude", None))
        is_active = attrs.get("is_active", getattr(self.instance, "is_active", True))

        if not is_active:
            return attrs
        if latitude is None or longitude is None:
            raise serializers.ValidationError("Active stops require latitude and longitude.")
        if not (-90 <= float(latitude) <= 90):
            raise serializers.ValidationError({"latitude": "Latitude must be between -90 and 90."})
        if not (-180 <= float(longitude) <= 180):
            raise serializers.ValidationError({"longitude": "Longitude must be between -180 and 180."})
        if float(latitude) == 0 and float(longitude) == 0:
            raise serializers.ValidationError("0,0 is not a valid active pickup stop.")
        return attrs


class RoutePlanSerializer(serializers.ModelSerializer):
    """List/rename shape. The routes themselves come from route_plans.plan_snapshot()."""
    route_count = serializers.SerializerMethodField()
    stop_count = serializers.SerializerMethodField()
    fingerprint = serializers.SerializerMethodField()

    class Meta:
        model = RoutePlan
        fields = [
            "id", "name", "description", "is_active", "activated_at",
            "created_at", "updated_at", "route_count", "stop_count", "fingerprint",
        ]
        read_only_fields = ["is_active", "activated_at", "created_at", "updated_at"]

    def _summary(self, obj):
        from ..route_plans import counts, fingerprint, plan_snapshot
        if not hasattr(obj, "_plan_summary"):
            snapshot = plan_snapshot(obj)
            obj._plan_summary = {**counts(snapshot), "fingerprint": fingerprint(snapshot)}
        return obj._plan_summary

    def get_route_count(self, obj):
        return self._summary(obj)["route_count"]

    def get_stop_count(self, obj):
        return self._summary(obj)["stop_count"]

    def get_fingerprint(self, obj):
        return self._summary(obj)["fingerprint"]


class RouteStopSerializer(serializers.ModelSerializer):
    route_name = serializers.CharField(source="route.name", read_only=True)
    stop_name = serializers.CharField(source="stop.name", read_only=True)

    route = serializers.PrimaryKeyRelatedField(queryset=Route.objects.all())
    stop = serializers.PrimaryKeyRelatedField(queryset=Stop.objects.all())
    bus_number = serializers.SerializerMethodField()
    driver_name = serializers.SerializerMethodField()
    driver_id = serializers.SerializerMethodField()

    class Meta:
        model = RouteStop
        fields = [
            "id",
            "route",
            "stop",
            "stop_order",
            "morning_eta",
            "evening_eta",
            "route_name",
            "stop_name",
            "bus_number",
            "driver_name",
            "driver_id",
        ]

    @staticmethod
    def _assignment(obj):
        """The route's first active assignment. RouteStopViewSet prefetches these, so a
        list costs no query per row; a lone route stop falls back to one query."""
        route = obj.route
        if hasattr(route, "active_assignments"):
            return route.active_assignments[0] if route.active_assignments else None
        return route.routeassignment_set.filter(is_active=True).select_related("bus", "driver").order_by("id").first()

    def get_bus_number(self, obj):
        assignment = self._assignment(obj)
        return assignment.bus.bus_number if assignment and assignment.bus else None

    def get_driver_name(self, obj):
        assignment = self._assignment(obj)
        return assignment.driver.name if assignment and assignment.driver else None

    def get_driver_id(self, obj):
        assignment = self._assignment(obj)
        return assignment.driver.id if assignment and assignment.driver else None
