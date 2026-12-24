"""Table de correspondance des comptes et des postes (décision C12, RG-PLC-05).

Nodinno propose une table d'après le modèle SYSCOHADA révisé, sans la dire officielle : le
comptable l'exporte, la corrige, la réimporte, puis une autre personne la publie.

Un compte rejoint le poste dont le numéro le prolonge de plus près. Le suffixe D ou C réserve un
numéro aux soldes débiteurs ou créditeurs : « 411D » à l'actif, « 41C » au passif.
"""

import re
from functools import cached_property

from django.db import transaction
from django.db.models import Max
from django.utils import timezone

from apps.core.context import current
from apps.core.errors_identity import Refused
from apps.core.services import audit, csv_files

from ..models import Account, EntryLine, StatementTable
from . import common

Status, Source = StatementTable.Status, StatementTable.Source
ASSETS, LIABILITIES, INCOME = "actif", "passif", "resultat"
STATEMENTS = (ASSETS, LIABILITIES, INCOME)
ITEM, TOTAL, GRAND = "poste", "total", "total_general"
KIND_CHOICES = [ITEM, TOTAL, GRAND]
KINDS = {"poste": ITEM, "total": TOTAL, "total général": GRAND, "total general": GRAND}
NAMES = {
    "actif": ASSETS, "passif": LIABILITIES, "résultat": INCOME, "resultat": INCOME,
}  # fmt: skip
SPEC = re.compile(r"([1-8][0-9]{0,11})([DC]?)")
CODE = re.compile(r"[A-Z0-9]{1,6}")
MAX_BYTES, MAX_ROWS = 512 * 1024, 500
HEAD = ("État", "Code", "Intitulé", "Type", "Comptes", "Amortissements", "Somme de")
COLUMNS = {
    "statement": ("état", "etat"),
    "code": ("code",),
    "label": ("intitulé", "intitule", "libellé", "libelle"),
    "kind": ("type",),
    "accounts": ("comptes",),
    "depreciation": ("amortissements", "amortissements et dépréciations"),
    "sum": ("somme de", "somme"),
}
LISTS = ("accounts", "depreciation", "sum")

