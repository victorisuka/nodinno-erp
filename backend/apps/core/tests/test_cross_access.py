"""Accès croisé par l'API (RG-TEN-01 à RG-TEN-05)."""

import io
import zipfile
from datetime import UTC, date, datetime, timedelta
from uuid import uuid4

import pytest
from django.urls import URLPattern, get_resolver, reverse
from django.utils import timezone

from apps.core.catalogue import MODULES, PERMISSIONS
from apps.core.context import current, tenant_context
from apps.core.models import (
    ApprovalDelegation,
    AuditLog,
    Membership,
    Organisation,
    SupportAccess,
    User,
)
from apps.core.services import accounts, modules
from apps.core.tenant import TenantAPIView


@pytest.fixture
def tenants(tenants):
    """Le point de vente s'ajoute à l'hébergement : ses routes exigent un module actif."""
    for tenant in tenants:
        with tenant_context(organisation_id=tenant.organisation.id, user_id=tenant.user.id):
            modules.subscribe("pos", starts_on=date(2020, 1, 1))
            modules.activate(tenant.establishment.pk, "pos")
            modules.subscribe("inventory", starts_on=date(2020, 1, 1))
            modules.activate(tenant.establishment.pk, "inventory")
            modules.subscribe("purchasing", starts_on=date(2020, 1, 1))
            modules.activate(tenant.establishment.pk, "purchasing")
            modules.subscribe("accounting", starts_on=date(2020, 1, 1))
            modules.activate(tenant.establishment.pk, "accounting")
            modules.subscribe("maintenance", starts_on=date(2020, 1, 1))
            modules.activate(tenant.establishment.pk, "maintenance")
            modules.subscribe("events", starts_on=date(2020, 1, 1))
            modules.activate(tenant.establishment.pk, "events")
            modules.subscribe("laundry", starts_on=date(2020, 1, 1))
            modules.activate(tenant.establishment.pk, "laundry")
            modules.subscribe("hr", starts_on=date(2020, 1, 1))
            modules.activate(tenant.establishment.pk, "hr")
            modules.subscribe("crm", starts_on=date(2020, 1, 1))
            modules.activate(tenant.establishment.pk, "crm")
    return tenants


COMPLAINT = {"description": "Eau froide", "place": "Bar"}
ROLE_BODY = {"name": "x", "permissions": {}}
ASSIGNMENT_BODY = {"role_id": str(uuid4()), "scope": "organisation"}

# Toute nouvelle route cliente s'inscrit ici : sinon le test d'inventaire échoue (RG-TEN-05).
# nom : (attribut du client qui fournit l'identifiant de l'URL, ou fonction qui donne les
# arguments, {méthode: corps}).
MODULE = lambda tenant: [tenant.establishment.pk, "pms"]  # noqa: E731
ESTABLISHMENT_BODY = {"name": "x", "version": 1}


def AUDIT(tenant):  # noqa: N802
    with tenant_context(organisation_id=tenant.organisation.id):
        return [AuditLog.objects.filter(organisation_id=tenant.organisation.id).first().pk]


def EXEMPTION(tenant):  # noqa: N802
    from apps.socle.services import taxes

    with tenant_context(organisation_id=tenant.organisation.id):
        return [taxes.add_exemption(customer_id=tenant.customer.pk, reason="ONG").pk]


def APPROVAL(tenant):  # noqa: N802
    from apps.socle.models import ApprovalRequest

    with tenant_context(organisation_id=tenant.organisation.id):
        request = ApprovalRequest.objects.create(
            kind="invoice_discount",
            object_id=tenant.invoice.pk,
            requested_by=tenant.user,
            value=50,
        )
        return [request.pk]


def REFUND_REQUEST(tenant):  # noqa: N802
    from apps.socle.models import ApprovalRequest

    with tenant_context(organisation_id=tenant.organisation.id):
        request = ApprovalRequest.objects.create(
            kind="payment_refund",
            object_id=tenant.payment.pk,
            requested_by=tenant.user,
            value=10,
            details={"idempotency_key": f"refund-{tenant.organisation.code}"},
        )
        return [request.pk]


def _room(tenant):
    from apps.pms.services import rooms

    with tenant_context(organisation_id=tenant.organisation.id, user_id=tenant.user.id):
        room_type = rooms.create_type(
            establishment_id=tenant.establishment.pk, code="DBL", name="Double", max_adults=2
        )
        return rooms.create_room(
            establishment_id=tenant.establishment.pk, number="101", room_type_id=room_type.pk
        )


def _stock(kind):
    """Argument d'une route du stock : article, dépôt ou mouvement."""

    def build(tenant):
        from apps.inventory.services import items, movements, warehouses

        with tenant_context(organisation_id=tenant.organisation.id, user_id=tenant.user.id):
            here = {"establishment_id": tenant.establishment.pk}
            place = warehouses.serving(tenant.establishment.pk)
            if kind == "warehouse":
                return [place.pk]
            item = items.create(code="RIZ", name="Riz", unit="kg", **here)
            if kind == "item":
                return [item.pk]
            if kind == "count":
                from apps.inventory.services import counts

                return [counts.open_count(warehouse_id=place.pk, **here).pk]
            dated = {}
            if kind == "batch":
                item = items.update(item.pk, expected_version=1, tracks_expiry=True)
                dated = {"expires_on": date(2099, 1, 1)}
            (row,) = movements.record(
                operation_id=uuid4(),
                kind="entree",
                warehouse_id=place.pk,
                lines=[{"item_id": item.pk, "quantity": 2, "unit_price": 1, **dated}],
                **here,
            )
            return [item.batches.get().pk if kind == "batch" else row.pk]

    return build


def _foreseen(kind, here, place):
    """Plan d'entretien, contrat ou contrôle obligatoire, avec son rapport."""
    from apps.maintenance.services import contracts, inspections, plans

    if kind == "plan":
        rhythm = {"interval": 3, "unit": "mois", "starts_on": date(2030, 1, 1)}
        return plans.create(here, name="Purge", scope="lieu", location_id=place.pk, **rhythm)
    if kind == "contract":
        return contracts.create(
            here, name="Entretien", supplier_name="Froid SA", starts_on=date(2026, 1, 1)
        )
    row = inspections.create(
        here,
        name="Extincteurs",
        location_id=place.pk,
        interval_months=12,
        next_due_on=date(2030, 1, 1),
    )
    if kind == "inspection":
        return row
    return inspections.report(
        row.pk,
        b"%PDF-1.4",
        expected_version=1,
        done_on=date(2026, 1, 1),
        outcome="conforme",
        body_name="Bureau",
    )


def _offer(here, kind):
    """Prestation, forfait ou conditions d'un devis."""
    from apps.events.services import offers

    if kind == "terms":
        steps = [{"from_days": 0, "kind": "pourcentage", "percent": 100}]
        return offers.save_terms(
            here, name="Conditions", is_default=True, schedule=[], cancellation=steps
        )
    service = offers.save_service(
        here,
        family="materiel",
        label="Sono",
        per_person=False,
        unit_price=1,
        sales_family="services",
    )
    if kind == "service":
        return service
    lines = [{"service_id": service.pk, "quantity": 1}]
    return offers.save_package(here, name="Forfait", lines=lines)


def _feast(kind):
    """Argument d'une route des événements : espace, matériel, dossier, créneau, blocage…"""

    def build(tenant):
        from PIL import Image

        from apps.events.services import bookings, slots, spaces
        from apps.socle.services import customers

        here = tenant.establishment.pk
        with tenant_context(organisation_id=tenant.organisation.id, user_id=tenant.user.id):
            if kind in ("service", "package", "terms"):
                return [_offer(here, kind).pk]
            if kind == "resource":
                return [spaces.save_resource(here, name="Chaises", quantity=10).pk]
            room = spaces.create(
                here, code="A", name="Salle", layouts=[{"layout": "banquet", "capacity": 50}]
            )
            if kind == "space":
                return [room.pk]
            if kind == "photo":
                picture = io.BytesIO()
                Image.new("RGB", (4, 4)).save(picture, "JPEG")
                return [spaces.add_photo(room.pk, picture.getvalue()).pk]
            when = {"starts_at": datetime(2090, 3, 8, 18), "ends_at": datetime(2090, 3, 8, 23)}
            if kind == "block":
                made = slots.block(
                    here, space_id=room.pk, kind="interne", label="Formation", **when
                )
                return [made.pk]
            client = customers.create(kind="personne", first_name="Aline", last_name="Kabeya")
            row = bookings.create(
                here,
                title="Mariage",
                type="mariage",
                customer_id=client.pk,
                starts_on=date(2090, 3, 8),
                ends_on=date(2090, 3, 8),
                expected=40,
                slot={"space_id": room.pk, "layout": "banquet", "guests": 40, **when},
            )
            if kind in ("instalment", "supplement"):
                from apps.events.models import Instalment, Supplement

                if kind == "instalment":
                    due = Instalment(kind="signature", due_on=date(2090, 1, 1), currency="USD")
                    due.booking, due.position, due.amount = row, 1, 10
                    due.save()
                    return [due.pk]
                extra = Supplement.objects.create(
                    booking=row, label="Heure", quantity=1, unit_price=1, sales_family="services"
                )
                return [row.pk, extra.pk]
            if kind == "quote":
                from apps.events.services import quotes

                return [quotes.create(row.pk).pk]
            if kind == "sheet":
                from apps.events.models import Booking, Sheet, SheetItem
                from apps.events.services import sheets

                Booking.objects.filter(pk=row.pk).update(
                    status="confirme", guaranteed=40, confirmed_at=datetime(2090, 1, 1, tzinfo=UTC)
                )
                sheet = Sheet.objects.create(booking=row, number=1)
                SheetItem.objects.create(
                    sheet=sheet, position=1, key=uuid4(), kind="consigne", label="Nappes"
                )
                sheets.publish(row.pk, expected_version=sheet.version)
                return [row.pk]
            if kind == "plan":
                return [row.pk, room.pk]
            return [row.pk, row.slots.get().pk] if kind == "slot" else [row.pk]

    return build


FEAST = {
    "title": "x",
    "type": "autre",
    "customer_id": str(uuid4()),
    "starts_on": "2090-03-08",
    "ends_on": "2090-03-08",
    "expected": 1,
}
FEAST_SERVICE = {"family": "materiel", "label": "x", "unit_price": "1", "sales_family": "services"}
FEAST_CHARGE = {"label": "x", "quantity": "1", "unit_price": "1", "sales_family": "services"}
FEAST_TERMS = {
    "name": "x",
    "schedule": [],
    "cancellation": [{"from_days": 0, "kind": "pourcentage", "percent": "10"}],
}
FEAST_LODGING = {
    "version": None,
    "billing": "responsable",
    "release_on": "2090-03-01",
    "lines": [
        {
            "room_type_id": str(uuid4()),
            "plan_id": str(uuid4()),
            "arrival": "2090-03-08",
            "departure": "2090-03-09",
            "rooms": 1,
            "adults": 1,
            "price": "1",
        }
    ],
}
FEAST_SLOT = {
    "space_id": str(uuid4()),
    "layout": "banquet",
    "guests": 1,
    "starts_at": "2090-03-08T18:00",
    "ends_at": "2090-03-08T23:00",
}


def _upkeep(kind):
    """Argument d'une route de la maintenance : lieu, équipement, demande, ordre…"""

    def build(tenant):
        from PIL import Image

        from apps.maintenance.models import Family
        from apps.maintenance.services import equipment, lists, locations, orders, requests

        here = tenant.establishment.pk
        with tenant_context(organisation_id=tenant.organisation.id, user_id=tenant.user.id):
            family = Family.objects.filter(establishment_id=here).order_by("name").first()
            if kind == "family":
                return [family.pk]
            if kind == "team":
                return [lists.save_team(here, name="Jour", user_ids=[tenant.user.pk]).pk]
            place = locations.create(here, name="Chaufferie", kind="local")
            if kind == "location":
                return [place.pk]
            if kind == "equipment":
                return [
                    equipment.create(
                        here, name="Chaudière", family_id=family.pk, location_id=place.pk
                    ).pk
                ]
            if kind in ("request", "photo"):
                row = requests.create(
                    here, description="Fuite", family_id=family.pk, location_id=place.pk
                )
                if kind == "request":
                    return [row.pk]
                picture = io.BytesIO()
                Image.new("RGB", (4, 4)).save(picture, "JPEG")
                return [requests.add_photo(row.pk, picture.getvalue()).pk]
            if kind in ("plan", "contract", "inspection", "report"):
                return [_foreseen(kind, here, place).pk]
            order = orders.create(here, title="Purger", location_id=place.pk, tasks=["Couper"])
            if kind == "task":
                return [order.pk, order.tasks.get().pk]
            if kind == "slip":
                chosen = {"assignee_kind": "prestataire", "provider_name": "Froid"}
                return [orders.plan(order.pk, expected_version=order.version, **chosen).pk]
            if kind in ("time", "part", "expense"):
                return [order.pk, uuid4()]
            return [order.pk]

    return build


def _consent(kind):
    """Argument d'une route des accords : texte, ou décision avec sa fiche signée."""

    def build(tenant):
        from apps.core.services import rights
        from apps.crm.services import consents, contacts, texts

        with tenant_context(organisation_id=tenant.organisation.id, user_id=tenant.user.id):
            held = rights.for_membership(tenant.membership.pk)
            text = texts.create(
                held,
                purpose="offres",
                language="fr",
                body="Texte",
                legal_entity_ids=[tenant.entity.pk],
            )
            if kind == "text":
                return [text.pk]
            texts.publish(held, text.pk, expected_revision=1, user_id=tenant.user.pk)
            paper = consents.add_paper(tenant.customer.pk, b"%PDF-1.4", user_id=tenant.user.pk)
            contact = contacts.of(tenant.customer)[0]
            answer = {
                "contact_id": contact.pk,
                "text_id": text.pk,
                "channel": "email",
                "decision": "accord",
            }
            return [
                consents.record(
                    tenant.customer.pk,
                    establishment_id=tenant.establishment.pk,
                    answers=[answer],
                    method="papier",
                    paper_id=paper.pk,
                )[0].pk
            ]

    return build


def _complaint(tenant, kind):
    """Réclamation, son geste ou sa photo, créés sans passer par le circuit d'accord."""
    from apps.core.services import files
    from apps.crm.models import ComplaintGesture, ComplaintPhoto
    from apps.crm.services import complaints

    row = complaints.create(
        tenant.establishment.pk,
        description="Eau froide",
        place="Chambre 1",
        customer_id=tenant.customer.pk,
    )
    if kind == "gesture":
        return ComplaintGesture.objects.create(
            complaint=row, kind="remise", amount=5, currency="USD", status="accorde"
        )
    if kind == "photo":
        stored = files.store(b"x", name="x.jpg", content_type="image/jpeg")
        return ComplaintPhoto.objects.create(complaint=row, file=stored)
    return row


def _segment(kind="actif"):
    """Argument d'une route des segments : brouillon ou actif, avec ou sans client."""

    def build(tenant):
        from apps.core.services import parameters, rights
        from apps.crm.services import segments

        with tenant_context(organisation_id=tenant.organisation.id, user_id=tenant.user.id):
            held = rights.for_membership(tenant.membership.pk)
            parameters.update("organisation", values={segments.ASSESSED: True})
            row = segments.create(
                held,
                name=f"Segment {uuid4()}",
                rule=segments.PROVIDED["regulars"],
                establishment_id=tenant.establishment.pk,
            )
            if kind != "brouillon":
                segments.activate(held, row.pk)
        return [row.pk, tenant.customer.pk] if kind == "client" else [row.pk]

    return build


LETTER = {"fr": {"subject": "Essai", "blocks": [{"kind": "texte", "text": "Bonjour"}]}}
CAMPAIGN = {"name": "Essai", "purpose": "offres", "contents": LETTER}
AUTOMATION = {"name": "Essai", "trigger": "anniversaire", "contents": LETTER}
LOYALTY = {
    "version": 1,
    "name": "Essai",
    "base_rate": "1",
    "point_value": "0.05",
    "families": ["hebergement"],
    "excluded_sources": [],
    "exclude_events": True,
    "expiry_months": 24,
    "approval_over": 500,
    "levels": [
        {
            "name": {"fr": "Classique"},
            "nights": None,
            "points": None,
            "multiplier": "1",
            "benefits": {"fr": []},
        }
    ],
    "terms": {"fr": "Essai"},
}
SURVEY = {"name": "Essai", "themes": [{"fr": word, "en": word} for word in ("A", "B", "C")]}
REVIEW = {"platform": "Essai", "published_on": "2026-01-05", "rating": "2.0", "scale": 5}


def _automation(kind="brouillon"):
    """Argument d'une route des messages automatiques, dans un état donné."""

    def build(tenant):
        from apps.core.services import rights
        from apps.crm.models import Campaign
        from apps.crm.services import campaigns

        with tenant_context(organisation_id=tenant.organisation.id, user_id=tenant.user.id):
            held = rights.for_membership(tenant.membership.pk)
            row = campaigns.create(held, tenant.establishment.pk, AUTOMATION)
            if kind != "brouillon":
                now = timezone.now()
                Campaign.objects.filter(pk=row.pk).update(
                    status=kind, scheduled_at=now, launched_at=now
                )
        return [row.pk]

    return build


def _opinion(kind):
    """Argument d'une route des avis : questionnaire, réponse, ou avis public."""

    def build(tenant):
        from apps.crm.models import SurveyResponse
        from apps.crm.services import reviews, surveys

        with tenant_context(organisation_id=tenant.organisation.id, user_id=tenant.user.id):
            place = tenant.establishment.pk
            if kind == "avis":
                data = {**REVIEW, "published_on": date(2026, 1, 5), "rating": 2}
                return [reviews.create(place, {**data, "body": f"Froid {uuid4()}"}).pk]
            row = surveys.create(place, {**SURVEY, "variant": "sejour"})
            if kind != "brouillon":
                row = surveys.activate(row.pk, version=1)
            if kind != "reponse":
                return [row.pk]
            answer = SurveyResponse.objects.create(
                survey=row, score=2, comment="Froid", language="fr"
            )
            return [answer.pk]

    return build


def _member(tenant):
    """Un compte de fidélité et son programme publié."""
    from apps.core.services import rights
    from apps.crm.services import loyalty, tastes
    from apps.crm.services import loyalty_program as programs

    with tenant_context(organisation_id=tenant.organisation.id, user_id=tenant.user.id):
        place, held = tenant.establishment.pk, rights.for_membership(tenant.membership.pk)
        today = tastes.today(place)
        row = programs.prepare(held)
        data = {name: getattr(row, name) for name in programs.FIELDS}
        data["terms"] = {"fr": "Essai", "en": ""}
        row = programs.save(held, version=row.revision, name="Essai", data=data)
        programs.publish(held, version=row.revision, valid_from=today, today=today)
        if not programs.takes_part(place, today):
            programs.join(held, place, day=today)
        account = loyalty.of(tenant.customer) or loyalty.enrol(
            tenant.customer.pk,
            establishment_id=place,
            method="papier",
            terms_number=programs.last().number,
        )
        return [account.pk]


def _folio_of_member(tenant):
    """Le folio ouvert d'un membre : ses points peuvent y servir."""
    _member(tenant)
    return [_stay(tenant)[0].pk]


def _hold(tenant):
    """Des points réservés sur une note en cours."""
    import datetime

    from apps.crm.models import LoyaltyHold
    from apps.crm.services import loyalty_program as programs

    [account] = _member(tenant)
    [folio] = _folio_of_member(tenant)
    with tenant_context(organisation_id=tenant.organisation.id, user_id=tenant.user.id):
        row = LoyaltyHold.objects.create(
            account_id=account,
            establishment=tenant.establishment,
            context="folio",
            context_ref=folio,
            points=10,
            amount="0.50",
            currency="USD",
            rule=programs.last(),
            expires_at=timezone.now() + datetime.timedelta(minutes=10),
        )
        return [row.pk]


def _letter(kind="brouillon"):
    """Argument d'une route des campagnes : modèle, image ou campagne dans un état donné."""

    def build(tenant):
        from PIL import Image

        from apps.core.services import rights
        from apps.crm.models import Campaign
        from apps.crm.services import campaigns, segments, templates

        with tenant_context(organisation_id=tenant.organisation.id, user_id=tenant.user.id):
            if kind == "modele":
                name = f"Modèle {uuid4()}"
                return [templates.create(name=name, purpose="offres", contents=LETTER).pk]
            if kind == "image":
                picture = io.BytesIO()
                Image.new("RGB", (4, 4)).save(picture, "JPEG")
                return [templates.add_image(picture.getvalue(), name="x.jpg").pk]
            held = rights.for_membership(tenant.membership.pk)
            row = campaigns.create(held, tenant.establishment.pk, CAMPAIGN)
            if kind != "brouillon":
                now = timezone.now()
                rule = segments.PROVIDED["regulars"]
                segment = segments.create(
                    held,
                    name=f"Segment {uuid4()}",
                    rule=rule,
                    establishment_id=tenant.establishment.pk,
                )
                Campaign.objects.filter(pk=row.pk).update(
                    status=kind,
                    segment=segment,
                    scheduled_at=now,
                    launched_at=now,
                    code=f"T{uuid4().hex[:8].upper()}" if kind != "terminee" else "ESSAI1",
                    audience=dict.fromkeys(
                        ["vises", "joignables", "avec_accord", "sous_plafond", "retenus"], 1
                    ),
                )
        return [row.pk]

    return build


SEGMENT_RULE = {
    "match": "all",
    "groups": [
        {
            "match": "all",
            "exclude": False,
            "criteria": [{"criterion": "stays", "op": "at_least", "value": "4"}],
        }
    ],
}


