import datetime
from io import BytesIO

from django.contrib.auth.models import User
from django.test import TestCase
from django.utils import timezone
from openpyxl import load_workbook
from rest_framework.test import APIClient
from rest_framework.exceptions import ValidationError

from apps.transport.models import (
    AdminActivityLog, Bus, Challan, Complaint, Driver, FeeVerification, Route, RouteAssignment,
    SeatAllocation, Semester, SemesterRegistration, Stop, StudentProfile, TransportRegistration, Waitlist,
)
from apps.transport.semester_admin import SemesterAdminError, copy_assignments, delete_semester
from apps.transport.serializers.core import SemesterSerializer


def _day(offset):
    return timezone.localdate() + datetime.timedelta(days=offset)


class SemesterAdminFixture(TestCase):
    def setUp(self):
        self.route = Route.objects.create(name="R-1")
        self.route2 = Route.objects.create(name="R-2")
        self.stop = Stop.objects.create(name="Stop A", latitude=24.9, longitude=67.1)
        self.bus1 = Bus.objects.create(bus_number="BUS-1", capacity=2)
        self.bus2 = Bus.objects.create(bus_number="BUS-2", capacity=40)
        self.d1 = Driver.objects.create(name="Driver One")
        self.d2 = Driver.objects.create(name="Driver Two")
        # Fall has ended and been closed: inactive, assignments switched off.
        self.fall = Semester.objects.create(
            name="Fall 2026", start_date=_day(-150), end_date=_day(-1), is_active=False,
        )
        self.a1 = RouteAssignment.objects.create(route=self.route, bus=self.bus1, driver=self.d1, semester=self.fall, is_active=False)
        self.a2 = RouteAssignment.objects.create(route=self.route2, bus=self.bus2, driver=self.d2, semester=self.fall, is_active=False)
        self.spring = Semester.objects.create(
            name="Spring 2027", start_date=_day(1), end_date=_day(120), is_active=True,
        )
        self.admin = User.objects.create_superuser("admin", "admin@nu.edu.pk", "x")
        self.client = APIClient()
        self.client.force_authenticate(self.admin)

    def student(self, roll):
        user = User.objects.create_user(roll, f"{roll}@nu.edu.pk", "x", first_name="S", last_name=roll)
        return StudentProfile.objects.create(user=user, roll_number=roll)

    def ride(self, profile, semester, assignment, seat, paid=True):
        sr = SemesterRegistration.objects.create(
            student=profile, semester=semester, route=assignment.route, stop=self.stop,
            status="Confirmed" if paid else "Seat Held")
        tr = TransportRegistration.objects.create(
            student=profile, semester=semester, route=assignment.route, stop=self.stop,
            status="Approved" if paid else "Seat Held", fee_amount=50000)
        SeatAllocation.objects.create(registration=sr, route_assignment=assignment, seat_number=seat)
        Challan.objects.create(registration=tr, student=profile, amount=50000, status="paid" if paid else "unpaid")
        if paid:
            FeeVerification.objects.create(student=profile, semester=semester, amount=50000, is_verified=True)
        return sr, tr


