"""Tests for stored spare parts and copying them into an order."""

import os
import sys
import unittest
from pathlib import Path

os.environ["VEHICLE_MANAGER_DATABASE_URI"] = "sqlite:///:memory:"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import Cost, Order, SparePart, User, Vehicle, app, db


class SparePartTests(unittest.TestCase):
    def setUp(self):
        app.config.update(TESTING=True)
        self.context = app.app_context()
        self.context.push()
        db.drop_all()
        db.create_all()
        admin = User(name="Admin", email="admin@example.test", passwordHash="unused", role="admin", isAdmin=True)
        self.order = Order(title="Service", vehicle=Vehicle(brand="VW", model="Golf", vin="TEST-ONE"))
        db.session.add_all([admin, self.order])
        db.session.commit()
        self.client = app.test_client()
        with self.client.session_transaction() as session:
            session["userId"] = admin.id
        self.client.post("/spare_parts", data={
            "description": "Ölfilter", "quantity": "1", "amount": "12", "saleAmount": "18",
            "discount": "0", "manualFields": '{"ekGross": "12", "vkGross": "18", "price": "18"}',
        })
        self.part = SparePart.query.one()

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.context.pop()

    def add(self, quantity):
        return self.client.post(f"/order/{self.order.id}/add_spare_parts", data={
            "partId": str(self.part.id), f"quantity_{self.part.id}": quantity,
        })

    def test_pages_render(self):
        self.assertIn("Ölfilter", self.client.get("/spare_parts").get_data(as_text=True))
        self.assertIn(b'id="dialog-parts"', self.client.get(f"/order/{self.order.id}").data)

    def stock(self):
        db.session.expire_all()
        return db.session.get(SparePart, self.part.id).stock

    def book(self, amount, direction):
        self.client.post(f"/spare_parts/{self.part.id}/stock", data={"amount": amount, "direction": direction})
        return self.stock()

    def test_manual_booking(self):
        self.assertEqual(self.book("5", "in"), 5)
        self.assertEqual(self.book("2", "out"), 3)
        for amount, direction in (("4", "out"), ("-1", "in"), ("nan", "in"), ("abc", "in"), ("1", "")):
            self.assertEqual(self.book(amount, direction), 3)
        self.client.post(f"/spare_parts/{self.part.id}/edit", data={"description": "Filter", "stock": "99"})
        self.assertEqual(self.stock(), 3)

    def test_untracked_part_ignores_stock(self):
        self.client.post(f"/spare_parts/{self.part.id}/edit", data={"description": "Filter", "stock": "-"})
        self.assertEqual(self.stock(), -1)
        self.assertEqual(self.book("5", "in"), -1)
        self.add("3")
        self.assertEqual((Cost.query.one().quantity, self.stock()), (3, -1))
        self.client.post(f"/delete_cost/{Cost.query.one().id}")
        self.assertEqual(self.stock(), -1)
        self.assertNotIn("stock-part-", self.client.get("/spare_parts").get_data(as_text=True))
        self.client.post(f"/spare_parts/{self.part.id}/edit", data={"description": "Filter", "stock": "4"})
        self.assertEqual(self.stock(), 4)

    def test_part_can_be_created_untracked(self):
        self.client.post("/spare_parts", data={"description": "Reifenwechsel", "stock": "-1",
                                                "amount": "0", "saleAmount": "30"})
        self.assertEqual(SparePart.query.filter_by(description="Reifenwechsel").one().stock, -1)

    def test_order_positions_follow_stock(self):
        self.book("5", "in")
        self.add("3")
        self.assertEqual(self.stock(), 2)
        cost = Cost.query.one()
        self.client.post(f"/edit_cost/{cost.id}", data={"description": "Ölfilter", "quantity": "4"})
        self.assertEqual(self.stock(), 1)
        self.client.post(f"/delete_cost/{cost.id}")
        self.assertEqual(self.stock(), 5)

    def test_outside_part_leaves_stock_alone(self):
        self.book("5", "in")
        self.client.post(f"/order/{self.order.id}/add_spare_parts", data={
            "partId": str(self.part.id), f"quantity_{self.part.id}": "3", f"outside_{self.part.id}": "on",
        })
        self.assertEqual((Cost.query.one().quantity, self.stock()), (3, 5))
        self.client.post(f"/delete_cost/{Cost.query.one().id}")
        self.assertEqual(self.stock(), 5)

    def test_no_position_beyond_stock(self):
        self.add("1")
        self.assertEqual((Cost.query.count(), self.stock()), (0, 0))
        self.book("2", "in")
        self.add("2")
        cost = Cost.query.one()
        self.client.post(f"/edit_cost/{cost.id}", data={"description": "Ölfilter", "quantity": "3"})
        self.assertEqual((Cost.query.one().quantity, self.stock()), (2, 0))

    def test_part_is_copied_with_chosen_quantity(self):
        self.book("5", "in")
        self.add("3")
        cost = Cost.query.one()
        self.assertEqual((cost.description, cost.quantity, cost.price), ("Ölfilter", 3, 54))
        self.assertNotIn("price", cost.manualFields)
        self.client.post(f"/spare_parts/{self.part.id}/delete")
        self.assertEqual(Cost.query.count(), 1)

    def test_invalid_quantity_or_closed_order_adds_nothing(self):
        for quantity in ("0", "-1", "abc", "nan", "inf"):
            self.add(quantity)
        self.order.isClosed = True
        db.session.commit()
        self.add("1")
        self.assertEqual(Cost.query.count(), 0)


if __name__ == "__main__":
    unittest.main()
