"""Fidélité : programme, comptes, gains et niveaux (spécifications du CRM, section 8 ; CRM-L8)."""

import json
import random
import uuid
from decimal import Decimal

import pytest
from django.core import mail as outbox
from django.db import DatabaseError, transaction
from django.utils import timezone

from apps.core.models import Approval, DomainEvent, Notification, Role, User
from apps.core.services import approvals, rights
from apps.core.services.legal_entities import VersionConflict
from apps.crm.manifest import EARN
from apps.crm.models import (
    CustomerFact,
    CustomerProfile,
    LoyaltyAccount,
    LoyaltyAdjustment,
    LoyaltyMovement,
    LoyaltyStep,
    LoyaltyVersion,
)
from apps.crm.services import criteria, dossier, earnings, loyalty, profiles, tastes
from apps.crm.services import loyalty_program as programs
from apps.pms.services import folios
from apps.socle.services import customers, invoices, payments

from .conftest import DAY, House, acting, refused
from .test_history import alpha, arrive, h, later, leave, person, till, told  # noqa: F401 (fixtures)

pytestmark = pytest.mark.django_db
API = "/api/v1/crm/loyalty"
D = Decimal


def draft(rights_, **more):
    """Le brouillon des spécifications, complété d'un règlement."""
    row = programs.prepare(rights_)
    data = {name: getattr(row, name) for name in programs.FIELDS}
    data["terms"] = {"fr": "Règlement essai.", "en": ""}
    return programs.save(rights_, version=row.revision, name="Club du Lac", data={**data, **more})


def publish(house, valid_from=None, **more):
    row = draft(house.rights, **more)
    return programs.publish(
        house.rights,
        version=row.revision,
        valid_from=valid_from or house.today,
        today=house.today,
    )


@pytest.fixture
def club(house):
    house.today = tastes.today(house.pk)
    house.rules = publish(house)
    programs.join(house.rights, house.pk, day=house.today)
    house.boss = house.person("denis", "directeur")
    house.grace = house.customer()

    def member(customer=None):
        with acting(house.desk):
            return loyalty.enrol(
                (customer or house.grace).pk,
                establishment_id=house.pk,
                method="tablette",
                terms_number=programs.last().number,
            )

    def bill(*lines, customer=None):
        draft_ = invoices.create_draft(
            establishment_id=house.pk,
            customer_id=(customer or house.grace).pk,
            lines=[
                {"label": family, "quantity": 1, "unit_price": price, "family": family}
                for family, price in lines
            ],
        )
        return invoices.issue(draft_.pk, held=rights.for_membership(house.tenant.membership.pk))

    def pay(piece, amount=None, customer=None):
        payment, _ = payments.record(
            establishment_id=house.pk,
            customer_id=(customer or house.grace).pk,
            method_id=house.tenant.payment_method.pk,
            amount=amount or payments.balance_due(piece),
            idempotency_key=str(uuid.uuid4()),
            allocations=[{"invoice_id": piece.pk}],
        )
        return payment

    def sell(*lines, **more):
        piece = bill(*lines, **more)
        pay(piece, **more)
        told()
        return piece

    house.member, house.bill, house.pay, house.sell = member, bill, pay, sell
    return house


def ledger(account):
    rows = loyalty.movements(account).order_by("created_at")
    return list(rows.values_list("kind", "points"))


def nights(account, house, count, ended=0):
    """Un séjour terminé il y a `ended` jours."""
    profile, _ = CustomerProfile.objects.get_or_create(customer=account.customer)
    end = house.today - ended * DAY
    CustomerFact.objects.create(
        profile=profile, establishment_id=house.pk, kind="stay", source_module="pms",
        source_ref=str(uuid.uuid4()), occurred_on=end, starts_on=end - count * DAY, ends_on=end,
        nights=count, done=True,
    )  # fmt: skip


def back(account, **more):
    """Vieillit un compte."""
    LoyaltyAccount.objects.filter(pk=account.pk).update(**more)
    account.refresh_from_db()


def name_of(account):
    account.refresh_from_db()
    return programs.level_name(programs.level(programs.last(), account.level))


# L'exemple des spécifications.


