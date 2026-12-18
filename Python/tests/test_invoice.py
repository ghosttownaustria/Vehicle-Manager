"""Tests for invoice printing and quantity-aware purchase totals."""

import os
import sys
import unittest
from pathlib import Path

os.environ["VEHICLE_MANAGER_DATABASE_URI"] = "sqlite:///:memory:"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import Cost, Income, Invoice, Order, User, Vehicle, WorkTime, app, db, directOrderTotals


class InvoiceTests(unittest.TestCase):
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
        self.order.costs.append(
            Cost(description="Oel", amount=10, quantity=3, saleAmount=15)
        )
        self.order.times.append(WorkTime(description="Wechsel", hours=1.5))
        db.session.add_all([admin, vehicle, self.order])
        db.session.commit()
        self.client = app.test_client()
        with self.client.session_transaction() as session:
            session["userId"] = admin.id

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.context.pop()

    def test_description_only_edit_keeps_title_and_date(self):
        before = (self.order.title, self.order.date)
        self.client.post(f"/order/{self.order.id}/edit", data={"description": "a\nb"})
        self.assertEqual(self.order.description, "a\nb")
        self.assertEqual((self.order.title, self.order.date), before)
        html = self.client.get(f"/order/{self.order.id}").get_data(as_text=True)
        self.assertIn('id="dialog-description"', html)

    def test_purchase_total_uses_quantity(self):
        self.assertEqual(directOrderTotals(self.order)[0], 30)

    def test_invoice_prefills_hourly_rate_of_worker(self):
        worker = User.query.filter_by(email="admin@example.test").first()
        worker.hourlyRate = 85.5
        self.order.times[0].person = "Admin"
        db.session.commit()
        response = self.client.get(f"/order/{self.order.id}/invoice")
        self.assertIn(b'name="workerRate" value="85.50"', response.data)

    def test_admin_can_save_hourly_rate(self):
        admin = User.query.filter_by(email="admin@example.test").first()
        response = self.client.post(
            f"/users/{admin.id}/edit",
            data={"name": "Admin", "email": "admin@example.test",
                  "role": "admin", "hourlyRate": "72,5"},
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(User.query.get(admin.id).hourlyRate, 72.5)

    def test_invoice_form_renders(self):
        response = self.client.get(f"/order/{self.order.id}/invoice")
        self.assertEqual(response.status_code, 200)
        self.assertNotIn(b">EK<", response.data)

    def test_non_billable_time_is_unchecked_on_invoice(self):
        self.order.times.append(
            WorkTime(description="Kulanz", hours=2, isBillable=False)
        )
        db.session.commit()
        html = self.client.get(f"/order/{self.order.id}/invoice").get_data(as_text=True)
        rows = [row for row in html.split("<tr>") if 'data-hours="' in row]
        self.assertEqual(len(rows), 2)
        self.assertIn(" checked", rows[0])
        self.assertNotIn(" checked", rows[1])
        self.assertIn('name="workerHours" value="1.5"', html)

    def test_order_page_shows_actual_and_billable_hours(self):
        self.order.times.append(
            WorkTime(description="Kulanz", hours=2, isBillable=False)
        )
        db.session.commit()
        html = self.client.get(f"/order/{self.order.id}").get_data(as_text=True)
        # Kennzahlenleiste: tatsächliche Stunden mit verrechneten daneben.
        self.assertIn('<div class="stat-label">Arbeitszeit</div>', html)
        self.assertIn("· 1,50 h verrechnet", html)
        self.assertIn("3,50 h tatsächlich · 1,50 h verrechnet", html)

    def test_new_work_time_is_billable_by_default(self):
        self.assertTrue(self.order.times[0].isBillable)

    def test_price_uses_per_unit_discount(self):
        cost = self.order.costs[0]
        cost.discount = 2
        self.assertAlmostEqual(cost.price, 3 * (15 - 2 * 1.2))

    def test_cost_form_stores_gross_prices_and_discount(self):
        response = self.client.post(
            f"/order/{self.order.id}",
            data={
                "cost_submit": "1", "description": "Filter", "quantity": "2",
                "amount": "11,90", "saleAmount": "23.80", "discount": "1,80",
            },
        )
        self.assertEqual(response.status_code, 302)
        cost = Cost.query.filter_by(description="Filter").one()
        self.assertEqual((cost.amount, cost.saleAmount, cost.discount), (11.9, 23.8, 1.8))
        self.assertEqual(cost.listPrice, 47.6)
        self.assertEqual(cost.price, 43.27)
        self.assertEqual(cost.discountTotal, 4.33)

    def test_manual_price_fields_survive_save_and_give_exact_price(self):
        manual = '{"vkGross":"10","price":"100"}'
        self.client.post(
            f"/order/{self.order.id}",
            data={
                "cost_submit": "1", "description": "Filter", "quantity": "10",
                "amount": "0", "saleAmount": "10", "discount": str(8.33 - 100 / 12),
                "manualFields": manual,
            },
        )
        cost = Cost.query.filter_by(description="Filter").one()
        self.assertEqual((cost.manualFields, cost.price), (manual, 100))
        html = self.client.get(f"/edit_cost/{cost.id}").get_data(as_text=True)
        self.assertIn("&#34;price&#34;:&#34;100&#34;", html)

    def test_invoice_rows_show_list_price_and_discount_line(self):
        from pdfReports import invoiceRows

        cost = self.order.costs[0]
        cost.discount = 2
        rows = invoiceRows([cost], [], [("Rabatt Oel", False, 7.2, "all", 720)], 0)
        self.assertEqual(rows[0][3:], ("15,00 €", "45,00 €"))
        self.assertIn(("sum", "Summe Teile", "", "", "45,00 €"), rows)
        self.assertIn(("row", "Rabatt Oel", "", "", "-7,20 €"), rows)

    def test_invoice_pdf_includes_position_discount(self):
        self.order.costs[0].discount = 2
        db.session.commit()
        response = self.client.post(
            f"/order/{self.order.id}/invoice",
            data={"cost_id": [str(self.order.costs[0].id)]},
        )
        self.assertTrue(self.savedPdf(response).startswith(b"%PDF"))

    def test_invoice_pdf_is_generated(self):
        response = self.client.post(
            f"/order/{self.order.id}/invoice",
            data={"cost_id": [str(self.order.costs[0].id)], "workerName": ["Max", "Eva"], "workerHours": ["1", "0.5"], "workerTotal": ["60", "30"]},
        )
        self.assertTrue(self.savedPdf(response).startswith(b"%PDF"))

    def test_discounts_and_cent_rounding(self):
        from pdfReports import calculateInvoiceDiscounts

        lines, rounding = calculateInvoiceDiscounts(
            40, 60, [("Stammkunde", True, 10, "all"), ("Kulanz", False, 2.66, "all")]
        )
        self.assertEqual(lines, [("Stammkunde", 1000), ("Kulanz", 266)])
        self.assertEqual(rounding, 4)
        self.assertEqual(calculateInvoiceDiscounts(12.34, 0, [])[1], 4)

    def test_percent_discount_scope(self):
        from pdfReports import calculateInvoiceDiscounts

        lines, _ = calculateInvoiceDiscounts(
            40, 60, [("T", True, 10, "parts"), ("A", True, 10, "work")]
        )
        self.assertEqual(lines, [("T", 400), ("A", 600)])

    def test_invoice_pdf_with_discounts(self):
        response = self.client.post(
            f"/order/{self.order.id}/invoice",
            data={
                "cost_id": [str(self.order.costs[0].id)], "workerName": ["Max"], "workerHours": ["1.5"],
                "workerTotal": ["90"], "discountDescription": ["A", "B"],
                "discountType": ["percent", "amount"], "discountScope": ["parts", "all"], "discountValue": ["5", "1,11"],
            },
        )
        self.assertTrue(self.savedPdf(response).startswith(b"%PDF"))

    def createInvoice(self):
        self.client.post(f"/order/{self.order.id}/invoice", data={
            "cost_id": [str(item.id) for item in self.order.costs],
            "time_id": [str(item.id) for item in self.order.times],
            "workerName": ["Max"], "workerHours": ["1.5"], "workerTotal": ["90"],
        })
        return Invoice.query.order_by(Invoice.id.desc()).first()

    def test_paid_invoice_books_income_and_hides_paid_items(self):
        invoice = self.createInvoice()
        self.assertEqual(invoice.amount, 135)
        self.assertFalse(self.order.costs[0].isPaid)
        self.client.post(f"/invoice/{invoice.id}/paid", data={"isPaid": "on"})
        income = Income.query.one()
        self.assertEqual((income.amount, income.paidInvoice), (135, invoice))
        self.assertTrue(self.order.costs[0].isPaid and self.order.times[0].isPaid)

        self.client.post(f"/delete_income/{income.id}")
        self.assertEqual(Income.query.count(), 1)

        html = self.client.get(f"/order/{self.order.id}/invoice").get_data(as_text=True)
        for name in ("cost_id", "time_id", "income_id"):
            self.assertNotIn(f'name="{name}"', html)
        self.order.vehicle.assignedUsers = [User.query.one()]
        db.session.commit()
        for url in ("/invoices?status=paid", f"/order/{self.order.id}", "/users/1"):
            self.assertIn(f"/invoice/{invoice.id}/pdf", self.client.get(url).get_data(as_text=True))

        self.client.post(f"/invoice/{invoice.id}/paid")
        self.assertEqual(Income.query.count(), 0)
        self.assertFalse(self.order.costs[0].isPaid)

    def test_same_items_cannot_be_paid_twice(self):
        first, second = self.createInvoice(), self.createInvoice()
        for invoice in (first, second):
            self.client.post(f"/invoice/{invoice.id}/paid", data={"isPaid": "on"})
        self.assertEqual(Income.query.count(), 1)
        self.assertFalse(second.isPaid)

    def test_payment_date_tabs_and_cancel(self):
        invoice = self.createInvoice()
        url = f"/invoice/{invoice.id}/pdf"
        self.assertIn(url, self.client.get("/invoices").get_data(as_text=True))
        self.client.post(f"/invoice/{invoice.id}/paid", data={"isPaid": "on", "paidAt": "2026-01-02T13:45"})
        self.assertEqual(Income.query.one().date.isoformat(), "2026-01-02T13:45:00")
        self.assertNotIn(url, self.client.get("/invoices").get_data(as_text=True))
        self.assertIn(url, self.client.get("/invoices?status=paid").get_data(as_text=True))
        self.client.post(f"/invoice/{invoice.id}/cancel")
        self.assertEqual((Invoice.query.count(), Income.query.count()), (0, 0))
        self.assertFalse(self.order.costs[0].isPaid)

    def test_closed_order_locks_invoices(self):
        invoice = self.createInvoice()
        self.assertIn("noch offen", self.client.get(f"/order/{self.order.id}").get_data(as_text=True))
        self.client.post(f"/invoice/{invoice.id}/paid", data={"isPaid": "on"})
        self.order.isClosed = True
        db.session.commit()
        self.client.post(f"/invoice/{invoice.id}/paid")
        self.client.post(f"/invoice/{invoice.id}/cancel")
        self.assertTrue(invoice.isPaid)
        self.assertEqual((Invoice.query.count(), Income.query.count()), (1, 1))
        self.assertIn('disabled title="Auftrag ist geschlossen"', self.client.get("/invoices?status=paid").get_data(as_text=True))

    def test_close_dialog_requires_confirmation_per_warning(self):
        checkbox = '<input type="checkbox" required>'
        url = f"/order/{self.order.id}"
        self.assertIn("im Minus", self.client.get(url).get_data(as_text=True))
        self.createInvoice()
        self.assertEqual(self.client.get(url).get_data(as_text=True).count(checkbox), 2)

    def test_open_invoices_of_closed_orders_are_archived(self):
        url = f"/invoice/{self.createInvoice().id}/pdf"
        self.order.isClosed = True
        db.session.commit()
        self.assertNotIn(url, self.client.get("/invoices").get_data(as_text=True))
        self.assertIn(url, self.client.get("/invoices?status=archive").get_data(as_text=True))

    def test_invoices_survive_backup_and_vehicle_delete(self):
        import tempfile
        from databaseManager import exportJson, importJson

        invoice = self.createInvoice()
        self.client.post(f"/invoice/{invoice.id}/paid", data={"isPaid": "on"})
        pdf = invoice.pdf
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "export.json"
            exportJson(path)
            self.assertTrue(importJson(path, replaceExisting=True))
        restored = Invoice.query.one()
        self.assertEqual((restored.pdf, restored.income.amount), (pdf, 135))
        self.assertTrue(restored.order.costs[0].isPaid)

        self.client.post(f"/delete_vehicle/{restored.order.vehicle_id}")
        self.assertEqual((Invoice.query.count(), Income.query.count()), (0, 0))

    def savedPdf(self, response):
        self.assertEqual(response.status_code, 302)
        invoice = Invoice.query.one()
        return self.client.get(f"/invoice/{invoice.id}/pdf").data


if __name__ == "__main__":
    unittest.main()
