"""Balance, grand livre et exports, calculés depuis les lignes (EF-ACC-11 et 14, section 13).

Un état légal ne lit que les écritures validées ; le brouillard se montre à part. Les comptes de
bilan cumulent les exercices précédents ; charges et produits repartent de zéro chaque année.
"""

from decimal import Decimal

from django.db.models import Count, DecimalField, Exists, F, OuterRef, Q, Sum, Value, Window
from django.db.models.functions import Coalesce

from apps.core.errors_identity import Refused

from ..models import Account, Entry, EntryLine, FiscalYear, Journal, Period
from . import chain, ledgers

ZERO = Decimal(0)
MONEY = DecimalField(max_digits=24, decimal_places=4)
RESULT = Q(account__nature__in=(Account.Nature.EXPENSE, Account.Nature.INCOME))
BOOKED, DRAFTS = Q(entry__status__in=Entry.BOOKED), Q(entry__status__in=Entry.DRAFTS)
# L'écriture qui solde charges et produits en fin d'exercice n'est pas une charge de plus.
SETTLING = Q(entry__origin=Entry.Origin.CLOSING)
MAX_EXPORT = 100_000
COLUMNS = (
    "opening_debit",
    "opening_credit",
    "debit",
    "credit",
    "closing_debit",
    "closing_credit",
    "draft_debit",
    "draft_credit",
)


def visible(ledger, sites):
    """Écritures dont chaque ligne est dans un établissement que la personne peut lire."""
    rows = Entry.objects.filter(ledger=ledger)
    everywhere = {place.pk for place in ledgers.places(ledger.legal_entity_id)}
    if everywhere <= set(sites):
        return rows
    hidden = EntryLine.objects.filter(entry=OuterRef("pk")).exclude(establishment_id__in=sites)
    return rows.filter(~Exists(hidden))


def year_of(ledger, start, end) -> FiscalYear:
    if start > end:
        raise Refused("La date de fin précède la date de début.", code="DATE_INVALIDE")
    year = FiscalYear.objects.filter(ledger=ledger, starts_on__lte=start, ends_on__gte=end).first()
    if year is None:
        raise Refused("Choisissez deux dates du même exercice.", code="EXERCICE_ABSENT")
    return year


def _sum(field, condition):
    return Coalesce(Sum(field, filter=condition), Value(ZERO), output_field=MONEY)


def lines(ledger, sites, before_inventory=None):
    """Les lignes du périmètre. `before_inventory` : sans les travaux d'inventaire passés à cette
    date, qu'une clôture de décembre ne fige pas encore."""
    rows = EntryLine.objects.filter(entry__ledger=ledger, establishment_id__in=sites)
    if before_inventory:
        rows = rows.exclude(
            entry__period__kind=Period.Kind.INVENTORY, entry__entry_date=before_inventory
        )
    return rows


def _opening(start):
    """Les à-nouveaux du premier jour sont l'ouverture, pas un mouvement (12.3)."""
    return Q(entry__entry_date=start, entry__journal__type=Journal.Type.OPENING)


def _before(year, start):
    """Ce qui précède la période : tout pour le bilan, l'exercice seul pour le résultat."""
    return (
        BOOKED
        & (Q(entry__entry_date__lt=start) | _opening(start))
        & (~RESULT | Q(entry__entry_date__gte=year.starts_on))
    )


def _during(start, end):
    return Q(entry__entry_date__range=(start, end)) & ~_opening(start)


def _sides(amount) -> tuple[Decimal, Decimal]:
    return (amount, ZERO) if amount > 0 else (ZERO, -amount)


