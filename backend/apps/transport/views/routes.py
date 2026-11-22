from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework import generics, status
from rest_framework.response import Response
from rest_framework.permissions import AllowAny
from rest_framework.views import APIView
from rest_framework.permissions import IsAuthenticated
from django.contrib.auth.models import User
from django.db.models import Count, Exists, OuterRef, Q, Prefetch, Subquery
from django.db.models.functions import Coalesce
from django.db import connection, transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.core.mail import send_mail
from django.conf import settings
from django.core.cache import cache
from datetime import timedelta
import random
import string as _string
import hashlib
import math
from collections import Counter
from decimal import Decimal
from rest_framework.response import Response
from rest_framework import viewsets,permissions
from rest_framework.decorators import action
from rest_framework import serializers
from rest_framework.exceptions import ValidationError
import requests as req_lib
from rest_framework.decorators import api_view, permission_classes
from django.http import HttpResponse
from reportlab.lib.pagesizes import A4
from reportlab.lib import colors
from reportlab.lib.units import cm
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, Image as RLImage
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.enums import TA_CENTER
import io
import os
from concurrent.futures import ThreadPoolExecutor, as_completed
from ..permissions import (
    IsAdmin,
    IsStudent,
    IsAdminOrReadOnly,
    IsStudentCreateOnly
)
from ..models import (
    Contractor,
    BusLocationPing,
    StudentProfile,
    Semester,
    Route,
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
    Challan,
    OTPVerification,
    Incident,
    CrimeRiskZone,
)

from ..serializers import (
    ContractorSerializer,
    ChallanSerializer,
    UserSerializer,
    StudentProfileSerializer,
    SemesterSerializer,
    RouteSerializer,
    StopSerializer,
    RouteStopSerializer,
    BusSerializer,
    DriverSerializer,
    RouteAssignmentSerializer,
    SemesterRegistrationSerializer,
    SeatAllocationSerializer,
    WaitlistSerializer,
    FeeVerificationSerializer,
    ComplaintSerializer,
    RouteChangeRequestSerializer,
    MaintenanceScheduleSerializer,
    NotificationSerializer,
    StudentProfileCreateSerializer,
    TransportRegistrationSerializer,
    BusLocationPingSerializer,
    IncidentSerializer,
    CrimeRiskZoneSerializer,
)

from ..seatallocation import (
    allocate_seat_for_student,
    allocate_seat_on_assignment,
    reassign_seat_on_assignment,
    add_to_waitlist,
    issue_challan,
    pick_route_for_stop,
    release_seat,
    waitlist_summary,
    reindex_waitlist,
    promote_next_from_waitlist,
    SEAT_OFFER_HOURS,
)
from ..crime_risk import _setting_bbox
from ..rbac import get_effective_permissions, is_super_admin, staff_with_module

from .maps import _display_route_geometry, add_stop_etas, attach_boarding
from ..corridor import ROUTE_LINE_VERSION
from ..road_lines import schedule_road_line_build
from ..route_order import order_check
from .. import audit
from ..stop_import import import_stops, parse_file

class ContractorViewSet(viewsets.ModelViewSet):
    queryset = Contractor.objects.all()
    serializer_class = ContractorSerializer
    permission_classes = [IsAdminOrReadOnly]
    pagination_class = None

    def get_queryset(self):
        # Subqueries, not joined Counts: three joins would multiply each other's rows.
        def count(model, **extra):
            rows = model.objects.filter(contractor=OuterRef("pk"), **extra).order_by().values("contractor")
            return Coalesce(Subquery(rows.annotate(n=Count("id")).values("n")), 0)

        return Contractor.objects.annotate(
            bus_count=count(Bus),
            active_bus_count=count(Bus, is_active=True),
            driver_count=count(Driver),
            route_count=count(Route),
        )

    @staticmethod
    def _impact(contractor):
        buses = Bus.objects.filter(contractor=contractor)
        assignments = RouteAssignment.objects.filter(bus__in=buses)
        return {
            "buses": list(buses.order_by("bus_number").values_list("bus_number", flat=True)),
            "assignments": assignments.count(),
            "seat_allocations": SeatAllocation.objects.filter(route_assignment__in=assignments).count(),
            "drivers": Driver.objects.filter(contractor=contractor).count(),
            "routes": Route.objects.filter(contractor=contractor).count(),
        }

    @action(detail=True, methods=["get"], url_path="delete-impact")
    def delete_impact(self, request, pk=None):
        """What deleting this contractor would remove, for the confirm dialog."""
        return Response(self._impact(self.get_object()))

    def destroy(self, request, *args, **kwargs):
        """Delete the contractor and every bus it owns.

        A bus's route assignments and seat allocations go with it (the same cascade
        as deleting one bus on the Buses page). Drivers and routes are kept and only
        lose their contractor, since they hold data that is not the contractor's.
        """
        contractor = self.get_object()
        with transaction.atomic():
            summary = self._impact(contractor)
            Driver.objects.filter(contractor=contractor).update(contractor=None)
            Route.objects.filter(contractor=contractor).update(contractor=None)
            # Per-row delete so audit logging and the seat-release signal still run.
            for bus in Bus.objects.filter(contractor=contractor):
                bus.delete()
            contractor.delete()
        return Response({"deleted": contractor.name, **summary}, status=status.HTTP_200_OK)