def _known(kind):
    """Argument d'une route de la relation client : préférence, remarque ou demande."""

    def build(tenant):
        from datetime import date

        from apps.crm.services import notes, requests, tastes

        who = {"establishment_id": tenant.establishment.pk, "user_id": tenant.user.pk}
        with tenant_context(organisation_id=tenant.organisation.id, user_id=tenant.user.id):
            if kind == "taste":
                row = tastes.record(tenant.customer.pk, "lit_double", source="client", **who)
            elif kind in ("complaint", "gesture", "photo"):
                return [_complaint(tenant, kind).pk]
            elif kind == "note":
                row = notes.create(
                    tenant.customer.pk, body="Aime le lac", visibility="etablissement", **who
                )
            else:
                row = requests.create(
                    tenant.customer.pk,
                    kind="acces",
                    received_on=date(2026, 1, 5),
                    identity_checked=True,
                    **who,
                )
            return [row.pk]

    return build


def _linen(kind):
    """Argument d'une route du linge : type, lieu, mouvement, sortie, lot ou inventaire."""

    def build(tenant):
        from apps.laundry.models import Place
        from apps.laundry.services import batches, counts, discards, movements, types

        here = tenant.establishment.pk
        with tenant_context(organisation_id=tenant.organisation.id, user_id=tenant.user.id):
            place = Place.objects.filter(establishment_id=here).order_by("name").first()
            if kind == "place":
                return [place.pk]
            if kind == "count":
                return [counts.open_count(here, place_id=place.pk).pk]
            linen = types.create(here, name="Drap", allotments=[])
            if kind == "type":
                return [linen.pk]
            if kind == "batch":
                found = {p.state: p.pk for p in Place.objects.filter(establishment_id=here)}
                batch = batches.create(
                    here,
                    from_place_id=found["sale"],
                    to_place_id=found["en_lavage"],
                    lines=[{"linen_type_id": linen.pk, "quantity": 1}],
                )
                return [batch.pk]
            moved = movements.move(
                here,
                gesture_id=uuid4(),
                to_place_id=place.pk,
                lines=[{"linen_type_id": linen.pk, "quantity": 5}],
            )
            if kind == "movement":
                return [moved[0].pk]
            asked = discards.request(
                here,
                gesture_id=uuid4(),
                linen_type_id=linen.pk,
                place_id=place.pk,
                quantity=1,
                cause="rebut",
                reason="Usé",
            )
            return [asked.pk]

    return build


def _supply(kind):
    """Argument d'une route de la blanchisserie : programme de lavage ou uniforme remis."""

    def build(tenant):
        from PIL import Image

        from apps.laundry.models import Place
        from apps.laundry.services import movements, programs, types, uniforms

        here = tenant.establishment.pk
        with tenant_context(organisation_id=tenant.organisation.id, user_id=tenant.user.id):
            if kind == "program":
                return [programs.create(here, name="Coton", basis="cycle", products=[]).pk]
            found = {p.state: p.pk for p in Place.objects.filter(establishment_id=here)}
            linen = types.create(here, name="Veste", allotments=[], uniform=True)
            movements.move(
                here,
                gesture_id=uuid4(),
                to_place_id=found["propre"],
                lines=[{"linen_type_id": linen.pk, "quantity": 2}],
            )
            picture = io.BytesIO()
            Image.new("RGB", (40, 20)).save(picture, "PNG")
            issued = uniforms.issue(
                here,
                gesture_id=uuid4(),
                linen_type_id=linen.pk,
                from_place_id=found["propre"],
                place_id=found["en_service"],
                quantity=1,
                person_name="Jean",
                signature=picture.getvalue(),
            )
            return [issued.pk]

    return build


def _ticket(kind):
    """Argument d'une route du linge des clients : article, ticket, photo ou réclamation."""

    def build(tenant):
        from datetime import timedelta

        from django.utils import timezone
        from PIL import Image

        from apps.laundry.models import Claim
        from apps.laundry.services import articles, tickets

        here = tenant.establishment.pk
        with tenant_context(organisation_id=tenant.organisation.id, user_id=tenant.user.id):
            article = articles.create(
                here,
                name="Chemise",
                sales_family="services",
                prices=[{"service": "lavage", "price": 2, "delay_hours": 8}],
            )
            if kind == "article":
                return [article.pk]
            ticket = tickets.create(
                here,
                gesture_id=uuid4(),
                customer_id=tenant.customer.pk,
                promised_at=timezone.now() + timedelta(days=1),
                lines=[{"article_id": article.pk, "service": "lavage", "quantity": 1}],
            )
            if kind == "photo":
                picture = io.BytesIO()
                Image.new("RGB", (4, 4)).save(picture, "JPEG")
                return [tickets.add_photo(ticket.pk, picture.getvalue()).pk]
            if kind == "claim":
                claim = Claim.objects.create(
                    ticket=ticket,
                    line=ticket.lines.get(),
                    kind="perte",
                    quantity=1,
                    declaration="Perdue",
                    created_by_id=tenant.user.id,
                )
                return [claim.pk]
            return [ticket.pk]

    return build


def _books(kind):
    """Argument d'une route de la comptabilité : un compte, une période, une écriture…"""

    def build(tenant):
        from apps.accounting.models import (
            Account,
            AnalyticEntry,
            BookSeal,
            Consolidation,
            Department,
            FiscalYear,
            GroupParty,
            Journal,
            Period,
            SealedBook,
            StatementTable,
            TaxReturn,
        )
        from apps.accounting.services import (
            analytics,
            asset_register,
            assets,
            budgets,
            chart_import,
            documents,
            entries,
            expenses,
            exports,
            forecasts,
            journals,
            ledgers,
            matchings,
            payments,
            periods,
            rules,
            statement_tables,
            third_parties,
            treasury,
        )
        from apps.core.services import domain_events, files

        with tenant_context(organisation_id=tenant.organisation.id, user_id=tenant.user.id):
            ledger = ledgers.open_ledger(tenant.establishment.pk)
            plan = "numéro;intitulé;collectif\n605;Achats;\n706;Services vendus;\n"
            plan += "521;Banque;\n401;Tiers;oui\n22;Terrains;\n"
            chart_import.run(ledger.pk, plan.encode(), confirm=True)
            periods.set_first_year(ledger.pk, starts_on=date(periods.today().year, 1, 1))
            ledger = ledgers.activate(ledger.pk, expected_version=1)
            model = {"account": Account, "journal": Journal, "period": Period}.get(kind)
            if model:
                return [model.objects.first().pk]
            years = {"year": [], "work": ["impot"], "note": ["faits"], "year_book": ["a-nouveaux"]}
            if kind in years:
                return [FiscalYear.objects.first().pk, *years[kind]]
            numbers = {row.number: row.pk for row in Account.objects.all()}
            if kind == "department":
                return [Department.objects.first().pk]
            if kind == "party":
                made = third_parties.create(
                    ledger.pk, kind="autre", account_id=numbers["401"], code="X", name="X"
                )
                return [made.pk]
            if kind == "rule":
                made = rules.create(ledger.pk, kind="folio_invoice", lines=[])
                return [made.pk]
            if kind == "table":
                return [statement_tables.propose(ledger.pk).pk]
            if kind in ("seal", "book"):
                made = BookSeal.objects.create(
                    ledger=ledger,
                    through=Period.objects.first(),
                    requested_at=timezone.now(),
                    requested_by_id=tenant.user.pk,
                )
                if kind == "seal":
                    return [made.pk]
                stored = files.store(b"%PDF", name="x.pdf", content_type="application/pdf")
                SealedBook.objects.create(seal=made, kind="journal", file=stored)
                return [made.pk, "journal"]
            place, service = tenant.establishment.pk, Department.objects.first().pk
            day = periods.today()
            if kind == "matching":
                party = third_parties.create(
                    ledger.pk, kind="autre", account_id=numbers["401"], code="X", name="X"
                )
                line = {
                    "account_id": numbers["401"],
                    "establishment_id": place,
                    "third_party_id": party.pk,
                }
                entry = entries.post(
                    ledger,
                    journal=Journal.objects.get(code="OD"),
                    day=day,
                    label="X",
                    number="",
                    rows=[{**line, "debit": 5}, {**line, "credit": 5}],
                    book=True,
                )
                made = matchings.match(ledger.pk, entry.lines.values_list("pk", flat=True))
                return [made.pk]
            if kind in ("expense", "payment"):
                party = third_parties.create(
                    ledger.pk, kind="autre", account_id=numbers["401"], code="X", name="X"
                )
            if kind == "expense":
                bill = {"supplier_number": "X", "label": "X", "currency": "USD", "total": 5}
                row = {"account_id": numbers["605"], "department_id": service, "net": 5}
                made = expenses.create(
                    ledger.pk,
                    place,
                    third_party_id=party.pk,
                    invoiced_on=day,
                    due_on=day,
                    lines=[row],
                    **bill,
                )
                expenses.attach(ledger.pk, made.pk, b"%PDF-1.4")
                return [made.pk]
            if kind == "payment":
                bank = journals.create(
                    ledger.pk, code="BQ", label="X", type="banque", account_id=numbers["521"]
                )
                made = payments.create(
                    ledger.pk,
                    place,
                    journal_id=bank.pk,
                    method="virement",
                    currency="USD",
                    planned_on=day,
                    lines=[{"kind": "avance", "third_party_id": party.pk, "amount": 5}],
                )
                return [made.pk]
            if kind in ("bank", "statement", "pointing"):
                bank = journals.create(
                    ledger.pk, code="BQ", label="X", type="banque", account_id=numbers["521"]
                )
                if kind == "bank":
                    return [bank.pk]
                made = treasury.import_statement(
                    ledger.pk,
                    bank.pk,
                    name="X",
                    content=f"Date;Montant\n{day:%d/%m/%Y};5\n{day:%d/%m/%Y};-5\n".encode(),
                    template={"columns": {"date": "Date", "amount": "Montant"}},
                    opening=0,
                    closing=0,
                )
                if kind == "statement":
                    return [made.pk]
                lines = made.lines.values_list("pk", flat=True)
                made = treasury.point(ledger.pk, made.pk, line_ids=lines, entry_line_ids=[])
                return [made.pk]
            if kind in ("allocation_key", "allocation", "analytic", "export_template"):
                share = {"establishment_id": place, "value": 100}
                if kind == "export_template":
                    return [exports.create_template(ledger.pk, **exports.starter()).pk]
                if kind == "analytic":
                    period = Period.objects.filter(year__ledger=ledger).first()
                    made = AnalyticEntry.objects.create(
                        ledger=ledger, period=period, kind="reclassement", day=day, reason="X"
                    )
                    return [made.pk]
                key = analytics.create_key(
                    ledger.pk, label="X", basis="pourcentage", shares=[share]
                )
                if kind == "allocation_key":
                    return [key.pk]
                made = analytics.create_allocation(
                    ledger.pk,
                    label="X",
                    establishment_id=place,
                    department_id=service,
                    key_id=key.pk,
                )
                return [made.pk]
            if kind in ("asset_family", "asset", "asset_count"):
                if kind == "asset_count":
                    return [asset_register.start_count(ledger.pk, place).pk]
                family = assets.save_family(
                    ledger.pk,
                    {"label": "X", "method": "non_amortissable", "asset_account_id": numbers["22"]},
                )
                if kind == "asset_family":
                    return [family.pk]
                made = assets.create(
                    ledger.pk,
                    {
                        "label": "X",
                        "family_id": family.pk,
                        "establishment_id": place,
                        "department_id": service,
                        "acquired_on": day,
                        "costs": [{"amount": 5}],
                        "components": [{"cost": 5, "method": "non_amortissable"}],
                    },
                )
                return [made.pk]
            if kind == "budget":
                year = FiscalYear.objects.first()
                return [budgets.create(ledger.pk, year_id=year.pk, establishment_id=place).pk]
            if kind == "schedule":
                data = {"kind": "loyer", "label": "X", "amount": 5, "currency": ledger.currency}
                data |= {"frequency": "mois", "first_on": day}
                return [forecasts.save_schedule(ledger.pk, data).pk]
            if kind in ("group", "group_party"):
                if kind == "group":
                    # Publiée par une autre personne que celle qui l'a préparée.
                    other, _ = accounts.create_local_account(
                        username="table", first_name="T", last_name="T"
                    )
                    StatementTable.objects.filter(pk=statement_tables.propose(ledger.pk).pk).update(
                        status="publiee", published_by=other.user_id
                    )
                    made = Consolidation(
                        ledger=ledger, label="X", starts_on=date(2020, 1, 1), ends_on=day,
                        currency=ledger.currency,
                    )  # fmt: skip
                else:
                    party = third_parties.create(
                        ledger.pk, kind="autre", account_id=numbers["401"], code="X", name="X"
                    )
                    made = GroupParty(third_party=party, ledger=ledger)
                made.save()
                return [made.pk]
            if kind == "tax_return":
                made = TaxReturn.objects.create(
                    ledger=ledger, starts_on=date(2020, 1, 1), ends_on=date(2020, 1, 31)
                )
                return [made.pk]
            if kind == "document":
                event = domain_events.publish(
                    "charge.posted", {"establishment_id": str(place)}, producer="pms"
                )
                return [documents.receive(ledger.pk, event).pk]
            made = entries.create(
                ledger.pk,
                {
                    "journal_id": Journal.objects.get(code="OD").pk,
                    "entry_date": day,
                    "document_date": day,
                    "label": "X",
                    "lines": [
                        {"account_id": numbers["521"], "establishment_id": place, "debit": 5},
                        {
                            "account_id": numbers["706"],
                            "establishment_id": place,
                            "department_id": service,
                            "credit": 5,
                        },
                    ],
                },
            )
            if kind == "file":
                made = entries.attach(
                    ledger.pk, made.pk, name="X", content=b"%PDF-1.4"
                ).files.first()
            return [made.pk]

    return build


def _agreement(kind):
    """Argument d'une route des approbations : une demande ou une délégation."""

    def build(tenant):
        from apps.core.services import approvals, rights

        with tenant_context(organisation_id=tenant.organisation.id, user_id=tenant.user.id):
            if kind == "approval":
                approvals.set_policy(
                    "purchase_order",
                    None,
                    [{"up_to": None, "steps": [tenant.role.pk]}],
                    version=0,
                    actor=rights.for_membership(tenant.membership.pk),
                )
                made = approvals.submit(
                    "purchase_order",
                    establishment_id=tenant.establishment.pk,
                    object_id=uuid4(),
                    reference="X",
                    amount=1,
                    currency="USD",
                    authors=[],
                )
                return [made.pk]
            other, _ = accounts.create_local_account(
                username="delegue", first_name="D", last_name="D"
            )
            row = ApprovalDelegation.objects.create(
                delegator=tenant.membership,
                delegate=other,
                starts_on=date(2030, 1, 1),
                ends_on=date(2030, 1, 1),
            )
            return [row.pk]

    return build


def _buying(kind):
    """Argument d'une route des achats : liste, fournisseur, document, banque, article ou prix."""

    def build(tenant):
        from apps.purchasing.models import PaymentTerm, PurchaseTax, SupplierCategory
        from apps.purchasing.services import (
            bank,
            lists,
            orders,
            papers,
            receipts,
            suppliers,
            supplies,
        )

        with tenant_context(organisation_id=tenant.organisation.id, user_id=tenant.user.id):
            if kind in ("category", "term"):
                model = SupplierCategory if kind == "category" else PaymentTerm
                return [model.objects.first().pk]
            here = {"establishment_id": tenant.establishment.pk}
            if kind == "tax":
                return [lists.create(PurchaseTax, name="Taxe", rate=1, recoverable=True).pk]
            if kind == "department":
                return [lists.departments(tenant.establishment.pk)[0].pk]
            if kind in ("request", "request_file"):
                from apps.purchasing.services import requests

                place = lists.departments(tenant.establishment.pk)[0]
                row = requests.create(department_id=place.pk, **here)
                paper = requests.attach(row.pk, name="Devis", content=b"%PDF-1.4")
                return [row.pk if kind == "request" else paper.pk]
            if kind in ("return", "credit_note"):
                from apps.purchasing.models import (
                    PurchaseCreditNote,
                    PurchaseInvoice,
                    PurchaseReturn,
                )
                from apps.purchasing.services import credit_notes

                if kind == "return":
                    made = _buying("receipt")(tenant)[0]
                    row = PurchaseReturn.objects.create(
                        receipt_id=made, operation_id=uuid4(), returned_on=date(2030, 1, 1), **here
                    )
                    return [row.pk]
                billed = PurchaseInvoice.objects.get(pk=_buying("invoice")(tenant)[0])
                row = PurchaseCreditNote.objects.create(
                    invoice=billed,
                    supplier=billed.supplier,
                    supplier_number="A1",
                    credited_on=date(2020, 1, 1),
                    kind="autre",
                    total=1,
                    total_tax=0,
                    **here,
                )
                credit_notes.attach(row.pk, b"%PDF-1.4")
                return [row.pk]
            seller = suppliers.create(name="Bralima", **here)
            if kind == "order":
                return [orders.create(supplier_id=seller.pk, **here).pk]
            if kind == "invoice":
                from apps.purchasing.services import invoices

                row = invoices.create(
                    supplier_id=seller.pk,
                    supplier_number="F1",
                    currency="USD",
                    invoiced_on=date(2020, 1, 1),
                    total=1,
                    total_tax=0,
                    **here,
                )
                return [invoices.attach(row.pk, b"%PDF-1.4").pk]
            if kind in ("receipt", "direct"):
                from apps.purchasing.models import PurchaseOrder, PurchaseReceipt

                order = orders.create(supplier_id=seller.pk, **here)
                PurchaseOrder.objects.filter(pk=order.pk).update(
                    number="X", status="envoyee", direct=kind == "direct"
                )
                row = PurchaseReceipt.objects.create(
                    order=order, operation_id=uuid4(), received_on=date(2030, 1, 1), **here
                )
                receipts.set_photo(row.pk, b"%PDF-1.4")
                return [order.pk if kind == "direct" else row.pk]
            if kind == "supplier":
                return [seller.pk]
            if kind == "document":
                return [papers.add(seller.pk, name="Contrat", content=b"%PDF-1.4").pk]
            if kind == "bank":
                details = {"holder": "x", "bank": "x", "account": "123456"}
                return [bank.propose(seller.pk, **details).pk]
            line = supplies.create(
                supplier_id=seller.pk, stock_item_id=_stock("item")(tenant)[0], **here
            )
            if kind == "line":
                return [line.pk]
            line = supplies.add_price(line.pk, price=1, currency="USD", starts_on=date(2020, 1, 1))
            return [line.known_prices[0].pk]

    return build


def _pos(kind):
    """Élément du point de vente créé dans l'organisation du client."""

    def create(tenant):
        from apps.pos.services import menu, outlets, stations, terminals

        here = {"establishment_id": tenant.establishment.pk}
        with tenant_context(organisation_id=tenant.organisation.id, user_id=tenant.user.id):
            if kind == "station":
                return [stations.create(name="Pâtisserie", **here).pk]
            if kind == "outlet":
                return [outlets.create(code="BAR", name="Bar", kind="bar", **here).pk]
            if kind == "reservation":
                from datetime import timedelta

                from apps.pos.services import reservations
                from apps.pos.services.clock import local_now

                outlet = outlets.create(code="BAR", name="Bar", kind="bar", **here)
                tomorrow = local_now(tenant.establishment.pk).date() + timedelta(days=1)
                row = reservations.create(
                    outlet_id=outlet.pk,
                    key="r",
                    day=tomorrow,
                    time="19:30",
                    covers=2,
                    name="X",
                    **here,
                )
                return [row.pk]
            if kind == "terminal":
                outlet = outlets.create(code="BAR", name="Bar", kind="bar", **here)
                return [terminals.create(outlet_id=outlet.pk, name="Tablette", **here)[0].pk]
            if kind == "sync":
                import uuid

                from django.utils import timezone

                from apps.pos.services import sync

                outlet = outlets.create(code="BAR", name="Bar", kind="bar", **here)
                terminal = terminals.create(outlet_id=outlet.pk, name="Tablette", **here)[0]
                now = timezone.now()
                row = {
                    "operation_id": uuid.uuid4(),
                    "kind": "envoyer",
                    "user_id": tenant.user.pk,
                    "entered_at": now,
                    "order_ref": "x",
                    "payload": {},
                }
                return [sync.receive(terminal, sent_at=now, operations=[row], remaining=0)[0].pk]
            if kind == "pin":
                from django.utils import timezone

                from apps.pos.models import Pin

                pin = Pin(membership=tenant.membership, pin_hash="x", set_at=timezone.now())
                pin.save()
                return [pin.pk]
            if kind in (
                "order",
                "line",
                "ticket",
                "bill",
                "session",
                "closed",
                "inclusion",
                "event_inclusion",
                "menu",
                "discount",
            ):
                import uuid

                from apps.pos.services import bills, orders, preparation
                from apps.socle.services import cash

                drawer = cash.add_register(code="POS", name="Bar", currency="USD", **here)
                outlet = outlets.create(
                    code="BAR", name="Bar", kind="bar", register_ids=[drawer.pk], **here
                )
                session = cash.open(drawer.pk, user_id=tenant.user.pk)
                if kind == "closed":
                    cash.start_closing(session.pk, user_id=tenant.user.pk)
                    cash.close(session.pk, user_id=tenant.user.pk, counted={"USD": 0})
                if kind in ("session", "closed"):
                    return [session.pk]
                actor = orders.Actor(user_id=tenant.user.pk, sees_all=True)
                order = orders.open_order(
                    outlet_id=outlet.pk, actor=actor, key="x", session_id=session.pk, **here
                )
                if kind == "order":
                    return [order.pk]
                if kind == "menu":
                    from apps.pos.models import MenuItem, OrderMenu

                    category = menu.create_category(
                        name="Menus", sales_family="restauration", **here
                    )
                    dish = MenuItem(name="Menu", category=category, is_menu=True, price=5, **here)
                    dish.save()
                    sold = OrderMenu(order=order, item=dish, name="Menu", price=5, quantity=1)
                    sold.save()
                    return [sold.pk]
                kitchen = stations.create(name="Four", **here)
                category = menu.create_category(
                    name="Plats", sales_family="restauration", station_id=kitchen.pk, **here
                )
                item = menu.create_item(name="Plat", category_id=category.pk, price=5, **here)
                orders.add_line(order.pk, actor=actor, operation_id=uuid.uuid4(), item_id=item.pk)
                if kind == "line":
                    return [order.lines.get().pk]
                if kind == "discount":
                    from apps.pos.services import discounts

                    chief = orders.Actor(user_id=tenant.user.pk, sees_all=True, may_offer=True)
                    line = order.lines.get()
                    discounts.offer(line.pk, actor=chief, expected_version=2, reason="x")
                    return [line.discounts.get().pk]
                preparation.send(
                    order.pk, actor=actor, operation_id=uuid.uuid4(), expected_version=2
                )
                if kind == "bill":
                    bills.create(order.pk, actor=actor, expected_version=3, mode="complete")
                    return [order.bills.get().pk]
                if kind == "event_inclusion":
                    from apps.pos.models import Inclusion

                    row = Inclusion.objects.create(
                        line=order.lines.get(),
                        quantity=1,
                        hotel=tenant.establishment,
                        event_ref=uuid.uuid4(),
                        event_number="EV-1",
                        guest="x",
                        session=session,
                        business_date=order.business_date,
                    )
                    return [row.pk]
                if kind == "inclusion":
                    from apps.pos.models import Inclusion

                    row = Inclusion.objects.create(
                        line=order.lines.get(),
                        quantity=1,
                        meal="diner",
                        hotel=tenant.establishment,
                        stay_id=uuid.uuid4(),
                        room="1",
                        guest="x",
                        uses=[],
                        session=session,
                        business_date=order.business_date,
                    )
                    return [row.pk]
                return [order.tickets.get().pk]
            if kind == "option":
                group = menu.create_group(name="Cuisson", options=[{"name": "Bleu"}], **here)
                return [group.options.get().pk]
            if kind == "group":
                return [menu.create_group(name="Cuisson", options=[{"name": "Bleu"}], **here).pk]
            category = menu.create_category(name="Plats", sales_family="restauration", **here)
            if kind == "category":
                return [category.pk]
            return [menu.create_item(name="Plat", category_id=category.pk, price=5, **here).pk]

    return create