PROPOSAL = """État;Code;Intitulé;Type;Comptes;Amortissements;Somme de
actif;AD;Immobilisations incorporelles;total;;;AE AF AG AH
actif;AE;Frais de développement et de prospection;poste;211 2181 2191;2811 28181 2911 29181 29191;
actif;AF;Brevets, licences, logiciels et droits similaires;poste;212 213 214 2193;2812 2813 2814 2912 2913 2914 29193;
actif;AG;Fonds commercial et droit au bail;poste;215 216;2815 2816 2915 2916;
actif;AH;Autres immobilisations incorporelles;poste;217 218 219;2817 2818 2917 2918 2919;
actif;AI;Immobilisations corporelles;total;;;AJ AK AL AM AN
actif;AJ;Terrains;poste;22;282 292;
actif;AK;Bâtiments;poste;231 232 233 237 2391;2831 2832 2833 2837 2931 2932 2933 2937 29391;
actif;AL;Aménagements, agencements et installations;poste;234 235 238 239;2834 2835 2838 2934 2935 2938 2939;
actif;AM;Matériel, mobilier et actifs biologiques;poste;24;284 294;
actif;AN;Matériel de transport;poste;245 2495;2845 2945 29495;
actif;AP;Avances et acomptes versés sur immobilisations;poste;25;295;
actif;AQ;Immobilisations financières;total;;;AR AS
actif;AR;Titres de participation;poste;26;296;
actif;AS;Autres immobilisations financières;poste;27;297;
actif;AZ;Total actif immobilisé;total;;;AD AI AP AQ
actif;BA;Actif circulant hors activités ordinaires;poste;48D;498;
actif;BB;Stocks et encours;poste;3;39;
actif;BG;Créances et emplois assimilés;total;;;BH BI BJ
actif;BH;Fournisseurs, avances versées;poste;409 40D;490;
actif;BI;Clients;poste;41D;491;
actif;BJ;Autres créances;poste;18D 42D 43D 44D 45D 46D 47D;49;
actif;BK;Total actif circulant;total;;;BA BB BG
actif;BQ;Titres de placement;poste;50;590;
actif;BR;Valeurs à encaisser;poste;51;591;
actif;BS;Banques, chèques postaux, caisse et assimilés;poste;52D 53D 54 55 57 58;59;
actif;BT;Total trésorerie-actif;total;;;BQ BR BS
actif;BU;Écart de conversion-actif;poste;478;;
actif;BZ;Total général;total général;;;AZ BK BT BU
passif;CA;Capital;poste;10;;
passif;CB;Apporteurs, capital non appelé;poste;109;;
passif;CD;Primes liées au capital social;poste;105;;
passif;CE;Écarts de réévaluation;poste;106;;
passif;CF;Réserves indisponibles;poste;111 112 113;;
passif;CG;Réserves libres;poste;11;;
passif;CH;Report à nouveau;poste;12;;
passif;CJ;Résultat net de l'exercice;poste;13;;
passif;CL;Subventions d'investissement;poste;14;;
passif;CM;Provisions réglementées;poste;15;;
passif;CP;Total capitaux propres et ressources assimilées;total;;;CA CB CD CE CF CG CH CJ CL CM
passif;DA;Emprunts et dettes financières diverses;poste;16 181 182 183 184;;
passif;DB;Dettes de location-acquisition;poste;17;;
passif;DC;Provisions pour risques et charges;poste;19;;
passif;DD;Total dettes financières et ressources assimilées;total;;;DA DB DC
passif;DF;Total ressources stables;total;;;CP DD
passif;DH;Dettes circulantes hors activités ordinaires;poste;48C 4998;;
passif;DI;Clients, avances reçues;poste;419 41C;;
passif;DJ;Fournisseurs d'exploitation;poste;40C;;
passif;DK;Dettes fiscales et sociales;poste;42C 43C 44C;;
passif;DM;Autres dettes;poste;18C 45C 46C 47C;;
passif;DN;Provisions pour risques à court terme;poste;499 599;;
passif;DP;Total passif circulant;total;;;DH DI DJ DK DM DN
passif;DQ;Banques, crédits d'escompte;poste;564 565;;
passif;DR;Banques, établissements financiers et crédits de trésorerie;poste;52C 53C 56;;
passif;DT;Total trésorerie-passif;total;;;DQ DR
passif;DV;Écart de conversion-passif;poste;479;;
passif;DZ;Total général;total général;;;DF DP DT DV
résultat;TA;Ventes de marchandises;poste;701;;
résultat;RA;Achats de marchandises;poste;601;;
résultat;RB;Variation de stocks de marchandises;poste;6031;;
résultat;XA;Marge commerciale;total;;;TA RA RB
résultat;TB;Ventes de produits fabriqués;poste;702 703 704;;
résultat;TC;Travaux, services vendus;poste;705 706;;
résultat;TD;Produits accessoires;poste;707;;
résultat;XB;Chiffre d'affaires;total;;;TA TB TC TD
résultat;TE;Production stockée ou déstockage;poste;73;;
résultat;TF;Production immobilisée;poste;72;;
résultat;TG;Subventions d'exploitation;poste;71;;
résultat;TH;Autres produits;poste;75;;
résultat;TI;Transferts de charges d'exploitation;poste;781;;
résultat;RC;Achats de matières premières et fournitures liées;poste;602;;
résultat;RD;Variation de stocks de matières premières et fournitures liées;poste;6032;;
résultat;RE;Autres achats;poste;60;;
résultat;RF;Variation de stocks d'autres approvisionnements;poste;603;;
résultat;RG;Transports;poste;61;;
résultat;RH;Services extérieurs;poste;62 63;;
résultat;RI;Impôts et taxes;poste;64;;
résultat;RJ;Autres charges;poste;65;;
résultat;XC;Valeur ajoutée;total;;;XB RA RB TE TF TG TH TI RC RD RE RF RG RH RI RJ
résultat;RK;Charges de personnel;poste;66;;
résultat;XD;Excédent brut d'exploitation;total;;;XC RK
résultat;TJ;Reprises d'amortissements, provisions et dépréciations;poste;79;;
résultat;RL;Dotations aux amortissements, provisions et dépréciations;poste;68 69;;
résultat;XE;Résultat d'exploitation;total;;;XD TJ RL
résultat;TK;Revenus financiers et assimilés;poste;77;;
résultat;TL;Reprises de provisions et dépréciations financières;poste;797;;
résultat;TM;Transferts de charges financières;poste;787;;
résultat;RM;Frais financiers et charges assimilées;poste;67;;
résultat;RN;Dotations aux provisions et dépréciations financières;poste;697;;
résultat;XF;Résultat financier;total;;;TK TL TM RM RN
résultat;XG;Résultat des activités ordinaires;total;;;XE XF
résultat;TN;Produits des cessions d'immobilisations;poste;82;;
résultat;TO;Autres produits hors activités ordinaires;poste;84 86 88;;
résultat;RO;Valeurs comptables des cessions d'immobilisations;poste;81;;
résultat;RP;Autres charges hors activités ordinaires;poste;83 85;;
résultat;XH;Résultat hors activités ordinaires;total;;;TN TO RO RP
résultat;RQ;Participation des travailleurs;poste;87;;
résultat;RS;Impôts sur le résultat;poste;89;;
résultat;XI;Résultat net;total général;;;XG XH RQ RS
"""  # noqa: E501


