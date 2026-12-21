"""Devises, taux de change et taxes (spécifications du Socle, section 4, lot L2)."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest
from django.db import IntegrityError, transaction

from apps.core.context import tenant_context
from apps.core.errors_identity import Refused
from apps.core.models import Establishment, Membership, Role, User
from apps.core.services import accounts, roles
from apps.socle.models import Currency, TaxRate
from apps.socle.services import money, profiles, taxes

pytestmark = pytest.mark.django_db
D = Decimal


@pytest.fixture
def alpha(tenants):
    tenant = tenants[0]
    with tenant_context(organisation_id=tenant.organisation.id, user_id=tenant.user.id):
        yield tenant


def refused(expected, call, *args, **kwargs):
    with pytest.raises(Refused) as error:
        call(*args, **kwargs)
    assert error.value.detail.code == expected


def calc(alpha, *lines, currency="USD", **options):
    return taxes.calculate(
        [taxes.Line(**line) for line in lines],
        establishment_id=alpha.establishment.pk,
        currency=currency,
        **options,
    )


def line(price, quantity=1, **extra):
    return {"unit_price": D(price), "quantity": D(quantity), **extra}


# Arrondis et conversion (4.2, RG-DEV-01 à 05).


def test_rounding_follows_the_currency_rule(alpha):
    assert money.quantize(D("2.345"), "USD") == D("2.35")
    Currency.objects.filter(code="USD").update(rounding="bancaire")
    assert money.quantize(D("2.345"), "USD") == D("2.34")
    Currency.objects.filter(code="CDF").update(cash_increment=D(50))
    assert money.quantize(D("1274"), "CDF", cash=True) == D("1250.00")
    assert money.quantize(D("1276"), "CDF", cash=True) == D("1300.00")


def test_conversion_uses_the_latest_dated_rate(alpha):
    morning = datetime(2026, 3, 1, 8, tzinfo=UTC)
    money.add_rate(source="USD", target="CDF", rate=D("2800"), valid_at=morning)
    money.add_rate(
        source="USD", target="CDF", rate=D("2850"), valid_at=morning + timedelta(hours=6)
    )
    assert money.convert(D(10), "USD", "CDF", morning + timedelta(hours=1))["amount"] == D(
        "28000.00"
    )
    assert money.convert(D(10), "USD", "CDF", morning + timedelta(hours=7))["amount"] == D(
        "28500.00"
    )
    back = money.convert(D("28500"), "CDF", "USD", morning + timedelta(hours=7))
    assert back["amount"] == D("10.00")  # Taux inverse quand seul USD/CDF est saisi.
    refused("TAUX_CHANGE_ABSENT", money.convert, D(1), "USD", "CDF", morning - timedelta(days=1))


def test_unknown_currency_and_invalid_rates_are_refused(alpha):
    refused("DEVISE_INCONNUE", money.add_rate, source="USD", target="EUR", rate=1)
    with pytest.raises(Refused):
        money.add_rate(source="USD", target="CDF", rate=0)


def test_rounding_rule_is_frozen_once_locked(alpha):
    unit = Currency.objects.get(code="USD")
    money.update_currency(unit.pk, name="Dollar US")
    Currency.objects.filter(pk=unit.pk).update(locked=True)
    refused("DEVISE_FIGEE", money.update_currency, unit.pk, decimals=3)
    money.update_currency(unit.pk, symbol="US$")


# Calcul des taxes (4.1, RG-TAX-03).


def test_added_vat(alpha):
    result = calc(alpha, line("100"))
    assert (result["total_ht"], result["total_tax"], result["total"]) == (
        D("100"),
        D("16.00"),
        D("116.00"),
    )


def test_included_price_is_divided_never_subtracted(alpha):
    tomorrow = date.today() + timedelta(days=1)
    taxes.create_tax(code="TVAI", name="TVA incluse", kind="pourcentage", mode="incluse", value=16)
    taxes.close_tax(alpha.tax.pk, on=tomorrow)
    result = calc(alpha, line("116"), on_date=tomorrow)
    assert (result["total_ht"], result["total_tax"], result["total"]) == (
        D("100.00"),
        D("16.00"),
        D("116.00"),
    )
    small = calc(alpha, line("10"), on_date=tomorrow)
    # 10 / 1,16 = 8,62 ; la TVA arrondie complète exactement le prix affiché.
    assert (small["total_ht"], small["total_tax"], small["total"]) == (
        D("8.62"),
        D("1.38"),
        D("10.00"),
    )


def test_compound_tax_applies_on_base_plus_previous_taxes(alpha):
    tomorrow = date.today() + timedelta(days=1)
    taxes.create_tax(
        code="SERV", name="Service", kind="pourcentage", mode="ajoutee", value=10, sequence=5
    )
    taxes.close_tax(alpha.tax.pk, on=tomorrow)
    taxes.create_tax(
        code="TVA16C",
        name="TVA",
        kind="pourcentage",
        mode="ajoutee",
        value=16,
        sequence=10,
        compound=True,
        valid_from=tomorrow,
    )
    result = calc(alpha, line("100"), on_date=tomorrow)
    amounts = {t["code"]: t["amount"] for t in result["lines"][0]["taxes"]}
    assert amounts == {"SERV": D("10.00"), "TVA16C": D("17.60")}
    assert result["total"] == D("127.60")


def test_fixed_tax_per_night_with_conversion(alpha):
    money.add_rate(
        source="USD", target="CDF", rate=D("2800"), valid_at=datetime(2026, 1, 1, tzinfo=UTC)
    )
    taxes.create_tax(
        code="SEJOUR",
        name="Taxe de séjour",
        kind="montant_fixe",
        mode="ajoutee",
        value=1,
        currency="USD",
        families=["hebergement"],
    )
    room = calc(alpha, line("50", 3, family="hebergement"))
    amounts = {t["code"]: t["amount"] for t in room["lines"][0]["taxes"]}
    assert amounts == {"TVA16": D("24.00"), "SEJOUR": D("3.00")}
    in_cdf = calc(alpha, line("140000", 3, family="hebergement"), currency="CDF")
    assert {t["code"]: t["amount"] for t in in_cdf["lines"][0]["taxes"]}["SEJOUR"] == D("8400.00")
    drink = calc(alpha, line("5", family="boissons"))
    assert [t["code"] for t in drink["lines"][0]["taxes"]] == ["TVA16"]


def test_tax_scope_by_establishment(alpha):
    other = Establishment.objects.create(code="R2", name="Bar", legal_entity=alpha.entity)
    taxes.update_tax(alpha.tax.pk, establishment_ids=[other.pk])
    assert calc(alpha, line("100"))["total_tax"] == D(0)


def test_discounts(alpha):
    result = calc(alpha, line("100", 2, discount_percent=D(10)), line("50", discount_amount=D(5)))
    assert [r["total_ht"] for r in result["lines"]] == [D("180.00"), D("45.00")]
    assert result["total"] == D("261.00")
    refused("REMISE_INVALIDE", calc, alpha, line("10", discount_amount=D(11)))


def test_exempted_customer(alpha):
    exemption = taxes.add_exemption(
        customer_id=alpha.customer.pk, reason="Organisation internationale"
    )
    assert calc(alpha, line("100"), customer_id=alpha.customer.pk)["total_tax"] == D(0)
    taxes.end_exemption(exemption.pk, on=date.today() + timedelta(days=1))
    later = calc(
        alpha, line("100"), customer_id=alpha.customer.pk, on_date=date.today() + timedelta(days=2)
    )
    assert later["total_tax"] == D("16.00")
    refused("MOTIF_OBLIGATOIRE", taxes.add_exemption, customer_id=alpha.customer.pk, reason=" ")


# Taux datés (RG-TAX-01, 02, 04).


def test_new_rate_keeps_the_old_one_for_earlier_dates(alpha):
    change = date.today() + timedelta(days=30)
    taxes.change_rate(alpha.tax.pk, value=D(18), valid_from=change)
    before = calc(alpha, line("100"), on_date=change - timedelta(days=1))
    after = calc(alpha, line("100"), on_date=change)
    assert (before["total_tax"], after["total_tax"]) == (D("16.00"), D("18.00"))
    refused("TAUX_ANTERIEUR", taxes.change_rate, alpha.tax.pk, value=D(17), valid_from=change)


def test_database_refuses_overlapping_rates(alpha):
    with pytest.raises(IntegrityError), transaction.atomic():
        TaxRate.objects.create(tax=alpha.tax, value=D(5), valid_from=date(2000, 1, 1))


def test_closed_tax_no_longer_applies(alpha):
    tomorrow = date.today() + timedelta(days=1)
    taxes.close_tax(alpha.tax.pk, on=tomorrow)
    assert calc(alpha, line("100"), on_date=tomorrow)["total_tax"] == D(0)
    assert calc(alpha, line("100"))["total_tax"] == D("16.00")
    refused("TAXE_CLOTUREE", taxes.change_rate, alpha.tax.pk, value=D(1), valid_from=tomorrow)


# Profil pays et accès.


def test_country_profile_is_idempotent(alpha):
    assert profiles.apply_profile() == {"currencies": [], "families": [], "taxes": []}
    assert set(Currency.objects.values_list("code", flat=True)) == {"USD", "CDF"}


def headers(tenant):
    return {
        "X-Organisation-Id": str(tenant.organisation.id),
        "X-Establishment-Id": str(tenant.establishment.pk),
    }


def test_api_calculation(client, alpha):
    client.force_login(alpha.user)
    body = {
        "currency": "USD",
        "lines": [{"quantity": "2", "unit_price": "25", "family": "boissons"}],
    }
    response = client.post(
        "/api/v1/socle/taxes/calculate",
        body,
        content_type="application/json",
        headers=headers(alpha),
    )
    assert response.status_code == 200, response.content
    assert (response.json()["total_tax"], response.json()["total"]) == ("8.00", "58.00")


def test_tax_settings_need_an_organisation_wide_role(client, alpha):
    roles.create_role(actor=None, name="Fiscalité", permissions={"tax.manage": None})
    membership, _ = accounts.create_local_account(username="fisc", first_name="F", last_name="I")
    Membership.objects.filter(pk=membership.pk).update(status="active")
    assignment = roles.assign(
        actor=None,
        membership_id=membership.pk,
        role_id=Role.objects.get(code="fiscalite").pk,
        scope="etablissements",
        establishment_ids=[alpha.establishment.pk],
    )
    User.objects.filter(pk=membership.user_id).update(must_change_password=False)
    client.force_login(User.objects.get(pk=membership.user_id))
    assert client.get("/api/v1/socle/taxes", headers=headers(alpha)).status_code == 403
    roles.revoke_assignment(assignment.pk, actor=None)
    roles.assign(
        actor=None,
        membership_id=membership.pk,
        role_id=Role.objects.get(code="fiscalite").pk,
        scope="organisation",
    )
    assert client.get("/api/v1/socle/taxes", headers=headers(alpha)).status_code == 200