def ROOM_TYPE(tenant):  # noqa: N802
    return [_room(tenant).room_type_id]


def ROOM(tenant):  # noqa: N802
    return [_room(tenant).pk]


def ROOM_BLOCK(tenant):  # noqa: N802
    import datetime

    from apps.pms.services import rooms

    room = _room(tenant)
    with tenant_context(organisation_id=tenant.organisation.id, user_id=tenant.user.id):
        start = rooms.today(tenant.establishment.pk) + datetime.timedelta(days=3)
        return [rooms.block(room.pk, reason="Travaux", start_date=start).pk]


def _plan(tenant):
    from apps.pms.models import RatePlan

    with tenant_context(organisation_id=tenant.organisation.id):
        return RatePlan.objects.get(establishment=tenant.establishment, code="RO")


def PLAN(tenant):  # noqa: N802
    return [_plan(tenant).pk]


def SOURCE(tenant):  # noqa: N802
    from apps.pms.models import BookingSource

    with tenant_context(organisation_id=tenant.organisation.id):
        return [BookingSource.objects.get(code="COMPTOIR").pk]


def SEASON(tenant):  # noqa: N802
    import datetime

    from apps.pms.services import tariffs

    with tenant_context(organisation_id=tenant.organisation.id, user_id=tenant.user.id):
        day = datetime.date(2031, 1, 1)
        season = tariffs.save_season(
            establishment_id=tenant.establishment.pk, name="Haute", periods=[(day, day)]
        )
        return [season.pk]


def RATE(tenant):  # noqa: N802
    import datetime

    from apps.pms.services import tariffs

    room = _room(tenant)
    with tenant_context(organisation_id=tenant.organisation.id, user_id=tenant.user.id):
        rate = tariffs.set_rate(
            establishment_id=tenant.establishment.pk,
            plan_id=_plan(tenant).pk,
            room_type_id=room.room_type_id,
            price=80,
            valid_from=datetime.date(2031, 1, 1),
        )
        return [rate.pk]


def RESTRICTION(tenant):  # noqa: N802
    import datetime

    from apps.pms.services import tariffs

    with tenant_context(organisation_id=tenant.organisation.id, user_id=tenant.user.id):
        day = datetime.date(2031, 1, 1)
        rule = tariffs.add_restriction(
            establishment_id=tenant.establishment.pk, start_date=day, end_date=day, min_stay=2
        )
        return [rule.pk]


def RESERVATION(tenant):  # noqa: N802
    import datetime

    from apps.pms.models import BookingSource
    from apps.pms.services import reservations, rooms, tariffs

    room = _room(tenant)
    with tenant_context(organisation_id=tenant.organisation.id, user_id=tenant.user.id):
        day = rooms.today(tenant.establishment.pk)
        plan = _plan(tenant)
        tariffs.set_rate(
            establishment_id=tenant.establishment.pk,
            plan_id=plan.pk,
            room_type_id=room.room_type_id,
            price=80,
            valid_from=day,
        )
        reservation, _ = reservations.create(
            establishment_id=tenant.establishment.pk,
            customer_id=tenant.customer.pk,
            room_type_id=room.room_type_id,
            plan_id=plan.pk,
            source_id=BookingSource.objects.get(code="COMPTOIR").pk,
            arrival=day + datetime.timedelta(days=5),
            departure=day + datetime.timedelta(days=7),
            adults=2,
            idempotency_key=f"res-{tenant.organisation.code}",
        )
        return [reservation.pk]


def _stay(tenant):
    """Un séjour ouvert (arrivée aujourd'hui) avec une charge de service sur son folio."""
    import datetime

    from apps.pms.models import BookingSource, Charge, Stay
    from apps.pms.services import folios, reservations, rooms, stays, tariffs
    from apps.socle.services import customers

    room = _room(tenant)
    with tenant_context(organisation_id=tenant.organisation.id, user_id=tenant.user.id):
        found = Stay.objects.first()
        if found is None:
            day = rooms.today(tenant.establishment.pk)
            plan = _plan(tenant)
            tariffs.set_rate(
                establishment_id=tenant.establishment.pk,
                plan_id=plan.pk,
                room_type_id=room.room_type_id,
                price=80,
                valid_from=day,
            )
            customers.update_sensitive(
                tenant.customer.pk,
                documents=[{"doc_type": "cni", "number": f"X-{tenant.organisation.code}"}],
            )
            reservation, _ = reservations.create(
                establishment_id=tenant.establishment.pk,
                customer_id=tenant.customer.pk,
                room_type_id=room.room_type_id,
                plan_id=plan.pk,
                source_id=BookingSource.objects.get(code="COMPTOIR").pk,
                arrival=day,
                departure=day + datetime.timedelta(days=2),
                adults=2,
                idempotency_key=f"sejour-{tenant.organisation.code}",
            )
            stays.check_in(reservation.pk, room_id=room.pk, accept_dirty=True)
            folios.post_service(
                reservation.pk, label="Parking", quantity=1, unit_price=5, family="services"
            )
            found = Stay.objects.get(reservation=reservation)
        return found.folios.first(), Charge.objects.filter(stay=found).first()


def STAY(tenant):  # noqa: N802
    """Réservation d'un client installé."""
    return [_stay(tenant)[0].stay.reservation_id]


def COMMISSION(tenant):  # noqa: N802
    from apps.pms.models import Agency, Commission, Reservation

    (reservation_id,) = RESERVATION(tenant)
    with tenant_context(organisation_id=tenant.organisation.id, user_id=tenant.user.id):
        agency = Agency.objects.create(customer=tenant.customer, commission_percent=10)
        return [
            Commission.objects.create(
                agency=agency,
                reservation=Reservation.objects.get(pk=reservation_id),
                kind="commission",
                base=100,
                percent=10,
                amount=10,
                currency="USD",
            ).pk
        ]


def GROUP(tenant):  # noqa: N802
    from apps.pms.models import ReservationGroup

    with tenant_context(organisation_id=tenant.organisation.id, user_id=tenant.user.id):
        return [
            ReservationGroup.objects.create(
                establishment=tenant.establishment,
                number="GRP-1",
                name="Mission",
                leader=tenant.customer,
                idempotency_key="g",
            ).pk
        ]


def WAITLIST(tenant):  # noqa: N802
    from datetime import date

    from apps.pms.models import WaitlistEntry

    room = _room(tenant)
    with tenant_context(organisation_id=tenant.organisation.id, user_id=tenant.user.id):
        return [
            WaitlistEntry.objects.create(
                establishment=tenant.establishment,
                customer=tenant.customer,
                room_type_id=room.room_type_id,
                arrival=date(2040, 1, 1),
                departure=date(2040, 1, 2),
                adults=1,
            ).pk
        ]


def WATCH(tenant):  # noqa: N802
    from apps.pms.services import vigilance

    with tenant_context(organisation_id=tenant.organisation.id, user_id=tenant.user.id):
        entry = vigilance.add(customer_id=tenant.customer.pk, kind="autre", reason="Essai")
        return [entry.pk]


def HEALTH_NOTE(tenant):  # noqa: N802
    from apps.pms.services import health

    with tenant_context(organisation_id=tenant.organisation.id, user_id=tenant.user.id):
        return [health.add(tenant.customer.pk, detail="Essai", consent=True).pk]


def LOST_ITEM(tenant):  # noqa: N802
    from apps.pms.services import lost_items

    with tenant_context(organisation_id=tenant.organisation.id, user_id=tenant.user.id):
        item = lost_items.register(
            establishment_id=tenant.establishment.pk, description="Montre", place="Bar"
        )
        return [item.pk]


def PRE_REGISTRATION(tenant):  # noqa: N802
    from apps.pms.services import pre_registration

    (reservation_id,) = RESERVATION(tenant)
    with tenant_context(organisation_id=tenant.organisation.id, user_id=tenant.user.id):
        row, url = pre_registration.send(reservation_id)
        pre_registration.submit(
            url.rsplit("/", 1)[1],
            {"document_type": "cni", "document_number": f"PR-{tenant.organisation.code}"},
        )
        return [row.pk]


def CONFIRMATION(tenant):  # noqa: N802
    from apps.pms.services import confirmations

    (reservation_id,) = RESERVATION(tenant)
    with tenant_context(organisation_id=tenant.organisation.id, user_id=tenant.user.id):
        return [confirmations.produce(reservation_id).pk]


def STATEMENT_SENDING(tenant):  # noqa: N802
    from datetime import date

    from apps.core.services import files
    from apps.socle.models import StatementSending

    with tenant_context(organisation_id=tenant.organisation.id, user_id=tenant.user.id):
        return [
            StatementSending.objects.create(
                establishment=tenant.establishment,
                customer=tenant.customer,
                day=date(2026, 1, 1),
                end=date(2026, 1, 1),
                language="fr",
                content={},
                document=files.store(b"%PDF", name="r.pdf", content_type="application/pdf"),
                email="client@example.test",
                status="envoye",
            ).pk
        ]


def REMINDER(tenant):  # noqa: N802
    from datetime import date

    from apps.core.services import files
    from apps.socle.models import Reminder

    with tenant_context(organisation_id=tenant.organisation.id, user_id=tenant.user.id):
        return [
            Reminder.objects.create(
                establishment=tenant.establishment,
                customer=tenant.customer,
                level=1,
                day=date(2026, 1, 1),
                content={"totals": [], "lines": []},
                document=files.store(b"%PDF", name="r.pdf", content_type="application/pdf"),
                status="remise",
            ).pk
        ]


def TASK(tenant):  # noqa: N802
    from apps.pms.models import Room
    from apps.pms.services import housekeeping, rooms

    room = _room(tenant)
    with tenant_context(organisation_id=tenant.organisation.id, user_id=tenant.user.id):
        rooms.set_cleanliness(Room.objects.get(pk=room.pk), "sale")
        return [housekeeping.plan(tenant.establishment.pk)[0].pk]


def ISSUE(tenant):  # noqa: N802
    from apps.pms.models import RoomIssue
    from apps.pms.services import housekeeping

    room = _room(tenant)
    with tenant_context(organisation_id=tenant.organisation.id, user_id=tenant.user.id):
        found = RoomIssue.objects.first() or housekeeping.report(room.pk, description="Fuite")
        return [found.pk]


def FOLIO(tenant):  # noqa: N802
    return [_stay(tenant)[0].pk]


def CHARGE(tenant):  # noqa: N802
    return [_stay(tenant)[1].pk]


def REGISTER(tenant):  # noqa: N802
    from apps.socle.services import cash

    with tenant_context(organisation_id=tenant.organisation.id, user_id=tenant.user.id):
        register = cash.add_register(
            establishment_id=tenant.establishment.pk, code="C1", name="Caisse", currency="USD"
        )
        return [register.pk]


def CASH_SESSION(tenant):  # noqa: N802
    from apps.socle.services import cash

    (register_id,) = REGISTER(tenant)
    with tenant_context(organisation_id=tenant.organisation.id, user_id=tenant.user.id):
        return [cash.open(register_id, user_id=tenant.user.id).pk]


def CLOSED_SESSION(tenant):  # noqa: N802
    from apps.socle.services import cash

    (session_id,) = CASH_SESSION(tenant)
    with tenant_context(organisation_id=tenant.organisation.id, user_id=tenant.user.id):
        return [cash.close(session_id, user_id=tenant.user.id, counted={"USD": 0}).pk]


def GIFT_CARD(tenant):  # noqa: N802
    from apps.socle.services import gift_cards

    with tenant_context(organisation_id=tenant.organisation.id, user_id=tenant.user.id):
        card, _ = gift_cards.sell(
            establishment_id=tenant.establishment.pk,
            method_id=tenant.payment_method.pk,
            amount=20,
            idempotency_key=f"gift-{tenant.organisation.code}",
            customer_id=tenant.customer.pk,
        )
        return [card.pk]


def _statement(tenant):
    from apps.socle.services import payments, reconciliation

    with tenant_context(organisation_id=tenant.organisation.id, user_id=tenant.user.id):
        method = payments.add_method(
            establishment_id=tenant.establishment.pk,
            code="VIR",
            name="Virement",
            kind="virement",
            currency="USD",
        )
        return reconciliation.import_statement(
            establishment_id=tenant.establishment.pk,
            method_id=method.pk,
            name="releve.csv",
            content=b"date;montant;reference\n01/12/2026;10;X\n",
        )


def STATEMENT(tenant):  # noqa: N802
    return [_statement(tenant).pk]


def STATEMENT_LINE(tenant):  # noqa: N802
    statement = _statement(tenant)
    with tenant_context(organisation_id=tenant.organisation.id):
        return [statement.lines.get().pk]


def DOMAIN_EVENT(tenant):  # noqa: N802
    from apps.core.models import DomainEvent

    with tenant_context(organisation_id=tenant.organisation.id):
        return [DomainEvent.objects.filter(kind="invoice.issued").first().pk]


def SUPPORT(tenant):  # noqa: N802
    with tenant_context(organisation_id=tenant.organisation.id):
        access = SupportAccess.objects.first() or SupportAccess.objects.create(
            requested_by=tenant.user, reason="test", level="lecture"
        )
        return [access.pk]


def _staff(kind):
    """Un salarié du voisin, son affectation, un compte de paiement, un service, une fonction."""

    def create(tenant):
        from apps.core.services import rights
        from apps.hr.services import bank, employees, lists

        with tenant_context(organisation_id=tenant.organisation.id, user_id=tenant.user.id):
            department = lists.create_department(tenant.establishment.pk, name="Salle")
            position = lists.create_position(name="Serveur")
            if kind == "department":
                return [department.pk]
            if kind == "position":
                return [position.pk]
            employee = employees.create(
                rights.for_membership(tenant.membership.pk),
                first_name="Ana",
                last_name="Voisine",
                assignment={
                    "department_id": department.pk,
                    "position_id": position.pk,
                    "starts_on": date(2026, 1, 1),
                },
            )
            if kind in ("item", "holder"):
                from apps.hr.services import items

                row = items.issue(employee.pk, label="Badge", issued_on=date(2026, 1, 5))
                return [row.pk if kind == "item" else employee.pk]
            if kind in ("step", "journey", "task"):
                from apps.hr.services import journeys

                row = journeys.add_step(kind="arrivee", label="Dossier", owner="rh")
                if kind == "step":
                    return [row.pk]
                row = journeys.arrive(employee.pk, date(2026, 1, 1))
                return [row.pk if kind == "journey" else row.tasks.get().pk]
            if kind in ("document", "terms", "certificate"):  # Lus aussi depuis « Mon espace ».
                from apps.hr.services import accounts

                accounts.link(employee.pk, expected_version=1, membership_id=tenant.membership.pk)
            if kind in ("training", "session", "certificate"):
                from apps.hr.services import trainings

                training = trainings.create(name="Secourisme")
                day = date(2026, 1, 5)
                if kind == "session":
                    held = rights.for_membership(tenant.membership.pk)
                    values = {"held_on": day, "trainer": "Pompiers"}
                    place = tenant.establishment.pk
                    row = trainings.plan(held, place, training_id=training.pk, **values)
                    return [row.pk]
                if kind == "certificate":
                    training = trainings.certify(
                        employee.pk, training_id=training.pk, issued_on=day, issuer="Pompiers"
                    )
                return [training.pk]
            if kind == "assignment":
                return [employee.assignments.get().pk]
            if kind == "bank":
                details = {"holder": "Ana", "institution": "Banque", "account": "123456789"}
                return [bank.propose(employee.pk, kind="banque", **details).pk]
            if kind == "document":
                from apps.hr.services import papers

                row = papers.add(
                    employee.pk, category="diplome", name="Diplôme", content=b"%PDF-1.4"
                )
                return [row.pk]
            if kind == "pattern":
                from datetime import time

                from apps.hr.services import planning

                part = {"starts": time(7), "ends": time(15), "break_minutes": 0}
                values = {"name": "Matin", "letter": "M", "segments": [part]}
                return [planning.create_pattern(tenant.establishment.pk, **values).pk]
            if kind in ("schedule", "shift", "swap", "offer"):
                from datetime import time

                from apps.hr.services import planning

                held = rights.for_membership(tenant.membership.pk)
                week = date(2026, 1, 5)
                if kind == "offer":  # Un créneau à venir, publié, de la personne connectée.
                    week = planning.monday(date.today()) + timedelta(days=7)
                row = planning.prepare(held, department_id=department.pk, week=week)
                shift = planning.add(
                    held,
                    row.pk,
                    day=row.week,
                    position_id=position.pk,
                    employee_id=employee.pk,
                    starts=time(7),
                    ends=time(15),
                )[0]
                if kind == "offer":
                    from apps.hr.models import Schedule, Shift
                    from apps.hr.services import accounts

                    accounts.link(
                        employee.pk, expected_version=1, membership_id=tenant.membership.pk
                    )
                    Shift.objects.filter(pk=shift.pk).update(in_force=True)
                    Schedule.objects.filter(pk=row.pk).update(
                        status="publie", published_at=datetime.now(UTC)
                    )
                    return [shift.pk]
                if kind == "swap":
                    from apps.hr.models import ShiftSwap

                    return [ShiftSwap.objects.create(shift=shift, giver=employee).pk]
                return [row.pk if kind == "schedule" else shift.pk]
            if kind in ("staffing", "tip_rule", "tip_pool"):
                from apps.hr.models import StaffingRule, TipPool, TipRule

                day, place = date(2026, 1, 5), tenant.establishment
                if kind == "staffing":
                    values = {"team": "salle", "source": "evenements"}
                    return [StaffingRule.objects.create(department=department, **values).pk]
                if kind == "tip_rule":
                    values = {"method": "heures", "valid_from": day}
                    return [TipRule.objects.create(establishment=place, **values).pk]
                values = {"starts_on": day, "ends_on": day, "amount": 5, "currency": "USD"}
                row = TipPool.objects.create(
                    establishment=place, outlet_name="Bar", created_by=tenant.user, **values
                )
                return [row.pk]
            if kind == "clock":
                from apps.hr.services import clock

                return [clock.create_terminal(tenant.establishment.pk, name="Entrée")[0].pk]
            if kind in ("leave", "absence_type", "holiday", "closed"):
                from apps.hr.services import absences, leaves

                day = date(2026, 1, 5)
                if kind == "holiday":
                    return [absences.add_holiday(day=day, name="Fête").pk]
                if kind == "closed":
                    values = {"starts_on": day, "ends_on": day, "reason": "Saison"}
                    return [absences.close(tenant.establishment.pk, **values).pk]
                type_ = absences.types().get(code="formation")
                if kind == "absence_type":
                    return [type_.pk]
                held = rights.for_membership(tenant.membership.pk)
                values = {"type_id": type_.pk, "starts_on": day, "ends_on": day}
                return [leaves.enter(held, employee_id=employee.pk, **values).pk]
            if kind in ("period", "payfile", "rubric", "pay"):
                from decimal import Decimal

                from apps.hr.services import payroll, payroll_entries, payroll_export

                if kind in ("rubric", "pay"):
                    rubric = payroll_entries.add_rubric(name="Prime", kind="prime")
                    if kind == "rubric":
                        return [rubric.pk]
                    row = payroll_entries.propose(
                        rights.for_membership(tenant.membership.pk),
                        tenant.entity.pk,
                        tenant.establishment.pk,
                        employee_id=employee.pk,
                        rubric_id=rubric.pk,
                        amount=Decimal(5),
                        currency="usd",
                        starts_on=date(2026, 1, 5),
                        note="Essai",
                    )
                    return [row.pk]
                entity, days = tenant.entity.pk, (date(2026, 1, 1), date(2026, 1, 31))
                row = payroll.start(entity, starts_on=days[0], ends_on=days[1])
                if kind == "period":
                    return [row.pk]
                payroll.review(entity, row.pk, expected_version=1)
                payroll.close(entity, row.pk, expected_version=2)
                made = payroll_export.export(
                    entity, row.pk, reason="Essai", format="csv", layout="lignes"
                )
                return [made.pk]
            if kind == "rule":
                from apps.hr.services import social

                values = {"value": 18, "valid_from": date(2026, 1, 1), "source": "Essai"}
                return [social.add(code="min_age", **values).pk]
            if kind in ("contract", "running", "terms", "ended"):
                from apps.hr.services import contracts, templates

                row = contracts.prepare(
                    employee.pk,
                    rights.for_membership(tenant.membership.pk),
                    legal_entity_id=tenant.entity.pk,
                    kind="duree_indeterminee",
                    starts_on=date(2026, 1, 1),
                    position_id=position.pk,
                    weekly_hours=45,
                )
                if kind != "contract":
                    contracts.sign(
                        row.pk, expected_version=1, signed_on=date(2026, 1, 1), override_reason="x"
                    )
                    for target in ("duree_indeterminee", "attestation_emploi", "fin_contrat"):
                        templates.save(target=target, title="Modèle", body="{{salarie}}")
                if kind == "ended":
                    values = {"ended_on": date(2026, 1, 9), "end_reason": "demission"}
                    contracts.terminate(row.pk, expected_version=2, **values)
                return [row.versions.get().pk if kind == "terms" else row.pk]
            return [employee.pk]

    return create


