"""Éléments variables de paie : contenu, clôture, régularisations, verrous et export (section 7)."""

import csv
import datetime
import io
import zipfile
from decimal import Decimal

import pytest
from django.db import IntegrityError, transaction

from apps.core.models import AuditLog, DomainEvent, Notification, StoredFile
from apps.core.services import rights
from apps.hr import manifest
from apps.hr.models import (
    LeaveMovement,
    PayrollEntry,
    PayrollExport,
    PayrollItem,
    PayrollPeriod,
    TimesheetDay,
)
from apps.hr.services import (
    absences,
    accounts,
    bank,
    common,
    contracts,
    leave_counters,
    leaves,
    payroll,
    payroll_entries,
    payroll_export,
    timesheets,
)

from .conftest import acting
from .test_clock import DAY, MONDAY, Desk
from .test_employees import refused
from .test_hours import profile, rule, work  # noqa: F401
from .test_planning import sign

pytestmark = pytest.mark.django_db
D = datetime.date
JUNE, JUNE_END, JULY_END = D(2026, 6, 1), D(2026, 6, 30), D(2026, 7, 31)
PDF = b"%PDF-1.4 essai"


class Pay(Desk):
    """Raccourcis de la paie, au nom de la responsable RH."""

    def __init__(self, site):
        super().__init__(site)
        self.entity = site.tenant.entity.pk
        self.head, self.boss = (rights.for_membership(m.pk) for m in (site.head, site.boss))

    def start(self, ends_on=JUNE_END, starts_on=JUNE):
        return payroll.start(self.entity, starts_on=starts_on, ends_on=ends_on)

    def close(self, period):
        with acting(self.site.head):
            period.refresh_from_db()
            if period.status == "ouverte":
                period = payroll.review(self.entity, period.pk, expected_version=period.version)
            return payroll.close(self.entity, period.pk, expected_version=period.version)

    def leave(self, first, last=None, code="maladie", who=None):
        with acting(self.site.head):
            row = leaves.enter(
                self.head,
                employee_id=(who or self.paul).pk,
                type_id=absences.types().get(code=code).pk,
                starts_on=first,
                ends_on=last or first,
            )
        for member, held in ((self.site.head, self.head), (self.site.boss, self.boss)):
            if row.status == "soumise":
                with acting(member):
                    row = leaves.approve(held, row.pk, expected_version=row.version)
        return row

    def rubric(self, name="Prime de service", kind="prime"):
        return payroll_entries.add_rubric(name=name, kind=kind)

    def propose(self, amount="50", rubric=None, who=None, by="head", **values):
        values = {"starts_on": D(2026, 6, 15), "currency": "usd", "note": "Essai", **values}
        member = getattr(self.site, by)
        with acting(member):
            return payroll_entries.propose(
                rights.for_membership(member.pk),
                self.entity,
                self.site.pk,
                employee_id=(who or self.paul).pk,
                rubric_id=(rubric or self.rubric()).pk,
                amount=Decimal(amount),
                **values,
            )

    def agree(self, row, accepted=True, **values):
        with acting(self.site.boss):
            return payroll_entries.decide(
                self.boss,
                self.entity,
                row.pk,
                expected_version=row.version,
                accepted=accepted,
                **values,
            )

    def given(self, *args, **values):
        return self.agree(self.propose(*args, **values))

    def cancel(self, row):
        with acting(self.site.head):
            return payroll_entries.cancel(
                self.head, self.entity, row.pk, expected_version=row.version, reason="Erreur"
            )


@pytest.fixture
def desk(site):
    return Pay(site)


def shown(period, who=None):
    """{élément : total} d'une personne."""
    found = {}
    for item in payroll.content(period).items:
        if who is None or item.employee_id == who.pk:
            found[item.element] = found.get(item.element, 0) + item.value
    return found


def left_behind(period):
    alerts = {a["code"]: a["detail"] for a in payroll.content(period).alerts}
    return alerts.get("JOURNEES_ANCIENNES")


# Périodes.


def test_periods_follow_each_other_one_at_a_time(desk):
    refused("PERIODE_INVALIDE", desk.start, starts_on=None)
    refused("PERIODE_INVALIDE", desk.start, ends_on=D(2026, 5, 1))
    refused("PERIODE_INVALIDE", desk.start, ends_on=D(2026, 9, 1))
    first = desk.start()
    refused("PERIODE_EN_COURS", desk.start, ends_on=JULY_END, starts_on=None)
    desk.close(first)
    refused("PERIODE_INVALIDE", desk.start, ends_on=JULY_END, starts_on=D(2026, 7, 2))
    second = desk.start(JULY_END, None)
    assert (second.number, second.starts_on) == (2, D(2026, 7, 1))