# Hashes every column the network map draws, in the database, so a map load costs one
# small query while nothing changed. It reads the rows themselves, so bulk updates and
# management commands that skip model signals still change it. ROW(...)::text keeps
# an empty slot for a NULL, so moving a value between columns changes the hash too.
NETWORK_FINGERPRINT_SQL = """
SELECT md5(coalesce(string_agg(network.line, '|' ORDER BY network.line), ''))
FROM (
    SELECT ROW(r.id, r.name, r.description, r.contractor_id, r.status, md5(r.geometry::text))::text AS line
    FROM {route} r
    WHERE r.is_active AND r.status = 'published'
    UNION ALL
    SELECT ROW(rs.id, rs.route_id, rs.stop_order, rs.morning_eta, rs.evening_eta,
               s.id, s.name, s.address, s.latitude, s.longitude, s.is_campus)::text
    FROM {route_stop} rs
    JOIN {stop} s ON s.id = rs.stop_id AND s.is_active
    JOIN {route} r ON r.id = rs.route_id AND r.is_active AND r.status = 'published'
) AS network
""".format(route=Route._meta.db_table, route_stop=RouteStop._meta.db_table, stop=Stop._meta.db_table)

NETWORK_MAP_CACHE_SECONDS = 24 * 60 * 60


def _etag_matches(request, etag):
    # GZipMiddleware weakens the ETag (W/"..."), and browsers send that form back.
    sent = request.headers.get("If-None-Match", "")
    return any(tag.strip().removeprefix("W/") == etag for tag in sent.split(","))


