"""Tests for reusable standard positions (spare parts)."""

import json
import os
import sys
import unittest
from pathlib import Path

os.environ["VEHICLE_MANAGER_DATABASE_URI"] = "sqlite:///:memory:"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import Order, StandardPosition, User, Vehicle, app, db


class StandardPositionTests(unittest.TestCase):
    def setUp(self):
        app.config.update(TESTING=True)
        self.context = app.app_context()
        self.context.push()
        db.drop_all()
        db.create_all()
        admin = User(
            name="Admin", email="admin@example.test", passwordHash="unused",
            role="admin", isAdmin=True,
        )
        vehicle = Vehicle(brand="VW", model="Golf", vin="TEST-ONE")
        self.order = Order(title="Inspektion", vehicle=vehicle)
        db.session.add_all([admin, vehicle, self.order])
        db.session.commit()
        self.client = app.test_client()
        with self.client.session_transaction() as session:
            session["userId"] = admin.id

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.context.pop()

    def createOilFilter(self):
        self.client.post(
            "/standard_positions",
            data={"description": "Oelfilter", "amount": "5.00",
                  "saleAmount": "12.00", "discount": "1.50"},
        )

    def test_create_stores_prices_without_quantity(self):
        self.createOilFilter()
        position = StandardPosition.query.one()
        self.assertEqual(
            (position.description, position.amount, position.saleAmount, position.discount),
            ("Oelfilter", 5.0, 12.0, 1.5),
        )

    def test_edit_and_delete(self):
        self.createOilFilter()
        positionId = StandardPosition.query.one().id
        self.client.post(
            f"/standard_positions/{positionId}/edit",
            data={"description": "Oelfilter neu", "amount": "6", "saleAmount": "13", "discount": "0"},
        )
        self.assertEqual(db.session.get(StandardPosition, positionId).description, "Oelfilter neu")
        self.client.post(f"/standard_positions/{positionId}/delete")
        self.assertEqual(StandardPosition.query.count(), 0)

    def test_manual_fields_are_stored_and_sanitized(self):
        self.client.post(
            "/standard_positions",
            data={"description": "Teil", "amount": "5", "saleAmount": "12", "discount": "0",
                  "manualFields": '{"ekGross": 5, "markupPct": 140, "evil": 1, "price": "x"}'},
        )
        self.assertEqual(
            json.loads(StandardPosition.query.one().manualFields),
            {"ekGross": 5, "markupPct": 140},
        )
        self.client.post(
            "/standard_positions",
            data={"description": "Kaputt", "manualFields": "not json"},
        )
        self.assertEqual(StandardPosition.query.filter_by(description="Kaputt").one().manualFields, "{}")

    def test_pages_render_and_order_offers_dropdown(self):
        self.createOilFilter()
        positionId = StandardPosition.query.one().id
        self.assertEqual(self.client.get("/standard_positions").status_code, 200)
        self.assertEqual(
            self.client.get(f"/standard_positions/{positionId}/edit").status_code, 200
        )
        html = self.client.get(f"/order/{self.order.id}").get_data(as_text=True)
        self.assertIn("data-standard-position-picker", html)
        self.assertIn('data-sale-amount="12.00"', html)


if __name__ == "__main__":
    unittest.main()