NOBODY = "00000000-0000-0000-0000-000000000001"
CLIENT_ROUTES = {
    "hr-options": (None, {"get": None}),
    "hr-employee-list": (None, {"get": None, "post": None}),
    "hr-employee": (
        _staff("employee"),
        {"get": None, "patch": {"version": 1, "first_name": "x", "last_name": "x"}},
    ),
    "hr-employee-archive": (_staff("employee"), {"post": {"version": 1, "archived": True}}),
    "hr-employee-photo": (_staff("employee"), {"get": None, "post": {}, "delete": {}}),
    "hr-employee-private": (_staff("employee"), {"get": None, "put": {"version": 0}}),
    "hr-assignment-list": (
        _staff("employee"),
        {
            "post": {
                "department_id": str(uuid4()),
                "position_id": str(uuid4()),
                "starts_on": "2026-01-01",
            }
        },
    ),
    "hr-assignment": (_staff("assignment"), {"patch": {"version": 1}, "delete": {}}),
    "hr-account-list": (None, {"get": None}),
    "hr-employee-account": (
        _staff("employee"),
        {"put": {"version": 1, "membership_id": None}},
    ),
    "hr-employee-invitation": (
        _staff("employee"),
        {"post": {"version": 1, "email": "x@example.test"}},
    ),
    "hr-employee-bank": (_staff("employee"), {"get": None, "post": {}}),
    "hr-bank-pending": (None, {"get": None}),
    "hr-bank-reveal": (_staff("bank"), {"post": {}}),
    "hr-bank-confirm": (_staff("bank"), {"post": {}}),
    "hr-bank-reject": (_staff("bank"), {"post": {}}),
    "hr-department-list": (None, {"get": None, "post": None}),
    "hr-department": (_staff("department"), {"patch": {"version": 1, "name": "x"}}),
    "hr-department-archive": (_staff("department"), {"post": {"version": 1, "archived": True}}),
    "hr-manager-list": (None, {"get": None}),
    "hr-position-list": (None, {"get": None, "post": None}),
    "hr-position": (_staff("position"), {"patch": {"version": 1, "name": "x"}}),
    "hr-position-archive": (_staff("position"), {"post": {"version": 1, "archived": True}}),
    "hr-contract-options": (None, {"get": None}),
    "hr-contract-list": (_staff("employee"), {"get": None, "post": {}}),
    "hr-contract": (_staff("contract"), {"get": None, "patch": {"version": 1}}),
    "hr-contract-check": (_staff("contract"), {"get": None}),
    "hr-contract-sign": (_staff("contract"), {"post": {}}),
    "hr-contract-amendment": (_staff("contract"), {"put": {"version": 1}, "delete": {}}),
    "hr-contract-amendment-sign": (_staff("contract"), {"post": {}}),
    "hr-contract-suspend": (_staff("contract"), {"post": {"version": 1}}),
    "hr-contract-resume": (_staff("contract"), {"post": {"version": 1}}),
    "hr-contract-terminate": (_staff("contract"), {"post": {"version": 1}}),
    "hr-contract-abandon": (_staff("contract"), {"post": {"version": 1}}),
    "hr-contract-certificate": (_staff("running"), {"get": None}),
    "hr-contract-salary": (_staff("terms"), {"post": {}}),
    "hr-contract-file": (_staff("terms"), {"get": None, "post": {}}),
    "hr-contract-document": (_staff("terms"), {"get": None}),
    "hr-document-list": (_staff("employee"), {"get": None, "post": {}}),
    "hr-document": (_staff("document"), {"get": None, "delete": {}}),
    "hr-deadline-list": (None, {"get": None}),
    "hr-social-profile": (None, {"get": None, "post": None}),
    "hr-social-rule-withdraw": (_staff("rule"), {"post": {}}),
    "hr-template-list": (None, {"get": None, "put": None}),
    "hr-shift-options": (None, {"get": None}),
    "hr-pattern-list": (None, {"get": None, "post": None}),
    "hr-pattern": (
        _staff("pattern"),
        {"patch": {"version": 1, "name": "x", "letter": "x", "segments": []}},
    ),
    "hr-schedule-list": (None, {"get": None, "post": None}),
    "hr-schedule": (_staff("schedule"), {"delete": {}}),
    "hr-schedule-check": (_staff("schedule"), {"get": None}),
    "hr-schedule-publish": (_staff("schedule"), {"post": {"version": 1}}),
    "hr-schedule-document": (_staff("schedule"), {"get": None}),
    "hr-shift-list": (_staff("schedule"), {"post": {}}),
    "hr-shift": (_staff("shift"), {"patch": {}, "delete": {}}),
    "hr-shift-fill": (None, {"post": None}),
    "hr-need-list": (None, {"put": None}),
    "hr-loan-list": (None, {"get": None}),
    "hr-need-proposal-list": (None, {"get": None, "post": None}),
    "hr-staffing-rule-list": (None, {"get": None, "post": None}),
    "hr-staffing-rule": (
        _staff("staffing"),
        {
            "put": {"version": 1, "department_id": str(uuid4()), "source": "evenements"},
            "delete": {},
        },
    ),
    "hr-swap-list": (None, {"get": None}),
    "hr-swap-check": (_staff("swap"), {"get": None}),
    "hr-swap-approve": (_staff("swap"), {"post": {"version": 1}}),
    "hr-swap-refuse": (_staff("swap"), {"post": {"version": 1, "reason": "x"}}),
    "hr-own-swap-list": (None, {"get": None, "post": None}),
    "hr-own-swap-options": (None, {"get": None}),
    "hr-own-swap-answer": (_staff("swap"), {"post": {"version": 1, "action": "accepter"}}),
    "hr-tip-pool-list": (None, {"get": None, "post": None}),
    "hr-tip-pool": (_staff("tip_pool"), {"get": None, "delete": {}}),
    "hr-tip-pool-compute": (_staff("tip_pool"), {"post": {"version": 1}}),
    "hr-tip-pool-distribute": (_staff("tip_pool"), {"post": {"version": 1}}),
    "hr-tip-pool-document": (_staff("tip_pool"), {"get": None}),
    "hr-tip-rule-list": (None, {"post": None}),
    "hr-tip-rule": (_staff("tip_rule"), {"delete": {}}),
    "hr-report": (None, {"get": None}),
    "hr-leave-list": (None, {"get": None, "post": None}),
    "hr-leave": (_staff("leave"), {"get": None}),
    "hr-leave-approve": (_staff("leave"), {"post": {"version": 1}}),
    "hr-leave-refuse": (_staff("leave"), {"post": {"version": 1, "reason": "x"}}),
    "hr-leave-offer": (_staff("leave"), {"post": {}}),
    "hr-leave-cancel": (_staff("leave"), {"post": {"version": 1}}),
    "hr-leave-proof": (_staff("leave"), {"post": {}}),
    "hr-closed-list": (None, {"post": None}),
    "hr-closed": (_staff("closed"), {"delete": {}}),
    "hr-balance-list": (None, {"get": None}),
    "hr-balance": (_staff("employee"), {"get": None}),
    "hr-movement-list": (None, {"post": None}),
    "hr-absence-type-list": (None, {"get": None, "post": None}),
    "hr-absence-type": (_staff("absence_type"), {"patch": {"version": 1, "name": "x"}}),
    "hr-holiday-list": (None, {"post": None}),
    "hr-holiday": (_staff("holiday"), {"delete": {}}),
    "hr-terminal-list": (None, {"get": None, "post": None}),
    "hr-terminal-code": (_staff("clock"), {"post": {}}),
    "hr-terminal-revoke": (_staff("clock"), {"post": {}}),
    "hr-employee-clock-code": (_staff("employee"), {"get": None, "post": {}, "delete": {}}),
    "hr-attendance": (None, {"get": None}),
    "hr-timesheet-list": (None, {"get": None}),
    # Le salarié et le service sont dans le corps : testé dans apps/hr/tests/test_clock.py.
    "hr-timesheet-decide": (None, {"post": None}),
    "hr-timesheet-validate": (None, {"post": None}),
    "hr-timesheet-maintain": (None, {"post": None}),
    "hr-timesheet-hours": (None, {"get": None}),
    "hr-timesheet-rest": (None, {"post": None}),
    "hr-time-entry-list": (None, {"post": None}),
    "hr-time-as-planned": (None, {"post": None}),
    "hr-payroll-period-list": (None, {"get": None, "post": None}),
    "hr-payroll-period": (_staff("period"), {"get": None}),
    "hr-payroll-period-items": (_staff("period"), {"get": None}),
    "hr-payroll-review": (_staff("period"), {"post": {"version": 1}}),
    "hr-payroll-reopen": (_staff("period"), {"post": {"version": 1}}),
    "hr-payroll-waive": (_staff("period"), {"post": {"employee_id": NOBODY, "reason": "x"}}),
    "hr-payroll-close": (_staff("period"), {"post": {"version": 1}}),
    "hr-payroll-export": (
        _staff("period"),
        {"post": {"reason": "x", "file_format": "csv", "file_layout": "lignes"}},
    ),
    "hr-payroll-export-file": (_staff("payfile"), {"get": None}),
    "hr-payroll-codes": (None, {"get": None, "put": None}),
    "hr-payroll-rubric-list": (None, {"get": None, "post": None}),
    "hr-payroll-rubric": (_staff("rubric"), {"patch": {"version": 1, "name": "x"}}),
    "hr-payroll-item-list": (None, {"get": None, "post": None}),
    "hr-payroll-item-options": (None, {"get": None}),
    "hr-payroll-item-decide": (_staff("pay"), {"post": {"version": 1, "accepted": True}}),
    "hr-payroll-item-stop": (_staff("pay"), {"post": {"version": 1, "ends_on": "2026-02-01"}}),
    "hr-payroll-item-cancel": (_staff("pay"), {"post": {"version": 1, "reason": "x"}}),
    "hr-payroll-item-file": (_staff("pay"), {"get": None}),
    "hr-training-list": (None, {"get": None, "post": None}),
    "hr-training-options": (None, {"get": None}),
    "hr-training": (_staff("training"), {"put": {"version": 1, "name": "x"}}),
    "hr-training-requirements": (
        _staff("training"),
        {"put": {"version": 1, "requirements": []}},
    ),
    "hr-training-session-list": (None, {"get": None, "post": None}),
    "hr-training-session": (
        _staff("session"),
        {
            "put": {
                "version": 1,
                "held_on": "2026-01-05",
                "trainer": "x",
                "employee_ids": [],
            }
        },
    ),
    "hr-training-session-hold": (
        _staff("session"),
        {"post": {"version": 1, "present_ids": []}},
    ),
    "hr-training-session-cancel": (_staff("session"), {"post": {"version": 1}}),
    "hr-skills-matrix": (None, {"get": None}),
    "hr-certificate-list": (_staff("employee"), {"get": None, "post": {}}),
    "hr-certificate-file": (_staff("certificate"), {"get": None, "post": {}}),
    "hr-certificate-withdraw": (_staff("certificate"), {"post": {"reason": "x"}}),
    "hr-item-list": (
        _staff("employee"),
        {"get": None, "post": {"label": "x", "issued_on": "2026-01-05"}},
    ),
    "hr-item-receipt": (_staff("holder"), {"get": None}),
    "hr-item-close": (
        _staff("item"),
        {"post": {"version": 1, "returned": True, "closed_on": "2026-01-06"}},
    ),
    "hr-contract-end-document": (_staff("ended"), {"get": None}),
    "hr-journey-step-list": (None, {"get": None, "post": None}),
    "hr-journey-step-adopt": (None, {"post": None}),
    "hr-journey-step": (
        _staff("step"),
        {"put": {"version": 1, "label": "x", "owner": "rh", "offset_days": 0}},
    ),
    "hr-journey-list": (None, {"get": None}),
    "hr-journey": (
        _staff("journey"),
        {
            "get": None,
            "put": {
                "version": 1,
                "day": "2026-01-05",
                "reason": "demission",
                "access": "fin_journee",
            },
        },
    ),
    "hr-journey-cancel": (_staff("journey"), {"post": {"version": 1}}),
    "hr-journey-complete": (_staff("journey"), {"post": {"version": 1}}),
    "hr-journey-task-list": (
        _staff("journey"),
        {"post": {"label": "x", "owner": "rh", "due_on": "2026-01-05"}},
    ),
    "hr-journey-task": (_staff("task"), {"post": {"version": 1, "done": True}}),
    "hr-employee-arrival": (_staff("employee"), {"post": {"day": "2026-01-05"}}),
    "hr-employee-departure": (
        _staff("employee"),
        {
            "get": None,
            "post": {
                "day": "2026-01-05",
                "reason": "demission",
                "announced_on": "2026-01-01",
                "access": "fin_journee",
            },
        },
    ),
    "hr-own-task": (_staff("task"), {"post": {"version": 1}}),
    "hr-own-certificate": (_staff("certificate"), {"get": None}),
    "hr-own-time": (None, {"get": None}),
    "hr-own-dispute": (None, {"post": None}),
    "hr-own-clock-code": (None, {"post": None}),
    "hr-own-leave": (None, {"get": None, "post": None}),
    "hr-own-leave-preview": (None, {"post": None}),
    "hr-own-leave-withdraw": (_staff("leave"), {"post": {"version": 1}}),
    "hr-own-leave-accept": (_staff("leave"), {"post": {"version": 1}}),
    "hr-loan": (_staff("shift"), {"post": {"accepted": True}}),
    "hr-own": (None, {"get": None}),
    "hr-own-week": (None, {"get": None}),
    "hr-own-private": (None, {"get": None}),
    "hr-own-notice": (_staff("employee"), {"post": {}}),
    "hr-own-document": (_staff("document"), {"get": None}),
    "hr-own-terms-file": (_staff("terms"), {"get": None}),
    "hr-own-salary": (_staff("terms"), {"post": {}}),
    "organisation": (None, {"get": None, "patch": {}}),
    "setup-status": (None, {"get": None}),
    "legal-entity-list": (None, {"get": None, "post": None}),
    "legal-entity-detail": ("entity", {"get": None, "patch": {"version": 1}}),
    "legal-entity-archive": ("entity", {"post": {"version": 1}}),
    "me-context": (None, {"get": None}),
    "establishment-list": (None, {"get": None, "post": None}),
    "establishment-detail": (
        "establishment",
        {"get": None, "patch": ESTABLISHMENT_BODY, "delete": {}},
    ),
    "establishment-logo": ("establishment", {"get": None, "post": {}, "delete": {}}),
    "establishment-activate": ("establishment", {"post": {}}),
    "establishment-suspend": ("establishment", {"post": {}}),
    "establishment-closure-check": ("establishment", {"get": None}),
    "establishment-close": ("establishment", {"post": {}}),
    "module-list": (None, {"get": None}),
    "establishment-modules": ("establishment", {"get": None}),
    "module-check": (MODULE, {"get": None}),
    "module-activate": (MODULE, {"post": {}}),
    "module-read-only": (MODULE, {"post": {}}),
    "module-deactivate": (MODULE, {"post": {}}),
    "socle-customer-list": (None, {"get": None, "post": None}),
    "socle-customer-duplicates": (None, {"post": {}}),
    "socle-customer-walk-in": (None, {"get": None}),
    "socle-customer": ("customer", {"get": None, "patch": {"version": 1}}),
    "socle-customer-archive": ("customer", {"post": {}}),
    "socle-customer-reactivate": ("customer", {"post": {}}),
    "socle-customer-anonymise": ("customer", {"post": {}}),
    "socle-customer-sensitive": (
        "customer",
        {"get": None, "put": {"birth_date": None, "nationality": "", "documents": []}},
    ),
    "socle-currency-list": (None, {"get": None, "post": None}),
    "socle-currency": ("currency", {"patch": {"name": "x"}}),
    "socle-rate-list": (None, {"get": None, "post": None}),
    "socle-conversion": (None, {"post": None}),
    "socle-family-list": (None, {"get": None, "post": None}),
    "socle-tax-list": (None, {"get": None, "post": None}),
    "socle-tax-calculate": (None, {"post": None}),
    "socle-tax": ("tax", {"get": None, "patch": {"name": "x"}}),
    "socle-tax-rate": ("tax", {"post": {"value": "16", "valid_from": "2099-01-01"}}),
    "socle-tax-close": ("tax", {"post": {}}),
    "socle-country-profile": (None, {"post": {}}),
    "socle-exemption-list": ("customer", {"get": None, "post": {"reason": "x"}}),
    "socle-exemption-end": (EXEMPTION, {"post": {}}),
    "socle-payment-method-list": (None, {"get": None, "post": None}),
    "socle-payment-method": ("payment_method", {"patch": {"name": "x"}}),
    "socle-payment-list": (None, {"get": None, "post": None}),
    "socle-payment": ("payment", {"get": None}),
    "socle-payment-validate": ("payment", {"post": {}}),
    "socle-payment-allocate": ("payment", {"post": {"oldest_first": True}}),
    "socle-payment-receipt": ("payment", {"get": None}),
    "socle-payment-reverse": ("payment", {"post": {"reason": "x"}}),
    "socle-payment-refund": ("payment", {"post": {"amount": "1", "reason": "x"}}),
    "socle-refund-request-list": (None, {"get": None}),
    "socle-refund-approve": (REFUND_REQUEST, {"post": {}}),
    "socle-refund-refuse": (REFUND_REQUEST, {"post": {}}),
    "socle-invoice-credit": ("invoice", {"post": {"reason": "x"}}),
    "socle-customer-duplicate-pairs": (None, {"get": None}),
    "socle-customer-merge": (None, {"post": None}),
    "socle-invoice-certify": ("invoice", {"post": {}}),
    "socle-invoice-split-preview": ("invoice", {"post": {"mode": "lignes", "parts": []}}),
    "socle-invoice-split": ("invoice", {"post": {"mode": "lignes", "parts": []}}),
    "socle-statement-list": (None, {"get": None, "post": None}),
    "socle-statement": (STATEMENT, {"get": None}),
    "socle-line-suggestions": (STATEMENT_LINE, {"get": None}),
    "socle-line-match": (STATEMENT_LINE, {"post": {"payment_id": str(uuid4())}}),
    "socle-line-unmatch": (STATEMENT_LINE, {"post": {}}),
    "socle-unmatched-payments": (None, {"get": None}),
    "event-list": (None, {"get": None}),
    "event-detail": (DOMAIN_EVENT, {"get": None}),
    "events-space-list": (None, {"get": None, "post": None}),
    "events-space": (
        _feast("space"),
        {"get": None, "put": {"version": 1, "code": "X", "name": "x"}},
    ),
    "events-space-status": (_feast("space"), {"post": {"version": 1, "status": "archive"}}),
    "events-space-plan": (_feast("space"), {"get": None, "post": {}}),
    "events-space-photos": (_feast("space"), {"post": {}}),
    "events-photo": (_feast("photo"), {"get": None, "delete": None}),
    "events-resource-list": (None, {"get": None, "post": None}),
    "events-resource": (
        _feast("resource"),
        {"put": {"version": 1, "name": "x", "quantity": 1}},
    ),
    "events-calendar": (None, {"get": None}),
    "events-availability": (None, {"get": None}),
    "events-options": (None, {"get": None}),
    "events-block-list": (None, {"post": None}),
    "events-block": (_feast("block"), {"delete": None}),
    "events-booking-list": (None, {"get": None, "post": None}),
    "events-booking": (_feast("booking"), {"get": None, "put": {"version": 1, **FEAST}}),
    "events-booking-option": (
        _feast("booking"),
        {
            "post": {"version": 1},
            "put": {"version": 1, "until": "2090-03-01T12:00"},
            "delete": None,
        },
    ),
    "events-booking-lose": (_feast("booking"), {"post": {"version": 1, "reason": "x"}}),
    "events-booking-reopen": (_feast("booking"), {"post": {"version": 1}}),
    "events-booking-confirm": (_feast("booking"), {"post": {"version": 1}}),
    "events-booking-cancel": (_feast("booking"), {"post": {"version": 1, "reason": "x"}}),
    "events-booking-guaranteed": (_feast("booking"), {"post": {"version": 1, "guests": 1}}),
    "events-booking-account": (_feast("booking"), {"get": None}),
    "events-booking-finish": (_feast("booking"), {"post": {"version": 1, "present": 1}}),
    "events-booking-charges": (_feast("booking"), {"post": FEAST_CHARGE}),
    "events-booking-charge": (_feast("supplement"), {"delete": None}),
    "events-booking-invoice": (_feast("booking"), {"post": {"version": 1, "total": "1"}}),
    "events-instalment-remind": (_feast("instalment"), {"post": {}}),
    "events-due": (None, {"get": None}),
    "events-lodging": (_feast("booking"), {"get": None, "put": FEAST_LODGING}),
    "events-lodging-ask": (_feast("booking"), {"post": {"version": 1}}),
    "events-lodging-release": (_feast("booking"), {"post": {"version": 1}}),
    "events-tab": (
        _feast("booking"),
        {"get": None, "put": {"version": None, "limit": "10", "items": []}},
    ),
    "events-tab-menu": (None, {"get": None}),
    "events-review": (_feast("booking"), {"get": None}),
    "events-report": (None, {"get": None}),
    "events-report-export": (None, {"get": None}),
    "events-team-list": (None, {"get": None, "put": None}),
    "events-sheet-list": (None, {"get": None}),
    "events-sheet": (
        _feast("booking"),
        {"get": None, "post": {}, "put": {"version": 1, "items": []}, "delete": None},
    ),
    "events-sheet-publish": (_feast("booking"), {"post": {"version": 1}}),
    "events-sheet-acknowledge": (_feast("booking"), {"post": {"number": 1, "team": "salle"}}),
    "events-sheet-step": (_feast("booking"), {"post": {"key": str(uuid4()), "done": True}}),
    "events-sheet-pdf": (_feast("sheet"), {"get": None}),
    "events-sheet-plan": (_feast("plan"), {"get": None}),
    "events-today": (None, {"get": None}),
    "events-booking-start": (_feast("booking"), {"post": {"version": 1}}),
    "events-booking-extend": (
        _feast("booking"),
        {"post": {"version": 1, "slot_id": str(uuid4()), "ends_at": "2090-03-08T23:30"}},
    ),
    "events-booking-consume": (
        _feast("booking"),
        {"post": {"service_id": str(uuid4()), "quantity": "1"}},
    ),
    "events-booking-end": (_feast("booking"), {"post": {"version": 1, "present": 1}}),
    "events-booking-slots": (_feast("booking"), {"post": FEAST_SLOT}),
    "events-offers": (None, {"get": None}),
    "events-service-list": (None, {"post": None}),
    "events-service": (_feast("service"), {"put": {"version": 1, **FEAST_SERVICE}}),
    "events-service-archive": (_feast("service"), {"post": {"version": 1, "archived": True}}),
    "events-package-list": (None, {"post": None}),
    "events-package": (_feast("package"), {"put": {"version": 1, "name": "x", "lines": []}}),
    "events-package-archive": (_feast("package"), {"post": {"version": 1, "archived": True}}),
    "events-terms-list": (None, {"post": None}),
    "events-terms": (_feast("terms"), {"put": {"version": 1, **FEAST_TERMS}}),
    "events-terms-archive": (_feast("terms"), {"post": {"version": 1, "archived": True}}),
    "events-booking-quotes": (_feast("booking"), {"post": {}}),
    "events-booking-room-prices": (_feast("booking"), {"get": None}),
    "events-quote": (
        _feast("quote"),
        {"get": None, "patch": {"version": 1, "guests": 1, "lines": []}, "delete": None},
    ),
    "events-quote-send": (_feast("quote"), {"post": {"version": 1, "channel": "main_propre"}}),
    "events-quote-accept": (_feast("quote"), {"post": {}}),
    "events-quote-refuse": (_feast("quote"), {"post": {"version": 1, "reason": "x"}}),
    "events-quote-revise": (_feast("quote"), {"post": {}}),
    "events-quote-approval": (_feast("quote"), {"post": {"version": 1}, "delete": None}),
    "events-quote-document": (_feast("quote"), {"get": None}),
    "events-quote-contract": (_feast("quote"), {"get": None}),
    "events-quote-agreement": (_feast("quote"), {"get": None}),
    "events-booking-slot": (
        _feast("slot"),
        {"put": {"version": 1, **FEAST_SLOT}, "delete": None},
    ),
    "crm-profile-list": (None, {"get": None}),
    "crm-profile": ("customer", {"get": None}),
    "crm-profile-summary": ("customer", {"get": None}),
    "crm-profile-timeline": ("customer", {"get": None}),
    "crm-profile-amounts": ("customer", {"get": None}),
    "crm-history-rebuild": (None, {"post": {}}),
    "crm-preference-type-list": (
        None,
        {"get": None, "post": {"family": "chambre", "label": "Balcon"}},
    ),
    "crm-preference-type-review": (lambda tenant: ["x"], {"post": {"approved": True}}),
    "crm-customer-preferences": (
        "customer",
        {"get": None, "post": {"code": "lit_double", "source": "client"}},
    ),
    "crm-customer-birthday": ("customer", {"put": {"day": 14, "month": 3}, "delete": None}),
    "crm-customer-notes": ("customer", {"get": None, "post": {"body": "Aime le lac"}}),
    "crm-preference": (_known("taste"), {"delete": None}),
    "crm-preference-confirm": (_known("taste"), {"post": {}}),
    "crm-dashboard": (None, {"get": None}),
    "crm-segment-list": (None, {"get": None, "post": {"name": "Essai", "rule": SEGMENT_RULE}}),
    "crm-segment-options": (None, {"get": None}),
    "crm-segment-preview": (None, {"post": {"rule": SEGMENT_RULE}}),
    "crm-segment": (
        _segment("brouillon"),
        {
            "get": None,
            "put": {"name": "Autre", "rule": SEGMENT_RULE, "version": 1},
            "delete": None,
        },
    ),
    "crm-segment-activate": (_segment("brouillon"), {"post": {}}),
    "crm-segment-refresh": (_segment(), {"post": {}}),
    "crm-segment-archive": (_segment(), {"post": {}}),
    "crm-segment-freeze": (_segment(), {"post": {"name": "Liste"}}),
    "crm-segment-export": (_segment(), {"post": {"reason": "Essai", "purpose": "offres"}}),
    "crm-segment-members": (_segment(), {"get": None}),
    "crm-segment-reason": (_segment("client"), {"get": None}),
    "crm-customer-segments": ("customer", {"get": None}),
    "crm-template-list": (None, {"get": None, "post": CAMPAIGN}),
    "crm-template": (
        _letter("modele"),
        {"get": None, "put": {"version": 1, "name": "Autre", "contents": LETTER}},
    ),
    "crm-template-publish": (_letter("modele"), {"post": {"version": 1}}),
    "crm-template-archive": (_letter("modele"), {"post": {"version": 1}}),
    "crm-mail-images": (None, {"post": {}}),
    "crm-mail-image": (_letter("image"), {"get": None}),
    "crm-mail-preview": (
        None,
        {"post": {"purpose": "offres", "language": "fr", "content": LETTER["fr"]}},
    ),
    "crm-mail-sender": (
        None,
        {
            "get": None,
            "put": {"address": "a@hotel.example.com", "dkim_selector": "s1", "version": 0},
        },
    ),
    "crm-mail-sender-verify": (None, {"post": {}}),
    "crm-campaign-list": (None, {"get": None, "post": CAMPAIGN}),
    "crm-campaign-options": (None, {"get": None}),
    "crm-campaign-offer": (None, {"get": None}),
    "crm-campaign": (
        _letter(),
        {"get": None, "put": {**CAMPAIGN, "version": 1}, "delete": {"version": 1}},
    ),
    "crm-campaign-audience": (_letter("en_cours"), {"get": None}),
    "crm-campaign-submit": (_letter(), {"post": {"version": 1}}),
    "crm-campaign-reopen": (_letter("programmee"), {"post": {"version": 1}}),
    "crm-campaign-pause": (_letter("en_cours"), {"post": {"version": 1}}),
    "crm-campaign-resume": (_letter("suspendue"), {"post": {"version": 1}}),
    "crm-campaign-stop": (_letter("en_cours"), {"post": {"version": 1}}),
    "crm-campaign-copy": (_letter(), {"post": {}}),
    "crm-campaign-test": (_letter(), {"post": {"language": "fr"}}),
    "crm-campaign-report": (_letter("terminee"), {"get": None}),
    "crm-automation-list": (None, {"get": None, "post": AUTOMATION}),
    "crm-automation": (
        _automation(),
        {"get": None, "put": {**AUTOMATION, "version": 1}, "delete": {"version": 1}},
    ),
    "crm-automation-activate": (_automation(), {"post": {"version": 1}}),
    "crm-automation-reopen": (_automation("programmee"), {"post": {"version": 1}}),
    "crm-automation-pause": (_automation("en_cours"), {"post": {"version": 1}}),
    "crm-automation-resume": (_automation("suspendue"), {"post": {"version": 1}}),
    "crm-automation-stop": (_automation("en_cours"), {"post": {"version": 1}}),
    "crm-automation-copy": (_automation(), {"post": {}}),
    "crm-automation-test": (_automation(), {"post": {"language": "fr"}}),
    "crm-automation-report": (_automation("arretee"), {"get": None}),
    "crm-loyalty-program": (None, {"get": None, "post": {}}),
    "crm-loyalty-draft": (None, {"put": LOYALTY, "delete": {"version": 1}}),
    "crm-loyalty-publish": (None, {"post": {"version": 1, "valid_from": "2026-01-01"}}),
    "crm-loyalty-end": (None, {"post": {"ends_on": None}}),
    "crm-loyalty-house": (None, {"post": {"joins": True, "day": "2026-01-01"}}),
    "crm-loyalty-simulation": (None, {"get": None}),
    "crm-loyalty-account-list": (
        None,
        {
            "get": None,
            "post": {"customer_id": str(uuid4()), "method": "papier", "terms_number": 1},
        },
    ),
    "crm-loyalty-account": (_member, {"get": None}),
    "crm-loyalty-movements": (_member, {"get": None}),
    "crm-loyalty-adjust": (_member, {"post": {"version": 1, "points": 5, "reason": "Essai"}}),
    "crm-loyalty-status": (
        _member,
        {"post": {"version": 1, "status": "suspendu", "reason": "Essai"}},
    ),
    "crm-loyalty-staff": (_member, {"post": {"version": 1, "user_id": None}}),
    "crm-loyalty-colleagues": (None, {"get": None}),
    "crm-loyalty-customer": ("customer", {"get": None}),
    "crm-loyalty-holds": (
        None,
        {
            "get": None,
            "post": {
                "account_id": str(uuid4()),
                "context": "folio",
                "ref": str(uuid4()),
                "points": 1,
            },
        },
    ),
    "crm-loyalty-hold-code": (_hold, {"post": {}}),
    "crm-loyalty-hold-confirm": (_hold, {"post": {"proof": "piece_identite"}}),
    "crm-loyalty-hold-release": (_hold, {"post": {}}),
    "crm-loyalty-upgrades": (RESERVATION, {"get": None}),
    "crm-loyalty-values": (None, {"get": None}),
    "crm-reports": (None, {"get": None}),
    "crm-survey-list": (None, {"get": None, "post": {**SURVEY, "variant": "repas"}}),
    "crm-survey": (_opinion("brouillon"), {"get": None, "put": {**SURVEY, "version": 1}}),
    "crm-survey-activate": (_opinion("brouillon"), {"post": {"version": 1}}),
    "crm-survey-archive": (_opinion("brouillon"), {"post": {"version": 1}}),
    "crm-survey-copy": (_opinion("brouillon"), {"post": {}}),
    "crm-survey-poster": (_opinion("actif"), {"get": None}),
    "crm-survey-results": (_opinion("actif"), {"get": None}),
    "crm-response-list": (None, {"get": None}),
    "crm-response-hide": (_opinion("reponse"), {"post": {"reason": "Essai"}}),
    "crm-response-complaint": (_opinion("reponse"), {"post": {}}),
    "crm-review-list": (None, {"get": None, "post": REVIEW}),
    "crm-review-summary": (None, {"get": None}),
    "crm-review-import": (None, {"post": {}}),
    "crm-review-answer": (
        _opinion("avis"),
        {"post": {"body": "Pardon", "answered_on": "2026-01-06"}},
    ),
    "crm-review-hide": (_opinion("avis"), {"post": {"reason": "Essai"}}),
    "crm-review-complaint": (_opinion("avis"), {"post": {}}),
    "crm-complaint-list": (None, {"get": None, "post": {**COMPLAINT, "contact_name": "M. K."}}),
    "crm-complaint-options": (None, {"get": None}),
    "crm-complaint": (
        _known("complaint"),
        {
            "get": None,
            "put": {
                "version": 1,
                "category": "bruit",
                "priority": "haute",
                "place": "Bar",
                "reserved": False,
                "contact_name": "M. K.",
            },
        },
    ),
    "crm-complaint-assign": (_known("complaint"), {"post": {"version": 1}}),
    "crm-complaint-action": (_known("complaint"), {"post": {"version": 1, "body": "Fait"}}),
    "crm-complaint-reply": (
        _known("complaint"),
        {"post": {"version": 1, "body": "Pardon", "channel": "telephone"}},
    ),
    "crm-complaint-resolve": (
        _known("complaint"),
        {"post": {"version": 1, "category": "bruit", "cause": "Fête"}},
    ),
    "crm-complaint-escalate": (_known("complaint"), {"post": {"version": 1, "reason": "Grave"}}),
    "crm-complaint-reopen": (_known("complaint"), {"post": {"version": 1, "reason": "Encore"}}),
    "crm-complaint-close": (_known("complaint"), {"post": {"version": 1}}),
    "crm-complaint-repair": (
        _known("complaint"),
        {
            "post": {
                "version": 1,
                "description": "Fuite",
                "location_id": str(uuid4()),
                "family_id": str(uuid4()),
            }
        },
    ),
    "crm-complaint-gesture": (
        _known("complaint"),
        {"post": {"version": 1, "kind": "remise", "amount": "5", "reason": "Excuses"}},
    ),
    "crm-complaint-photos": (_known("complaint"), {"post": None}),
    "crm-gesture-done": (_known("gesture"), {"post": {"reference": "FAC-1"}}),
    "crm-gesture-drop": (_known("gesture"), {"post": {}}),
    "crm-complaint-photo": (_known("photo"), {"get": None}),
    "crm-note": (_known("note"), {"put": {"body": "Aime la vue"}}),
    "crm-note-replace": (_known("note"), {"post": {"body": "Aime la vue"}}),
    "crm-note-hide": (_known("note"), {"post": {"reason": "Déplacée"}}),
    "crm-data-request-list": (
        None,
        {
            "get": None,
            "post": {
                "customer_id": str(uuid4()),
                "kind": "acces",
                "received_on": "2026-01-05",
                "identity_checked": True,
            },
        },
    ),
    "crm-data-request-file": (_known("request"), {"post": {}}),
    "crm-data-request-close": (_known("request"), {"post": {}}),
    "crm-customer-consents": (
        "customer",
        {
            "get": None,
            "post": {
                "method": "tablette",
                "answers": [
                    {
                        "contact_id": str(uuid4()),
                        "text_id": str(uuid4()),
                        "channel": "email",
                        "decision": "accord",
                    }
                ],
            },
        },
    ),
    "crm-consent-questions": ("customer", {"get": None}),
    "crm-consent-withdraw": ("customer", {"post": {}}),
    "crm-consent-pass": ("customer", {"post": {"source_module": "pms", "source_ref": "x"}}),
    "crm-preference-link": ("customer", {"post": {}}),
    "crm-consent-papers": (None, {"post": None}),
    "crm-consent-journal": (None, {"get": None}),
    "crm-consent-import": (None, {"post": None}),
    "crm-consent-paper": (_consent("event"), {"get": None}),
    "crm-suppressions": (None, {"get": None}),
    "crm-text-list": (None, {"get": None, "post": None}),
    "crm-text": (
        _consent("text"),
        {
            "put": {"revision": 1, "body": "x", "legal_entity_ids": [str(uuid4())]},
            "delete": None,
        },
    ),
    "crm-text-publish": (_consent("text"), {"post": {"revision": 1}}),
    "crm-text-withdraw": (_consent("text"), {"post": {"revision": 1}}),
    "laundry-balances": (None, {"get": None}),
    "laundry-options": (None, {"get": None}),
    "laundry-type-list": (None, {"get": None, "post": None}),
    "laundry-type": (_linen("type"), {"put": {"version": 1, "name": "x", "allotments": []}}),
    "laundry-type-archive": (_linen("type"), {"post": {"version": 1, "archived": True}}),
    "laundry-place-list": (None, {"get": None, "post": None}),
    "laundry-place": (_linen("place"), {"put": {"version": 1, "name": "x", "state": "sale"}}),
    "laundry-place-archive": (_linen("place"), {"post": {"version": 1, "archived": True}}),
    "laundry-movement-list": (None, {"get": None, "post": None}),
    "laundry-movement-reverse": (_linen("movement"), {"post": {"reason": "x"}}),
    "laundry-discard-list": (None, {"get": None, "post": None}),
    "laundry-discard-approve": (_linen("discard"), {"post": {}}),
    "laundry-discard-refuse": (_linen("discard"), {"post": {"reason": "x"}}),
    "laundry-provider-list": (None, {"get": None}),
    "laundry-batch-list": (None, {"get": None, "post": None}),
    "laundry-billing": (None, {"get": None, "post": None}),
    "laundry-billing-providers": (None, {"get": None}),
    "laundry-batch": (
        _linen("batch"),
        {
            "get": None,
            "put": {
                "version": 1,
                "from_place_id": str(uuid4()),
                "to_place_id": str(uuid4()),
                "lines": [],
            },
        },
    ),
    "laundry-batch-send": (_linen("batch"), {"post": {"version": 1}}),
    "laundry-batch-receive": (_linen("batch"), {"post": {"version": 1, "lines": []}}),
    "laundry-batch-settle": (
        _linen("batch"),
        {
            "post": {
                "gesture_id": str(uuid4()),
                "line_id": str(uuid4()),
                "outcome": "rendu",
                "quantity": 1,
            }
        },
    ),
    "laundry-batch-close": (_linen("batch"), {"post": {"version": 1}}),
    "laundry-batch-cancel": (_linen("batch"), {"post": {"reason": "x"}}),
    "laundry-batch-slip": (_linen("batch"), {"get": None}),
    "laundry-batch-unbill": (_linen("batch"), {"post": {}}),
    "laundry-article-list": (None, {"get": None, "post": None}),
    "laundry-article": (
        _ticket("article"),
        {"put": {"version": 1, "name": "x", "sales_family": "services", "prices": []}},
    ),
    "laundry-article-archive": (_ticket("article"), {"post": {"version": 1, "archived": True}}),
    "laundry-ticket-list": (None, {"get": None, "post": None}),
    "laundry-ticket-options": (None, {"get": None}),
    "laundry-ticket-stays": (None, {"get": None}),
    "laundry-ticket-customers": (None, {"get": None}),
    "laundry-ticket-preview": (None, {"post": None}),
    "laundry-ticket-claim-decide": (
        _ticket("claim"),
        {"post": {"outcome": "refuse", "decision": "x"}},
    ),
    "laundry-ticket-photo": (_ticket("photo"), {"get": None}),
    "laundry-ticket": (_ticket("ticket"), {"get": None, "put": {"version": 1, "lines": []}}),
    "laundry-ticket-confirm": (
        _ticket("ticket"),
        {"post": {"version": 1, "settlement": "direct"}},
    ),
    "laundry-ticket-promise": (
        _ticket("ticket"),
        {"post": {"version": 1, "promised_at": "2090-01-01T10:00"}},
    ),
    "laundry-ticket-start": (_ticket("ticket"), {"post": {"version": 1}}),
    "laundry-ticket-ready": (_ticket("ticket"), {"post": {"version": 1, "counted": 1}}),
    "laundry-ticket-bill": (_ticket("ticket"), {"post": {}}),
    "laundry-ticket-hand-over": (_ticket("ticket"), {"post": {"version": 1, "handed_to": "x"}}),
    "laundry-ticket-leaving": (_ticket("ticket"), {"post": {"leaving": "garder"}}),
    "laundry-ticket-correct": (
        _ticket("ticket"),
        {"post": {"version": 1, "lines": [], "reason": "x"}},
    ),
    "laundry-ticket-cancel": (_ticket("ticket"), {"post": {"reason": "x"}}),
    "laundry-ticket-give-up": (_ticket("ticket"), {"post": {"reason": "x"}}),
    "laundry-ticket-claim": (
        _ticket("ticket"),
        {
            "post": {
                "version": 1,
                "line_id": str(uuid4()),
                "kind": "perte",
                "quantity": 1,
                "declaration": "x",
            }
        },
    ),
    "laundry-ticket-photos": (_ticket("ticket"), {"post": None}),
    "laundry-ticket-slip": (_ticket("ticket"), {"get": None}),
    "laundry-ticket-labels": (_ticket("ticket"), {"get": None}),
    "laundry-supply": (None, {"get": None}),
    "laundry-purchase": (None, {"post": None}),
    "laundry-program-list": (None, {"get": None, "post": None}),
    "laundry-program": (
        _supply("program"),
        {"put": {"version": 1, "name": "x", "basis": "cycle", "products": []}},
    ),
    "laundry-program-archive": (_supply("program"), {"post": {"version": 1, "archived": True}}),
    "laundry-uniform-list": (None, {"get": None, "post": None}),
    "laundry-uniform-people": (None, {"get": None}),
    "laundry-uniform-return": (
        _supply("uniform"),
        {"post": {"gesture_id": str(uuid4()), "quantity": 1, "to_place_id": str(uuid4())}},
    ),
    "laundry-uniform-swap": (
        _supply("uniform"),
        {
            "post": {
                "gesture_id": str(uuid4()),
                "quantity": 1,
                "dirty_place_id": str(uuid4()),
                "clean_place_id": str(uuid4()),
            }
        },
    ),
    "laundry-uniform-lost": (
        _supply("uniform"),
        {"post": {"gesture_id": str(uuid4()), "quantity": 1, "cause": "perte", "reason": "x"}},
    ),
    "laundry-uniform-signature": (_supply("uniform"), {"get": None}),
    "laundry-report": (None, {"get": None}),
    "laundry-count-list": (None, {"get": None, "post": None}),
    "laundry-count": (_linen("count"), {"get": None}),
    "laundry-count-lines": (_linen("count"), {"put": {"lines": []}}),
    "laundry-count-submit": (_linen("count"), {"post": {}}),
    "laundry-count-approve": (_linen("count"), {"post": {"version": 1}}),
    "laundry-count-reopen": (_linen("count"), {"post": {"version": 1}}),
    "laundry-count-cancel": (_linen("count"), {"post": {"reason": "x"}}),
    "maintenance-board": (None, {"get": None}),
    "maintenance-planning": (None, {"get": None}),
    "maintenance-photo": (_upkeep("photo"), {"get": None}),
    "maintenance-location-list": (None, {"get": None, "post": None}),
    "maintenance-location-rooms": (None, {"post": None}),
    "maintenance-location": (
        _upkeep("location"),
        {"put": {"version": 1, "name": "x", "kind": "local"}, "delete": {}},
    ),
    "maintenance-location-archive": (_upkeep("location"), {"post": {"version": 1}}),
    "maintenance-location-reactivate": (_upkeep("location"), {"post": {"version": 1}}),
    "maintenance-family-list": (None, {"get": None, "post": None}),
    "maintenance-family": (_upkeep("family"), {"put": {"version": 1, "name": "x"}}),
    "maintenance-team-list": (None, {"get": None, "post": None}),
    "maintenance-team": (_upkeep("team"), {"put": {"version": 1, "name": "x", "user_ids": []}}),
    "maintenance-equipment-list": (None, {"get": None, "post": None}),
    "maintenance-equipment-options": (None, {"get": None}),
    "maintenance-equipment": (
        _upkeep("equipment"),
        {
            "get": None,
            "put": {
                "version": 1,
                "name": "x",
                "family_id": str(uuid4()),
                "criticality": "ordinaire",
            },
            "delete": {},
        },
    ),
    "maintenance-equipment-move": (_upkeep("equipment"), {"post": {"version": 1}}),
    "maintenance-equipment-status": (
        _upkeep("equipment"),
        {"post": {"version": 1, "status": "en_panne"}},
    ),
    "maintenance-equipment-history": (_upkeep("equipment"), {"get": None}),
    "maintenance-equipment-readings": (_upkeep("equipment"), {"post": {"value": "1"}}),
    "maintenance-equipment-photo": (_upkeep("equipment"), {"get": None, "post": {}}),
    "maintenance-equipment-manual": (_upkeep("equipment"), {"get": None, "post": {}}),
    "maintenance-plan-list": (None, {"get": None, "post": None}),
    "maintenance-plan-options": (None, {"get": None}),
    "maintenance-plan-load": (None, {"get": None}),
    "maintenance-plan-run": (None, {"post": {}}),
    "maintenance-plan": (
        _upkeep("plan"),
        {"get": None, "put": {"version": 1, "name": "x", "scope": "lieu"}},
    ),
    "maintenance-plan-archive": (_upkeep("plan"), {"post": {"version": 1, "archived": True}}),
    "maintenance-plan-skip": (_upkeep("plan"), {"post": {"version": 1, "reason": "x"}}),
    "maintenance-contract-list": (None, {"get": None, "post": None}),
    "maintenance-contract-options": (None, {"get": None}),
    "maintenance-contract": (
        _upkeep("contract"),
        {"get": None, "put": {"version": 1, "name": "x", "starts_on": "2026-01-01"}},
    ),
    "maintenance-contract-archive": (
        _upkeep("contract"),
        {"post": {"version": 1, "archived": True}},
    ),
    "maintenance-contract-file": (_upkeep("contract"), {"get": None, "post": {}}),
    "maintenance-inspection-list": (None, {"get": None, "post": None}),
    "maintenance-inspection": (
        _upkeep("inspection"),
        {
            "get": None,
            "put": {
                "version": 1,
                "name": "x",
                "interval_months": 12,
                "next_due_on": "2030-01-01",
            },
        },
    ),
    "maintenance-inspection-archive": (
        _upkeep("inspection"),
        {"post": {"version": 1, "archived": True, "reason": "x"}},
    ),
    "maintenance-inspection-reports": (_upkeep("inspection"), {"post": {}}),
    "maintenance-inspection-report": (_upkeep("report"), {"get": None}),
    "maintenance-request-list": (None, {"get": None, "post": None}),
    "maintenance-request-options": (None, {"get": None}),
    "maintenance-request-similar": (None, {"get": None}),
    "maintenance-request": (_upkeep("request"), {"get": None}),
    "maintenance-request-join": (_upkeep("request"), {"post": {}}),
    "maintenance-request-assign": (_upkeep("request"), {"post": {"version": 1}}),
    "maintenance-request-priority": (
        _upkeep("request"),
        {"post": {"version": 1, "priority": "basse"}},
    ),
    "maintenance-request-reject": (
        _upkeep("request"),
        {"post": {"version": 1, "reason": "x"}},
    ),
    "maintenance-request-reopen": (_upkeep("request"), {"post": {"reason": "x"}}),
    "maintenance-request-photos": (_upkeep("request"), {"post": {}}),
    "maintenance-order-list": (None, {"get": None, "post": None}),
    "maintenance-order-options": (None, {"get": None}),
    "maintenance-order": (
        _upkeep("order"),
        {
            "get": None,
            "put": {"version": 1, "title": "x", "kind": "correctif", "priority": "basse"},
        },
    ),
    "maintenance-order-plan": (_upkeep("order"), {"post": {"version": 1}}),
    "maintenance-order-start": (_upkeep("order"), {"post": {}}),
    "maintenance-order-pause": (_upkeep("order"), {"post": {"reason": "pause"}}),
    "maintenance-order-finish": (_upkeep("order"), {"post": {}}),
    "maintenance-order-check": (_upkeep("order"), {"post": {"version": 1, "accepted": True}}),
    "maintenance-order-close": (_upkeep("order"), {"post": {"version": 1}}),
    "maintenance-order-cancel": (_upkeep("order"), {"post": {"version": 1, "reason": "x"}}),
    "maintenance-order-times": (
        _upkeep("order"),
        {"post": {"started_at": "2026-01-01T08:00:00Z", "ended_at": "2026-01-01T09:00:00Z"}},
    ),
    "maintenance-order-block-room": (_upkeep("order"), {"post": {}, "delete": {}}),
    "maintenance-my-work": (None, {"get": None}),
    "maintenance-order-gestures": (
        _upkeep("order"),
        {
            "post": {
                "gesture_id": str(uuid4()),
                "kind": "commencer",
                "at": "2026-01-05T08:00:00Z",
                "sent_at": "2026-01-05T08:00:00Z",
            }
        },
    ),
    "maintenance-order-photos": (_upkeep("order"), {"post": {}}),
    "maintenance-order-task": (_upkeep("task"), {"put": {"state": "faite"}}),
    "maintenance-order-time": (_upkeep("time"), {"delete": {}}),
    "maintenance-part-options": (None, {"get": None}),
    "maintenance-provider-invoices": (None, {"get": None}),
    "maintenance-reports": (None, {"get": None}),
    "maintenance-order-parts": (
        _upkeep("order"),
        {"post": {"operation_id": str(uuid4()), "quantity": "1", "label": "x"}},
    ),
    "maintenance-order-part": (_upkeep("part"), {"put": {"used": "0"}}),
    "maintenance-order-part-requests": (
        _upkeep("order"),
        {
            "post": {
                "operation_id": str(uuid4()),
                "department_id": str(uuid4()),
                "needed_on": "2026-01-05",
                "lines": [{"label": "x", "quantity": "1"}],
            }
        },
    ),
    "maintenance-order-costs": (_upkeep("order"), {"get": None}),
    "maintenance-order-expenses": (_upkeep("order"), {"post": {"amount": "1", "label": "x"}}),
    "maintenance-order-expense": (_upkeep("expense"), {"delete": {}}),
    "maintenance-order-slip": (_upkeep("slip"), {"get": None}),
    "inventory-item-list": (None, {"get": None, "post": None}),
    "inventory-item": (_stock("item"), {"patch": {"version": 1, "name": "x"}}),
    "inventory-item-archive": (_stock("item"), {"post": {}}),
    "inventory-item-reactivate": (_stock("item"), {"post": {}}),
    "inventory-warehouse-list": (None, {"get": None, "post": None}),
    "inventory-warehouse": (_stock("warehouse"), {"patch": {"version": 1, "name": "x"}}),
    "inventory-warehouse-archive": (_stock("warehouse"), {"post": {}}),
    "inventory-warehouse-reactivate": (_stock("warehouse"), {"post": {}}),
    "inventory-batch-list": (None, {"get": None, "post": None}),
    "inventory-batch": (
        _stock("batch"),
        {"patch": {"version": 2, "expires_on": "2099-02-01"}},
    ),
    "inventory-movement-list": (None, {"get": None, "post": None}),
    "inventory-movement-reverse": (_stock("movement"), {"post": {"reason": "x"}}),
    "inventory-report": (None, {"get": None}),
    "inventory-report-export": (None, {"get": None}),
    "inventory-count-list": (None, {"get": None, "post": None}),
    "inventory-count": (_stock("count"), {"get": None}),
    "inventory-count-lines": (_stock("count"), {"put": {"lines": []}}),
    "inventory-count-submit": (_stock("count"), {"post": {}}),
    "inventory-count-reopen": (_stock("count"), {"post": {"version": 1}}),
    "inventory-count-validate": (_stock("count"), {"post": {"version": 1}}),
    "inventory-count-cancel": (_stock("count"), {"post": {"reason": "x"}}),
    "purchasing-setup": (None, {"get": None}),
    "purchasing-category-list": (None, {"post": None}),
    "purchasing-category": (_buying("category"), {"patch": {"version": 1, "name": "x"}}),
    "purchasing-term-list": (None, {"post": None}),
    "purchasing-term": (_buying("term"), {"patch": {"version": 1, "name": "x"}}),
    "accounting-ledger": (None, {"get": None, "post": None}),
    "accounting-ledger-activate": (None, {"post": None}),
    "accounting-account-list": (None, {"get": None, "post": None}),
    "accounting-account-import": (None, {"post": None}),
    "accounting-account": (_books("account"), {"patch": {"version": 1}}),
    "accounting-account-status": (_books("account"), {"post": {"version": 1, "status": "ferme"}}),
    "accounting-journal-list": (None, {"get": None, "post": None}),
    "accounting-journal": (_books("journal"), {"patch": {"version": 1}}),
    "accounting-year-list": (None, {"get": None, "post": None}),
    "accounting-period-checks": (_books("period"), {"get": None}),
    "accounting-period-open": (_books("period"), {"post": {"version": 1}}),
    "accounting-period-close": (_books("period"), {"post": {"version": 1}}),
    "accounting-period-reopen": (_books("period"), {"post": {"version": 1, "reason": "x"}}),
    "accounting-period-reopen-confirm": (_books("period"), {"post": {"version": 1}}),
    "accounting-period-reopen-cancel": (_books("period"), {"post": {"version": 1}}),
    "accounting-department-list": (None, {"get": None, "post": None}),
    "accounting-department-defaults": (None, {"post": None}),
    "accounting-department": (_books("department"), {"patch": {"version": 1}}),
    "accounting-third-party-list": (None, {"get": None, "post": None}),
    "accounting-third-party": (_books("party"), {"patch": {"version": 1}}),
    "accounting-entry-list": (None, {"get": None, "post": None}),
    "accounting-entry-setup": (None, {"get": None}),
    "accounting-entry-rate": (None, {"get": None}),
    "accounting-entry-batch": (None, {"post": None}),
    "accounting-entry": (
        _books("entry"),
        {"get": None, "put": {"version": 1}, "delete": {"version": 1}},
    ),
    "accounting-entry-submit": (_books("entry"), {"post": {"version": 1}}),
    "accounting-entry-validate": (_books("entry"), {"post": {"version": 1}}),
    "accounting-entry-send-back": (_books("entry"), {"post": {"version": 1, "reason": "x"}}),
    "accounting-entry-correct": (_books("entry"), {"post": {"version": 1, "reason": "x"}}),
    "accounting-entry-file-list": (_books("entry"), {"post": None}),
    "accounting-entry-file": (_books("file"), {"get": None, "delete": {}}),
    "accounting-source-document-list": (None, {"get": None}),
    "accounting-source-document-summary": (None, {"get": None}),
    "accounting-source-document-replay-all": (None, {"post": None}),
    "accounting-source-document-discard-all": (None, {"post": None}),
    "accounting-source-document-replay": (_books("document"), {"post": None}),
    "accounting-source-document-discard": (_books("document"), {"post": {"reason": "x"}}),
    "accounting-rule-list": (None, {"get": None, "post": None}),
    "accounting-rule-setup": (None, {"get": None}),
    "accounting-rule-defaults": (None, {"post": None}),
    "accounting-rule-test-all": (None, {"post": None}),
    "accounting-rule-publish-all": (None, {"post": None}),
    "accounting-rule": (
        _books("rule"),
        {
            "patch": {"version": 1, "valid_from": "2026-01-01", "lines": []},
            "delete": {"version": 1},
        },
    ),
    "accounting-rule-test": (_books("rule"), {"post": None}),
    "accounting-rule-publish": (_books("rule"), {"post": None}),
    "accounting-matching-list": (None, {"get": None, "post": None}),
    "accounting-matching-open-lines": (None, {"get": None}),
    "accounting-matching-waiting": (None, {"get": None}),
    "accounting-matching-auto": (None, {"post": None}),
    "accounting-matching-undo": (_books("matching"), {"post": {"reason": "x"}}),
    "accounting-aging": (None, {"get": None}),
    "accounting-opening": (None, {"get": None, "post": None}),
    "accounting-stock-family-list": (None, {"get": None, "put": None}),
    "accounting-creditor-list": (None, {"get": None}),
    "accounting-expense-list": (None, {"get": None, "post": None}),
    "accounting-expense-setup": (None, {"get": None}),
    "accounting-expense": (
        _books("expense"),
        {"get": None, "put": {"version": 1}, "delete": {}},
    ),
    "accounting-expense-file": (_books("expense"), {"get": None, "post": None}),
    "accounting-expense-submit": (_books("expense"), {"post": {"version": 1}}),
    "accounting-expense-approve": (_books("expense"), {"post": {"version": 1}}),
    "accounting-expense-refuse": (_books("expense"), {"post": {"version": 1, "reason": "x"}}),
    "accounting-expense-cancel": (_books("expense"), {"post": {"version": 1, "reason": "x"}}),
    "accounting-payable-list": (None, {"get": None}),
    "accounting-payment-order-list": (None, {"get": None, "post": None}),
    "accounting-payment-order": (_books("payment"), {"get": None, "put": {"version": 1}}),
    "accounting-payment-order-submit": (_books("payment"), {"post": {"version": 1}}),
    "accounting-payment-order-cancel": (
        _books("payment"),
        {"post": {"version": 1, "reason": "x"}},
    ),
    "accounting-payment-order-execute": (_books("payment"), {"post": {"version": 1}}),
    "accounting-payment-order-file": (_books("payment"), {"post": None}),
    "accounting-payment-order-confirm": (_books("payment"), {"post": {"version": 1}}),
    "accounting-payment-order-reverse": (
        _books("payment"),
        {"post": {"version": 1, "reason": "x"}},
    ),
    "accounting-balance": (None, {"get": None}),
    "accounting-treasury": (None, {"get": None}),
    "accounting-treasury-account": (_books("bank"), {"put": {"bank": "X"}}),
    "accounting-treasury-read": (_books("bank"), {"post": None}),
    "accounting-bank-statement-list": (None, {"get": None, "post": None}),
    "accounting-bank-statement": (_books("statement"), {"get": None, "delete": None}),
    "accounting-bank-statement-match": (
        _books("statement"),
        {"post": {"line_ids": [], "entry_line_ids": []}},
    ),
    "accounting-bank-statement-match-exact": (_books("statement"), {"post": None}),
    "accounting-bank-statement-entry": (
        _books("statement"),
        {"post": {"line_id": str(uuid4()), "parts": []}},
    ),
    "accounting-bank-statement-clearing": (_books("statement"), {"get": None}),
    "accounting-bank-statement-close": (_books("statement"), {"post": {"version": 1}}),
    "accounting-bank-pointing-undo": (_books("pointing"), {"post": {"reason": "x"}}),
    "accounting-tax-return-list": (None, {"get": None, "post": {"ends_on": "2020-01-31"}}),
    "accounting-year-closing": (_books("year"), {"get": None, "post": None}),
    "accounting-year-closing-confirm": (_books("year"), {"post": {"version": 1}}),
    "accounting-year-closing-cancel": (_books("year"), {"post": {"version": 1}}),
    "accounting-year-review": (_books("year"), {"post": {}}),
    "accounting-year-work": (
        _books("work"),
        {"get": None, "post": None, "put": {"state": "fait"}},
    ),
    "accounting-year-conversion": (_books("year"), {"post": None}),
    "accounting-year-opening": (_books("year"), {"get": None}),
    "accounting-year-appropriation": (_books("year"), {"post": None}),
    "accounting-year-annexes": (_books("year"), {"get": None}),
    "accounting-year-note": (_books("note"), {"put": {"text": "x"}}),
    "accounting-year-book": (_books("year_book"), {"get": None}),
    "accounting-hotel-result": (None, {"get": None}),
    "accounting-allocation-key-list": (None, {"get": None, "post": None}),
    "accounting-allocation-key": (_books("allocation_key"), {"patch": {"version": 1}}),
    "accounting-allocation-list": (None, {"get": None, "post": None}),
    "accounting-allocation": (_books("allocation"), {"patch": {"version": 1}}),
    "accounting-allocation-month": (_books("period"), {"get": None, "post": None}),
    "accounting-analytic-entry-list": (None, {"get": None, "post": None}),
    "accounting-analytic-entry-undo": (_books("analytic"), {"post": {"reason": "x"}}),
    "accounting-export-file-list": (None, {"get": None, "post": None}),
    "accounting-export-template-list": (None, {"get": None, "post": None}),
    "accounting-export-template": (
        _books("export_template"),
        {"patch": {"version": 1}, "delete": None},
    ),
    "accounting-tax-return": (_books("tax_return"), {"get": None, "delete": None}),
    "accounting-tax-return-lines": (_books("tax_return"), {"get": None}),
    "accounting-tax-return-close": (_books("tax_return"), {"post": {"version": 1}}),
    "accounting-account-ledger": (_books("account"), {"get": None}),
    "accounting-chain": (None, {"get": None}),
    "accounting-export": (None, {"get": None}),
    "accounting-statements": (None, {"get": None}),
    "accounting-export-pdf": (None, {"get": None}),
    "accounting-table-list": (None, {"get": None, "post": None}),
    "accounting-table-import": (None, {"post": None}),
    "accounting-table": (_books("table"), {"delete": None}),
    "accounting-table-publish": (_books("table"), {"post": {"version": 1}}),
    "accounting-table-file": (_books("table"), {"get": None}),
    "accounting-seal-list": (None, {"get": None, "post": None}),
    "accounting-seal-checks": (_books("period"), {"get": None}),
    "accounting-seal-confirm": (_books("seal"), {"post": {"version": 1}}),
    "accounting-seal-cancel": (_books("seal"), {"post": {"version": 1}}),
    "accounting-seal-book": (_books("book"), {"get": None}),
    "accounting-asset-family-list": (None, {"get": None, "post": None}),
    "accounting-asset-family": (_books("asset_family"), {"put": {"version": 1}}),
    "accounting-asset-list": (None, {"get": None, "post": None}),
    "accounting-asset-setup": (None, {"get": None}),
    "accounting-asset-import": (None, {"post": None}),
    "accounting-asset-control": (None, {"get": None}),
    "accounting-asset": (
        _books("asset"),
        {"get": None, "put": {"version": 1}, "patch": {"version": 1}, "delete": None},
    ),
    "accounting-asset-photo": (_books("asset"), {"get": None, "post": None}),
    "accounting-asset-service": (_books("asset"), {"post": {"version": 1}}),
    "accounting-asset-plan": (_books("asset"), {"post": {"version": 1}}),
    "accounting-asset-dispose": (_books("asset"), {"get": None, "post": {"version": 1}}),
    "accounting-asset-dispose-cancel": (_books("asset"), {"post": {"version": 1}}),
    "accounting-depreciation-run": (None, {"get": None, "post": None}),
    "accounting-depreciation-cancel": (_books("entry"), {"post": None}),
    "accounting-asset-count-list": (None, {"get": None, "post": None}),
    "accounting-asset-count": (_books("asset_count"), {"get": None}),
    "accounting-asset-count-sighting": (_books("asset_count"), {"post": None}),
    "accounting-asset-count-close": (_books("asset_count"), {"post": None}),
    "accounting-budget-list": (None, {"get": None, "post": None}),
    "accounting-budget": (_books("budget"), {"get": None, "put": {"version": 1}, "delete": None}),
    "accounting-budget-file": (_books("budget"), {"get": None, "post": None}),
    "accounting-budget-approve": (_books("budget"), {"post": {"version": 1}}),
    "accounting-budget-report": (None, {"get": None}),
    "accounting-expense-budget": (_books("expense"), {"get": None}),
    "accounting-cash-forecast": (None, {"get": None}),
    "accounting-cash-schedule-list": (None, {"get": None, "post": None}),
    "accounting-cash-schedule": (_books("schedule"), {"put": {"version": 1}, "delete": None}),
    "accounting-consolidation-list": (None, {"get": None, "post": None}),
    "accounting-consolidation": (
        _books("group"),
        {"get": None, "put": {"version": 1}, "delete": None},
    ),
    "accounting-consolidation-file": (_books("group"), {"get": None}),
    "accounting-elimination-list": (_books("group"), {"post": None}),
    "accounting-elimination": (
        lambda tenant: [*_books("group")(tenant), tenant.establishment.pk],
        {"delete": None},
    ),
    "accounting-group-party-list": (None, {"post": None}),
    "accounting-group-party": (_books("group_party"), {"delete": None}),
    "purchasing-supplier-list": (None, {"get": None, "post": None}),
    "purchasing-supplier-import": (None, {"post": None}),
    "purchasing-supplier": (_buying("supplier"), {"get": None, "patch": {"version": 1}}),
    "purchasing-supplier-open": (_buying("supplier"), {"post": {}}),
    "purchasing-supplier-close": (_buying("supplier"), {"post": {}}),
    "purchasing-supplier-block": (_buying("supplier"), {"post": {"reason": "x"}}),
    "purchasing-supplier-unblock": (_buying("supplier"), {"post": {}}),
    "purchasing-supplier-archive": (_buying("supplier"), {"post": {}}),
    "purchasing-supplier-reactivate": (_buying("supplier"), {"post": {}}),
    "purchasing-supplier-merge": (
        _buying("supplier"),
        {"post": {"duplicate_id": str(uuid4())}},
    ),
    "purchasing-supplier-document-list": (_buying("supplier"), {"post": None}),
    "purchasing-supplier-document": (_buying("document"), {"get": None, "delete": {}}),
    "purchasing-bank-list": (
        _buying("supplier"),
        {"get": None, "post": {"holder": "x", "bank": "x", "account": "123456"}},
    ),
    "purchasing-bank-reveal": (_buying("bank"), {"post": {}}),
    "purchasing-bank-confirm": (_buying("bank"), {"post": {}}),
    "purchasing-bank-reject": (_buying("bank"), {"post": {}}),
    "purchasing-item-list": (None, {"get": None, "post": None}),
    "purchasing-item": (_buying("line"), {"patch": {"version": 1, "reference": "x"}}),
    "purchasing-item-archive": (_buying("line"), {"post": {}}),
    "purchasing-item-reactivate": (_buying("line"), {"post": {}}),
    "purchasing-price-list": (
        _buying("line"),
        {"post": {"price": 1, "currency": "USD", "starts_on": "2030-01-01"}},
    ),
    "purchasing-price-end": (_buying("price"), {"post": {"ends_on": "2030-01-01"}}),
    "purchasing-tax-list": (None, {"post": None}),
    "purchasing-tax": (_buying("tax"), {"patch": {"version": 1, "name": "x"}}),
    "purchasing-department-list": (None, {"post": None}),
    "purchasing-department": (_buying("department"), {"patch": {"version": 1, "name": "x"}}),
    "purchasing-request-setup": (None, {"get": None}),
    "purchasing-request-to-order": (None, {"get": None}),
    "purchasing-request-plan": (None, {"post": None}),
    "purchasing-request-convert": (None, {"post": None}),
    "purchasing-request-list": (None, {"get": None, "post": None}),
    "purchasing-request": (
        _buying("request"),
        {"get": None, "patch": {"version": 1}, "delete": {}},
    ),
    "purchasing-request-submit": (_buying("request"), {"post": {"version": 1}}),
    "purchasing-request-approve": (_buying("request"), {"post": {"version": 1}}),
    "purchasing-request-reject": (_buying("request"), {"post": {"version": 1, "reason": "x"}}),
    "purchasing-request-return": (_buying("request"), {"post": {"version": 1, "reason": "x"}}),
    "purchasing-request-cancel": (_buying("request"), {"post": {"version": 1, "reason": "x"}}),
    "purchasing-request-duplicate": (_buying("request"), {"post": {}}),
    "purchasing-request-file-list": (_buying("request"), {"post": None}),
    "purchasing-request-file": (_buying("request_file"), {"get": None, "delete": {}}),
    "purchasing-order-setup": (None, {"get": None}),
    "purchasing-order-list": (None, {"get": None, "post": None}),
    "purchasing-order": (
        _buying("order"),
        {"get": None, "patch": {"version": 1, "note": "x"}, "delete": {}},
    ),
    "purchasing-order-submit": (_buying("order"), {"post": {"version": 1}}),
    "purchasing-order-revise": (_buying("order"), {"post": {"version": 1}, "delete": {}}),
    "purchasing-order-details": (_buying("order"), {"post": {"version": 1}}),
    "purchasing-order-confirm": (
        _buying("order"),
        {"post": {"version": 1, "promised_on": "2030-01-01"}},
    ),
    "purchasing-order-send": (_buying("order"), {"post": {"version": 1, "channel": "email"}}),
    "purchasing-order-chase": (_buying("order"), {"post": {"version": 1, "channel": "email"}}),
    "purchasing-board": (None, {"get": None}),
    "purchasing-report": (None, {"get": None}),
    "purchasing-report-export": (None, {"get": None}),
    "purchasing-price-history": (None, {"get": None}),
    "purchasing-order-close": (_buying("order"), {"post": {"version": 1, "reason": "x"}}),
    "purchasing-order-cancel": (_buying("order"), {"post": {"version": 1, "reason": "x"}}),
    "purchasing-order-pdf": (_buying("order"), {"get": None}),
    "purchasing-delivery-list": (None, {"get": None}),
    "purchasing-direct-list": (None, {"post": None}),
    "purchasing-direct-cancel": (_buying("direct"), {"post": {"version": 1, "reason": "x"}}),
    "purchasing-direct-photo": (_buying("direct"), {"get": None}),
    "purchasing-return-list": (None, {"get": None, "post": None}),
    "purchasing-return": (
        _buying("return"),
        {"get": None, "patch": {"version": 1}, "delete": {}},
    ),
    "purchasing-return-validate": (_buying("return"), {"post": {"version": 1}}),
    "purchasing-return-reverse": (_buying("return"), {"post": {"version": 1, "reason": "x"}}),
    "purchasing-return-pdf": (_buying("return"), {"get": None}),
    "purchasing-credit-note-list": (None, {"get": None, "post": None}),
    "purchasing-credit-note-expected": (None, {"get": None}),
    "purchasing-credit-note": (
        _buying("credit_note"),
        {"get": None, "patch": {"version": 1}, "delete": {}},
    ),
    "purchasing-credit-note-approve": (_buying("credit_note"), {"post": {"version": 1}}),
    "purchasing-credit-note-file": (_buying("credit_note"), {"get": None, "post": None}),
    "purchasing-invoice-list": (None, {"get": None, "post": None}),
    "purchasing-invoice-setup": (None, {"get": None}),
    "purchasing-invoice-billable": (None, {"get": None}),
    "purchasing-invoice": (
        _buying("invoice"),
        {"get": None, "patch": {"version": 1}, "delete": {}},
    ),
    "purchasing-invoice-match": (_buying("invoice"), {"post": {"version": 1}}),
    "purchasing-invoice-approve": (_buying("invoice"), {"post": {"version": 1}}),
    "purchasing-invoice-ask": (_buying("invoice"), {"post": {"version": 1}}),
    "purchasing-invoice-accept": (_buying("invoice"), {"post": {"version": 1, "reason": "x"}}),
    "purchasing-invoice-reject": (_buying("invoice"), {"post": {"version": 1, "reason": "x"}}),
    "purchasing-invoice-payment": (
        _buying("invoice"),
        {"post": {"version": 1, "paid_on": "2020-01-02", "method": "especes"}},
    ),
    "purchasing-invoice-payment-cancel": (
        _buying("invoice"),
        {"post": {"version": 1, "reason": "x"}},
    ),
    "purchasing-invoice-file": (_buying("invoice"), {"get": None, "post": None}),
    "purchasing-receipt-list": (None, {"get": None, "post": None}),
    "purchasing-receipt": (
        _buying("receipt"),
        {"get": None, "patch": {"version": 1}, "delete": {}},
    ),
    "purchasing-receipt-validate": (_buying("receipt"), {"post": {"version": 1}}),
    "purchasing-receipt-ask": (_buying("receipt"), {"post": {"version": 1}}),
    "purchasing-receipt-reverse": (_buying("receipt"), {"post": {"version": 1, "reason": "x"}}),
    "purchasing-receipt-photo": (
        _buying("receipt"),
        {"get": None, "post": None, "delete": {}},
    ),
    "purchasing-receipt-pdf": (_buying("receipt"), {"get": None}),
    "pos-recipe-list": (None, {"get": None}),
    "pos-item-recipe": (_pos("item"), {"put": {"version": 1, "lines": []}}),
    "pos-option-recipe": (_pos("option"), {"put": {"version": 1, "lines": []}}),
    "pos-setup": (None, {"get": None}),
    "pos-station-list": (None, {"get": None, "post": None}),
    "pos-station": (_pos("station"), {"patch": {"version": 1, "name": "x"}}),
    "pos-station-archive": (_pos("station"), {"post": {}}),
    "pos-station-reactivate": (_pos("station"), {"post": {}}),
    "pos-outlet-list": (None, {"get": None, "post": None}),
    "pos-outlet": (_pos("outlet"), {"patch": {"version": 1}}),
    "pos-outlet-archive": (_pos("outlet"), {"post": {}}),
    "pos-outlet-reactivate": (_pos("outlet"), {"post": {}}),
    "pos-floor-plan": (_pos("outlet"), {"get": None, "put": {"version": 1, "areas": []}}),
    "pos-service": (_pos("outlet"), {"get": None}),
    "pos-sale-menu": (_pos("outlet"), {"get": None}),
    "pos-order-list": (None, {"post": None}),
    "pos-order": (_pos("order"), {"get": None, "patch": {"version": 1, "covers": 2}}),
    "pos-order-hand-over": (_pos("order"), {"post": {}}),
    "pos-scheduled-orders": (None, {"get": None}),
    "pos-reservation-list": (None, {"get": None, "post": None}),
    "pos-reservation-calendar": (None, {"get": None}),
    "pos-reservation-setup": (None, {"get": None}),
    "pos-reservation": (_pos("reservation"), {"patch": {"version": 1}}),
    "pos-reservation-seat": (_pos("reservation"), {"post": {"version": 1}}),
    "pos-reservation-cancel": (_pos("reservation"), {"post": {"version": 1}}),
    "pos-reservation-no-show": (_pos("reservation"), {"post": {"version": 1}}),
    "pos-order-cancel": (_pos("order"), {"post": {"version": 1}}),
    "pos-order-transfer": (
        _pos("order"),
        {"post": {"version": 1, "session_id": str(uuid4())}},
    ),
    "pos-session-orders": (_pos("session"), {"get": None}),
    "pos-session-transfer": (_pos("session"), {"post": {"session_id": str(uuid4())}}),
    "pos-report-days": (None, {"get": None}),
    "pos-report-days-pdf": (None, {"get": None}),
    "pos-report-days-export": (None, {"get": None}),
    "pos-report-index": (None, {"get": None}),
    "pos-report-session": (_pos("closed"), {"get": None}),
    "pos-report-session-pdf": (_pos("closed"), {"get": None}),
    "pos-report-session-export": (_pos("closed"), {"get": None}),
    "pos-line-list": (
        _pos("order"),
        {"post": {"operation_id": str(uuid4()), "item_id": str(uuid4())}},
    ),
    "pos-line": (_pos("line"), {"patch": {"version": 2}, "delete": {}}),
    "pos-line-cancel": (_pos("line"), {"post": {"version": 2, "reason": "x"}}),
    "pos-order-send": (
        _pos("order"),
        {"post": {"version": 1, "operation_id": "7f0c6f0e-57a5-4c4b-9f43-3d0a3f0f3a01"}},
    ),
    "pos-order-menus": (
        _pos("order"),
        {
            "post": {
                "operation_id": str(uuid4()),
                "item_id": str(uuid4()),
                "choices": [{"step_id": str(uuid4()), "item_id": str(uuid4())}],
            }
        },
    ),
    "pos-order-menu": (_pos("menu"), {"delete": {}}),
    "pos-line-discount": (
        _pos("line"),
        {"post": {"version": 2, "percent": "10", "reason": "x"}},
    ),
    "pos-line-offer": (_pos("line"), {"post": {"version": 2, "reason": "x"}}),
    "pos-discount-withdraw": (_pos("discount"), {"post": {"version": 3}}),
    "pos-bill-discount": (
        _pos("bill"),
        {"post": {"version": 4, "percent": "10", "reason": "x"}},
    ),
    "pos-order-change-table": (
        _pos("order"),
        {"post": {"version": 1, "table_id": str(uuid4())}},
    ),
    "pos-order-move-lines": (
        _pos("order"),
        {"post": {"version": 1, "target_id": str(uuid4()), "line_ids": [str(uuid4())]}},
    ),
    "pos-order-merge": (_pos("order"), {"post": {"version": 1, "target_id": str(uuid4())}}),
    "pos-order-servers": (_pos("order"), {"get": None}),
    "pos-order-change-server": (
        _pos("order"),
        {"post": {"version": 1, "server_id": str(uuid4())}},
    ),
    "pos-ticket-list": (None, {"get": None}),
    "pos-ticket-start": (_pos("ticket"), {"post": {}}),
    "pos-ticket-ready": (_pos("ticket"), {"post": {}}),
    "pos-ticket-acknowledge": (
        _pos("ticket"),
        {"post": {"cancellation_ids": ["7f0c6f0e-57a5-4c4b-9f43-3d0a3f0f3a01"]}},
    ),
    "pos-ticket-serve": (_pos("ticket"), {"post": {}}),
    "pos-preparation-stations": (None, {"get": None}),
    "pos-order-bills": (_pos("order"), {"post": {"version": 1, "mode": "complete"}}),
    "pos-bill-list": (None, {"get": None}),
    "pos-bill": (_pos("bill"), {"get": None}),
    "pos-bill-collection": (_pos("bill"), {"get": None}),
    "pos-bill-settle": (_pos("bill"), {"post": {}}),
    "pos-bill-refund": (_pos("bill"), {"post": {"reason": "x"}}),
    "pos-bill-reissue": (_pos("bill"), {"post": {"customer_id": str(uuid4())}}),
    "pos-bill-note": (_pos("bill"), {"post": {}}),
    "pos-bill-ticket": (_pos("bill"), {"post": {}}),
    "pos-bill-send": (_pos("bill"), {"post": {}}),
    "pos-stay-list": (None, {"get": None}),
    "pos-bill-charge-to-room": (_pos("bill"), {"post": {"stay_id": str(uuid4())}}),
    "pos-bill-reverse-room-charge": (_pos("bill"), {"post": {"reason": "x"}}),
    "pos-event-list": (None, {"get": None}),
    "pos-order-event": (
        _pos("order"),
        {"get": None, "put": {"version": 1, "booking_id": str(uuid4())}},
    ),
    "pos-order-event-inclusions": (
        _pos("order"),
        {"post": {"version": 1, "items": [{"line_id": str(uuid4()), "quantity": 1}]}},
    ),
    "pos-event-inclusion-withdraw": (_pos("event_inclusion"), {"post": {"version": 1}}),
    "pos-bill-charge-to-event": (_pos("bill"), {"post": {}}),
    "pos-bill-reverse-event-charge": (_pos("bill"), {"post": {"reason": "x"}}),
    "pos-order-inclusions": (
        _pos("order"),
        {
            "post": {
                "version": 1,
                "stay_id": str(uuid4()),
                "items": [{"line_id": str(uuid4()), "quantity": 1}],
            }
        },
    ),
    "pos-inclusion-withdraw": (_pos("inclusion"), {"post": {"version": 1}}),
    "pos-order-finish": (_pos("order"), {"post": {"version": 1}}),
    "pos-customer-list": (None, {"get": None}),
    "pos-pin-list": (None, {"get": None}),
    "pos-pin-mine": (None, {"get": None, "put": None}),
    "pos-pin": (_pos("pin"), {"delete": {}}),
    "pos-terminal-servers": (None, {"get": None}),
    "pos-terminal-pin-login": (None, {"post": None}),
    "pos-terminal-lock": (None, {"post": None}),
    "pos-category-list": (None, {"get": None, "post": None}),
    "pos-category": (_pos("category"), {"patch": {"version": 1}}),
    "pos-category-archive": (_pos("category"), {"post": {}}),
    "pos-category-reactivate": (_pos("category"), {"post": {}}),
    "pos-option-group-list": (None, {"get": None, "post": None}),
    "pos-option-group": (_pos("group"), {"patch": {"version": 1}}),
    "pos-option-group-archive": (_pos("group"), {"post": {}}),
    "pos-option-group-reactivate": (_pos("group"), {"post": {}}),
    "pos-menu-item-list": (None, {"get": None, "post": None}),
    "pos-menu-item": (_pos("item"), {"patch": {"version": 1}}),
    "pos-menu-item-archive": (_pos("item"), {"post": {}}),
    "pos-menu-item-reactivate": (_pos("item"), {"post": {}}),
    "pos-availability": (_pos("item"), {"post": {"sold_out": True}}),
    "pos-photo": (_pos("item"), {"get": None, "post": None, "delete": {}}),
    "pos-sync-bootstrap": (None, {"get": None}),
    "pos-sync-operations": (None, {"post": None}),
    "pos-sync-conflicts": (None, {"get": None}),
    "pos-sync-conflict-resolve": (_pos("sync"), {"post": {"action": "acquitter"}}),
    "pos-terminal-list": (None, {"get": None, "post": None}),
    "pos-terminal-pair": (None, {"post": None}),
    "pos-terminal-current": (None, {"get": None}),
    "pos-terminal": (_pos("terminal"), {"patch": {"version": 1}}),
    "pos-terminal-code": (_pos("terminal"), {"post": {}}),
    "pos-terminal-revoke": (_pos("terminal"), {"post": {}}),
    "pms-amenity-list": (None, {"get": None, "post": None}),
    "pms-room-type-list": (None, {"get": None, "post": None}),
    "pms-room-type": (ROOM_TYPE, {"get": None, "patch": {"version": 1}}),
    "pms-room-type-archive": (ROOM_TYPE, {"post": {}}),
    "pms-room-type-reactivate": (ROOM_TYPE, {"post": {}}),
    "pms-room-list": (None, {"get": None, "post": None}),
    "pms-room": (ROOM, {"get": None, "patch": {"version": 1}}),
    "pms-room-archive": (ROOM, {"post": {}}),
    "pms-room-reactivate": (ROOM, {"post": {}}),
    "pms-room-change-type": (
        ROOM,
        {"post": {"room_type_id": str(uuid4()), "effective_from": "2030-01-01"}},
    ),
    "pms-room-connect": (ROOM, {"post": {"other_id": str(uuid4())}}),
    "pms-room-disconnect": (ROOM, {"post": {"other_id": str(uuid4())}}),
    "pms-room-block": (ROOM, {"post": {"reason": "x", "start_date": "2030-01-01"}}),
    "pms-block": (ROOM_BLOCK, {"put": {"end_date": None}}),
    "pms-block-release": (ROOM_BLOCK, {"post": {}}),
    "pms-source-list": (None, {"get": None, "post": None}),
    "pms-source": (SOURCE, {"patch": {"name": "x"}}),
    "pms-rate-plan-list": (None, {"get": None, "post": None}),
    "pms-rate-plan": (PLAN, {"patch": {"version": 1}}),
    "pms-rate-plan-archive": (PLAN, {"post": {}}),
    "pms-rate-plan-reactivate": (PLAN, {"post": {}}),
    "pms-season-list": (None, {"get": None, "post": None}),
    "pms-season": (SEASON, {"put": {"name": "x", "periods": []}}),
    "pms-rate-list": (None, {"get": None, "post": None}),
    "pms-rate-close": (RATE, {"post": {"valid_to": "2040-01-01"}}),
    "pms-supplement-list": (None, {"get": None, "post": None}),
    "pms-restriction-list": (None, {"get": None, "post": None}),
    "pms-restriction": (RESTRICTION, {"delete": {}}),
    "pms-price-quote": (None, {"post": None}),
    "pms-availability": (None, {"get": None}),
    "pms-free-rooms": (None, {"get": None}),
    "pms-reservation-list": (None, {"get": None, "post": None}),
    "pms-reservation": (RESERVATION, {"get": None, "patch": {"version": 1}, "delete": {}}),
    "pms-reservation-preview": (RESERVATION, {"post": {"version": 1}}),
    "pms-reservation-confirm": (RESERVATION, {"post": {}}),
    "pms-reservation-assign": (RESERVATION, {"post": {"room_id": None}}),
    "pms-reservation-cancel": (RESERVATION, {"post": {"reason": "x"}}),
    "pms-reservation-no-show": (RESERVATION, {"post": {}}),
    "pms-planning": (None, {"get": None}),
    "pms-today": (None, {"get": None}),
    "pms-check-in": (RESERVATION, {"post": {}}),
    "pms-change-room": (RESERVATION, {"post": {"room_id": str(uuid4()), "reason": "x"}}),
    "pms-change-departure": (RESERVATION, {"post": {"departure": "2030-01-01"}}),
    "pms-check-out": (RESERVATION, {"post": {}}),
    "pms-folio-list": (RESERVATION, {"get": None, "post": {"payer_id": str(uuid4())}}),
    "pms-charge-post": (
        RESERVATION,
        {"post": {"label": "x", "quantity": 1, "unit_price": 1, "family": "services"}},
    ),
    "pms-supplement-post": (RESERVATION, {"post": {"which": "early_check_in"}}),
    "pms-post-nights": (RESERVATION, {"post": {}}),
    "pms-room-charges": (STAY, {"get": None, "put": {"mode": "bloquee"}}),
    "pms-folio-routes": (FOLIO, {"post": {"routes": []}}),
    "pms-folio-invoice": (FOLIO, {"post": {}}),
    "pms-charge-correct": (CHARGE, {"post": {"reason": "x"}}),
    "pms-charge-transfer": (CHARGE, {"post": {"folio_id": str(uuid4()), "reason": "x"}}),
    "pms-hk-board": (None, {"get": None}),
    "pms-hk-plan": (None, {"post": {}}),
    "pms-hk-staff": (None, {"get": None}),
    "pms-hk-propose": (None, {"post": {"member_ids": []}}),
    "pms-hk-my-tasks": (None, {"get": None}),
    "pms-hk-assign": (TASK, {"post": {"member_id": None}}),
    "pms-hk-start": (TASK, {"post": {}}),
    "pms-hk-finish": (TASK, {"post": {}}),
    "pms-room-inspect": (ROOM, {"post": {"passed": True}}),
    "pms-room-cleanliness": (ROOM, {"post": {"state": "sale", "reason": "x"}}),
    "pms-room-service": (ROOM, {"post": {"request": "ne_pas_deranger"}}),
    "pms-room-issue": (ROOM, {"post": {"description": "x"}}),
    "pms-issue-list": (None, {"get": None}),
    "pms-issue-resolve": (ISSUE, {"post": {}}),
    "pms-closure-check": (None, {"get": None}),
    "pms-closure-list": (None, {"get": None, "post": None}),
    "pms-report-period": (None, {"get": None}),
    "pms-report-export": (None, {"get": None}),
    "pms-report-balances": (None, {"get": None}),
    "pms-report-no-shows": (None, {"get": None}),
    "pms-agency-list": (None, {"get": None, "post": None}),
    "pms-commission-list": (None, {"get": None}),
    "pms-commission-settle": (None, {"post": None}),
    "pms-commission-cancel": (COMMISSION, {"post": {"reason": "x"}}),
    "pms-company-accounts": (None, {"get": None}),
    "pms-report-sources": (None, {"get": None}),
    "pms-group-list": (None, {"get": None, "post": None}),
    "pms-group": (GROUP, {"get": None}),
    "pms-group-add-rooms": (
        GROUP,
        {
            "post": {
                "arrival": "2030-01-01",
                "departure": "2030-01-02",
                "lines": [
                    {
                        "room_type_id": str(uuid4()),
                        "plan_id": str(uuid4()),
                        "rooms": 1,
                        "adults": 1,
                    }
                ],
            }
        },
    ),
    "pms-group-attach": (GROUP, {"post": {"reservation_id": str(uuid4())}}),
    "pms-group-detach": (GROUP, {"post": {"reservation_ids": [str(uuid4())]}}),
    "pms-group-rooming": (
        GROUP,
        {"post": {"entries": [{"reservation_id": str(uuid4()), "last_name": "x"}]}},
    ),
    "pms-group-cancel-rooms": (
        GROUP,
        {"post": {"reservation_ids": [str(uuid4())], "reason": "x"}},
    ),
    "pms-group-check-in": (GROUP, {"post": {"items": [{"reservation_id": str(uuid4())}]}}),
    "pms-waitlist": (None, {"get": None, "post": None}),
    "pms-waitlist-convert": (
        WAITLIST,
        {"post": {"plan_id": str(uuid4()), "source_id": str(uuid4())}},
    ),
    "pms-waitlist-withdraw": (WAITLIST, {"post": {}}),
    "pms-registration-card": (RESERVATION, {"post": {}}),
    "pms-group-confirmation-list": (GROUP, {"get": None, "post": {}}),
    "pms-confirmation-list": (RESERVATION, {"get": None, "post": {}}),
    "pms-confirmation-pdf": (CONFIRMATION, {"get": None}),
    "pms-confirmation-retry": (CONFIRMATION, {"post": {}}),
    "pms-customer-health": ("customer", {"get": None, "post": {"detail": "x", "consent": True}}),
    "pms-reservation-health": (RESERVATION, {"get": None}),
    "pms-health-note": (HEALTH_NOTE, {"delete": {}}),
    "pms-health-reveal": (HEALTH_NOTE, {"post": {}}),
    "pms-watchlist": (None, {"get": None, "post": None}),
    "pms-watch-lift": (WATCH, {"post": {"reason": "x"}}),
    "pms-reservation-watch": (
        RESERVATION,
        {"get": None, "post": {"accepted": True, "comment": "x"}},
    ),
    "pms-lost-item-list": (None, {"get": None, "post": None}),
    "pms-lost-item-return": (
        LOST_ITEM,
        {"post": {"returned_to": "x", "document_type": "cni"}},
    ),
    "pms-lost-item-discard": (LOST_ITEM, {"post": {"note": "x"}}),
    "pms-pre-registration-send": (RESERVATION, {"post": {}}),
    "pms-pre-registration": (PRE_REGISTRATION, {"get": None}),
    "pms-pre-registration-approve": (PRE_REGISTRATION, {"post": {}}),
    "pms-pre-registration-reject": (PRE_REGISTRATION, {"post": {"note": "x"}}),
    "pms-reservation-move": (
        RESERVATION,
        {"post": {"version": 1, "room_id": None, "arrival": "2030-01-01"}},
    ),
    "socle-cash-register-list": (None, {"get": None, "post": None}),
    "socle-cash-register": (REGISTER, {"patch": {"name": "x"}}),
    "socle-cash-open": (REGISTER, {"post": {}}),
    "socle-export-invoices": (None, {"get": None}),
    "socle-export-payments": (None, {"get": None}),
    "socle-export-cash": (None, {"get": None}),
    "socle-cash-session-list": (None, {"get": None}),
    "socle-cash-session-current": (None, {"get": None}),
    "socle-cash-session": (CASH_SESSION, {"get": None}),
    "socle-cash-movement": (
        CASH_SESSION,
        {"post": {"kind": "depot", "amount": "1", "currency": "USD"}},
    ),
    "socle-cash-start-closing": (CASH_SESSION, {"post": {}}),
    "socle-cash-close": (CASH_SESSION, {"post": {"counted": {"USD": "0"}}}),
    "socle-cash-report": (CLOSED_SESSION, {"get": None}),
    "socle-cash-validate": (CASH_SESSION, {"post": {}}),
    "socle-cash-force-closing": (CASH_SESSION, {"post": {}}),
    "socle-payment-change": (None, {"get": None}),
    "socle-gift-card-list": (None, {"get": None, "post": None}),
    "socle-gift-card-lookup": (None, {"get": None}),
    "socle-gift-card": (GIFT_CARD, {"get": None}),
    "socle-gift-card-document": (GIFT_CARD, {"post": {}}),
    "socle-customer-account": ("customer", {"get": None}),
    "socle-customer-statement": ("customer", {"get": None}),
    "socle-customer-statement-pdf": ("customer", {"get": None}),
    "socle-customer-statement-sendings": (
        "customer",
        {"get": None, "post": {"email": "client@example.test"}},
    ),
    "socle-statement-sendings": (None, {"get": None, "post": None}),
    "socle-statement-owing": (None, {"get": None}),
    "socle-statement-sending-pdf": (STATEMENT_SENDING, {"get": None}),
    "socle-overdue": (None, {"get": None}),
    "socle-reminder-list": (None, {"get": None, "post": None}),
    "socle-reminder-preview": (None, {"post": None}),
    "socle-reminder-pdf": (REMINDER, {"get": None}),
    "socle-reminder-retry": (REMINDER, {"post": {}}),
    "socle-reminder-pause": ("invoice", {"post": {"reason": "x"}, "delete": {}}),
    "socle-invoice-list": (None, {"get": None, "post": None}),
    "socle-invoice-continuity": (None, {"get": None}),
    "socle-invoice": ("invoice", {"get": None, "patch": {"version": 1}, "delete": {}}),
    "socle-invoice-issue": ("invoice", {"post": {}}),
    "socle-invoice-pdf": ("invoice", {"get": None}),
    "socle-invoice-approval": ("invoice", {"post": {}}),
    "socle-approval-list": (None, {"get": None}),
    "socle-approval-approve": (APPROVAL, {"post": {}}),
    "socle-approval-refuse": (APPROVAL, {"post": {}}),
    "socle-template-list": (None, {"get": None, "post": None}),
    "socle-template-preview": (None, {"post": None}),
    "me-notifications": (None, {"get": None}),
    "me-notifications-read": (None, {"post": {}}),
    "settings-organisation": (None, {"get": None, "patch": {}}),
    "settings-establishment": ("establishment", {"get": None, "patch": {}}),
    "audit-list": (None, {"get": None}),
    "audit-export": (None, {"post": {}}),
    "audit-detail": (AUDIT, {"get": None}),
    "support-list": (None, {"get": None}),
    "support-grant": (SUPPORT, {"post": {}}),
    "support-revoke": (SUPPORT, {"post": {}}),
    "establishment-sequences": (
        "establishment",
        {"get": None, "patch": {"document_type": "reservation", "pattern": "{N}", "padding": 3}},
    ),
    "user-list": (None, {"get": None, "post": None}),
    "user-detail": ("membership", {"get": None, "patch": {"job_title": "x"}}),
    "user-suspend": ("membership", {"post": {}}),
    "user-reactivate": ("membership", {"post": {}}),
    "user-revoke": ("membership", {"post": {}}),
    "user-resend": ("membership", {"post": {}}),
    "user-reset-password": ("membership", {"post": {}}),
    "user-effective": ("membership", {"get": None}),
    "user-sessions": ("membership", {"get": None}),
    "user-sessions-revoke": ("membership", {"post": {}}),
    "user-assignments": ("membership", {"get": None, "post": ASSIGNMENT_BODY}),
    "assignment-detail": ("assignment", {"delete": {}}),
    "approval-list": (None, {"get": None}),
    "approval-decide": (_agreement("approval"), {"post": {"outcome": "approuve"}}),
    "approval-policies": (None, {"get": None}),
    "approval-policy": (
        lambda tenant: ["inconnu"],
        {"put": {"establishment_id": None, "version": 0, "tiers": []}},
    ),
    "approval-delegations": (None, {"get": None, "post": None}),
    "approval-delegation-revoke": (_agreement("delegation"), {"post": {}}),
    "role-list": (None, {"get": None, "post": None}),
    "role-assignable": (None, {"get": None}),
    "role-detail": ("role", {"get": None, "patch": ROLE_BODY}),
    "role-impact": ("role", {"post": ROLE_BODY}),
    "role-archive": ("role", {"post": {}}),
    "permission-list": (None, {"get": None}),
    "permission-group-list": (None, {"get": None}),
}
# Filtre obligatoire en lecture : l'objet d'une autre organisation y est introuvable aussi.
FILTERS = {
    "crm-loyalty-holds": ("ref", _folio_of_member),
    "hr-schedule-list": ("department", _staff("department")),
    "hr-need-proposal-list": ("department", _staff("department")),
    "hr-own-swap-options": ("shift", _staff("offer")),
    "accounting-matching-list": ("account", _books("account")),
    "accounting-matching-open-lines": ("account", _books("account")),
    "accounting-bank-statement-list": ("journal", _books("bank")),
    "accounting-budget-report": ("establishment", lambda tenant: [tenant.establishment.pk]),
}
# Filtres obligatoires sans objet propre à l'organisation.
QUERIES = {
    "crm-loyalty-holds": {"context": "folio"},
    "crm-reports": {"first": "2026-01-01", "last": "2026-01-31"},
    "hr-employee-departure": {
        "day": "2026-01-05",
        "reason": "demission",
        "announced_on": "2026-01-01",
    },
    "hr-schedule-list": {"week": "2026-01-05"},
    "hr-need-proposal-list": {"week": "2026-01-05"},
    "hr-report": {"first": "2026-01-01", "last": "2026-01-31"},
    "events-calendar": {"start": "2090-03-08", "end": "2090-03-08"},
    "events-availability": {"starts_at": "2090-03-08T18:00", "ends_at": "2090-03-08T23:00"},
    "crm-campaign-offer": {"code": "ESSAI1"},
    "maintenance-planning": {"start": "2026-01-05", "end": "2026-01-11"},
    "events-sheet-pdf": {"team": "salle"},
    "maintenance-request-similar": {"location": str(uuid4()), "family": str(uuid4())},
    "laundry-billing": {"provider": str(uuid4())},
    "laundry-report": {"start": "2026-01-01", "end": "2026-01-31"},
}
READS = [name for name, (_, methods) in CLIENT_ROUTES.items() if "get" in methods]
FOREIGN = [
    (name, method)
    for name, (attribute, methods) in CLIENT_ROUTES.items()
    if attribute
    for method in methods
]
# Routes sans organisation : publiques, ou limitées à la personne connectée (test_identity.py).
IDENTITY_ROUTES = {
    "auth-csrf",
    "auth-login",
    "auth-mfa-verify",
    "auth-logout",
    "auth-password-forgot",
    "auth-password-reset",
    "auth-password-change",
    "auth-invitation",
    "me",
    "me-mfa",
    "me-sessions",
    "me-session",
}
# None : schéma OpenAPI, exposé en debug seulement.
# Pré-enregistrement : le client présente un jeton, testé dans apps/pms/tests/test_guests.py.
# Tablette de pointage : elle présente sa clé, testée dans apps/hr/tests/test_clock.py.
CLOCK_ROUTES = {
    "hr-clock-pair",
    "hr-clock",
    "hr-clock-person",
    "hr-clock-choose",
    "hr-clock-punch",
    "hr-clock-sync",
}
# Centre de préférences : lui aussi présente un jeton, testé dans apps/crm/tests/test_links.py ;
# questionnaire : test_reviews.py.
# Messageries et prestataire d'envoi : jeton ou signature, dans apps/crm/tests/test_campaigns.py.
MAIL_ROUTES = {"crm-public-unsubscribe", "crm-public-click", "crm-webhook-messaging"}
PUBLIC_ROUTES = (
    IDENTITY_ROUTES
    | CLOCK_ROUTES
    | MAIL_ROUTES
    | {"health", "pms-public-pre-registration", "crm-public-preferences", "crm-public-survey", None}
)