def balance(
    ledger, *, start, end, sites, auxiliary=False, before_inventory=None, settled=False
) -> dict:
    """Une ligne par compte, ou par tiers ; `prior_result` : résultat antérieur non reporté.

    Les charges et les produits d'un exercice clôturé se lisent avant leur solde ; `settled` : la
    balance d'après, celle que reprend l'exercice suivant."""
    year = year_of(ledger, start, end)
    before, during = _before(year, start), _during(start, end)
    inside = Q(entry__entry_date__range=(start, end))
    keys = {"account_ref": F("account_id"), "number": F("account__number")}
    if auxiliary:
        # Une fiche fusionnée se lit avec celle qui l'a reprise (RG-TIE-06).
        for key, field in (("code", "code"), ("name", "name"), ("party_ref", "id")):
            keys[key] = Coalesce(f"third_party__merged_into__{field}", f"third_party__{field}")
    else:
        keys["name"] = F("account__label")
    rows_of = lines(ledger, sites, before_inventory)
    if not settled:
        rows_of = rows_of.exclude(entry__origin=Entry.Origin.CLOSING, entry__year=year)
    if auxiliary:
        rows_of = rows_of.filter(third_party__isnull=False)
    found = (
        rows_of.filter(entry__entry_date__lte=end)
        .values(**keys)
        .annotate(
            opening=_sum("debit", before) - _sum("credit", before),
            during_debit=_sum("debit", BOOKED & during),
            during_credit=_sum("credit", BOOKED & during),
            moves=Count("pk", filter=during),
            pending_debit=_sum("debit", DRAFTS & inside),
            pending_credit=_sum("credit", DRAFTS & inside),
        )
        .order_by("number", *(("code",) if auxiliary else ()))
    )
    rows, totals = [], dict.fromkeys(COLUMNS, ZERO)
    for item in found:
        opening = _sides(item["opening"])
        closing = _sides(item["opening"] + item["during_debit"] - item["during_credit"])
        amounts = dict(
            zip(
                COLUMNS,
                (
                    *opening,
                    item["during_debit"],
                    item["during_credit"],
                    *closing,
                    item["pending_debit"],
                    item["pending_credit"],
                ),
                strict=True,
            )
        )
        # Une écriture et son négatif s'annulent : le compte reste montré.
        if not item["moves"] and not any(amounts.values()):
            continue
        rows.append(
            {
                "account_id": item["account_ref"],
                "third_party_id": item.get("party_ref"),
                "number": item["number"],
                "code": item.get("code", ""),
                "label": item["name"],
                **amounts,
            }
        )
        for column in COLUMNS:
            totals[column] += amounts[column]
    prior = rows_of.filter(BOOKED & RESULT, entry__entry_date__lt=year.starts_on)
    gap = prior.aggregate(total=_sum("credit", Q()) - _sum("debit", Q()))["total"]
    return {"rows": rows, "totals": totals, "prior_result": gap}


def _account_lines(ledger, account, sites, third_party_id):
    """Les lignes du compte et de ses sous-comptes."""
    rows = lines(ledger, sites).filter(account__number__startswith=account.number)
    if not third_party_id:
        return rows
    return rows.filter(
        Q(third_party_id=third_party_id) | Q(third_party__merged_into_id=third_party_id)
    )


ORDER = (
    "entry__entry_date",
    "entry__journal__code",
    "entry__year__starts_on",
    "entry__number",
    "position",
)


def _running(rows):
    return rows.annotate(
        running=Window(Sum(F("debit") - F("credit"), output_field=MONEY), order_by=ORDER)
    ).order_by(*ORDER)


def ledger_lines(ledger, account, *, start, end, sites, third_party_id=None):
    """Grand livre d'un compte : totaux, et lignes validées avec le solde après chacune.

    `running` part de zéro : le solde d'ouverture s'y ajoute à l'affichage.
    """
    year = year_of(ledger, start, end)
    found = _account_lines(ledger, account, sites, third_party_id)
    during, inside = _during(start, end), Q(entry__entry_date__range=(start, end))
    before = _before(year, start)
    totals = found.aggregate(
        opening=_sum("debit", before) - _sum("credit", before),
        moved_debit=_sum("debit", BOOKED & during),
        moved_credit=_sum("credit", BOOKED & during),
        draft_debit=_sum("debit", DRAFTS & inside),
        draft_credit=_sum("credit", DRAFTS & inside),
    )
    totals["debit"], totals["credit"] = totals.pop("moved_debit"), totals.pop("moved_credit")
    totals["closing"] = totals["opening"] + totals["debit"] - totals["credit"]
    rows = _running(found.filter(BOOKED & during)).select_related(
        "entry__journal", "entry__year", "account", "third_party", "department", "establishment"
    )
    return totals, rows


