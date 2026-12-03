"""
Semester-wide admin work: setting a new semester up, looking back at an old one,
exporting it and deleting it.

Routes, stops, buses, drivers and contractors are shared by every semester. The only
per-semester piece of the fleet is the RouteAssignment (which bus and driver run which
route), so "use last semester's setup" means copying those rows into the new semester.

Rules kept here so the views and the tests agree on them:

  * Only one semester may be active (running) at a time. Much of the code reads
    "the" semester with Semester.objects.filter(is_active=True).first().
  * Registration cannot be opened while a published route has no bus, otherwise
    every student who picks that route is stuck at Pending.
  * A running semester can never be deleted. Ended semesters, and future ones that
    were never started, can.
"""
from io import BytesIO

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from .models import (
    Challan,
    Complaint,
    FeeVerification,
    Route,
    RouteAssignment,
    RouteChangeRequest,
    SeatAllocation,
    Semester,
    SemesterRegistration,
    TransportRegistration,
    Waitlist,
)
from .seatallocation import (
    _buses_emptiest_first,
    _transport_registration_for,
    allocate_seat_for_student,
    allocate_seat_on_assignment,
    issue_challan,
    payment_settled,
    suppress_promotion,
)
from .transport_status import CLOSED_STATUSES


class SemesterAdminError(Exception):
    pass


# ── State ────────────────────────────────────────────────────────────────────

def is_running(semester, today=None):
    """Running = not over yet, and either switched on or already started."""
    today = today or timezone.localdate()
    if semester.has_ended:
        return False
    return semester.is_active or semester.start_date <= today


def other_running_semester(semester):
    """Another active semester that has not ended, or None."""
    for other in Semester.objects.filter(is_active=True).exclude(pk=semester.pk):
        if not other.has_ended:
            return other
    return None


def routes_without_bus(semester):
    """Active, published routes with no active bus assignment in `semester`."""
    covered = RouteAssignment.objects.filter(semester=semester, is_active=True).values("route_id")
    return list(
        Route.objects.filter(is_active=True, status="published")
        .exclude(pk__in=covered)
        .defer("geometry")
        .order_by("name")
    )


def _bus_setup_complete(semester):
    return semester.is_active and RouteAssignment.objects.filter(
        semester=semester, is_active=True, route__is_active=True, route__status="published",
    ).exists() and not routes_without_bus(semester)


def complete_bus_setup(semester_id):
    status = Semester.BusSetupStatus
    with transaction.atomic():
        semester = Semester.objects.select_for_update().filter(is_active=True).exclude(
            bus_setup_status=status.COMPLETE,
        ).filter(pk=semester_id).first()
        if semester and not semester.has_ended and _bus_setup_complete(semester):
            Semester.objects.filter(pk=semester_id).update(bus_setup_status=status.COMPLETE)


def complete_active_bus_setups():
    for semester_id in Semester.objects.filter(is_active=True).exclude(
        bus_setup_status=Semester.BusSetupStatus.COMPLETE,
    ).values_list("pk", flat=True):
        complete_bus_setup(semester_id)


def defer_bus_setup(semester_id):
    status = Semester.BusSetupStatus
    with transaction.atomic():
        semester = Semester.objects.select_for_update().filter(pk=semester_id).first()
        if semester is None:
            raise SemesterAdminError("The semester no longer exists.")
        if semester.has_ended:
            raise SemesterAdminError(f"{semester} has already ended.")
        if semester.bus_setup_status != status.COMPLETE:
            semester.bus_setup_status = status.COMPLETE if _bus_setup_complete(semester) else status.DEFERRED
            Semester.objects.filter(pk=semester_id).update(bus_setup_status=semester.bus_setup_status)
        return semester.show_bus_setup


def previous_semester(semester):
    """The most recent earlier semester that has assignments to copy."""
    return (
        Semester.objects.filter(start_date__lt=semester.start_date, routeassignment__isnull=False)
        .distinct()
        .order_by("-start_date", "-id")
        .first()
    )


# ── Setup: copy last semester's buses and drivers ────────────────────────────

