"""Acomptes, confirmation, annulation, compte et facture (9.3 à 10.6 et 16.3)."""

import datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from django.db import DatabaseError, transaction

from apps.core.models import AuditLog, DomainEvent, Notification
from apps.core.services import domain_events, modules, outgoing, parameters
from apps.events.models import Booking, Instalment
from apps.events.services import account, bookings, deposits, offers, options, outcome, quotes
from apps.events.services import slots as lines
from apps.socle.services import customers, invoices, money, payments

from .conftest import DAY
from .test_occupancy import refused
from .test_quotes import TERMS, accept, line, sale, send, write  # noqa: F401 (fixture)

pytestmark = pytest.mark.django_db
D = Decimal
Status = Booking.Status


def feast(house, *extra, **values):
    """Le dîner des spécifications (10.5) : 2 700 hors taxe pour 80 personnes, 3 132 taxes
    comprises."""
    rows = [
        line("Salle", 500),
        line("Menu", 25, family="restauration", per_person=True),
        line("Matériel", 200, family="materiel"),
        *extra,
    ]
    write(house, house.quote, *rows, **values)
    send(house, house.quote)
    return accept(house.quote)


def pay(house, amount, *, booking=None, customer=None, currency="USD", kind="mobile_money", **more):
    if not hasattr(house, "methods"):
        house.methods = {}
    method = house.methods.get((kind, currency))
    if method is None:
        method = house.methods[kind, currency] = payments.add_method(
            establishment_id=house.pk,
            code=f"{kind[:4]}{currency}".upper(),
            name=f"{kind} {currency}",
            kind=kind,
            currency=currency,
            needs_validation=kind == "cheque",
        )
    payment, _ = payments.record(
        establishment_id=house.pk,
        customer_id=(customer or house.client).pk,
        method_id=method.pk,
        amount=D(amount),
        idempotency_key=str(uuid4()),
        reference="R1",
        origin_type=deposits.ORIGIN,
        origin_id=str((booking or house.booking).pk),
        **more,
    )
    return payment


def fresh(house):
    return Booking.objects.get(pk=house.booking.pk)


def confirm(house, **values):
    return outcome.confirm(house.booking.pk, expected_version=fresh(house).version, **values)


def cancel(house, **values):
    return outcome.cancel(
        house.booking.pk,
        expected_version=fresh(house).version,
        **{"reason": "Report", **values},
    )


def finish(house, monkeypatch, present=80):
    monkeypatch.setattr(quotes, "today", lambda place: DAY)
    return outcome.finish(house.booking.pk, expected_version=fresh(house).version, present=present)


def bill(house):
    row = fresh(house)
    return account.invoice(
        row.pk, expected_version=row.version, expected_total=account.view(row)["total"]
    )


def told(kind):
    return Notification.objects.filter(kind=kind).count()


# Échéancier (9.4).


def test_l_accord_cree_l_echeancier(sale):  # noqa: F811
    feast(sale)
    rows = list(sale.booking.instalments.order_by("position"))
    assert [(r.kind, r.amount) for r in rows] == [
        ("signature", D("1252.80")),
        ("avant", D("1252.80")),
        ("apres", D("626.40")),
    ]
    assert rows[0].due_on == quotes.today(sale.pk)
    assert rows[1].due_on == DAY - datetime.timedelta(days=30) and rows[2].due_on is None


def test_l_argent_recu_couvre_les_echeances_dans_l_ordre(sale):  # noqa: F811
    feast(sale)
    today = quotes.today(sale.pk)

    def seen():
        return [(s["state"], s["left"]) for s in deposits.states(sale.booking, today)]

    assert [s for s, _ in seen()] == ["a_venir", "a_venir", "solde"]
    pay(sale, "1000")
    assert seen()[0] == ("partielle", D("252.80"))
    pay(sale, "300")
    assert seen()[:2] == [("recue", D(0)), ("partielle", D("1205.60"))]
    late = deposits.states(sale.booking, DAY)
    assert [s["state"] for s in late] == ["recue", "depassee", "solde"]


def test_un_cheque_compte_une_fois_verifie_et_un_impaye_rouvre(sale):  # noqa: F811
    feast(sale)
    today = quotes.today(sale.pk)
    cheque = pay(sale, "1252.80", kind="cheque")
    assert deposits.missing(sale.booking, today) == D("1252.80")
    payments.validate(cheque.pk, user_id=sale.tenant.user.pk)
    domain_events.deliver()
    assert deposits.missing(sale.booking, today) == 0 and told("events.deposit_paid") == 1
    payments.reverse(
        cheque.pk, reason="Sans provision", idempotency_key=str(uuid4()), unpaid_cheque=True
    )
    domain_events.deliver()
    assert deposits.missing(sale.booking, today) == D("1252.80")
    assert told("events.deposit_reversed") == 1


