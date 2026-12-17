"""Decode a VIN: NHTSA vPIC first, ISO 3779 structure fills whatever is missing."""

import json
import re
import urllib.error
import urllib.request
from datetime import date

VPIC_URL = "https://vpic.nhtsa.dot.gov/api/vehicles/DecodeVinValues/{vin}?format=json"
VIN_PATTERN = re.compile(r"^[A-HJ-NPR-Z0-9]{17}$")

# Stored/displayed attributes in display order: key -> German label.
DETAIL_LABELS = {
    "manufacturer": "Hersteller",
    "vehicleType": "Fahrzeugtyp",
    "bodyClass": "Karosserie",
    "series": "Baureihe",
    "trim": "Ausstattung",
    "modelYear": "Modelljahr",
    "doors": "Türen",
    "seats": "Sitzplätze",
    "engineModel": "Motorcode",
    "displacement": "Hubraum",
    "cylinders": "Zylinder",
    "power": "Leistung",
    "fuelSecondary": "Zweiter Kraftstoff",
    "electrification": "Elektrifizierung",
    "driveType": "Antrieb",
    "transmission": "Getriebe",
    "gvwr": "Zul. Gesamtgewicht",
    "plantCountry": "Werk (Land)",
    "plantCity": "Werk (Ort)",
    "plantCode": "Werkscode (Stelle 11)",
    "serial": "Fertigungsnummer",
    "region": "Region",
    "vinCountry": "Herstellungsland (VIN)",
}

# vPIC field -> detail key (plain copy)
VPIC_FIELDS = {
    "Manufacturer": "manufacturer", "VehicleType": "vehicleType", "BodyClass": "bodyClass",
    "Series": "series", "Trim": "trim", "ModelYear": "modelYear", "Doors": "doors",
    "Seats": "seats", "EngineModel": "engineModel", "EngineCylinders": "cylinders",
    "FuelTypeSecondary": "fuelSecondary", "ElectrificationLevel": "electrification",
    "DriveType": "driveType", "TransmissionStyle": "transmission",
    "PlantCountry": "plantCountry", "PlantCity": "plantCity",
}

FUEL_NAMES = {
    "gasoline": "Benzin", "diesel": "Diesel", "electric": "Elektro",
    "compressed natural gas (cng)": "Erdgas (CNG)", "liquefied petroleum gas (propane or lpg)": "Autogas (LPG)",
    "flexible fuel vehicle (ffv)": "Flex Fuel", "hydrogen": "Wasserstoff",
}

# ISO 3779 position 1: region
REGIONS = [("AH", "Afrika"), ("JR", "Asien"), ("SZ", "Europa"), ("15", "Nordamerika"),
           ("67", "Ozeanien"), ("89", "Südamerika")]

# WMI prefix (longest match wins) -> country
COUNTRIES = {
    "AA": "Südafrika", "J": "Japan", "KL": "Südkorea", "KM": "Südkorea", "KN": "Südkorea", "KP": "Südkorea",
    "L": "China", "MA": "Indien", "MC": "Indien", "ME": "Indien", "MM": "Thailand", "MN": "Thailand",
    "MR": "Thailand", "MK": "Indonesien", "NM": "Türkei", "NL": "Türkei", "PA": "Malaysia", "RL": "Vietnam",
    "SA": "Großbritannien", "SB": "Großbritannien", "SC": "Großbritannien", "SD": "Großbritannien",
    "SE": "Großbritannien", "SF": "Großbritannien", "SG": "Großbritannien", "SH": "Großbritannien",
    "SJ": "Großbritannien", "SK": "Großbritannien", "SL": "Großbritannien", "SM": "Großbritannien",
    "SN": "Deutschland (DDR)", "SP": "Polen", "SU": "Polen", "SX": "Polen", "SW": "Polen",
    "SY": "Polen", "SZ": "Polen", "TA": "Schweiz", "TB": "Schweiz", "TC": "Schweiz", "TD": "Schweiz",
    "TE": "Schweiz", "TF": "Schweiz", "TG": "Schweiz", "TH": "Schweiz", "TJ": "Tschechien", "TK": "Tschechien",
    "TL": "Tschechien", "TM": "Tschechien", "TN": "Tschechien", "TP": "Tschechien", "TR": "Ungarn",
    "TS": "Ungarn", "TT": "Ungarn", "TU": "Ungarn", "TV": "Ungarn", "TW": "Portugal", "TX": "Portugal",
    "TY": "Portugal", "TZ": "Portugal", "UH": "Dänemark", "UM": "Rumänien", "UP": "Rumänien", "UR": "Rumänien",
    "UU": "Rumänien", "UZ": "Kroatien", "VA": "Österreich", "VB": "Österreich", "VC": "Österreich",
    "VD": "Österreich", "VE": "Österreich", "VF": "Frankreich", "VG": "Frankreich", "VH": "Frankreich",
    "VJ": "Frankreich", "VK": "Frankreich", "VL": "Frankreich", "VM": "Frankreich", "VN": "Frankreich",
    "VP": "Frankreich", "VR": "Frankreich", "VS": "Spanien", "VT": "Spanien", "VU": "Spanien",
    "VV": "Spanien", "VW": "Spanien", "VX": "Serbien", "W": "Deutschland", "XL": "Niederlande",
    "XM": "Niederlande", "XT": "Russland", "XU": "Russland", "XW": "Russland", "XX": "Russland",
    "XY": "Russland", "X7": "Russland", "YA": "Belgien", "YB": "Belgien", "YC": "Belgien", "YD": "Belgien",
    "YE": "Belgien", "YF": "Finnland", "YG": "Finnland", "YH": "Finnland", "YJ": "Finnland",
    "YK": "Finnland", "YS": "Schweden", "YT": "Schweden", "YU": "Schweden", "YV": "Schweden",
    "YW": "Schweden", "Z": "Italien", "1": "USA", "4": "USA", "5": "USA", "2": "Kanada", "3": "Mexiko",
    "6": "Australien", "7": "Neuseeland", "8A": "Argentinien", "8B": "Argentinien", "8C": "Argentinien",
    "8D": "Argentinien", "8E": "Argentinien", "8F": "Argentinien", "8G": "Chile", "8L": "Ecuador",
    "8X": "Venezuela", "9": "Brasilien",
}