class Table:
    """Une table prête à l'emploi : à quel poste va ce compte, avec ce solde ?"""

    def __init__(self, items):
        self.items = items

    @cached_property
    def _index(self) -> dict:
        """{bilan ou résultat: {(numéro, sens): (état, code, colonne)}}"""
        found = {True: {}, False: {}}
        for item in self.items:
            for column in ("accounts", "depreciation"):
                for spec in item[column]:
                    number, side = SPEC.fullmatch(spec).groups()
                    place = (item["statement"], item["code"], column)
                    found[item["statement"] == INCOME][number, side] = place
        return found

    def place(self, number, *, income, debit):
        """(état, code, colonne) du poste qui reçoit ce solde ; None si aucun."""
        index = self._index[income]
        for length in range(len(number), 0, -1):
            for side in ("D" if debit else "C", ""):
                if found := index.get((number[:length], side)):
                    return found
        return None

    def covers(self, number, *, income) -> bool:
        """Quel que soit le sens de son solde, ce compte a un poste."""
        return all(self.place(number, income=income, debit=side) for side in (True, False))


# Lecture d'un fichier.


def _expand(code, items, path=()) -> list[str]:
    """Postes comptés dans un total ; un total ne se contient pas lui-même."""
    if code in path:
        raise Refused(f"Le total {path[0]} se contient lui-même.")
    item = items[code]
    if item["kind"] == ITEM:
        return [code]
    return [leaf for part in item["sum"] for leaf in _expand(part, items, (*path, code))]


def _item(row) -> dict:
    """Une ligne du fichier, vérifiée seule."""
    statement = NAMES.get(row["statement"].casefold())
    if statement is None:
        raise Refused("État inconnu : actif, passif ou résultat.")
    kind = KINDS.get(row["kind"].casefold())
    if kind is None:
        raise Refused("Type inconnu : poste, total ou total général.")
    code = row["code"].upper()
    if not CODE.fullmatch(code):
        raise Refused("Code invalide : 1 à 6 lettres ou chiffres.")
    if not row["label"] or len(row["label"]) > 200:
        raise Refused("Intitulé absent, ou de plus de 200 caractères.")
    lists = {name: re.split(r"[\s,+]+", row[name].upper().strip()) for name in LISTS}
    lists = {name: [part for part in parts if part] for name, parts in lists.items()}
    for spec in (*lists["accounts"], *lists["depreciation"]):
        if not SPEC.fullmatch(spec):
            raise Refused(f"« {spec} » n'est pas un numéro de compte, suivi ou non de D ou C.")
    if kind == ITEM and (lists["sum"] or not lists["accounts"]):
        raise Refused("Un poste reçoit des comptes, et aucune somme.")
    if kind != ITEM and (not lists["sum"] or lists["accounts"] or lists["depreciation"]):
        raise Refused("Un total additionne des codes, et ne reçoit aucun compte.")
    if lists["depreciation"] and statement != ASSETS:
        raise Refused("Seul l'actif sépare les amortissements.")
    return {"statement": statement, "code": code, "label": row["label"], "kind": kind, **lists}