# Exports (13.5).


AGING = (
    "Compte", "Code tiers", "Tiers", "Non échu", "1 à 30 jours", "31 à 60 jours", "61 à 90 jours",
    "Plus de 90 jours", "À rapprocher", "Total",
)  # fmt: skip
HEAD = {
    "journal": (
        "Journal", "Numéro", "Date", "Date de pièce", "N° de pièce", "Compte", "Intitulé",
        "Code tiers", "Tiers", "Établissement", "Service", "Libellé", "Débit", "Crédit",
        "Devise d'origine", "Montant d'origine", "Taux", "Origine", "Validée le", "Empreinte",
    ),
    "grand-livre": (
        "Compte", "Intitulé", "Date", "Journal", "Numéro", "N° de pièce", "Code tiers", "Tiers",
        "Établissement", "Service", "Libellé", "Débit", "Crédit", "Solde",
    ),
    "balance": (
        "Compte", "Intitulé", "Ouverture débit", "Ouverture crédit", "Mouvements débit",
        "Mouvements crédit", "Solde débit", "Solde crédit",
    ),
    "balance-auxiliaire": (
        "Compte", "Code tiers", "Tiers", "Ouverture débit", "Ouverture crédit",
        "Mouvements débit", "Mouvements crédit", "Solde débit", "Solde crédit",
    ),
    "a-nouveaux": (
        "Compte", "Intitulé", "Code tiers", "Tiers", "Établissement", "Date de pièce",
        "N° de pièce", "Échéance", "Débit", "Crédit", "Devise d'origine", "Montant d'origine",
    ),
    "balance-agee-clients": AGING,
    "balance-agee-fournisseurs": AGING,
    "immobilisations": (
        "Code", "Bien", "Composant", "Famille", "Compte", "Établissement", "Service", "Lieu",
        "N° de série", "Date d'acquisition", "Date de mise en service", "Durée en mois",
        "Coût d'entrée", "Valeur résiduelle", "Amorti à l'ouverture", "Dotations de la période",
        "Amorti à la fin", "Valeur nette", "Date de sortie",
    ),
}  # fmt: skip
KINDS = tuple(HEAD)
ORIGINS = {
    Entry.Origin.MANUAL: "Saisie",
    Entry.Origin.NEGATIVE: "Correction en négatif",
    Entry.Origin.EXACT: "Écriture exacte",
    Entry.Origin.REVERSAL: "Extourne",
    Entry.Origin.AUTOMATIC: "Automatique",
    Entry.Origin.OPENING: "Balance d'ouverture",
    Entry.Origin.CLOSING: "Clôture de l'exercice",
}


def _day(value) -> str:
    return f"{value:%d/%m/%Y}" if value else ""


def checked(rows):
    if rows.count() > MAX_EXPORT:
        raise Refused(
            f"Plus de {MAX_EXPORT} lignes : choisissez une période plus courte.",
            code="EXPORT_TROP_GRAND",
        )
    return rows


def _party(line) -> tuple[str, str]:
    return (line.third_party.code, line.third_party.name) if line.third_party else ("", "")


def journal_rows(ledger, start, end, sites, unit, before_inventory=None):
    rows = checked(
        lines(ledger, sites, before_inventory)
        .filter(BOOKED, entry__entry_date__range=(start, end))
        .select_related(
            "entry__journal", "entry__year", "account", "third_party", "department", "establishment"
        )
        .order_by("entry__journal__code", "entry__year__starts_on", "entry__number", "position")
    )
    for line in rows.iterator(chunk_size=2000):
        entry = line.entry
        yield (
            entry.journal.code, chain.name(entry), _day(entry.entry_date),
            _day(entry.document_date), entry.document_number, line.account.number,
            line.account.label, *_party(line), line.establishment.name,
            line.department.label if line.department else "", line.label or entry.label,
            line.debit.quantize(unit), line.credit.quantize(unit), line.currency,
            line.original_amount, line.rate, ORIGINS[entry.origin],
            _day(entry.validated_at), entry.hash,
        )  # fmt: skip