def copy_plan(source, target):
    """
    What copying `source`'s assignments into `target` would do, without saving.

    A semester's assignments are switched off when it closes, so every assignment
    of the source is a candidate; when a route, bus or driver appears more than once
    (a bus swapped mid-semester) the newest row wins. Each row says whether it can be
    copied and, if not, why.
    """
    rows, seen_buses, seen_drivers, seen_pairs = [], set(), set(), set()
    taken = RouteAssignment.objects.filter(semester=target, is_active=True)
    taken_buses = set(taken.values_list("bus_id", flat=True))
    taken_drivers = set(taken.values_list("driver_id", flat=True))
    taken_pairs = set(taken.values_list("route_id", "bus_id"))

    candidates = (
        RouteAssignment.objects.filter(semester=source)
        .select_related("route", "bus", "driver")
        .defer("route__geometry")
        .order_by("-created_at", "-id")
    )
    for a in candidates:
        if (a.route_id, a.bus_id) in seen_pairs:
            continue  # an older row for the same route and bus
        seen_pairs.add((a.route_id, a.bus_id))

        problem = None
        if not a.route.is_active or a.route.status != "published":
            problem = "Route is no longer in use (inactive or not in the current route plan)."
        elif not a.bus.is_active:
            problem = "Bus is inactive."
        elif not a.driver.is_available:
            problem = "Driver is unavailable."
        elif a.bus_id in seen_buses:
            problem = "Bus already used by a newer row in the list."
        elif a.driver_id in seen_drivers:
            problem = "Driver already used by a newer row in the list."
        elif (a.route_id, a.bus_id) in taken_pairs:
            problem = "Already assigned in this semester."
        elif a.bus_id in taken_buses:
            problem = "Bus is already assigned in this semester."
        elif a.driver_id in taken_drivers:
            problem = "Driver is already assigned in this semester."
        else:
            owners = {x.contractor_id for x in (a.route, a.bus, a.driver) if x.contractor_id}
            if len(owners) > 1:
                problem = "Route, bus and driver now belong to different contractors."

        if problem is None:
            seen_buses.add(a.bus_id)
            seen_drivers.add(a.driver_id)
        rows.append({
            "source_id": a.id,
            "route_id": a.route_id, "route": a.route.name,
            "bus_id": a.bus_id, "bus": a.bus.bus_number, "capacity": a.bus.capacity,
            "driver_id": a.driver_id, "driver": a.driver.name,
            "ok": problem is None, "problem": problem,
        })

    rows.sort(key=lambda r: (not r["ok"], r["route"], r["bus"]))
    return {
        "source": {"id": source.id, "name": str(source)},
        "target": {"id": target.id, "name": str(target)},
        "rows": rows,
    }


def copy_assignments(source, target, source_ids=None):
    """
    Copy the chosen rows of copy_plan() into `target`, all or none.
    `source_ids` limits the copy to those source assignment ids; None copies every
    row that can be copied. Returns the created assignments.
    """
    with transaction.atomic():
        # Lock the target so two admins copying at once cannot double-book a bus.
        target = Semester.objects.select_for_update().filter(pk=target.pk).first()
        if target is None:
            raise SemesterAdminError("The target semester no longer exists.")
        if not target.is_active:
            raise SemesterAdminError(f"Activate {target} before copying buses into it.")
        if target.has_ended:
            raise SemesterAdminError(f"{target} has already ended.")
        if source.start_date >= target.start_date:
            raise SemesterAdminError("Choose an earlier semester to copy from.")
        plan = copy_plan(source, target)
        wanted = None if source_ids is None else set(source_ids)
        chosen = [r for r in plan["rows"] if wanted is None or r["source_id"] in wanted]
        if wanted is not None:
            if len(chosen) != len(wanted):
                raise SemesterAdminError("Some selected assignments are no longer in the copy plan. Refresh it and try again.")
            blocked = [r for r in chosen if not r["ok"]]
            if blocked:
                raise SemesterAdminError(
                    "Some rows can no longer be copied: "
                    + "; ".join(f"{r['route']} / {r['bus']}: {r['problem']}" for r in blocked)
                )
        chosen = [r for r in chosen if r["ok"]]
        if not chosen:
            raise SemesterAdminError("Nothing to copy.")
        return [
            RouteAssignment.objects.create(
                route_id=r["route_id"], bus_id=r["bus_id"], driver_id=r["driver_id"],
                semester=target, is_active=True,
            )
            for r in chosen
        ]