def url_for(name, tenant):
    attribute = CLIENT_ROUTES[name][0]
    if callable(attribute):
        return reverse(name, args=attribute(tenant))
    return reverse(name, args=[getattr(tenant, attribute).pk] if attribute else [])


def filters_for(name, tenant):
    if name == "crm-campaign-offer":
        _letter("terminee")(tenant)
    if name not in FILTERS:
        return QUERIES.get(name, {})
    key, build = FILTERS[name]
    return {**QUERIES.get(name, {}), key: str(build(tenant)[0])}


def headers_for(tenant, organisation_id=None):
    return {
        "X-Organisation-Id": str(organisation_id or tenant.organisation.id),
        "X-Establishment-Id": str(tenant.establishment.pk),
    }


def on_a_terminal(tenant):
    """La clé d'un terminal associé : certaines routes ne répondent qu'à lui."""
    from apps.pos.services import outlets, terminals

    here = {"establishment_id": tenant.establishment.pk}
    with tenant_context(organisation_id=tenant.organisation.id, user_id=tenant.user.id):
        outlet = outlets.create(code="BAR", name="Bar", kind="bar", **here)
        _, code = terminals.create(outlet_id=outlet.pk, name="Tablette", **here)
        return {"X-Terminal-Key": terminals.pair(tenant.establishment.pk, code)[1]}


