"""Devis : montants, versions, remise, envoi, accord du client (9.2, 9.3 et 9.6)."""

import base64
import datetime
import io
import re
import zlib
from decimal import Decimal

import pytest
from django.db import DatabaseError, connection, transaction
from PIL import Image

from apps.core.models import (
    Approval,
    AuditLog,
    Notification,
    Role,
)
from apps.core.services import approvals, files, outgoing, rights
from apps.events.models import Quote, QuoteLine
from apps.events.services import bookings, offers, options, quote_documents, quotes
from apps.events.services import slots as lines
from apps.socle.models import SalesFamily
from apps.socle.services import customers

from .conftest import DAY, acting
from .test_occupancy import refused

pytestmark = pytest.mark.django_db
D = Decimal
TERMS = {
    "name": "Mariages",
    "is_default": True,
    "schedule": [
        {"percent": D(40), "moment": "signature"},
        {"percent": D(40), "moment": "avant", "days": 30},
    ],
    "cancellation": [
        {"from_days": 61, "kind": "acompte"},
        {"from_days": 15, "kind": "pourcentage", "percent": D(50)},
        {"from_days": 0, "kind": "pourcentage", "percent": D(100)},
    ],
    "rules": "Musique basse après 1 h.",
    "conditions": "Vaisselle cassée facturée.",
}


def picture():
    out = io.BytesIO()
    Image.new("RGB", (60, 20), "white").save(out, "PNG")
    return out.getvalue()


def line(label="Salle A", price=1000, **values):
    return {
        "family": "salle",
        "label": label,
        "per_person": False,
        "quantity": D(1),
        "unit_price": D(price),
        "sales_family": "essai",
        **values,
    }


def held(member):
    return rights.for_membership(member.pk)


def write(house, quote, *rows, who=None, **values):
    quote.refresh_from_db()
    values = {"guests": 80, "terms_id": quote.terms_id, **values}
    return quotes.save(
        quote.pk,
        expected_version=quote.version,
        held=held(who or house.seller),
        user_id=(who or house.seller).user_id,
        lines=list(rows),
        **values,
    )


def send(house, quote, who=None, **values):
    quote.refresh_from_db()
    who = who or house.seller
    return quotes.send(
        quote.pk,
        expected_version=quote.version,
        held=held(who),
        user_id=who.user_id,
        **{"channel": "main_propre", **values},
    )


def accept(quote, **values):
    quote.refresh_from_db()
    return quotes.accept(
        quote.pk,
        expected_version=quote.version,
        **{"kind": "signature", "name": "Aline Kabeya", "content": picture(), **values},
    )


def text(content):
    """Textes d'un PDF de ReportLab, mis bout à bout."""
    found = []
    for raw in re.findall(rb"stream\r?\n(.*?~>)\s*endstream", content, re.DOTALL):
        if raw.startswith(b"s4IA0"):  # La signature, en JPEG.
            continue
        page = zlib.decompress(base64.a85decode(b"<~" + raw.strip(), adobe=True))
        for part in re.findall(rb"\(((?:\\.|[^\\()])*)\) Tj", page, re.DOTALL):
            octal = re.sub(rb"\\([0-7]{3})", lambda m: bytes([int(m[1], 8)]), part)
            found.append(re.sub(rb"\\(.)", rb"\1", octal).decode("cp1252"))
    return re.sub(r"\s+", " ", " ".join(found))


@pytest.fixture
def sale(house):
    """Une demande avec sa salle, des conditions ; la TVA d'essai est de 16 %."""
    from apps.socle.services import taxes

    if not SalesFamily.objects.filter(code="essai").exists():
        taxes.add_family(code="essai", name="Essai")
    house.terms = offers.save_terms(house.pk, **TERMS)
    house.booking = house.ask(house.slot(house.a))
    house.quote = quotes.create(house.booking.pk, user_id=house.seller.user_id)
    return house


# Montants (RG-DVS-04).


