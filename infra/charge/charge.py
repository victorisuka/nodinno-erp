"""Test de charge des lectures de l'API (exigence 14.3 : 95 % des lectures sous 300 ms).

Se connecte avec un compte local, puis lance des lectures en parallèle sur quelques routes
courantes et affiche les temps de réponse. Échoue si le 95e centile dépasse la cible.
Aucune dépendance hors de la bibliothèque standard (pyotp si le compte a un second facteur).

    py -3.15 infra/charge/charge.py --url http://127.0.0.1:8000 --organisation DEMO \
        --identifiant admin --mot-de-passe ... --secret-totp ... --clients 10 --requetes 500
"""

import argparse
import http.cookiejar
import json
import statistics
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor

ROUTES = ["me/context", "establishments", "users?page=1", "roles", "organisation"]


class Session:
    def __init__(self, base):
        if not base.startswith(("http://", "https://")):
            raise SystemExit("L'URL doit commencer par http:// ou https://")
        self.base = base.rstrip("/") + "/api/v1/"
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))
        self.headers = {}

    def csrf(self):
        return next((c.value for c in self.jar if c.name == "csrftoken"), "")

    def call(self, path, body=None):
        data = None if body is None else json.dumps(body).encode()
        method = "POST" if body is not None else "GET"
        request = urllib.request.Request(self.base + path, data=data, method=method)  # noqa: S310
        for name, value in self.headers.items():
            request.add_header(name, value)
        if body is not None:
            request.add_header("Content-Type", "application/json")
            request.add_header("X-CSRFToken", self.csrf())
            request.add_header("Referer", self.base)
        # URL donnée par l'exploitant en argument ; seuls http et https ont un sens ici.
        with self.opener.open(request, timeout=30) as response:  # noqa: S310
            raw = response.read()
            return json.loads(raw) if raw else None


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--url", default="http://127.0.0.1:8000")
    parser.add_argument("--organisation", required=True)
    parser.add_argument("--identifiant", required=True)
    parser.add_argument("--mot-de-passe", required=True)
    parser.add_argument("--secret-totp", default="")
    parser.add_argument("--clients", type=int, default=10)
    parser.add_argument("--requetes", type=int, default=500)
    parser.add_argument("--cible-ms", type=float, default=300)
    options = parser.parse_args()

    session = Session(options.url)
    session.call("auth/csrf")
    result = session.call(
        "auth/login",
        {
            "organisation_code": options.organisation,
            "username": options.identifiant,
            "password": options.mot_de_passe,
        },
    )
    if result and result.get("status") == "mfa_required":
        import pyotp

        session.call("auth/mfa/verify", {"code": pyotp.TOTP(options.secret_totp).now()})
    me = session.call("me")
    session.headers["X-Organisation-Id"] = me["organisations"][0]["organisation_id"]

    def one(index):
        route = ROUTES[index % len(ROUTES)]
        started = time.perf_counter()
        try:
            session.call(route)
            return route, (time.perf_counter() - started) * 1000, None
        except Exception as error:  # noqa: BLE001
            return route, (time.perf_counter() - started) * 1000, error

    started = time.perf_counter()
    with ThreadPoolExecutor(options.clients) as pool:
        results = list(pool.map(one, range(options.requetes)))
    total = time.perf_counter() - started

    durations = sorted(ms for _, ms, error in results if error is None)
    errors = [str(error) for _, _, error in results if error is not None]
    if not durations:
        print("Aucune réponse :", errors[:3])
        return 1
    p95 = durations[int(len(durations) * 0.95) - 1]
    print(
        f"{len(results)} lectures, {options.clients} clients, {total:.1f} s, "
        f"{len(results) / total:.0f} requêtes/s"
    )
    print(
        f"médiane {statistics.median(durations):.0f} ms, 95e centile {p95:.0f} ms, "
        f"max {durations[-1]:.0f} ms, erreurs {len(errors)}"
    )
    for route in ROUTES:
        own = sorted(ms for r, ms, e in results if r == route and e is None)
        if own:
            print(f"  {route:<16} 95e centile {own[int(len(own) * 0.95) - 1]:.0f} ms")
    if errors:
        print("Erreurs (extrait) :", errors[:3])
    return 0 if p95 <= options.cible_ms and not errors else 1


if __name__ == "__main__":
    sys.exit(main())