class CopySetupTests(SemesterAdminFixture):
    def test_copy_source_must_start_before_target(self):
        summer = Semester.objects.create(name="Summer", start_date=_day(130), end_date=_day(180))
        RouteAssignment.objects.create(
            route=self.route, bus=self.bus1, driver=self.d1, semester=summer, is_active=False,
        )
        url = f"/api/semesters/{self.spring.id}/"
        self.assertEqual(self.client.get(f"{url}setup/").json()["previous"]["id"], self.fall.id)
        self.assertEqual(self.client.get(f"{url}copy-plan/?source={summer.id}").status_code, 400)

    def test_bad_or_stale_copy_selection_never_copies_a_partial_batch(self):
        url = f"/api/semesters/{self.spring.id}/"
        self.assertEqual(self.client.get(f"{url}copy-plan/?source=invalid").status_code, 400)
        for ids in ([self.a1.id, "invalid"], [self.a1.id, self.a2.id + 100], str(self.a1.id)):
            with self.subTest(ids=ids):
                response = self.client.post(f"{url}copy-assignments/", {"source_ids": ids}, format="json")
                self.assertEqual(response.status_code, 400, response.content)
                self.assertFalse(RouteAssignment.objects.filter(semester=self.spring).exists())

    def test_copy_checks_target_state_again_before_writing(self):
        Semester.objects.filter(pk=self.spring.pk).update(is_active=False)
        with self.assertRaisesRegex(SemesterAdminError, "Activate"):
            copy_assignments(self.fall, self.spring, [self.a1.id])
        self.assertFalse(RouteAssignment.objects.filter(semester=self.spring).exists())

    def test_setup_button_is_only_available_after_deferral_and_until_full_copy(self):
        url = f"/api/semesters/{self.spring.id}/"
        self.assertFalse(self.client.get(url).json()["show_bus_setup"])
        res = self.client.post(f"{url}defer-setup/")
        self.assertEqual(res.status_code, 200, res.content)
        self.assertTrue(self.client.get(url).json()["show_bus_setup"])

        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(f"{url}copy-assignments/", {"source_ids": [self.a1.id]}, format="json")
        self.assertTrue(self.client.get(url).json()["show_bus_setup"])
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(f"{url}copy-assignments/", {"source_ids": [self.a2.id]}, format="json")
        self.assertFalse(self.client.get(url).json()["show_bus_setup"])

    def test_manual_setup_completion_survives_later_assignment_changes(self):
        url = f"/api/semesters/{self.spring.id}/"
        self.client.post(f"{url}defer-setup/")
        for old in (self.a1, self.a2):
            with self.captureOnCommitCallbacks(execute=True):
                res = self.client.post("/api/route-assignments/", {
                    "semester_id": self.spring.id, "route_id": old.route_id,
                    "bus_id": old.bus_id, "driver_id": old.driver_id, "is_active": True,
                }, format="json")
            self.assertEqual(res.status_code, 201, res.content)
        self.assertFalse(self.client.get(url).json()["show_bus_setup"])
        RouteAssignment.objects.filter(semester=self.spring).delete()
        self.client.post(f"{url}defer-setup/")
        self.assertFalse(self.client.get(url).json()["show_bus_setup"])

    def test_unpublishing_last_uncovered_route_completes_setup(self):
        url = f"/api/semesters/{self.spring.id}/"
        self.client.post(f"{url}defer-setup/")
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(f"{url}copy-assignments/", {"source_ids": [self.a1.id]}, format="json")
        self.assertTrue(self.client.get(url).json()["show_bus_setup"])
        with self.captureOnCommitCallbacks(execute=True):
            self.route2.status = "draft"
            self.route2.save(update_fields=["status"])
        self.assertFalse(self.client.get(url).json()["show_bus_setup"])

    def test_ended_semester_cannot_defer_setup(self):
        url = f"/api/semesters/{self.fall.id}/"
        self.assertEqual(self.client.post(f"{url}defer-setup/").status_code, 400)
        self.assertFalse(self.client.get(url).json()["show_bus_setup"])

    def test_preview_lists_last_semesters_buses_even_though_they_were_switched_off(self):
        body = self.client.get(f"/api/semesters/{self.spring.id}/copy-plan/").json()
        self.assertEqual(body["source"]["id"], self.fall.id)
        self.assertEqual([(r["route"], r["bus"], r["ok"]) for r in body["rows"]],
                         [("R-1", "BUS-1", True), ("R-2", "BUS-2", True)])
        self.assertEqual(RouteAssignment.objects.filter(semester=self.spring).count(), 0)  # nothing saved

    def test_copy_creates_active_assignments_in_the_new_semester(self):
        res = self.client.post(f"/api/semesters/{self.spring.id}/copy-assignments/", {}, format="json")
        self.assertEqual(res.status_code, 201, res.content)
        self.assertEqual(res.json()["created"], 2)
        self.assertEqual(res.json()["routes_without_bus"], [])
        copied = RouteAssignment.objects.filter(semester=self.spring, is_active=True)
        self.assertEqual(set(copied.values_list("route_id", "bus_id", "driver_id")),
                         {(self.route.id, self.bus1.id, self.d1.id), (self.route2.id, self.bus2.id, self.d2.id)})
        # Fall's rows are untouched history.
        self.assertEqual(RouteAssignment.objects.filter(semester=self.fall).count(), 2)

    def test_copy_only_the_chosen_rows(self):
        res = self.client.post(f"/api/semesters/{self.spring.id}/copy-assignments/",
                               {"source": self.fall.id, "source_ids": [self.a2.id]}, format="json")
        self.assertEqual(res.json()["created"], 1)
        self.assertEqual([r["name"] for r in res.json()["routes_without_bus"]], ["R-1"])

    def test_inactive_bus_is_flagged_and_skipped(self):
        self.bus1.is_active = False
        self.bus1.save()
        rows = {r["bus"]: r for r in self.client.get(f"/api/semesters/{self.spring.id}/copy-plan/").json()["rows"]}
        self.assertFalse(rows["BUS-1"]["ok"])
        self.assertEqual(rows["BUS-1"]["problem"], "Bus is inactive.")
        res = self.client.post(f"/api/semesters/{self.spring.id}/copy-assignments/", {}, format="json")
        self.assertEqual(res.json()["created"], 1)

    def test_choosing_a_blocked_row_refuses_the_whole_copy(self):
        self.d1.is_available = False
        self.d1.save()
        res = self.client.post(f"/api/semesters/{self.spring.id}/copy-assignments/",
                               {"source_ids": [self.a1.id, self.a2.id]}, format="json")
        self.assertEqual(res.status_code, 400)
        self.assertIn("Driver is unavailable", res.json()["detail"])
        self.assertEqual(RouteAssignment.objects.filter(semester=self.spring).count(), 0)

    def test_route_dropped_from_the_plan_is_not_copied(self):
        self.route2.status = "draft"
        self.route2.save()
        rows = {r["route"]: r for r in self.client.get(f"/api/semesters/{self.spring.id}/copy-plan/").json()["rows"]}
        self.assertFalse(rows["R-2"]["ok"])

    def test_copying_twice_does_not_double_book(self):
        self.client.post(f"/api/semesters/{self.spring.id}/copy-assignments/", {}, format="json")
        res = self.client.post(f"/api/semesters/{self.spring.id}/copy-assignments/", {}, format="json")
        self.assertEqual(res.status_code, 400)
        self.assertEqual(RouteAssignment.objects.filter(semester=self.spring).count(), 2)

    def test_cannot_copy_into_an_inactive_semester(self):
        self.spring.is_active = False
        self.spring.save()
        res = self.client.post(f"/api/semesters/{self.spring.id}/copy-assignments/", {}, format="json")
        self.assertEqual(res.status_code, 400)
        self.assertIn("Activate", res.json()["detail"])

    def test_setup_reports_previous_semester_and_uncovered_routes(self):
        body = self.client.get(f"/api/semesters/{self.spring.id}/setup/").json()
        self.assertEqual(body["previous"]["id"], self.fall.id)
        self.assertEqual({r["name"] for r in body["routes_without_bus"]}, {"R-1", "R-2"})

    def test_students_cannot_use_setup_endpoints(self):
        client = APIClient()
        client.force_authenticate(self.student("24K-0001").user)
        self.assertEqual(client.post(f"/api/semesters/{self.spring.id}/defer-setup/").status_code, 403)
        self.assertEqual(client.get(f"/api/semesters/{self.spring.id}/copy-plan/").status_code, 403)
        self.assertEqual(client.post(f"/api/semesters/{self.spring.id}/copy-assignments/", {}).status_code, 403)
        self.assertEqual(client.get(f"/api/semesters/{self.fall.id}/history/").status_code, 403)