def test_l_exemple_donne_444_500_puis_480(club):
    account = club.member()
    first = club.sell(("hebergement", 360), ("restauration", 64), ("restauration", 20))
    assert loyalty.balance(account) == 444
    club.sell(("restauration", "56.50"))
    assert loyalty.balance(account) == 500
    line = first.lines.get(unit_price=20)
    invoices.credit(first.pk, reason="Plat froid", lines=[{"line_id": line.pk, "quantity": None}])
    told()
    assert loyalty.balance(account) == 480
    assert ledger(account) == [("gain", 444), ("gain", 56), ("reprise", -20)]
    assert loyalty.movements(account).filter(kind="gain").first().multiplier == 1


def test_un_message_rejoue_trois_fois_ne_change_rien(club):
    account = club.member()
    piece = club.sell(("hebergement", 100))
    invoices.credit(piece.pk, reason="Erreur")
    told()
    before = ledger(account)
    assert before == [("gain", 100), ("reprise", -100)]
    readers = {event: reader for reader, names in EARN.items() for event in names}
    for _ in range(3):
        for event in DomainEvent.objects.filter(kind__in=readers).order_by("-occurred_at"):
            getattr(earnings, readers[event.kind])(event)
    assert ledger(account) == before


def test_mille_mouvements_au_hasard(club):
    account = club.member()
    rolls = random.Random(8)  # noqa: S311
    total = 0
    with transaction.atomic():
        for number in range(1000):
            points = rolls.choice([-1, 1]) * rolls.randint(1, 500)
            loyalty.write(account, "ajustement", points, source_ref=f"essai-{number}")
            total += points
    assert loyalty.balance(account) == total


# Ce qui donne des points.


def test_une_facture_non_soldee_ne_donne_rien(club):
    account = club.member()
    piece = club.bill(("hebergement", 100))
    club.pay(piece, amount=50)
    told()
    assert ledger(account) == []
    club.pay(piece)
    told()
    assert ledger(account) == [("gain", 100)]


def test_un_paiement_annule_reprend_les_points_puis_les_rend(club):
    account = club.member()
    piece = club.bill(("hebergement", 100))
    payment = club.pay(piece)
    told()
    payments.reverse(payment.pk, reason="Erreur", idempotency_key=str(uuid.uuid4()))
    told()
    assert loyalty.balance(account) == 0
    club.pay(piece)
    told()
    assert ledger(account) == [("gain", 100), ("reprise", -100), ("gain", 100)]


def test_seules_les_familles_choisies_comptent(club):
    account = club.member()
    club.sell(("hebergement", "10.99"), ("divers", 50))
    # Hors taxe, au point inférieur.
    assert ledger(account) == [("gain", 10)]
    club.sell(("divers", 50))
    assert len(ledger(account)) == 1


def test_un_avoir_reprend_au_taux_d_origine(club):
    account = club.member()
    piece = club.sell(("hebergement", 100))
    publish(club, base_rate=D(3))
    assert programs.in_force(club.today).base_rate == 3
    invoices.credit(piece.pk, reason="Erreur")
    told()
    assert ledger(account) == [("gain", 100), ("reprise", -100)]


def test_un_solde_negatif_se_comble_par_les_gains(club):
    """RG-FID-05 : les points ont déjà servi quand l'avoir arrive."""
    account = club.member()
    piece = club.sell(("hebergement", 100))
    loyalty.write(account, "ajustement", -80, source_ref="servi")
    invoices.credit(piece.pk, reason="Erreur")
    told()
    assert loyalty.balance(account) == -80
    club.sell(("hebergement", 100))
    assert loyalty.balance(account) == 20


def test_sans_compte_actif_aucun_point(club):
    club.sell(("hebergement", 100))
    assert not LoyaltyMovement.objects.exists()
    account = club.member(club.customer("Autre", values=()))
    loyalty.set_status(account.pk, version=1, status="suspendu", reason="Vérification")
    club.sell(("hebergement", 100), customer=account.customer)
    assert ledger(account) == []


def test_la_vente_du_jour_compte_a_l_adhesion(club):
    club.sell(("hebergement", 100))
    account = club.member()
    assert loyalty.balance(account) == 100