def get(client, url, organisation_id):
    return client.get(url, headers={"X-Organisation-Id": str(organisation_id)})


def walk(patterns):
    for pattern in patterns:
        if isinstance(pattern, URLPattern):
            yield pattern
        else:
            yield from walk(pattern.url_patterns)


def test_every_route_is_declared():
    for pattern in walk(get_resolver().url_patterns):
        if pattern.name in PUBLIC_ROUTES or str(pattern.name).startswith("platform-"):
            continue  # La console a son propre inventaire (test_platform.py).
        assert pattern.name in CLIENT_ROUTES, f"Route sans test d'accès croisé : {pattern}"
        view = pattern.callback.view_class
        assert issubclass(view, TenantAPIView), pattern
        # Spécifications 6.5 : chaque méthode déclare sa permission.
        implemented = {m.upper() for m in view.http_method_names if hasattr(view, m)}
        implemented -= {"OPTIONS", "HEAD"}
        assert implemented == set(view.required), pattern
        assert implemented == {m.upper() for m in CLIENT_ROUTES[pattern.name][1]}, pattern
        for code in view.required.values():
            assert code is None or code in PERMISSIONS, code
        # Une route de module déclare sa permission, de ce module, sous son préfixe (6.5).
        if view.module is not None:
            assert view.module in (*MODULES, "socle"), pattern
            for code in view.required.values():
                assert code is not None and PERMISSIONS[code].module == view.module, pattern


