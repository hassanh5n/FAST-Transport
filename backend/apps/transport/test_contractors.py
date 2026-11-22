"""Tests for contractors: assignment guard and route plans carrying the contractor."""
from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from rest_framework.test import APITestCase

from . import route_plans
from .models import AdminProfile, Bus, Contractor, Driver, Route, RouteAssignment, RoutePlan, Semester


class ContractorTests(APITestCase):
    def setUp(self):
        boss = User.objects.create_user("boss", password="Str0ng!pass9", is_staff=True)
        AdminProfile.objects.create(user=boss, is_super_admin=True)
        self.client.force_authenticate(boss)
        self.jadoon = Contractor.objects.get(name="Jadoon")  # seeded by migration 0024
        self.nadeem = Contractor.objects.get(name="Nadeem")
        self.semester = Semester.objects.create(name="Fall", is_active=True)

    def assign(self, route, bus, driver):
        return self.client.post("/api/route-assignments/", {
            "route_id": route.id, "bus_id": bus.id, "driver_id": driver.id, "semester_id": self.semester.id,
        })

    def test_contractors_are_listed(self):
        names = [item["name"] for item in self.client.get("/api/contractors/").json()]
        self.assertEqual(names, ["Jadoon", "Nadeem"])

    def test_assignment_must_stay_within_one_contractor(self):
        route = Route.objects.create(name="Jadoon R-17", contractor=self.jadoon)
        nadeem_bus = Bus.objects.create(bus_number="N-1", capacity=40, contractor=self.nadeem)
        driver = Driver.objects.create(name="Ali", contractor=self.jadoon)
        response = self.assign(route, nadeem_bus, driver)
        self.assertEqual(response.status_code, 400)
        self.assertIn("same contractor", str(response.json()))

        jadoon_bus = Bus.objects.create(bus_number="J-1", capacity=40, contractor=self.jadoon)
        self.assertEqual(self.assign(route, jadoon_bus, driver).status_code, 201)
        # A bus with no contractor yet is still allowed.
        other = Route.objects.create(name="Jadoon R-2", contractor=self.jadoon)
        loose = Driver.objects.create(name="Bilal")
        self.assertEqual(self.assign(other, Bus.objects.create(bus_number="X-1", capacity=40), loose).status_code, 201)

    def test_plan_sets_contractor_from_file_or_route_name(self):
        plan = RoutePlan.objects.create(name="Fall 2026", data={"routes": [
            {"name": "Jadoon R-17", "description": "x", "status": "published", "contractor": None, "stops": []},
            {"name": "Express 1", "description": "x", "status": "published", "contractor": "nadeem", "stops": []},
            {"name": "Shuttle", "description": "x", "status": "published", "contractor": None, "stops": []},
        ]})
        route_plans.activate(plan)
        self.assertEqual(Route.objects.get(name="Jadoon R-17").contractor, self.jadoon)
        self.assertEqual(Route.objects.get(name="Express 1").contractor, self.nadeem)
        self.assertIsNone(Route.objects.get(name="Shuttle").contractor)

        snapshot = route_plans.snapshot_live()
        self.assertEqual({r["name"]: r["contractor"] for r in snapshot["routes"]}["Express 1"], "Nadeem")
        self.assertIn("contractor", route_plans.export_csv(plan).splitlines()[0])

    def test_unknown_contractor_blocks_activation(self):
        plan = RoutePlan.objects.create(name="Bad", data={"routes": [
            {"name": "R1", "description": "x", "status": "published", "contractor": "Nobody", "stops": []},
        ]})
        with self.assertRaises(route_plans.PlanError):
            route_plans.activate(plan)

    def test_create_edit_with_phone_and_counts(self):
        created = self.client.post("/api/contractors/", {"name": " Hamza ", "phone": "0300-1234567"})
        self.assertEqual(created.status_code, 201, created.json())
        self.assertEqual(created.json()["name"], "Hamza")
        hamza = Contractor.objects.get(name="Hamza")
        Bus.objects.create(bus_number="H-1", capacity=40, contractor=hamza)
        Bus.objects.create(bus_number="H-2", capacity=40, contractor=hamza, is_active=False)
        Driver.objects.create(name="Ali", contractor=hamza)

        row = {r["name"]: r for r in self.client.get("/api/contractors/").json()}["Hamza"]
        self.assertEqual((row["bus_count"], row["active_bus_count"], row["driver_count"]), (2, 1, 1))
        self.assertEqual(row["phone"], "0300-1234567")

        edited = self.client.patch(f"/api/contractors/{hamza.id}/", {"phone": "+92 321 7654321"})
        self.assertEqual(edited.status_code, 200)
        self.assertEqual(self.client.patch(f"/api/contractors/{hamza.id}/", {"phone": "call me"}).status_code, 400)
        self.assertEqual(self.client.post("/api/contractors/", {"name": "jadoon"}).status_code, 400)

    def test_delete_removes_buses_and_keeps_drivers_and_routes(self):
        route = Route.objects.create(name="Jadoon R-1", contractor=self.jadoon)
        bus = Bus.objects.create(bus_number="J-9", capacity=40, contractor=self.jadoon)
        driver = Driver.objects.create(name="Ali", contractor=self.jadoon)
        RouteAssignment.objects.create(route=route, bus=bus, driver=driver, semester=self.semester)

        impact = self.client.get(f"/api/contractors/{self.jadoon.id}/delete-impact/").json()
        self.assertEqual((impact["buses"], impact["assignments"], impact["drivers"]), (["J-9"], 1, 1))

        response = self.client.delete(f"/api/contractors/{self.jadoon.id}/")
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Contractor.objects.filter(pk=self.jadoon.id).exists())
        self.assertFalse(Bus.objects.filter(pk=bus.id).exists())
        self.assertFalse(RouteAssignment.objects.exists())
        driver.refresh_from_db(); route.refresh_from_db()
        self.assertIsNone(driver.contractor)
        self.assertIsNone(route.contractor)

    def test_renamed_contractor_keeps_its_plans(self):
        upload = self.client.post("/api/route-plans/import/", {"file": SimpleUploadedFile(
            "p.csv", b"route_name,contractor,name,latitude,longitude\nExpress 1,Nadeem,Stop A,24.9,67.1\n")},
            format="multipart")
        self.assertEqual(upload.status_code, 201, upload.content)
        plan = RoutePlan.objects.get(pk=upload.data["id"])
        self.assertEqual(plan.data["routes"][0]["contractor_id"], self.nadeem.id)

        self.client.patch(f"/api/contractors/{self.nadeem.id}/", {"name": "Nadeem Transport"})
        detail = self.client.get(f"/api/route-plans/{plan.id}/").data
        self.assertEqual(detail["routes"][0]["contractor"], "Nadeem Transport")  # shows the new name
        self.assertNotIn("contractor_id", self.client.get(f"/api/route-plans/{plan.id}/export/?file=json").content.decode())

        route_plans.activate(plan)  # used to fail with 'unknown contractor "Nadeem"'
        self.assertEqual(Route.objects.get(name="Express 1").contractor, self.nadeem)
