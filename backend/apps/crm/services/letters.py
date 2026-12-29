"""Contenu d'un message : contrôler ce qui est écrit, puis l'écrire à une personne (7.4).

Un contenu est fait de blocs, jamais de HTML saisi : il n'y a donc aucune balise à filtrer. Un champ
ne lit que la liste `FIELDS`. L'expéditeur, ses coordonnées et le moyen d'arrêt sont ajoutés ici :
l'auteur ne peut pas les retirer.

{"fr": {"subject", "blocks": [{"kind", "text", "url", "image_id"}], "fallbacks": {champ: texte}}}
"""

import base64
import re
from dataclasses import dataclass
from html import escape
from urllib.parse import urlsplit

from apps.core.errors_identity import Refused
from apps.core.services import files, sms
from apps.socle.services import languages
from apps.socle.services.languages import say

from ..models import Channel, MailImage

TITLE, TEXT, BUTTON, IMAGE = KINDS = ["titre", "texte", "bouton", "image"]
# Champ → peut-il être vide pour un client ? Alors un texte de remplacement est obligatoire.
FIELDS = {
    "prenom": True,
    "etablissement": False,
    "dernier_passage": True,
    "code": False,
    "niveau": True,
    "solde": True,
}
MARK = re.compile(r"\{([^{}]*)\}")
MAX_BLOCKS = 20
REASONS = {
    "offres": (
        "Vous recevez ce message parce que vous avez accepté de recevoir nos offres.",
        "You receive this message because you agreed to receive our offers.",
    ),
    "anniversaire": (
        "Vous recevez ce message parce que vous avez accepté une attention pour votre "
        "anniversaire.",
        "You receive this message because you agreed to receive a birthday message.",
    ),
    "satisfaction": (
        "Vous recevez ce message parce que vous avez accepté de donner votre avis.",
        "You receive this message because you agreed to give your opinion.",
    ),
}


def _bad(message, code):
    raise Refused(message, code=code)


def link_ok(url) -> bool:
    """Forme d'un lien public. Le serveur ne l'ouvre pas : l'essai reçu sert à le vérifier."""
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return False
    host = parts.hostname or ""
    public = re.fullmatch(r"([a-z0-9-]+\.)+[a-z][a-z0-9-]+", host.lower())
    return bool(
        parts.scheme == "https" and public and port is None and not parts.username
    ) and not re.search(r"\s", url)


def used(content) -> set:
    parts = [content["subject"], *(block["text"] for block in content["blocks"])]
    return {name for part in parts for name in MARK.findall(part)}


def _block(block) -> dict:
    kind, text = block["kind"], block.get("text", "").strip()
    found = {"kind": kind, "text": text}
    if kind == IMAGE:
        if not text:
            _bad("Décrivez l'image en quelques mots.", "TEXTE_ALTERNATIF_ABSENT")
        image = MailImage.objects.filter(pk=block.get("image_id")).first()
        if image is None:
            _bad("Choisissez une image.", "IMAGE_ABSENTE")
        return {**found, "image_id": str(image.pk)}
    if not text:
        _bad("Un bloc est vide.", "CONTENU_VIDE")
    if kind == BUTTON:
        url = block.get("url", "").strip()
        if not link_ok(url):
            _bad("Un lien commence par https:// et mène à un site public.", "LIEN_INVALIDE")
        return {**found, "url": url}
    return found


def _one(content, channel) -> dict:
    subject = " ".join(content["subject"].split())
    if channel == Channel.SMS:
        subject = ""
        if [block["kind"] for block in content["blocks"]] != [TEXT]:
            _bad("Un SMS est un seul texte.", "CONTENU_SMS")
    elif not subject:
        _bad("L'objet est obligatoire.", "OBJET_VIDE")
    if not content["blocks"]:
        _bad("Le message est vide.", "CONTENU_VIDE")
    if len(content["blocks"]) > MAX_BLOCKS:
        _bad(f"Un message compte {MAX_BLOCKS} blocs au plus.", "CONTENU_TROP_LONG")
    found = {"subject": subject, "blocks": [_block(block) for block in content["blocks"]]}
    names = used(found)
    if names - set(FIELDS):
        _bad(f"Le champ {{{sorted(names - set(FIELDS))[0]}}} n'existe pas.", "CHAMP_INCONNU")
    given = {name: text.strip() for name, text in content.get("fallbacks", {}).items()}
    found["fallbacks"] = {name: given.get(name, "") for name in sorted(names) if FIELDS[name]}
    for name, text in found["fallbacks"].items():
        if not text:
            _bad(
                f"Dites ce qui remplace le champ {{{name}}} quand il est vide.",
                "REMPLACEMENT_ABSENT",
            )
    return found


def checked(contents, channel=Channel.EMAIL) -> dict:
    """Le contenu prêt à servir, langue par langue ; sinon, la raison précise."""
    if not contents or set(contents) - set(languages.CHOICES):
        _bad("Écrivez le message en français ou en anglais.", "CONTENU_VIDE")
    return {language: _one(content, channel) for language, content in contents.items()}


def kept(contents) -> dict:
    """Un brouillon garde ce qui est écrit, même incomplet."""
    return {
        language: {
            "subject": content["subject"],
            "blocks": [
                {
                    "kind": block["kind"],
                    "text": block.get("text", ""),
                    **({"url": block.get("url", "")} if block["kind"] == BUTTON else {}),
                    **(
                        {"image_id": str(block["image_id"])}
                        if block["kind"] == IMAGE and block.get("image_id")
                        else {}
                    ),
                }
                for block in content["blocks"]
            ],
            "fallbacks": {
                name: text for name, text in content.get("fallbacks", {}).items() if name in FIELDS
            },
        }
        for language, content in contents.items()
    }