def test_the_base_refuses_overlaps_and_changes_after_closing(desk):
    period = desk.start()
    values = {"legal_entity_id": desk.entity, "status": "cloturee"}
    with pytest.raises(IntegrityError), transaction.atomic():
        PayrollPeriod.objects.create(number=2, starts_on=JUNE_END, ends_on=JULY_END, **values)
    desk.given()
    desk.close(period)
    rows = PayrollPeriod.objects.filter(pk=period.pk)
    for act in (
        lambda: rows.update(status="ouverte"),
        lambda: rows.update(ends_on=D(2026, 6, 29)),
        rows.delete,
        lambda: PayrollItem.objects.update(value=1),
        PayrollItem.objects.all().delete,
        lambda: PayrollEntry.objects.update(amount=1),
    ):
        with pytest.raises(IntegrityError), transaction.atomic():
            act()


def test_a_period_is_checked_after_its_end_and_may_be_given_back(desk):
    today = common.today()
    period = desk.start(today, today)
    refused("PERIODE_EN_COURS", payroll.review, desk.entity, period.pk, expected_version=1)
    PayrollPeriod.objects.filter(pk=period.pk).update(starts_on=JUNE, ends_on=JUNE_END)
    refused("PERIODE_EN_COURS", payroll.close, desk.entity, period.pk, expected_version=1)
    payroll.review(desk.entity, period.pk, expected_version=1)
    assert manifest.blockers(desk.site.pk) == ["période de paie du 01/06/2026 en contrôle"]
    row = payroll.reopen(desk.entity, period.pk, expected_version=2)
    assert (row.status, manifest.blockers(desk.site.pk)) == ("ouverte", [])
    refused("PERIODE_EN_COURS", payroll.reopen, desk.entity, period.pk, expected_version=3)


# Heures.


def test_hours_go_out_as_minutes_with_their_origin(desk, profile):  # noqa: F811
    period = desk.start()
    for index in range(6):
        work(desk, "07:00", "16:00", MONDAY + index * DAY)
    assert shown(period, desk.marie) == {
        "heures_normales": 45 * 60,
        "heures_sup_1": 6 * 60,
        "heures_sup_2": 3 * 60,
    }
    closed = desk.close(period)
    rows = closed.items.filter(element="heures_normales")
    assert set(rows.values_list("source", flat=True)) == {"feuille"}
    assert set(rows.values_list("source_ref", flat=True)) <= set(
        TimesheetDay.objects.values_list("pk", flat=True)
    )


def test_a_week_cut_in_two_pays_its_overtime_where_it_ends(desk, profile):  # noqa: F811
    """15.1 : la semaine du 29 juin finit en juillet."""
    monday = D(2026, 6, 29)
    period = desk.start()
    for index in range(6):
        work(desk, "07:00", "16:00", monday + index * DAY)
    assert shown(period, desk.marie) == {"heures_normales": 18 * 60}
    desk.close(period)
    july = desk.start(JULY_END, None)
    assert shown(july, desk.marie) == {
        "heures_normales": 27 * 60,
        "heures_sup_1": 6 * 60,
        "heures_sup_2": 3 * 60,
    }


def test_a_night_counts_the_day_it_starts(desk, profile):  # noqa: F811
    period = desk.start()
    desk.shift("22:00", "+06:00", JUNE_END)
    desk.punch("a22:00", "d+06:00", day=JUNE_END)
    desk.validate(day=JUNE_END)
    # Prestée le 30 juin, elle reste entière dans la période de juin.
    assert shown(period, desk.marie)["heures_normales"] == 8 * 60


def test_hours_without_a_rule_block_the_closing(desk):
    period = desk.start()
    work(desk, "07:00", "15:00")
    assert payroll.content(period).rules
    refused("PROFIL_SOCIAL_MANQUANT", desk.close, period)


# Ce qui manque.