def test_un_acompte_dans_une_autre_devise_se_convertit(sale):  # noqa: F811
    from apps.core.models import Establishment

    feast(sale)
    place = Establishment.objects.get(pk=sale.pk)
    place.accepted_currencies = ["USD", "CDF"]
    place.save()
    money.add_rate(source="USD", target="CDF", rate=D(2500))
    pay(sale, "2500000", currency="CDF")
    assert deposits.total(sale.booking, "USD") == D("1000.00")


def test_un_retard_previent_une_fois(sale, monkeypatch):  # noqa: F811
    feast(sale)
    assert deposits.warn() == 0  # Attendu aujourd'hui : pas encore en retard.
    tomorrow = quotes.today(sale.pk) + datetime.timedelta(days=1)
    monkeypatch.setattr(quotes, "today", lambda place: tomorrow)
    late = tomorrow - datetime.timedelta(days=1)
    Instalment.objects.filter(kind="signature").update(due_on=late)
    assert deposits.warn() == 1 and deposits.warn() == 0
    note = Notification.objects.get(kind="events.deposit_late")
    assert note.params["amount"] == "1252.80" and note.params["due"] == late.isoformat()


def test_relancer_le_client(sale, mailoutbox):  # noqa: F811
    feast(sale)
    first = sale.booking.instalments.get(position=1)
    refused("EMAIL_OBLIGATOIRE", deposits.remind, first.pk)
    deposits.remind(first.pk, email="aline@example.org", message="Merci d'avance.")
    assert deposits.deliver() == 1
    (mail,) = mailoutbox
    assert "1 252,80 USD" in mail.body and "Merci d'avance." in mail.body
    pay(sale, "1252.80")
    refused("ECHEANCE_RECUE", deposits.remind, first.pk, email="aline@example.org")
    # Annulé pendant une panne : le message ne part plus.
    second = sale.booking.instalments.get(position=2)
    row = deposits.remind(second.pk, email="aline@example.org")
    Booking.objects.filter(pk=sale.booking.pk).update(status="demande", option_until=None)
    Booking.objects.filter(pk=sale.booking.pk).update(status="annule")
    deposits.deliver()
    row.refresh_from_db()
    assert row.status == outgoing.FAILED and len(mailoutbox) == 1


# Confirmation (9.3).


def test_confirmer_exige_le_contrat_puis_l_acompte(sale):  # noqa: F811
    refused("DEVIS_NON_ACCEPTE", confirm, sale)
    feast(sale)
    said = refused("ACOMPTE_MANQUANT", confirm, sale)
    assert "1252.80 USD" in said
    pay(sale, "1252.80")
    row = confirm(sale, user_id=sale.seller.user_id)
    assert (row.status, row.guaranteed, row.option_until) == (Status.CONFIRMED, 80, None)
    assert row.slots.get().is_blocking and not row.unpaid_reason
    event = DomainEvent.objects.get(kind="events.booking_confirmed")
    assert event.payload["number"] == row.number and event.payload["guests"] == 80
    refused("CONFIRMATION_IMPOSSIBLE", confirm, sale)


def test_un_responsable_confirme_sans_acompte_avec_un_motif(sale):  # noqa: F811
    feast(sale)
    refused("ACOMPTE_MANQUANT", confirm, sale, may_override=True)
    refused("ACOMPTE_MANQUANT", confirm, sale, reason="Ambassade")
    row = confirm(sale, reason="Ambassade", may_override=True)
    assert row.unpaid_reason == "Ambassade"
    assert AuditLog.objects.filter(action="event.confirm_unpaid").count() == 1


def test_un_acompte_arrive_apres_l_echeance_de_l_option(sale):  # noqa: F811
    """16.3 : l'argent est enregistré ; la disponibilité se contrôle avant de confirmer."""
    feast(sale)
    options.release(sale.booking.pk, expected_version=fresh(sale).version)
    pay(sale, "1252.80")
    other = sale.ask(sale.slot(sale.both), title="Autre")
    options.take(other.pk, expected_version=other.version)
    refused("ESPACE_OCCUPE", confirm, sale)
    other.refresh_from_db()
    options.release(other.pk, expected_version=other.version)
    assert confirm(sale).slots.get().is_blocking