def test_les_montants_viennent_du_socle_et_l_hebergement_reste_a_part(sale):
    quote = write(
        sale,
        sale.quote,
        line(),
        line("Menu", 25, family="restauration", per_person=True, discount_percent=D(10)),
        line("Chambres", 100, family="hebergement", quantity=D(4)),
    )
    # 1 000 + 80 × 25 - 10 % ; TVA de 16 %.
    assert quote.total_ht == D(2800) and quote.total == D(3248)
    assert quote.total_discount == D(200) and quote.total_lodging == D(464)
    assert [(t["name"], D(t["amount"])) for t in quote.taxes] == [("TVA 16 %", D(448))]
    # Le nombre de personnes suffit à changer les lignes par personne.
    rows = [line("Menu", 25, per_person=True)]
    assert write(sale, quote, *rows, guests=100).total_ht == D(2500)


def test_une_remise_sur_les_chambres_est_refusee(sale):
    row = line("Chambres", 100, family="hebergement", discount_percent=D(5))
    refused("REMISE_INVALIDE", write, sale, sale.quote, row)


def test_famille_de_vente_inconnue(sale):
    refused("FAMILLE_INCONNUE", write, sale, sale.quote, line(sales_family="rien"))


# Coût et marge.


def test_le_cout_cache_ne_se_perd_pas(sale):
    boss = sale.person("max", "directeur")
    service = offers.save_service(
        sale.pk,
        family="materiel",
        label="Sono",
        per_person=False,
        unit_price=D(300),
        sales_family="essai",
        cost=D(120),
    )
    # Le commercial reprend la prestation : son coût suit, sans qu'il l'envoie ni le change.
    quote = write(
        sale,
        sale.quote,
        line("Sono", 300, family="materiel", service_id=service.pk, cost=D(1)),
        line("Orchestre", 800, family="prestataire", cost=D(500)),
        line("Libre", 100),
    )
    costs = {row.label: row.cost for row in quote.lines.all()}
    assert costs == {"Sono": D(120), "Orchestre": D(500), "Libre": None}
    found = quotes.margin(quote, list(quote.lines.select_related("quote")))
    assert (found["cost"], found["margin"], found["unknown"]) == (D(620), D(480), 1)
    assert found["percent"] == D("43.6")
    kept = {row.label: row.pk for row in quote.lines.all()}
    quote = write(sale, quote, line("Sono", 280, family="materiel", id=kept["Sono"]))
    assert quote.lines.get().cost == D(120)
    # Le directeur, lui, le corrige.
    again = line("Sono", 280, family="materiel", id=quote.lines.get().pk, cost=D(90))
    assert write(sale, quote, again, who=boss).lines.get().cost == D(90)


# Envoi et figeage (RG-DVS-01).


def test_un_devis_envoye_est_fige_par_le_service_et_par_la_base(sale):
    refused("DEVIS_VIDE", send, sale, sale.quote)
    write(sale, sale.quote, line())
    quote = send(sale, sale.quote)
    assert quote.status == "envoye"
    assert quote.valid_until == quotes.today(sale.pk) + datetime.timedelta(days=15)
    refused("DEVIS_FIGE", write, sale, quote, line())
    refused("DEVIS_FIGE", quotes.delete, quote.pk, expected_version=quote.version)

    def blocked(change):
        with pytest.raises(DatabaseError, match="devis envoyé"), transaction.atomic():
            change()

    found = Quote.objects.filter(pk=quote.pk)
    blocked(lambda: found.update(total=1))
    blocked(lambda: found.update(terms_copy={}))
    blocked(lambda: found.update(valid_until=DAY))
    blocked(lambda: found.update(status="brouillon"))
    blocked(lambda: QuoteLine.objects.filter(quote=quote).update(unit_price=1))
    blocked(lambda: QuoteLine.objects.filter(quote=quote).delete())
    with connection.cursor() as cursor:
        blocked(lambda: cursor.execute("DELETE FROM events_quote WHERE id = %s", [str(quote.pk)]))


def test_sans_conditions_rien_ne_part(sale):
    write(sale, sale.quote, line(), terms_id=None)
    refused("CONDITIONS_OBLIGATOIRES", send, sale, sale.quote)