def test_closing_waits_for_everything_unless_excused(desk, profile):  # noqa: F811
    period = desk.start()
    desk.shift("08:00", "16:00")
    desk.shift("08:00", "16:00", MONDAY + DAY)
    desk.punch("a08:00", day=MONDAY + DAY)
    work(desk, "08:00", "16:00", MONDAY + 2 * DAY)
    day = {"department_id": desk.site.floors.pk, "day": MONDAY + 2 * DAY}
    with acting(desk.member):
        timesheets.dispute(desk.marie, note="Non", **day)
    with acting(desk.site.head):
        leaves.enter(
            desk.head,
            employee_id=desk.paul.pk,
            type_id=absences.types().get(code="maladie").pk,
            starts_on=MONDAY,
            ends_on=MONDAY,
        )
    desk.propose()
    found = payroll.content(period).missing
    assert [(m["employee"].first_name, m["code"]) for m in found] == [
        ("Marie", "FEUILLE_NON_VALIDEE"),
        ("Marie", "POINTAGE_INCOMPLET"),
        ("Marie", "JOURNEE_CONTESTEE"),
        ("Paul", "DEMANDE_EN_ATTENTE"),
        ("Paul", "MONTANT_EN_ATTENTE"),
    ]
    message = refused("PERIODE_INCOMPLETE", desk.close, period)
    assert "Marie" in message and "Paul" in message
    for who in (desk.marie, desk.paul):
        payroll.waive(desk.head, desk.entity, period.pk, employee_id=who.pk, reason="Vu avec elle")
    payroll.waive(desk.head, desk.entity, period.pk, employee_id=desk.paul.pk, reason="")
    refused("PERIODE_INCOMPLETE", desk.close, period)
    payroll.waive(desk.head, desk.entity, period.pk, employee_id=desk.paul.pk, reason="Vu")
    assert desk.close(period).status == "cloturee"
    assert AuditLog.objects.filter(action="payroll_period.waive").count() == 3
    # Validée ensuite, la journée part avec la période suivante.
    july = desk.start(JULY_END, None)
    assert shown(july) == {}
    assert left_behind(july) == "3"  # Même celles que personne n'a ouvertes.
    desk.act("as_planned", by="head", reason="Présente")
    desk.validate(by="head")
    assert left_behind(july) == "2"
    item = payroll.content(july).items[0]
    assert (item.element, item.value, item.fact_period.pk) == ("heures_normales", 480, period.pk)


def test_nobody_excuses_their_own_hours(desk):
    period = desk.start()
    held = rights.for_membership(desk.member.pk)
    values = {"employee_id": desk.marie.pk, "reason": "Moi"}
    refused("AUTO_VALIDATION_INTERDITE", payroll.waive, held, desk.entity, period.pk, **values)


def test_an_absence_found_without_a_request_is_only_an_alert(desk, profile):  # noqa: F811
    period = desk.start()
    desk.shift("08:00", "16:00")
    desk.validate()

    def alerts():
        return [a["code"] for a in payroll.content(period).alerts]

    assert "ABSENCE_SANS_DEMANDE" in alerts()
    desk.leave(MONDAY, code="non_justifiee", who=desk.marie)
    assert "ABSENCE_SANS_DEMANDE" not in alerts()


# Verrous.


def test_the_chief_stops_at_the_review_and_hr_goes_on(desk, profile):  # noqa: F811
    period = desk.start()
    desk.shift("08:00", "16:00")
    desk.punch("a08:00", "d16:00")
    row = payroll.review(desk.entity, period.pk, expected_version=1)
    refused("PERIODE_EN_CONTROLE", desk.validate)
    refused("PERIODE_EN_CONTROLE", desk.act, "decide", break_minutes=10, note="x")
    desk.validate(by="head")
    payroll.close(desk.entity, period.pk, expected_version=row.version)
    refused("PERIODE_CLOTUREE", desk.act, "decide", break_minutes=10, note="x")
    with acting(desk.member):
        refused(
            "PERIODE_CLOTUREE",
            timesheets.dispute,
            desk.marie,
            department_id=desk.site.floors.pk,
            day=MONDAY,
            note="Non",
        )
    chief = rights.for_membership(desk.site.chief.pk)
    with acting(desk.site.chief):
        refused(
            "PERIODE_CLOTUREE",
            leaves.enter,
            chief,
            employee_id=desk.paul.pk,
            type_id=absences.types().get(code="non_justifiee").pk,
            starts_on=MONDAY,
            ends_on=MONDAY,
        )


