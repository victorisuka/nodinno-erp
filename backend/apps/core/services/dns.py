"""Lire les enregistrements TXT d'un domaine (RFC 1035), pour vérifier un expéditeur.

Une question, une réponse : le résolveur suit lui-même les alias. Aucune bibliothèque de plus.
"""

import ipaddress
import secrets
import socket
import struct
from pathlib import Path

from django.conf import settings

TXT, INTERNET = 16, 1
TIMEOUT = 4
NO_SUCH_NAME = 3


class Unavailable(Exception):
    """Aucun résolveur n'a répondu : on ne sait pas, ce n'est pas une absence."""


def servers() -> list[str]:
    if settings.DNS_SERVERS:
        return settings.DNS_SERVERS
    path = Path("/etc/resolv.conf")
    lines = path.read_text().splitlines() if path.exists() else []
    return [line.split()[1] for line in lines if line.startswith("nameserver ")]


def _question(name, number) -> bytes:
    labels = [label.encode("idna") for label in name.rstrip(".").split(".")]
    if not all(0 < len(label) < 64 for label in labels):
        raise ValueError("Nom de domaine invalide.")
    asked = b"".join(bytes([len(label)]) + label for label in labels) + b"\0"
    return (
        struct.pack(">6H", number, 0x0100, 1, 0, 0, 0) + asked + struct.pack(">2H", TXT, INTERNET)
    )


def _skip(data, at) -> int:
    """Fin d'un nom, compressé ou non."""
    while True:
        size = data[at]
        if size >= 0xC0:
            return at + 2
        at += 1 + size
        if not size:
            return at


def _answers(data) -> list[str]:
    _, flags, questions, count, _, _ = struct.unpack(">6H", data[:12])
    if flags & 0xF == NO_SUCH_NAME:
        return []
    if flags & 0xF:
        raise Unavailable
    at, found = 12, []
    for _ in range(questions):
        at = _skip(data, at) + 4
    for _ in range(count):
        at = _skip(data, at)
        kind, _, _, size = struct.unpack(">2HIH", data[at : at + 10])
        at += 10
        if kind == TXT:
            # Un long texte est découpé en morceaux de 255 octets au plus.
            row, end, parts = at, at + size, []
            while row < end:
                parts.append(data[row + 1 : row + 1 + data[row]])
                row += 1 + data[row]
            found.append(b"".join(parts).decode("utf-8", "replace"))
        at += size
    return found


def _over_udp(server, question) -> bytes:
    family = socket.AF_INET6 if ipaddress.ip_address(server).version == 6 else socket.AF_INET
    with socket.socket(family, socket.SOCK_DGRAM) as link:
        link.settimeout(TIMEOUT)
        link.connect((server, 53))
        link.send(question)
        return link.recv(4096)


def _over_tcp(server, question) -> bytes:
    with socket.create_connection((server, 53), timeout=TIMEOUT) as link:
        link.sendall(struct.pack(">H", len(question)) + question)
        with link.makefile("rb") as stream:
            return stream.read(struct.unpack(">H", stream.read(2))[0])


def txt(name) -> list[str]:
    """Textes publiés sous ce nom ; vide s'il n'existe pas."""
    number = secrets.randbelow(65536)
    question = _question(name, number)
    for server in servers():
        try:
            data = _over_udp(server, question)
            if data[2] & 0x02:  # Réponse tronquée : on la redemande en entier.
                data = _over_tcp(server, question)
            if struct.unpack(">H", data[:2])[0] == number:
                return _answers(data)
        except OSError, struct.error, IndexError, Unavailable:
            continue
    raise Unavailable