def test_le_devis_garde_ses_conditions_quand_les_reglages_changent(sale):
    write(sale, sale.quote, line())
    quote = send(sale, sale.quote)
    changed = {
        **TERMS,
        "cancellation": [{"from_days": 0, "kind": "pourcentage", "percent": D(10)}],
    }
    offers.save_terms(sale.pk, sale.terms.pk, expected_version=sale.terms.version, **changed)
    quote = accept(quote)
    # RG-DVS-06 : le barème du contrat est celui que le client a reçu.
    assert [s["from_days"] for s in quote.terms_copy["cancellation"]] == [61, 15, 0]
    assert "De 60 à 15 jours avant : 50 % du total du devis" in text(files.read(quote.contract))


def test_le_devis_en_pdf(sale):
    quote = write(sale, sale.quote, line(), line("Chambres", 100, family="hebergement"))
    draft = text(quote_documents.document(Quote.objects.get(pk=quote.pk)))
    assert "PROJET" in draft
    quote = send(sale, quote)
    shown = text(files.read(quote.document))
    assert "PROJET" not in shown and f"Devis {sale.booking.number}" in shown
    for part in (
        "Aline Kabeya",
        "Salle A, 08/03/2090 à 18:00 – 23:00 (banquet, 80 personnes)",
        "1 160,00 USD",
        "464,00 USD (40 %), à la signature",
        "464,00 USD (40 %), 30 jours avant, le 06/02/2090",
        "232,00 USD, le reste, après l'événement",
        "61 jours avant ou plus tôt : le premier acompte est gardé",
        "Moins de 15 jours avant : 100 % du total du devis",
        "Musique basse après 1 h.",
        "Hébergement, pour information : 116,00 USD",
        "Bon pour accord",
    ):
        assert part in shown, part


def test_le_devis_d_un_client_anglophone_est_en_anglais(sale):
    client = sale.client
    customers.update(client.pk, expected_version=client.version, language="en")
    write(sale, sale.quote, line())
    shown = text(files.read(send(sale, sale.quote).document))
    assert "Quote EV-" in shown and "Venue rules" in shown and "Payment schedule" in shown


# Versions.


def test_la_version_suivante_montre_ce_qui_change(sale):
    write(sale, sale.quote, line(), line("Fleurs", 50), line("Menu", 25, per_person=True))
    first = send(sale, sale.quote)
    refused("DEVIS_EXISTANT", quotes.create, sale.booking.pk)
    second = quotes.revise(first.pk)
    refused("VERSION_EN_ATTENTE", quotes.revise, first.pk)
    assert second.number == 2 and second.total == first.total
    assert quotes.differences(second) == []
    ids = {row.label: row.pk for row in second.lines.all()}
    second = write(
        sale,
        second,
        line(id=ids["Salle A"], price=900),
        line("Menu", 25, per_person=True, id=ids["Menu"]),
        line("Gâteau", 60),
        guests=90,
    )
    found = {(c["change"], (c["after"] or c["before"]).label) for c in quotes.differences(second)}
    assert found == {
        ("changee", "Salle A"),
        ("changee", "Menu"),
        ("ajoutee", "Gâteau"),
        ("retiree", "Fleurs"),
    }
    # La première reste valable jusqu'à l'envoi de la seconde.
    first.refresh_from_db()
    assert first.status == "envoye"
    send(sale, second)
    first.refresh_from_db()
    assert first.status == "remplace"


def test_un_brouillon_s_efface_mais_pas_son_numero_envoye(sale):
    write(sale, sale.quote, line())
    first = send(sale, sale.quote)
    second = quotes.revise(first.pk)
    quotes.delete(second.pk, expected_version=second.version)
    assert quotes.revise(first.pk).number == 2


# Accord du client.