def test_module_routes_share_their_prefix():
    for pattern in get_resolver().url_patterns:
        for inner in walk(getattr(pattern, "url_patterns", [])):
            view = getattr(inner.callback, "view_class", None)
            if view is not None and getattr(view, "module", None):
                assert str(pattern.pattern) == f"api/v1/{view.module}/", inner


@pytest.mark.django_db
@pytest.mark.parametrize("name", FILTERS)
def test_foreign_filter_is_not_found(client, tenants, name):
    alpha, beta = tenants
    client.force_login(alpha.user)
    _books("account")(alpha)
    foreign = filters_for(name, beta)
    assert client.get(url_for(name, alpha), foreign, headers=headers_for(alpha)).status_code == 404


@pytest.mark.django_db
@pytest.mark.parametrize("name", READS)
def test_own_data_only(client, tenants, name):
    alpha, beta = tenants
    client.force_login(alpha.user)
    device = on_a_terminal(alpha) if name == "pos-sync-bootstrap" else {}
    response = client.get(
        url_for(name, alpha), filters_for(name, alpha), headers={**headers_for(alpha), **device}
    )
    assert response.status_code in (200, 204), response.content  # 204 : rien à montrer.
    body = response.content
    if body.startswith(b"PK"):  # Un classeur est un ZIP : on lit ses feuilles.
        with zipfile.ZipFile(io.BytesIO(body)) as archive:
            body = b"".join(archive.read(name) for name in archive.namelist())
    body = body.decode(errors="replace")  # Un PDF est binaire.
    assert "BETA" not in body
    for foreign in (
        beta.entity,
        beta.membership,
        beta.establishment,
        beta.role,
        beta.user,
        beta.customer,
        beta.tax,
        beta.currency,
        beta.invoice,
        beta.payment,
        beta.payment_method,
    ):
        assert str(foreign.pk) not in body
    assert current().organisation_id is None