# ── History ──────────────────────────────────────────────────────────────────

def _name(user):
    return (f"{user.first_name} {user.last_name}".strip() or user.username) if user else ""


def history(semester):
    """
    Everything that happened in `semester`, grouped route -> bus -> students.

    Built from a fixed number of queries whatever the semester's size. Students
    who never got a seat (waitlisted, pending, cancelled) are listed per route
    under `unseated`.
    """
    regs = {
        r.id: r
        for r in SemesterRegistration.objects.filter(semester=semester)
        .select_related("student__user", "route", "stop")
        .defer("route__geometry")
    }
    transport = {}
    for tr in (
        TransportRegistration.objects.filter(semester=semester)
        .select_related("student__user", "route", "stop").defer("route__geometry")
        .order_by("created_at", "pk")
    ):
        transport[tr.student_id] = tr  # newest wins
    challans = {
        c.registration_id: c
        for c in Challan.objects.filter(registration__semester=semester)
    }
    fees = {
        f.student_id: f for f in FeeVerification.objects.filter(
            semester=semester, is_verified=True,
        ).order_by("created_at", "pk")
    }
    waitlist = {
        w.registration_id: w
        for w in Waitlist.objects.filter(registration__semester=semester)
    }
    seats = {
        s.registration_id: s
        for s in SeatAllocation.objects.filter(registration__semester=semester)
    }
    seated_students = {regs[reg_id].student_id for reg_id in seats if reg_id in regs}
    assignments = list(
        RouteAssignment.objects.filter(semester=semester)
        .select_related("route", "bus", "driver")
        .defer("route__geometry")
        .order_by("route__name", "bus__bus_number")
    )

    def student_row(reg, tr, seat=None):
        record = reg or tr
        p = record.student
        challan = challans.get(tr.id) if tr else None
        fee = fees.get(p.id)
        wl = waitlist.get(reg.id) if reg else None
        paid_challan = challan and challan.status == "paid"
        if fee:
            payment = "Verified"
        elif paid_challan:
            payment = "Paid"
        elif challan:
            payment = "Unpaid"
        else:
            payment = "No challan"
        use_challan = challan and (paid_challan or not fee)
        return {
            "student_id": p.id,
            "name": _name(p.user),
            "roll_number": p.roll_number or "",
            "email": p.user.email,
            "user_type": p.get_user_type_display(),
            "stop": record.stop.name if record.stop_id else "",
            "seat": seat.seat_number if seat else None,
            "status": tr.status if tr else reg.status,
            "payment": payment,
            "amount": str(challan.amount) if use_challan else (str(fee.amount) if fee else ""),
            "challan_number": f"CHN-{challan.id:04d}" if use_challan else (fee.challan_number if fee else ""),
            "waitlist": f"{wl.status} #{wl.position}" if wl else "",
            "registration_id": reg.id if reg else None,
            "seat_action": (
                _seat_action(semester, reg.route, tr, wl, payment)
                if reg and p.id not in seated_students else None
            ),
        }

    routes = {}

    def route_entry(route):
        route_id = route.id if route else None
        if route_id not in routes:
            routes[route_id] = {
                "route_id": route_id, "route": route.name if route else "Unassigned route",
                "buses": [], "unseated": [],
            }
        return routes[route_id]

    by_assignment = {}
    for a in assignments:
        bus = {
            "assignment_id": a.id, "bus": a.bus.bus_number, "capacity": a.bus.capacity,
            "driver": a.driver.name, "driver_phone": a.driver.phone,
            "active": a.is_active, "students": [],
        }
        by_assignment[a.id] = bus
        route_entry(a.route)["buses"].append(bus)

    registered_students = set()
    for reg in sorted(regs.values(), key=lambda r: (r.student.roll_number or "", r.id)):
        registered_students.add(reg.student_id)
        seat = seats.get(reg.id)
        if seat and seat.route_assignment_id in by_assignment:
            by_assignment[seat.route_assignment_id]["students"].append(student_row(reg, transport.get(reg.student_id), seat))
        else:
            route_entry(reg.route)["unseated"].append(student_row(reg, transport.get(reg.student_id)))
    for student_id, tr in transport.items():
        if student_id not in registered_students:
            route_entry(tr.route)["unseated"].append(student_row(None, tr))

    for bus in by_assignment.values():
        bus["students"].sort(key=lambda s: (s["seat"] is None, s["seat"] or 0))

    all_rows = [s for r in routes.values() for b in r["buses"] for s in b["students"]] + [
        s for r in routes.values() for s in r["unseated"]
    ]
    statuses = {}
    for s in all_rows:
        statuses[s["status"]] = statuses.get(s["status"], 0) + 1
    paid_challans = [c for c in challans.values() if c.status == "paid"]
    students_with_paid_challans = {c.student_id for c in paid_challans}
    collected = sum(c.amount for c in paid_challans) + sum(
        fee.amount for student_id, fee in fees.items()
        if student_id not in students_with_paid_challans
    )
    return {
        "semester": {
            "id": semester.id, "name": str(semester),
            "start_date": semester.start_date, "end_date": semester.end_date,
            "is_active": semester.is_active, "has_ended": semester.has_ended,
            "has_started": semester.start_date <= timezone.localdate(),
            "running": is_running(semester),
        },
        "summary": {
            "registrations": len(all_rows),
            "seated": sum(1 for s in all_rows if s["seat"] is not None),
            "buses": len({a.bus_id for a in assignments}),
            "routes": len(routes) - (None in routes),
            "paid": len({s["student_id"] for s in all_rows if s["payment"] in ("Paid", "Verified")}),
            "paid_without_seat": len({
                s["student_id"] for r in routes.values() for s in r["unseated"]
                if s["payment"] in ("Paid", "Verified") and s["status"] not in CLOSED_STATUSES
                and s["student_id"] not in seated_students
            }),
            "collected": collected,
            "by_status": statuses,
        },
        "routes": sorted(routes.values(), key=lambda r: r["route"]),
    }


