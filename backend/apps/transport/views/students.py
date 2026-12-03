from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework import generics, status
from rest_framework.response import Response
from rest_framework.permissions import AllowAny
from rest_framework.views import APIView
from rest_framework.permissions import IsAuthenticated
from django.contrib.auth.models import User
from django.db.models import Count, Exists, OuterRef, Q, Prefetch
from django.db import transaction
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
    ChallanSerializer,
    UserSerializer,
    StudentProfileSerializer,
    StudentProfileWithStatusSerializer,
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
from .. import audit, semester_admin
from ..rbac import get_effective_permissions, is_super_admin, staff_with_module
from ..transport_status import classify, filter_by_transport_status, registration_status_subquery

class StudentProfileViewSet(viewsets.ModelViewSet):
    queryset = StudentProfile.objects.all()
    serializer_class = StudentProfileWithStatusSerializer
    permission_classes = [IsStudentCreateOnly] #Students create, Admin full accces

    def get_queryset(self):
        user = self.request.user
        # Scope on staff status, not group membership: drivers and group-less
        # users must only ever see their own profile.
        # transport_status rides along as a subquery, evaluated only for the rows on
        # the page; ordered so pages are stable.
        profiles = StudentProfile.objects.select_related("user").annotate(
            current_registration_status=registration_status_subquery(student_id=OuterRef("pk"))
        ).order_by("id")
        if user.is_staff:
            # ?transport_status=none|applying|registered, filtered in the database so
            # it covers every student, not just the first page.
            return filter_by_transport_status(
                profiles, self.request.query_params.get("transport_status"), "current_registration_status"
            )
        return profiles.filter(user=user)


class SemesterCopyInput(serializers.Serializer):
    source = serializers.IntegerField(min_value=1, required=False)
    source_ids = serializers.ListField(
        child=serializers.IntegerField(min_value=1), required=False, allow_empty=False,
    )


