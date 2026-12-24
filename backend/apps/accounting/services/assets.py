"""Immobilisations : familles, fiches, mise en service, dotations et sorties (section 12.1).

Un composant suit son plan : le cumul attendu à la fin d'un mois se calcule d'un coup, et la
dotation est ce qui manque aux dotations déjà passées. L'arrondi ne s'accumule donc jamais, un mois
oublié se rattrape, et le dernier mois tombe juste sur la base (RG-IMM-01).
"""

import datetime
from calendar import monthrange
from decimal import Decimal

from django.db import transaction
from django.db.models import Sum

from apps.core.errors_identity import Refused
from apps.core.services import audit, files, sequences, uploads
from apps.socle.services import money

from ..models import (
    Account,
    Asset,
    AssetComponent,
    AssetCost,
    AssetFamily,
    Department,
    Depreciation,
    Entry,
    EntryLine,
    FiscalYear,
    Journal,
    Period,
)
from . import accounts, common, documents, entries, ledgers, periods

ZERO, DAY = Decimal(0), datetime.timedelta(days=1)
Status, Method, Exit = Asset.Status, AssetFamily.Method, Asset.Exit
SEQUENCE = "fixed_asset"
MAX_COMPONENTS, MAX_COSTS, MAX_MONTHS = 20, 20, 1200
# Comptes tenus par les fiches : incorporelles, terrains, bâtiments, matériel ; puis leurs
# amortissements (RG-IMM-03). Avances (25) et titres (26, 27) n'ont pas de plan.
TANGIBLE, DEPRECIATED = ("20", "21", "22", "23", "24"), ("28",)
DUPLICATE = "Ce nom est déjà pris."


# Mois.


def first_of(day) -> datetime.date:
    return day.replace(day=1)


def end_of(day) -> datetime.date:
    return day.replace(day=monthrange(day.year, day.month)[1])


def months_between(start, end) -> int:
    """Mois de `start` à `end`, les deux compris ; zéro si `end` précède `start`."""
    return max((end.year - start.year) * 12 + end.month - start.month + 1, 0)