def test_un_salarie_ne_credite_pas_son_compte(club):
    """RG-FID-07 : la vente laisse une trace à zéro point, et un responsable le sait."""
    account = club.member()
    User.objects.filter(pk=club.tenant.user.pk).update(email="GRACE@example.test")
    club.sell(("hebergement", 100))
    told()
    assert ledger(account) == [("refus", 0)]
    assert Notification.objects.filter(kind="loyalty.own_sale").exists()
    with refused("COMPTE_PERSONNEL_INTERDIT"):
        loyalty.adjust(
            account.pk, establishment_id=club.pk, version=account.version, points=5, reason="Moi"
        )


def test_un_lien_declare_suffit(club):
    account = club.member()
    with acting(club.boss):
        loyalty.set_staff(account.pk, version=1, user_id=club.tenant.user.pk)
    club.sell(("hebergement", 100))
    assert ledger(account) == [("refus", 0)]


# Avec un vrai séjour.


@pytest.fixture
def stayed(h):  # noqa: F811
    tenant = h["till"]
    house = House(tenant)
    house.today = tastes.today(house.pk)
    house.rules = publish(house, valid_from=house.today)
    programs.join(house.rights, house.pk, day=house.today)
    desk = house.person("rosa", "receptionniste")
    with acting(desk):
        house.account = loyalty.enrol(
            tenant.customer.pk, establishment_id=house.pk, method="papier", terms_number=1
        )
    first = min(h["start"], house.today)
    back(house.account, joined_on=first, active_on=first)
    house.h = h
    return house


def settle(house, reservation):
    """Émet la facture de la note et la règle."""
    from apps.pms.models import Folio

    for folio in Folio.objects.filter(stay=reservation.stay):
        for piece in invoices.Invoice.objects.filter(origin_id=str(folio.pk), kind="facture"):
            due = payments.balance_due(piece)
            if due > 0:
                payments.record(
                    establishment_id=house.pk,
                    customer_id=piece.customer_id,
                    method_id=house.h["till"].payment_method.pk,
                    amount=due,
                    idempotency_key=str(uuid.uuid4()),
                    allocations=[{"invoice_id": piece.pk}],
                )
    told()


def test_un_sejour_donne_ses_points_une_fois_fini_et_regle(stayed, monkeypatch):
    row = arrive(stayed.h)
    later(monkeypatch, stayed.h, 2)
    leave(stayed.h, row)
    told()
    assert ledger(stayed.account) == []
    settle(stayed, row)
    assert ledger(stayed.account) == [("gain", 220)]
    assert loyalty.progress(stayed.account, stayed.h["start"] + 2 * DAY) == (2, 220)


def test_les_nuits_payees_par_la_societe_comptent_sans_point(stayed, monkeypatch):
    company = customers.create(kind="societe", category="societe", company_name="Transco")
    guest = customers.resolve(stayed.account.customer_id)
    customers.update(guest.pk, expected_version=guest.version, company_id=company.pk)
    row = arrive(stayed.h)
    folios.open_folio(row.stay, payer_id=company.pk, routes=["nuitee"])
    later(monkeypatch, stayed.h, 2)
    leave(stayed.h, row)
    settle(stayed, row)
    assert ledger(stayed.account) == []
    assert loyalty.progress(stayed.account, stayed.h["start"] + 2 * DAY) == (2, 0)


def test_une_centrale_exclut_les_nuits_pas_le_diner(club):
    rules = programs.last()
    sale = {
        "families": {"hebergement": D(200), "restauration": D(30)},
        "origin_type": "pms_folio",
    }
    assert earnings.eligible(rules, sale, {"source": "plateforme"}) == 30
    assert earnings.eligible(rules, sale, {"source": "comptoir"}) == 230
    party = {**sale, "origin_type": programs.EVENT_SALES[0]}
    assert earnings.eligible(rules, party, None) == 0


# Adhérer.


