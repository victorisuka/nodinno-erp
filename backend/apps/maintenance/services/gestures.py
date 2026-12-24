"""Gestes du technicien, faits avec ou sans réseau (E182, section 16.3).

L'appareil garde chaque geste et le renvoie jusqu'à la réponse : son identifiant le fait compter une
seule fois. Un refus n'inscrit rien ; l'appareil garde alors la saisie et montre la raison.
"""

from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from apps.core.context import current

from ..models import Gesture, WorkOrder
from . import common, orders

# En deçà, le geste est arrivé tout de suite : l'heure du serveur suffit.
PROMPT = timedelta(minutes=1)
Kind = Gesture.Kind


def moment(order, at, sent_at, now):
    """L'horloge de l'appareil peut être fausse : seul compte le temps écoulé depuis le geste."""
    age = max(sent_at - at, timedelta())
    if age >= now - order.created_at:
        return order.created_at
    return now - age


def _apply(order, kind, at, values, manager) -> None:
    if kind == Kind.PHOTO:
        orders.add_photo(order.pk, values["moment"], values["content"], manager=manager)
        return
    act = {
        Kind.START: orders.start,
        Kind.PAUSE: orders.pause,
        Kind.TASK: orders.set_task,
        Kind.FINISH: orders.finish,
    }[kind]
    act(order.pk, at=at, manager=manager, **values)


def receive(order_id, *, gesture_id, kind, at, sent_at, manager=False, **values) -> None:
    now, user_id = timezone.now(), current().user_id
    with transaction.atomic():
        # Le verrou fait se suivre deux envois du même geste.
        order = common.locked(WorkOrder, order_id)
        if Gesture.objects.filter(user_id=user_id, gesture_id=gesture_id).exists():
            return
        entered_at = moment(order, at, sent_at, now)
        late = now - entered_at > PROMPT
        _apply(order, kind, entered_at if late else None, values, manager)
        Gesture.objects.create(
            order=order,
            user_id=user_id,
            gesture_id=gesture_id,
            kind=kind,
            entered_at=entered_at,
            received_at=now,
        )