def test_an_amendment_never_reaches_a_closed_period(desk):
    contract = sign(desk.site, desk.marie, starts_on=JUNE)
    period = desk.start()
    values = {"position_id": desk.site.maid.pk, "reason": "Horaires", "weekly_hours": Decimal(40)}

    def amend(day):
        contract.refresh_from_db()
        return contracts.amend(
            contract.pk, expected_version=contract.version, effective_on=day, **values
        )

    amend(D(2026, 6, 20))
    desk.close(period)
    refused("PERIODE_CLOTUREE", amend, D(2026, 6, 25))
    contract.refresh_from_db()
    refused(
        "PERIODE_CLOTUREE",
        contracts.sign_amendment,
        contract.pk,
        expected_version=contract.version,
        signed_on=common.today(),
    )
    assert amend(D(2026, 7, 1)).effective_on == D(2026, 7, 1)


# Régularisations.


def test_a_corrected_day_sends_the_difference_only(desk, profile):  # noqa: F811
    june = desk.start()
    work(desk, "08:00", "16:00")
    desk.close(june)
    july = desk.start(JULY_END, None)
    assert shown(july) == {}
    desk.act("decide", by="head", break_minutes=60, note="Pause oubliée")
    # Rouverte mais pas encore validée : ce qui est transmis reste.
    assert shown(july) == {}
    assert "JOURNEES_ANCIENNES" in [a["code"] for a in payroll.content(july).alerts]
    desk.validate(by="head")
    assert shown(july) == {"heures_normales": -60}
    desk.close(july)
    assert shown(desk.start(D(2026, 8, 31), None)) == {}
    assert sum(PayrollItem.objects.values_list("value", flat=True)) == 420


def test_an_illness_declared_late_is_regularised(desk):
    """Scénario d'acceptation : clôturer, exporter, puis déclarer une maladie de juin."""
    june = desk.start()
    desk.close(june)
    exported(desk, june)
    row = desk.leave(D(2026, 6, 29), D(2026, 7, 2))
    july = desk.start(JULY_END, None)
    found = {(i.fact_period.number, i.value) for i in payroll.content(july).items}
    assert found == {(1, 2), (2, 2)}
    desk.close(july)
    with acting(desk.site.head):
        row.refresh_from_db()
        leaves.cancel(desk.head, row.pk, expected_version=row.version)
    august = desk.start(D(2026, 8, 31), None)
    assert shown(august) == {"absence_maladie": -4}


def test_a_changed_rule_is_read_again_for_closed_weeks(desk, profile):  # noqa: F811
    june = desk.start()
    for index in range(5):
        work(desk, "07:00", "16:00", MONDAY + index * DAY)
    desk.close(june)
    july = desk.start(JULY_END, None)
    absences.add_holiday(day=MONDAY, name="Fête")
    assert shown(july) == {"heures_normales": -540, "heures_feriees": 540}


# Absences et contrats.


def test_counted_days_split_between_periods_keep_their_total(desk):
    rule("leave_days_per_week", 6)
    leave_counters.adjust(
        desk.paul.pk,
        counter="conge_annuel",
        kind="reprise",
        days=Decimal(20),
        effective_on=JUNE,
        reason="Reprise",
    )
    june = desk.start()
    row = desk.leave(D(2026, 6, 25), D(2026, 7, 8), code="conge_annuel")
    assert row.days == 12
    assert shown(june) == {"absence_conge_annuel": 5}
    desk.close(june)
    assert shown(desk.start(JULY_END, None)) == {"absence_conge_annuel": 7}


def test_arrivals_departures_and_the_leave_balance(desk):
    contract = sign(desk.site, desk.marie, starts_on=D(2026, 6, 3))
    leave_counters.adjust(
        desk.marie.pk,
        counter="conge_annuel",
        kind="reprise",
        days=Decimal("4.5"),
        effective_on=D(2026, 6, 3),
        reason="Reprise",
    )
    june = desk.start()
    assert shown(june) == {"contrat_entree": 1}
    contract.refresh_from_db()
    contracts.terminate(
        contract.pk,
        expected_version=contract.version,
        ended_on=D(2026, 6, 26),
        end_reason="demission",
    )
    assert shown(june) == {
        "contrat_entree": 1,
        "contrat_depart": 1,
        "solde_conge_annuel": Decimal("4.5"),
    }
    desk.close(june)
    settled = LeaveMovement.objects.get(kind="solde_depart")
    assert settled.days == Decimal("-4.5")
    assert leave_counters.balance(desk.marie.pk, "conge_annuel")["available"] == 0
    assert shown(desk.start(JULY_END, None)) == {}