# Common WMIs -> brand (fallback when the API gives nothing)
WMI_BRANDS = {
    "WVW": "Volkswagen", "WVG": "Volkswagen", "WV1": "Volkswagen", "WV2": "Volkswagen", "WAU": "Audi",
    "WUA": "Audi", "WBA": "BMW", "WBS": "BMW M", "WBY": "BMW", "WDB": "Mercedes-Benz", "WDC": "Mercedes-Benz",
    "WDD": "Mercedes-Benz", "WDF": "Mercedes-Benz", "W1K": "Mercedes-Benz", "W1N": "Mercedes-Benz",
    "WF0": "Ford", "WOL": "Opel", "W0L": "Opel", "WP0": "Porsche", "WP1": "Porsche", "VF1": "Renault",
    "VF3": "Peugeot", "VF7": "Citroën", "VR1": "DS", "ZFA": "Fiat", "ZAR": "Alfa Romeo", "ZFF": "Ferrari",
    "ZHW": "Lamborghini", "ZAM": "Maserati", "TMB": "Škoda", "VSS": "SEAT", "VSK": "Nissan", "VWV": "Volkswagen",
    "YV1": "Volvo", "YS3": "Saab", "SAL": "Land Rover", "SAJ": "Jaguar", "SCC": "Lotus", "SCF": "Aston Martin",
    "SAR": "Rover", "SJN": "Nissan", "JHM": "Honda", "JN1": "Nissan", "JT2": "Toyota", "JTD": "Toyota",
    "JMZ": "Mazda", "JS3": "Suzuki", "JF1": "Subaru", "KMH": "Hyundai", "KNA": "Kia", "KND": "Kia",
    "NMT": "Toyota", "TRU": "Audi", "UU1": "Dacia", "VNK": "Toyota", "WMW": "MINI", "WSM": "Schmitz Cargobull",
    "1FA": "Ford", "1G1": "Chevrolet", "5YJ": "Tesla", "7SA": "Tesla", "LRW": "Tesla", "XP7": "Tesla",
}

# Position 10 -> model year (30-year cycle, base 1980)
YEAR_CODES = "ABCDEFGHJKLMNPRSTVWXY123456789"
TRANSLITERATION = {
    **{str(i): i for i in range(10)},
    **dict(zip("ABCDEFGH", range(1, 9))), **dict(zip("JKLMN", range(1, 6))), "P": 7, "R": 9,
    **dict(zip("STUVWXYZ", range(2, 10))),
}
CHECK_WEIGHTS = (8, 7, 6, 5, 4, 3, 2, 10, 0, 9, 8, 7, 6, 5, 4, 3, 2)


def isValidVin(vin):
    return bool(VIN_PATTERN.match(vin))


def cleanVin(vin):
    return re.sub(r"\s+", "", vin or "").upper()


def lookupCountry(wmi):
    for length in (2, 1):
        if wmi[:length] in COUNTRIES:
            return COUNTRIES[wmi[:length]]
    return ""


def lookupRegion(first):
    for chars, label in REGIONS:
        if chars[0] <= first <= chars[1]:
            return label
    return ""


def modelYearFromStructure(vin, today=None):
    index = YEAR_CODES.find(vin[9])
    if index < 0:
        return None
    candidates = [1980 + index, 2010 + index]
    if vin[0] in "12345":  # North America: position 7 letter => 2010+
        return candidates[1] if vin[6].isalpha() else candidates[0]
    limit = (today or date.today()).year + 1
    valid = [year for year in candidates if year <= limit]
    return valid[-1] if valid else candidates[0]


def checkDigitValid(vin):
    total = sum(TRANSLITERATION[char] * weight for char, weight in zip(vin, CHECK_WEIGHTS))
    expected = "X" if total % 11 == 10 else str(total % 11)
    return vin[8] == expected


