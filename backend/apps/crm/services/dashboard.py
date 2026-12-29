"""Tableau de bord de la relation client (E233) : ce qui attend, et ce que disent 90 jours."""

import datetime

from django.db.models import Count, Min, Q
from django.utils import timezone

from ..models import Complaint, CustomerFact, CustomerMetric, DataRequest
from . import campaigns, complaints, measures, requests, surveys

PERIOD = datetime.timedelta(days=90)
SHOWN = 5


def of(establishment_id, rights, user_id) -> dict:
    guests = CustomerMetric.objects.filter(establishment=establishment_id, stays_year__gte=1)
    found = {
        "period_days": PERIOD.days,
        "guests": guests.count(),
        "returning": guests.filter(stays_year__gte=measures.RETURNING).count(),
        "complaints": None,
        "requests": None,
        "campaigns": None,
        "opinions": None,
    }
    if rights.has(campaigns.VIEW, establishment_id):
        found["campaigns"] = campaigns.coming(establishment_id)
    if rights.has(surveys.VIEW, establishment_id):
        found["opinions"] = surveys.lately(establishment_id, since=timezone.now() - PERIOD)
    if rights.has(complaints.HANDLE, establishment_id):
        found["complaints"] = _complaints(establishment_id, rights, user_id)
    if rights.has(requests.EXPORT, establishment_id):
        waiting = DataRequest.objects.filter(
            establishment=establishment_id, status=DataRequest.Status.OPEN
        )
        found["requests"] = {"open": waiting.count(), **waiting.aggregate(due_on=Min("due_on"))}
    return found


def _complaints(establishment_id, rights, user_id) -> dict:
    now = timezone.now()
    # Le dossier qui met en cause le lecteur ne lui est pas montré, mais il reste compté.
    rows = Complaint.objects.filter(establishment=establishment_id)
    live = rows.filter(status__in=Complaint.LIVE)
    recent = rows.filter(created_at__gte=now - PERIOD)
    # Répondu à temps, ou non : un dossier dont le délai court encore ne compte pas.
    judged = recent.filter(Q(in_time__isnull=False) | Q(reply_due_at__lt=now))
    stays = CustomerFact.objects.filter(
        establishment=establishment_id,
        kind=CustomerFact.Kind.STAY,
        done=True,
        main=True,
        ends_on__gte=(now - PERIOD).date(),
    ).count()
    readable = complaints.readable(rights, user_id, establishment_id)
    count = recent.count()
    return {
        "open": live.filter(status=Complaint.Status.OPEN).count(),
        "live": live.count(),
        "late": complaints.late(live, now).count(),
        "rows": list(complaints.listing(readable, state="late")[:SHOWN]),
        "opened": count,
        "judged": judged.count(),
        "in_time": judged.filter(in_time=True).count(),
        "stays": stays,
        "per_100_stays": round(100 * count / stays, 1) if stays else None,
        "categories": list(
            recent.exclude(category="")
            .values("category")
            .annotate(count=Count("pk"))
            .order_by("-count", "category")
        ),
    }
