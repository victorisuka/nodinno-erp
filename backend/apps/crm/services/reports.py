"""Rapports de la relation client d'un établissement (14.4, E250). Des nombres, jamais un nom."""

import datetime
from collections import defaultdict
from decimal import Decimal
from zoneinfo import ZoneInfo

from django.db.models import Avg, Count, F, Q, Sum
from django.db.models.functions import TruncMonth

from apps.core.errors_identity import Refused
from apps.core.models import Establishment, RoleAssignment

from ..models import (
    Campaign,
    Channel,
    Complaint,
    ComplaintGesture,
    ConsentEvent,
    CustomerFact,
    Decision,
    LoyaltyAccount,
    LoyaltyMovement,
    Method,
    Purpose,
    SurveyResponse,
)
from . import campaigns, consents, liability, measures, surveys
from . import loyalty_program as programs

VIEW = "crm_report.view"
MAX_DAYS = 366
CAMPAIGNS = 50
EVERYWHERE = Q()
DAY = datetime.timedelta(days=1)
AGENT, DIRECT = "plateforme", "direct"
Fact, Move = CustomerFact.Kind, LoyaltyMovement.Kind


def share(part, whole) -> Decimal | None:
    """En pour cent ; vide quand il n'y a rien à diviser."""
    return round(Decimal(100 * part) / whole, 1) if whole else None


def month_of(day) -> datetime.date:
    return day.replace(day=1)