def test_a_negative_balance_is_only_reported(desk):
    contract = sign(desk.site, desk.marie, starts_on=JUNE)
    leave_counters.adjust(
        desk.marie.pk,
        counter="conge_annuel",
        kind="reprise",
        days=Decimal(-2),
        effective_on=JUNE,
        reason="Reprise",
    )
    june = desk.start()
    contract.refresh_from_db()
    contracts.terminate(
        contract.pk, expected_version=contract.version, ended_on=JUNE_END, end_reason="demission"
    )
    content = payroll.content(june)
    assert "SOLDE_NEGATIF" in [a["code"] for a in content.alerts]
    assert "solde_conge_annuel" not in shown(june)


# Montants saisis.


def test_the_author_never_approves_and_nobody_acts_for_oneself(desk):
    row = desk.propose()
    assert desk.told("pay_asked", desk.site.boss) == 1
    with acting(desk.site.head):
        refused(
            "APPROBATION_PROPRE",
            payroll_entries.decide,
            desk.site.rights,
            desk.entity,
            row.pk,
            expected_version=1,
            accepted=True,
        )
    refused("MOTIF_REQUIS", desk.agree, row, accepted=False)
    assert desk.agree(row, accepted=False, answer="Non prévu").status == "refusee"
    assert desk.told("pay_refused", desk.site.head) == 1
    refused("DEMANDE_CLOSE", desk.agree, PayrollEntry.objects.get(pk=row.pk))
    accounts.link(desk.paul.pk, expected_version=1, membership_id=desk.site.boss.pk)
    refused("APPROBATION_PROPRE", desk.agree, desk.propose(rubric=row.rubric))
    # Ni le montant ni la devise dans le journal.
    assert "50" not in [
        str(v)
        for log in AuditLog.objects.filter(action__startswith="payroll_item.")
        for v in (log.after or {}).values()
    ]


def test_a_deduction_needs_its_document_and_the_amount_is_checked(desk):
    cut = desk.rubric("Casse", "retenue")
    refused("PIECE_REQUISE", desk.propose, rubric=cut)
    assert desk.propose(rubric=cut, content=PDF).file is not None
    bonus = desk.rubric()
    refused("DEVISE_INCONNUE", desk.propose, rubric=bonus, currency="zzz")
    refused("MONTANT_INVALIDE", desk.propose, "0", rubric=bonus)
    refused("PERIODE_INVALIDE", desk.propose, rubric=bonus, ends_on=JULY_END)
    refused("CODE_EXISTANT", desk.rubric, "PRIME DE SERVICE")
    sign(desk.site, desk.paul, starts_on=D(2026, 6, 20))
    refused("CONTRAT_INACTIF", desk.propose, rubric=bonus)


def test_a_repeated_amount_stops_and_a_sent_one_comes_back(desk):
    row = desk.given(repeats=True)
    june, element = desk.start(), f"rubrique_{row.rubric_id}"
    assert shown(june) == {element: 50}
    desk.close(june)
    july = desk.start(JULY_END, None)
    assert shown(july) == {element: 50}
    with acting(desk.site.head):
        row = payroll_entries.stop(
            desk.head, desk.entity, row.pk, expected_version=row.version, ends_on=JUNE_END
        )
    assert shown(july) == {}
    desk.cancel(row)
    assert shown(july) == {element: -50}


def test_an_old_amount_leaves_with_the_first_period(desk):
    row = desk.given(starts_on=D(2026, 5, 20))
    assert shown(desk.start()) == {f"rubrique_{row.rubric_id}": 50}


# Clôture.


def test_closing_freezes_publishes_and_happens_once(desk):
    row = desk.given()
    june = desk.start()
    closed = desk.close(june)
    refused("PERIODE_CLOTUREE", payroll.close, desk.entity, june.pk, expected_version=3)
    event = DomainEvent.objects.get(kind="hr.payroll_period_closed")
    assert set(event.payload) == {"period_id", "legal_entity_id", "starts_on", "ends_on"}
    desk.cancel(row)
    assert shown(closed) == {f"rubrique_{row.rubric_id}": 50}