def needs_default(contents, establishment) -> None:
    """À défaut de la langue du client, celle de l'établissement s'applique : elle existe donc."""
    if languages.code(establishment.language) not in contents:
        _bad(
            "Écrivez aussi le message dans la langue de l'établissement.",
            "LANGUE_PAR_DEFAUT_ABSENTE",
        )


def language_for(contents, customer, establishment) -> str:
    wanted = languages.of(customer, establishment)
    return wanted if wanted in contents else languages.code(establishment.language)


@dataclass(frozen=True)
class Offer:
    """Geste promis : ses conditions et sa date de fin s'écrivent toujours (RG-CAM-08)."""

    text: str
    conditions: str
    until: object
    code: str


@dataclass(frozen=True)
class Letter:
    subject: str
    text: str
    html: str
    images: tuple


def _filled(text, values, fallbacks) -> str:
    return MARK.sub(lambda m: values.get(m[1]) or fallbacks.get(m[1], ""), text)


def _offer_lines(offer, language) -> list[str]:
    until = languages.day(offer.until, language)
    return [
        offer.text,
        offer.conditions,
        say(language, f"Valable jusqu'au {until}.", f"Valid until {until}."),
        say(
            language,
            f"Code à citer à la réservation : {offer.code}",
            f"Code to quote when booking: {offer.code}",
        ),
    ]


BOX = "font-family:Arial,sans-serif;font-size:16px;line-height:1.5;color:#1f2933;"
PLAIN = 'style="margin:0 0 16px"'


def _button(url, said) -> str:
    return (
        f'<p {PLAIN}><a href="{escape(url)}" style="display:inline-block;padding:12px 20px;'
        f'background:#0b6e99;color:#ffffff;text-decoration:none;border-radius:6px">{said}</a></p>'
    )


def short(contents, language, *, values, establishment, stop, offer=None, extra=None) -> str:
    """Le SMS entier : les mots de l'auteur, puis l'offre, l'expéditeur et le moyen d'arrêt."""
    content, name = contents[language], sms.plain(establishment.name)
    values = {**values, "etablissement": name}
    lines = [_filled(content["blocks"][0]["text"], values, content.get("fallbacks", {}))]
    if extra:
        lines.append(extra)
    if offer:
        lines += _offer_lines(offer, language)
    # Le téléphone et le courriel de l'hôtel sont sur la page du lien, pas dans le SMS.
    return "\n".join([*lines, f"{name}. {stop}"])


def write(
    contents,
    language,
    *,
    values,
    purpose,
    establishment,
    stop_url,
    offer=None,
    extra=None,
    link=None,
    inline=False,
) -> Letter:
    """`link(rang, url)` : l'adresse à suivre pour un bouton. `extra` : l'adresse du questionnaire,
    sous un bouton que l'auteur n'a pas à écrire. `inline` : images dans la page, pour
    l'aperçu à l'écran."""
    content = contents[language]
    fallbacks = content.get("fallbacks", {})
    text, page, images = [], [], {}

    def fill(value):
        return _filled(value, values, fallbacks)

    for rank, block in enumerate(content["blocks"]):
        said = fill(block["text"])
        safe = escape(said).replace("\n", "<br>")
        if block["kind"] == TITLE:
            text.append(said.upper())
            page.append(f'<h1 style="font-size:22px;margin:0 0 16px">{safe}</h1>')
        elif block["kind"] == TEXT:
            text.append(said)
            page.append(f"<p {PLAIN}>{safe}</p>")
        elif block["kind"] == BUTTON:
            url = link(rank, block.get("url", "")) if link else block.get("url", "")
            text.append(f"{said} : {url}")
            page.append(_button(url, safe))
        else:
            image = (
                MailImage.objects.select_related("file").filter(pk=block.get("image_id")).first()
            )
            if image is None:
                continue
            body = files.read(image.file)
            images[str(image.pk)] = body
            source = (
                f"data:image/jpeg;base64,{base64.b64encode(body).decode()}"
                if inline
                else f"cid:{image.pk}"
            )
            page.append(
                f'<p {PLAIN}><img src="{source}" alt="{escape(said)}" '
                f'style="max-width:100%;height:auto;border:0"></p>'
            )
    if extra:
        said = say(language, "Donner mon avis", "Give my opinion")
        text.append(f"{said} : {extra}")
        page.append(_button(extra, said))
    if offer:
        lines = _offer_lines(offer, language)
        text.append("\n".join(lines))
        shown = "<br>".join(escape(line).replace("\n", "<br>") for line in lines)
        page.append(f'<p style="margin:0 0 16px;padding:12px;border:1px solid #cbd2d9">{shown}</p>')
    foot = [
        establishment.name,
        *(v for v in (establishment.address, establishment.phone, establishment.email) if v),
        say(language, *REASONS[purpose]),
    ]
    stop = say(language, "Ne plus recevoir ces messages", "Stop receiving these messages")
    text.append("-- \n" + "\n".join([*foot, f"{stop} : {stop_url}"]))
    small = "<br>".join(escape(line).replace("\n", ", ") for line in foot)
    return Letter(
        subject=" ".join(fill(content["subject"]).split()),
        text="\n\n".join(text) + "\n",
        html=(
            f'<!DOCTYPE html><html lang="{language}"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width"></head>'
            f'<body style="margin:0;padding:16px"><div style="{BOX}max-width:600px;margin:0 auto">'
            f"{''.join(page)}"
            f'<p style="font-size:13px;color:#52606d;margin:24px 0 0">{small}<br>'
            f'<a href="{escape(stop_url)}" style="color:#52606d">{stop}</a></p></div></body></html>'
        ),
        images=tuple(images.items()),
    )
