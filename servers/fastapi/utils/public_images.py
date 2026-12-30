"""Qué imágenes puede ver un visitante sin sesión: las de una presentación publicada.

nginx pregunta esto (``auth_request`` → ``/api/v1/auth/verify-image``) antes de
entregar cada archivo de ``/app_data/images/``. La respuesta sale siempre de la
base, sin caché: al dejar de compartir una presentación, sus imágenes se cierran
en el acto.
"""

import re
from typing import Any, Optional
from urllib.parse import unquote

from sqlalchemy import String, cast, or_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from models.sql.presentation import PresentationModel
from models.sql.slide import SlideModel

IMAGES_URL_PREFIX = "/app_data/images/"


def image_path_from_request_uri(request_uri: Optional[str]) -> Optional[str]:
    """
    Ruta del archivo dentro de ``images/`` a partir de la URI cruda del pedido.

    nginx normaliza la ruta (``..``, ``//``, ``%2e``) antes de abrir el archivo y
    acá llega sin normalizar. Si las dos lecturas pudieran diferir, se podría
    mostrar una imagen pública y pedir otra; por eso lo ambiguo no se interpreta,
    se rechaza.
    """
    path = (request_uri or "").split("?", 1)[0]
    if not path.startswith(IMAGES_URL_PREFIX) or "#" in path:
        return None
    try:
        relative = unquote(path[len(IMAGES_URL_PREFIX):], errors="strict")
    except UnicodeDecodeError:
        return None
    if "\\" in relative or not relative.isprintable():
        return None
    if any(segment in ("", ".", "..") for segment in relative.split("/")):
        return None
    return relative


def _mentions_image(value: Any, pattern: re.Pattern[str]) -> bool:
    if isinstance(value, str):
        return bool(pattern.search(value) or pattern.search(unquote(value)))
    if isinstance(value, dict):
        return any(_mentions_image(item, pattern) for item in value.values())
    if isinstance(value, (list, tuple)):
        return any(_mentions_image(item, pattern) for item in value)
    return False


async def is_image_in_public_presentation(
    relative_path: str, sql_session: AsyncSession
) -> bool:
    """¿Alguna presentación publicada muestra esta imagen (slides o logo del tema)?"""
    # La base descarta casi todo con el tramo más largo de letras, números y
    # guiones (en la práctica, el uuid del nombre): se escribe igual en JSON, en
    # HTML y en una URL. La comparación exacta se hace después, ya decodificada.
    needle = max(re.findall(r"[A-Za-z0-9-]+", relative_path), key=len, default="")
    # Las slides guardan la imagen como ruta (/app_data/images/x.png), como URL
    # completa o como ruta de disco; las tres terminan en images/<ruta>.
    pattern = re.compile(rf"/images/{re.escape(relative_path)}(?![\w.-])")

    slides = await sql_session.execute(
        select(SlideModel.content, SlideModel.html_content, SlideModel.properties)
        .join(PresentationModel, PresentationModel.id == SlideModel.presentation)
        .where(
            PresentationModel.is_public.is_(True),
            or_(
                cast(SlideModel.content, String).contains(needle, autoescape=True),
                SlideModel.html_content.contains(needle, autoescape=True),
                cast(SlideModel.properties, String).contains(needle, autoescape=True),
            ),
        )
    )
    if any(_mentions_image(tuple(row), pattern) for row in slides):
        return True

    themes = await sql_session.scalars(
        select(PresentationModel.theme).where(
            PresentationModel.is_public.is_(True),
            cast(PresentationModel.theme, String).contains(needle, autoescape=True),
        )
    )
    return any(_mentions_image(theme, pattern) for theme in themes)
