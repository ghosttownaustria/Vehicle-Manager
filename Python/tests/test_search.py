"""Tests for the quick search over vehicles, orders, history and users."""

import os
import sys
import unittest
from datetime import date
from pathlib import Path

os.environ["VEHICLE_MANAGER_DATABASE_URI"] = "sqlite:///:memory:"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import Cost, Order, ServiceHistoryEntry, User, Vehicle, app, db


class SearchTests(unittest.TestCase):
    def setUp(self):
        app.config.update(TESTING=True)
        self.context = app.app_context()
        self.context.push()
        db.drop_all()
        db.create_all()
        self.admin = User(name="Anna Admin", email="a@example.test", passwordHash="x", role="admin", isAdmin=True)
        self.customer = User(name="Kurt Kunde", email="k@example.test", passwordHash="x", role="customer")
        own = Vehicle(brand="VW", model="Golf", vin="OWN-1", licensePlate="W 1 A")
        own.assignedUsers.append(self.customer)
        foreign = Vehicle(brand="Audi", model="A4", vin="FOREIGN-1")
        order = Order(title="Bremsen", vehicle=own)
        order.costs.append(Cost(description="Zahnriemen", amount=1, quantity=1, saleAmount=1))
        entry = ServiceHistoryEntry(
            vehicle=own, date=date(2026, 1, 1), mileage=1000,
            description="Kühlerschlauch getauscht", categories=["repair"], works=[],
        )
        db.session.add_all([self.admin, self.customer, own, foreign, order, entry])
        db.session.commit()
        self.client = app.test_client()

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.context.pop()

    def search(self, user, term):
        with self.client.session_transaction() as session:
            session["userId"] = user.id
        return {group["title"]: group["items"] for group in self.client.get("/search", query_string={"q": term}).get_json()}

    def test_admin_finds_all_kinds(self):
        self.assertIn("Fahrzeuge", self.search(self.admin, "foreign"))
        self.assertIn("Aufträge", self.search(self.admin, "bremsen"))
        self.assertEqual(self.search(self.admin, "zahnriemen"), {})  # Positionen werden nicht gesucht
        self.assertIn("Servicehistorie", self.search(self.admin, "kühler"))
        self.assertIn("Benutzer", self.search(self.admin, "kurt"))
        self.assertIn("Aufträge", self.search(self.admin, "kurt"))  # Auftrag an Kurts Fahrzeug

    def test_customer_only_sees_own_data_and_no_users(self):
        self.assertEqual(self.search(self.customer, "foreign"), {})
        self.assertIn("Fahrzeuge", self.search(self.customer, "own-1"))
        self.assertNotIn("Benutzer", self.search(self.customer, "kurt"))

    def test_empty_query_returns_nothing(self):
        self.assertEqual(self.search(self.admin, " "), {})


if __name__ == "__main__":
    unittest.main()
