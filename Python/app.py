import calendar
import io
import json
import math
import os
import re
from datetime import date, datetime
from decimal import Decimal
from functools import wraps

from flask import (
    Flask,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    send_file,
    session,
    url_for,
)
from flask_sqlalchemy import SQLAlchemy
from markupsafe import Markup
from brandLogos import brandLogoUrl
from historyProjection import projectMileage
from vinDecoder import DETAIL_LABELS, decodeVin, parseStoredDetails
from inspectionSchedule import buildInspectionStatus, joinRegistration, splitRegistration
from fuelStatistics import buildFuelStatistics
from pdfReports import (
    buildInvoicePdf,
    buildOrderPdf,
    buildServicePlanPdf,
    buildVehiclePdf,
)
from servicePlanTasks import (
    EXTRA_GROUP_KEY,
    EXTRA_GROUP_TITLE,
    GROUP_CATEGORIES,
    GROUP_WORKS,
    SERVICE_PLAN_CHECK_GROUPS,
    servicePlanCatalogue,
    servicePlanTaskKey,
)
from sqlalchemy import inspect, text
from sqlalchemy.orm import selectinload
from werkzeug.security import check_password_hash, generate_password_hash


def loginRequired(function):
    @wraps(function)
    def decoratedFunction(*args, **kwargs):
        if "userId" not in session:
            flash("Bitte zuerst anmelden.", "warning")
            return redirect(url_for("login"))
        if currentUser() is None:
            session.clear()
            flash("Bitte erneut anmelden.", "warning")
            return redirect(url_for("login"))
        return function(*args, **kwargs)

    return decoratedFunction


# Set to True only when the whole database should be deleted on startup.
isResetDatabaseOnStartup = False

app = Flask(__name__)
app.secret_key = os.environ.get(
    "VEHICLE_MANAGER_SECRET_KEY",
    "CHANGE_THIS_TO_RANDOM_SECRET_KEY_123456",
)
app.config["SQLALCHEMY_DATABASE_URI"] = os.environ.get(
    "VEHICLE_MANAGER_DATABASE_URI",
    "sqlite:///vehicles.db",
)
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
app.config["SQLALCHEMY_ENGINE_OPTIONS"] = {
    "connect_args": {"timeout": 5},
}

db = SQLAlchemy(app)


ROLE_CUSTOMER = "customer"
ROLE_TECHNICIAN = "technician"
ROLE_ADMIN = "admin"
ROLE_LABELS = {
    ROLE_CUSTOMER: "Kunde",
    ROLE_TECHNICIAN: "Techniker",
    ROLE_ADMIN: "Admin",
}
ROLE_OPTIONS = [
    (ROLE_CUSTOMER, ROLE_LABELS[ROLE_CUSTOMER]),
    (ROLE_TECHNICIAN, ROLE_LABELS[ROLE_TECHNICIAN]),
    (ROLE_ADMIN, ROLE_LABELS[ROLE_ADMIN]),
]

MARKUP_MANUAL = "manual"
VAT_RATE_PERCENT = 20


SERVICE_CATEGORIES = [
    # "symbol" is the path data of a 24x24 stroke icon
    {"value": "service", "label": "Service", "symbol": "M4 21v-7M4 10V3M12 21v-9M12 8V3M20 21v-5M20 12V3M1 14h6M9 8h6M17 16h6"},
    {"value": "repair", "label": "Reparatur", "symbol": "M14.7 6.3a1 1 0 0 0 0 1.4l1.6 1.6a1 1 0 0 0 1.4 0l3.77-3.77a6 6 0 0 1-7.94 7.94l-6.91 6.91a2.12 2.12 0 0 1-3-3l6.91-6.91a6 6 0 0 1 7.94-7.94z"},
    {"value": "tires", "label": "Reifenwechsel", "symbol": "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18zM12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6z"},
    {"value": "inspection", "label": "§57a / Pickerl", "symbol": "M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10zM9 12l2 2 4-4"},
    {"value": "purchase", "label": "Fahrzeugkauf", "symbol": "M20.6 13.4l-7.2 7.2a2 2 0 0 1-2.8 0L2 12V2h10l8.6 8.6a2 2 0 0 1 0 2.8zM7 7h.01"},
    {"value": "other", "label": "Sonstiges", "symbol": "M5 12h.01M12 12h.01M19 12h.01"},
]
STANDARD_WORK_OPTIONS = [
    # Motor / Service
    ("engine_oil", "Ölwechsel"),
    ("oil_filter", "Ölfilter"),
    ("air_filter", "Luftfilter"),
    ("cabin_filter", "Pollenfilter / Innenraumfilter"),
    ("fuel_filter", "Kraftstofffilter"),
    ("spark_glow_plugs", "Zündkerzen / Glühkerzen"),

    # Riementrieb / Steuertrieb
    ("timing", "Zahnriemen / Steuerkette"),
    ("v_belt", "Keilriemen / Keilrippenriemen"),
    ("belt_tensioner", "Riemenspanner"),
    ("belt_idler", "Umlenkrolle"),

    # Getriebe / Antrieb
    ("gearbox_oil", "Getriebeölwechsel"),
    ("differential_oil", "Differentialöl"),
    ("transfer_case_oil", "Verteilergetriebeöl"),
    ("clutch", "Kupplung"),

    # Bremsanlage allgemein
    ("brake_fluid", "Bremsflüssigkeit"),

    # Bremsen vorne
    ("brake_pads_front", "Bremsbeläge vorne"),
    ("brake_discs_front", "Bremsscheiben vorne"),

    # Bremsen hinten
    ("brake_pads_rear", "Bremsbeläge hinten"),
    ("brake_discs_rear", "Bremsscheiben hinten"),

    # Räder / Reifen
    ("wheel_change", "Räderwechsel"),
    ("tire_mount", "Reifen montieren"),
    ("wheel_balancing", "Räder auswuchten"),
    ("tire_repair", "Reifenreparatur"),

    # Lenkung
    ("power_steering_fluid", "Servolenkungsöl"),

    # Kühlung
    ("coolant", "Kühlmittelwechsel"),
    ("water_pump", "Wasserpumpe"),
    ("thermostat", "Thermostat"),

    # Elektrik
    ("battery", "Batterie"),

    # Scheiben / Wischer
    ("windshield_wipers", "Scheibenwischer vorne"),
    ("rear_wiper", "Scheibenwischer hinten"),

    # Klimaanlage
    ("ac_service", "Klimaservice"),
    ("ac_disinfection", "Klimaanlage desinfizieren"),

    # Sonstiges
    ("inspection", "§57a / Pickerl"),
    ("rust_protection", "Unterboden- / Rostschutz"),
]


serviceHistoryOrder = db.Table(
    "service_history_order",
    db.Column(
        "entry_id", db.Integer, db.ForeignKey("service_history_entry.id"),
        primary_key=True,
    ),
    db.Column(
        "order_id", db.Integer, db.ForeignKey("order.id"), primary_key=True,
    ),
)


orderAttachedVehicle = db.Table(
    "order_attached_vehicle",
    db.Column(
        "order_id",
        db.Integer,
        db.ForeignKey("order.id"),
        primary_key=True,
    ),
    db.Column(
        "vehicle_id",
        db.Integer,
        db.ForeignKey("vehicle.id"),
        primary_key=True,
    ),
)


vehicleAssignedUser = db.Table(
    "vehicle_assigned_user",
    db.Column(
        "vehicle_id",
        db.Integer,
        db.ForeignKey("vehicle.id"),
        primary_key=True,
    ),
    db.Column(
        "user_id",
        db.Integer,
        db.ForeignKey("user.id"),
        primary_key=True,
    ),
)


class User(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100))
    email = db.Column(db.String(150), unique=True, nullable=False)
    passwordHash = db.Column(db.String(200), nullable=False)
    isAdmin = db.Column(db.Boolean, nullable=False, default=False)
    role = db.Column(db.String(20), nullable=False, default=ROLE_CUSTOMER)
    hourlyRate = db.Column(db.Float, nullable=False, default=0)
    phone = db.Column(db.String(50))
    city = db.Column(db.String(100))

    @property
    def displayName(self):
        return (self.name or "").strip() or self.email

    @property
    def roleLabel(self):
        return ROLE_LABELS.get(self.role, ROLE_LABELS[ROLE_CUSTOMER])

    @property
    def canAccessAllVehicles(self):
        return self.role in {ROLE_TECHNICIAN, ROLE_ADMIN}

    @property
    def canModifyVehicles(self):
        return self.role in {ROLE_TECHNICIAN, ROLE_ADMIN}

    @property
    def canManageUsers(self):
        return self.role == ROLE_ADMIN


class Vehicle(db.Model):
    id = db.Column(db.Integer, primary_key=True)

    brand = db.Column(db.String(100))
    model = db.Column(db.String(100))
    vin = db.Column(db.String(50))
    vinData = db.Column(db.Text)

    firstRegistration = db.Column(db.String(20))
    engineOil = db.Column(db.String(50))
    gearboxOil = db.Column(db.String(50))
    diffOil = db.Column(db.String(50))
    coolant = db.Column(db.String(50))
    fuel = db.Column(db.String(50))
    engineCode = db.Column(db.String(50))
    licensePlate = db.Column(db.String(20))
    lastOpenedAt = db.Column(db.DateTime, nullable=True)

    orders = db.relationship(
        "Order",
        backref="vehicle",
        lazy=True,
        cascade="all, delete-orphan",
    )
    assignedUsers = db.relationship(
        "User",
        secondary=vehicleAssignedUser,
        lazy=True,
        backref=db.backref("vehicles", lazy=True),
    )
    serviceHistory = db.relationship(
        "ServiceHistoryEntry",
        backref="vehicle",
        lazy=True,
        cascade="all, delete-orphan",
        order_by="(ServiceHistoryEntry.date.desc(), ServiceHistoryEntry.id.desc())",
    )
    fuelEntries = db.relationship(
        "FuelEntry",
        backref="vehicle",
        lazy=True,
        cascade="all, delete-orphan",
        order_by="(FuelEntry.date, FuelEntry.id)",
    )
    serviceIntervals = db.relationship(
        "ServiceInterval",
        backref="vehicle",
        lazy=True,
        cascade="all, delete-orphan",
        order_by="ServiceInterval.id",
    )

    @property
    def firstRegistrationParts(self):
        return splitRegistration(self.firstRegistration)

    @property
    def vinDetails(self):
        stored = parseStoredDetails(self.vinData)
        return [(label, stored[key]) for key, label in DETAIL_LABELS.items() if key in stored]

    @property
    def displayName(self):
        return f"{self.brand or ''} {self.model or ''}".strip()

    @property
    def brandLogoUrl(self):
        return brandLogoUrl(self.brand)


class Order(db.Model):
    id = db.Column(db.Integer, primary_key=True)

    title = db.Column(db.String(200))
    description = db.Column(db.String(500))
    date = db.Column(db.DateTime, default=datetime.now)
    isClosed = db.Column(db.Boolean, nullable=False, default=False)
    closedAt = db.Column(db.DateTime, nullable=True)
    lastOpenedAt = db.Column(db.DateTime, nullable=True)

    vehicle_id = db.Column(db.Integer, db.ForeignKey("vehicle.id"), nullable=False)

    costs = db.relationship(
        "Cost",
        backref="order",
        lazy=True,
        cascade="all, delete-orphan",
    )
    times = db.relationship(
        "WorkTime",
        backref="order",
        lazy=True,
        cascade="all, delete-orphan",
    )
    incomes = db.relationship(
        "Income",
        backref="order",
        lazy=True,
        cascade="all, delete-orphan",
    )
    clocks = db.relationship(
        "TimeClock",
        backref="order",
        lazy=True,
        cascade="all, delete-orphan",
    )
    servicePlanItems = db.relationship(
        "ServicePlanItem",
        backref="order",
        lazy=True,
        cascade="all, delete-orphan",
        order_by="ServicePlanItem.position",
    )
    attachedVehicles = db.relationship(
        "Vehicle",
        secondary=orderAttachedVehicle,
        lazy=True,
        backref=db.backref("attachedToOrders", lazy=True),
    )


class ServicePlanItem(db.Model):
    """One line of an order's service plan: an interval work or a checklist task."""

    id = db.Column(db.Integer, primary_key=True)
    order_id = db.Column(
        db.Integer, db.ForeignKey("order.id"), nullable=False, index=True,
    )
    kind = db.Column(db.String(20), nullable=False)
    key = db.Column(db.String(80), nullable=False)
    label = db.Column(db.String(200), nullable=False)
    isDone = db.Column(db.Boolean, nullable=False, default=False)
    position = db.Column(db.Integer, nullable=False, default=0)


HISTORY_OIL_FIELDS = (
    ("engineOil", "Motoröl", "engine_oil"),
    ("gearboxOil", "Getriebeöl", "gearbox_oil"),
    ("diffOil", "Differentialöl", "differential_oil"),
)


def parseHistoryOils(values):
    oils = {}
    for field, label, _ in HISTORY_OIL_FIELDS:
        value = values.get(field, "")
        if not isinstance(value, str) or len(value.strip()) > 50:
            raise ValueError(f"{label}: Bitte höchstens 50 Zeichen eingeben.")
        oils[field] = value.strip()
    return oils