def decodeStructure(vin):
    """Everything ISO 3779 tells us offline. Expects a valid 17-char VIN."""
    year = modelYearFromStructure(vin)
    data = {
        "region": lookupRegion(vin[0]),
        "vinCountry": lookupCountry(vin[:3]),
        "plantCode": vin[10],
        "serial": vin[11:],
    }
    if year:
        data["modelYear"] = str(year)
    brand = WMI_BRANDS.get(vin[:3], "")
    return {"brand": brand, "details": {k: v for k, v in data.items() if v}}


def fetchVpic(vin, timeout=8):
    request = urllib.request.Request(VPIC_URL.format(vin=vin), headers={"User-Agent": "VehicleManager"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        payload = json.load(response)
    results = payload.get("Results") or [{}]
    return results[0]


def clean(value):
    value = (value or "").strip()
    return "" if value.lower() in {"", "not applicable", "null"} else value


def prettyBrand(value):
    value = clean(value)
    return value if not value.isupper() or len(value) <= 3 else value.title()


def mapVpic(raw):
    """Translate a vPIC result row into (brand, model, fuel, engineCode, details)."""
    details = {key: clean(raw.get(field)) for field, key in VPIC_FIELDS.items()}
    displacement = clean(raw.get("DisplacementL"))
    if displacement:
        try:
            details["displacement"] = f"{float(displacement):.1f} l".replace(".", ",")
        except ValueError:
            pass
    hp, kw = clean(raw.get("EngineHP")), clean(raw.get("EngineKW"))
    try:
        if kw:
            power = f"{round(float(kw))} kW"
            details["power"] = f"{power} ({round(float(kw) * 1.35962)} PS)"
        elif hp:
            details["power"] = f"{round(float(hp) * 1.01387)} PS ({round(float(hp) * 0.7457)} kW)"
    except ValueError:
        pass
    weight = clean(raw.get("GVWR"))
    if weight:
        details["gvwr"] = weight
    fuel = clean(raw.get("FuelTypePrimary"))
    fuel = FUEL_NAMES.get(fuel.lower(), fuel)
    return {
        "brand": prettyBrand(raw.get("Make")),
        "model": clean(raw.get("Model")),
        "fuel": fuel,
        "engineCode": details.get("engineModel", ""),
        "details": {key: value for key, value in details.items() if value},
    }


def decodeVin(vin, fetch=fetchVpic):
    """Return {fields, details, sources, apiStatus, warnings}. API values win, structure fills gaps."""
    vin = cleanVin(vin)
    result = {"vin": vin, "fields": {}, "details": {}, "sources": {}, "apiStatus": "skipped", "warnings": [],
              "raw": {"vpic": None, "error": None}}
    if not isValidVin(vin):
        result["warnings"].append(
            "Keine gültige 17-stellige FIN (erlaubt: A–Z und 0–9, ohne I, O, Q). Nichts dekodiert."
        )
        return result

    structure = decodeStructure(vin)
    api = {"brand": "", "model": "", "fuel": "", "engineCode": "", "details": {}}
    try:
        rawRow = fetch(vin)
        result["raw"]["vpic"] = rawRow
        api = mapVpic(rawRow)
        result["apiStatus"] = "ok"
    except Exception as error:  # network down, timeout, bad JSON ...
        result["apiStatus"] = "unavailable"
        result["raw"]["error"] = f"{type(error).__name__}: {error}"
        reason = f"HTTP {error.code}" + (" – NHTSA ist gerade in Wartung" if error.code == 503 else "") \
            if isinstance(error, urllib.error.HTTPError) else type(error).__name__
        result["warnings"].append(f"NHTSA-Abfrage nicht möglich ({reason}); nur FIN-Struktur genutzt.")

    for field in ("brand", "model", "fuel", "engineCode"):
        value, source = api[field], "NHTSA vPIC"
        if not value and field == "brand":
            value, source = structure["brand"], "FIN-Struktur (WMI)"
        if value:
            result["fields"][field], result["sources"][field] = value, source

    for key in DETAIL_LABELS:
        if api["details"].get(key):
            result["details"][key], result["sources"][key] = api["details"][key], "NHTSA vPIC"
        elif structure["details"].get(key):
            result["details"][key], result["sources"][key] = structure["details"][key], "FIN-Struktur (ISO 3779)"

    if vin[0] in "12345" and not checkDigitValid(vin):
        result["warnings"].append("Prüfziffer (Stelle 9) stimmt nicht – mögliche Tippfehler in der FIN.")
    if result["apiStatus"] == "ok" and not result["fields"].get("model"):
        result["warnings"].append("NHTSA kennt dieses Fahrzeug kaum (typisch für EU-Modelle); Daten sind unvollständig.")
    result["raw"]["structure"] = structure
    return result


def parseStoredDetails(raw):
    """Load vinData from a form/DB; keep only known keys with short string values."""
    try:
        data = json.loads(raw or "{}")
    except ValueError:
        return {}
    if not isinstance(data, dict):
        return {}
    return {
        key: str(data[key])[:100] for key in DETAIL_LABELS
        if key in data and isinstance(data[key], (str, int, float)) and str(data[key]).strip()
    }