def test_l_adhesion_garde_le_reglement_et_ecrit_au_membre(club, django_capture_on_commit_callbacks):
    outbox.outbox.clear()
    with django_capture_on_commit_callbacks(execute=True):
        account = club.member()
    assert (account.terms.number, account.method, name_of(account)) == (1, "tablette", "Classique")
    (letter,) = outbox.outbox
    assert account.number in letter.body and "Règlement essai." in letter.body
    assert "Club du Lac" in letter.subject
    with refused("DEJA_MEMBRE"):
        club.member()


def test_qui_ne_peut_pas_adherer(club):
    company = customers.create(kind="societe", category="societe", company_name="Transco")
    child = person("Petit")
    customers.update_sensitive(child.pk, birth_date=club.today - 8 * 365 * DAY)
    for customer in (company, child):
        with refused("ADHESION_IMPOSSIBLE"):
            club.member(customer)
    with refused("REGLEMENT_CHANGE"):
        loyalty.enrol(club.grace.pk, establishment_id=club.pk, method="papier", terms_number=9)
    programs.leave(club.rights, club.pk, day=club.today)
    programs.LoyaltyHouse.objects.update(left_on=club.today - DAY, joined_on=club.today - 9 * DAY)
    with refused("NON_PARTICIPANT"):
        club.member()


def test_rien_avant_la_publication(house):
    house.today = tastes.today(house.pk)
    programs.prepare(house.rights)
    programs.join(house.rights, house.pk, day=house.today)
    grace = house.customer()
    with refused("PROGRAMME_FERME"):
        loyalty.enrol(grace.pk, establishment_id=house.pk, method="papier", terms_number=0)


# Niveaux.


def test_la_montee_est_immediate_et_multiplie_la_vente_suivante(club):
    account = club.member()
    club.sell(("hebergement", 1000))
    assert name_of(account) == "Argent"
    assert account.review_on == criteria.months_before(club.today, -12)
    club.sell(("restauration", 100))
    # Les points suivent le niveau du jour de la vente.
    assert ledger(account)[-1] == ("gain", 125)
    assert DomainEvent.objects.filter(kind="crm.loyalty_level_changed").count() == 1


def test_les_nuits_suffisent_et_deux_chambres_font_un_sejour(club):
    account = club.member()
    back(account, joined_on=club.today - 400 * DAY)
    programs.LoyaltyHouse.objects.update(joined_on=club.today - 400 * DAY)
    nights(account, club, 9)
    nights(account, club, 9)
    nights(account, club, 20, ended=380)
    assert loyalty.progress(account, club.today) == (9, 0)
    assert not loyalty.climb(account, club.today)
    nights(account, club, 1, ended=30)
    assert loyalty.climb(account, club.today)
    assert name_of(account) == "Argent"


def silver(club, review):
    account = club.member()
    key = club.rules.levels[1]["key"]
    back(account, level=key, level_since=club.today - 300 * DAY, review_on=review)
    LoyaltyVersion.objects.update(started_at=timezone.now())
    return account


def test_la_descente_attend_soixante_jours_de_preavis(club, django_capture_on_commit_callbacks):
    account = silver(club, club.today + 90 * DAY)
    assert loyalty.follow() == 0
    back(account, review_on=club.today)
    outbox.outbox.clear()
    with django_capture_on_commit_callbacks(execute=True):
        assert loyalty.follow() == 1
        assert loyalty.follow() == 0
    (letter,) = outbox.outbox
    assert "10 nuits ou 1000 points" in letter.body
    assert name_of(account) == "Argent"
    # 60 jours plus tard.
    back(account, descent_warned_on=club.today - 60 * DAY)
    assert loyalty.follow() == 1
    assert name_of(account) == "Classique" and account.review_on is None
    assert account.steps.order_by("-created_at").first().reason == "descente"


def test_un_niveau_encore_merite_repart_pour_un_an(club):
    account = silver(club, club.today)
    loyalty.write(account, "gain", 1500, source_ref="a")
    assert loyalty.follow() == 1
    assert name_of(account) == "Argent"
    assert account.review_on == criteria.months_before(club.today, -12)


# Expiration.