class ServiceHistoryEntry(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    vehicle_id = db.Column(
        db.Integer, db.ForeignKey("vehicle.id"), nullable=False, index=True,
    )
    date = db.Column(db.Date, nullable=False)
    mileage = db.Column(db.Integer, nullable=False)
    description = db.Column(db.Text, nullable=False, default="")
    categories = db.Column(db.JSON, nullable=False, default=list)
    works = db.Column(db.JSON, nullable=False, default=list)
    engineOil = db.Column(db.String(50))
    gearboxOil = db.Column(db.String(50))
    diffOil = db.Column(db.String(50))
    orders = db.relationship(
        "Order",
        secondary=serviceHistoryOrder,
        lazy=True,
        backref=db.backref("serviceHistoryEntries", lazy=True),
        order_by="Order.id",
    )
    __table_args__ = (
        db.CheckConstraint(
            "mileage >= 0 AND mileage <= 2147483647",
            name="service_history_mileage_range",
        ),
    )


INSPECTION_WORK = "inspection"
MAX_INTERVAL_KILOMETERS = 1000000
MAX_INTERVAL_MONTHS = 600


class ServiceInterval(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    vehicle_id = db.Column(
        db.Integer, db.ForeignKey("vehicle.id"), nullable=False, index=True,
    )
    work = db.Column(db.String(50), nullable=False)
    kilometers = db.Column(db.Integer)
    months = db.Column(db.Integer)
    __table_args__ = (
        db.UniqueConstraint("vehicle_id", "work", name="service_interval_unique_work"),
    )


def parseIntervalNumber(value, maximum, label):
    """Return a positive integer, or None when the field is empty."""
    text = "" if value is None else str(value).strip()
    if not text:
        return None
    if (
        isinstance(value, bool)
        or not text.isascii()
        or not text.isdecimal()
        or not 0 < int(text) <= maximum
    ):
        raise ValueError(f"{label}: Bitte eine ganze Zahl zwischen 1 und {maximum} angeben.")
    return int(text)


def parseServiceIntervals(kilometerValues, monthValues):
    """Validate intervals keyed by work value; empty rows are dropped."""
    workLabels = dict(STANDARD_WORK_OPTIONS)
    intervals = {}
    for work in kilometerValues.keys() | monthValues.keys():
        if work not in workLabels:
            raise ValueError("Die ausgewählte Standardarbeit ist ungültig.")
        label = workLabels[work]
        kilometers = parseIntervalNumber(
            kilometerValues.get(work), MAX_INTERVAL_KILOMETERS, f"{label} (km)",
        )
        months = parseIntervalNumber(
            monthValues.get(work), MAX_INTERVAL_MONTHS, f"{label} (Monate)",
        )
        if kilometers is not None or months is not None:
            intervals[work] = (kilometers, months)
    return intervals


def parseServiceIntervalsFromForm(form):
    return parseServiceIntervals(
        {work: form.get(f"intervalKm_{work}", "") for work, _ in STANDARD_WORK_OPTIONS},
        {work: form.get(f"intervalMonths_{work}", "") for work, _ in STANDARD_WORK_OPTIONS},
    )


def applyServiceIntervals(vehicleItem, intervals):
    # Update rows in place: replacing them would insert before deleting and
    # violate the unique (vehicle, work) constraint.
    existing = {item.work: item for item in vehicleItem.serviceIntervals}
    for work, item in existing.items():
        if work not in intervals:
            vehicleItem.serviceIntervals.remove(item)
    for work, (kilometers, months) in intervals.items():
        if work in existing:
            existing[work].kilometers = kilometers
            existing[work].months = months
        else:
            vehicleItem.serviceIntervals.append(
                ServiceInterval(work=work, kilometers=kilometers, months=months)
            )


def serviceIntervalFormValues(vehicleItem=None, form=None):
    """Return {work: {"km": str, "months": str}} for the vehicle form."""
    if form is not None:
        return {
            work: {
                "km": form.get(f"intervalKm_{work}", "").strip(),
                "months": form.get(f"intervalMonths_{work}", "").strip(),
            }
            for work, _ in STANDARD_WORK_OPTIONS
        }
    stored = {item.work: item for item in vehicleItem.serviceIntervals} if vehicleItem else {}
    return {
        work: {
            "km": str(stored[work].kilometers or "") if work in stored else "",
            "months": str(stored[work].months or "") if work in stored else "",
        }
        for work, _ in STANDARD_WORK_OPTIONS
    }


def addMonths(startDate, months):
    monthIndex = startDate.month - 1 + months
    year = startDate.year + monthIndex // 12
    month = monthIndex % 12 + 1
    day = min(startDate.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


def buildServiceIntervalOverview(vehicleItem, historyEntries, includeInspection=False):
    """List each configured interval with the last service and the next due point."""
    stored = {item.work: item for item in vehicleItem.serviceIntervals}
    overview = []
    for work, label in STANDARD_WORK_OPTIONS:
        interval = stored.get(work)
        if interval is None or (work == INSPECTION_WORK and not includeInspection):
            continue
        lastEntry = next((entry for entry in historyEntries if work in entry.works), None)
        overview.append({
            "work": work,
            "label": label,
            "kilometers": interval.kilometers,
            "months": interval.months,
            "lastEntry": lastEntry,
            "dueMileage": (
                lastEntry.mileage + interval.kilometers
                if lastEntry and interval.kilometers else None
            ),
            "dueDate": (
                addMonths(lastEntry.date, interval.months)
                if lastEntry and interval.months else None
            ),
        })
    return overview


def isServiceIntervalDue(item, currentMileage, today):
    """An interval counts as due when never done or when a due point is reached."""
    if item["lastEntry"] is None:
        return True
    return (
        (item["dueMileage"] is not None and currentMileage is not None
         and currentMileage >= item["dueMileage"])
        or (item["dueDate"] is not None and today >= item["dueDate"])
    )


class FuelEntry(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    vehicle_id = db.Column(
        db.Integer, db.ForeignKey("vehicle.id"), nullable=False, index=True,
    )
    date = db.Column(db.Date, nullable=False)
    liters = db.Column(db.Numeric(10, 3), nullable=False)
    mileage = db.Column(db.Integer)
    price = db.Column(db.Numeric(12, 2))
    isFullTank = db.Column(db.Boolean, nullable=False, default=False)
    # Liters and price are placeholders while this flag is set; statistics estimate them.
    isAmountUnknown = db.Column(
        db.Boolean, nullable=False, default=False, server_default="0",
    )
    __table_args__ = (
        db.CheckConstraint(
            "liters > 0 AND liters <= 9999999.999", name="fuel_liters_range",
        ),
        db.CheckConstraint(
            "mileage IS NULL OR (mileage >= 0 AND mileage <= 2147483647)",
            name="fuel_mileage_range",
        ),
        db.CheckConstraint(
            "price IS NULL OR (price >= 0 AND price <= 9999999999.99)",
            name="fuel_price_range",
        ),
    )


class Cost(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    description = db.Column(db.String(200))
    amount = db.Column(db.Float)
    saleAmount = db.Column(db.Float, nullable=False, default=0)
    quantity = db.Column(db.Float, nullable=False, default=1)
    markup = db.Column(db.String(10), nullable=False, default="manual")
    discount = db.Column(db.Float, nullable=False, default=0)
    # JSON of the manually typed price fields, see cost_markup.js.
    manualFields = db.Column(db.Text)
    # Set for positions taken from stock; editing or deleting them books the stock back.
    sparePartId = db.Column(db.Integer)
    person = db.Column(db.String(100))
    date = db.Column(db.DateTime)
    order_id = db.Column(db.Integer, db.ForeignKey("order.id"), nullable=False)

    @property
    def listPrice(self):
        """Quantity times sale price incl. VAT, before the discount."""
        return round((self.quantity or 0) * (self.saleAmount or 0), 2)

    @property
    def price(self):
        """Billed price incl. VAT. The discount is a net amount per unit; VAT is applied last."""
        vatFactor = 1 + VAT_RATE_PERCENT / 100
        netSalePrice = round((self.saleAmount or 0) / vatFactor, 2)
        return round((self.quantity or 0) * (netSalePrice - (self.discount or 0)) * vatFactor, 2)

    @property
    def discountTotal(self):
        """Discount incl. VAT for the whole position."""
        return round(self.listPrice - self.price, 2)

    @property
    def purchaseTotal(self):
        return (self.amount or 0) * (self.quantity or 0)

    @property
    def isPaid(self):
        return any(invoice.isPaid for invoice in self.invoices)


class SparePart(db.Model):
    """Template for a position; the field names match Cost so form and calculation are shared."""
    id = db.Column(db.Integer, primary_key=True)
    description = db.Column(db.String(200), nullable=False)
    amount = db.Column(db.Float, nullable=False, default=0)
    saleAmount = db.Column(db.Float, nullable=False, default=0)
    quantity = db.Column(db.Float, nullable=False, default=1)
    markup = db.Column(db.String(10), nullable=False, default="manual")
    discount = db.Column(db.Float, nullable=False, default=0)
    manualFields = db.Column(db.Text)
    stock = db.Column(db.Float, nullable=False, default=0)


class StandardPosition(db.Model):
    """Reusable position template (e.g. a spare part) without a quantity."""

    id = db.Column(db.Integer, primary_key=True)
    description = db.Column(db.String(200), nullable=False)
    amount = db.Column(db.Float, nullable=False, default=0)
    saleAmount = db.Column(db.Float, nullable=False, default=0)
    discount = db.Column(db.Float, nullable=False, default=0)
    manualFields = db.Column(db.Text, nullable=False, default="{}")


class WorkTime(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    description = db.Column(db.String(200))
    hours = db.Column(db.Float)
    person = db.Column(db.String(100))
    date = db.Column(db.DateTime)
    isBillable = db.Column(db.Boolean, nullable=False, default=True)
    order_id = db.Column(db.Integer, db.ForeignKey("order.id"), nullable=False)

    @property
    def isPaid(self):
        return any(invoice.isPaid for invoice in self.invoices)


class TimeClock(db.Model):
    """A running stopwatch of one user on one order (one per user)."""

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, unique=True)
    order_id = db.Column(db.Integer, db.ForeignKey("order.id"), nullable=False)
    startedAt = db.Column(db.DateTime, nullable=False, default=datetime.now)
    description = db.Column(db.String(200))
    user = db.relationship("User")


class Income(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    description = db.Column(db.String(200))
    amount = db.Column(db.Float)
    person = db.Column(db.String(100))
    date = db.Column(db.DateTime)
    order_id = db.Column(db.Integer, db.ForeignKey("order.id"), nullable=False)

    @property
    def isPaid(self):
        """Already settled: paid an invoice or was deducted on a paid one."""
        return self.paidInvoice is not None or any(invoice.isPaid for invoice in self.invoices)


def invoiceLink(table, itemTable):
    return db.Table(
        table,
        db.Column("invoice_id", db.Integer, db.ForeignKey("invoice.id"), primary_key=True),
        db.Column("item_id", db.Integer, db.ForeignKey(f"{itemTable}.id"), primary_key=True),
    )


invoiceCost = invoiceLink("invoice_cost", "cost")
invoiceTime = invoiceLink("invoice_time", "work_time")
invoiceDeduction = invoiceLink("invoice_deduction", "income")


class Invoice(db.Model):
    """A saved invoice; the PDF is kept as printed, later edits do not change it."""

    id = db.Column(db.Integer, primary_key=True)
    order_id = db.Column(db.Integer, db.ForeignKey("order.id"), nullable=False, index=True)
    createdAt = db.Column(db.DateTime, nullable=False, default=datetime.now)
    amount = db.Column(db.Float, nullable=False, default=0)
    pdf = db.deferred(db.Column(db.LargeBinary, nullable=False))
    paidAt = db.Column(db.DateTime)
    income_id = db.Column(db.Integer, db.ForeignKey("income.id"))

    order = db.relationship(
        "Order",
        backref=db.backref(
            "invoices", cascade="all, delete-orphan", order_by="Invoice.id.desc()",
        ),
    )
    costs = db.relationship("Cost", secondary=invoiceCost, backref="invoices")
    times = db.relationship("WorkTime", secondary=invoiceTime, backref="invoices")
    deductions = db.relationship("Income", secondary=invoiceDeduction, backref="invoices")
    # The income booked when the invoice was marked as paid.
    income = db.relationship("Income", backref=db.backref("paidInvoice", uselist=False))

    @property
    def isPaid(self):
        return self.paidAt is not None


def initializeDatabase():
    """Create new tables and add missing columns to older SQLite databases."""
    db.create_all()

    inspector = inspect(db.engine)
    tableNames = set(inspector.get_table_names())
    migrations = []
    roleColumnWasMissing = False

    if "service_history_entry" in tableNames:
        historyColumns = {
            column["name"] for column in inspector.get_columns("service_history_entry")
        }
        for field, _, _ in HISTORY_OIL_FIELDS:
            if field not in historyColumns:
                migrations.append(
                    f'ALTER TABLE "service_history_entry" ADD COLUMN "{field}" VARCHAR(50)'
                )

    if "fuel_entry" in tableNames:
        fuelColumns = {
            column["name"] for column in inspector.get_columns("fuel_entry")
        }
        if "isAmountUnknown" not in fuelColumns:
            migrations.append(
                'ALTER TABLE "fuel_entry" '
                'ADD COLUMN "isAmountUnknown" BOOLEAN NOT NULL DEFAULT 0'
            )

    if "vehicle" in tableNames:
        vehicleColumns = {
            column["name"] for column in inspector.get_columns("vehicle")
        }
        if "lastOpenedAt" not in vehicleColumns:
            migrations.append(
                'ALTER TABLE "vehicle" ADD COLUMN "lastOpenedAt" DATETIME'
            )
        if "vinData" not in vehicleColumns:
            migrations.append('ALTER TABLE "vehicle" ADD COLUMN "vinData" TEXT')

    if "order" in tableNames:
        orderColumns = {
            column["name"] for column in inspector.get_columns("order")
        }
        if "isClosed" not in orderColumns:
            migrations.append(
                'ALTER TABLE "order" '
                'ADD COLUMN "isClosed" BOOLEAN NOT NULL DEFAULT 0'
            )
        if "closedAt" not in orderColumns:
            migrations.append(
                'ALTER TABLE "order" ADD COLUMN "closedAt" DATETIME'
            )
        if "lastOpenedAt" not in orderColumns:
            migrations.append(
                'ALTER TABLE "order" ADD COLUMN "lastOpenedAt" DATETIME'
            )

    if "cost" in tableNames:
        costColumns = {
            column["name"] for column in inspector.get_columns("cost")
        }
        if "saleAmount" not in costColumns:
            migrations.append(
                'ALTER TABLE "cost" ADD COLUMN "saleAmount" FLOAT NOT NULL DEFAULT 0'
            )
        if "markup" not in costColumns:
            migrations.append(
                'ALTER TABLE "cost" ADD COLUMN "markup" VARCHAR(10) NOT NULL DEFAULT \'manual\''
            )
        if "manualFields" not in costColumns:
            migrations.append('ALTER TABLE "cost" ADD COLUMN "manualFields" TEXT')
        if "quantity" not in costColumns:
            migrations.append(
                'ALTER TABLE "cost" ADD COLUMN "quantity" FLOAT NOT NULL DEFAULT 1'
            )
        if "discount" not in costColumns:
            migrations.append(
                'ALTER TABLE "cost" ADD COLUMN "discount" FLOAT NOT NULL DEFAULT 0'
            )

    for tableName in ("cost", "standard_position"):
        if tableName in tableNames and "manualFields" not in {
            column["name"] for column in inspector.get_columns(tableName)
        }:
            migrations.append(
                f'ALTER TABLE "{tableName}" '
                "ADD COLUMN \"manualFields\" TEXT NOT NULL DEFAULT '{}'"
            )

    if "work_time" in tableNames:
        workTimeColumns = {
            column["name"] for column in inspector.get_columns("work_time")
        }
        if "isBillable" not in workTimeColumns:
            migrations.append(
                'ALTER TABLE "work_time" '
                'ADD COLUMN "isBillable" BOOLEAN NOT NULL DEFAULT 1'
            )

    if "user" in tableNames:
        userColumns = {
            column["name"] for column in inspector.get_columns("user")
        }
        if "name" not in userColumns:
            migrations.append('ALTER TABLE "user" ADD COLUMN "name" VARCHAR(100)')
        if "isAdmin" not in userColumns:
            migrations.append(
                'ALTER TABLE "user" '
                'ADD COLUMN "isAdmin" BOOLEAN NOT NULL DEFAULT 0'
            )
        for contactColumn, size in (("phone", 50), ("city", 100)):
            if contactColumn not in userColumns:
                migrations.append(
                    f'ALTER TABLE "user" ADD COLUMN "{contactColumn}" VARCHAR({size})'
                )
        if "role" not in userColumns:
            roleColumnWasMissing = True
            migrations.append(
                'ALTER TABLE "user" '
                "ADD COLUMN \"role\" VARCHAR(20) NOT NULL DEFAULT 'customer'"
            )
        if "hourlyRate" not in userColumns:
            migrations.append(
                'ALTER TABLE "user" '
                'ADD COLUMN "hourlyRate" FLOAT NOT NULL DEFAULT 0'
            )

    if "spare_part" in tableNames:
        if "stock" not in {column["name"] for column in inspector.get_columns("spare_part")}:
            migrations.append('ALTER TABLE "spare_part" ADD COLUMN "stock" FLOAT NOT NULL DEFAULT 0')

    if "cost" in tableNames:
        if "sparePartId" not in {column["name"] for column in inspector.get_columns("cost")}:
            migrations.append('ALTER TABLE "cost" ADD COLUMN "sparePartId" INTEGER')

    if migrations:
        with db.engine.begin() as connection:
            for statement in migrations:
                connection.execute(text(statement))

    normalizeExistingUsers(roleColumnWasMissing)


def normalizeExistingUsers(roleColumnWasMissing=False):
    changed = False

    for user in User.query.order_by(User.id).all():
        if not (user.name or "").strip():
            user.name = user.email
            changed = True
        if user.role not in ROLE_LABELS or roleColumnWasMissing:
            user.role = ROLE_ADMIN if user.isAdmin else ROLE_TECHNICIAN
            changed = True
        shouldBeAdmin = user.role == ROLE_ADMIN
        if bool(user.isAdmin) != shouldBeAdmin:
            user.isAdmin = shouldBeAdmin
            changed = True

    if User.query.count() and not User.query.filter_by(role=ROLE_ADMIN).first():
        firstUser = User.query.order_by(User.id).first()
        firstUser.role = ROLE_ADMIN
        firstUser.isAdmin = True
        changed = True

    if changed:
        db.session.commit()


def parseFormDate(value):
    if not value:
        return datetime.now()
    return datetime.fromisoformat(value)


def parseFormAmount(value):
    if value is None or str(value).strip() == "":
        return 0
    return float(str(value).replace(",", "."))


def parseFormQuantity(value):
    if value is None or str(value).strip() == "":
        return 1
    return float(str(value).replace(",", "."))


PRICE_FIELD_NAMES = {
    "quantity", "ekNet", "ekGross", "markupEur", "markupPct",
    "vkNet", "vkGross", "discountEur", "discountPct", "price",
}


def parseManualFields(value):
    """Validate the JSON map of manually entered price fields sent by the form."""
    try:
        data = json.loads(value or "{}")
    except ValueError:
        return "{}"
    if not isinstance(data, dict):
        return "{}"
    return json.dumps({
        key: number
        for key, number in data.items()
        if key in PRICE_FIELD_NAMES and isFiniteNumber(number)
    })


def isFiniteNumber(value):
    """True for finite numbers and numeric strings (the price calculator stores typed text)."""
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return False
    try:
        return math.isfinite(float(str(value).replace(",", ".")))
    except ValueError:
        return False


def applyCostForm(cost, form):
    """Store the gross purchase and sale prices and the per-unit discount.

    Net prices, markup, discount percent and total are derived in the browser
    by cost_markup.js; only the manually typed ones are kept, in manualFields.
    """
    cost.amount = parseFormAmount(form.get("amount"))
    cost.quantity = parseFormQuantity(form.get("quantity"))
    cost.markup = MARKUP_MANUAL
    cost.saleAmount = parseFormAmount(form.get("saleAmount"))
    cost.discount = parseFormAmount(form.get("discount"))
    cost.manualFields = form.get("manualFields") or None


def parseFormInteger(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def normalizePhone(value):
    """Return a phone number as "+43 660 1234567"; empty input gives None.

    Accepts +43 / 0043 / national 0 prefixes with or without spaces, dashes, slashes
    or brackets. Raises ValueError for anything that is not a plausible number.
    """
    raw = (value or "").strip()
    if not raw:
        return None
    if re.search(r"[^\d\s+()/.-]", raw) or raw.count("+") > raw[:1].count("+"):
        raise ValueError(raw)
    digits = re.sub(r"\D", "", raw)
    if raw.startswith("+"):
        pass
    elif digits.startswith("00"):
        digits = digits[2:]
    elif digits.startswith("0"):
        digits = "43" + digits[1:]  # national number: Austria is the default
    else:
        raise ValueError(raw)
    if not 8 <= len(digits) <= 15 or digits.startswith("0"):
        raise ValueError(raw)
    # shortcut: Austrian numbers get area/mobile code grouping (Vienna 1 digit,
    # else 3); other countries get a 2-digit country code and one block. Upgrade
    # to the phonenumbers package if more countries need exact grouping.
    if digits.startswith("43"):
        rest = digits[2:]
        area = 1 if rest.startswith("1") else 3
        return f"+43 {rest[:area]} {rest[area:]}"
    return f"+{digits[:2]} {digits[2:]}"


def parseRole(value, fallback=ROLE_CUSTOMER):
    return value if value in ROLE_LABELS else fallback


def validateServiceHistoryData(dateValue, mileageValue, categories, works):
    """Validate both web entries and imported history without changing records."""
    try:
        parsedDate = date.fromisoformat(dateValue)
        if parsedDate.isoformat() != dateValue:
            raise ValueError
    except (ValueError, TypeError):
        raise ValueError("Bitte ein gültiges Datum im Format JJJJ-MM-TT angeben.")

    mileageText = str(mileageValue)
    if (
        not mileageText.isascii()
        or not mileageText.isdecimal()
        or len(mileageText) > 10
        or int(mileageText) > 2147483647
    ):
        raise ValueError(
            "Bitte einen ganzen Kilometerstand zwischen 0 und 2147483647 angeben."
        )

    categoryValues = [item["value"] for item in SERVICE_CATEGORIES]
    workValues = [value for value, _ in STANDARD_WORK_OPTIONS]
    if not isinstance(categories, list) or not categories:
        raise ValueError("Bitte mindestens eine Kategorie auswählen.")
    if any(value not in categoryValues for value in categories):
        raise ValueError("Die ausgewählte Kategorie ist ungültig.")
    if not isinstance(works, list) or any(value not in workValues for value in works):
        raise ValueError("Die ausgewählte Standardarbeit ist ungültig.")

    return (
        parsedDate,
        int(mileageText),
        [value for value in categoryValues if value in categories],
        [value for value in workValues if value in works],
    )


UNKNOWN_FUEL_LITERS = Decimal("0.001")


def parseCheckboxValue(value):
    if isinstance(value, bool):
        return value
    if isinstance(value, str) and value in {"", "on", "true", "false", "1", "0"}:
        return value in {"on", "true", "1"}
    raise ValueError("Bitte eine gültige Angabe zur Volltankung machen.")


def validateFuelEntryData(
    dateValue, litersValue, mileageValue, priceValue, isFullTankValue,
    isAmountUnknownValue=False,
):
    """Share strict validation between tank-book forms and JSON imports."""
    try:
        parsedDate = date.fromisoformat(dateValue)
        if parsedDate.isoformat() != dateValue:
            raise ValueError
    except (ValueError, TypeError):
        raise ValueError("Bitte ein gültiges Datum im Format JJJJ-MM-TT angeben.")

    def parseDecimal(value, label, places, maximum, optional=False):
        if optional and (value is None or value == ""):
            return None
        numberText = str(value).strip().replace(",", ".")
        if len(numberText) > 25 or not re.fullmatch(
            rf"[0-9]+(?:\.[0-9]{{1,{places}}})?", numberText,
        ):
            raise ValueError(
                f"{label}: Bitte eine Zahl mit höchstens {places} Nachkommastellen "
                "ohne Tausendertrennzeichen angeben."
            )
        number = Decimal(numberText)
        if number > Decimal(maximum) or (not optional and number <= 0):
            raise ValueError(
                f"{label}: Bitte einen Wert {'ab 0' if optional else 'größer als 0'} "
                f"bis {maximum.replace('.', ',')} angeben."
            )
        return number

    try:
        isAmountUnknown = parseCheckboxValue(isAmountUnknownValue)
    except ValueError:
        raise ValueError("Bitte eine gültige Angabe zu unbekannter Menge machen.")
    if isAmountUnknown:
        liters, price = UNKNOWN_FUEL_LITERS, None
    else:
        liters = parseDecimal(litersValue, "Menge (Liter)", 3, "9999999.999")
        price = parseDecimal(
            priceValue, "Gesamtpreis (€)", 2, "9999999999.99", optional=True,
        )
    mileage = None
    if mileageValue is not None and mileageValue != "":
        mileageText = str(mileageValue).strip()
        if (
            not re.fullmatch(r"[0-9]{1,10}", mileageText)
            or int(mileageText) > 2147483647
        ):
            raise ValueError(
                "Bitte einen ganzen Kilometerstand zwischen 0 und 2147483647 "
                "ohne Tausendertrennzeichen angeben."
            )
        mileage = int(mileageText)

    isFullTank = parseCheckboxValue(isFullTankValue)

    return {
        "date": parsedDate, "liters": liters, "mileage": mileage,
        "price": price, "isFullTank": isFullTank,
        "isAmountUnknown": isAmountUnknown,
    }


def currentUser():
    userId = session.get("userId")
    if not userId:
        return None
    return db.session.get(User, userId)


def isCurrentUserAdmin():
    user = currentUser()
    return bool(user and user.canManageUsers)


def adminRedirect():
    flash("Nur Admins können Benutzer verwalten.", "danger")
    return redirect(url_for("index"))


def accessDeniedRedirect():
    flash("Dafür hast du keine Berechtigung.", "danger")
    return redirect(url_for("index"))


def canAccessVehicle(vehicleItem):
    user = currentUser()
    if not user:
        return False
    if user.canAccessAllVehicles:
        return True
    return any(
        assignedUser.id == user.id for assignedUser in vehicleItem.assignedUsers
    )


def canAccessOrder(orderItem):
    return canAccessVehicle(orderItem.vehicle)


def canModifyVehicleData():
    user = currentUser()
    return bool(user and user.canModifyVehicles)


def visibleAttachedVehicles(orderItem):
    return [
        vehicleItem
        for vehicleItem in orderItem.attachedVehicles
        if canAccessVehicle(vehicleItem)
    ]


def orderTotalsForCurrentUser(orderItem):
    totals = directOrderTotals(orderItem)
    for attachedVehicle in visibleAttachedVehicles(orderItem):
        totals = addTotals(totals, ownVehicleTotals(attachedVehicle))
    return totals


def billableHoursForCurrentUser(orderItem):
    """Sum the billable hours of the order and its visible attached vehicles."""
    vehicles = visibleAttachedVehicles(orderItem)
    workTimes = list(orderItem.times) + [
        workTime
        for attachedVehicle in vehicles
        for attachedOrder in attachedVehicle.orders
        for workTime in attachedOrder.times
    ]
    return sum((item.hours or 0) for item in workTimes if item.isBillable)


def vehicleTotalsForCurrentUser(vehicleItem):
    user = currentUser()
    if user and user.canAccessAllVehicles:
        return vehicleTotals(vehicleItem)

    totalCost, totalIncome, totalHours, _ = ownVehicleTotals(vehicleItem)
    attachedVehicleIds = set()

    for orderItem in vehicleItem.orders:
        for attachedVehicle in visibleAttachedVehicles(orderItem):
            if attachedVehicle.id in attachedVehicleIds:
                continue
            attachedVehicleIds.add(attachedVehicle.id)
            (
                attachedCost,
                attachedIncome,
                attachedHours,
                _,
            ) = ownVehicleTotals(attachedVehicle)
            totalCost += attachedCost
            totalIncome += attachedIncome
            totalHours += attachedHours

    return totalCost, totalIncome, totalHours, totalIncome - totalCost


def vehicleSortKey(vehicleItem):
    openedAt = vehicleItem.lastOpenedAt or datetime.min
    return (
        openedAt,
        (vehicleItem.brand or "").lower(),
        (vehicleItem.model or "").lower(),
        vehicleItem.id,
    )


def visibleVehicles():
    user = currentUser()
    if not user:
        return []
    if user.canAccessAllVehicles:
        return Vehicle.query.order_by(
            Vehicle.lastOpenedAt.desc().nullslast(),
            Vehicle.brand,
            Vehicle.model,
            Vehicle.id,
        ).all()
    return sorted(user.vehicles, key=vehicleSortKey, reverse=True)


def visibleVehicleIds():
    user = currentUser()
    if not user:
        return []
    if user.canAccessAllVehicles:
        return None
    return [vehicleItem.id for vehicleItem in user.vehicles]


def visibleOrdersQuery(showClosed=None):
    query = Order.query
    if showClosed is not None:
        query = query.filter_by(isClosed=showClosed)

    vehicleIds = visibleVehicleIds()
    if vehicleIds is not None:
        query = query.filter(Order.vehicle_id.in_(vehicleIds))

    return query


def sortedUsers(users):
    return sorted(
        users,
        key=lambda user: (
            (user.displayName or "").lower(),
            (user.email or "").lower(),
            user.id,
        ),
    )


def allUsers():
    return sortedUsers(User.query.all())


def staffUsers():
    return sortedUsers(
        User.query.filter(User.role.in_([ROLE_TECHNICIAN, ROLE_ADMIN])).all()
    )


def selectedUsersFromForm():
    userIds = {
        userId
        for userId in (
            parseFormInteger(value) for value in request.form.getlist("user_ids")
        )
        if userId is not None
    }
    if not userIds:
        return []
    return sortedUsers(User.query.filter(User.id.in_(userIds)).all())


def userOptionValues(users):
    values = set()
    for user in users:
        values.add(user.displayName)
        values.add(user.email)
    return values


def directOrderTotals(orderItem):
    totalCost = sum(item.purchaseTotal for item in orderItem.costs)
    totalIncome = sum((item.amount or 0) for item in orderItem.incomes)
    totalHours = sum((item.hours or 0) for item in orderItem.times)
    return totalCost, totalIncome, totalHours, totalIncome - totalCost


def addTotals(firstTotals, secondTotals):
    return tuple(
        first + second for first, second in zip(firstTotals, secondTotals)
    )


def ownVehicleTotals(vehicleItem):
    totalCost = sum(
        cost.purchaseTotal
        for orderItem in vehicleItem.orders
        for cost in orderItem.costs
    )
    totalIncome = sum(
        (income.amount or 0)
        for orderItem in vehicleItem.orders
        for income in orderItem.incomes
    )
    totalHours = sum(
        (workTime.hours or 0)
        for orderItem in vehicleItem.orders
        for workTime in orderItem.times
    )
    return totalCost, totalIncome, totalHours, totalIncome - totalCost


def orderTotals(orderItem):
    totals = directOrderTotals(orderItem)
    for attachedVehicle in orderItem.attachedVehicles:
        totals = addTotals(totals, ownVehicleTotals(attachedVehicle))
    return totals


def vehicleTotals(vehicleItem):
    totalCost, totalIncome, totalHours, _ = ownVehicleTotals(vehicleItem)
    attachedVehicleIds = set()

    for orderItem in vehicleItem.orders:
        for attachedVehicle in orderItem.attachedVehicles:
            if attachedVehicle.id in attachedVehicleIds:
                continue
            attachedVehicleIds.add(attachedVehicle.id)
            (
                attachedCost,
                attachedIncome,
                attachedHours,
                _,
            ) = ownVehicleTotals(attachedVehicle)
            totalCost += attachedCost
            totalIncome += attachedIncome
            totalHours += attachedHours

    return totalCost, totalIncome, totalHours, totalIncome - totalCost


def totalsSummary(item, totals):
    totalCost, totalIncome, totalHours, result = totals
    return {
        "item": item,
        "totalCost": totalCost,
        "totalIncome": totalIncome,
        "totalHours": totalHours,
        "result": result,
    }


def closedOrderRedirect(orderItem):
    flash(
        "Dieser Auftrag ist abgeschlossen und kann nicht mehr bearbeitet werden.",
        "warning",
    )
    return redirect(url_for("order", orderId=orderItem.id))


@app.template_filter("currency")
def currencyFilter(value):
    return f"{(value or 0):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


@app.template_filter("categoryIcon")
def categoryIconFilter(path):
    return Markup(f'<svg class="icon" viewBox="0 0 24 24" aria-hidden="true"><path d="{path}"/></svg>')


@app.template_filter("dateTime")
def dateTimeFilter(value):
    return value.strftime("%d.%m.%Y %H:%M") if value else "–"


@app.template_filter("fuelNumber")
def fuelNumberFilter(value, places=2):
    if value is None:
        return "–"
    return f"{value:,.{places}f}".replace(",", "X").replace(".", ",").replace("X", ".")


@app.template_filter("userList")
def userListFilter(users):
    names = [user.displayName for user in sortedUsers(users or [])]
    return ", ".join(names) if names else "Keine Benutzer"


@app.context_processor
def injectCurrentUser():
    return {
        "currentUser": currentUser(),
        "myClock": (
            TimeClock.query.filter_by(user_id=session["userId"]).first()
            if session.get("userId") else None
        ),
        "orderVehicles": (
            visibleVehicles()
            if session.get("userId") and (currentUser() or User()).canModifyVehicles else []
        ),
        "clockOrders": (
            visibleOrdersQuery(False).order_by(Order.date.desc()).all()
            if session.get("userId") and (currentUser() or User()).canModifyVehicles else []
        ),
        "userLabel": "Benutzer" if (currentUser() or User()).canManageUsers else "Kunde",
        "roleOptions": ROLE_OPTIONS,
        "vatRatePercent": VAT_RATE_PERCENT,
    }


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        email = request.form.get("email", "").strip()
        password = request.form.get("password", "")
        user = User.query.filter_by(email=email).first()

        if user and check_password_hash(user.passwordHash, password):
            session["userId"] = user.id
            flash("Erfolgreich angemeldet.", "success")
            return redirect(url_for("dashboard"))

        flash("E-Mail-Adresse oder Passwort ist falsch.", "danger")

    return render_template("login.html")


@app.route("/logout")
def logout():
    session.clear()
    flash("Du wurdest abgemeldet.", "info")
    return redirect(url_for("login"))


def stopClock(clock):
    """Book the elapsed time as work time on the clock's order and remove the clock."""
    hours = max(0.01, round((datetime.now() - clock.startedAt).total_seconds() / 3600, 2))
    db.session.add(WorkTime(
        description=clock.description or "Arbeitszeit",
        hours=hours,
        person=clock.user.displayName,
        date=datetime.now(),
        isBillable=True,
        order=clock.order,
    ))
    db.session.delete(clock)
    return hours


def liveClocks(orderIds=None):
    query = TimeClock.query.order_by(TimeClock.startedAt)
    if orderIds is not None:
        query = query.filter(TimeClock.order_id.in_(orderIds))
    return query.all()


@app.route("/dashboard")
@loginRequired
def dashboard():
    openOrders = visibleOrdersQuery(False).order_by(Order.date.desc()).all()
    clocksByOrder = {}
    if currentUser().canModifyVehicles:
        for clock in liveClocks([item.id for item in openOrders]):
            clocksByOrder.setdefault(clock.order_id, []).append(clock)
    openOrders.sort(key=lambda item: -len(clocksByOrder.get(item.id, [])))
    return render_template(
        "dashboard.html",
        openOrders=openOrders,
        clocksByOrder=clocksByOrder,
        vehicleCount=len(visibleVehicles()),
        closedOrderCount=visibleOrdersQuery(True).count(),
        openIncome=sum(sum(i.amount or 0 for i in item.incomes) for item in openOrders),
    )


@app.route("/clock/start", methods=["POST"])
@loginRequired
def clockStart():
    orderItem = db.session.get(Order, request.form.get("orderId", type=int) or 0)
    if not canModifyVehicleData() or not orderItem or not canAccessOrder(orderItem) or orderItem.isClosed:
        return accessDeniedRedirect()
    user = currentUser()
    running = TimeClock.query.filter_by(user_id=user.id).first()
    if running:
        stopClock(running)
        db.session.flush()
    db.session.add(TimeClock(
        user_id=user.id,
        order_id=orderItem.id,
        description=request.form.get("description", "").strip()[:200],
    ))
    db.session.commit()
    flash(f"Angestempelt: {orderItem.title}", "success")
    return redirect(request.referrer or url_for("dashboard"))


@app.route("/clock/stop", methods=["POST"])
@loginRequired
def clockStop():
    clock = TimeClock.query.filter_by(user_id=currentUser().id).first()
    if clock:
        hours = stopClock(clock)
        db.session.commit()
        flash(f"Arbeitszeit erfasst: {hours:g} h", "success")
    return redirect(request.referrer or url_for("dashboard"))


@app.route("/")
@loginRequired
def index():
    vehicles = visibleVehicles()
    openOrderCount = visibleOrdersQuery(False).count()
    closedOrderCount = visibleOrdersQuery(True).count()
    return render_template(
        "index.html",
        vehicles=vehicles,
        openOrderCount=openOrderCount,
        closedOrderCount=closedOrderCount,
    )


@app.route("/orders")
@loginRequired
def orders():
    showClosed = request.args.get("status") == "closed"
    orderItems = (
        visibleOrdersQuery(showClosed)
        .order_by(
            Order.lastOpenedAt.desc().nullslast(),
            Order.date.desc(),
            Order.id.desc(),
        )
        .all()
    )
    return render_template(
        "orders.html",
        orders=orderItems,
        showClosed=showClosed,
        openCount=visibleOrdersQuery(False).count(),
        closedCount=visibleOrdersQuery(True).count(),
    )


@app.route("/search")
@loginRequired
def search():
    """Quick search over everything the current user may see."""
    term = request.args.get("q", "").strip().lower()
    if not term:
        return jsonify([])

    def matches(*values):
        return term in " ".join(str(value) for value in values if value).lower()

    categoryLabels = {item["value"]: item["label"] for item in SERVICE_CATEGORIES}
    workLabels = dict(STANDARD_WORK_OPTIONS)
    limit = 6
    vehicleHits, orderHits, historyHits, userHits = [], [], [], []

    for item in visibleVehicles():
        owners = " ".join(user.displayName or "" for user in item.assignedUsers)
        if matches(
            item.brand, item.model, item.licensePlate, item.vin,
            item.firstRegistration, item.engineOil, item.gearboxOil,
            item.diffOil, item.coolant, item.fuel, item.engineCode, owners,
        ):
            vehicleHits.append({
                "label": item.displayName or "Unbenanntes Fahrzeug",
                "meta": f"{item.licensePlate or 'Kein Kennzeichen'} · {item.vin or '–'}",
                "url": url_for("vehicle", vehicleId=item.id),
            })
        for entry in item.serviceHistory:
            if matches(
                entry.description, entry.date.strftime("%d.%m.%Y"),
                " ".join(categoryLabels.get(value, value) for value in entry.categories or []),
                " ".join(workLabels.get(value, value) for value in entry.works or []),
                entry.engineOil, entry.gearboxOil, entry.diffOil,
            ):
                historyHits.append({
                    "label": (entry.description or "Historieneintrag").splitlines()[0][:80],
                    "meta": f"{item.displayName} · {entry.date.strftime('%d.%m.%Y')} · {entry.mileage} km",
                    "url": url_for("vehicle", vehicleId=item.id, _anchor=f"history-entry-{entry.id}"),
                })

    for item in visibleOrdersQuery().all():
        owners = " ".join(user.displayName or "" for user in item.vehicle.assignedUsers)
        if matches(
            item.id, item.title, item.description,
            item.date.strftime("%d.%m.%Y") if item.date else "",
            item.vehicle.displayName, item.vehicle.licensePlate, owners,
        ):
            orderHits.append({
                "label": item.title or "Auftrag",
                "meta": f"{item.vehicle.displayName} · {'geschlossen' if item.isClosed else 'offen'}",
                "url": url_for("order", orderId=item.id),
            })

    if isCurrentUserAdmin():
        for item in User.query.order_by(User.name, User.email).all():
            if matches(item.name, item.email, item.roleLabel):
                userHits.append({
                    "label": item.displayName,
                    "meta": f"{item.roleLabel} · {item.email}",
                    "url": url_for("userDetail", userId=item.id),
                })

    groups = [
        {"title": title, "items": hits[:limit]}
        for title, hits in (
            ("Fahrzeuge", vehicleHits), ("Aufträge", orderHits),
            ("Servicehistorie", historyHits), ("Benutzer", userHits),
        )
        if hits
    ]
    return jsonify(groups)


@app.route("/users", methods=["GET", "POST"])
@loginRequired
def users():
    if not isCurrentUserAdmin():
        return adminRedirect()

    if request.method == "POST":
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip()
        password = request.form.get("password", "")
        passwordConfirm = request.form.get("passwordConfirm", "")
        role = parseRole(request.form.get("role"))
        try:
            hourlyRate = max(parseFormAmount(request.form.get("hourlyRate")), 0)
        except ValueError:
            flash("Bitte einen gültigen Stundenlohn angeben.", "danger")
            return redirect(url_for("users"))

        if not name or not email or not password:
            flash("Name, E-Mail-Adresse und Passwort sind Pflichtfelder.", "danger")
            return redirect(url_for("users"))
        if password != passwordConfirm:
            flash("Die Passwörter stimmen nicht überein.", "danger")
            return redirect(url_for("users"))
        if User.query.filter_by(email=email).first():
            flash("Diese E-Mail-Adresse ist bereits vergeben.", "danger")
            return redirect(url_for("users"))
        try:
            phone = normalizePhone(request.form.get("phone"))
        except ValueError:
            flash("Die Telefonnummer ist ungültig.", "danger")
            return redirect(url_for("users"))

        db.session.add(
            User(
                name=name,
                email=email,
                passwordHash=generate_password_hash(password),
                isAdmin=role == ROLE_ADMIN,
                role=role,
                hourlyRate=hourlyRate,
                phone=phone,
                city=request.form.get("city", "").strip() or None,
            )
        )
        db.session.commit()
        flash("Benutzer wurde angelegt.", "success")
        return redirect(url_for("users"))

    userItems = allUsers()
    return render_template("users.html", users=userItems)


@app.route("/users/<int:userId>")
@loginRequired
def userDetail(userId):
    if not isCurrentUserAdmin():
        return adminRedirect()
    user = User.query.get_or_404(userId)
    vehicles = sorted(user.vehicles, key=lambda item: (item.displayName or "").lower())
    orderItems = sorted(
        (item for vehicle in vehicles for item in vehicle.orders),
        key=lambda item: item.date or datetime.min, reverse=True,
    )
    invoiceItems = sorted(
        (invoice for item in orderItems for invoice in item.invoices),
        key=lambda invoice: invoice.id, reverse=True,
    )
    totals = [vehicleTotals(vehicle) for vehicle in vehicles]
    cost, income, hours = (sum(row[i] for row in totals) for i in (0, 1, 2))
    return render_template(
        "user_detail.html", viewedUser=user, vehicles=vehicles, orders=orderItems,
        invoices=invoiceItems,
        totalCost=cost, totalIncome=income, totalHours=hours, result=income - cost,
    )


@app.route("/users/<int:userId>/edit", methods=["POST"])
@loginRequired
def editUser(userId):
    if not isCurrentUserAdmin():
        return adminRedirect()

    user = User.query.get_or_404(userId)
    name = request.form.get("name", "").strip()
    email = request.form.get("email", "").strip()
    password = request.form.get("password", "")
    passwordConfirm = request.form.get("passwordConfirm", "")
    role = parseRole(request.form.get("role"), user.role)
    try:
        hourlyRate = max(parseFormAmount(request.form.get("hourlyRate")), 0)
    except ValueError:
        flash("Bitte einen gültigen Stundenlohn angeben.", "danger")
        return redirect(url_for("users"))

    if not name or not email:
        flash("Name und E-Mail-Adresse sind Pflichtfelder.", "danger")
        return redirect(url_for("users"))

    existingUser = User.query.filter_by(email=email).first()
    if existingUser and existingUser.id != user.id:
        flash("Diese E-Mail-Adresse ist bereits vergeben.", "danger")
        return redirect(url_for("users"))

    try:
        phone = normalizePhone(request.form.get("phone"))
    except ValueError:
        flash("Die Telefonnummer ist ungültig.", "danger")
        return redirect(url_for("users"))

    if password or passwordConfirm:
        if password != passwordConfirm:
            flash("Die Passwörter stimmen nicht überein.", "danger")
            return redirect(url_for("users"))
        if not password:
            flash("Das Passwort darf nicht leer sein.", "danger")
            return redirect(url_for("users"))

    if user.id == session.get("userId") and role != ROLE_ADMIN:
        flash("Du kannst dir nicht selbst die Admin-Rolle entziehen.", "danger")
        return redirect(url_for("users"))

    if (
        user.role == ROLE_ADMIN
        and role != ROLE_ADMIN
        and User.query.filter_by(role=ROLE_ADMIN).count() <= 1
    ):
        flash("Mindestens ein Admin muss erhalten bleiben.", "danger")
        return redirect(url_for("users"))

    user.name = name
    user.email = email
    user.phone = phone
    user.city = request.form.get("city", "").strip() or None
    user.role = role
    user.isAdmin = role == ROLE_ADMIN
    user.hourlyRate = hourlyRate
    if password:
        user.passwordHash = generate_password_hash(password)
    db.session.commit()
    flash("Benutzer wurde gespeichert.", "success")
    return redirect(url_for("users"))


@app.route("/users/<int:userId>/delete", methods=["POST"])
@loginRequired
def deleteUser(userId):
    if not isCurrentUserAdmin():
        return adminRedirect()

    user = User.query.get_or_404(userId)

    if user.id == session.get("userId"):
        flash("Du kannst deinen eigenen Benutzer nicht löschen.", "danger")
        return redirect(url_for("users"))

    if (
        user.role == ROLE_ADMIN
        and User.query.filter_by(role=ROLE_ADMIN).count() <= 1
    ):
        flash("Mindestens ein Admin muss erhalten bleiben.", "danger")
        return redirect(url_for("users"))

    user.vehicles.clear()
    TimeClock.query.filter_by(user_id=user.id).delete()
    db.session.delete(user)
    db.session.commit()
    flash("Benutzer wurde gelöscht.", "success")
    return redirect(url_for("users"))


@app.route("/add_vehicle", methods=["GET", "POST"])
@loginRequired
def addVehicle():
    if not canModifyVehicleData():
        return accessDeniedRedirect()

    if request.method == "POST":
        try:
            intervals = parseServiceIntervalsFromForm(request.form)
            registration = joinRegistration(
                request.form.get("regDay"), request.form.get("regMonth"), request.form.get("regYear"))
        except ValueError as error:
            flash(str(error), "danger")
            return render_template(
                "add_vehicle.html", users=allUsers(),
                standardWorkOptions=STANDARD_WORK_OPTIONS,
                intervalValues=serviceIntervalFormValues(form=request.form),
            ), 400
        newVehicle = Vehicle(
            brand=request.form.get("brand", "").strip(),
            model=request.form.get("model", "").strip(),
            vin=request.form.get("vin", "").strip(),
            vinData=json.dumps(parseStoredDetails(request.form.get("vinData"))),
            firstRegistration=registration,
            engineOil=request.form.get("engineOil", "").strip(),
            gearboxOil=request.form.get("gearboxOil", "").strip(),
            diffOil=request.form.get("diffOil", "").strip(),
            coolant=request.form.get("coolant", "").strip(),
            fuel=request.form.get("fuel", "").strip(),
            engineCode=request.form.get("engineCode", "").strip(),
            licensePlate=request.form.get("licensePlate", "").strip(),
        )
        newVehicle.assignedUsers = selectedUsersFromForm()
        applyServiceIntervals(newVehicle, intervals)
        db.session.add(newVehicle)
        db.session.commit()
        flash("Fahrzeug wurde angelegt.", "success")
        return redirect(url_for("vehicle", vehicleId=newVehicle.id))

    return render_template(
        "add_vehicle.html", users=allUsers(),
        standardWorkOptions=STANDARD_WORK_OPTIONS,
        intervalValues=serviceIntervalFormValues(),
    )


@app.route("/vehicle/<int:vehicleId>")
@loginRequired
def vehicle(vehicleId):
    vehicleItem = Vehicle.query.get_or_404(vehicleId)
    if not canAccessVehicle(vehicleItem):
        return accessDeniedRedirect()

    vehicleItem.lastOpenedAt = datetime.now()
    db.session.commit()

    openOrders = sorted(
        (item for item in vehicleItem.orders if not item.isClosed),
        key=lambda item: (
            item.lastOpenedAt or datetime.min,
            item.date or datetime.min,
            item.id,
        ),
        reverse=True,
    )
    closedOrders = sorted(
        (item for item in vehicleItem.orders if item.isClosed),
        key=lambda item: (
            item.lastOpenedAt or datetime.min,
            item.closedAt or item.date or datetime.min,
            item.id,
        ),
        reverse=True,
    )
    attachedOrders = sorted(
        (item for item in vehicleItem.attachedToOrders if canAccessOrder(item)),
        key=lambda item: (
            item.lastOpenedAt or datetime.min,
            item.date or datetime.min,
            item.id,
        ),
        reverse=True,
    )
    totalCost, totalIncome, totalHours, result = vehicleTotalsForCurrentUser(
        vehicleItem
    )
    historyFilters = {
        key: request.args.get(key, "").strip() for key in ("category", "work", "q")
    }
    historyEntries = (
        ServiceHistoryEntry.query.filter_by(vehicle_id=vehicleId)
        .options(selectinload(ServiceHistoryEntry.orders))
        .order_by(ServiceHistoryEntry.date.desc(), ServiceHistoryEntry.id.desc())
        .all()
    )
    historyTotal = len(historyEntries)
    latestHistoryEntry = historyEntries[0] if historyEntries else None
    latestOils = {
        field: next((entry for entry in historyEntries if getattr(entry, field)), None)
        for field, _, _ in HISTORY_OIL_FIELDS
    }
    historyCurvePoints = buildHistoryCurve(historyEntries, vehicleItem.fuelEntries)
    serviceIntervalOverview = buildServiceIntervalOverview(vehicleItem, historyEntries)
    lastInspection = next(
        (entry for entry in historyEntries
         if "inspection" in entry.works or "inspection" in entry.categories),
        None,
    )
    inspectionStatus = buildInspectionStatus(
        vehicleItem.firstRegistration,
        lastInspection.date if lastInspection else None,
        date.today(),
    )
    # Casefold also handles German umlauts; search terms are literal substrings.
    historyEntries = [
        entry for entry in historyEntries
        if (not historyFilters["category"] or historyFilters["category"] in entry.categories)
        and (not historyFilters["work"] or historyFilters["work"] in entry.works)
        and historyFilters["q"].casefold() in entry.description.casefold()
    ]

    return render_template(
        "vehicle.html",
        vehicle=vehicleItem,
        openOrders=openOrders,
        closedOrders=closedOrders,
        attachedOrders=attachedOrders,
        totalCost=totalCost,
        totalHours=totalHours,
        totalIncome=totalIncome,
        result=result,
        historyEntries=historyEntries,
        historyTotal=historyTotal,
        latestHistoryEntry=latestHistoryEntry,
        fuelStatistics=buildFuelStatistics(vehicleItem.fuelEntries),
        latestOils=latestOils,
        serviceIntervalOverview=serviceIntervalOverview,
        inspectionStatus=inspectionStatus,
        historyOilFields=HISTORY_OIL_FIELDS,
        historyCurvePoints=historyCurvePoints,
        historyProjection=projectMileage(historyCurvePoints),
        historyFilters=historyFilters,
        serviceCategories=SERVICE_CATEGORIES,
        standardWorkOptions=STANDARD_WORK_OPTIONS,
        historyOrderLinks={
            entry.id: [item for item in entry.orders if canAccessOrder(item)]
            for entry in historyEntries
        },
    )


def buildHistoryCurve(historyEntries, fuelEntries):
    return [
        {"id": entry.id, "date": entry.date.isoformat(), "mileage": entry.mileage}
        for entry in historyEntries
    ] + [
        {"id": entry.id, "date": entry.date.isoformat(), "mileage": entry.mileage,
         "isFuel": True}
        for entry in fuelEntries if entry.mileage is not None
    ]


@app.route("/vehicle/<int:vehicleId>/history/print")
@loginRequired
def printServiceHistory(vehicleId):
    vehicleItem = Vehicle.query.get_or_404(vehicleId)
    if not canAccessVehicle(vehicleItem):
        return accessDeniedRedirect()

    entries = (
        ServiceHistoryEntry.query.filter_by(vehicle_id=vehicleId)
        .options(selectinload(ServiceHistoryEntry.orders))
        .order_by(ServiceHistoryEntry.date.asc(), ServiceHistoryEntry.id.asc())
        .all()
    )
    curve = buildHistoryCurve(entries, vehicleItem.fuelEntries)
    return render_template(
        "service_history_print.html", vehicle=vehicleItem, historyPrint=True,
        historyEntries=entries, historyTotal=len(entries),
        historyOilFields=HISTORY_OIL_FIELDS,
        historyCurvePoints=curve, historyProjection=projectMileage(curve),
        serviceCategories=SERVICE_CATEGORIES, standardWorkOptions=STANDARD_WORK_OPTIONS,
        historyOrderLinks={
            entry.id: [item for item in entry.orders if canAccessOrder(item)]
            for entry in entries
        },
    )


def serviceHistoryForm(vehicleItem, entry=None):
    availableOrders = (
        Order.query.filter_by(vehicle_id=vehicleItem.id)
        .order_by(Order.date.desc(), Order.id.desc())
        .all()
    )
    formValues = {
        "date": entry.date.isoformat() if entry else date.today().isoformat(),
        "mileage": str(entry.mileage) if entry else "",
        "description": entry.description if entry else "",
        "categories": list(entry.categories) if entry else [],
        "works": list(entry.works) if entry else [],
        "orderIds": [str(item.id) for item in entry.orders] if entry else [],
    }
    formErrors = []
    formValues.update({
        field: (getattr(entry, field) or "") if entry else ""
        for field, _, _ in HISTORY_OIL_FIELDS
    })
    prefillOrder = None
    if entry is None and request.method == "GET":
        prefillOrderId = request.args.get("fromOrder", type=int)
        prefillOrder = next(
            (item for item in availableOrders
             if item.id == prefillOrderId and item.servicePlanItems),
            None,
        )
        if prefillOrder:
            formValues.update(serviceHistoryPrefillFromPlan(prefillOrder))
    if request.method == "POST":
        formValues = {
            key: request.form.get(key, "").strip()
            for key in ("date", "mileage", "description", "engineOil", "gearboxOil", "diffOil")
        }
        formValues.update({
            key: request.form.getlist(key)
            for key in ("categories", "works", "orderIds")
        })
        try:
            oils = parseHistoryOils(formValues)
            parsedDate, mileage, categories, works = validateServiceHistoryData(
                formValues["date"], formValues["mileage"],
                formValues["categories"], formValues["works"],
            )
        except ValueError as error:
            formErrors.append(str(error))

        availableOrderIds = {str(item.id) for item in availableOrders}
        if any(value not in availableOrderIds for value in formValues["orderIds"]):
            formErrors.append(
                "Bitte nur vorhandene Aufträge dieses Fahrzeugs auswählen."
            )

        if not formErrors:
            if entry is None:
                entry = ServiceHistoryEntry(vehicle=vehicleItem)
                db.session.add(entry)
            entry.date = parsedDate
            entry.mileage = mileage
            entry.description = formValues["description"]
            entry.categories = categories
            for field, _, work in HISTORY_OIL_FIELDS:
                setattr(entry, field, oils[field])
                if oils[field] and work not in works:
                    works.append(work)
            entry.works = works
            entry.orders = [
                item for item in availableOrders
                if str(item.id) in formValues["orderIds"]
            ]
            db.session.commit()
            flash("Historieneintrag wurde gespeichert.", "success")
            return redirect(url_for(
                "vehicle", vehicleId=vehicleItem.id, _anchor="service-history",
            ))

    return render_template(
        "service_history_form.html",
        vehicle=vehicleItem,
        entry=entry,
        formValues=formValues,
        formErrors=formErrors,
        prefillOrder=prefillOrder,
        historyOilFields=HISTORY_OIL_FIELDS,
        availableOrders=availableOrders,
        serviceCategories=SERVICE_CATEGORIES,
        standardWorkOptions=STANDARD_WORK_OPTIONS,
    ), 400 if formErrors else 200


@app.route("/vehicle/<int:vehicleId>/history/add", methods=["GET", "POST"])
@loginRequired
def addServiceHistory(vehicleId):
    vehicleItem = Vehicle.query.get_or_404(vehicleId)
    if not canModifyVehicleData() or not canAccessVehicle(vehicleItem):
        return accessDeniedRedirect()
    return serviceHistoryForm(vehicleItem)


@app.route(
    "/vehicle/<int:vehicleId>/history/<int:entryId>/edit", methods=["GET", "POST"],
)
@loginRequired
def editServiceHistory(vehicleId, entryId):
    vehicleItem = Vehicle.query.get_or_404(vehicleId)
    if not canModifyVehicleData() or not canAccessVehicle(vehicleItem):
        return accessDeniedRedirect()
    entry = ServiceHistoryEntry.query.filter_by(
        id=entryId, vehicle_id=vehicleId,
    ).first_or_404()
    return serviceHistoryForm(vehicleItem, entry)


@app.route(
    "/vehicle/<int:vehicleId>/history/<int:entryId>/delete", methods=["POST"],
)
@loginRequired
def deleteServiceHistory(vehicleId, entryId):
    vehicleItem = Vehicle.query.get_or_404(vehicleId)
    if not canModifyVehicleData() or not canAccessVehicle(vehicleItem):
        return accessDeniedRedirect()
    entry = ServiceHistoryEntry.query.filter_by(
        id=entryId, vehicle_id=vehicleId,
    ).first_or_404()
    db.session.delete(entry)
    db.session.commit()
    flash("Historieneintrag wurde gelöscht.", "success")
    return redirect(url_for(
        "vehicle", vehicleId=vehicleId, _anchor="service-history",
    ))


def fuelEntryForm(vehicleItem, entry=None):
    formValues = {
        "date": entry.date.isoformat() if entry else date.today().isoformat(),
        "liters": str(entry.liters) if entry else "",
        "mileage": str(entry.mileage) if entry and entry.mileage is not None else "",
        "price": str(entry.price) if entry and entry.price is not None else "",
        "isFullTank": entry.isFullTank if entry else False,
        "isAmountUnknown": entry.isAmountUnknown if entry else False,
    }
    if entry and entry.isAmountUnknown:
        formValues["liters"] = formValues["price"] = ""
    formErrors = []
    if request.method == "POST":
        formValues = {
            key: request.form.get(key, "").strip()
            for key in ("date", "liters", "mileage", "price")
        }
        fullTankValue = request.form.get("isFullTank", "")
        unknownValue = request.form.get("isAmountUnknown", "")
        formValues["isFullTank"] = fullTankValue in {"on", "true", "1"}
        formValues["isAmountUnknown"] = unknownValue in {"on", "true", "1"}
        try:
            values = validateFuelEntryData(
                formValues["date"], formValues["liters"], formValues["mileage"],
                formValues["price"], fullTankValue, unknownValue,
            )
        except ValueError as error:
            formErrors.append(str(error))
        else:
            if entry is None:
                entry = FuelEntry(vehicle=vehicleItem)
                db.session.add(entry)
            for field, value in values.items():
                setattr(entry, field, value)
            db.session.commit()
            flash("Tankbucheintrag wurde gespeichert.", "success")
            return redirect(url_for(
                "vehicle", vehicleId=vehicleItem.id, _anchor="fuel-statistics",
            ))

    return render_template(
        "fuel_entry_form.html", vehicle=vehicleItem, entry=entry,
        formValues=formValues, formErrors=formErrors,
    ), 400 if formErrors else 200


@app.route("/vehicle/<int:vehicleId>/fuel/add", methods=["GET", "POST"])
@loginRequired
def addFuelEntry(vehicleId):
    vehicleItem = Vehicle.query.get_or_404(vehicleId)
    if not canModifyVehicleData() or not canAccessVehicle(vehicleItem):
        return accessDeniedRedirect()
    return fuelEntryForm(vehicleItem)


@app.route("/vehicle/<int:vehicleId>/fuel/<int:entryId>/edit", methods=["GET", "POST"])
@loginRequired
def editFuelEntry(vehicleId, entryId):
    vehicleItem = Vehicle.query.get_or_404(vehicleId)
    if not canModifyVehicleData() or not canAccessVehicle(vehicleItem):
        return accessDeniedRedirect()
    entry = FuelEntry.query.filter_by(id=entryId, vehicle_id=vehicleId).first_or_404()
    return fuelEntryForm(vehicleItem, entry)


@app.route("/vehicle/<int:vehicleId>/fuel/<int:entryId>/delete", methods=["POST"])
@loginRequired
def deleteFuelEntry(vehicleId, entryId):
    vehicleItem = Vehicle.query.get_or_404(vehicleId)
    if not canModifyVehicleData() or not canAccessVehicle(vehicleItem):
        return accessDeniedRedirect()
    entry = FuelEntry.query.filter_by(id=entryId, vehicle_id=vehicleId).first_or_404()
    db.session.delete(entry)
    db.session.commit()
    flash("Tankbucheintrag wurde gelöscht.", "success")
    return redirect(url_for(
        "vehicle", vehicleId=vehicleId, _anchor="fuel-statistics",
    ))


@app.route("/api/vin/<vin>")
@loginRequired
def vinLookup(vin):
    if not canModifyVehicleData():
        return jsonify({"error": "Keine Berechtigung."}), 403
    result = decodeVin(vin)
    if not currentUser().isAdmin:
        result.pop("raw", None)
    return jsonify(result)


@app.route("/edit_vehicle/<int:vehicleId>", methods=["GET", "POST"])
@loginRequired
def editVehicle(vehicleId):
    vehicleItem = Vehicle.query.get_or_404(vehicleId)
    if not canModifyVehicleData() or not canAccessVehicle(vehicleItem):
        return accessDeniedRedirect()

    if request.method == "POST":
        try:
            intervals = parseServiceIntervalsFromForm(request.form)
            registration = joinRegistration(
                request.form.get("regDay"), request.form.get("regMonth"), request.form.get("regYear"))
        except ValueError as error:
            flash(str(error), "danger")
            return render_template(
                "edit_vehicle.html", vehicle=vehicleItem, users=allUsers(),
                standardWorkOptions=STANDARD_WORK_OPTIONS,
                intervalValues=serviceIntervalFormValues(form=request.form),
            ), 400
        vehicleItem.brand = request.form.get("brand", "").strip()
        vehicleItem.model = request.form.get("model", "").strip()
        vehicleItem.vin = request.form.get("vin", "").strip()
        vehicleItem.vinData = json.dumps(parseStoredDetails(request.form.get("vinData")))
        vehicleItem.firstRegistration = registration
        vehicleItem.engineOil = request.form.get("engineOil", "").strip()
        vehicleItem.gearboxOil = request.form.get("gearboxOil", "").strip()
        vehicleItem.diffOil = request.form.get("diffOil", "").strip()
        vehicleItem.coolant = request.form.get("coolant", "").strip()
        vehicleItem.fuel = request.form.get("fuel", "").strip()
        vehicleItem.engineCode = request.form.get("engineCode", "").strip()
        vehicleItem.licensePlate = request.form.get("licensePlate", "").strip()
        vehicleItem.assignedUsers = selectedUsersFromForm()
        applyServiceIntervals(vehicleItem, intervals)
        db.session.commit()
        flash("Fahrzeugdaten wurden gespeichert.", "success")
        return redirect(url_for("vehicle", vehicleId=vehicleItem.id))

    return render_template(
        "edit_vehicle.html",
        vehicle=vehicleItem,
        users=allUsers(),
        standardWorkOptions=STANDARD_WORK_OPTIONS,
        intervalValues=serviceIntervalFormValues(vehicleItem),
    )


@app.route("/delete_vehicle/<int:vehicleId>", methods=["POST"])
@loginRequired
def deleteVehicle(vehicleId):
    vehicleItem = Vehicle.query.get_or_404(vehicleId)
    if not canModifyVehicleData() or not canAccessVehicle(vehicleItem):
        return accessDeniedRedirect()

    if any(orderItem.isClosed for orderItem in vehicleItem.orders):
        flash(
            "Das Fahrzeug enthält abgeschlossene Aufträge und kann deshalb "
            "nicht gelöscht werden.",
            "danger",
        )
        return redirect(url_for("editVehicle", vehicleId=vehicleItem.id))

    if any(orderItem.isClosed for orderItem in vehicleItem.attachedToOrders):
        flash(
            "Das Fahrzeug ist an abgeschlossene Auftraege angehaengt und "
            "kann deshalb nicht geloescht werden.",
            "danger",
        )
        return redirect(url_for("editVehicle", vehicleId=vehicleItem.id))

    db.session.delete(vehicleItem)
    db.session.commit()
    flash("Fahrzeug wurde gelöscht.", "success")
    return redirect(url_for("index"))


@app.route("/vehicle/<int:vehicleId>/add_order", methods=["GET", "POST"])
@loginRequired
def addOrder(vehicleId):
    vehicleItem = Vehicle.query.get_or_404(vehicleId)
    if not canModifyVehicleData() or not canAccessVehicle(vehicleItem):
        return accessDeniedRedirect()

    if request.method == "POST":
        return createOrder(vehicleItem)

    return render_template("add_order.html", vehicle=vehicleItem)


def createOrder(vehicleItem):
    newOrder = Order(
        title=request.form.get("title", "").strip(),
        description=request.form.get("description", "").strip(),
        date=parseFormDate(request.form.get("date")),
        vehicle=vehicleItem,
    )
    db.session.add(newOrder)
    db.session.commit()
    flash("Auftrag wurde angelegt.", "success")
    return redirect(url_for("order", orderId=newOrder.id))


@app.route("/orders/add", methods=["POST"])
@loginRequired
def addOrderFromList():
    """New order from the order list or dashboard: the vehicle comes from the form."""
    vehicleItem = db.session.get(Vehicle, request.form.get("vehicleId", type=int) or 0)
    if not vehicleItem or not canModifyVehicleData() or not canAccessVehicle(vehicleItem):
        return accessDeniedRedirect()
    return createOrder(vehicleItem)


@app.route("/order/<int:orderId>", methods=["GET", "POST"])
@loginRequired
def order(orderId):
    orderItem = Order.query.get_or_404(orderId)
    if not canAccessOrder(orderItem):
        return accessDeniedRedirect()

    if request.method == "POST":
        if not canModifyVehicleData():
            return accessDeniedRedirect()
        if orderItem.isClosed:
            return closedOrderRedirect(orderItem)

        if "cost_submit" in request.form:
            newCost = Cost(
                description=request.form.get("description", "").strip(),
                person=request.form.get("person", "").strip(),
                date=parseFormDate(request.form.get("date")),
                order=orderItem,
            )
            applyCostForm(newCost, request.form)
            db.session.add(newCost)
            message = "Position wurde hinzugefügt."
        elif "time_submit" in request.form:
            db.session.add(
                WorkTime(
                    description=request.form.get("description", "").strip(),
                    hours=parseFormAmount(request.form.get("hours")),
                    person=request.form.get("person", "").strip(),
                    date=parseFormDate(request.form.get("date")),
                    isBillable="isBillable" in request.form,
                    order=orderItem,
                )
            )
            message = "Arbeitszeit wurde hinzugefügt."
        elif "income_submit" in request.form:
            db.session.add(
                Income(
                    description=request.form.get("description", "").strip(),
                    amount=parseFormAmount(request.form.get("amount")),
                    person=request.form.get("person", "").strip(),
                    date=parseFormDate(request.form.get("date")),
                    order=orderItem,
                )
            )
            message = "Einnahme wurde hinzugefügt."
        elif "attach_vehicle_submit" in request.form:
            attachedVehicleId = parseFormInteger(
                request.form.get("attached_vehicle_id")
            )
            attachedVehicle = (
                Vehicle.query.get(attachedVehicleId)
                if attachedVehicleId
                else None
            )
            if not attachedVehicle:
                flash("Fahrzeug zum Anhaengen wurde nicht gefunden.", "danger")
                return redirect(url_for("order", orderId=orderItem.id))
            if not canAccessVehicle(attachedVehicle):
                return accessDeniedRedirect()
            if attachedVehicle.id == orderItem.vehicle_id:
                flash(
                    "Das Hauptfahrzeug ist bereits mit diesem Auftrag verbunden.",
                    "warning",
                )
                return redirect(url_for("order", orderId=orderItem.id))
            if attachedVehicle in orderItem.attachedVehicles:
                flash("Dieses Fahrzeug ist bereits angehaengt.", "info")
                return redirect(url_for("order", orderId=orderItem.id))

            orderItem.attachedVehicles.append(attachedVehicle)
            message = "Fahrzeug wurde an den Auftrag angehaengt."
        else:
            flash("Unbekannte Aktion.", "danger")
            return redirect(url_for("order", orderId=orderItem.id))

        db.session.commit()
        flash(message, "success")
        anchor = next((
            value for key, value in (
                ("cost_submit", "order-costs"),
                ("time_submit", "order-times"),
                ("income_submit", "order-incomes"),
            ) if key in request.form
        ), None)
        return redirect(url_for("order", orderId=orderItem.id, _anchor=anchor))

    orderItem.lastOpenedAt = datetime.now()
    db.session.commit()

    totalCost, totalIncome, totalHours, result = orderTotalsForCurrentUser(
        orderItem
    )
    directCost = sum(item.purchaseTotal for item in orderItem.costs)
    directIncome = sum((item.amount or 0) for item in orderItem.incomes)
    directHours = sum((item.hours or 0) for item in orderItem.times)
    directBillableHours = sum(
        (item.hours or 0) for item in orderItem.times if item.isBillable
    )
    personUserOptions = staffUsers()
    workTimeUserOptions = staffUsers()
    attachedVehicleSummaries = [
        totalsSummary(attachedVehicle, ownVehicleTotals(attachedVehicle))
        for attachedVehicle in sorted(
            visibleAttachedVehicles(orderItem),
            key=lambda item: (item.brand or "", item.model or "", item.id),
        )
    ]
    attachedVehicleIds = {
        attachedVehicle.id for attachedVehicle in orderItem.attachedVehicles
    }
    attachableVehicles = [
        vehicleItem
        for vehicleItem in visibleVehicles()
        if vehicleItem.id != orderItem.vehicle_id
        and vehicleItem.id not in attachedVehicleIds
    ]
    return render_template(
        "order.html",
        order=orderItem,
        spareParts=sortedSpareParts() if currentUser().canModifyVehicles else [],
        orderClocks=liveClocks([orderItem.id]) if currentUser().canModifyVehicles else [],
        costs=sorted(
            orderItem.costs,
            key=lambda item: item.date or datetime.min,
            reverse=True,
        ),
        times=sorted(
            orderItem.times,
            key=lambda item: item.date or datetime.min,
            reverse=True,
        ),
        incomes=sorted(
            orderItem.incomes,
            key=lambda item: item.date or datetime.min,
            reverse=True,
        ),
        totalCost=totalCost,
        totalIncome=totalIncome,
        totalHours=totalHours,
        billableHours=billableHoursForCurrentUser(orderItem),
        result=result,
        directCost=directCost,
        directIncome=directIncome,
        directHours=directHours,
        directBillableHours=directBillableHours,
        attachedVehicleSummaries=attachedVehicleSummaries,
        servicePlanIntervalItems=[
            item for item in orderItem.servicePlanItems if item.kind == "interval"
        ],
        servicePlanTaskGroups=groupServicePlanTasks(orderItem.servicePlanItems),
        attachableVehicles=attachableVehicles,
        standardPositions=StandardPosition.query.order_by(
            db.func.lower(StandardPosition.description)
        ).all(),
        personUserOptions=personUserOptions,
        personUserOptionValues=userOptionValues(personUserOptions),
        workTimeUserOptions=workTimeUserOptions,
        workTimeUserOptionValues=userOptionValues(workTimeUserOptions),
    )


@app.route("/order/<int:orderId>/edit", methods=["GET", "POST"])
@loginRequired
def editOrder(orderId):
    orderItem = Order.query.get_or_404(orderId)
    if not canModifyVehicleData() or not canAccessOrder(orderItem):
        return accessDeniedRedirect()
    if orderItem.isClosed:
        return closedOrderRedirect(orderItem)

    if request.method == "POST":
        orderItem.description = request.form.get("description", "").strip()
        # the overview dialog posts only the description
        if "title" in request.form:
            orderItem.title = request.form["title"].strip()
            orderItem.date = parseFormDate(request.form.get("date"))
        db.session.commit()
        flash("Auftrag wurde gespeichert.", "success")
        return redirect(url_for("order", orderId=orderItem.id))

    return render_template("edit_order.html", order=orderItem)


@app.route("/order/<int:orderId>/close", methods=["POST"])
@loginRequired
def closeOrder(orderId):
    orderItem = Order.query.get_or_404(orderId)
    if not canModifyVehicleData() or not canAccessOrder(orderItem):
        return accessDeniedRedirect()

    if orderItem.isClosed:
        flash("Der Auftrag ist bereits abgeschlossen.", "info")
    else:
        for clock in list(orderItem.clocks):
            stopClock(clock)
        orderItem.isClosed = True
        orderItem.closedAt = datetime.now()
        db.session.commit()
        flash(
            "Auftrag abgeschlossen. Er ist ab jetzt schreibgeschützt.",
            "success",
        )
        if orderItem.servicePlanItems:
            return redirect(url_for(
                "addServiceHistory",
                vehicleId=orderItem.vehicle_id,
                fromOrder=orderItem.id,
            ))

    return redirect(url_for("order", orderId=orderItem.id))


@app.route("/order/<int:orderId>/detach_vehicle/<int:vehicleId>", methods=["POST"])
@loginRequired
def detachVehicleFromOrder(orderId, vehicleId):
    orderItem = Order.query.get_or_404(orderId)
    if not canModifyVehicleData() or not canAccessOrder(orderItem):
        return accessDeniedRedirect()
    if orderItem.isClosed:
        return closedOrderRedirect(orderItem)

    attachedVehicle = Vehicle.query.get_or_404(vehicleId)
    if not canAccessVehicle(attachedVehicle):
        return accessDeniedRedirect()
    if attachedVehicle in orderItem.attachedVehicles:
        orderItem.attachedVehicles.remove(attachedVehicle)
        db.session.commit()
        flash("Fahrzeug wurde vom Auftrag geloest.", "success")
    else:
        flash("Dieses Fahrzeug ist nicht an den Auftrag angehaengt.", "info")

    return redirect(url_for("order", orderId=orderItem.id))


@app.route("/edit_cost/<int:costId>", methods=["GET", "POST"])
@loginRequired
def editCost(costId):
    cost = Cost.query.get_or_404(costId)
    if not canModifyVehicleData() or not canAccessOrder(cost.order):
        return accessDeniedRedirect()
    if cost.order.isClosed:
        return closedOrderRedirect(cost.order)

    if request.method == "POST":
        cost.description = request.form.get("description", "").strip()
        oldQuantity = cost.quantity or 0
        applyCostForm(cost, request.form)
        if cost.sparePartId and abs(cost.quantity) < float("inf"):
            delta = oldQuantity - cost.quantity
            if not changeStock(cost.sparePartId, delta, allowNegative=delta >= 0):
                db.session.rollback()
                flash("So viele sind nicht auf Lager.", "danger")
                return redirect(url_for("editCost", costId=costId))
        cost.person = request.form.get("person", "").strip()
        cost.date = parseFormDate(request.form.get("date"))
        db.session.commit()
        flash("Position wurde gespeichert.", "success")
        return redirect(url_for("order", orderId=cost.order.id, _anchor="order-costs"))

    userOptions = staffUsers()
    return render_template(
        "edit_cost.html",
        cost=cost,
        userOptions=userOptions,
        userOptionValues=userOptionValues(userOptions),
    )


@app.route("/edit_time/<int:timeId>", methods=["GET", "POST"])
@loginRequired
def editTime(timeId):
    workTime = WorkTime.query.get_or_404(timeId)
    if not canModifyVehicleData() or not canAccessOrder(workTime.order):
        return accessDeniedRedirect()
    if workTime.order.isClosed:
        return closedOrderRedirect(workTime.order)

    if request.method == "POST":
        workTime.description = request.form.get("description", "").strip()
        workTime.hours = parseFormAmount(request.form.get("hours"))
        workTime.person = request.form.get("person", "").strip()
        workTime.date = parseFormDate(request.form.get("date"))
        workTime.isBillable = "isBillable" in request.form
        db.session.commit()
        flash("Arbeitszeit wurde gespeichert.", "success")
        return redirect(url_for("order", orderId=workTime.order.id, _anchor="order-times"))

    userOptions = staffUsers()
    return render_template(
        "edit_time.html",
        workTime=workTime,
        userOptions=userOptions,
        userOptionValues=userOptionValues(userOptions),
    )


@app.route("/edit_income/<int:incomeId>", methods=["GET", "POST"])
@loginRequired
def editIncome(incomeId):
    income = Income.query.get_or_404(incomeId)
    if not canModifyVehicleData() or not canAccessOrder(income.order):
        return accessDeniedRedirect()
    if income.order.isClosed:
        return closedOrderRedirect(income.order)
    if income.paidInvoice:
        flash("Diese Einnahme gehört zu einer Rechnung. Zum Ändern dort den Haken „bezahlt“ entfernen.", "warning")
        return redirect(url_for("order", orderId=income.order_id, _anchor="order-invoices"))

    if request.method == "POST":
        income.description = request.form.get("description", "").strip()
        income.amount = parseFormAmount(request.form.get("amount"))
        income.person = request.form.get("person", "").strip()
        income.date = parseFormDate(request.form.get("date"))
        db.session.commit()
        flash("Einnahme wurde gespeichert.", "success")
        return redirect(url_for("order", orderId=income.order.id, _anchor="order-incomes"))

    userOptions = staffUsers()
    return render_template(
        "edit_income.html",
        income=income,
        userOptions=userOptions,
        userOptionValues=userOptionValues(userOptions),
    )


@app.route("/delete_cost/<int:costId>", methods=["POST"])
@loginRequired
def deleteCost(costId):
    cost = Cost.query.get_or_404(costId)
    orderItem = cost.order
    if not canModifyVehicleData() or not canAccessOrder(orderItem):
        return accessDeniedRedirect()
    if orderItem.isClosed:
        return closedOrderRedirect(orderItem)

    if cost.sparePartId:
        changeStock(cost.sparePartId, cost.quantity or 0)
    db.session.delete(cost)
    db.session.commit()
    flash("Position wurde gelöscht.", "success")
    return redirect(url_for("order", orderId=orderItem.id))


def applyStandardPositionForm(position, form):
    """Store description and gross prices of a standard position."""
    position.description = form.get("description", "").strip()
    position.amount = parseFormAmount(form.get("amount"))
    position.saleAmount = parseFormAmount(form.get("saleAmount"))
    position.discount = parseFormAmount(form.get("discount"))
    position.manualFields = parseManualFields(form.get("manualFields"))


@app.route("/standard_positions", methods=["GET", "POST"])
@loginRequired
def standardPositions():
    if not canModifyVehicleData():
        return accessDeniedRedirect()

    if request.method == "POST":
        newPosition = StandardPosition()
        applyStandardPositionForm(newPosition, request.form)
        db.session.add(newPosition)
        db.session.commit()
        flash("Standardposition wurde angelegt.", "success")
        return redirect(url_for("standardPositions"))

    return render_template(
        "standard_positions.html",
        positions=StandardPosition.query.order_by(
            db.func.lower(StandardPosition.description)
        ).all(),
    )


@app.route("/standard_positions/<int:positionId>/edit", methods=["GET", "POST"])
@loginRequired
def editStandardPosition(positionId):
    position = StandardPosition.query.get_or_404(positionId)
    if not canModifyVehicleData():
        return accessDeniedRedirect()

    if request.method == "POST":
        applyStandardPositionForm(position, request.form)
        db.session.commit()
        flash("Standardposition wurde gespeichert.", "success")
        return redirect(url_for("standardPositions"))

    return render_template("edit_standard_position.html", position=position)


@app.route("/standard_positions/<int:positionId>/delete", methods=["POST"])
@loginRequired
def deleteStandardPosition(positionId):
    position = StandardPosition.query.get_or_404(positionId)
    if not canModifyVehicleData():
        return accessDeniedRedirect()

    db.session.delete(position)
    db.session.commit()
    flash("Standardposition wurde gelöscht.", "success")
    return redirect(url_for("standardPositions"))


@app.route("/delete_time/<int:timeId>", methods=["POST"])
@loginRequired
def deleteTime(timeId):
    workTime = WorkTime.query.get_or_404(timeId)
    orderItem = workTime.order
    if not canModifyVehicleData() or not canAccessOrder(orderItem):
        return accessDeniedRedirect()
    if orderItem.isClosed:
        return closedOrderRedirect(orderItem)

    db.session.delete(workTime)
    db.session.commit()
    flash("Arbeitszeit wurde gelöscht.", "success")
    return redirect(url_for("order", orderId=orderItem.id))


@app.route("/delete_income/<int:incomeId>", methods=["POST"])
@loginRequired
def deleteIncome(incomeId):
    income = Income.query.get_or_404(incomeId)
    orderItem = income.order
    if not canModifyVehicleData() or not canAccessOrder(orderItem):
        return accessDeniedRedirect()
    if orderItem.isClosed:
        return closedOrderRedirect(orderItem)
    if income.paidInvoice:
        flash("Diese Einnahme gehört zu einer Rechnung. Zum Ändern dort den Haken „bezahlt“ entfernen.", "warning")
        return redirect(url_for("order", orderId=income.order_id, _anchor="order-invoices"))

    db.session.delete(income)
    db.session.commit()
    flash("Einnahme wurde gelöscht.", "success")
    return redirect(url_for("order", orderId=orderItem.id))


@app.route("/order/<int:orderId>/print")
@loginRequired
def printOrder(orderId):
    orderItem = Order.query.get_or_404(orderId)
    if not canModifyVehicleData() or not canAccessOrder(orderItem):
        return accessDeniedRedirect()
    hourlyRates = {}
    for user in staffUsers():
        for name in (user.displayName, user.email):
            hourlyRates[name] = user.hourlyRate or 0
    buffer = buildOrderPdf(orderItem, orderTotals(orderItem), hourlyRates)
    return send_file(
        buffer,
        as_attachment=True,
        download_name=f"auftrag_{orderItem.id}.pdf",
        mimetype="application/pdf",
    )


def parseInvoiceDiscounts(form):
    """Read discount rows as (description, isPercent, value, scope); skip empty values."""
    rows = zip(
        form.getlist("discountDescription"),
        form.getlist("discountType"),
        form.getlist("discountScope"),
        form.getlist("discountValue"),
    )
    discounts = []
    for description, discountType, scope, value in rows:
        amount = parseFormAmount(value)
        if amount > 0:
            discounts.append(
                (
                    description.strip() or "Rabatt",
                    discountType == "percent",
                    amount,
                    scope if scope in ("parts", "work") else "all",
                )
            )
    return discounts


def parseInvoiceWorkers(form):
    """Read worker rows as (displayName, hours, hoursTotal); skip empty rows."""
    rows = zip(
        form.getlist("workerName"),
        form.getlist("workerHours"),
        form.getlist("workerTotal"),
    )
    workers = []
    for name, hours, total in rows:
        hoursValue = max(parseFormAmount(hours), 0)
        totalValue = max(parseFormAmount(total), 0)
        if hoursValue > 0 or totalValue > 0:
            workers.append((name.strip(), hoursValue, totalValue))
    return workers


def hourlyRateForPerson(person):
    """Return the default hourly rate of the staff user with this display name."""
    for user in staffUsers():
        if person in (user.displayName, user.email):
            return user.hourlyRate or 0
    return 0


def groupHoursByPerson(times):
    """Return [(person, billableHours)] in order of first appearance."""
    hoursByPerson = {}
    for item in times:
        person = (item.person or "").strip()
        billableHours = (item.hours or 0) if item.isBillable else 0
        hoursByPerson[person] = hoursByPerson.get(person, 0) + billableHours
    return list(hoursByPerson.items())


@app.route("/order/<int:orderId>/invoice", methods=["GET", "POST"])
@loginRequired
def invoiceOrder(orderId):
    orderItem = Order.query.get_or_404(orderId)
    if not canModifyVehicleData() or not canAccessOrder(orderItem):
        return accessDeniedRedirect()

    def openItems(items):
        return sorted(
            (item for item in items if not item.isPaid),
            key=lambda item: item.date or datetime.min,
        )

    costs = openItems(orderItem.costs)
    times = openItems(orderItem.times)
    incomes = openItems(orderItem.incomes)
    paidCount = sum(item.isPaid for item in [*orderItem.costs, *orderItem.times])
    loggedHours = sum((item.hours or 0) for item in times)

    if request.method == "POST":
        selectedIds = set(request.form.getlist("cost_id"))
        selectedIncomeIds = set(request.form.getlist("income_id"))
        try:
            workers = parseInvoiceWorkers(request.form)
            deductions = [
                item for item in incomes
                if str(item.id) in selectedIncomeIds and (item.amount or 0) > 0
            ]
            discounts = [
                (item.description or "Einnahme", False, item.amount, "all")
                for item in deductions
            ] + parseInvoiceDiscounts(request.form)
        except ValueError:
            flash("Bitte gültige Zahlen für Stunden, Kosten und Rabatte angeben.", "danger")
            return redirect(url_for("invoiceOrder", orderId=orderItem.id))
        selectedCosts = [item for item in costs if str(item.id) in selectedIds]
        positionDiscounts = [
            (f"Rabatt {item.description}".strip(), False, item.discountTotal, "all")
            for item in selectedCosts
            if item.discountTotal > 0
        ]
        selectedTimeIds = set(request.form.getlist("time_id"))
        selectedTimes = [item for item in times if str(item.id) in selectedTimeIds]
        if not selectedCosts and not workers:
            flash("Die Rechnung enthält keine Positionen oder Arbeitszeit.", "danger")
            return redirect(url_for("invoiceOrder", orderId=orderItem.id))
        buffer, total = buildInvoicePdf(
            orderItem,
            selectedCosts,
            workers,
            positionDiscounts + discounts,
        )
        db.session.add(Invoice(
            order=orderItem,
            amount=total,
            pdf=buffer.getvalue(),
            costs=selectedCosts,
            times=selectedTimes,
            deductions=deductions,
        ))
        db.session.commit()
        flash("Rechnung wurde gespeichert.", "success")
        return redirect(url_for("order", orderId=orderItem.id, _anchor="order-invoices"))

    return render_template(
        "invoice.html",
        order=orderItem,
        costs=costs,
        incomes=incomes,
        times=times,
        loggedHours=loggedHours,
        paidCount=paidCount,
        workerGroups=[
            (person, hours, hourlyRateForPerson(person))
            for person, hours in groupHoursByPerson(times) or [("", 0)]
        ],
    )


def saveSparePart(part, message):
    part.description = request.form.get("description", "").strip()
    try:
        applyCostForm(part, request.form)
        if part.id is None:
            part.stock = parseFormAmount(request.form.get("stock"))
            if not 0 <= part.stock < float("inf"):
                raise ValueError(part.stock)
    except ValueError:
        part.description = ""
    if not part.description:
        db.session.rollback()
        flash("Bitte Beschreibung und gültige Zahlen angeben.", "danger")
    else:
        db.session.add(part)
        db.session.commit()
        flash(message, "success")
    return redirect(url_for("spareParts"))


@app.route("/spare_parts", methods=["GET", "POST"])
@loginRequired
def spareParts():
    if not canModifyVehicleData():
        return accessDeniedRedirect()
    if request.method == "POST":
        return saveSparePart(SparePart(), "Ersatzteil wurde hinzugefügt.")
    return render_template("spare_parts.html", parts=sortedSpareParts())


def sortedSpareParts():
    return SparePart.query.order_by(db.func.lower(SparePart.description)).all()


@app.route("/spare_parts/<int:partId>/edit", methods=["POST"])
@loginRequired
def editSparePart(partId):
    if not canModifyVehicleData():
        return accessDeniedRedirect()
    return saveSparePart(SparePart.query.get_or_404(partId), "Ersatzteil wurde gespeichert.")


def changeStock(partId, delta, allowNegative=True):
    """Add delta in one SQL statement; returns False if nothing was booked."""
    newStock = db.func.round(SparePart.stock + delta, 3)
    query = SparePart.query.filter(SparePart.id == partId)
    if not allowNegative:
        query = query.filter(newStock >= 0)
    return query.update({SparePart.stock: newStock}, synchronize_session="fetch") == 1


@app.route("/spare_parts/<int:partId>/stock", methods=["POST"])
@loginRequired
def bookSparePartStock(partId):
    if not canModifyVehicleData():
        return accessDeniedRedirect()
    part = SparePart.query.get_or_404(partId)
    try:
        amount = parseFormAmount(request.form.get("amount"))
    except ValueError:
        amount = 0
    direction = {"in": 1, "out": -1}.get(request.form.get("direction"))
    if not direction or not 0 < amount < float("inf"):
        flash("Bitte eine Anzahl größer als 0 angeben.", "danger")
    elif not changeStock(part.id, direction * amount, allowNegative=direction > 0):
        flash("So viele sind nicht auf Lager.", "danger")
    else:
        db.session.commit()
        flash("Bestand wurde gebucht.", "success")
    return redirect(url_for("spareParts"))


@app.route("/spare_parts/<int:partId>/delete", methods=["POST"])
@loginRequired
def deleteSparePart(partId):
    if not canModifyVehicleData():
        return accessDeniedRedirect()
    part = SparePart.query.get_or_404(partId)
    Cost.query.filter_by(sparePartId=part.id).update({Cost.sparePartId: None})
    db.session.delete(part)
    db.session.commit()
    flash("Ersatzteil wurde gelöscht.", "success")
    return redirect(url_for("spareParts"))


@app.route("/order/<int:orderId>/add_spare_parts", methods=["POST"])
@loginRequired
def addSpareParts(orderId):
    """Copy the chosen parts into the order; later changes to a part leave the order alone."""
    orderItem = Order.query.get_or_404(orderId)
    if not canModifyVehicleData() or not canAccessOrder(orderItem):
        return accessDeniedRedirect()
    if orderItem.isClosed:
        return closedOrderRedirect(orderItem)

    added = 0
    for partId in request.form.getlist("partId", type=int):
        part = db.session.get(SparePart, partId)
        try:
            quantity = parseFormQuantity(request.form.get(f"quantity_{partId}"))
        except ValueError:
            quantity = 0
        if not part or not 0 < quantity < float("inf"):
            db.session.rollback()
            flash("Ungültige Auswahl oder Menge, es wurde nichts hinzugefügt.", "danger")
            return redirect(url_for("order", orderId=orderItem.id, _anchor="order-costs"))
        manual = json.loads(part.manualFields or "{}")
        if quantity != part.quantity:
            manual.pop("price", None)  # a typed total only fits the stored quantity
        # "Außer Haus": not taken from our shelf, so no stock link either.
        outside = f"outside_{partId}" in request.form
        db.session.add(Cost(
            order=orderItem, description=part.description, quantity=quantity,
            amount=part.amount, saleAmount=part.saleAmount, discount=part.discount,
            markup=part.markup, manualFields=json.dumps(manual) if manual else None,
            person=request.form.get("person", "").strip(), date=datetime.now(),
            sparePartId=None if outside else part.id,
        ))
        if not outside and not changeStock(part.id, -quantity, allowNegative=False):
            message = f"{part.description}: nicht genug auf Lager, es wurde nichts hinzugefügt."
            db.session.rollback()
            flash(message, "danger")
            return redirect(url_for("order", orderId=orderId, _anchor="order-costs"))
        added += 1
    db.session.commit()
    flash(f"{added} Position(en) hinzugefügt." if added else "Kein Ersatzteil ausgewählt.",
          "success" if added else "warning")
    return redirect(url_for("order", orderId=orderItem.id, _anchor="order-costs"))


@app.route("/invoices")
@loginRequired
def invoices():
    if not canModifyVehicleData():
        return accessDeniedRedirect()
    tabs = {"open": [], "archive": [], "paid": []}
    for invoice in Invoice.query.order_by(Invoice.id.desc()):
        tab = "paid" if invoice.isPaid else "archive" if invoice.order.isClosed else "open"
        tabs[tab].append(invoice)
    status = request.args.get("status")
    status = status if status in tabs else "open"
    return render_template("invoices.html", tabs=tabs, status=status)


@app.route("/invoice/<int:invoiceId>/pdf")
@loginRequired
def invoicePdf(invoiceId):
    invoice = Invoice.query.get_or_404(invoiceId)
    if not canModifyVehicleData() or not canAccessOrder(invoice.order):
        return accessDeniedRedirect()
    return send_file(
        io.BytesIO(invoice.pdf),
        download_name=f"rechnung_{invoice.id}.pdf",
        mimetype="application/pdf",
    )


@app.route("/invoice/<int:invoiceId>/paid", methods=["POST"])
@loginRequired
def setInvoicePaid(invoiceId):
    """Book or take back the payment. Allowed on closed orders: money often comes later."""
    invoice = Invoice.query.get_or_404(invoiceId)
    orderItem = invoice.order
    if not canModifyVehicleData() or not canAccessOrder(orderItem):
        return accessDeniedRedirect()

    wantsPaid = "isPaid" in request.form
    if wantsPaid and not invoice.isPaid:
        if any(item.isPaid for item in [*invoice.costs, *invoice.times, *invoice.deductions]):
            flash(
                "Positionen dieser Rechnung sind schon über eine andere Rechnung bezahlt.",
                "danger",
            )
        else:
            invoice.paidAt = parseFormDate(request.form.get("paidAt"))
            invoice.income = Income(
                description=f"Rechnung Nr. {invoice.id}",
                amount=invoice.amount,
                person="",
                date=invoice.paidAt,
                order=orderItem,
            )
            db.session.commit()
            flash("Rechnung als bezahlt markiert, Einnahme wurde gebucht.", "success")
    elif not wantsPaid and invoice.isPaid and orderItem.isClosed:
        flash("Auftrag ist geschlossen, die Rechnung kann nicht mehr geöffnet werden.", "danger")
    elif not wantsPaid and invoice.isPaid:
        income, invoice.income, invoice.paidAt = invoice.income, None, None
        if income:
            db.session.delete(income)
        db.session.commit()
        flash("Zahlung zurückgenommen, die Einnahme wurde entfernt.", "info")

    return invoiceRedirect(orderItem)


@app.route("/invoice/<int:invoiceId>/cancel", methods=["POST"])
@loginRequired
def cancelInvoice(invoiceId):
    """Delete the invoice and its booked income; its items become billable again."""
    invoice = Invoice.query.get_or_404(invoiceId)
    orderItem = invoice.order
    if not canModifyVehicleData() or not canAccessOrder(orderItem):
        return accessDeniedRedirect()

    if orderItem.isClosed:
        flash("Auftrag ist geschlossen, die Rechnung kann nicht mehr storniert werden.", "danger")
        return invoiceRedirect(orderItem)

    if invoice.income:
        db.session.delete(invoice.income)
    db.session.delete(invoice)
    db.session.commit()
    flash("Rechnung storniert.", "info")
    return invoiceRedirect(orderItem)


def invoiceRedirect(orderItem):
    back = request.args.get("back", "")
    if back == "order":
        return redirect(url_for("order", orderId=orderItem.id, _anchor="order-invoices"))
    if back.isdecimal():
        return redirect(url_for("userDetail", userId=int(back), _anchor="user-invoices"))
    return redirect(url_for("invoices", status=back if back in ("paid", "archive") else None))


def loadServicePlanContext(vehicleItem):
    """Return (intervals, currentMileage) used by the plan form and the plan PDF."""
    historyEntries = (
        ServiceHistoryEntry.query.filter_by(vehicle_id=vehicleItem.id)
        .order_by(ServiceHistoryEntry.date.desc(), ServiceHistoryEntry.id.desc())
        .all()
    )
    intervals = buildServiceIntervalOverview(
        vehicleItem, historyEntries, includeInspection=True
    )
    currentMileage = max(
        [entry.mileage for entry in historyEntries]
        + [entry.mileage for entry in vehicleItem.fuelEntries if entry.mileage is not None],
        default=None,
    )
    for item in intervals:
        item["isDue"] = isServiceIntervalDue(item, currentMileage, date.today())
    return intervals, currentMileage


def buildServicePlanItems(form, intervals):
    """Create plan items from the selection form, in display order."""
    selectedWorks = set(form.getlist("interval"))
    selectedTasks = set(form.getlist("task"))
    items = [
        ServicePlanItem(kind="interval", key=item["work"], label=item["label"])
        for item in intervals
        if item["work"] in selectedWorks
    ]
    items.extend(
        ServicePlanItem(kind="task", key=key, label=text)
        for key, (_, _, text) in servicePlanCatalogue().items()
        if key in selectedTasks
    )
    extraTasks = [
        line.strip()[:200]
        for line in form.get("extraTasks", "").splitlines()
        if line.strip()
    ][:30]
    items.extend(
        ServicePlanItem(kind="task", key=f"{EXTRA_GROUP_KEY}:{index}", label=text)
        for index, text in enumerate(extraTasks)
    )
    return items


def replaceServicePlanItems(orderItem, newItems):
    """Swap the plan items, keeping the done state of lines that stay."""
    doneKeys = {item.key for item in orderItem.servicePlanItems if item.isDone}
    for position, item in enumerate(newItems):
        item.position = position
        item.isDone = item.key in doneKeys
    orderItem.servicePlanItems = newItems


def groupServicePlanTasks(items):
    """Return [(groupTitle, [item])] for the task items in plan order."""
    catalogue = servicePlanCatalogue()
    groups = {}
    for item in items:
        if item.kind != "task":
            continue
        title = catalogue[item.key][1] if item.key in catalogue else EXTRA_GROUP_TITLE
        groups.setdefault(title, []).append(item)
    return list(groups.items())


def serviceHistoryPrefillFromPlan(orderItem):
    """Derive history form defaults from the done lines of an order's service plan."""
    catalogue = servicePlanCatalogue()
    doneItems = [item for item in orderItem.servicePlanItems if item.isDone]
    works = [item.key for item in doneItems if item.kind == "interval"]
    categories = ["service"]
    for item in doneItems:
        groupKey = catalogue[item.key][0] if item.key in catalogue else None
        works.extend(GROUP_WORKS.get(groupKey, []))
        if groupKey in GROUP_CATEGORIES:
            categories.append(GROUP_CATEGORIES[groupKey])
    if "inspection" in works:
        categories.append("inspection")
    lines = [f"Auftrag: {orderItem.title}"] + [f"- {item.label}" for item in doneItems]
    return {
        "categories": list(dict.fromkeys(categories)),
        "works": list(dict.fromkeys(works)),
        "description": "\n".join(lines),
        "orderIds": [str(orderItem.id)],
    }


def servicePlanOrderOr404(orderId, allowClosed=False):
    """Load an order the user may edit the plan of; return (order, redirectResponse)."""
    orderItem = Order.query.get_or_404(orderId)
    if not canModifyVehicleData() or not canAccessOrder(orderItem):
        return orderItem, accessDeniedRedirect()
    if orderItem.isClosed and not allowClosed:
        return orderItem, closedOrderRedirect(orderItem)
    return orderItem, None


@app.route("/order/<int:orderId>/serviceplan", methods=["GET", "POST"])
@loginRequired
def servicePlan(orderId):
    orderItem, denied = servicePlanOrderOr404(orderId)
    if denied:
        return denied
    intervals, currentMileage = loadServicePlanContext(orderItem.vehicle)

    if request.method == "POST":
        newItems = buildServicePlanItems(request.form, intervals)
        if not newItems:
            flash("Bitte mindestens eine Arbeit für den Serviceplan auswählen.", "danger")
            return redirect(url_for("servicePlan", orderId=orderItem.id))
        replaceServicePlanItems(orderItem, newItems)
        db.session.commit()
        flash("Serviceplan wurde gespeichert.", "success")
        return redirect(url_for("order", orderId=orderItem.id, _anchor="service-plan"))

    savedItems = orderItem.servicePlanItems
    return render_template(
        "service_plan.html",
        order=orderItem,
        vehicle=orderItem.vehicle,
        intervals=intervals,
        checkGroups=SERVICE_PLAN_CHECK_GROUPS,
        taskKey=servicePlanTaskKey,
        currentMileage=currentMileage,
        selectedKeys={item.key for item in savedItems} if savedItems else None,
        extraText="\n".join(
            item.label for item in savedItems if item.key.startswith(f"{EXTRA_GROUP_KEY}:")
        ),
    )


@app.route("/order/<int:orderId>/serviceplan/check", methods=["POST"])
@loginRequired
def checkServicePlan(orderId):
    orderItem, denied = servicePlanOrderOr404(orderId)
    if denied:
        return denied
    doneIds = set(request.form.getlist("done"))
    for item in orderItem.servicePlanItems:
        item.isDone = str(item.id) in doneIds
    db.session.commit()
    return redirect(url_for("order", orderId=orderItem.id, _anchor="service-plan"))


@app.route("/order/<int:orderId>/serviceplan/delete", methods=["POST"])
@loginRequired
def deleteServicePlan(orderId):
    orderItem, denied = servicePlanOrderOr404(orderId)
    if denied:
        return denied
    orderItem.servicePlanItems = []
    db.session.commit()
    flash("Serviceplan wurde gelöscht.", "success")
    return redirect(url_for("order", orderId=orderItem.id))


@app.route("/order/<int:orderId>/serviceplan/pdf")
@loginRequired
def printServicePlan(orderId):
    orderItem, denied = servicePlanOrderOr404(orderId, allowClosed=True)
    if denied:
        return denied
    if not orderItem.servicePlanItems:
        flash("Dieser Auftrag hat noch keinen Serviceplan.", "info")
        return redirect(url_for("order", orderId=orderItem.id))

    intervals, currentMileage = loadServicePlanContext(orderItem.vehicle)
    overview = {item["work"]: item for item in intervals}
    planIntervals = [
        {
            **overview.get(item.key, {
                "label": item.label, "kilometers": None, "months": None,
                "lastEntry": None, "dueMileage": None, "dueDate": None,
            }),
            "isDone": item.isDone,
        }
        for item in orderItem.servicePlanItems
        if item.kind == "interval"
    ]
    taskGroups = [
        (title, [(item.label, item.isDone) for item in items])
        for title, items in groupServicePlanTasks(orderItem.servicePlanItems)
    ]
    buffer = buildServicePlanPdf(
        orderItem.vehicle, planIntervals, taskGroups, currentMileage, orderItem.title,
    )
    return send_file(
        buffer,
        as_attachment=True,
        download_name=f"serviceplan_{orderItem.id}.pdf",
        mimetype="application/pdf",
    )


@app.route("/vehicle/<int:vehicleId>/print")
@loginRequired
def printVehicle(vehicleId):
    vehicleItem = Vehicle.query.get_or_404(vehicleId)
    if not canModifyVehicleData() or not canAccessVehicle(vehicleItem):
        return accessDeniedRedirect()
    buffer = buildVehiclePdf(vehicleItem, vehicleTotals(vehicleItem))
    return send_file(
        buffer,
        as_attachment=True,
        download_name=f"fahrzeug_{vehicleItem.id}.pdf",
        mimetype="application/pdf",
    )


with app.app_context():
    initializeDatabase()


if __name__ == "__main__":
    with app.app_context():
        if isResetDatabaseOnStartup:
            print("Datenbank wird zurückgesetzt...")
            db.drop_all()
        initializeDatabase()

    app.run(host="0.0.0.0", port=5000, debug=True)
