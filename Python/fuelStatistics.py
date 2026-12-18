"""Calculate fuel consumption between recorded full tanks without storing it."""

from decimal import Decimal


def _decimal(value):
    """Keep database decimals exact and avoid binary-float conversion artifacts."""
    return value if isinstance(value, Decimal) else Decimal(str(value))


def buildFuelStatistics(entries):
    """Return chronological rows and distance-weighted fuel statistics.

    Entries expose id, date, liters, mileage, price and isFullTank attributes.
    A full tank with an odometer reading starts a measuring interval. All fuel
    after it, including the next full tank with a reading, belongs to that
    interval. The starting fill and unfinished intervals do not contribute to
    consumption. Full tanks without readings are included as intermediate fills.

    A decreasing recorded odometer reading invalidates its entire interval.
    Each full tank with a reading becomes the next baseline, allowing recovery
    after corrected readings. isBaseline marks rows that start a measurement
    without closing a valid interval. Missing prices never count as zero when
    calculating costs per kilometer or the average price per liter.

    Entries flagged isAmountUnknown carry neither liters nor price. Their
    interval cannot yield a consumption value, so it stays out of the averages.
    Instead the liters and price of the unknown fill are estimated from the
    interval distance, the average consumption of all fully known intervals
    and the price per liter of the nearest priced fills. Such rows get an
    "estimate" dictionary.
    """
    zero = Decimal("0")
    hundred = Decimal("100")
    rows = []
    summary = {
        "count": 0,
        "totalLiters": zero,
        "totalPrice": zero,
        "missingPriceCount": 0,
        "averagePricePerLiter": None,
        "distance": 0,
        "intervalLiters": zero,
        "averageConsumption": None,
        "averageCentsPerKm": None,
        "intervalCount": 0,
        "unknownCount": 0,
        "estimatedCount": 0,
    }
    pricedLiters = zero
    intervalTotalPrice = zero
    completedPricesKnown = True
    baseline = None
    previousMileage = None
    pendingLiters = zero
    pendingPrice = zero
    pendingPricesKnown = True
    pendingMileageValid = True
    pendingUnknownRows = []
    estimateTasks = []
    pricedFills = []

    for entry in sorted(entries, key=lambda item: (item.date, item.id)):
        isUnknown = bool(getattr(entry, "isAmountUnknown", False))
        liters = zero if isUnknown else _decimal(entry.liters)
        price = (
            _decimal(entry.price) if not isUnknown and entry.price is not None else None
        )
        summary["count"] += 1
        if isUnknown:
            summary["unknownCount"] += 1
        else:
            summary["totalLiters"] += liters
            if price is None:
                summary["missingPriceCount"] += 1
            else:
                summary["totalPrice"] += price
                pricedLiters += liters
                pricedFills.append((entry.date, price / liters))

        row = {
            "entry": entry, "interval": None, "isBaseline": False,
            "isUnknown": isUnknown, "estimate": None,
        }
        rows.append(row)
        isBoundary = entry.isFullTank and entry.mileage is not None

        if baseline is not None:
            pendingLiters += liters
            if isUnknown:
                pendingUnknownRows.append(row)
            if price is None:
                pendingPricesKnown = False
            else:
                pendingPrice += price
            if entry.mileage is not None:
                if entry.mileage < previousMileage:
                    pendingMileageValid = False
                previousMileage = entry.mileage

            if isBoundary:
                distance = entry.mileage - baseline.mileage
                if distance > 0 and pendingMileageValid and pendingUnknownRows:
                    estimateTasks.append({
                        "distance": distance, "knownLiters": pendingLiters,
                        "rows": pendingUnknownRows,
                    })
                elif distance > 0 and pendingMileageValid:
                    row["interval"] = {
                        "distance": distance,
                        "liters": pendingLiters,
                        "price": pendingPrice if pendingPricesKnown else None,
                        "consumption": pendingLiters * hundred / distance,
                        "centsPerKm": (
                            pendingPrice * hundred / distance
                            if pendingPricesKnown else None
                        ),
                    }
                    summary["distance"] += distance
                    summary["intervalLiters"] += pendingLiters
                    summary["intervalCount"] += 1
                    intervalTotalPrice += pendingPrice
                    completedPricesKnown &= pendingPricesKnown

        if isBoundary:
            row["isBaseline"] = row["interval"] is None
            baseline = entry
            previousMileage = entry.mileage
            pendingLiters = zero
            pendingPrice = zero
            pendingPricesKnown = True
            pendingMileageValid = True
            pendingUnknownRows = []

    if pricedLiters > 0:
        summary["averagePricePerLiter"] = summary["totalPrice"] / pricedLiters
    if summary["distance"] > 0:
        summary["averageConsumption"] = (
            summary["intervalLiters"] * hundred / summary["distance"]
        )
        if completedPricesKnown:
            summary["averageCentsPerKm"] = (
                intervalTotalPrice * hundred / summary["distance"]
            )

    _applyEstimates(estimateTasks, summary, pricedFills)
    return {"rows": rows, "summary": summary}


def _nearestPricePerLiter(day, pricedFills, count=3):
    """Average the price per liter of the priced fills closest in time."""
    if not pricedFills:
        return None
    nearest = sorted(pricedFills, key=lambda fill: abs((fill[0] - day).days))[:count]
    return sum(fill[1] for fill in nearest) / len(nearest)


def _applyEstimates(tasks, summary, pricedFills):
    """Estimate liters and price of unknown fills from the average consumption."""
    averageConsumption = summary["averageConsumption"]
    if averageConsumption is None:
        return
    for task in tasks:
        expectedLiters = task["distance"] * averageConsumption / Decimal("100")
        unknownLiters = max(expectedLiters - task["knownLiters"], Decimal("0"))
        share = unknownLiters / len(task["rows"])
        for row in task["rows"]:
            pricePerLiter = _nearestPricePerLiter(row["entry"].date, pricedFills)
            row["estimate"] = {
                "liters": share,
                "price": share * pricePerLiter if pricePerLiter is not None else None,
                "distance": task["distance"],
                "consumption": averageConsumption,
            }
            summary["estimatedCount"] += 1