def test_everyone_is_warned_once_three_days_before(desk, monkeypatch):
    desk.start()
    monkeypatch.setattr(common, "today", lambda: D(2026, 6, 26))
    assert payroll.warn() == 0
    monkeypatch.setattr(common, "today", lambda: D(2026, 6, 27))
    assert (payroll.warn(), payroll.warn()) == (1, 0)
    assert desk.told("payroll_ending", desk.site.head) == 1
    assert desk.told("payroll_ending", desk.site.chief) == 1
    assert desk.told("payroll_ending", desk.member) == 0


# Export.


def exported(desk, period, **values):
    values = {"reason": "Paie de juin", "format": "csv", "layout": "lignes", **values}
    with acting(desk.site.head):
        return payroll_export.export(desk.entity, period.pk, **values)


def lines(row):
    text = payroll_export.opened(row).decode("utf-8-sig")
    return list(csv.DictReader(io.StringIO(text), delimiter=";"))


def test_the_export_is_numbered_repeatable_and_expires(desk, profile):  # noqa: F811
    june = desk.start()
    work(desk, "08:00", "15:30")
    bonus = desk.given()
    payroll_export.set_codes(
        desk.entity,
        [
            {"element": "heures_normales", "code": "H100"},
            {"element": f"rubrique_{bonus.rubric_id}", "code": "P10"},
        ],
    )
    refused("PERIODE_EN_COURS", exported, desk, june)
    desk.close(june)
    refused("MOTIF_REQUIS", exported, desk, june, reason=" ")
    first, second = exported(desk, june), exported(desk, june)
    assert (first.number, second.number, first.sha256) == (1, 2, second.sha256)
    june.refresh_from_db()
    assert june.status == "exportee"
    rows = {row["Code"]: row for row in lines(first)}
    assert (rows["H100"]["Quantité"], rows["H100"]["Unité"]) == ("7,50", "heures")
    assert rows["H100"]["Origine"] == "1 journée, 08/06/2026"
    assert (rows["P10"]["Montant"], rows["P10"]["Devise"]) == ("50,00", "USD")
    with pytest.raises(IntegrityError), transaction.atomic():
        PayrollExport.objects.filter(pk=first.pk).update(sha256="x")
    assert payroll_export.expire() == 0


def test_an_expired_file_leaves_its_trace(desk, monkeypatch):
    june = desk.start()
    desk.close(june)
    row = exported(desk, june)
    stored, later = row.file_id, payroll_export.timezone.now() + datetime.timedelta(days=31)
    monkeypatch.setattr(payroll_export.timezone, "now", lambda: later)
    assert (payroll_export.expire(), payroll_export.expire()) == (1, 0)
    row = PayrollExport.objects.get(pk=row.pk)
    assert row.sha256 and not StoredFile.objects.filter(pk=stored).exists()
    refused("FICHIER_EXPIRE", payroll_export.opened, row)


def test_columns_regularisations_and_the_sheet(desk):
    june = desk.start()
    desk.close(june)
    desk.leave(D(2026, 6, 29), D(2026, 7, 2))
    july = desk.start(JULY_END, None)
    bonus = desk.given(starts_on=D(2026, 7, 5))
    desk.close(july)
    (row,) = lines(exported(desk, july, layout="colonnes"))
    name = absences.types().get(code="maladie").name
    assert (row[name], row[f"{name} – régularisation"]) == ("2,00", "2,00")
    assert row[f"{bonus.rubric} (USD)"] == "50,00"
    late = [r for r in lines(exported(desk, july)) if r["Régularisation"]]
    assert [r["Régularisation"] for r in late] == ["Période du 01/06/2026 au 30/06/2026"]
    book = payroll_export.opened(exported(desk, july, format="xlsx"))
    assert zipfile.ZipFile(io.BytesIO(book)).testzip() is None


def test_salary_and_account_only_on_request_and_logged(desk):
    pay = {"amount": Decimal("450.00"), "currency": "usd", "frequency": "mois"}
    sign(desk.site, desk.paul, starts_on=JUNE, salary=pay)
    row = bank.propose(
        desk.paul.pk, kind="banque", holder="Paul", institution="Banque", account="123456789"
    )
    with acting(desk.site.boss):
        bank.decide(row.pk, accepted=True)
    june = desk.start()
    desk.close(june)
    plain = lines(exported(desk, june))[0]
    assert "Salaire de base" not in plain and "Compte" not in plain
    full = lines(exported(desk, june, with_salary=True, with_bank=True))[0]
    assert (full["Salaire de base"], full["Compte"]) == ("450,00", "123456789")
    actions = set(AuditLog.objects.values_list("action", flat=True))
    assert {"employment_contract.view_salary", "employee.view_bank"} <= actions
    log = AuditLog.objects.filter(action="payroll_period.export").latest("created_at")
    assert log.after["with_salary"] and "450" not in str(log.after)