class RouteViewSet(viewsets.ModelViewSet):
    # RouteSerializer never returns the road line; the map actions read it themselves.
    queryset = Route.objects.order_by("name", "id")

    def get_queryset(self):
        queryset = super().get_queryset()
        return queryset.defer("geometry") if self.action == "list" else queryset
    serializer_class = RouteSerializer
    permission_classes = [IsAdminOrReadOnly] # Admin full access, Students read only

    def _map_route_data(self, route, route_stops=None, fetch=False):
        if route_stops is None:
            route_stops = list(
                RouteStop.objects.filter(route=route, stop__is_active=True)
                .select_related("stop")
                .order_by("stop_order")
            )
        stops = [
            {
                "id": route_stop.stop_id,
                "route_stop_id": route_stop.id,
                "name": route_stop.stop.name,
                "address": route_stop.stop.address,
                "latitude": float(route_stop.stop.latitude),
                "longitude": float(route_stop.stop.longitude),
                "stop_order": route_stop.stop_order,
                "is_campus": route_stop.stop.is_campus,  # drawn as the route's end, never offered as a pickup
                "morning_eta": str(route_stop.morning_eta) if route_stop.morning_eta else None,
                "evening_eta": str(route_stop.evening_eta) if route_stop.evening_eta else None,
            }
            for route_stop in route_stops
            if not (float(route_stop.stop.latitude) == 0 and float(route_stop.stop.longitude) == 0)
        ]
        fallback_geometry = [[stop["longitude"], stop["latitude"]] for stop in stops]
        geometry, geometry_source = _display_route_geometry(route, fallback_geometry, fetch=fetch)
        add_stop_etas(stops, geometry)
        turn_ins = geometry.get("turn_ins", []) if isinstance(geometry, dict) else []
        pickups = [stop for stop in stops if not stop["is_campus"]]
        order_warning = None
        if len(pickups) < len(stops):  # routes ending at campus: is the pickup order sensible?
            campus = next(stop for stop in stops if stop["is_campus"])
            found = order_check([(stop["longitude"], stop["latitude"]) for stop in pickups], (campus["longitude"], campus["latitude"]))
            if found:
                order_warning = {
                    "extra_km": found["extra_km"],
                    "suggested_route_stop_ids": [pickups[i]["route_stop_id"] for i in found["suggested"]],
                }
        geometry = attach_boarding(stops, geometry)
        return {
            "id": route.id,
            "name": route.name,
            "description": route.description,
            "contractor": route.contractor_id,
            "status": route.status,
            "is_active": route.is_active,
            "geometry": geometry,
            "geometry_is_cached": geometry_source in {"stored", "cache"},
            "has_road_line": geometry_source == "stored",
            # stops the bus has to leave the main road for (index into stops)
            "turn_ins": turn_ins,
            # set when another pickup order would be much shorter (straight-line estimate)
            "order_warning": order_warning,
            "stops": stops,
        }

    @action(detail=False, methods=["get"], url_path="map")
    def map(self, request):
        """Compact network payload consumed by the student and admin map views.

        Built once per version of the network and cached under its fingerprint, which
        is also the ETag: a browser that already has this version gets a bodyless 304.
        """
        with connection.cursor() as cursor:
            cursor.execute(NETWORK_FINGERPRINT_SQL)
            fingerprint = cursor.fetchone()[0]
        cache_key = f"routes-map:v{ROUTE_LINE_VERSION}:{fingerprint}"
        network = cache.get(cache_key)
        if network is None:
            routes = list(Route.objects.filter(is_active=True, status="published").order_by("name", "id"))
            stops_by_route = {}
            for route_stop in (
                RouteStop.objects.filter(route__in=routes, stop__is_active=True)
                .select_related("stop").order_by("route_id", "stop_order")
            ):
                stops_by_route.setdefault(route_stop.route_id, []).append(route_stop)
            data = [self._map_route_data(route, stops_by_route.get(route.id, [])) for route in routes]
            network = {
                "routes": data,
                "missing_lines": any(not route["has_road_line"] and len(route["stops"]) >= 2 for route in data),
            }
            cache.set(cache_key, network, NETWORK_MAP_CACHE_SECONDS)
        if network["missing_lines"]:
            schedule_road_line_build(respect_cooldown=True)

        etag = f'"{ROUTE_LINE_VERSION}-{fingerprint}"'
        response = (
            Response(status=status.HTTP_304_NOT_MODIFIED) if _etag_matches(request, etag)
            else Response({"routes": network["routes"]})
        )
        response["ETag"] = etag
        response["Cache-Control"] = "private, no-cache"  # keep a copy, but ask before using it
        return response

    @action(detail=True, methods=["get"], url_path="map-detail")
    def map_detail(self, request, pk=None):
        # One route: worth fetching (and saving) its road line if it has none yet.
        return Response(self._map_route_data(self.get_object(), fetch=True))

    @action(detail=True, methods=["post"], url_path="build-geometry", permission_classes=[IsAdmin])
    def build_geometry(self, request, pk=None):
        """Fetch and save this route's road line. The admin pages call it once per route."""
        data = self._map_route_data(self.get_object(), fetch=True)
        return Response({"id": data["id"], "has_road_line": data["has_road_line"]})

    @action(detail=True, methods=["patch"], url_path="builder", permission_classes=[IsAdmin])
    def builder(self, request, pk=None):
        """Atomically replace a route's ordered stops from the map route builder."""
        route = self.get_object()
        stops_payload = request.data.get("stops")
        if not isinstance(stops_payload, list) or not stops_payload:
            raise ValidationError({"stops": "Add at least one stop before saving the route."})

        stop_ids = []
        normalized = []
        for index, item in enumerate(stops_payload, start=1):
            try:
                stop_id = int(item["stop_id"])
            except (KeyError, TypeError, ValueError):
                raise ValidationError({"stops": f"Stop #{index} is invalid."})
            if stop_id in stop_ids:
                raise ValidationError({"stops": "A stop can only appear once on a route."})
            stop_ids.append(stop_id)
            normalized.append({
                "stop_id": stop_id,
                "stop_order": index,
                "morning_eta": item.get("morning_eta") or None,
                "evening_eta": item.get("evening_eta") or None,
            })

        if Stop.objects.filter(id__in=stop_ids, is_active=True).count() != len(stop_ids):
            raise ValidationError({"stops": "One or more selected stops are inactive or no longer exist."})

        geometry = request.data.get("geometry")
        if geometry is not None and (
            not isinstance(geometry, dict) or geometry.get("type") != "LineString" or not isinstance(geometry.get("coordinates"), list)
        ):
            raise ValidationError({"geometry": "Geometry must be a GeoJSON LineString."})

        with transaction.atomic():
            RouteStop.objects.filter(route=route).delete()
            RouteStop.objects.bulk_create([RouteStop(route=route, **item) for item in normalized])
            route.geometry = geometry
            route.geometry_updated_at = timezone.now() if geometry else None
            if request.data.get("status") in {"draft", "published", "archived"}:
                route.status = request.data["status"]
            route.save(update_fields=["geometry", "geometry_updated_at", "status", "updated_at"])

        return Response(self._map_route_data(route))

    @action(detail=True, methods=["get"])
    def details(self, request, pk=None):

        route = self.get_object()

        assignment = RouteAssignment.objects.filter(
            route=route,
            is_active=True
        ).select_related("bus", "driver").first()

        if not assignment:
            return Response({"message": "No assignment yet"})

        data = {
            "route": route.name,
            "bus": assignment.bus.bus_number,
            "driver": assignment.driver.name,
            "capacity": assignment.bus.capacity
        }

        return Response(data)

    @action(detail=True, methods=["get"], permission_classes=[IsAdmin])
    def overview(self, request, pk=None):
        """
        Full admin view of a single route: its stops, the bus + driver currently
        assigned to it, and every student registered on it this semester
        (Approved / Pending / payment_submitted / Rejected alike).
        """
        route = self.get_object()

        # ── Semester ────────────────────────────────────────────────────────
        # Prefer the active semester; fall back to the most recent one so the
        # page still renders something useful between semesters.
        semester = Semester.objects.filter(is_active=True).first()
        if semester is None:
            semester = Semester.objects.order_by("-year", "-start_date").first()

        # ── Bus + driver ────────────────────────────────────────────────────
        assignment_qs = RouteAssignment.objects.filter(
            route=route, is_active=True
        ).select_related("bus", "driver", "semester")

        assignment = None
        if semester is not None:
            assignment = assignment_qs.filter(semester=semester).first()
        if assignment is None:
            assignment = assignment_qs.order_by("-created_at").first()

        assignment_data = None
        if assignment:
            bus, driver = assignment.bus, assignment.driver
            assignment_data = {
                "id": assignment.id,
                "semester": str(assignment.semester),
                "bus": {
                    "id": bus.id,
                    "bus_number": bus.bus_number,
                    "model": bus.model,
                    "capacity": bus.capacity,
                    "is_active": bus.is_active,
                    "is_off_route": bus.is_off_route,
                },
                "driver": {
                    "id": driver.id,
                    "name": driver.name,
                    "phone": driver.phone,
                    "cnic": driver.cnic,
                    "license_no": driver.license_no,
                    "address": driver.address,
                    "is_available": driver.is_available,
                },
            }

        # ── Stops ───────────────────────────────────────────────────────────
        stops = [
            {
                "id": rs.id,
                "stop_order": rs.stop_order,
                "name": rs.stop.name,
                "address": rs.stop.address,
                "morning_eta": rs.morning_eta,
                "evening_eta": rs.evening_eta,
            }
            for rs in RouteStop.objects.filter(route=route)
            .select_related("stop")
            .order_by("stop_order")
        ]

        # ── Registered students ─────────────────────────────────────────────
        # TransportRegistration is the master record: it is the only one that
        # reliably carries Pending / Rejected rows.
        reg_qs = TransportRegistration.objects.filter(route=route)
        if semester is not None:
            reg_qs = reg_qs.filter(semester=semester)
        # Newest first, so the loop below keeps each student's latest registration.
        # Re-registering after a cancel creates a new row; the cancelled one stays
        # in the database as history but is not shown next to the live one.
        reg_qs = reg_qs.select_related("student__user", "stop").order_by(
            "-created_at", "-id"
        )
        INACTIVE = ("Cancelled", "Rejected")

        # Seat numbers live on SeatAllocation -> SemesterRegistration, so build
        # a {student_id: seat_number} map in one query instead of per row.
        seat_map = {}
        if semester is not None:
            seat_map = dict(
                SeatAllocation.objects.filter(
                    registration__route=route,
                    registration__semester=semester,
                ).values_list("registration__student_id", "seat_number")
            )

        # Payment status is DERIVED, not read from TransportRegistration.is_paid.
        # That flag is only written by the manual seat-assign action, so students
        # who paid via challan/Stripe or were cleared by an admin fee verification
        # keep is_paid=False and would render as UNPAID. The truth lives on the
        # Challan and on FeeVerification, so read through to those instead.
        paid_registration_ids = set(
            Challan.objects.filter(
                registration__route=route, status="paid"
            ).values_list("registration_id", flat=True)
        )
        verified_fee_student_ids = set()
        if semester is not None:
            verified_fee_student_ids = set(
                FeeVerification.objects.filter(
                    semester=semester, is_verified=True
                ).values_list("student_id", flat=True)
            )

        students = []
        seen_students = set()
        for reg in reg_qs:
            if reg.student_id in seen_students:
                continue  # an older registration of a student already listed
            seen_students.add(reg.student_id)
            profile = reg.student
            user = profile.user
            full_name = f"{user.first_name} {user.last_name}".strip() or user.username
            is_paid = (
                reg.id in paid_registration_ids
                or profile.id in verified_fee_student_ids
                or reg.is_paid
            )
            students.append({
                "registration_id": reg.id,
                "student_id": profile.id,
                "roll_number": profile.roll_number,
                "name": full_name,
                "email": user.email,
                "department": profile.department,
                "batch": profile.batch,
                "phone": profile.phone,
                "stop": reg.stop.name if reg.stop else None,
                "status": reg.status,
                "is_paid": is_paid,
                "fee_amount": reg.fee_amount,
                # A cancelled/rejected registration holds no seat, whatever the
                # student-level seat lookup says.
                "seat_number": None if reg.status in INACTIVE else seat_map.get(profile.id),
                "registered_at": reg.created_at,
            })
        students.sort(key=lambda s: ((s["roll_number"] or "").lower(), s["name"].lower()))

        # ── Stats ───────────────────────────────────────────────────────────
        capacity = assignment_data["bus"]["capacity"] if assignment_data else None
        approved = sum(1 for s in students if s["status"] == "Approved")
        # Everyone on the way to Approved: a held seat or a queue place is pending too.
        pending = sum(
            1 for s in students
            if s["status"] in ("Pending", "payment_submitted", "Seat Held", "Waitlisted")
        )
        rejected = sum(1 for s in students if s["status"] == "Rejected")
        # Seats physically taken on this bus, held ones included.
        seats_taken = (
            SeatAllocation.objects.filter(route_assignment_id=assignment.id).count()
            if assignment else 0
        )

        return Response({
            "route": {
                "id": route.id,
                "name": route.name,
                "description": route.description,
                "is_active": route.is_active,
            },
            "semester": str(semester) if semester else None,
            "assignment": assignment_data,
            "stops": stops,
            "students": students,
            "stats": {
                "capacity": capacity,
                "registered": sum(1 for s in students if s["status"] != "Cancelled"),
                "approved": approved,
                "pending": pending,
                "rejected": rejected,
                "paid": sum(1 for s in students if s["is_paid"]),
                "seats_left": max(capacity - seats_taken, 0) if capacity is not None else None,
            },
        })