def test_les_points_expirent_apres_preavis(club, django_capture_on_commit_callbacks):
    account = club.member()
    loyalty.write(account, "gain", 300, source_ref="a")
    LoyaltyVersion.objects.update(started_at=timezone.now())
    assert loyalty.follow() == 0
    back(account, active_on=criteria.months_before(club.today, 24))
    outbox.outbox.clear()
    with django_capture_on_commit_callbacks(execute=True):
        assert loyalty.follow() == 1
    assert "300 points" in outbox.outbox[0].body
    assert loyalty.follow() == 0 and loyalty.balance(account) == 300
    back(account, expiry_warned_on=club.today - 60 * DAY)
    assert loyalty.follow() == 1
    assert ledger(account)[-1] == ("expiration", -300)
    assert loyalty.follow() == 0


def test_un_gain_efface_le_preavis(club):
    account = club.member()
    back(account, expiry_warned_on=club.today, active_on=club.today - 720 * DAY)
    club.sell(("hebergement", 10))
    account.refresh_from_db()
    assert (account.expiry_warned_on, account.active_on) == (None, club.today)


# Ajuster.


def adjust(club, account, points, reason="Geste oublié"):
    account.refresh_from_db()
    return loyalty.adjust(
        account.pk, establishment_id=club.pk, version=account.version, points=points, reason=reason
    )


@pytest.fixture
def circuit(club):
    approvals.set_policy(
        "loyalty_adjustment",
        None,
        [{"up_to": None, "steps": [Role.objects.get(code="directeur").pk]}],
        version=0,
        actor=club.rights,
    )
    return club


def test_un_ajustement_exige_un_motif_et_un_solde(club):
    account = club.member()
    with refused("MOTIF_OBLIGATOIRE"):
        adjust(club, account, 50, reason="  ")
    with refused("POINTS_INSUFFISANTS"):
        adjust(club, account, -1)
    adjust(club, account, 500)
    assert loyalty.balance(account) == 500 and not Approval.objects.exists()
    with pytest.raises(VersionConflict):
        loyalty.adjust(
            account.pk, establishment_id=club.pk, version=1, points=5, reason="Ancien écran"
        )


@pytest.mark.parametrize(("answer", "left"), [("approuve", 501), ("refuse", 0)])
def test_au_dessus_du_seuil_une_autre_personne_decide(circuit, answer, left):
    account = circuit.member()
    with acting(circuit.head):
        adjust(circuit, account, 501)
        assert loyalty.balance(account) == 0
        with refused("AJUSTEMENT_EN_ATTENTE"):
            adjust(circuit, account, 5)
    pending = Approval.objects.get(kind="loyalty_adjustment")
    with acting(circuit.boss):
        approvals.decide(pending.pk, answer, membership_id=circuit.boss.pk, comment="Vu")
    assert loyalty.balance(account) == left
    assert LoyaltyAdjustment.objects.get().status in ("accorde", "refuse")


def test_des_ajustements_repetes_se_signalent(club):
    account = club.member()
    for _ in range(3):
        adjust(club, account, 10)
    assert Notification.objects.filter(kind="loyalty.repeated").exists()


def test_clore_perd_les_points_et_libere_la_fiche(club):
    account = club.member()
    adjust(club, account, 40)
    account.refresh_from_db()
    loyalty.set_status(account.pk, version=account.version, status="clos", reason="Demande")
    assert ledger(account) == [("ajustement", 40), ("cloture", -40)]
    assert club.member().pk != account.pk


# Fusion, anonymisation.


def test_une_fusion_ne_garde_qu_un_compte(club):
    twin = club.customer("Double", values=())
    mine, theirs = club.member(), club.member(twin)
    club.sell(("hebergement", 100))
    piece = club.sell(("hebergement", 1000), customer=twin)
    customers.merge(club.grace.pk, twin.pk)
    assert loyalty.of(club.grace).pk == mine.pk
    assert (loyalty.balance(mine), name_of(mine)) == (1100, "Argent")
    theirs.refresh_from_db()
    assert (theirs.status, theirs.merged_into_id) == ("clos", mine.pk)
    # Un avoir sur une vente du compte absorbé suit celui qui reste.
    invoices.credit(piece.pk, reason="Erreur")
    told()
    assert loyalty.balance(mine) == 100
    assert loyalty.search("").count() == 1