@pytest.mark.django_db
@pytest.mark.parametrize("name", READS)
def test_foreign_organisation_header_is_not_found(client, tenants, name):
    alpha, beta = tenants
    client.force_login(alpha.user)
    response = client.get(url_for(name, beta), headers=headers_for(beta))
    assert response.status_code == 404
    assert response.json()["code"] == "INTROUVABLE"


@pytest.mark.django_db
@pytest.mark.parametrize(("name", "method"), FOREIGN)
def test_foreign_object_is_not_found(client, tenants, name, method):
    alpha, beta = tenants
    client.force_login(alpha.user)
    body = CLIENT_ROUTES[name][1][method]
    extra = {} if method == "get" else {"data": body, "content_type": "application/json"}
    response = getattr(client, method)(url_for(name, beta), headers=headers_for(alpha), **extra)
    assert response.status_code == 404, response.content
    assert response.json()["code"] == "INTROUVABLE"


@pytest.mark.django_db
@pytest.mark.parametrize("method", ["get", "post"])
def test_foreign_establishment_header_is_not_found(client, tenants, method):
    alpha, beta = tenants
    client.force_login(alpha.user)
    headers = {**headers_for(alpha), "X-Establishment-Id": str(beta.establishment.pk)}
    response = getattr(client, method)(reverse("pms-room-type-list"), headers=headers)
    assert response.status_code == 404
    response = client.get(reverse("me-context"), headers=headers)
    assert response.status_code == 404


@pytest.mark.django_db
@pytest.mark.parametrize("header", [None, "n-importe-quoi", str(uuid4())])
def test_missing_or_invalid_header(client, tenants, header):
    client.force_login(tenants[0].user)
    headers = {"X-Organisation-Id": header} if header else {}
    assert client.get(reverse("organisation"), headers=headers).status_code == 404


@pytest.mark.django_db
def test_anonymous_is_refused(client, tenants):
    response = get(client, reverse("organisation"), tenants[0].organisation.id)
    assert response.status_code == 403
    assert response.json()["code"] == "NON_AUTHENTIFIE"


@pytest.mark.django_db
@pytest.mark.parametrize(
    "changes",
    [
        {"status": "suspendue"},
        {"status": "revoquee"},
        {"status": "invitee"},
        {"valid_to": timezone.now() - timedelta(days=1)},
        {"valid_from": timezone.now() + timedelta(days=1)},
    ],
)
def test_inactive_membership_is_not_found(client, tenants, changes):
    alpha, _ = tenants
    with tenant_context(organisation_id=alpha.organisation.id):
        Membership.objects.filter(pk=alpha.membership.pk).update(**changes)
    client.force_login(alpha.user)
    assert get(client, reverse("organisation"), alpha.organisation.id).status_code == 404


@pytest.mark.django_db
def test_suspended_organisation_is_blocked(client, tenants):
    alpha, _ = tenants
    with tenant_context(organisation_id=alpha.organisation.id):
        Organisation.objects.filter(pk=alpha.organisation.id).update(status="suspendue")
    client.force_login(alpha.user)
    response = get(client, reverse("organisation"), alpha.organisation.id)
    assert response.status_code == 403
    assert response.json()["code"] == "ORGANISATION_SUSPENDUE"


@pytest.mark.django_db
def test_disabled_identity_loses_access(client, tenants):
    alpha, _ = tenants
    client.force_login(alpha.user)
    with tenant_context(user_id=alpha.user.id):
        User.objects.filter(pk=alpha.user.id).update(status="desactive")
    assert get(client, reverse("organisation"), alpha.organisation.id).status_code == 403