def ledger_rows(ledger, start, end, sites, unit, before_inventory=None):
    """Les à-nouveaux du premier jour sont le solde d'ouverture : ils n'y reviennent pas."""
    found = balance(
        ledger,
        start=start,
        end=end,
        sites=sites,
        before_inventory=before_inventory,
        settled=True,
    )
    opening = {row["account_id"]: row for row in found["rows"]}
    rows = checked(
        lines(ledger, sites, before_inventory)
        .filter(BOOKED & _during(start, end))
        .select_related(
            "entry__journal", "entry__year", "account", "third_party", "department", "establishment"
        )
        .order_by("account__number", *ORDER)
    )
    moved = {}
    for line in rows.iterator(chunk_size=2000):
        moved.setdefault(line.account_id, []).append(line)
    for pk, row in opening.items():
        total = (row["opening_debit"] - row["opening_credit"]).quantize(unit)
        if not total and pk not in moved:
            continue
        yield (
            row["number"], row["label"], _day(start), "", "", "", "", "", "", "",
            "Solde d'ouverture", "", "", total,
        )  # fmt: skip
        for line in moved.get(pk, ()):
            entry = line.entry
            total += line.debit.quantize(unit) - line.credit.quantize(unit)
            yield (
                row["number"], row["label"], _day(entry.entry_date), entry.journal.code,
                chain.name(entry), entry.document_number, *_party(line), line.establishment.name,
                line.department.label if line.department else "", line.label or entry.label,
                line.debit.quantize(unit), line.credit.quantize(unit), total,
            )  # fmt: skip


def balance_rows(ledger, start, end, sites, unit, auxiliary=False, before_inventory=None):
    found = balance(
        ledger,
        start=start,
        end=end,
        sites=sites,
        auxiliary=auxiliary,
        before_inventory=before_inventory,
    )
    for row in found["rows"]:
        amounts = [row[column].quantize(unit) for column in COLUMNS[:6]]
        if any(amounts):
            yield (row["number"], *((row["code"],) if auxiliary else ()), row["label"], *amounts)


def _aging_rows(ledger, side, on, sites, unit):
    from . import matchings

    found = matchings.aging(ledger, side, on=on, sites=sites)
    for row in found["rows"]:
        amounts = (row[key].quantize(unit) for key in (*matchings.BUCKETS, "unallocated", "total"))
        yield (row["number"], row["code"], row["name"], *amounts)


def rows_of(ledger, kind, *, start, end, sites, unit):
    """Les lignes d'un export, sous les titres de `HEAD` ; écritures validées seulement."""
    year = year_of(ledger, start, end)
    if kind == "a-nouveaux":  # Ce que l'exercice a repris du précédent.
        from . import openings

        return openings.rows(ledger, year, sites, unit)
    if kind == "immobilisations":
        from . import asset_register

        return asset_register.rows(ledger, start, end, sites, unit)
    if kind == "journal":
        return journal_rows(ledger, start, end, sites, unit)
    if kind == "grand-livre":
        return ledger_rows(ledger, start, end, sites, unit)
    if kind.startswith("balance-agee-"):  # À la date de fin.
        return _aging_rows(ledger, kind.removeprefix("balance-agee-"), end, sites, unit)
    return balance_rows(ledger, start, end, sites, unit, kind == "balance-auxiliaire")


# Brouillard.


def pending(entries, today, alert_days) -> dict:
    """Ce qui attend : nombre, à approuver, et âge du plus ancien brouillard (6.4)."""
    drafts = entries.filter(status__in=Entry.DRAFTS)
    oldest = drafts.order_by("created_at").values_list("created_at", flat=True).first()
    age = (today - oldest.date()).days if oldest else 0
    return {
        "drafts": drafts.filter(status=Entry.Status.DRAFT).count(),
        "submitted": drafts.filter(status=Entry.Status.SUBMITTED).count(),
        "oldest_days": max(age, 0) if oldest else None,
        "late": bool(oldest) and age > alert_days,
    }
