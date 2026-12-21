"""Adaptateur de facturation certifiée (spécifications du Socle, 5.3 et RG-FAC-13 ; EF-TRA-46).

Le profil pays dira si la certification est exigée et auprès de qui ; en attendant, elle est
désactivée (`SOCLE_CERTIFICATION_ADAPTER` vide). Un adaptateur réel implémente `certify` :
il renvoie l'identifiant officiel, lève `CertificationRefused` pour un refus définitif, ou
toute autre exception pour une panne passagère, rejouée automatiquement.
"""

import importlib
from dataclasses import dataclass

from django.conf import settings


@dataclass(frozen=True)
class Certified:
    identifier: str


class CertificationRefused(Exception):
    """Refus définitif de l'autorité : la facture ne sera pas certifiée en l'état."""


class CertificationAdapter:
    name = "abstrait"

    def certify(self, invoice) -> Certified:  # pragma: no cover - interface
        raise NotImplementedError


class SimulatedAdapter(CertificationAdapter):
    """Pour le développement et les tests : certifie tout, sauf un total réglé pour échouer."""

    name = "simulé"
    # Un total égal à cette valeur simule une panne passagère de l'autorité.
    FAILING_TOTAL = None

    def certify(self, invoice) -> Certified:
        if self.FAILING_TOTAL is not None and invoice.total == self.FAILING_TOTAL:
            raise ConnectionError("Autorité de certification injoignable (simulation).")
        return Certified(identifier=f"SIM-{invoice.number}")


def adapter() -> CertificationAdapter | None:
    path = getattr(settings, "SOCLE_CERTIFICATION_ADAPTER", "")
    if not path:
        return None
    module, _, name = path.rpartition(".")
    return getattr(importlib.import_module(module), name)()


def enabled() -> bool:
    return adapter() is not None