class SemesterRulesTests(SemesterAdminFixture):
    def test_activation_rechecks_after_a_different_semester_becomes_active(self):
        self.spring.is_active = False
        self.spring.save(update_fields=["is_active"])
        other = Semester.objects.create(name="Next", start_date=_day(2), end_date=_day(80))
        first, second = [
            SemesterSerializer(semester, data={"is_active": True}, partial=True)
            for semester in (self.spring, other)
        ]
        self.assertTrue(first.is_valid(), first.errors)
        self.assertTrue(second.is_valid(), second.errors)
        first.save()
        with self.assertRaises(ValidationError):
            second.save()
        self.assertEqual(list(Semester.objects.filter(is_active=True)), [self.spring])

    def test_unchanged_legacy_dates_allow_renaming(self):
        semester = Semester.objects.create(name="Legacy", start_date=_day(-20), end_date=_day(-20))
        response = self.client.patch(f"/api/semesters/{semester.id}/", {
            "name": "Renamed", "start_date": str(semester.start_date), "end_date": str(semester.end_date),
        }, format="json")
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()["name"], "Renamed")

    def test_students_can_read_semesters_but_cannot_create_them(self):
        self.client.force_authenticate(self.student("23K-9999").user)
        self.assertEqual(self.client.get("/api/semesters/").status_code, 200)
        self.assertEqual(self.client.post("/api/semesters/", {"name": "Invalid"}, format="json").status_code, 403)

    def test_registration_requires_active_semester_and_open_deadline(self):
        url = f"/api/semesters/{self.spring.id}/"
        self.client.post(f"{url}copy-assignments/", {}, format="json")
        self.spring.registration_deadline = timezone.now() - datetime.timedelta(minutes=1)
        self.spring.save(update_fields=["registration_deadline"])
        self.assertEqual(self.client.patch(url, {"registration_open": True}, format="json").status_code, 400)
        self.spring.is_active = False
        self.spring.save(update_fields=["is_active"])
        Route.objects.update(status="draft")
        self.assertEqual(self.client.patch(url, {"registration_open": True}, format="json").status_code, 400)

    def test_semester_api_rejects_invalid_date_range(self):
        response = self.client.patch(f"/api/semesters/{self.spring.id}/", {
            "end_date": str(_day(-1)),
        }, format="json")
        self.assertEqual(response.status_code, 400)

    def test_semester_api_rejects_negative_fees(self):
        response = self.client.patch(f"/api/semesters/{self.spring.id}/", {
            "transport_fee": -1,
            "faculty_transport_fee": -1,
        }, format="json")
        self.assertEqual(response.status_code, 400)
        self.assertIn("transport_fee", response.json())
        self.assertIn("faculty_transport_fee", response.json())

    def test_registration_cannot_open_while_a_route_has_no_bus(self):
        res = self.client.patch(f"/api/semesters/{self.spring.id}/", {"registration_open": True}, format="json")
        self.assertEqual(res.status_code, 400)
        self.assertIn("R-1", str(res.json()["registration_open"]))
        self.client.post(f"/api/semesters/{self.spring.id}/copy-assignments/", {}, format="json")
        res = self.client.patch(f"/api/semesters/{self.spring.id}/", {"registration_open": True}, format="json")
        self.assertEqual(res.status_code, 200, res.content)

    def test_new_semester_cannot_be_created_with_registration_open(self):
        self.spring.is_active = False
        self.spring.save()
        res = self.client.post("/api/semesters/", {
            "name": "Summer 2027", "year": 2027, "term": "Summer",
            "start_date": str(_day(130)), "end_date": str(_day(200)), "registration_open": True,
        }, format="json")
        self.assertEqual(res.status_code, 400)

    def test_only_one_running_semester(self):
        res = self.client.post("/api/semesters/", {
            "name": "Summer 2027", "year": 2027, "term": "Summer",
            "start_date": str(_day(130)), "end_date": str(_day(200)), "is_active": True,
        }, format="json")
        self.assertEqual(res.status_code, 400)
        self.assertIn("Spring 2027", str(res.json()["is_active"]))

    def test_an_ended_active_semester_does_not_block_the_next(self):
        self.spring.is_active = False
        self.spring.save()
        self.fall.is_active = True  # ended but not closed yet
        self.fall.save()
        res = self.client.patch(f"/api/semesters/{self.spring.id}/", {"is_active": True}, format="json")
        self.assertEqual(res.status_code, 200, res.content)
        self.fall.refresh_from_db()
        self.assertFalse(self.fall.is_active)