class Report:
    def __init__(self, establishment_id, first, last):
        if last < first or (last - first).days >= MAX_DAYS:
            raise Refused(f"De 1 à {MAX_DAYS} jours par rapport.", code="PERIODE_INVALIDE")
        self.place = Establishment.objects.get(pk=establishment_id)
        self.first, self.last = first, last
        # Heures de l'établissement : une réclamation du soir compte son jour à lui.
        zone = ZoneInfo(self.place.timezone or "UTC")
        midnight = datetime.time.min
        self.start = datetime.datetime.combine(first, midnight, zone)
        self.end = datetime.datetime.combine(last + DAY, midnight, zone)
        self.zone = zone
        self.stays = self._stays()

    def _stays(self) -> list[dict]:
        """Séjours terminés jusqu'à la fin de la période, un par client et par dates."""
        rows = CustomerFact.objects.filter(
            establishment=self.place, kind=Fact.STAY, done=True, ends_on__lte=self.last
        ).exclude(profile=None)
        seen = {}
        for row in rows.order_by("ends_on", "starts_on", "-main").values(
            "profile_id", "starts_on", "ends_on", "origin", "main"
        ):
            seen.setdefault((row["profile_id"], row["starts_on"], row["ends_on"]), row)
        return list(seen.values())

    def moments(self, name) -> Q:
        return Q(**{f"{name}__gte": self.start, f"{name}__lt": self.end})

    # Clients.

    def returning(self) -> dict:
        since, count = measures.year_before(self.last), defaultdict(int)
        for stay in self.stays:
            if stay["ends_on"] > since:
                count[stay["profile_id"]] += 1
        back = sum(n >= measures.RETURNING for n in count.values())
        return {"guests": len(count), "returning": back, "percent": share(back, len(count))}

    def arrivals(self) -> list[dict]:
        """Premiers séjours et retours, par mois de départ et par sorte de vente."""
        known, found = set(), defaultdict(lambda: [0, 0])
        for stay in self.stays:
            again = stay["profile_id"] in known
            known.add(stay["profile_id"])
            if stay["ends_on"] >= self.first:
                found[month_of(stay["ends_on"]), stay["origin"]][again] += 1
        return [
            {"month": month, "source": source, "first": new, "again": again}
            for (month, source), (new, again) in sorted(found.items())
        ]

    def regained(self) -> dict:
        """Venus d'abord par une centrale, puis revenus en direct pendant la période."""
        through, back = set(), set()
        for stay in self.stays:
            who = stay["profile_id"]
            if stay["origin"] == AGENT:
                through.add(who)
            elif stay["origin"] == DIRECT and who in through and stay["ends_on"] >= self.first:
                back.add(who)
        return {
            "guests": len(through),
            "regained": len(back),
            "percent": share(len(back), len(through)),
        }

    def agreements(self) -> dict:
        welcomed = set(
            CustomerFact.objects.filter(
                establishment=self.place,
                kind__in=[Fact.STAY, Fact.VISIT, Fact.EVENT],
                occurred_on__range=(self.first, self.last),
            )
            .exclude(profile__customer=None)
            .values_list("profile__customer", flat=True)
        )
        reachable = consents.reachable_at(
            welcomed, purpose=Purpose.OFFERS, legal_entity_id=self.place.legal_entity_id
        )
        channels = [
            {
                "channel": channel,
                "count": sum(channel in ways for ways in reachable.values()),
            }
            for channel in (Channel.EMAIL, Channel.SMS)
        ]
        return {
            "guests": len(welcomed),
            "channels": [
                {**row, "percent": share(row["count"], len(welcomed))} for row in channels
            ],
            "teams": self._teams(),
        }

    def _teams(self) -> list[dict]:
        """Réponses recueillies en personne, par rôle : jamais employé par employé."""
        rows = ConsentEvent.objects.filter(
            self.moments("occurred_at"),
            establishment=self.place,
            purpose=Purpose.OFFERS,
            method__in=[Method.TABLET, Method.PAPER, Method.PHONE],
        ).exclude(collected_by=None)
        asked = defaultdict(set)
        for who, customer, decision in rows.values_list(
            "collected_by", "customer", "decision"
        ).order_by():
            asked[who].add((customer, decision == Decision.GRANTED))
        posts = RoleAssignment.objects.filter(
            membership__user__in=list(asked), revoked_at=None
        ).order_by("-created_at")
        roles = dict(posts.values_list("membership__user", "role__name"))
        found = defaultdict(lambda: [set(), set()])
        for who, answers in asked.items():
            everyone, agreed = found[roles.get(who, "")]
            everyone |= {customer for customer, _ in answers}
            agreed |= {customer for customer, yes in answers if yes}
        return [
            {
                "team": name,
                "asked": len(everyone),
                "agreed": len(agreed),
                "percent": share(len(agreed), len(everyone)),
            }
            for name, (everyone, agreed) in sorted(found.items())
        ]

    # Campagnes et fidélité.

    def campaigns(self) -> list[dict]:
        rows = Campaign.objects.filter(
            self.moments("launched_at"), establishment=self.place
        ).select_related("establishment")
        return [
            {"id": row.pk, "name": row.name, "channel": row.channel, **campaigns.report(row)}
            for row in rows.order_by("-launched_at")[:CAMPAIGNS]
        ]

    def loyalty(self) -> dict | None:
        """Gagnés et utilisés ici ; membres, points perdus et valeur pour tout le groupe."""
        if programs.last() is None:
            return None
        rows = LoyaltyMovement.objects.filter(occurred_on__range=(self.first, self.last))
        here = Q(establishment=self.place)

        def total(*kinds, where=EVERYWHERE):
            return rows.filter(where, kind__in=kinds).aggregate(n=Sum("points", default=0))["n"]

        accounts = LoyaltyAccount.objects.filter(merged_into=None)
        return {
            "members": accounts.filter(status=LoyaltyAccount.Status.ACTIVE).count(),
            "joined": accounts.filter(
                establishment=self.place, joined_on__range=(self.first, self.last)
            ).count(),
            "earned": total(Move.EARNED, Move.TAKEN_BACK, where=here),
            "used": -total(Move.USED, Move.RETURNED, where=here),
            "expired": -total(Move.EXPIRED),
            "left": liability.on(self.last),
        }

    # Qualité.

    def complaints(self) -> dict:
        rows = Complaint.objects.filter(self.moments("created_at"), establishment=self.place)
        judged = rows.filter(Q(in_time__isnull=False) | Q(reply_due_at__lt=self.end))
        count, stays = rows.count(), sum(s["ends_on"] >= self.first for s in self.stays)
        in_time, answered = judged.filter(in_time=True).count(), judged.count()
        return {
            "count": count,
            "stays": stays,
            "per_100_stays": share(count, stays),
            "judged": answered,
            "in_time": in_time,
            "percent_in_time": share(in_time, answered),
            "categories": list(
                rows.values("category").annotate(count=Count("pk")).order_by("-count", "category")
            ),
        }

    def gestures(self) -> list[dict]:
        """Valeur des gestes faits, par cause."""
        rows = ComplaintGesture.objects.filter(
            self.moments("created_at"),
            complaint__establishment=self.place,
            status=ComplaintGesture.Status.DONE,
        )
        return list(
            rows.values("currency", category=F("complaint__category"))
            .annotate(count=Count("pk"), amount=Sum("amount"))
            .order_by("currency", "-amount")
        )

    def satisfaction(self) -> dict:
        rows = SurveyResponse.objects.filter(
            self.moments("created_at"), survey__establishment=self.place
        )
        found = rows.aggregate(**surveys.SCORES)
        months = (
            rows.annotate(month=TruncMonth("created_at", tzinfo=self.zone))
            .values("month")
            .annotate(**surveys.SCORES)
            .order_by("month")
        )
        return {
            "count": found["count"],
            "weak": found["count"] < surveys.WEAK,
            "score": surveys.nps(found),
            "themes": self._themes(rows),
            "months": [
                {"month": row["month"].date(), "count": row["count"], "score": surveys.nps(row)}
                for row in months
            ],
        }

    def _themes(self, rows) -> list[dict]:
        """Le même thème posé dans deux questionnaires se compte ensemble."""
        names = ("first", "second", "third")
        found = defaultdict(lambda: [Decimal(0), 0])
        by_survey = (
            rows.order_by()
            .values("survey")
            .annotate(
                **{f"avg_{name}": Avg(name) for name in names},
                **{f"n_{name}": Count(name) for name in names},
            )
        )
        kept = {row["survey"]: row for row in by_survey}
        for survey in surveys.Survey.objects.filter(pk__in=kept).select_related("establishment"):
            row = kept[survey.pk]
            for label, name in zip(surveys.labels(survey, "fr"), names, strict=False):
                if row[f"n_{name}"]:
                    found[label][0] += Decimal(row[f"avg_{name}"]) * row[f"n_{name}"]
                    found[label][1] += row[f"n_{name}"]
        return [
            {"label": label, "average": round(total / count, 1), "count": count}
            for label, (total, count) in sorted(found.items())
        ]


def build(establishment_id, *, first, last) -> dict:
    report = Report(establishment_id, first, last)
    return {
        "first": first,
        "last": last,
        "returning": report.returning(),
        "arrivals": report.arrivals(),
        "regained": report.regained(),
        "agreements": report.agreements(),
        "campaigns": report.campaigns(),
        "loyalty": report.loyalty(),
        "complaints": report.complaints(),
        "gestures": report.gestures(),
        "satisfaction": report.satisfaction(),
    }