def _seat_action(semester, route, tr, wl, payment):
    """
    What an admin can do for a student with no seat, or None.

    "seat": paid but never seated (registered under the old flow, which approved
    on payment without allocating). "allocate": stuck at Pending with no seat and
    not queued, so run the normal registration step again. Only in a semester
    that is still on; history of an ended one is read-only.
    """
    if tr is None or tr.status in CLOSED_STATUSES:
        return None
    if semester.has_ended or not semester.is_active or not route.is_active or route.status != "published":
        return None
    if payment in ("Paid", "Verified"):
        return "seat"
    if tr.status == "Pending" and not (wl and wl.status in ("waiting", "offered")):
        return "allocate"
    return None


@transaction.atomic
def seat_student(semester, registration_id):
    """
    Give a student with no seat one, through the same code the app uses.

    Paid: the emptiest active bus on their route; if every bus is full this
    refuses rather than queueing someone who has already paid. Unpaid and stuck
    at Pending: the registration step again, so the student ends up Seat Held
    with a challan at the current fee and deadline, or Waitlisted with no charge.
    Returns {"result", "seat", "bus", "status"}.
    """
    semester = Semester.objects.select_for_update().filter(pk=semester.pk).first()
    if semester is None:
        raise SemesterAdminError("The semester no longer exists.")
    if semester.has_ended or not semester.is_active:
        raise SemesterAdminError(f"{semester} is not running, so its seats cannot change.")
    reg = (
        SemesterRegistration.objects.select_for_update(of=("self",))
        .select_related("student__user", "route", "semester")
        .defer("route__geometry")
        .filter(pk=registration_id, semester=semester)
        .first()
    )
    if reg is None:
        raise SemesterAdminError("Registration not found in this semester.")
    if not reg.route.is_active or reg.route.status != "published":
        raise SemesterAdminError("This student's route is inactive or unpublished.")
    if SeatAllocation.objects.filter(
        registration__student_id=reg.student_id, registration__semester=semester,
    ).exists():
        raise SemesterAdminError("This student already has a seat.")
    tr = _transport_registration_for(reg)
    if tr is None or tr.status in CLOSED_STATUSES:
        raise SemesterAdminError("This registration is closed (cancelled, rejected or ended).")

    def seated(result):
        alloc = SeatAllocation.objects.select_related("route_assignment__bus").get(registration=reg)
        return {"result": result, "seat": alloc.seat_number,
                "bus": alloc.route_assignment.bus.bus_number, "status": tr.status}

    with transaction.atomic():
        if payment_settled(reg):
            buses = _buses_emptiest_first(reg.route, semester)
            if not buses:
                raise SemesterAdminError(f"{reg.route.name} has no active bus in {semester}.")
            for assignment in buses:
                result = allocate_seat_on_assignment(reg, assignment)
                if result == "Seat Allocated":
                    tr.status, tr.is_paid = "Approved", True
                    tr.save(update_fields=["status", "is_paid"])
                    return seated(result)
                if result != "Bus is full":
                    raise SemesterAdminError(result)
            raise SemesterAdminError(
                f"Every bus on {reg.route.name} is full. Add a bus to the route, then try again."
            )

        if tr.status != "Pending":
            raise SemesterAdminError(
                f"This student is {tr.status}; the normal flow already handles them."
            )
        if Waitlist.objects.filter(registration=reg, status__in=("waiting", "offered")).exists():
            raise SemesterAdminError("This student is already on the waiting list.")
        result = allocate_seat_for_student(reg)
        if result == "Seat Allocated":
            tr.status = "Seat Held"
            tr.save(update_fields=["status"])
            issue_challan(tr)  # current fee and a payment deadline
            return seated(result)
        if result == "Added to Waitlist":
            tr.status = "Waitlisted"
            tr.save(update_fields=["status"])
            # Waitlisted students are not charged; drop a challan left by the old flow.
            Challan.objects.filter(registration=tr, status="unpaid").delete()
            return {"result": result, "seat": None, "bus": None, "status": tr.status}
        raise SemesterAdminError(result)


