"""Tests for the dashboard and the stamp clock (Stempeluhr)."""

import os
import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path

os.environ["VEHICLE_MANAGER_DATABASE_URI"] = "sqlite:///:memory:"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import normalizePhone, Order, TimeClock, User, Vehicle, WorkTime, app, db


class TimeClockTests(unittest.TestCase):
    def setUp(self):
        app.config.update(TESTING=True)
        self.context = app.app_context()
        self.context.push()
        db.drop_all()
        db.create_all()
        self.tech = User(name="Tina", email="t@example.test", passwordHash="x", role="technician")
        self.customer = User(name="Kurt", email="k@example.test", passwordHash="x", role="customer")
        vehicle = Vehicle(brand="VW", model="Golf", vin="V1")
        self.order = Order(title="Bremsen", vehicle=vehicle)
        db.session.add_all([self.tech, self.customer, vehicle, self.order])
        db.session.commit()
        self.client = app.test_client()

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.context.pop()

    def login(self, user):
        with self.client.session_transaction() as sess:
            sess["userId"] = user.id

    def test_order_page_shows_clock_card_and_customer_label(self):
        self.login(self.tech)
        html = self.client.get(f"/order/{self.order.id}").get_data(as_text=True)
        self.assertIn("Zeiterfassung", html)
        self.assertIn("Kunde", self.client.get("/").get_data(as_text=True))

    def test_start_stop_books_work_time(self):
        self.login(self.tech)
        self.client.post("/clock/start", data={"orderId": self.order.id, "description": "Montage"})
        clock = TimeClock.query.one()
        clock.startedAt = datetime.now() - timedelta(hours=1.5)
        db.session.commit()
        self.assertIn(b"Bremsen", self.client.get("/dashboard").data)
        self.client.post("/clock/stop")
        self.assertEqual(TimeClock.query.count(), 0)
        booked = WorkTime.query.one()
        self.assertEqual((booked.description, booked.person, booked.hours), ("Montage", "Tina", 1.5))

    def test_customer_cannot_start_clock(self):
        self.login(self.customer)
        self.client.post("/clock/start", data={"orderId": self.order.id})
        self.assertEqual(TimeClock.query.count(), 0)

    def test_closing_order_books_running_clock(self):
        self.login(self.tech)
        self.client.post("/clock/start", data={"orderId": self.order.id})
        self.client.post(f"/order/{self.order.id}/close")
        self.assertEqual((TimeClock.query.count(), WorkTime.query.count()), (0, 1))

    def test_user_detail_admin_only(self):
        admin = User(name="Ada", email="a@example.test", passwordHash="x", role="admin", isAdmin=True)
        db.session.add(admin)
        db.session.commit()
        self.login(self.tech)
        self.assertEqual(self.client.get(f"/users/{self.customer.id}").status_code, 302)
        self.login(admin)
        page = self.client.get(f"/users/{self.customer.id}")
        self.assertEqual(page.status_code, 200)
        self.assertIn(b"Kurt", page.data)
        self.assertIn(b"clock-search", self.client.get("/dashboard").data)

    def test_user_phone_city_and_edit_dialogs(self):
        admin = User(name="Ada", email="a2@example.test", passwordHash="x", role="admin", isAdmin=True)
        db.session.add(admin)
        db.session.commit()
        self.login(admin)
        self.client.post(f"/users/{self.customer.id}/edit", data={
            "name": "Kurt", "email": "k@example.test", "role": "customer", "phone": "0660/1234567", "city": "Linz"})
        self.assertIn(b"+43 660 1234567", self.client.get(f"/users/{self.customer.id}").data)
        db.session.add(WorkTime(description="Test", hours=1, person="Ada", order=self.order))
        db.session.commit()
        self.assertIn(b"edit-time-", self.client.get(f"/order/{self.order.id}").data)

    def test_phone_normalization(self):
        for raw in ("+43 660 1234567", "+436601234567", "0043 660 1234567", "0660/1234567", "0660 123 45 67", "(0660) 1234567"):
            self.assertEqual(normalizePhone(raw), "+43 660 1234567", raw)
        self.assertEqual(normalizePhone("01 5551234"), "+43 1 5551234")
        self.assertEqual(normalizePhone("+49 151 2345678"), "+49 1512345678")
        self.assertIsNone(normalizePhone("  "))
        for bad in ("abc", "123", "660123456", "+43 ++1"):
            with self.assertRaises(ValueError, msg=bad):
                normalizePhone(bad)

    def test_create_order_from_list(self):
        vehicle = Vehicle.query.one()
        self.login(self.customer)
        self.client.post("/orders/add", data={"vehicleId": vehicle.id, "title": "Nein"})
        self.assertEqual(Order.query.count(), 1)
        self.login(self.tech)
        self.assertIn(b"new-order-dialog", self.client.get("/orders").data)
        self.client.post("/orders/add", data={"vehicleId": vehicle.id, "title": "Neu"})
        self.assertEqual(Order.query.filter_by(title="Neu").count(), 1)


if __name__ == "__main__":
    unittest.main()