class StopViewSet(viewsets.ModelViewSet):
    queryset = Stop.objects.all()
    serializer_class = StopSerializer
    permission_classes = [IsAdminOrReadOnly] # Admin full access, Students read only

    @action(detail=False, methods=["post"], url_path="import", permission_classes=[IsAdmin])
    def import_file(self, request):
        """Bulk-create stops from an uploaded CSV/JSON file; duplicates are skipped and reported."""
        upload = request.FILES.get("file")
        if not upload:
            raise ValidationError({"file": "Choose a CSV or JSON file."})
        if not upload.name.lower().endswith((".csv", ".json")):
            raise ValidationError({"file": "Only .csv or .json files are supported."})
        if upload.size > 2 * 1024 * 1024:
            raise ValidationError({"file": "The file must be smaller than 2 MB."})
        try:
            rows, first_row = parse_file(upload.name, upload.read())
            report = import_stops(rows, first_row)
        except ValueError as exc:
            raise ValidationError({"file": str(exc)})

        audit.write_log(
            action="create",
            module="routes",
            model_name="stop",
            description=(
                f"Imported stops from {upload.name}: {len(report['created'])} created, "
                f"{len(report['skipped'])} skipped, {len(report['invalid'])} invalid."
            ),
        )
        return Response(report, status=status.HTTP_201_CREATED)