class HistoryExportTests(SemesterAdminFixture):
    def setUp(self):
        super().setUp()
        self.p1, self.p2, self.p3 = self.student("23K-0001"), self.student("23K-0002"), self.student("23K-0003")
        self.ride(self.p1, self.fall, self.a1, 1)
        self.ride(self.p2, self.fall, self.a1, 2, paid=False)
        sr = SemesterRegistration.objects.create(student=self.p3, semester=self.fall, route=self.route, stop=self.stop, status="Waitlisted")
        TransportRegistration.objects.create(student=self.p3, semester=self.fall, route=self.route, stop=self.stop, status="Ended")
        Waitlist.objects.create(registration=sr, position=1, status="cancelled")

    def test_history_groups_students_by_route_and_bus(self):
        body = self.client.get(f"/api/semesters/{self.fall.id}/history/").json()
        self.assertEqual(body["summary"]["registrations"], 3)
        self.assertEqual(body["summary"]["seated"], 2)
        self.assertEqual(body["summary"]["paid"], 1)
        self.assertEqual(body["summary"]["collected"], 50000)
        r1 = next(r for r in body["routes"] if r["route"] == "R-1")
        bus = r1["buses"][0]
        self.assertEqual((bus["bus"], bus["driver"]), ("BUS-1", "Driver One"))
        self.assertEqual([(s["roll_number"], s["seat"], s["payment"]) for s in bus["students"]],
                         [("23K-0001", 1, "Verified"), ("23K-0002", 2, "Unpaid")])
        self.assertEqual([(s["roll_number"], s["status"], s["waitlist"]) for s in r1["unseated"]],
                         [("23K-0003", "Ended", "cancelled #1")])

    def test_history_query_count_does_not_grow_with_students(self):
        with self.assertNumQueries(8):
            self.client.get(f"/api/semesters/{self.fall.id}/history/")
        for i in range(5):
            self.ride(self.student(f"23K-1{i:03d}"), self.fall, self.a2, i + 1)
        with self.assertNumQueries(8):
            self.client.get(f"/api/semesters/{self.fall.id}/history/")

    def test_history_uses_verified_fees_without_double_counting_paid_challans(self):
        FeeVerification.objects.create(student=self.p2, semester=self.fall, amount=45000)
        FeeVerification.objects.create(student=self.p3, semester=self.fall, amount=40000, is_verified=True)
        FeeVerification.objects.create(student=self.p3, semester=self.fall, amount=41000)
        body = self.client.get(f"/api/semesters/{self.fall.id}/history/").json()
        self.assertEqual(body["summary"]["paid"], 2)
        self.assertEqual(body["summary"]["collected"], 90000)
        r1 = next(r for r in body["routes"] if r["route"] == "R-1")
        self.assertEqual(r1["buses"][0]["students"][1]["payment"], "Unpaid")
        self.assertEqual(r1["unseated"][0]["payment"], "Verified")
        self.assertEqual(r1["unseated"][0]["amount"], "40000")

    def test_export_preserves_formula_like_names_as_text(self):
        self.p1.user.first_name = "=1+1"
        self.p1.user.last_name = ""
        self.p1.user.save(update_fields=["first_name", "last_name"])
        response = self.client.get(f"/api/semesters/{self.fall.id}/export/")
        workbook = load_workbook(BytesIO(response.content))
        cell = workbook["All students"]["D2"]
        self.assertEqual((cell.value, cell.data_type), ("=1+1", "s"))
        amount = workbook["All students"]["L2"]
        self.assertEqual((amount.value, amount.data_type), (50000, "n"))

    def test_history_includes_transport_only_registration_without_a_route(self):
        profile = self.student("23K-0004")
        TransportRegistration.objects.create(student=profile, semester=self.fall, stop=self.stop)
        body = self.client.get(f"/api/semesters/{self.fall.id}/history/").json()
        self.assertEqual(body["summary"]["registrations"], 4)
        self.assertEqual(body["summary"]["routes"], 2)
        route = next(r for r in body["routes"] if r["route_id"] is None)
        self.assertEqual(route["unseated"][0]["roll_number"], "23K-0004")
        self.assertIsNone(route["unseated"][0]["seat_action"])

    def test_export_is_a_workbook_with_a_sheet_per_bus(self):
        res = self.client.get(f"/api/semesters/{self.fall.id}/export/")
        self.assertEqual(res.status_code, 200)
        self.assertIn("Fall_2026", res["Content-Disposition"])
        wb = load_workbook(BytesIO(res.content))
        self.assertEqual(wb.sheetnames, ["Summary", "All students", "BUS-1 R-1", "BUS-2 R-2"])
        rows = list(wb["BUS-1 R-1"].iter_rows(min_row=3, values_only=True))
        self.assertEqual([r[1] for r in rows], ["23K-0001", "23K-0002"])
        self.assertEqual(wb["All students"].max_row, 4)  # header + 3 students


