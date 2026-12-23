"""Paramètres, numérotation, notifications et temps réel (lot 5)."""

import datetime
import time
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest
from asgiref.sync import async_to_sync, sync_to_async
from channels.layers import get_channel_layer
from channels.testing import WebsocketCommunicator
from django.db import transaction
from rest_framework.exceptions import ValidationError

from apps.core import catalogue, realtime
from apps.core.context import tenant_context
from apps.core.errors_identity import Refused
from apps.core.manifest import ORGANISATION_LEVEL, Setting
from apps.core.models import (
    AuditLog,
    Establishment,
    LegalEntity,
    Membership,
    Notification,
    NumberSequence,
    OutboxEvent,
    PlatformSetting,
    Role,
    SettingValue,
)
from apps.core.services import (
    accounts,
    events,
    identity,
    modules,
    notifications,
    parameters,
    roles,
    sequences,
    users,
)

pytestmark = pytest.mark.django_db
TIMEOUT = "security.session_timeout_minutes"


@pytest.fixture
def alpha(tenants):
    tenant = tenants[0]
    with tenant_context(organisation_id=tenant.organisation.id):
        # La préparation du fixture a déjà notifié et émis : on part d'un état vide.
        Notification.objects.all().delete()
        OutboxEvent.objects.all().delete()
        yield tenant


@pytest.fixture
def keep_test_connection():
    """Channels ferme les connexions « anciennes » du fil de test : on le neutralise ici."""
    with patch("channels.db.close_old_connections"):
        yield


def refused(expected, call, *args, **kwargs):
    with pytest.raises(Refused) as error:
        call(*args, **kwargs)
    assert error.value.detail.code == expected


# Paramètres (3.9).


def test_closest_value_wins(alpha):
    hotel = alpha.establishment
    assert parameters.get("locale.date_format", hotel.pk) == "DD/MM/YYYY"
    parameters.set_platform("locale.date_format", "YYYY-MM-DD")
    assert parameters.get("locale.date_format", hotel.pk) == "YYYY-MM-DD"
    parameters.update("organisation", values={"locale.date_format": "MM/DD/YYYY"})
    assert parameters.get("locale.date_format", hotel.pk) == "MM/DD/YYYY"
    parameters.update(
        "etablissement", values={"locale.date_format": "DD/MM/YYYY"}, establishment=hotel
    )
    rows = {r["key"]: r for r in parameters.listing("etablissement", hotel)}
    assert rows["locale.date_format"]["origin"] == "etablissement"
    parameters.update("etablissement", values={"locale.date_format": None}, establishment=hotel)
    assert parameters.get("locale.date_format", hotel.pk) == "MM/DD/YYYY"


def test_a_lock_imposes_itself_below(alpha):
    hotel = alpha.establishment
    parameters.update(
        "organisation",
        values={"locale.date_format": "YYYY-MM-DD"},
        locks={"locale.date_format": True},
    )
    with pytest.raises(Refused):
        parameters.update(
            "etablissement", values={"locale.date_format": "DD/MM/YYYY"}, establishment=hotel
        )
    PlatformSetting.objects.create(key="locale.date_format", value="DD/MM/YYYY", is_locked=True)
    assert parameters.get("locale.date_format", hotel.pk) == "DD/MM/YYYY"
    with pytest.raises(Refused):
        parameters.update("organisation", values={"locale.date_format": "MM/DD/YYYY"})


def test_security_rules_are_hardened_never_relaxed(alpha):
    parameters.set_platform(TIMEOUT, 30)
    refused("PARAMETRE_TROP_SOUPLE", parameters.update, "organisation", values={TIMEOUT: 45})
    parameters.update("organisation", values={TIMEOUT: 20})
    refused(
        "PARAMETRE_TROP_SOUPLE",
        parameters.update,
        "etablissement",
        values={TIMEOUT: 25},
        establishment=alpha.establishment,
    )
    # Une plateforme qui durcit après coup l'emporte à la lecture.
    parameters.set_platform(TIMEOUT, 10)
    assert parameters.get(TIMEOUT) == 10


@pytest.mark.parametrize(
    ("key", "value"),
    [(TIMEOUT, "60"), (TIMEOUT, 2), (TIMEOUT, True), ("locale.date_format", "JJ.MM")],
)
def test_invalid_values_are_refused(alpha, key, value):
    refused("PARAMETRE_INVALIDE", parameters.update, "organisation", values={key: value})


# Aucun module livré n'a encore de paramètre secret : on en déclare un pour l'essai.
SECRET = Setting("pms.api_key", "pms", "settings.apiKey", "secret", "", (ORGANISATION_LEVEL,))


def test_secret_is_encrypted_masked_and_audited_masked(alpha):
    with patch.dict(catalogue.SETTINGS, {SECRET.key: SECRET}):
        parameters.update("organisation", values={SECRET.key: "cle-tres-secrete"})
        stored = SettingValue.objects.get(key=SECRET.key).value
        assert "cle-tres-secrete" not in str(stored)
        row = next(r for r in parameters.listing("organisation") if r["key"] == SECRET.key)
        assert row["value"] == row["own"] == parameters.MASK
        assert parameters.get(SECRET.key) == "cle-tres-secrete"
    log = AuditLog.objects.filter(action="setting.edit").latest("created_at")
    assert "cle-tres-secrete" not in str(log.after)