def test_une_fusion_vers_une_fiche_sans_compte(club):
    account, fresh = club.member(), club.customer("Neuve", values=())
    customers.merge(fresh.pk, club.grace.pk)
    assert loyalty.of(fresh).pk == account.pk


def test_l_anonymisation_clot_et_ne_designe_plus_personne(circuit):
    account = circuit.member()
    adjust(circuit, account, 40, reason="Pour Grâce Mbuyi")
    with acting(circuit.head):
        adjust(circuit, account, 900, reason="Encore Grâce")
    loyalty.anonymised(circuit.grace)
    account.refresh_from_db()
    assert (account.status, account.customer_id, loyalty.balance(account)) == ("clos", None, 0)
    assert "Grâce" not in str(list(LoyaltyMovement.objects.values()))
    assert "Grâce" not in str(list(LoyaltyAdjustment.objects.values()))
    assert Approval.objects.get().status != "en_attente"


def test_un_mouvement_ne_se_modifie_ni_ne_se_supprime(club):
    account = club.member()
    row = loyalty.write(account, "gain", 5, source_ref="a")
    for act in (
        lambda: LoyaltyMovement.objects.filter(pk=row.pk).update(points=500),
        lambda: LoyaltyMovement.objects.filter(pk=row.pk).delete(),
        lambda: LoyaltyStep.objects.filter(account=account).delete(),
    ):
        with pytest.raises(DatabaseError), transaction.atomic():
            act()


# Programme.


def test_publier_exige_un_programme_complet(house):
    house.today = tastes.today(house.pk)
    row = draft(house.rights, terms={"fr": " ", "en": ""})
    when = {"valid_from": house.today, "today": house.today}
    with refused("PROGRAMME_INCOMPLET"):
        programs.publish(house.rights, version=row.revision, **when)
    levels = [dict(found) for found in row.levels]
    levels[2]["nights"] = 5
    row = draft(house.rights, levels=levels)
    with refused("PROGRAMME_INCOMPLET"):
        programs.publish(house.rights, version=row.revision, **when)


def test_ce_que_le_programme_rend(club):
    assert [found["percent"] for found in programs.returns(club.rules)] == [
        D("5.00"),
        D("6.25"),
        D("7.50"),
    ]
    club.sell(("hebergement", 1000), ("divers", 40))
    found = programs.simulate(club.rules, club.today)
    assert found["sales"] >= 1000 and found["levels"][0]["cost"] == found["sales"] * D("0.05")


def test_une_baisse_s_annonce_soixante_jours_avant(club, django_capture_on_commit_callbacks):
    club.member()
    row = draft(club.rights, expiry_months=12)
    when = {"version": row.revision, "today": club.today}
    with refused("PREAVIS_OBLIGATOIRE"):
        programs.publish(club.rights, valid_from=club.today + 59 * DAY, **when)
    programs.publish(club.rights, valid_from=club.today + 60 * DAY, **when)
    outbox.outbox.clear()
    with django_capture_on_commit_callbacks(execute=True):
        loyalty.follow()
        loyalty.follow()
    assert ["règlement change" in letter.subject for letter in outbox.outbox] == [True]
    # Jusque-là, rien ne change.
    assert programs.in_force(club.today).expiry_months == 24


def test_une_fin_s_annonce_et_arrete_les_gains(club):
    account = club.member()
    with refused("PREAVIS_OBLIGATOIRE"):
        programs.end(club.rights, ends_on=club.today, today=club.today)
    programs.end(club.rights, ends_on=club.today + 60 * DAY, today=club.today)
    club.sell(("hebergement", 10))
    assert loyalty.balance(account) == 10
    assert programs.running(club.today + 61 * DAY) is None


def test_un_niveau_publie_ne_se_retire_pas(club):
    row = draft(club.rights, levels=club.rules.levels[:2])
    with refused("PROGRAMME_INCOMPLET"):
        programs.publish(club.rights, version=row.revision, valid_from=club.today, today=club.today)


def test_le_module_ne_se_desactive_pas_en_plein_programme(club):
    assert programs.pending(club.pk)
    programs.leave(club.rights, club.pk, day=club.today)
    assert programs.pending(club.pk) == []


