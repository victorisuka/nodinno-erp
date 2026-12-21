"""Facture partagée entre payeurs (Socle, section 5.5, RG-FAC-11)."""

from decimal import Decimal

import pytest

from apps.core.context import tenant_context
from apps.core.errors_identity import Refused
from apps.core.services import rights
from apps.socle.models import Invoice
from apps.socle.services import customers, invoices

pytestmark = pytest.mark.django_db
D = Decimal


@pytest.fixture
def alpha(tenants):
    tenant = tenants[0]
    with tenant_context(organisation_id=tenant.organisation.id, user_id=tenant.user.id):
        yield tenant


def note(tenant):
    return invoices.create_draft(
        establishment_id=tenant.establishment.pk,
        customer_id=tenant.customer.pk,
        origin_type="sejour",
        origin_id="S-9",
        lines=[
            {"label": "Chambre", "quantity": 3, "unit_price": "33.33", "family": "hebergement"},
            {"label": "Dîner", "quantity": 1, "unit_price": 25, "family": "restauration"},
        ],
    )


def test_percent_split_sums_exactly(alpha):
    draft = note(alpha)
    company = customers.create(kind="societe", company_name="Mines SA")
    group = invoices.issue_split(
        draft.pk,
        mode="pourcentage",
        parts=[
            {"customer_id": company.pk, "percent": "33.3333"},
            {"customer_id": alpha.customer.pk, "percent": "66.6667"},
        ],
        held=rights.for_membership(alpha.membership.pk),
    )
    parts = list(group.parts.order_by("part_number"))
    assert sum(p.total for p in parts) == group.original_total
    assert all(p.status == "emise" and p.number for p in parts)
    assert not Invoice.objects.filter(pk=draft.pk).exists()
    with pytest.raises(Refused):
        note(alpha)  # RG-FAC-12 : l'origine reste facturée.


def test_lines_split_and_refusals(alpha):
    draft = note(alpha)
    company = customers.create(kind="societe", company_name="Mines SA")
    room, dinner = draft.lines.order_by("position")
    held = rights.for_membership(alpha.membership.pk)
    with pytest.raises(Refused):
        invoices.issue_split(
            draft.pk,
            mode="lignes",
            parts=[{"customer_id": company.pk, "line_ids": [room.pk]}],
            held=held,
        )
    group = invoices.issue_split(
        draft.pk,
        mode="lignes",
        parts=[
            {"customer_id": company.pk, "line_ids": [room.pk]},
            {"customer_id": alpha.customer.pk, "line_ids": [dinner.pk]},
        ],
        held=held,
    )
    first, second = group.parts.order_by("part_number")
    assert (first.customer_id, first.total_ht) == (company.pk, D("99.99"))
    assert first.total + second.total == group.original_total