def test_module_settings_follow_the_module(alpha):
    keys = {r["key"] for r in parameters.listing("etablissement", alpha.establishment)}
    assert "pms.check_in_time" in keys
    modules.read_only(alpha.establishment.pk, "pms")
    modules.deactivate(alpha.establishment.pk, "pms")
    keys = {r["key"] for r in parameters.listing("etablissement", alpha.establishment)}
    assert "pms.check_in_time" not in keys


def test_organisation_password_length_applies_to_its_people(alpha):
    parameters.update("organisation", values={"security.password_min_length": 16})
    with pytest.raises(ValidationError):
        identity.check_new_password("Assez-long-14c", alpha.user)
    identity.check_new_password("Bien-plus-long-que-16", alpha.user)


# Numérotation.


def test_numbers_follow_the_establishment_and_the_year(alpha):
    hotel = alpha.establishment
    year = sequences.fiscal_year(hotel, sequences.operating_date(hotel))
    with transaction.atomic():
        number = sequences.next_number(hotel.pk, "reservation")
    assert number == f"RES-{hotel.code}-{year}-000001"


def test_a_cancelled_document_gives_its_number_back(alpha):
    hotel = alpha.establishment
    with pytest.raises(ZeroDivisionError), transaction.atomic():
        sequences.next_number(hotel.pk, "reservation")
        raise ZeroDivisionError
    with transaction.atomic():
        assert sequences.next_number(hotel.pk, "reservation").endswith("-000001")
    with pytest.raises(RuntimeError):
        with patch.object(transaction, "get_connection") as connection:
            connection.return_value.in_atomic_block = False
            sequences.next_number(hotel.pk, "reservation")


def test_fiscal_numbering_is_frozen_once_used(alpha):
    hotel = alpha.establishment
    # La facture émise par la fixture a déjà consommé le n° 1 de la série.
    assert NumberSequence.objects.get(establishment=hotel, document_type="invoice").last_number == 1
    refused("NUMEROTATION_FIGEE", sequences.update, hotel, "invoice", pattern="X-{N}", padding=4)
    sequences.update(hotel, "reservation", pattern="N{YY}-{N}", padding=3)


def test_operating_date_uses_the_cutover_hour(alpha):
    hotel = alpha.establishment
    hotel.timezone, hotel.cutover_time = "Africa/Kinshasa", datetime.time(6)
    kinshasa = ZoneInfo("Africa/Kinshasa")
    early = datetime.datetime(2026, 3, 2, 2, 0, tzinfo=kinshasa)
    late = datetime.datetime(2026, 3, 2, 7, 0, tzinfo=kinshasa)
    assert sequences.operating_date(hotel, early) == datetime.date(2026, 3, 1)
    assert sequences.operating_date(hotel, late) == datetime.date(2026, 3, 2)


def test_fiscal_year_follows_the_legal_entity(alpha):
    LegalEntity.objects.filter(pk=alpha.entity.pk).update(fiscal_year_start_month=7)
    hotel = Establishment.objects.get(pk=alpha.establishment.pk)
    assert sequences.fiscal_year(hotel, datetime.date(2026, 3, 1)) == 2025
    assert sequences.fiscal_year(hotel, datetime.date(2026, 8, 1)) == 2026


def test_numbering_rows_stay_in_their_organisation(alpha, tenants):
    with transaction.atomic():
        sequences.next_number(alpha.establishment.pk, "reservation")
    with pytest.raises(Establishment.DoesNotExist), transaction.atomic():
        sequences.next_number(tenants[1].establishment.pk, "reservation")
    assert NumberSequence.objects.filter(document_type="reservation").count() == 1


# Notifications.


def person(name="paul"):
    membership, _ = accounts.create_local_account(username=name, first_name=name, last_name="T")
    Membership.objects.filter(pk=membership.pk).update(status="active")
    return membership


def test_a_new_role_is_notified_to_the_person(alpha, client):
    membership = person()
    roles.assign(
        actor=None,
        membership_id=membership.pk,
        role_id=Role.objects.get(code="technicien").pk,
        scope="organisation",
    )
    note = Notification.objects.get(membership=membership)
    assert (note.kind, note.params) == ("role.assigned", {"role": "Technicien"})
    assert not Notification.objects.filter(membership=alpha.membership).exists()


def test_notifications_api_lists_and_marks_read(alpha, client):
    notifications.notify(alpha.membership.pk, "role.assigned", role="X")
    notifications.notify(alpha.membership.pk, "role.removed", role="Y")
    client.force_login(alpha.user)
    headers = {"X-Organisation-Id": str(alpha.organisation.id)}
    page = client.get("/api/v1/me/notifications", headers=headers).json()
    assert (page["count"], page["unread"]) == (2, 2)
    first = page["results"][0]["id"]
    client.post(
        "/api/v1/me/notifications/read",
        {"ids": [first]},
        content_type="application/json",
        headers=headers,
    )
    assert client.get("/api/v1/me/notifications", headers=headers).json()["unread"] == 1
    client.post(
        "/api/v1/me/notifications/read", {}, content_type="application/json", headers=headers
    )
    assert client.get("/api/v1/me/notifications", headers=headers).json()["unread"] == 0