class DeleteTests(SemesterAdminFixture):
    def setUp(self):
        super().setUp()
        self.p1, self.p2 = self.student("23K-0001"), self.student("23K-0002")
        self.ride(self.p1, self.fall, self.a1, 1)
        self.waiting = SemesterRegistration.objects.create(student=self.p2, semester=self.fall, route=self.route, stop=self.stop, status="Waitlisted")
        Waitlist.objects.create(registration=self.waiting, position=1, status="waiting")
        self.complaint = Complaint.objects.create(submitted_by=self.p1.user, semester=self.fall, subject="Late bus")

    def test_preview_counts_what_will_go(self):
        body = self.client.get(f"/api/semesters/{self.fall.id}/delete-preview/").json()
        self.assertTrue(body["deletable"])
        self.assertEqual(body["counts"]["seat_allocations"], 1)
        self.assertEqual(body["counts"]["semester_registrations"], 2)
        self.assertEqual(body["counts"]["bus_assignments"], 2)
        self.assertEqual(body["kept"]["complaints_unlinked"], 1)

    def test_running_semester_cannot_be_deleted(self):
        current = Semester.objects.create(name="Now", start_date=_day(-5), end_date=_day(50))
        body = self.client.get(f"/api/semesters/{current.id}/delete-preview/").json()
        self.assertFalse(body["deletable"])
        res = self.client.delete(f"/api/semesters/{current.id}/?confirm=Now")
        self.assertEqual(res.status_code, 400)
        self.assertTrue(Semester.objects.filter(pk=current.pk).exists())

    def test_active_future_semester_counts_as_running(self):
        res = self.client.delete(f"/api/semesters/{self.spring.id}/?confirm=Spring 2027")
        self.assertEqual(res.status_code, 400)

    def test_unstarted_inactive_semester_can_be_deleted(self):
        draft = Semester.objects.create(name="Typo", start_date=_day(30), end_date=_day(90))
        self.assertEqual(self.client.delete(f"/api/semesters/{draft.id}/?confirm=Typo").status_code, 204)

    def test_delete_rechecks_whether_a_semester_was_activated(self):
        draft = Semester.objects.create(name="Draft", start_date=_day(30), end_date=_day(90))
        Semester.objects.filter(pk=draft.pk).update(is_active=True)
        with self.assertRaisesRegex(SemesterAdminError, "active semester"):
            delete_semester(draft, "Draft")
        self.assertTrue(Semester.objects.filter(pk=draft.pk).exists())

    def test_delete_needs_the_name_typed_back(self):
        res = self.client.delete(f"/api/semesters/{self.fall.id}/")
        self.assertEqual(res.status_code, 400)
        res = self.client.delete(f"/api/semesters/{self.fall.id}/?confirm=fall 2026")
        self.assertEqual(res.status_code, 400)
        self.assertTrue(Semester.objects.filter(pk=self.fall.pk).exists())

    def test_delete_removes_the_semester_data_but_not_the_fleet(self):
        res = self.client.delete(f"/api/semesters/{self.fall.id}/?confirm=Fall 2026")
        self.assertEqual(res.status_code, 204, res.content)
        self.assertFalse(Semester.objects.filter(pk=self.fall.pk).exists())
        for model in (SemesterRegistration, TransportRegistration, SeatAllocation, Challan, FeeVerification, Waitlist):
            self.assertEqual(model.objects.count(), 0, model.__name__)
        self.assertEqual(RouteAssignment.objects.filter(semester_id=self.fall.id).count(), 0)
        # Shared records stay.
        self.assertEqual(Bus.objects.count(), 2)
        self.assertEqual(Driver.objects.count(), 2)
        self.assertEqual(Route.objects.count(), 2)
        self.assertEqual(StudentProfile.objects.count(), 2)
        self.complaint.refresh_from_db()
        self.assertIsNone(self.complaint.semester)
        # One summary audit entry, not one per row.
        logs = AdminActivityLog.objects.filter(action="delete")
        self.assertEqual(logs.count(), 1)
        self.assertIn("Fall 2026", logs.get().description)