# Ailleurs dans le CRM.


def test_l_accueil_le_fichier_et_les_segments_connaissent_le_membre(club):
    account = club.member()
    club.sell(("hebergement", 100))
    seen = profiles.summary(club.grace, club.pk)["loyalty"]
    assert seen == {"id": account.pk, "number": account.number, "level": "Classique"}
    text = json.dumps(dossier.content(club.grace, club.place), default=str)
    assert account.number in text and "+100" in text
    assert loyalty.fields(club.grace, club.pk, "fr") == {"niveau": "Classique", "solde": "100"}

    first, second = (club.rules.levels[n]["key"] for n in (0, 1))
    scope = None
    here = CustomerProfile.objects.all()
    member, points = criteria.CRITERIA["member"], criteria.CRITERIA["points"]
    assert here.filter(member.where(scope, {})).count() == 1
    assert here.filter(member.where(scope, {"choices": [first]})).count() == 1
    assert here.filter(member.where(scope, {"choices": [second]})).count() == 0
    assert here.filter(points.where(scope, {"op": "at_least", "value": 100})).count() == 1
    assert here.filter(points.where(scope, {"op": "at_most", "value": 99})).count() == 0


# Par l'API.


def call(client, house, user, verb, path, body=None):
    client.force_login(user)
    more = {"data": json.dumps(body), "content_type": "application/json"} if body else {}
    return getattr(client, verb)(f"{API}{path}", headers=house.headers, **more)


def test_les_droits_de_chacun(client, club):
    asked = {"customer_id": str(club.grace.pk), "method": "papier", "terms_number": 1}
    desk, head, boss = club.desk.user, club.head.user, club.boss.user
    shown = call(client, club, desk, "get", f"/customers/{club.grace.pk}").json()
    assert (shown["open"], shown["reason"], shown["terms_number"]) == (True, "", 1)
    assert shown["terms"]["fr"] == "Règlement essai."
    made = call(client, club, desk, "post", "/accounts", asked)
    assert made.status_code == 201, made.content
    path = f"/accounts/{made.json()['id']}"
    change = {"version": 1, "points": 5, "reason": "Essai"}
    assert call(client, club, desk, "post", f"{path}/adjust", change).status_code == 403
    assert call(client, club, head, "post", f"{path}/adjust", change).json()["balance"] == 5
    found = call(client, club, desk, "get", f"/accounts?search={made.json()['number']}").json()
    assert found["count"] == 1 and found["results"][0]["balance"] == 5
    assert len(call(client, club, desk, "get", f"{path}/movements").json()["results"]) == 1
    assert call(client, club, head, "get", "/program").status_code == 403
    page = call(client, club, boss, "get", "/program").json()
    assert (page["state"], page["here"], page["members"]) == ("actif", True, 1)
    assert page["current"]["returns"][0]["percent"] == "5.00"


def test_le_directeur_prepare_et_publie_par_l_api(client, house):
    boss = house.person("denis", "directeur").user
    today = tastes.today(house.pk).isoformat()
    page = call(client, house, boss, "post", "/program")
    assert page.status_code == 201, page.content
    row = page.json()["draft"]
    row["terms"]["fr"] = "Texte"
    body = {**row, "name": "Club"}
    saved = call(client, house, boss, "put", "/program/draft", body)
    assert saved.status_code == 200, saved.content
    version = saved.json()["draft"]["version"]
    assert call(client, house, boss, "get", "/program/simulation").status_code == 200
    joined = call(client, house, boss, "post", "/program/house", {"joins": True, "day": today})
    assert joined.json()["here"]
    done = call(
        client, house, boss, "post", "/program/publish", {"version": version, "valid_from": today}
    )
    assert done.json()["state"] == "actif", done.content


def test_la_tache_de_chaque_heure_attend_la_journee(club, monkeypatch):
    from apps.crm import tasks

    silver(club, club.today)
    clock = timezone.localtime().replace(hour=3)
    monkeypatch.setattr(timezone, "localtime", lambda *args: clock)
    assert tasks.follow_loyalty() == 0
    clock = clock.replace(hour=10)
    assert tasks.follow_loyalty() == 1