# Événements et temps réel (12.8).


def test_events_are_written_with_the_action_and_dropped_on_rollback(alpha):
    with pytest.raises(ZeroDivisionError), transaction.atomic():
        roles.assign(
            actor=None,
            membership_id=person().pk,
            role_id=Role.objects.get(code="technicien").pk,
            scope="organisation",
        )
        assert OutboxEvent.objects.filter(kind="permissions.changed").exists()
        raise ZeroDivisionError
    assert not OutboxEvent.objects.filter(kind="permissions.changed", sent_at=None).exists()


def test_dispatch_reaches_the_organisation_group_only(
    alpha, tenants, django_capture_on_commit_callbacks
):
    layer = get_channel_layer()
    mine, other = "test.mine", "test.other"
    async_to_sync(layer.group_add)(events.group_for(alpha.organisation.id, "org"), mine)
    async_to_sync(layer.group_add)(events.group_for(tenants[1].organisation.id, "org"), other)
    with django_capture_on_commit_callbacks(execute=True):
        events.emit("permissions.changed")
    message = async_to_sync(layer.receive)(mine)
    assert message["payload"] == {"type": "permissions.changed"}
    assert OutboxEvent.objects.get().sent_at is not None
    with pytest.raises(TimeoutError):
        async_to_sync(_receive_within)(layer, other, 0.2)


async def _receive_within(layer, channel, seconds):
    import asyncio

    return await asyncio.wait_for(layer.receive(channel), seconds)


def test_authorise_applies_the_access_rules(alpha, tenants):
    assert realtime.authorise(alpha.user, alpha.organisation.id) == str(alpha.membership.pk)
    assert realtime.authorise(alpha.user, tenants[1].organisation.id) is None
    Membership.objects.filter(pk=alpha.membership.pk).update(status="suspendue")
    assert realtime.authorise(alpha.user, alpha.organisation.id) is None


def connect(user, organisation_id):
    communicator = WebsocketCommunicator(
        realtime.EventsConsumer.as_asgi(), f"/ws/v1/events?organisation={organisation_id}"
    )
    communicator.scope["user"] = user
    return communicator


def test_unknown_organisation_is_refused_on_connection(alpha, keep_test_connection):
    async def run():
        with patch.object(realtime, "authorise", return_value=None):
            communicator = connect(alpha.user, alpha.organisation.id)
            await communicator.connect()
            closed = await communicator.receive_output()
            assert (closed["type"], closed["code"]) == ("websocket.close", realtime.NOT_FOUND)

    async_to_sync(run)()


def test_rights_change_reaches_an_open_screen_within_five_seconds(
    alpha, django_capture_on_commit_callbacks, keep_test_connection
):
    """Critère de fin du lot 5 : un changement de droit atteint un écran ouvert en < 5 s."""
    target = person()

    def change_rights():
        with django_capture_on_commit_callbacks(execute=True):
            roles.assign(
                actor=None,
                membership_id=target.pk,
                role_id=Role.objects.get(code="technicien").pk,
                scope="organisation",
            )

    def suspend():
        with django_capture_on_commit_callbacks(execute=True):
            users.set_status(Membership.objects.get(pk=target.pk), "suspendue")

    async def run():
        allowed = {"value": target.pk}
        with (
            patch.object(realtime, "authorise", side_effect=lambda *a: allowed["value"]),
            patch.object(realtime, "_fresh", side_effect=lambda user: user),
        ):
            communicator = connect(alpha.user, alpha.organisation.id)
            connected, _ = await communicator.connect()
            assert connected
            started = time.monotonic()
            await sync_to_async(change_rights, thread_sensitive=True)()
            received = []
            while {"permissions.changed", "notification.created"} - set(received):
                received.append((await communicator.receive_json_from(timeout=5))["type"])
            assert time.monotonic() - started < 5
            # Une suspension coupe la connexion au premier événement suivant.
            allowed["value"] = None
            await sync_to_async(suspend, thread_sensitive=True)()
            assert (await communicator.receive_json_from(timeout=5))["type"] == "access.revoked"
            assert (await communicator.receive_output(timeout=5))["code"] == realtime.FORBIDDEN

    async_to_sync(run)()


def test_pending_events_are_sent_again_by_the_sweep(alpha):
    from apps.core.tasks import redispatch_pending

    layer = get_channel_layer()
    async_to_sync(layer.group_add)(events.group_for(alpha.organisation.id, "org"), "test.sweep")
    events.emit("permissions.changed")  # Sans validation : la diffusion immédiate n'a pas lieu.
    assert redispatch_pending() == 2
    assert async_to_sync(layer.receive)("test.sweep")["payload"]["type"] == "permissions.changed"