def _whole(items) -> list[str]:
    """Ce qui ne se voit que sur la table entière."""
    messages = []
    for statement in STATEMENTS:
        part = {item["code"]: item for item in items if item["statement"] == statement}
        grand = [item["code"] for item in part.values() if item["kind"] == GRAND]
        if len(grand) != 1:
            messages.append(f"L'état « {statement} » doit avoir un seul total général.")
            continue
        unknown = {c for item in part.values() for c in item["sum"] if c not in part}
        if unknown:
            messages.append(f"Codes inconnus à l'état « {statement} » : {_join(unknown)}.")
            continue
        try:
            for code in part:
                _expand(code, part)
        except Refused as error:
            messages.append(str(error.detail))
            continue
        leaves = _expand(grand[0], part)
        if twice := {code for code in leaves if leaves.count(code) > 1}:
            messages.append(f"Comptés deux fois dans {grand[0]} : {_join(twice)}.")
        missing = {code for code, item in part.items() if item["kind"] == ITEM} - set(leaves)
        if missing:
            messages.append(f"Absents du total général {grand[0]} : {_join(missing)}.")
    return messages


def _join(values) -> str:
    return ", ".join(sorted(values))


def read(content: bytes) -> tuple[list[dict], list[dict]]:
    """(postes, erreurs) ; une erreur : {line, message}, ligne 0 pour l'ensemble du fichier."""
    if len(content) > MAX_BYTES or content.startswith(b"PK"):
        raise Refused("Donnez un fichier CSV de moins de 512 Ko.", code="IMPORT_INVALIDE")
    rows = csv_files.rows(content)
    ranks = csv_files.columns(rows[0], COLUMNS) if rows else {}
    if not {"statement", "code", "label", "kind", "accounts", "sum"} <= set(ranks):
        raise Refused(
            "La première ligne doit nommer les colonnes : partez du fichier exporté.",
            code="IMPORT_INVALIDE",
        )
    if len(rows) > MAX_ROWS:
        raise Refused(f"{MAX_ROWS} lignes au plus.", code="IMPORT_INVALIDE")
    items, errors, codes, specs = [], [], set(), set()
    for line, row in enumerate(rows[1:], start=2):
        if not any(cell.strip() for cell in row):
            continue
        cells = {
            name: row[ranks[name]].strip() if name in ranks and ranks[name] < len(row) else ""
            for name in COLUMNS
        }
        try:
            item = _item(cells)
            key = item["statement"], item["code"]
            if key in codes:
                raise Refused(f"Le code {item['code']} figure déjà dans cet état.")
            codes.add(key)
            for spec in (*item["accounts"], *item["depreciation"]):
                place = item["statement"] == INCOME, spec
                if place in specs:
                    raise Refused(f"« {spec} » est déjà donné à un autre poste.")
                specs.add(place)
            items.append(item)
        except Refused as error:
            errors.append({"line": line, "message": str(error.detail)})
    if not errors:
        errors = [{"line": 0, "message": message} for message in _whole(items)]
    return items, errors