class RouteStopViewSet(viewsets.ModelViewSet):
    queryset = RouteStop.objects.all()
    serializer_class = RouteStopSerializer
    permission_classes = [IsAdminOrReadOnly] # Admin full access, Students read only

    def get_queryset(self):
        # Route, stop and each route's active assignment come with the rows (3 queries in
        # all) instead of 7 per row; the route's road line is never shown here.
        active = RouteAssignment.objects.filter(is_active=True).select_related("bus", "driver").order_by("id")
        return (
            RouteStop.objects.select_related("route", "stop")
            .defer("route__geometry")
            .prefetch_related(Prefetch("route__routeassignment_set", queryset=active, to_attr="active_assignments"))
        )


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def eligible_route_stops(request):
    """Selectable route-stop pairs for the map-first registration flow."""
    semester_id = request.query_params.get("semester")
    semester = None
    if semester_id:
        semester = Semester.objects.filter(pk=semester_id).first()
    else:
        semester = Semester.objects.filter(is_active=True).first()

    if not semester:
        return Response({"detail": "No active semester found."}, status=status.HTTP_404_NOT_FOUND)
    if not semester.accepts_registrations:
        detail = (
            "The registration deadline for this semester has passed."
            if semester.deadline_passed
            else "Registration is not open for this semester."
        )
        return Response({"detail": detail}, status=status.HTTP_400_BAD_REQUEST)

    active_assignment_routes = RouteAssignment.objects.filter(
        semester=semester, is_active=True, route__is_active=True
    ).values_list("route_id", flat=True)
    route_stops = list(
        RouteStop.objects.filter(
            route_id__in=active_assignment_routes,
            route__status="published",
            stop__is_active=True,
        )
        .select_related("route", "stop")
        # Joined, each route's road line would arrive once per stop (~1.4 MB); it is
        # fetched once per route below instead.
        .defer("route__geometry")
        .order_by("route__name", "stop_order")
    )
    stops_by_route = {}
    for route_stop in route_stops:
        if float(route_stop.stop.latitude) != 0 or float(route_stop.stop.longitude) != 0:
            stops_by_route.setdefault(route_stop.route_id, []).append(route_stop)
    lines = dict(Route.objects.filter(id__in=stops_by_route).values_list("id", "geometry"))
    for route_id, stops in stops_by_route.items():
        stops[0].route.geometry = lines.get(route_id)
    route_geometries = {
        route_id: _display_route_geometry(
            stops[0].route,
            [[float(stop.stop.longitude), float(stop.stop.latitude)] for stop in stops],
        )[0]
        for route_id, stops in stops_by_route.items()
    }
    route_stop_rows = [
        {
            "id": route_stop.id,
            "route_id": route_stop.route_id,
            "route_name": route_stop.route.name,
            "route_description": route_stop.route.description,
            "stop_id": route_stop.stop_id,
            "stop_name": route_stop.stop.name,
            "address": route_stop.stop.address,
            "latitude": float(route_stop.stop.latitude),
            "longitude": float(route_stop.stop.longitude),
            "stop_order": route_stop.stop_order,
            "is_campus": route_stop.stop.is_campus,  # drawn as the route's end, never offered as a pickup
            "morning_eta": str(route_stop.morning_eta) if route_stop.morning_eta else None,
            "evening_eta": str(route_stop.evening_eta) if route_stop.evening_eta else None,
        }
        for route_stop in route_stops
        if not (float(route_stop.stop.latitude) == 0 and float(route_stop.stop.longitude) == 0)
    ]
    for route_id, geometry in list(route_geometries.items()):
        rows = [row for row in route_stop_rows if row["route_id"] == route_id]
        add_stop_etas(rows, geometry)
        route_geometries[route_id] = attach_boarding(rows, geometry)
    return Response({
        "semester": {"id": semester.id, "name": semester.name},
        "route_geometries": route_geometries,
        "route_stops": route_stop_rows,
    })
