import os
import subprocess
import sys
from unittest.mock import patch

import pytest
from django.db import DatabaseError, connection

from apps.core.models import User


@pytest.mark.django_db
def test_health_ok(client):
    response = client.get("/api/v1/health/")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_health_reports_database_failure(client):
    with patch("apps.core.views.connection.cursor", side_effect=DatabaseError):
        response = client.get("/api/v1/health/")
    assert response.status_code == 503
    assert response.json() == {"status": "unavailable"}


@pytest.mark.django_db
def test_database_roles_cannot_bypass_rls():
    with connection.cursor() as cursor:
        cursor.execute("SELECT current_user")
        assert cursor.fetchone() == ("nodinno_app",)
        cursor.execute(
            "SELECT bool_or(rolsuper OR rolbypassrls), count(*) FROM pg_roles"
            " WHERE rolname IN ('nodinno_app', 'nodinno_owner')"
        )
        assert cursor.fetchone() == (False, 2)


@pytest.mark.django_db
def test_passwords_are_hashed_with_argon2():
    user = User.objects.create_user(password="mot-de-passe-test", first_name="A", last_name="B")
    assert user.password.startswith("argon2$")


@pytest.mark.django_db
def test_email_is_unique_whatever_the_case_and_optional():
    User.objects.create_user(first_name="A", last_name="B", email="A@Example.test")
    User.objects.create_user(first_name="C", last_name="D", email="")
    User.objects.create_user(first_name="E", last_name="F")
    with pytest.raises(DatabaseError):
        User.objects.create_user(first_name="G", last_name="H", email="a@example.TEST")


def test_worker_discovers_the_email_task():
    """Dans un processus neuf, comme un worker : rien d'autre n'a importé les modules."""
    script = (
        "import django; django.setup();"
        "from config import celery_app as app; app.loader.import_default_modules();"
        "assert 'apps.core.tasks.send_email' in app.tasks"
    )
    env = {**os.environ, "DJANGO_SETTINGS_MODULE": "config.settings_test"}
    subprocess.run([sys.executable, "-c", script], check=True, env=env)  # noqa: S603