class SeatStudentTests(SemesterAdminFixture):
    """Students the old flow left without a seat can be seated from Semester History."""

    def setUp(self):
        super().setUp()
        # Fall is the running semester here, with one 2-seat bus on R-1.
        self.fall.end_date = _day(60)
        self.fall.is_active = True
        self.fall.save()
        self.spring.is_active = False
        self.spring.save()
        self.a1.is_active = True
        self.a1.save()

    def legacy(self, roll, status, paid, fee=45000):
        """A registration from before seats were allocated at registration time."""
        p = self.student(roll)
        sr = SemesterRegistration.objects.create(
            student=p, semester=self.fall, route=self.route, stop=self.stop,
            status="Confirmed" if paid else "Pending")
        tr = TransportRegistration.objects.create(
            student=p, semester=self.fall, route=self.route, stop=self.stop,
            status=status, fee_amount=fee, is_paid=paid)
        Challan.objects.create(registration=tr, student=p, amount=fee, status="paid" if paid else "unpaid")
        if paid:
            # bulk_create skips the post_save seat allocation: in May there was no bus
            # to seat them on, which is how these rows were left seatless.
            FeeVerification.objects.bulk_create([
                FeeVerification(student=p, semester=self.fall, amount=fee, is_verified=True)])
        return sr, tr

    def seat(self, sr):
        return self.client.post(f"/api/semesters/{self.fall.id}/seat-student/",
                                {"registration_id": sr.id}, format="json")

    def unseated_rows(self):
        body = self.client.get(f"/api/semesters/{self.fall.id}/history/").json()
        return body, {s["roll_number"]: s for r in body["routes"] for s in r["unseated"]}

    def test_history_offers_the_right_action(self):
        self.legacy("PAID", "Approved", paid=True)
        self.legacy("STUCK", "Pending", paid=False, fee=5000)
        self.legacy("GONE", "Cancelled", paid=False)
        body, rows = self.unseated_rows()
        self.assertEqual(rows["PAID"]["seat_action"], "seat")
        self.assertEqual(rows["STUCK"]["seat_action"], "allocate")
        self.assertIsNone(rows["GONE"]["seat_action"])
        self.assertEqual(body["summary"]["paid_without_seat"], 1)

    def test_paid_student_gets_a_seat_and_stays_approved(self):
        sr, tr = self.legacy("PAID", "Approved", paid=True)
        res = self.seat(sr)
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(res.json()["bus"], "BUS-1")
        self.assertEqual(SeatAllocation.objects.get(registration=sr).route_assignment, self.a1)
        tr.refresh_from_db()
        sr.refresh_from_db()
        self.assertEqual((tr.status, sr.status), ("Approved", "Confirmed"))

    def test_duplicate_registration_cannot_count_twice_or_receive_a_second_seat(self):
        original, _ = self.legacy("DUPLICATE", "Approved", paid=True)
        duplicate = SemesterRegistration.objects.create(
            student=original.student, semester=self.fall, route=self.route, stop=self.stop,
        )
        body, _ = self.unseated_rows()
        self.assertEqual(body["summary"]["paid"], 1)
        self.assertEqual(body["summary"]["paid_without_seat"], 1)
        self.assertEqual(self.seat(original).status_code, 200)
        self.assertEqual(self.seat(duplicate).status_code, 400)
        self.assertEqual(SeatAllocation.objects.filter(registration__student=original.student).count(), 1)
        body, unseated = self.unseated_rows()
        self.assertEqual(body["summary"]["paid_without_seat"], 0)
        self.assertIsNone(unseated["DUPLICATE"]["seat_action"])

    def test_paid_student_is_not_waitlisted_when_the_bus_is_full(self):
        for roll in ("F1", "F2"):
            self.ride(self.student(roll), self.fall, self.a1, seat=int(roll[1]))
        sr, _ = self.legacy("PAID", "Approved", paid=True)
        res = self.seat(sr)
        self.assertEqual(res.status_code, 400)
        self.assertIn("full", res.json()["detail"])
        self.assertFalse(Waitlist.objects.filter(registration=sr).exists())

    def test_stuck_pending_student_goes_through_the_normal_flow(self):
        sr, tr = self.legacy("STUCK", "Pending", paid=False, fee=5000)
        res = self.seat(sr)
        self.assertEqual(res.status_code, 200, res.content)
        tr.refresh_from_db()
        self.assertEqual(tr.status, "Seat Held")
        challan = Challan.objects.get(registration=tr)
        self.assertEqual(challan.amount, self.fall.transport_fee)  # not the old 5000
        self.assertIsNotNone(challan.payment_due_at)

    def test_stuck_pending_student_on_a_full_route_is_queued_and_not_charged(self):
        for roll in ("F1", "F2"):
            self.ride(self.student(roll), self.fall, self.a1, seat=int(roll[1]))
        sr, tr = self.legacy("STUCK", "Pending", paid=False, fee=5000)
        self.assertEqual(self.seat(sr).status_code, 200)
        tr.refresh_from_db()
        self.assertEqual(tr.status, "Waitlisted")
        self.assertFalse(Challan.objects.filter(registration=tr).exists())
        self.assertTrue(Waitlist.objects.filter(registration=sr).exists())

    def test_cancelled_or_seated_students_are_refused(self):
        sr, _ = self.legacy("GONE", "Cancelled", paid=False)
        self.assertEqual(self.seat(sr).status_code, 400)
        seated, _ = self.ride(self.student("SEATED"), self.fall, self.a1, seat=1)
        self.assertEqual(self.seat(seated).status_code, 400)

    def test_draft_route_cannot_offer_or_repair_a_seat(self):
        sr, _ = self.legacy("24K-0099", "Pending", paid=False)
        self.route.status = "draft"
        self.route.save(update_fields=["status"])
        _, unseated = self.unseated_rows()
        self.assertIsNone(unseated["24K-0099"]["seat_action"])
        self.assertEqual(self.seat(sr).status_code, 400)
        self.assertFalse(SeatAllocation.objects.filter(registration=sr).exists())

    def test_ended_semester_is_read_only(self):
        sr, _ = self.legacy("PAID", "Approved", paid=True)
        self.fall.end_date = _day(-1)
        self.fall.save()
        self.assertEqual(self.seat(sr).status_code, 400)
        self.assertFalse(SeatAllocation.objects.filter(registration=sr).exists())