def test_accepter_pose_l_option_et_etablit_le_contrat(sale):
    write(sale, sale.quote, line())
    quote = accept(send(sale, sale.quote), device="Tablette")
    sale.booking.refresh_from_db()
    # RG-DVS-03 : une demande sans option redevient bloquante, le temps de l'acompte.
    assert sale.booking.status == "option" and sale.booking.slots.get().is_blocking
    assert quote.agreement_kind == "signature" and quote.agreement_device == "Tablette"
    assert quote.document_sha256 == quote.document.sha256
    contract = text(files.read(quote.contract))
    assert f"Contrat {sale.booking.number}" in contract
    assert "Signé par Aline Kabeya le" in contract and quote.document_sha256 in contract
    assert AuditLog.objects.filter(action="event_quote.accept").count() == 1


def test_accepter_controle_a_nouveau_la_salle(sale):
    write(sale, sale.quote, line())
    quote = send(sale, sale.quote)
    rival = sale.ask(sale.slot(sale.both, guests=150), title="Congrès")
    options.take(rival.pk, expected_version=rival.version)
    refused("ESPACE_OCCUPE", accept, quote)
    quote.refresh_from_db()
    assert quote.status == "envoye" and quote.agreement_id is None


def test_une_option_de_second_rang_ne_suffit_pas(sale):
    rival = sale.ask(sale.slot(sale.a), title="Congrès")
    options.take(rival.pk, expected_version=rival.version)
    options.take(sale.booking.pk, expected_version=sale.booking.version, second_rank=True)
    write(sale, sale.quote, line())
    quote = send(sale, sale.quote)
    refused("ESPACE_OCCUPE", accept, quote)


def test_un_creneau_deplace_demande_une_nouvelle_version(sale):
    write(sale, sale.quote, line())
    quote = send(sale, sale.quote)
    slot = sale.booking.slots.get()
    lines.update(slot.pk, expected_version=slot.version, **sale.slot(sale.a, 12, 15))
    refused("DEVIS_DEPASSE", accept, quote)


def test_une_seule_version_acceptee(sale):
    write(sale, sale.quote, line())
    first = accept(send(sale, sale.quote))
    second = quotes.revise(first.pk)
    first.refresh_from_db()
    assert first.status == "accepte"  # Le contrat tient jusqu'au nouvel accord.
    second = accept(send(sale, second), kind="accord_joint", content=b"%PDF-1.4 accord")
    first.refresh_from_db()
    assert (first.status, second.status) == ("remplace", "accepte")
    assert "Accord écrit de Aline Kabeya" in text(files.read(second.contract))
    with pytest.raises(DatabaseError), transaction.atomic():
        Quote.objects.filter(pk=first.pk).update(status="accepte")


def test_une_signature_est_une_image(sale):
    write(sale, sale.quote, line())
    quote = send(sale, sale.quote)
    refused("SIGNATURE_INVALIDE", accept, quote, content=b"%PDF-1.4")
    refused("NOM_OBLIGATOIRE", accept, quote, name=" ")


def test_refuser_expirer_et_perdre(sale, monkeypatch):
    write(sale, sale.quote, line())
    quote = send(sale, sale.quote)
    refused("MOTIF_OBLIGATOIRE", quotes.refuse, quote.pk, expected_version=None, reason="")
    quotes.refuse(quote.pk, expected_version=quote.version, reason="Trop cher")
    refused("DEVIS_SANS_REPONSE", accept, quote)
    second = send(sale, quotes.revise(quote.pk))
    assert quotes.expire() == 0
    real = quotes.today
    monkeypatch.setattr(quotes, "today", lambda place: real(place) + datetime.timedelta(days=16))
    monkeypatch.setattr(
        quotes.timezone, "now", lambda now=quotes.timezone.now: now() + datetime.timedelta(days=16)
    )
    refused("DEVIS_EXPIRE", accept, second)
    assert (quotes.expire(), quotes.expire()) == (1, 0)
    assert Notification.objects.filter(kind="events.quote_expired").count() == 1
    monkeypatch.undo()
    third = send(sale, quotes.revise(second.pk))
    sale.booking.refresh_from_db()
    bookings.lose(sale.booking.pk, expected_version=sale.booking.version, reason="Reporté")
    third.refresh_from_db()
    assert (third.status, third.closed_reason) == ("refuse", "Reporté")
    refused("DOSSIER_FERME", quotes.revise, third.pk)


