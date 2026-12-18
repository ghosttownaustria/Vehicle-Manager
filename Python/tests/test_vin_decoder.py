"""Tests for the VIN decoder (vPIC mocked, no network)."""

import os
import sys
import unittest
from pathlib import Path

os.environ["VEHICLE_MANAGER_DATABASE_URI"] = "sqlite:///:memory:"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from vinDecoder import decodeVin, modelYearFromStructure

VPIC = {"Make": "VOLKSWAGEN", "Model": "Golf", "FuelTypePrimary": "Gasoline", "EngineModel": "CJZ",
        "DisplacementL": "1.2", "EngineKW": "77", "ModelYear": "2014", "PlantCountry": "GERMANY", "Trim": "Not Applicable"}


class VinDecoderTests(unittest.TestCase):
    def test_merge(self):
        vin = "WVWZZZ1KZEW123456"
        result = decodeVin(vin, fetch=lambda v: dict(VPIC, ModelYear=""))
        self.assertEqual(result["fields"]["brand"], "Volkswagen")
        self.assertEqual(result["fields"]["fuel"], "Benzin")
        self.assertEqual(result["details"]["displacement"], "1,2 l")
        self.assertEqual(result["details"]["modelYear"], "2014")  # from position 10 = E
        self.assertEqual(result["sources"]["modelYear"], "FIN-Struktur (ISO 3779)")
        self.assertEqual(result["details"]["vinCountry"], "Deutschland")
        self.assertNotIn("trim", result["details"])

    def test_api_down_falls_back_to_structure(self):
        def boom(vin):
            raise OSError("offline")
        result = decodeVin("WVWZZZ1KZEW123456", fetch=boom)
        self.assertEqual(result["apiStatus"], "unavailable")
        self.assertEqual(result["fields"]["brand"], "Volkswagen")
        self.assertTrue(result["warnings"])

    def test_invalid_vin(self):
        self.assertEqual(decodeVin("ABC", fetch=lambda v: VPIC)["fields"], {})

    def test_north_america_year_and_check_digit(self):
        self.assertEqual(modelYearFromStructure("1M8GDM9AXKP042788"), 1989)  # pos 7 numeric -> 1980s
        result = decodeVin("1M8GDM9AXKP042788", fetch=lambda v: {})
        self.assertFalse(result["warnings"] and "Prüfziffer" in result["warnings"][-1])


class VinRouteTests(unittest.TestCase):
    def test_route_and_save(self):
        from app import User, Vehicle, app, db
        app.config.update(TESTING=True)
        with app.app_context():
            db.drop_all(); db.create_all()
            admin = User(name="A", email="a@example.test", passwordHash="x", role="admin", isAdmin=True)
            db.session.add(admin); db.session.commit()
            client = app.test_client()
            self.assertNotEqual(client.get("/api/vin/WVWZZZ1KZEW123456").status_code, 200)
            with client.session_transaction() as session:
                session["userId"] = admin.id
            self.assertIn("details", client.get("/api/vin/WVWZZZ1KZEW123456").get_json())
            client.post("/add_vehicle", data={"brand": "VW", "model": "Golf", "vin": "WVWZZZ1KZEW123456",
                                              "vinData": '{"modelYear": "2014", "evil": "x"}'})
            vehicle = Vehicle.query.one()
            self.assertEqual(vehicle.vinDetails, [("Modelljahr", "2014")])
            self.assertIn(b"Modelljahr", client.get(f"/vehicle/{vehicle.id}").data)


class RegistrationTests(unittest.TestCase):
    def test_join_and_split(self):
        from inspectionSchedule import joinRegistration, splitRegistration
        self.assertEqual(joinRegistration("5", "3", "2018"), "05.03.2018")
        self.assertEqual(joinRegistration("", "3", "2018"), "03/2018")
        self.assertEqual(joinRegistration("", "", "2014"), "2014")
        self.assertEqual(joinRegistration("29", "2", "2020"), "29.02.2020")
        for bad in (("31", "13", "2018"), ("5", "", "2018"), ("30", "2", "2020"), ("29", "2", "2019"), ("", "", "18")):
            with self.assertRaises(ValueError):
                joinRegistration(*bad)
        self.assertEqual(splitRegistration("05.03.2018"), ("05", "03", "2018"))
        self.assertEqual(splitRegistration("05/2018"), ("", "05", "2018"))
        self.assertEqual(splitRegistration("2014"), ("", "", "2014"))
        self.assertEqual(splitRegistration(""), ("", "", ""))


if __name__ == "__main__":
    unittest.main()