class AdminVisibilityTests(SemesterAdminFixture):
    def test_students_list_says_which_applying_step(self):
        p = self.student("APP")
        TransportRegistration.objects.create(
            student=p, semester=self.spring, route=self.route, stop=self.stop, status="Seat Held")
        body = self.client.get("/api/students/").json()
        rows = {r["roll_number"]: r for r in (body["results"] if isinstance(body, dict) else body)}
        self.assertEqual(rows["APP"]["transport_status"], "applying")
        self.assertEqual(rows["APP"]["registration_status"], "Seat Held")

    def test_fee_list_includes_unpaid_challans_as_awaiting_payment(self):
        p = self.student("OWES")
        tr = TransportRegistration.objects.create(
            student=p, semester=self.spring, route=self.route, stop=self.stop, status="Seat Held")
        Challan.objects.create(registration=tr, student=p, amount=50000, status="unpaid")
        gone = TransportRegistration.objects.create(
            student=self.student("GONE"), semester=self.spring, route=self.route, stop=self.stop,
            status="Cancelled")
        Challan.objects.create(registration=gone, student=gone.student, amount=50000, status="unpaid")
        rows = self.client.get("/api/fee-verifications/list/").json()
        awaiting = [r for r in rows if r.get("awaiting_payment")]
        self.assertEqual([r["roll_number"] for r in awaiting], ["OWES"])
        self.assertEqual(awaiting[0]["registration_status"], "Seat Held")