class SemesterViewSet(viewsets.ModelViewSet):
    queryset = Semester.objects.order_by("id")
    serializer_class = SemesterSerializer
    permission_classes = [IsAdminOrReadOnly]

    def _source(self, target, source_id=None):
        if source_id is not None:
            source = Semester.objects.filter(pk=source_id, start_date__lt=target.start_date).first()
            if source is None:
                raise ValidationError({"source": "Choose an earlier semester to copy from."})
            return source
        return semester_admin.previous_semester(target)

    @action(detail=True, methods=["get"], url_path="setup", permission_classes=[IsAdmin])
    def setup(self, request, pk=None):
        """What the new-semester setup step needs: what to copy from, and what is missing."""
        semester = self.get_object()
        source = semester_admin.previous_semester(semester)
        other = semester_admin.other_running_semester(semester)
        return Response({
            "semester": {"id": semester.id, "name": str(semester), "is_active": semester.is_active,
                         "registration_open": semester.registration_open},
            "previous": {"id": source.id, "name": str(source)} if source else None,
            "other_running": {"id": other.id, "name": str(other), "end_date": other.end_date} if other else None,
            "assignments": RouteAssignment.objects.filter(semester=semester, is_active=True).count(),
            "routes_without_bus": [{"id": r.id, "name": r.name} for r in semester_admin.routes_without_bus(semester)],
        })

    @action(detail=True, methods=["post"], url_path="defer-setup", permission_classes=[IsAdmin])
    def defer_setup(self, request, pk=None):
        try:
            visible = semester_admin.defer_bus_setup(self.get_object().pk)
        except semester_admin.SemesterAdminError as exc:
            return Response({"detail": str(exc)}, status=400)
        return Response({"show_bus_setup": visible})

    @action(detail=True, methods=["get"], url_path="copy-plan", permission_classes=[IsAdmin])
    def copy_plan(self, request, pk=None):
        target = self.get_object()
        inputs = SemesterCopyInput(data=request.query_params)
        inputs.is_valid(raise_exception=True)
        source = self._source(target, inputs.validated_data.get("source"))
        if source is None:
            return Response({"detail": "There is no earlier semester with buses to copy."}, status=400)
        return Response(semester_admin.copy_plan(source, target))

    @action(detail=True, methods=["post"], url_path="copy-assignments", permission_classes=[IsAdmin])
    def copy_assignments(self, request, pk=None):
        """Body: {source: id, source_ids: [assignment ids]}; source_ids omitted copies every valid row."""
        target = self.get_object()
        data = request.data
        if "source" in request.query_params and isinstance(data, dict):
            data = data.copy()
            data["source"] = request.query_params["source"]
        inputs = SemesterCopyInput(data=data)
        inputs.is_valid(raise_exception=True)
        source = self._source(target, inputs.validated_data.get("source"))
        if source is None:
            return Response({"detail": "There is no earlier semester with buses to copy."}, status=400)
        try:
            created = semester_admin.copy_assignments(source, target, inputs.validated_data.get("source_ids"))
        except semester_admin.SemesterAdminError as exc:
            return Response({"detail": str(exc)}, status=400)
        return Response({
            "created": len(created),
            "routes_without_bus": [{"id": r.id, "name": r.name} for r in semester_admin.routes_without_bus(target)],
        }, status=201)

    @action(detail=True, methods=["get"], url_path="history", permission_classes=[IsAdmin])
    def history(self, request, pk=None):
        return Response(semester_admin.history(self.get_object()))

    @action(detail=True, methods=["get"], url_path="export", permission_classes=[IsAdmin])
    def export(self, request, pk=None):
        semester = self.get_object()
        content = semester_admin.export_xlsx(semester)
        filename = "".join(ch if ch.isalnum() else "_" for ch in str(semester)).strip("_") or "semester"
        response = HttpResponse(
            content,
            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
        response["Content-Disposition"] = f'attachment; filename="{filename}_transport.xlsx"'
        return response

    @action(detail=True, methods=["post"], url_path="seat-student", permission_classes=[IsAdmin])
    def seat_student(self, request, pk=None):
        """Body: {registration_id}. Seat a student the history lists without a seat
        (see semester_admin.seat_student)."""
        try:
            result = semester_admin.seat_student(self.get_object(), request.data.get("registration_id"))
        except semester_admin.SemesterAdminError as exc:
            return Response({"detail": str(exc)}, status=400)
        except (TypeError, ValueError):
            return Response({"detail": "registration_id is required."}, status=400)
        return Response(result)

    @action(detail=True, methods=["get"], url_path="delete-preview", permission_classes=[IsAdmin])
    def delete_preview(self, request, pk=None):
        return Response(semester_admin.delete_summary(self.get_object()))

    def destroy(self, request, *args, **kwargs):
        """Only ended or never-started semesters, and only with the name typed back:
        DELETE /api/semesters/<id>/?confirm=<semester name>."""
        semester = self.get_object()
        confirm = request.query_params.get("confirm") or request.data.get("confirm")
        ctx = audit.current()
        name = str(semester)
        try:
            # One summary log entry instead of one per deleted row.
            with audit.suspended():
                summary = semester_admin.delete_semester(semester, confirm)
        except semester_admin.SemesterAdminError as exc:
            return Response({"detail": str(exc)}, status=400)
        counts = ", ".join(f"{v} {k.replace('_', ' ')}" for k, v in summary["counts"].items() if v)
        audit.write_log(
            action="delete", module="semesters", model_name="Semester",
            object_id=kwargs.get("pk"), object_repr=name,
            description=f"Deleted semester {name} and its data: {counts or 'nothing else'}.",
            ctx=ctx,
        )
        return Response(status=status.HTTP_204_NO_CONTENT)


class SemesterRegistrationViewSet(viewsets.ModelViewSet):
    queryset = SemesterRegistration.objects.all()
    serializer_class = SemesterRegistrationSerializer
    permission_classes = [IsStudentCreateOnly] # Students create, Admin full access

    def get_queryset(self):
        user = self.request.user
        registrations = SemesterRegistration.objects.select_related(
            "student__user", "semester", "route", "stop",
        ).defer("route__geometry")  # never returned (RouteSerializer)
        if user.is_staff:
            return registrations.all()
        return registrations.filter(student__user=user)


@api_view(['GET'])
@permission_classes([IsAdmin])
def students_list(request):
    students = StudentProfile.objects.select_related("user").annotate(
        current_registration_status=registration_status_subquery(student_id=OuterRef("pk"))
    )

    data = []
    for s in students:
        data.append({
            "id": s.id,
            "username": s.user.username,
            "email": s.user.email,
            "roll_number": s.roll_number,
            "department": s.department,
            "batch": s.batch,
            "phone": s.phone,
            "transport_status": classify(s.current_registration_status),
            "registration_status": s.current_registration_status,
        })

    return Response(data)


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def download_transport_card(request):
    """The rider's printable transport card for the active semester (see transport_card.py)."""
    from ..seatallocation import payment_settled
    from ..transport_card import CardData, build_transport_card_pdf

    profile = StudentProfile.objects.select_related("user").filter(user=request.user).first()
    if not profile:
        return Response({"detail": "Student profile not found"}, status=404)

    active_semester = Semester.objects.filter(is_active=True).first()
    if not active_semester:
        return Response({"detail": "No active semester"}, status=404)

    registration = SemesterRegistration.objects.filter(
        student=profile, semester=active_semester,
    ).select_related("route", "stop").first()
    seat_obj = None
    if registration:
        seat_obj = SeatAllocation.objects.select_related("route_assignment__bus").filter(
            registration=registration
        ).first()

    # The card is proof of a paid seat, so it is only issued for one.
    if not (seat_obj and payment_settled(registration)):
        return Response(
            {"detail": "Your transport card is available once your seat is allocated and your fee is paid."},
            status=403,
        )

    route, stop = registration.route, registration.stop
    seat_number = seat_obj.seat_number
    bus_number = seat_obj.route_assignment.bus.bus_number

    # Pickup and drop-off times at this rider's own stop, as the route map shows them.
    morning_eta, evening_eta = _stop_times(route, stop)

    valid_until = ""
    if active_semester.end_date and active_semester.end_date > active_semester.start_date:
        valid_until = active_semester.end_date.strftime("%d %b %Y").lstrip("0")

    portal = (getattr(settings, "EMAIL_PORTAL_URL", "") or "").replace("https://", "").replace("http://", "").rstrip("/")
    now = timezone.localtime()
    data = CardData(
        name=profile.user.get_full_name() or profile.user.username,
        user_type=profile.get_user_type_display(),
        id_value=profile.roll_number or "",
        department=profile.department,
        batch=profile.batch,
        semester=str(active_semester),
        valid_until=valid_until,
        route=route.name if route else "",
        stop=stop.name if stop else "",
        bus=bus_number or "",
        seat=str(seat_number) if seat_number else "",
        morning_eta=morning_eta,
        evening_eta=evening_eta,
        status="Active",
        status_ok=True,
        card_number=f"FC-{active_semester.year}-{profile.pk:05d}",
        portal_url=portal,
        generated_at=now.strftime("%d %b %Y, %I:%M %p").lstrip("0").replace(", 0", ", "),
    )
    pdf = build_transport_card_pdf(data)

    filename = f"transport_card_{profile.display_id.replace(' ', '_')}_{active_semester.name.replace(' ', '_')}.pdf"
    response = HttpResponse(pdf, content_type="application/pdf")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response


def _stop_times(route, stop):
    """(morning, evening) at `stop`, e.g. ("7:12 AM", "4:48 PM").

    Uses the same rule as the route map (maps.add_stop_etas): a time set in the
    timetable is kept, a blank one is worked out from the drive time to campus. The
    stop list is built exactly as RouteViewSet._map_route_data builds it, so the
    card and the map can never disagree. ("", "") if the stop is not on the route.
    """
    from .maps import _display_route_geometry, add_stop_etas

    stops = [
        {
            "id": rs.stop_id,
            "latitude": float(rs.stop.latitude),
            "longitude": float(rs.stop.longitude),
            "morning_eta": str(rs.morning_eta) if rs.morning_eta else None,
            "evening_eta": str(rs.evening_eta) if rs.evening_eta else None,
        }
        for rs in RouteStop.objects.filter(route=route, stop__is_active=True)
        .select_related("stop").order_by("stop_order")
        if not (float(rs.stop.latitude) == 0 and float(rs.stop.longitude) == 0)
    ]
    if not any(item["id"] == stop.id for item in stops):
        return "", ""
    geometry, _ = _display_route_geometry(route, [[i["longitude"], i["latitude"]] for i in stops], fetch=False)
    add_stop_etas(stops, geometry)
    mine = next(item for item in stops if item["id"] == stop.id)
    return _clock(mine.get("est_morning_eta")), _clock(mine.get("est_evening_eta"))


def _clock(value):
    """"07:12:00" -> "7:12 AM"; "" when unset."""
    if not value:
        return ""
    hours, minutes = (int(part) for part in str(value).split(":")[:2])
    return f"{(hours % 12) or 12}:{minutes:02d} {'AM' if hours < 12 else 'PM'}"