def write(items) -> bytes:
    """Le même format qu'à l'import, à corriger dans un tableur."""
    names = {ASSETS: "actif", LIABILITIES: "passif", INCOME: "résultat"}
    kinds = {ITEM: "poste", TOTAL: "total", GRAND: "total général"}
    return csv_files.build(
        HEAD,
        (
            (
                names[item["statement"]],
                item["code"],
                item["label"],
                kinds[item["kind"]],
                *(" ".join(item[name]) for name in LISTS),
            )
            for item in items
        ),
    )


# Versions.


def published(ledger) -> StatementTable | None:
    return StatementTable.objects.filter(ledger=ledger, status=Status.PUBLISHED).first()


def uncovered(ledger, items, *, used=False) -> list[str]:
    """Comptes ouverts à la saisie sans poste ; `used` : seulement ceux qui ont des lignes."""
    table = Table(items)
    rows = Account.objects.filter(ledger=ledger).exclude(status=Account.Status.ARCHIVED)
    if used:
        rows = rows.filter(pk__in=EntryLine.objects.filter(entry__ledger=ledger).values("account"))
    else:
        rows = rows.filter(children__isnull=True)
    return [
        number
        for number, nature in rows.order_by("number").values_list("number", "nature")
        if not table.covers(number, income=nature != Account.Nature.BALANCE)
    ]


def _draft(ledger, items, source) -> StatementTable:
    """Un seul brouillon à la fois : le nouveau remplace l'ancien."""
    tables = StatementTable.objects.filter(ledger=ledger)
    tables.filter(status=Status.DRAFT).delete()
    last = tables.aggregate(last=Max("number"))["last"] or 0
    table = StatementTable(
        ledger=ledger,
        number=last + 1,
        items=items,
        source=source,
        prepared_by_id=current().user_id,
    )
    table.save()
    audit.record(
        "statement_table.prepare",
        table,
        after={"number": table.number, "source": source, "items": len(items)},
    )
    common.changed()
    return table


def propose(ledger_id) -> StatementTable:
    with transaction.atomic():
        ledger = common.lock(ledger_id)
        items, _ = read(PROPOSAL.encode())
        return _draft(ledger, items, Source.PROPOSED)


def load(ledger_id, content) -> tuple[StatementTable | None, list[dict]]:
    """Tout le fichier ou rien : une table incomplète donnerait un état faux."""
    with transaction.atomic():
        ledger = common.lock(ledger_id)
        items, errors = read(content)
        return (None, errors) if errors else (_draft(ledger, items, Source.FILE), [])


def discard(ledger_id, table_id, *, expected_version) -> None:
    with transaction.atomic():
        table = _locked(ledger_id, table_id, expected_version)
        audit.record("statement_table.discard", table, before={"number": table.number})
        table.delete()
        common.changed()


def _locked(ledger_id, table_id, expected_version) -> StatementTable:
    ledger = common.lock(ledger_id)
    table = StatementTable.objects.select_for_update().get(pk=table_id, ledger=ledger)
    common.check_version(table, expected_version)
    if table.status != Status.DRAFT:
        raise Refused("Cette table est publiée : elle se remplace.", code="TABLE_PUBLIEE")
    return table


def publish(ledger_id, table_id, *, expected_version) -> StatementTable:
    """Une autre personne que l'auteur publie ; les états suivants l'utilisent."""
    with transaction.atomic():
        table = _locked(ledger_id, table_id, expected_version)
        if table.prepared_by_id == current().user_id:
            raise Refused(
                "Vous avez préparé cette table : une autre personne la publie.",
                code="AUTO_APPROBATION",
            )
        if missing := uncovered(table.ledger, table.items, used=True):
            raise Refused(
                f"Ces comptes ont des écritures et aucun poste : {', '.join(missing[:10])}.",
                code="COMPTE_SANS_POSTE",
            )
        if before := published(table.ledger):
            before.status = Status.REPLACED
            before.version += 1
            before.save()
        table.status = Status.PUBLISHED
        table.published_at, table.published_by_id = timezone.now(), current().user_id
        table.version += 1
        table.save()
        audit.record(
            "statement_table.publish",
            table,
            before={"number": before.number if before else None},
            after={"number": table.number},
        )
        common.changed()
    return table