class CurrentRegistrationFlagTests(SemesterAdminFixture):
    def test_only_the_running_semesters_registration_is_current(self):
        p = self.student("STU")
        for sem, status in ((self.fall, "Approved"), (self.spring, "Pending")):
            TransportRegistration.objects.create(
                student=p, semester=sem, route=self.route, stop=self.stop, status=status)
        self.client.force_authenticate(p.user)
        body = self.client.get("/api/transport-registrations/").json()
        rows = body["results"] if isinstance(body, dict) else body
        self.assertEqual({r["semester_name"]: r["is_current"] for r in rows},
                         {"Fall 2026": False, "Spring 2027": True})


class DeadlineTimeZoneTests(SemesterAdminFixture):
    def test_a_deadline_typed_in_the_form_means_karachi_time(self):
        # The admin form sends <input type="datetime-local"> text with no zone.
        res = self.client.patch(f"/api/semesters/{self.spring.id}/",
                                {"registration_deadline": "2027-01-31T23:59"}, format="json")
        self.assertEqual(res.status_code, 200, res.content)
        self.spring.refresh_from_db()
        self.assertEqual(self.spring.registration_deadline,
                         datetime.datetime(2027, 1, 31, 18, 59, tzinfo=datetime.timezone.utc))
        self.assertTrue(res.json()["registration_deadline"].startswith("2027-01-31T23:59"))


class DeactivatedSemesterTests(SemesterAdminFixture):
    """A semester switched off before its end date is over for payments and fee lists."""

    def setUp(self):
        super().setUp()
        self.p = self.student("OLD")
        self.tr = TransportRegistration.objects.create(
            student=self.p, semester=self.spring, route=self.route, stop=self.stop, status="Seat Held")
        Challan.objects.create(registration=self.tr, student=self.p, amount=50000, status="unpaid")
        self.spring.is_active = False  # deactivated, end date still ahead
        self.spring.save()

    def test_its_challans_cannot_be_paid(self):
        self.client.force_authenticate(self.p.user)
        res = self.client.post(f"/api/transport-registrations/{self.tr.id}/challan/pay/")
        self.assertEqual(res.status_code, 400, res.content)
        self.assertEqual(Challan.objects.get(registration=self.tr).status, "unpaid")

    def test_its_challans_are_not_awaiting_payment(self):
        rows = self.client.get("/api/fee-verifications/list/").json()
        self.assertFalse([r for r in rows if r.get("awaiting_payment")])


class PastSemesterIsHistoryTests(SemesterAdminFixture):
    """After an admin switches to a new semester, admin work lists show only it."""

    def setUp(self):
        super().setUp()
        # Spring is the running semester; Fall is over (fixture: inactive, ended).
        self.spring.start_date = _day(-1)
        self.spring.save()
        self.old_sr, _ = self.ride(self.student("FALL1"), self.fall, self.a1, seat=1)

    def test_bus_assignments_list_only_the_running_semester(self):
        a_new = RouteAssignment.objects.create(route=self.route, bus=self.bus2, driver=self.d2,
                                               semester=self.spring, is_active=True)
        self.ride(self.student("SPR1"), self.spring, a_new, seat=1)
        rows = self.client.get("/api/seat-allocations/current-allocations/").json()
        self.assertEqual([r["roll_number"] for r in rows], ["SPR1"])

    def test_old_route_change_request_is_not_open_and_cannot_be_approved(self):
        from apps.transport.models import RouteChangeRequest
        rcr = RouteChangeRequest.objects.create(
            registration=self.old_sr, current_route=self.route, requested_route=self.route2,
            requested_stop=self.stop, status="Pending")
        stats = self.client.get("/api/dashboard/").json()["stats"]
        self.assertEqual(stats["open_route_change_requests"], 0)
        res = self.client.post(f"/api/route-change-requests/{rcr.id}/approve/")
        self.assertEqual(res.status_code, 400, res.content)
        rcr.refresh_from_db()
        self.assertEqual(rcr.status, "Pending")