# Remise au-dessus du plafond.


@pytest.fixture
def circuit(sale):
    sale.boss = sale.person("max", "directeur")
    director = Role.objects.get(code="directeur").pk
    approvals.set_policy(
        "event_discount",
        None,
        [{"up_to": None, "steps": [director]}],
        version=0,
        actor=rights.for_membership(sale.tenant.membership.pk),
    )
    return sale


def test_une_remise_attend_l_accord_du_directeur(circuit):
    sale = circuit
    with acting(sale.seller):
        quote = write(sale, sale.quote, line(discount_percent=D(20)))
        refused("REMISE_A_APPROUVER", send, sale, quote)
        quote = quotes.ask_approval(
            quote.pk, expected_version=quote.version, held=held(sale.seller)
        )
        refused("VERSION_EN_ATTENTE", write, sale, quote, line())
    request = Approval.objects.get(kind="event_discount")
    assert request.amount == D(200)
    refused(
        "ETAPE_AUTRE_ROLE",
        approvals.decide,
        request.pk,
        "approuve",
        membership_id=sale.seller.pk,
    )
    with acting(sale.boss):
        approvals.decide(request.pk, "approuve", membership_id=sale.boss.pk)
    quote.refresh_from_db()
    assert quote.status == "brouillon" and quote.discount_approved == D(200)
    # Un accord vaut pour ce contenu, pas pour le suivant.
    with acting(sale.seller):
        write(sale, quote, line(discount_percent=D(20)))
        refused("REMISE_A_APPROUVER", send, sale, quote)


def test_l_accord_permet_d_envoyer_et_le_directeur_s_en_passe(circuit):
    sale = circuit
    with acting(sale.seller):
        quote = write(sale, sale.quote, line(discount_percent=D(20)))
        quotes.ask_approval(quote.pk, expected_version=quote.version, held=held(sale.seller))
    with acting(sale.boss):
        approvals.decide(Approval.objects.get().pk, "approuve", membership_id=sale.boss.pk)
    first = send(sale, quote)
    assert first.status == "envoye"
    second = write(sale, quotes.revise(first.pk), line(discount_percent=D(50)), who=sale.boss)
    assert send(sale, second, who=sale.boss).status == "envoye"


def test_un_refus_ou_un_retrait_rend_le_brouillon(circuit):
    sale = circuit
    for step in ("refuse", "retrait"):
        with acting(sale.seller):
            quote = write(sale, sale.quote, line(discount_percent=D(20)))
            quote = quotes.ask_approval(
                quote.pk, expected_version=quote.version, held=held(sale.seller)
            )
            if step == "retrait":
                quotes.withdraw_approval(quote.pk, expected_version=quote.version)
        if step == "refuse":
            waiting = Approval.objects.get(status="en_attente")
            with acting(sale.boss):
                approvals.decide(waiting.pk, "refuse", membership_id=sale.boss.pk, comment="Trop")
        quote.refresh_from_db()
        assert (quote.status, quote.discount_approved) == ("brouillon", None)


# Remise au client par e-mail.


def test_envoi_par_e_mail(sale, mailoutbox):
    write(sale, sale.quote, line())
    refused("EMAIL_OBLIGATOIRE", send, sale, sale.quote, channel="email")
    sale.quote.refresh_from_db()
    assert sale.quote.status == "brouillon"  # Rien n'est figé si rien ne part.
    quote = send(sale, sale.quote, channel="email", email="aline@example.org", message="Merci !")
    assert quote_documents.deliver() == 1
    (mail,) = mailoutbox
    assert "Merci !" in mail.body and mail.attachments[0][0].endswith("-v1.pdf")
    assert quote.sendings.get().status == outgoing.SENT


