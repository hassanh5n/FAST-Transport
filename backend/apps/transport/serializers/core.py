from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import serializers
from django.contrib.auth.models import User, Group
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.utils import timezone
from ..models import (
    Challan,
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
    BusLocationPing,
    Incident,
    CrimeRiskZone,
)

class UserSerializer(serializers.ModelSerializer):
    role = serializers.SerializerMethodField()
    full_name = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = ['id', 'username', 'email', 'first_name', 'last_name',
                  'full_name', 'is_active', 'role']

    def get_role(self, obj):
        return "Admin" if obj.is_staff else "Student"

    def get_full_name(self, obj):
        name = f"{obj.first_name} {obj.last_name}".strip()
        return name if name else obj.username


class StudentProfileSerializer(serializers.ModelSerializer):
    user = UserSerializer(read_only=True)

    class Meta:
        model = StudentProfile
        fields = '__all__'
        read_only_fields = ['created_at', 'updated_at']


class StudentProfileWithStatusSerializer(StudentProfileSerializer):
    """The /api/students/ shape. Kept apart from StudentProfileSerializer, which is
    nested in fee and registration rows where this field would cost a query each."""

    # "none" (site account only), "applying" or "registered" this semester.
    transport_status = serializers.SerializerMethodField()
    # The exact step behind "applying" (Pending, Seat Held, Waitlisted...), or None.
    registration_status = serializers.SerializerMethodField()

    def get_registration_status(self, obj):
        from ..transport_status import transport_status_for
        if hasattr(obj, "current_registration_status"):
            return obj.current_registration_status
        return transport_status_for(obj)["registration_status"]

    def get_transport_status(self, obj):
        from ..transport_status import classify, transport_status_for
        # StudentProfileViewSet annotates the status onto each row (no extra query);
        # a profile from anywhere else costs one query.
        if hasattr(obj, "current_registration_status"):
            return classify(obj.current_registration_status)
        return transport_status_for(obj)["status"]


class SemesterSerializer(serializers.ModelSerializer):
    show_bus_setup = serializers.BooleanField(read_only=True)

    def validate(self, attrs):
        from ..semester_admin import other_running_semester, routes_without_bus

        instance = self.instance

        def value(field):
            if field in attrs:
                return attrs[field]
            return getattr(instance, field) if instance else Semester._meta.get_field(field).get_default()

        # Much of the app reads "the" semester as the one active semester, so a
        # second running one would split students and buses between them.
        turning_on = value("is_active") and not (instance and instance.is_active)
        if turning_on:
            probe = instance or Semester()
            other = other_running_semester(probe)
            if other:
                raise serializers.ValidationError({"is_active": (
                    f"{other} is still running (ends {other.end_date}). Only one semester can be "
                    f"active at a time; activate this one after {other} ends."
                )})

        # Opening registration with a route that has no bus leaves every student who
        # picks that route stuck at Pending, so every route needs a bus first.
        opening = value("registration_open") and not (instance and instance.registration_open)
        if opening:
            if instance is None:
                raise serializers.ValidationError({"registration_open": (
                    "Create the semester first, then assign buses to its routes before "
                    "opening registration."
                )})
            missing = routes_without_bus(instance)
            if missing:
                names = ", ".join(r.name for r in missing[:10])
                more = f" and {len(missing) - 10} more" if len(missing) > 10 else ""
                raise serializers.ValidationError({"registration_open": (
                    f"Assign a bus to every route before opening registration. "
                    f"No bus yet: {names}{more}."
                )})
        return attrs

    def update(self, instance, validated_data):
        # An edit must not overwrite a setup decision recorded by another request.
        for field, value in validated_data.items():
            setattr(instance, field, value)
        instance.save(update_fields=validated_data.keys())
        return instance

    class Meta:
        model = Semester
        exclude = ['bus_setup_status']
        read_only_fields = ['created_at']

# Serializer for creating User + StudentProfile together
class StudentProfileCreateSerializer(serializers.ModelSerializer):
    username = serializers.CharField(write_only=True)
    email = serializers.EmailField(write_only=True)
    password = serializers.CharField(write_only=True)

    def validate_password(self, value):
        # The browser checks length too, but the API must not trust it.
        try:
            validate_password(value)
        except DjangoValidationError as exc:
            raise serializers.ValidationError(list(exc.messages))
        return value
    first_name = serializers.CharField(write_only=True, required=False, allow_blank=True)
    last_name = serializers.CharField(write_only=True, required=False, allow_blank=True)

    class Meta:
        model = StudentProfile
        fields = ['username', 'email', 'password', 'first_name', 'last_name', 'user_type',
                  'roll_number', 'department', 'batch', 'phone', 'address']

    def validate(self, attrs):
        if attrs.get('user_type', StudentProfile.STUDENT) == StudentProfile.FACULTY:
            # Faculty have no roll number or batch.
            for field in ('roll_number', 'batch'):
                attrs.pop(field, None)
            # Faculty email rules are not decided yet, so any address is accepted for now.
        else:
            self._require_university_email(attrs.get('email', ''))
            if not attrs.get('roll_number'):
                raise serializers.ValidationError({'roll_number': 'Roll number is required.'})
        return attrs

    @staticmethod
    def _require_university_email(email):
        """Students sign up with a university email (settings.SIGNUP_EMAIL_DOMAINS).

        Exact domain after the last "@", so "x@nu.edu.pk.evil.com" and
        "x@evilnu.edu.pk" are both refused.
        """
        from django.conf import settings

        allowed = settings.SIGNUP_EMAIL_DOMAINS
        if email.rsplit("@", 1)[-1].lower() not in allowed:
            listed = " or ".join(f"@{d}" for d in allowed)
            raise serializers.ValidationError(
                {'email': f"Students must sign up with their university email ({listed})."})

    def validate_email(self, value):
        from django.contrib.auth.models import User

        if User.objects.filter(email__iexact=value, is_active=True).exists():
            raise serializers.ValidationError("An account with this email already exists.")
        return value

    def create(self, validated_data):
        from django.contrib.auth.models import User, Group

        username = validated_data.pop('username')
        email = validated_data.pop('email')
        password = validated_data.pop('password')
        first_name = validated_data.pop('first_name', '')
        last_name = validated_data.pop('last_name', '')

        user = User.objects.create_user(
            username=username, email=email, password=password,
            first_name=first_name, last_name=last_name
        )

        student_group, _ = Group.objects.get_or_create(name="Student")
        user.groups.add(student_group)

        profile = StudentProfile.objects.create(user=user, **validated_data)
        return profile
