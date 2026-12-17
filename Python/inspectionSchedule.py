"""Austrian §57a KFG inspection schedule ("Pickerl") for passenger cars.

Inspections fall due in fixed months counted from the first registration:
after 3 years, after 5 years, then every year. Only month and year matter;
the inspection is valid until the end of the due month and may be done one
month early without moving the schedule.
"""

import re
from datetime import date

FIRST_INSPECTION_MONTHS = 36
SECOND_INSPECTION_MONTHS = 60
YEARLY_INSPECTION_MONTHS = 12
MAX_SCHEDULE_YEARS = 100

# Accepts "05/2018", "5.2018", "2018-05", "15.05.2018" and "2018-05-15"; any day is ignored.
_MONTH_FIRST = re.compile(r"^(?:\d{1,2}[./-])?(\d{1,2})[./-](\d{4})$")
_YEAR_FIRST = re.compile(r"^(\d{4})[./-](\d{1,2})(?:[./-]\d{1,2})?$")


def parseRegistrationMonth(text):
    """Return (year, month) from a free-text first registration, or None."""
    value = (text or "").strip()
    match = _MONTH_FIRST.match(value)
    if match:
        month, year = int(match.group(1)), int(match.group(2))
    else:
        match = _YEAR_FIRST.match(value)
        if not match:
            return None
        year, month = int(match.group(1)), int(match.group(2))
    if not 1 <= month <= 12 or year < 1900:
        return None
    return year, month


_DAY_MONTH_YEAR = re.compile(r"^(\d{1,2})[./-](\d{1,2})[./-](\d{4})$")
_YEAR_MONTH_DAY = re.compile(r"^(\d{4})-(\d{1,2})-(\d{1,2})$")


def splitRegistration(text):
    """Split a stored first registration into (day, month, year) strings; missing parts are ''."""
    value = (text or "").strip()
    match = _DAY_MONTH_YEAR.match(value)
    if match:
        return match.group(1).zfill(2), match.group(2).zfill(2), match.group(3)
    match = _YEAR_MONTH_DAY.match(value)
    if match:
        return match.group(3).zfill(2), match.group(2).zfill(2), match.group(1)
    parsed = parseRegistrationMonth(value)
    if parsed:
        return "", f"{parsed[1]:02d}", str(parsed[0])
    return ("", "", value) if re.fullmatch(r"\d{4}", value) else ("", "", "")


def joinRegistration(day, month, year):
    """Build the stored text: DD.MM.YYYY, MM/YYYY or YYYY. Raises ValueError for impossible dates."""
    day, month, year = (re.sub(r"\D", "", part or "") for part in (day, month, year))
    if not (day or month or year):
        return ""
    if len(year) != 4 or int(year) < 1900:
        raise ValueError("Erstzulassung: Das Jahr muss vierstellig sein (ab 1900).")
    if not month:
        if day:
            raise ValueError("Erstzulassung: Zum Tag fehlt der Monat.")
        return year
    if not 1 <= int(month) <= 12:
        raise ValueError("Erstzulassung: Der Monat muss zwischen 01 und 12 liegen.")
    if not day:
        return f"{int(month):02d}/{year}"
    try:
        date(int(year), int(month), int(day))
    except ValueError:
        raise ValueError(f"Erstzulassung: Den {int(day):02d}.{int(month):02d}.{year} gibt es nicht.") from None
    return f"{int(day):02d}.{int(month):02d}.{year}"


def monthIndex(year, month):
    return year * 12 + month - 1


def formatMonthIndex(index):
    return f"{index % 12 + 1:02d}/{index // 12}"


def inspectionDueMonthIndexes(registration):
    """Yield the month indexes (year * 12 + month - 1) at which inspections fall due."""
    start = monthIndex(*registration)
    yield start + FIRST_INSPECTION_MONTHS
    offset = SECOND_INSPECTION_MONTHS
    for _ in range(MAX_SCHEDULE_YEARS):
        yield start + offset
        offset += YEARLY_INSPECTION_MONTHS


def nextInspectionDue(registration, lastInspectionDate=None):
    """Return the next due month index, or None without a valid registration."""
    if registration is None:
        return None
    minimum = None
    if lastInspectionDate is not None:
        # An inspection counts for the due month it is done in or one month before.
        minimum = monthIndex(lastInspectionDate.year, lastInspectionDate.month) + 1
    return next(
        (due for due in inspectionDueMonthIndexes(registration)
         if minimum is None or due > minimum),
        None,
    )


def buildInspectionStatus(registrationText, lastInspectionDate, today):
    """Return the due month and whether it is overdue, or None if unknown."""
    due = nextInspectionDue(parseRegistrationMonth(registrationText), lastInspectionDate)
    if due is None:
        return None
    return {
        "dueMonth": formatMonthIndex(due),
        "isOverdue": due < monthIndex(today.year, today.month),
        "isDueSoon": due <= monthIndex(today.year, today.month) + 2,
    }