def test_un_devis_remplace_ne_part_plus(sale, mailoutbox):
    write(sale, sale.quote, line())
    first = send(sale, sale.quote, channel="email", email="aline@example.org")
    send(sale, quotes.revise(first.pk))
    assert quote_documents.deliver() == 0 and not mailoutbox
    assert first.sendings.get().status == outgoing.FAILED
    # Rien à signaler : c'est la nouvelle version qui compte.
    assert not Notification.objects.filter(kind="events.quote_not_sent").exists()


# Prestations, forfaits, conditions, prix des salles.


def test_conditions_incoherentes(sale):
    def terms(**values):
        return offers.save_terms(sale.pk, **{**TERMS, "name": "x", **values})

    late = {"percent": D(40), "moment": "avant", "days": 30}
    refused("ECHEANCIER_INVALIDE", terms, schedule=[late, late])
    refused("ECHEANCIER_INVALIDE", terms, schedule=[{"percent": D(40), "moment": "avant"}])
    refused(
        "ECHEANCIER_INVALIDE",
        terms,
        schedule=[{"percent": D(70), "moment": "signature"}, late],
    )
    refused("BAREME_INVALIDE", terms, cancellation=[])
    refused("BAREME_INVALIDE", terms, cancellation=TERMS["cancellation"][:2])
    refused("BAREME_INVALIDE", terms, schedule=[])
    other = terms()
    sale.terms.refresh_from_db()
    assert other.is_default and not sale.terms.is_default


def test_un_forfait_garde_ses_prestations(sale):
    service = offers.save_service(
        sale.pk,
        family="restauration",
        label="Menu",
        per_person=True,
        unit_price=D(25),
        sales_family="essai",
    )
    refused("FORFAIT_VIDE", offers.save_package, sale.pk, name="Mariage", lines=[])
    package = offers.save_package(
        sale.pk, name="Mariage", lines=[{"service_id": service.pk, "quantity": D(1)}]
    )
    values = {"expected_version": service.version, "archived": True}
    refused("ELEMENT_UTILISE", offers.archive, offers.Service, service.pk, **values)
    offers.archive(offers.Package, package.pk, expected_version=package.version, archived=True)
    offers.archive(offers.Service, service.pk, **values)
    refused(
        "CODE_EXISTANT",
        lambda: [
            offers.save_package(sale.pk, name="Deux", lines=[{"service_id": s, "quantity": D(1)}])
            for s in [
                offers.save_service(
                    sale.pk,
                    family="materiel",
                    label=name,
                    per_person=False,
                    unit_price=D(1),
                    sales_family="essai",
                ).pk
                for name in ("Chaise", "Chaise")
            ]
        ],
    )


def test_prix_des_salles_du_dossier(sale):
    from apps.events.services import spaces

    rates = [
        {"unit": "heure", "price": D(100)},
        {"unit": "soiree", "price": D(600), "weekdays": [DAY.isoweekday()]},
        {"unit": "journee", "price": D(900), "weekdays": [DAY.isoweekday() % 7 + 1]},
    ]
    room = sale.a
    room.refresh_from_db()
    spaces.update(
        room.pk,
        expected_version=room.version,
        code="A",
        name="Salle A",
        layouts=[{"layout": "banquet", "capacity": 100}],
        rates=rates,
    )
    found = {(r["unit"], r["quantity"], r["unit_price"]) for r in quotes.room_prices(sale.booking)}
    assert found == {("heure", D(5), D(100)), ("soiree", D(1), D(600))}


def test_l_anonymisation_efface_les_documents_pas_les_montants(sale):
    write(sale, sale.quote, line(), note="Pour Aline")
    quote = accept(send(sale, sale.quote, email="a@example.org"))
    sale.booking.refresh_from_db()
    bookings.lose(sale.booking.pk, expected_version=sale.booking.version, reason="Annulé")
    customers.anonymise(sale.client.pk)
    quote.refresh_from_db()
    assert (quote.document_id, quote.contract_id, quote.agreement_id) == (None, None, None)
    assert (quote.client, quote.accepted_name, quote.note, quote.closed_reason) == ({}, "", "", "")
    assert quote.total == D(1160)
    refused("DOCUMENT_EFFACE", quote_documents.document, quote)
