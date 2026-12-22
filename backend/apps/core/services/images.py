"""Images reçues d'un utilisateur : toujours redessinées, jamais gardées telles quelles."""

import io

from PIL import Image, ImageChops, ImageOps, UnidentifiedImageError

from ..errors_identity import Refused

MAX_BYTES = 2 * 1024 * 1024
MAX_PIXELS = 25_000_000  # Une petite image très compressée pourrait sinon remplir la mémoire.


def _trim(image):
    """Sans ses marges transparentes ou blanches, qui feraient paraître l'image petite."""
    if image.mode == "RGBA":
        box = image.getchannel("A").getbbox()
    else:
        gap = ImageChops.difference(image, Image.new("RGB", image.size, "white")).convert("L")
        box = gap.point(lambda value: 255 if value > 12 else 0).getbbox()
    return image.crop(box) if box else image


def clean(content: bytes, *, size, kind="PNG", trim=False, label="L'image", code="IMAGE") -> bytes:
    """Image redessinée : ni métadonnées, ni contenu caché du fichier d'origine."""
    if len(content) > MAX_BYTES:
        raise Refused(f"{label} ne dépasse pas 2 Mo.", code=f"{code}_TROP_LOURD")
    try:
        with Image.open(io.BytesIO(content), formats=["PNG", "JPEG"]) as image:
            if image.width * image.height > MAX_PIXELS:
                raise Refused("Cette image est trop grande.", code=f"{code}_TROP_LOURD")
            image = ImageOps.exif_transpose(image)
            clear = "A" in image.getbands() or "transparency" in image.info
            image = image.convert("RGBA" if clear else "RGB")
            if trim:
                image = _trim(image)
            image.thumbnail(size)
            if kind == "JPEG" and image.mode == "RGBA":  # Le JPEG ne connaît pas la transparence.
                background = Image.new("RGB", image.size, "white")
                background.paste(image, mask=image.getchannel("A"))
                image = background
            image.info.clear()
            output = io.BytesIO()
            image.save(output, kind, optimize=True)
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError) as error:
        raise Refused("Choisissez une image PNG ou JPEG.", code=f"{code}_INVALIDE") from error
    return output.getvalue()