def test_codes_are_kept_per_element(desk):
    refused(
        "ELEMENT_INCONNU",
        payroll_export.set_codes,
        desk.entity,
        [{"element": "inconnu", "code": "X"}],
    )
    payroll_export.set_codes(desk.entity, [{"element": "heures_nuit", "code": " N1 "}])
    codes = {r["element"]: r["code"] for r in payroll_export.elements(desk.entity)}
    assert codes["heures_nuit"] == "N1"
    desk.given()
    alerts = payroll.content(desk.start()).alerts
    assert ("SANS_CODE", "Prime de service") in [(a["code"], a["detail"]) for a in alerts]
    payroll_export.set_codes(desk.entity, [{"element": "heures_nuit", "code": ""}])
    assert not any(r["code"] for r in payroll_export.elements(desk.entity))


# Accès.


def test_the_whole_path_through_the_api(desk, api):
    head, boss, chief = desk.site.head, desk.site.boss, desk.site.chief
    for path in ("payroll-periods", "payroll-items", "payroll-codes"):
        api(chief, "get", path, status=403)
    api(boss, "get", "payroll-periods", status=403)
    body = {"starts_on": "2026-06-01", "ends_on": "2026-06-30"}
    period = api(head, "post", "payroll-periods", body, 201)
    base = f"payroll-periods/{period['id']}"
    rubric = api(head, "post", "payroll-rubrics", {"name": "Prime", "kind": "prime"}, 201)
    options = api(head, "get", "payroll-items/options")
    assert [r["name"] for r in options["rubrics"]] == ["Prime"]
    entry = api(
        head,
        "post",
        "payroll-items",
        {
            "employee_id": str(desk.paul.pk),
            "rubric_id": rubric["id"],
            "amount": "25.50",
            "currency": "USD",
            "starts_on": "2026-06-10",
            "note": "Service",
        },
        201,
    )
    assert (entry["can_decide"], entry["can_change"]) == (False, True)
    (listed,) = api(boss, "get", "payroll-items?status=proposee")["results"]
    assert (listed["can_decide"], listed["can_change"]) == (True, False)
    decide = f"payroll-items/{entry['id']}/decide"
    api(head, "post", decide, {"version": 1, "accepted": True}, 403)
    api(boss, "post", decide, {"version": 1, "accepted": True})
    detail = api(head, "get", base)
    (person,) = detail["people"]
    assert (person["lines"][0]["total"], person["lines"][0]["previous"]) == ("25.50", "0.00")
    assert detail["missing_items"] == []
    api(head, "post", f"{base}/review", {"version": 1})
    api(head, "post", f"{base}/close", {"version": 1}, 409)
    api(head, "post", f"{base}/close", {"version": 2})
    (item,) = api(head, "get", f"{base}/items?employee={desk.paul.pk}")
    assert (item["source"], item["fact_starts_on"]) == ("saisie", None)
    ask = {"reason": "Paie", "file_format": "xlsx", "file_layout": "colonnes"}
    api(head, "post", f"{base}/export", {**ask, "with_bank": True}, 403)
    made = api(head, "post", f"{base}/export", {**ask, "with_salary": True}, 201)
    assert (made["number"], made["available"]) == (1, True)
    file = api(head, "get", f"payroll-exports/{made['id']}/file")
    assert file["Content-Disposition"].endswith('.xlsx"') and file.content[:2] == b"PK"
    api(boss, "get", f"payroll-exports/{made['id']}/file", status=403)


def test_a_company_with_two_places_needs_the_right_in_both(desk, elsewhere, api):
    local = desk.site.person("lena", "responsable_rh", [desk.site.pk])
    api(local, "get", "payroll-periods", status=403)
    api(desk.site.head, "get", "payroll-periods")


def test_no_reminder_carries_an_amount_or_a_reason(desk):
    desk.given()
    for row in Notification.objects.filter(kind__startswith="employee.pay"):
        assert row.params == {}
