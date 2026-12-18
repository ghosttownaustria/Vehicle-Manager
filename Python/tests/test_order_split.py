"""Tests for the income split ("Aufteilung") of the order PDF."""

import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace as Obj

os.environ["VEHICLE_MANAGER_DATABASE_URI"] = "sqlite:///:memory:"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pdfReports import buildOrderPdf, calculateSplit, splitByWeights


def makeOrder(costs=(), times=(), incomes=()):
    return Obj(
        costs=[Obj(person=p, purchaseTotal=v, amount=v) for p, v in costs],
        times=[Obj(person=p, hours=h) for p, h in times],
        incomes=[Obj(person=p, amount=v) for p, v in incomes],
        attachedVehicles=[],
    )


class OrderSplitTests(unittest.TestCase):
    def test_expenses_are_refunded_first_then_remainder_by_work_value(self):
        order = makeOrder(
            costs=[("A", 50), ("B", 100)],
            times=[("A", 2), ("B", 1)],
            incomes=[("Kunde", 300)],
        )
        rows = {r["person"]: r for r in calculateSplit(order, {"A": 30, "B": 30})}
        # Remainder 150 shared 2:1 by work value (60 : 30).
        self.assertEqual(rows["A"]["share"], 100)
        self.assertEqual(rows["B"]["share"], 50)
        self.assertEqual(rows["A"]["payout"], 150)
        self.assertEqual(rows["B"]["payout"], 150)

    def test_different_hourly_rates_change_the_shares(self):
        order = makeOrder(times=[("A", 1), ("B", 1)], incomes=[("X", 90)])
        rows = {r["person"]: r for r in calculateSplit(order, {"A": 20, "B": 40})}
        self.assertEqual(rows["A"]["share"], 30)
        self.assertEqual(rows["B"]["share"], 60)

    def test_falls_back_to_hours_without_rates_and_to_equal_without_hours(self):
        order = makeOrder(times=[("A", 3), ("B", 1)], incomes=[("X", 80)])
        rows = {r["person"]: r for r in calculateSplit(order)}
        self.assertEqual((rows["A"]["share"], rows["B"]["share"]), (60, 20))

        order = makeOrder(costs=[("A", 10), ("B", 10)], incomes=[("X", 100)])
        rows = {r["person"]: r for r in calculateSplit(order)}
        self.assertEqual((rows["A"]["payout"], rows["B"]["payout"]), (50, 50))

    def test_payouts_always_add_up_to_income(self):
        order = makeOrder(
            costs=[("A", 0.01)],
            times=[("A", 1), ("B", 1), ("C", 1)],
            incomes=[("X", 100)],
        )
        rows = calculateSplit(order, {"A": 1, "B": 1, "C": 1})
        self.assertAlmostEqual(sum(r["payout"] for r in rows), 100, places=2)

    def test_loss_is_shared_negatively(self):
        order = makeOrder(
            costs=[("A", 100)], times=[("A", 1), ("B", 1)], incomes=[("X", 40)]
        )
        rows = {r["person"]: r for r in calculateSplit(order, {"A": 10, "B": 10})}
        self.assertEqual(rows["A"]["share"], -30)
        self.assertEqual(rows["B"]["share"], -30)

    def test_blank_person_is_grouped_and_empty_order_has_no_rows(self):
        order = makeOrder(costs=[("", 5)], times=[(" ", 1)], incomes=[("", 5)])
        self.assertEqual(calculateSplit(order)[0]["person"], "Ohne Zuordnung")
        self.assertEqual(calculateSplit(makeOrder()), [])

    def test_split_by_weights_keeps_total(self):
        self.assertEqual(sum(splitByWeights(1000, [1, 1, 1])), 1000)
        self.assertEqual(splitByWeights(-100, [1, 1]), [-50, -50])

    def test_pdf_is_built_with_split_section(self):
        from app import Cost, Income, Order, Vehicle, WorkTime, app, db

        with app.app_context():
            db.drop_all()
            db.create_all()
            vehicle = Vehicle(brand="VW", model="Golf", vin="SPLIT-1")
            order = Order(title="Split", vehicle=vehicle)
            order.costs.append(Cost(description="Teil", amount=50, person="A"))
            order.times.append(WorkTime(description="Arbeit", hours=2, person="A"))
            order.incomes.append(Income(description="Kunde", amount=300))
            db.session.add_all([vehicle, order])
            db.session.commit()
            buffer = buildOrderPdf(order, (50, 300, 2, 250), {"A": 30})
            self.assertEqual(buffer.read(4), b"%PDF")
            db.session.remove()
            db.drop_all()


if __name__ == "__main__":
    unittest.main()