# ── Export ───────────────────────────────────────────────────────────────────

STUDENT_COLUMNS = [
    ("Name", "name"), ("Roll No.", "roll_number"), ("Email", "email"), ("Type", "user_type"),
    ("Stop", "stop"), ("Seat", "seat"), ("Registration", "status"), ("Payment", "payment"),
    ("Amount", "amount"), ("Challan", "challan_number"), ("Waitlist", "waitlist"),
]


def _sheet_title(text, used):
    """Excel sheet names: max 31 chars, no []:*?/\\, unique."""
    clean = "".join("-" if ch in '[]:*?/\\' else ch for ch in text)[:31] or "Sheet"
    title, n = clean, 2
    while title.lower() in used:
        suffix = f" ({n})"
        title = clean[: 31 - len(suffix)] + suffix
        n += 1
    used.add(title.lower())
    return title


def export_xlsx(semester):
    """The semester as an .xlsx: Summary, All students, then one sheet per bus."""
    from openpyxl import Workbook
    from openpyxl.cell.cell import Cell, ILLEGAL_CHARACTERS_RE
    from openpyxl.styles import Font

    data = history(semester)
    wb = Workbook()
    bold = Font(bold=True)
    used = set()

    def append(sheet, values):
        row = []
        for value in values:
            if isinstance(value, str):
                value = Cell(sheet, value=ILLEGAL_CHARACTERS_RE.sub("", value))
                value.data_type = "s"
            row.append(value)
        sheet.append(row)

    def student_values(student):
        return [
            int(student[key]) if key == "amount" and student[key] else student[key]
            for _, key in STUDENT_COLUMNS
        ]

    ws = wb.active
    ws.title = _sheet_title("Summary", used)
    s = data["summary"]
    for row in [
        ("Semester", data["semester"]["name"]),
        ("Start", str(data["semester"]["start_date"])),
        ("End", str(data["semester"]["end_date"])),
        ("Registrations", s["registrations"]),
        ("Seated", s["seated"]),
        ("Paid", s["paid"]),
        ("Fees collected (PKR)", s["collected"]),
        ("Routes", s["routes"]),
        ("Buses", s["buses"]),
        (),
        ("Route", "Bus", "Driver", "Capacity", "Students"),
    ]:
        append(ws, row)
    ws.cell(row=11, column=1).font = ws.cell(row=11, column=2).font = bold
    for r in data["routes"]:
        for b in r["buses"]:
            append(ws, (r["route"], b["bus"], b["driver"], b["capacity"], len(b["students"])))
        if r["unseated"]:
            append(ws, (r["route"], "No seat", "", "", len(r["unseated"])))

    header = ["Route", "Bus", "Driver"] + [label for label, _ in STUDENT_COLUMNS]
    all_ws = wb.create_sheet(_sheet_title("All students", used))
    append(all_ws, header)
    for cell in all_ws[1]:
        cell.font = bold
    for r in data["routes"]:
        for b in r["buses"]:
            for st in b["students"]:
                append(all_ws, [r["route"], b["bus"], b["driver"]] + student_values(st))
        for st in r["unseated"]:
            append(all_ws, [r["route"], "No seat", ""] + student_values(st))

    for r in data["routes"]:
        for b in r["buses"]:
            bws = wb.create_sheet(_sheet_title(f"{b['bus']} {r['route']}", used))
            append(bws, [f"Route: {r['route']}", f"Bus: {b['bus']}", f"Driver: {b['driver']}", f"Capacity: {b['capacity']}"])
            append(bws, [label for label, _ in STUDENT_COLUMNS])
            for cell in bws[2]:
                cell.font = bold
            for st in b["students"]:
                append(bws, student_values(st))

    for sheet in wb.worksheets:
        for col in sheet.columns:
            width = max((len(str(c.value)) for c in col if c.value is not None), default=8)
            sheet.column_dimensions[col[0].column_letter].width = min(max(width + 2, 8), 40)

    out = BytesIO()
    wb.save(out)
    return out.getvalue()