def test_un_creneau_deplace_depuis_l_accord_demande_une_nouvelle_version(sale):  # noqa: F811
    feast(sale)
    pay(sale, "1252.80")
    slot = sale.booking.slots.get()
    lines.update(slot.pk, expected_version=slot.version, **sale.slot(sale.b))
    refused("DEVIS_DEPASSE", confirm, sale)


def test_un_evenement_confirme_ne_se_perd_ni_ne_se_libere(sale):  # noqa: F811
    feast(sale)
    row = confirm(sale, reason="x", may_override=True)
    refused("DOSSIER_FERME", bookings.lose, row.pk, expected_version=row.version, reason="x")
    refused("OPTION_IMPOSSIBLE", options.release, row.pk, expected_version=row.version)
    slot = row.slots.get()
    refused("OPTION_SANS_CRENEAU", lines.remove, slot.pk, expected_version=slot.version)
    # Il change de salle, jamais au second rang.
    other = sale.ask(sale.slot(sale.b), title="Autre")
    options.take(other.pk, expected_version=other.version)
    refused(
        "ESPACE_OCCUPE",
        lines.update,
        slot.pk,
        expected_version=slot.version,
        **sale.slot(sale.b, second_rank=True),
    )
    late = sale.slot(sale.a, 19, 23)
    assert lines.update(slot.pk, expected_version=slot.version, **late).is_blocking
    values = {
        name: getattr(row, name)
        for name in ("title", "type", "starts_on", "ends_on", "expected", "owner_id")
    }
    stranger = customers.create(kind="personne", first_name="Paul", last_name="Ilunga")
    refused(
        "CLIENT_FIGE",
        bookings.update,
        row.pk,
        expected_version=fresh(sale).version,
        customer_id=stranger.pk,
        **values,
    )


def test_la_base_refuse_un_evenement_confirme_sans_nombre_garanti(sale):  # noqa: F811
    with pytest.raises(DatabaseError), transaction.atomic():
        Booking.objects.filter(pk=sale.booking.pk).update(status="confirme")


def test_une_baisse_apres_confirmation_demande_un_accord(sale):  # noqa: F811
    """RG-DVS-07 : zéro pour cent réglé, toute baisse se demande."""
    feast(sale)
    confirm(sale, reason="x", may_override=True)
    amendment = quotes.revise(sale.quote.pk)
    write(sale, amendment, line("Salle", 500), guests=70)
    amendment.refresh_from_db()
    assert quotes.decrease(amendment, fresh(sale)) == D("2552.00")
    assert "baisse" in refused("REMISE_A_APPROUVER", send, sale, amendment)
    parameters.set_platform("events.decrease_percent", 90)
    send(sale, amendment)
    accept(amendment)
    row = fresh(sale)
    # L'avenant refait l'échéancier et le minimum facturé.
    assert row.status == Status.CONFIRMED and row.guaranteed == 70
    assert row.instalments.get(position=1).amount == D("232.00")


# Nombre garanti (10.2).


def test_le_nombre_garanti_monte_toujours_et_ne_baisse_plus_apres_la_date(
    sale,  # noqa: F811
    monkeypatch,
):
    feast(sale)
    confirm(sale, reason="x", may_override=True)

    def guarantee(guests):
        return outcome.guarantee(
            sale.booking.pk, expected_version=fresh(sale).version, guests=guests
        )

    assert guarantee(75).guaranteed == 75
    monkeypatch.setattr(quotes, "today", lambda place: DAY - datetime.timedelta(days=7))
    assert guarantee(74).guaranteed == 74  # Le jour même, encore.
    monkeypatch.setattr(quotes, "today", lambda place: DAY - datetime.timedelta(days=6))
    refused("GARANTI_FERME", guarantee, 73)
    assert guarantee(100).guaranteed == 100
    refused("CAPACITE_DEPASSEE", guarantee, 101)


# Annulation (9.5).


@pytest.mark.parametrize(
    ("days", "amount"),
    [(61, "1252.80"), (60, "1566.00"), (15, "1566.00"), (14, "3132.00"), (0, "3132.00")],
)
def test_bareme_du_contrat(sale, days, amount):  # noqa: F811
    quote = feast(sale)
    found = outcome.penalty(sale.booking, quote, DAY - datetime.timedelta(days=days))
    assert (found["days"], found["amount"]) == (days, D(amount))


