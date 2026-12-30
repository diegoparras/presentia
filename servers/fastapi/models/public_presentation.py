from typing import Any, List, Optional
import uuid

from pydantic import BaseModel

from models.sql.presentation import PresentationModel
from models.sql.slide import SlideModel

# El editor guarda las notas del orador en `slide.speaker_note` y también adentro
# del contenido de la slide, con esta clave.
_PRIVATE_CONTENT_KEYS = {"__speaker_note__"}


def _without_private_keys(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            key: _without_private_keys(item)
            for key, item in value.items()
            if key not in _PRIVATE_CONTENT_KEYS
        }
    if isinstance(value, list):
        return [_without_private_keys(item) for item in value]
    return value


class PublicSlide(BaseModel):
    id: uuid.UUID
    index: int
    layout_group: str
    layout: str
    content: dict


class PublicPresentation(BaseModel):
    """
    Lo que recibe quien abre un link público (/p/<token>), sin sesión.

    Es una lista de lo permitido, a propósito: un campo nuevo de la presentación
    no se publica hasta que alguien lo agregue acá. Quedan afuera el texto con el
    que se generó, las notas del orador y los datos del link.
    """

    id: uuid.UUID
    title: Optional[str] = None
    language: str
    n_slides: int
    slides: List[PublicSlide]
    theme: Optional[dict] = None
    page_numbers: Optional[dict] = None
    public_mode: Optional[str] = None
    fonts: Optional[Any] = None

    @classmethod
    def build(
        cls, presentation: PresentationModel, slides: List[SlideModel], fonts: Any
    ) -> "PublicPresentation":
        return cls(
            id=presentation.id,
            title=presentation.title,
            language=presentation.language,
            n_slides=presentation.n_slides,
            slides=[
                PublicSlide(
                    id=slide.id,
                    index=slide.index,
                    layout_group=slide.layout_group,
                    layout=slide.layout,
                    content=_without_private_keys(slide.content or {}),
                )
                for slide in slides
            ],
            theme=presentation.theme,
            page_numbers=presentation.page_numbers,
            public_mode=presentation.public_mode,
            fonts=fonts,
        )