# ── Delete ───────────────────────────────────────────────────────────────────

def delete_summary(semester):
    """What deleting `semester` removes, and whether it is allowed."""
    reasons = []
    if is_running(semester):
        if semester.start_date > timezone.localdate():
            reasons.append(
                f"{semester} is the active semester. If it was created by mistake, switch it to "
                f"inactive first; a semester that has not started can then be deleted."
            )
        else:
            reasons.append(
                f"{semester} is running (it ends {semester.end_date}). A running semester cannot be deleted."
            )
    regs = SemesterRegistration.objects.filter(semester=semester)
    return {
        "semester": {"id": semester.id, "name": str(semester), "confirm_text": semester.name},
        "deletable": not reasons,
        "reasons": reasons,
        "counts": {
            "transport_registrations": TransportRegistration.objects.filter(semester=semester).count(),
            "semester_registrations": regs.count(),
            "seat_allocations": SeatAllocation.objects.filter(registration__semester=semester).count(),
            "challans": Challan.objects.filter(registration__semester=semester).count(),
            "fee_verifications": FeeVerification.objects.filter(semester=semester).count(),
            "waitlist_entries": Waitlist.objects.filter(registration__semester=semester).count(),
            "route_change_requests": RouteChangeRequest.objects.filter(registration__semester=semester).count(),
            "bus_assignments": RouteAssignment.objects.filter(semester=semester).count(),
        },
        "kept": {
            "complaints_unlinked": Complaint.objects.filter(semester=semester).count(),
        },
    }


def delete_semester(semester, confirm_text):
    """Delete `semester` and everything recorded in it. Buses, routes, stops and
    drivers are shared and untouched; complaints keep their text and lose the link."""
    # Deleting seats would otherwise promote waitlisted students into the
    # semester being removed (signals.promote_waitlist_on_seat_release).
    with suppress_promotion(), transaction.atomic():
        semester = Semester.objects.select_for_update().filter(pk=semester.pk).first()
        if semester is None:
            raise SemesterAdminError("The semester was already deleted.")
        summary = delete_summary(semester)
        if not summary["deletable"]:
            raise SemesterAdminError(" ".join(summary["reasons"]))
        if not isinstance(confirm_text, str) or confirm_text.strip() != semester.name.strip():
            raise SemesterAdminError(f'Type the semester name "{semester.name}" exactly to confirm.')
        Waitlist.objects.filter(registration__semester=semester).delete()
        semester.delete()
    return summary