def test_annuler_facture_la_penalite_et_rend_le_surplus(sale, monkeypatch):  # noqa: F811
    feast(sale)
    pay(sale, "2000")
    confirm(sale)
    # Le barème changé depuis ne s'applique pas à ce contrat (RG-DVS-06).
    free = {**TERMS, "cancellation": [{"from_days": 0, "kind": "pourcentage", "percent": D(0)}]}
    offers.save_terms(sale.pk, sale.terms.pk, expected_version=sale.terms.version, **free)
    waiting = sale.ask(sale.slot(sale.a), title="Second")
    options.take(waiting.pk, expected_version=waiting.version, second_rank=True)
    monkeypatch.setattr(quotes, "today", lambda place: DAY - datetime.timedelta(days=30))
    row = cancel(sale)
    invoice = row.penalty_invoice
    assert (row.status, row.penalty) == (Status.CANCELLED, D("1566.00"))
    assert (invoice.total, invoice.total_ht) == (D("1566.00"), D("1350.00"))
    assert invoice.origin_type == "event_penalty" and payments.balance_due(invoice) == 0
    (payment,) = deposits.of(row)
    assert payments.available(payment) == D("434.00")  # Au crédit du client.
    # L'espace se libère : le second rang passe devant.
    waiting.refresh_from_db()
    assert waiting.slots.get().is_blocking and not row.slots.get().is_blocking
    assert DomainEvent.objects.filter(kind="events.booking_cancelled").count() == 1
    assert bookings.pending(sale.pk) == [f"option en cours : {waiting.number} (Second)"]
    refused("REPRISE_IMPOSSIBLE", bookings.reopen, row.pk, expected_version=row.version)


def test_la_penalite_garde_le_montant_signe_malgre_l_arrondi(sale):  # noqa: F811
    from apps.socle.models import SalesFamily
    from apps.socle.services import taxes

    if not SalesFamily.objects.filter(code="autre").exists():
        taxes.add_family(code="autre", name="Autre")
    write(sale, sale.quote, line("Salle", "333.33"), line("Son", "77.77", sales_family="autre"))
    send(sale, sale.quote)
    quote = accept(sale.quote)
    pay(sale, sale.booking.instalments.get(position=1).amount)
    row = cancel(sale)
    assert row.penalty == sale.booking.instalments.get(position=1).amount < quote.total
    assert row.penalty_invoice.total == row.penalty
    assert row.penalty_invoice.lines.count() == 2 and payments.balance_due(row.penalty_invoice) == 0


def test_seul_un_responsable_leve_la_penalite(sale):  # noqa: F811
    feast(sale)
    pay(sale, "1252.80")
    refused("DEROGATION_REFUSEE", cancel, sale, waive=True)
    row = cancel(sale, waive=True, may_override=True)
    assert row.penalty == 0 and row.penalty_invoice is None
    assert payments.available(deposits.of(row)[0]) == D("1252.80")
    assert AuditLog.objects.filter(action="event.penalty_waived").count() == 1


def test_un_contrat_signe_et_paye_ne_se_perd_pas(sale):  # noqa: F811
    refused("ANNULATION_IMPOSSIBLE", cancel, sale)
    feast(sale)
    pay(sale, "10")

    def lose():
        row = fresh(sale)
        return bookings.lose(row.pk, expected_version=row.version, reason="Renonce")

    refused("CONTRAT_SIGNE", lose)
    (payment,) = deposits.of(sale.booking)
    payments.reverse(payment.pk, reason="Erreur", idempotency_key=str(uuid4()))
    assert lose().status == Status.LOST


# Compte et facture (10.5).


def test_l_exemple_des_specifications(sale, monkeypatch):  # noqa: F811
    feast(sale)
    pay(sale, "1252.80")
    confirm(sale)
    row = fresh(sale)
    refused(
        "FACTURE_IMPOSSIBLE",
        account.invoice,
        row.pk,
        expected_version=row.version,
        expected_total=0,
    )
    refused("FIN_IMPOSSIBLE", outcome.finish, row.pk, expected_version=row.version, present=1)
    finish(sale, monkeypatch, 86)
    seen = account.view(fresh(sale))
    assert (seen["guests"], seen["total_ht"], seen["total"]) == (86, D("2850.00"), D("3306.00"))
    assert seen["left"] == D("2053.20")
    done = bill(sale)
    assert (done.status, done.invoice.total) == (Status.CLOSED, D("3306.00"))
    assert payments.balance_due(done.invoice) == D("2053.20")
    menu = done.invoice.lines.get(label="Menu")
    assert (menu.quantity, menu.unit_price) == (86, 25)
    assert account.view(done)["left"] == D("2053.20")
    assert DomainEvent.objects.get(kind="events.booking_closed").payload["total"] == "3306.00"
    refused("COMPTE_FERME", account.add_supplement, done.pk, label="x")