def shift(day, months) -> datetime.date:
    rank = day.year * 12 + day.month - 1 + months
    return datetime.date(rank // 12, rank % 12 + 1, 1)


# Familles.


def _account(ledger, account_id, prefixes, what) -> Account:
    account = Account.objects.filter(pk=account_id, ledger=ledger).first()
    if account is None or not account.number.startswith(prefixes) or account.is_control:
        raise Refused(
            f"Choisissez un compte {' ou '.join(prefixes)} pour {what}.", code="COMPTE_INVALIDE"
        )
    accounts.check_postable(account)
    return account


def _plan(ledger, data) -> dict:
    """Méthode, durée et comptes ; un bien non amortissable n'a ni durée ni dotation."""
    if data["method"] == Method.NONE:
        return {
            "method": Method.NONE,
            "months": None,
            "depreciation_account": None,
            "charge_account": None,
        }
    months = data.get("months")
    if not months or not 1 <= months <= MAX_MONTHS:
        raise Refused(f"Donnez une durée de 1 à {MAX_MONTHS} mois.", code="DUREE_INVALIDE")
    return {
        "method": Method.LINEAR,
        "months": months,
        "depreciation_account": _account(
            ledger, data.get("depreciation_account_id"), DEPRECIATED, "les amortissements"
        ),
        "charge_account": _account(
            ledger, data.get("charge_account_id"), ("68", "85"), "la dotation"
        ),
    }


def save_family(ledger_id, data, *, family_id=None, expected_version=None) -> AssetFamily:
    """Ses changements valent pour les prochaines fiches, pas pour celles qui existent."""
    label = data["label"].strip()
    if not label:
        raise Refused("Donnez un nom à la famille.", code="NOM_OBLIGATOIRE")
    with transaction.atomic():
        ledger = common.lock(ledger_id, active=True)
        values = {
            "label": label,
            "asset_account": _account(ledger, data["asset_account_id"], TANGIBLE, "la valeur"),
            "status": data.get("status") or AssetFamily.Status.ACTIVE,
            **_plan(ledger, data),
        }
        if family_id:
            row = AssetFamily.objects.get(pk=family_id, ledger=ledger)
            common.check_version(row, expected_version)
            common.apply(row, values, action="fixed_asset.family", duplicate=DUPLICATE)
            return row
        row = AssetFamily(ledger=ledger, **values)
        common.save(row, DUPLICATE)
        audit.record("fixed_asset.family", row, after={"label": label, "method": row.method})
        common.changed()
    return row


# Plan d'amortissement.


def booked(component) -> Decimal:
    """Amorti dans Nodinno, écritures en brouillard comprises."""
    rows = component.depreciations.filter(active=True)
    return rows.aggregate(total=Sum("amount"))["total"] or ZERO


def target(component, month, currency) -> Decimal:
    """Cumul attendu à la fin de ce mois, reprise comprise."""
    base = component.cost - component.residual
    if component.method == Method.NONE or component.plan_from is None:
        return component.carried
    done = min(months_between(component.plan_from, month), component.plan_months)
    part = (base - component.carried) * done / component.plan_months
    return component.carried + money.quantize(part, currency)


def _start(component, in_service_on, opening=ZERO, kept_from=None) -> None:
    """Le mois de mise en service compte en entier. Une reprise poursuit sur les mois restants."""
    start = first_of(in_service_on)
    component.opening = component.carried = opening
    if component.method == Method.NONE:
        component.plan_from = component.plan_months = None
        return
    component.plan_from, component.plan_months = start, component.months
    if opening:
        elapsed = months_between(start, kept_from - DAY)
        left, rest = component.months - elapsed, component.cost - component.residual - opening
        if left <= 0 and rest:
            raise Refused(
                f"« {component.label} » : la durée est déjà écoulée, mais il reste "
                f"{rest} à amortir. Corrigez la durée ou le cumul.",
                code="PLAN_INCOHERENT",
            )
        component.plan_from, component.plan_months = first_of(kept_from), max(left, 1)


def schedule(component, currency) -> list[dict]:
    """Le tableau d'amortissement : une ligne par année civile, passé et à venir."""
    if component.method == Method.NONE or component.plan_from is None:
        return []
    rows, before = [], component.opening
    past = {}
    for row in component.depreciations.filter(active=True).select_related("period"):
        key = row.period.starts_on.year
        past[key] = past.get(key, ZERO) + row.amount
    end = shift(component.plan_from, component.plan_months - 1)
    last = (
        component.depreciations.filter(active=True)
        .order_by("-period__starts_on")
        .values_list("period__starts_on", flat=True)
        .first()
    )
    first = min([component.plan_from.year, *past])
    for year in range(first, max([end.year, *past]) + 1):
        december = datetime.date(year, 12, 1)
        if last and year < last.year:  # Passé : ce qui a vraiment été compté.
            amount = past.get(year, ZERO)
        else:
            amount = max(target(component, december, currency) - before, past.get(year, ZERO))
        exit_on = component.asset.exit_on
        if exit_on and year >= exit_on.year:
            amount = past.get(year, ZERO)
        if amount:
            before += amount
            rows.append(
                {
                    "year": year,
                    "amount": amount,
                    "booked": past.get(year, ZERO),
                    "total": before,
                    "net": component.cost - before,
                }
            )
    return rows


# Fiches.


def _first_kept(ledger) -> datetime.date:
    return FiscalYear.objects.filter(ledger=ledger).order_by("starts_on").first().kept_from


def _place(ledger, data) -> dict:
    if data["establishment_id"] not in {
        place.pk for place in ledgers.places(ledger.legal_entity_id)
    }:
        raise Refused("Choisissez un établissement.", code="AXE_OBLIGATOIRE")
    department = Department.objects.filter(
        pk=data["department_id"], ledger=ledger, status=Department.Status.ACTIVE
    ).first()
    if department is None:
        raise Refused("Choisissez un service.", code="AXE_OBLIGATOIRE")
    return {
        "establishment_id": data["establishment_id"],
        "department": department,
        **{
            field: (data.get(field) or "").strip()
            for field in ("location", "serial_number", "note")
        },
    }


def used_of(line_ids, *, but=None) -> dict:
    """{ligne d'écriture: montant déjà repris par des fiches}."""
    rows = AssetCost.objects.filter(line__in=line_ids)
    if but:
        rows = rows.exclude(asset=but)
    return dict(rows.values("line_id").annotate(total=Sum("amount")).values_list("line", "total"))


def _costs(ledger, asset, rows) -> list[AssetCost]:
    if not 1 <= len(rows) <= MAX_COSTS:
        raise Refused(f"Donnez de 1 à {MAX_COSTS} coûts.", code="COUT_INVALIDE")
    ids = [row["line_id"] for row in rows if row.get("line_id")]
    lines = {
        line.pk: line
        for line in EntryLine.objects.filter(
            pk__in=ids, entry__ledger=ledger, entry__status=Entry.Status.VALIDATED, debit__gt=0
        ).select_related("account")
    }
    taken, found = used_of(ids, but=asset.pk), []
    for rank, row in enumerate(rows, start=1):
        amount, line = row["amount"], None
        if amount <= 0 or money.quantize(amount, ledger.currency) != amount:
            raise Refused(f"Coût {rank} : montant invalide.", code="MONTANT_INVALIDE")
        if pk := row.get("line_id"):
            line = lines.get(pk)
            if line is None or line.account_id != asset.account_id:
                raise Refused(
                    f"Coût {rank} : cette écriture n'est pas validée sur le compte "
                    f"{asset.account.number}.",
                    code="COUT_INVALIDE",
                )
            if line.establishment_id != asset.establishment_id:
                raise Refused(
                    f"Coût {rank} : cette écriture porte sur un autre établissement.",
                    code="COUT_INVALIDE",
                )
            taken[pk] = taken.get(pk, ZERO) + amount
            if taken[pk] > line.debit:
                raise Refused(
                    f"Coût {rank} : il ne reste pas autant à enregistrer sur cette écriture.",
                    code="COUT_INVALIDE",
                )
        found.append(
            AssetCost(
                position=rank,
                kind=row.get("kind") or AssetCost.Kind.PRICE,
                label=(row.get("label") or "").strip(),
                amount=amount,
                line=line,
            )
        )
    return found


def _components(ledger, asset, rows) -> list[AssetComponent]:
    """Les composants, dont les coûts font exactement la valeur du bien."""
    if not 1 <= len(rows) <= MAX_COMPONENTS:
        raise Refused(f"Donnez de 1 à {MAX_COMPONENTS} composants.", code="COMPOSANT_INVALIDE")
    found, kept_from = [], _first_kept(ledger)
    for rank, row in enumerate(rows, start=1):
        label = (row.get("label") or "").strip() or asset.label
        cost, residual = row["cost"], row.get("residual") or ZERO
        given = row.get("opening")
        opening = given or ZERO
        for amount in (cost, residual, opening):
            if amount < 0 or money.quantize(amount, ledger.currency) != amount:
                raise Refused(f"« {label} » : montant invalide.", code="MONTANT_INVALIDE")
        if not cost or residual > cost or opening > cost - residual:
            raise Refused(
                f"« {label} » : la valeur résiduelle et le cumul amorti ne dépassent pas le coût.",
                code="COMPOSANT_INVALIDE",
            )
        component = AssetComponent(
            position=rank, label=label, cost=cost, residual=residual, **_plan(ledger, row)
        )
        if opening and (asset.in_service_on is None or asset.in_service_on >= kept_from):
            raise Refused(
                f"« {label} » : seul un bien en service avant le {kept_from:%d/%m/%Y} a déjà été "
                "amorti ailleurs.",
                code="PLAN_INCOHERENT",
            )
        earlier = asset.in_service_on and asset.in_service_on < first_of(kept_from)
        if given is None and earlier and component.method == Method.LINEAR:
            raise Refused(
                f"« {label} » : dites ce qui était déjà amorti au {kept_from:%d/%m/%Y}, même zéro.",
                code="CUMUL_ABSENT",
            )
        if opening and component.method == Method.NONE:
            raise Refused(f"« {label} » ne s'amortit pas.", code="PLAN_INCOHERENT")
        if asset.in_service_on:
            _start(component, asset.in_service_on, opening, kept_from)
        found.append(component)
    if sum((c.cost for c in found), ZERO) != asset.cost:
        raise Refused(
            "La somme des composants doit égaler le coût d'entrée du bien.",
            code="COMPOSANT_INVALIDE",
        )
    return found


def _write(ledger, asset, data) -> None:
    """Tout ce qui se corrige tant qu'aucune dotation n'est passée."""
    family = AssetFamily.objects.get(pk=data["family_id"], ledger=ledger)
    if family.status != AssetFamily.Status.ACTIVE and family.pk != asset.family_id:
        raise Refused("Cette famille est archivée.", code="FAMILLE_ARCHIVEE")
    label = data["label"].strip()
    if not label:
        raise Refused("Donnez un nom au bien.", code="NOM_OBLIGATOIRE")
    acquired, service = data["acquired_on"], data.get("in_service_on")
    if service and service < acquired:
        raise Refused("La mise en service précède l'acquisition.", code="DATE_INVALIDE")
    if max(acquired, service or acquired) > periods.today():
        raise Refused("Cette date est à venir.", code="DATE_INVALIDE")
    asset.family, asset.label = family, label
    asset.account = _account(
        ledger, data.get("account_id") or family.asset_account_id, TANGIBLE, "la valeur"
    )
    asset.acquired_on, asset.in_service_on = acquired, service
    asset.status = Status.IN_SERVICE if service else Status.PENDING
    for field, value in _place(ledger, data).items():
        setattr(asset, field, value)
    costs = _costs(ledger, asset, data["costs"])
    asset.cost = sum((cost.amount for cost in costs), ZERO)
    components = _components(ledger, asset, data["components"])
    if not asset._state.adding:
        asset.costs.all().delete()
        asset.components.all().delete()
    common.save(asset, "Ce code est déjà celui d'une autre immobilisation.")
    for row in (*costs, *components):
        row.asset = asset
        row.save()


def create(ledger_id, data) -> Asset:
    with transaction.atomic():
        ledger = common.lock(ledger_id, active=True)
        asset = Asset(ledger=ledger, code=(data.get("code") or "").strip().upper())
        _place(ledger, data)  # Avant de prendre un numéro.
        if not asset.code:
            asset.code = sequences.next_number(data["establishment_id"], SEQUENCE)
        _write(ledger, asset, data)
        audit.record(
            "fixed_asset.create",
            asset,
            after={"code": asset.code, "label": asset.label, "cost": str(asset.cost)},
        )
        common.changed()
    return asset


def _locked(ledger, asset_id, expected_version=None) -> Asset:
    row = (
        Asset.objects.select_for_update(of=("self",))
        .select_related("account", "department", "family")
        .get(pk=asset_id, ledger=ledger)
    )
    if expected_version is not None:
        common.check_version(row, expected_version)
    return row


def started(asset) -> bool:
    """Une dotation ou un virement est passé : la valeur et le plan ne se réécrivent plus."""
    return (
        asset.service_entry_id is not None
        or Depreciation.objects.filter(component__asset=asset, active=True).exists()
    )


def not_disposed(asset) -> None:
    if asset.status == Status.DISPOSED:
        raise Refused("Ce bien est sorti.", code="BIEN_SORTI")


def update(ledger_id, asset_id, data, *, expected_version) -> Asset:
    """Tant que rien n'est passé en comptabilité, toute la fiche se corrige."""
    with transaction.atomic():
        ledger = common.lock(ledger_id, active=True)
        asset = _locked(ledger, asset_id, expected_version)
        not_disposed(asset)
        if started(asset):
            raise Refused(
                "Une dotation est déjà passée : changez le lieu ou la durée, pas la valeur.",
                code="BIEN_AMORTI",
            )
        before = {"label": asset.label, "cost": str(asset.cost)}
        asset.version += 1
        _write(ledger, asset, data)
        after = {"label": asset.label, "cost": str(asset.cost)}
        audit.record("fixed_asset.edit", asset, before=before, after=after)
        common.changed()
    return asset


def describe(ledger_id, asset_id, data, *, expected_version) -> Asset:
    """Nom, service, lieu, numéro de série : sans effet sur les comptes déjà passés."""
    with transaction.atomic():
        ledger = common.lock(ledger_id, active=True)
        asset = _locked(ledger, asset_id, expected_version)
        if data["establishment_id"] != asset.establishment_id:
            raise Refused(
                "Un bien ne change pas d'établissement ici : sa valeur passerait par les comptes "
                "de liaison.",
                code="ETABLISSEMENT_FIXE",
            )
        values = {"label": data["label"].strip() or asset.label, **_place(ledger, data)}
        values.pop("establishment_id")
        common.apply(asset, values, action="fixed_asset.edit")
    return asset


def set_photo(ledger_id, asset_id, content) -> Asset:
    body, content_type, extension = uploads.checked(content)
    if not content_type.startswith("image/"):
        raise Refused("Choisissez une photo (JPEG ou PNG).", code="FICHIER_INVALIDE")
    with transaction.atomic():
        ledger = common.lock(ledger_id)
        asset = _locked(ledger, asset_id)
        old = asset.photo
        asset.photo = files.store(body, name=f"{asset.code}.{extension}", content_type=content_type)
        asset.version += 1
        asset.save()
        if old:
            files.remove(old)
        common.changed()
    return asset


def remove(ledger_id, asset_id) -> None:
    """Une fiche saisie par erreur, dont rien n'est passé en comptabilité."""
    with transaction.atomic():
        ledger = common.lock(ledger_id, active=True)
        asset = _locked(ledger, asset_id)
        kept = Depreciation.objects.filter(component__asset=asset).exists()
        if kept or asset.service_entry_id or asset.exit_on or asset.sightings.exists():
            raise Refused(
                "Ce bien a déjà une histoire : sortez-le au lieu de le supprimer.",
                code="BIEN_AMORTI",
            )
        audit.record("fixed_asset.delete", asset, before={"code": asset.code, "label": asset.label})
        if asset.photo:
            photo, asset.photo = asset.photo, None
            asset.save()
            files.remove(photo)
        asset.costs.all().delete()
        asset.components.all().delete()
        asset.delete()
        common.changed()


def _pair(asset, debit, credit, amount, **more) -> list[dict]:
    shared = {
        "establishment_id": asset.establishment_id,
        "department_id": asset.department_id,
        "label": f"{asset.code} {asset.label}"[:200],
        **more,
    }
    return [
        {**shared, "account_id": debit, "debit": amount},
        {**shared, "account_id": credit, "credit": amount},
    ]


def _open_day(ledger, day) -> None:
    """Une écriture d'immobilisation se date à son jour, jamais dans un autre mois."""
    entries._period(ledger, day)


def _post(ledger, *, day, label, rows, number="") -> Entry:
    return entries.post(
        ledger,
        journal=documents.journal_for(ledger, Journal.Type.ASSETS),
        day=day,
        label=label,
        number=number,
        rows=rows,
    )


def put_in_service(ledger_id, asset_id, *, day, expected_version, account_id=None) -> Asset:
    """Le plan commence. Si le compte change, l'écriture vire la valeur au compte définitif."""
    with transaction.atomic():
        ledger = common.lock(ledger_id, active=True)
        asset = _locked(ledger, asset_id, expected_version)
        if asset.status != Status.PENDING:
            raise Refused("Ce bien est déjà en service.", code="BIEN_EN_SERVICE")
        if day < asset.acquired_on or day > periods.today():
            raise Refused(
                "La mise en service suit l'acquisition et ne se date pas à venir.",
                code="DATE_INVALIDE",
            )
        account = _account(
            ledger, account_id or asset.family.asset_account_id, TANGIBLE, "la valeur"
        )
        if account.pk != asset.account_id:
            _open_day(ledger, day)
            asset.service_entry = _post(
                ledger,
                day=day,
                label=f"Mise en service {asset.code} {asset.label}"[:200],
                number=asset.code,
                rows=_pair(asset, account.pk, asset.account_id, asset.cost),
            )
            asset.account = account
        asset.in_service_on, asset.status = day, Status.IN_SERVICE
        asset.version += 1
        asset.save()
        for component in asset.components.all():
            _start(component, day)
            component.save()
        audit.record("fixed_asset.service", asset, after={"day": day.isoformat()})
        common.changed()
    return asset


def last_month(component) -> datetime.date | None:
    """Premier jour du dernier mois doté."""
    return (
        component.depreciations.filter(active=True)
        .order_by("-period__starts_on")
        .values_list("period__starts_on", flat=True)
        .first()
    )


def replan(
    ledger_id, asset_id, component_id, *, months, residual, reason, expected_version
) -> Asset:
    """Nouvelle durée totale ou valeur résiduelle : elle vaut depuis le premier mois sans dotation,
    ce qui est passé ne change pas (RG-IMM-02)."""
    if not reason.strip():
        raise Refused("Dites pourquoi le plan change.", code="MOTIF_OBLIGATOIRE")
    with transaction.atomic():
        ledger = common.lock(ledger_id, active=True)
        asset = _locked(ledger, asset_id, expected_version)
        not_disposed(asset)
        component = asset.components.get(pk=component_id)
        if component.method == Method.NONE:
            raise Refused("Ce composant ne s'amortit pas.", code="PLAN_INCOHERENT")
        done = component.opening + booked(component)
        if money.quantize(residual, ledger.currency) != residual or not (
            0 <= residual <= component.cost - done
        ):
            raise Refused(
                "La valeur résiduelle ne dépasse pas ce qui reste à amortir.",
                code="PLAN_INCOHERENT",
            )
        before = {"months": component.months, "residual": str(component.residual)}
        component.residual = residual
        if asset.in_service_on:
            last = last_month(component)
            start = shift(last, 1) if last else component.plan_from
            elapsed = months_between(first_of(asset.in_service_on), start) - 1
            left = months - elapsed
            if left < 1 and component.cost - residual > done:
                raise Refused(
                    f"{elapsed} mois sont déjà écoulés : donnez une durée totale plus longue.",
                    code="DUREE_INVALIDE",
                )
            component.plan_from, component.plan_months = start, max(left, 1)
            component.carried = done
        if not 1 <= months <= MAX_MONTHS:
            raise Refused(f"Donnez une durée de 1 à {MAX_MONTHS} mois.", code="DUREE_INVALIDE")
        component.months = months
        component.save()
        asset.version += 1
        asset.save()
        audit.record(
            "fixed_asset.plan",
            asset,
            before=before,
            after={
                "component": component.label,
                "months": months,
                "residual": str(residual),
                "reason": reason.strip(),
            },
        )
        common.changed()
    return asset


# Dotations.


def due(ledger, until, *, asset=None) -> list[tuple[AssetComponent, Decimal]]:
    """Ce qui manque à chaque composant en service pour atteindre son cumul à la fin du mois."""
    rows = AssetComponent.objects.filter(
        asset__ledger=ledger, asset__status=Status.IN_SERVICE, method=Method.LINEAR
    ).filter(plan_from__lte=until)
    if asset:
        rows = rows.filter(asset=asset)
    done = dict(
        Depreciation.objects.filter(component__in=rows, active=True)
        .values("component")
        .annotate(total=Sum("amount"))
        .values_list("component", "total")
    )
    found = []
    for component in rows.select_related("asset__department").order_by("asset__code", "position"):
        amount = (
            target(component, until, ledger.currency)
            - component.opening
            - done.get(component.pk, ZERO)
        )
        if amount > 0:
            found.append((component, amount))
    return found


def _grouped(found) -> list[dict]:
    """Une ligne par compte, établissement et service ; le détail reste dans les dotations."""
    debits, credits = {}, {}
    for component, amount in found:
        asset = component.asset
        for side, account_id in (
            (debits, component.charge_account_id),
            (credits, component.depreciation_account_id),
        ):
            key = (account_id, asset.establishment_id, asset.department_id)
            side[key] = side.get(key, ZERO) + amount
    return [
        {"account_id": account, "establishment_id": place, "department_id": service, side: amount}
        for side, cells in (("debit", debits), ("credit", credits))
        for (account, place, service), amount in cells.items()
    ]


def _month(ledger, period_id) -> Period:
    period = Period.objects.select_related("year").get(pk=period_id, year__ledger=ledger)
    if period.kind != Period.Kind.MONTH:
        raise Refused("Choisissez un mois.", code="PERIODE_ABSENTE")
    return period


def situation(ledger, period_id) -> dict:
    """Ce que le mois demande, et ce qui est déjà passé."""
    period = _month(ledger, period_id)
    waiting = due(ledger, period.ends_on) if period.status == Period.Status.OPEN else []
    made = (
        Depreciation.objects.filter(period=period, active=True)
        .select_related("component__asset", "entry__journal", "entry__year")
        .order_by("component__asset__code", "component__position")
    )
    return {"period": period, "waiting": waiting, "made": list(made)}


def _record(found, period, entry) -> None:
    for component, amount in found:
        Depreciation(component=component, period=period, amount=amount, entry=entry).save()


def run(ledger_id, period_id) -> Entry:
    """L'écriture de dotation du mois, avec les mois qui manquaient. Relancer n'ajoute que ce qui
    est nouveau."""
    with transaction.atomic():
        ledger = common.lock(ledger_id, active=True)
        period = _month(ledger, period_id)
        _open_day(ledger, period.ends_on)
        found = due(ledger, period.ends_on)
        if not found:
            raise Refused("Aucune dotation à passer pour ce mois.", code="RIEN_A_CONSTATER")
        entry = _post(
            ledger,
            day=period.ends_on,
            label=f"Dotations aux amortissements {period.starts_on:%m/%Y}",
            rows=_grouped(found),
        )
        _record(found, period, entry)
        audit.record(
            "fixed_asset.depreciate",
            period,
            after={"assets": len({c.asset_id for c, _ in found}), "total": str(entry.total)},
        )
        common.changed()
    return entry


def cancel_run(ledger_id, entry_id) -> None:
    """Retire une dotation encore en brouillard. Validée, elle se corrige comme une écriture."""
    with transaction.atomic():
        ledger = common.lock(ledger_id, active=True)
        entry = Entry.objects.get(pk=entry_id, ledger=ledger)
        rows = Depreciation.objects.filter(entry=entry)
        if not rows.exists():
            raise Refused("Cette écriture n'est pas une dotation.", code="DOTATION_ABSENTE")
        if entry.status not in Entry.DRAFTS:
            raise Refused(
                "Cette dotation est validée : annulez son écriture dans « Écritures ».",
                code="ECRITURE_IMMUABLE",
            )
        _unlocked(rows)
        audit.record("fixed_asset.depreciate_cancel", entry, before={"total": str(entry.total)})
        rows.delete()
        entries.discard(entry)
        common.changed()


def _unlocked(rows) -> None:
    """Une dotation se défait à rebours : rien de plus récent ne repose sur elle."""
    components = set(rows.values_list("component", flat=True))
    newest = max(rows.values_list("period__starts_on", flat=True))
    later = Depreciation.objects.filter(
        component__in=components, active=True, period__starts_on__gt=newest
    )
    if later.exists():
        raise Refused(
            "Des dotations plus récentes suivent celle-ci : défaites-les d'abord.",
            code="MOIS_SUIVANT_DOTE",
        )
    if gone := Asset.objects.filter(components__in=components, status=Status.DISPOSED).values_list(
        "code", flat=True
    ):
        raise Refused(
            f"{', '.join(sorted(set(gone))[:5])} : ce bien est sorti avec ces dotations. Annulez "
            "d'abord sa sortie.",
            code="BIEN_SORTI",
        )
    moved = AssetComponent.objects.filter(pk__in=components, plan_from__gt=newest)
    if code := moved.values_list("asset__code", flat=True).first():
        raise Refused(
            f"Le plan de {code} a changé après cette dotation : elle ne se défait plus.",
            code="PLAN_CHANGE",
        )


def before_correction(entry, exact) -> None:
    """Une écriture annulée libère ce qu'elle comptait : dotation, mise en service ou sortie."""
    rows = Depreciation.objects.filter(entry=entry, active=True)
    sold = Asset.objects.filter(exit_entry=entry).first()
    moved = Asset.objects.filter(service_entry=entry).first()
    if not (rows or sold or moved):
        used = AssetCost.objects.filter(line__entry=entry).select_related("asset").first()
        if used:
            raise Refused(
                f"L'immobilisation {used.asset.code} reprend cette écriture : corrigez d'abord sa "
                "fiche.",
                code="BIEN_LIE",
            )
        return
    if exact:
        raise Refused(
            "Cette écriture se calcule depuis les immobilisations : annulez-la, puis recommencez "
            "là-bas.",
            code="ECRITURE_CALCULEE",
        )
    if rows:
        _unlocked(rows)
        for row in rows:
            row.active = False
            row.save()
    if sold:
        _back(sold)
    if moved:
        if Depreciation.objects.filter(component__asset=moved, active=True).exists():
            raise Refused("Ce bien a déjà des dotations : annulez-les d'abord.", code="BIEN_AMORTI")
        _unserve(moved, entry)


def _unserve(asset, entry) -> None:
    asset.account_id = entry.lines.get(credit__gt=0).account_id
    asset.service_entry, asset.in_service_on = None, None
    asset.status = Status.PENDING
    asset.version += 1
    asset.save()
    for component in asset.components.all():
        component.plan_from = component.plan_months = None
        component.save()


# Sortie.


def exit_accounts(ledger, asset) -> dict:
    """Comptes proposés pour la sortie ; le comptable les change."""
    from .inventory import default_account

    intangible = asset.account.number.startswith("21")
    value = "811/81" if intangible else "812/81"
    income = "821/82" if intangible else "822/82"
    return {
        "value": default_account(ledger, value),
        "income": default_account(ledger, income),
        "receivable": default_account(ledger, "485/48"),
        "current_value": default_account(ledger, "654"),
        "current_income": default_account(ledger, "754"),
        "current_receivable": default_account(ledger, "414"),
    }


def exit_month(day) -> datetime.date:
    """Dernier mois amorti : celui de la sortie seulement s'il est fini."""
    return first_of(day) if day == end_of(day) else shift(day, -1)


def preview_exit(ledger, asset, day) -> dict:
    """Ce que la sortie passerait : dotation complémentaire, cumul et valeur nette."""
    more = ZERO
    if asset.in_service_on:
        more = sum((amount for _, amount in due(ledger, exit_month(day), asset=asset)), ZERO)
    done = sum((c.opening + booked(c) for c in asset.components.all()), ZERO)
    return {
        "complement": more,
        "depreciated": done + more,
        "net": asset.cost - done - more,
        **exit_accounts(ledger, asset),
    }


def dispose(
    ledger_id,
    asset_id,
    *,
    kind,
    day,
    reason,
    value_account_id,
    price=None,
    income_account_id=None,
    receivable_account_id=None,
    third_party_id=None,
    expected_version,
) -> Asset:
    """Sort le bien : dotation jusqu'à la sortie, valeur nette en charge, prix hors taxe en
    produit. La taxe d'une vente se compte avec sa facture."""
    price = price or ZERO
    if not reason.strip():
        raise Refused("Dites pourquoi ce bien sort.", code="MOTIF_OBLIGATOIRE")
    if price < 0 or (kind == Exit.SCRAP and price):
        raise Refused("Une mise au rebut n'a pas de prix de vente.", code="MONTANT_INVALIDE")
    with transaction.atomic():
        ledger = common.lock(ledger_id, active=True)
        asset = _locked(ledger, asset_id, expected_version)
        not_disposed(asset)
        if day > periods.today() or day < (asset.in_service_on or asset.acquired_on):
            raise Refused(
                "La sortie suit la mise en service et ne se date pas à venir.",
                code="DATE_INVALIDE",
            )
        if any(
            component.opening + booked(component)
            > target(component, exit_month(day), ledger.currency)
            for component in asset.components.all()
        ):
            raise Refused(
                "Des dotations sont déjà passées après cette date : annulez-les d'abord.",
                code="MOIS_SUIVANT_DOTE",
            )
        _open_day(ledger, day)
        name = f"{asset.code} {asset.label}"
        if asset.in_service_on:
            found = due(ledger, exit_month(day), asset=asset)
            if found:
                entry = _post(
                    ledger,
                    day=day,
                    label=f"Dotation à la sortie {name}"[:200],
                    number=asset.code,
                    rows=_grouped(found),
                )
                month = Period.objects.get(
                    year__ledger=ledger,
                    kind=Period.Kind.MONTH,
                    starts_on__lte=day,
                    ends_on__gte=day,
                )
                _record(found, month, entry)
        rows, done = [], ZERO
        value = _account(ledger, value_account_id, ("81", "654"), "la valeur nette")
        for component in asset.components.all():
            amount = component.opening + booked(component)
            if amount:
                done += amount
                rows += _pair(asset, component.depreciation_account_id, asset.account_id, amount)
        if net := asset.cost - done:
            rows += _pair(asset, value.pk, asset.account_id, net)
        if price:
            income = _account(ledger, income_account_id, ("82", "754"), "le prix de vente")
            sale = _pair(asset, receivable_account_id, income.pk, price)
            sale[0]["third_party_id"] = third_party_id
            rows += sale
        asset.exit_entry = _post(
            ledger,
            day=day,
            label=f"{'Cession' if kind == Exit.SALE else 'Mise au rebut'} {name}"[:200],
            number=asset.code,
            rows=rows,
        )
        asset.exit_kind, asset.exit_on = kind, day
        asset.exit_price, asset.exit_reason = price if kind == Exit.SALE else None, reason.strip()
        asset.status = Status.DISPOSED
        asset.version += 1
        asset.save()
        audit.record(
            "fixed_asset.dispose",
            asset,
            after={
                "kind": kind,
                "day": day.isoformat(),
                "net": str(net),
                "price": str(price),
                "reason": asset.exit_reason,
            },
        )
        common.changed()
    return asset


def _back(asset) -> None:
    asset.status = Status.IN_SERVICE if asset.in_service_on else Status.PENDING
    asset.exit_kind, asset.exit_on, asset.exit_price = "", None, None
    asset.exit_reason, asset.exit_entry = "", None
    asset.version += 1
    asset.save()


def cancel_exit(ledger_id, asset_id, *, expected_version) -> Asset:
    """Tant que l'écriture de sortie est en brouillard. La dotation complémentaire reste due."""
    with transaction.atomic():
        ledger = common.lock(ledger_id, active=True)
        asset = _locked(ledger, asset_id, expected_version)
        entry = asset.exit_entry
        if entry is None:
            raise Refused("Ce bien n'est pas sorti.", code="BIEN_NON_SORTI")
        if entry.status not in Entry.DRAFTS:
            raise Refused(
                "L'écriture de sortie est validée : annulez-la dans « Écritures ».",
                code="ECRITURE_IMMUABLE",
            )
        _back(asset)
        entries.discard(entry)
        audit.record("fixed_asset.dispose_cancel", asset)
        common.changed()
    return asset