def test_moins_de_presents_la_facture_reste_au_nombre_garanti(sale, monkeypatch):  # noqa: F811
    feast(sale)
    confirm(sale, reason="x", may_override=True)
    row = finish(sale, monkeypatch, 75)
    assert account.view(row)["total"] == D("3132.00")
    row = account.correct(row.pk, expected_version=row.version, present=90)
    assert account.view(row)["guests"] == 90


def test_supplements_remise_et_hebergement(sale, monkeypatch):  # noqa: F811
    feast(sale, line("Chambres", 100, family="hebergement", quantity=D(4)))
    refused("COMPTE_FERME", account.add_supplement, sale.booking.pk, label="Heure")
    confirm(sale, reason="x", may_override=True)
    extra = {"quantity": D(2), "unit_price": D(50), "sales_family": "essai"}
    account.add_supplement(sale.booking.pk, label="Heure de salle", **extra)
    gone = account.add_supplement(sale.booking.pk, label="Erreur", **extra)
    account.remove_supplement(gone.pk)
    finish(sale, monkeypatch)
    done = bill(sale)
    # 2 700 + 100 de supplément, taxe de 16 % ; les chambres sont citées, sans montant.
    assert done.invoice.total == D("3248.00")
    rooms = done.invoice.lines.get(label__startswith="Chambres")
    assert (rooms.quantity, rooms.total) == (4, 0)


def test_un_total_change_se_relit_avant_d_emettre(sale, monkeypatch):  # noqa: F811
    feast(sale)
    confirm(sale, reason="x", may_override=True)
    row = finish(sale, monkeypatch)
    account.add_supplement(
        row.pk, label="Heure", quantity=D(1), unit_price=D(50), sales_family="essai"
    )
    refused(
        "TOTAL_CHANGE",
        account.invoice,
        row.pk,
        expected_version=row.version,
        expected_total=D("3132.00"),
    )


def test_un_avoir_total_rouvre_le_compte(sale, monkeypatch):  # noqa: F811
    feast(sale)
    pay(sale, "1252.80")
    confirm(sale)
    finish(sale, monkeypatch)
    done = bill(sale)
    refused("REPRISE_IMPOSSIBLE", bookings.reopen, done.pk, expected_version=done.version)
    invoices.credit(done.invoice_id, reason="Erreur de client")
    row = bookings.reopen(done.pk, expected_version=done.version)
    assert row.status == Status.FINISHED and account.view(row)["left"] == D("1879.20")
    assert bill(sale).invoice_id != done.invoice_id


def test_la_remise_accordee_ne_demande_pas_un_second_accord(sale, monkeypatch):  # noqa: F811
    boss = sale.person("max", "directeur")
    write(sale, sale.quote, line(discount_percent=D(50)), who=boss)
    send(sale, sale.quote, who=boss)
    accept(sale.quote)
    confirm(sale, reason="x", may_override=True)
    finish(sale, monkeypatch)
    invoice = bill(sale).invoice
    assert (invoice.total, invoice.lines.get().discount_amount) == (D("580.00"), D("500.00"))


# Module, fiches clients.


def test_le_module_ne_se_desactive_pas_avec_un_evenement_vendu(sale):  # noqa: F811
    pay(sale, "50")
    assert bookings.pending(sale.pk) == [f"acompte reçu : {sale.booking.number} (Mariage)"]
    feast(sale)
    confirm(sale, reason="x", may_override=True)
    assert bookings.pending(sale.pk) == [f"événement confirmé : {sale.booking.number} (Mariage)"]
    assert bookings.anonymisation_blockers(sale.client) == ["événement en cours"]
    modules.read_only(sale.pk, "events")
    with pytest.raises(Exception, match="événement confirmé"):
        modules.deactivate(sale.pk, "events")


def test_echeances_a_venir(sale):  # noqa: F811
    feast(sale)
    today = quotes.today(sale.pk)
    assert [s["row"].position for s in deposits.upcoming(sale.pk, today)] == [1, 2]
    pay(sale, "1252.80")
    assert [s["row"].position for s in deposits.upcoming(sale.pk, today)] == [2]
    cancel(sale, waive=True, may_override=True)
    assert deposits.upcoming(sale.pk, today) == []


def test_un_acompte_d_un_autre_dossier_ou_origine_ne_compte_pas(sale):  # noqa: F811
    feast(sale)
    other = sale.ask(title="Autre")
    pay(sale, "100", booking=other)
    assert deposits.total(sale.booking, "USD") == 0
