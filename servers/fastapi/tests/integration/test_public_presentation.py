"""Qué se lleva quien abre un link público: la presentación, no sus notas ni su origen."""

import asyncio
import uuid

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from api.v1.ppt.endpoints.presentation import PRESENTATION_ROUTER
from models.sql.presentation import PresentationModel
from models.sql.slide import SlideModel
from services.database import get_async_session

NOTE = "NOTA PRIVADA DEL ORADOR"
SOURCE = "TEXTO ORIGINAL PEGADO"
TOKEN = "token-imposible-de-adivinar"
PRESENTATION_ID = uuid.uuid4()
CONTENT = {
    "title": "Título con ñ",
    "image": {"__image_url__": "/app_data/images/a.png", "__image_prompt__": "un faro"},
    "__style_overrides__": {"title": {"color": "#111111"}},
    "__background__": {"url": "/app_data/images/b.png"},
}


@pytest.fixture
def client(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'test.db'}")
    sessions = async_sessionmaker(engine, expire_on_commit=False)

    async def _setup():
        async with engine.begin() as conn:
            for model in (PresentationModel, SlideModel):
                await conn.run_sync(model.__table__.create)
        async with sessions() as session:
            session.add(
                PresentationModel(
                    id=PRESENTATION_ID,
                    content=SOURCE,
                    instructions=SOURCE,
                    outlines={"slides": [{"content": SOURCE}]},
                    file_paths=[f"/app_data/uploads/{SOURCE}.pdf"],
                    n_slides=2,
                    language="Spanish",
                    title="Mi charla",
                    theme={"logo_url": "/app_data/images/logo.png", "company_name": "ACME"},
                    page_numbers={"enabled": True},
                    is_public=True,
                    share_token=TOKEN,
                    custom_slug="mi-charla",
                )
            )
            await session.flush()
            for index in (1, 0):
                session.add(
                    SlideModel(
                        presentation=PRESENTATION_ID,
                        layout_group="general",
                        layout="general:intro",
                        index=index,
                        speaker_note=NOTE,
                        content={
                            **CONTENT,
                            "__speaker_note__": NOTE,
                            "blocks": [{"text": "visible", "__speaker_note__": NOTE}],
                        },
                    )
                )
            await session.commit()

    asyncio.run(_setup())

    async def _session():
        async with sessions() as session:
            yield session

    app = FastAPI()
    app.include_router(PRESENTATION_ROUTER)
    app.dependency_overrides[get_async_session] = _session
    yield TestClient(app)
    asyncio.run(engine.dispose())


@pytest.mark.parametrize("link", [TOKEN, "mi-charla"])
def test_public_link_leaves_out_notes_and_source_text(client, link):
    response = client.get(f"/presentation/public/{link}")

    assert response.status_code == 200
    assert NOTE not in response.text
    assert SOURCE not in response.text
    # Con el alias no se entrega el token, que sigue sirviendo si se quita el alias.
    assert TOKEN not in response.text


def test_public_link_only_has_the_allowed_fields(client):
    payload = client.get(f"/presentation/public/{TOKEN}").json()

    assert set(payload) == {
        "id", "title", "language", "n_slides", "slides",
        "theme", "page_numbers", "public_mode", "fonts",
    }
    assert set(payload["slides"][0]) == {"id", "index", "layout_group", "layout", "content"}


def test_public_link_keeps_everything_the_page_shows(client):
    payload = client.get(f"/presentation/public/{TOKEN}").json()

    assert payload["title"] == "Mi charla"
    assert payload["theme"] == {"logo_url": "/app_data/images/logo.png", "company_name": "ACME"}
    assert payload["page_numbers"] == {"enabled": True}
    assert [slide["index"] for slide in payload["slides"]] == [0, 1]
    assert payload["slides"][0]["content"] == {**CONTENT, "blocks": [{"text": "visible"}]}


def test_the_owner_still_gets_the_notes(client):
    payload = client.get(f"/presentation/{PRESENTATION_ID}").json()

    assert payload["content"] == SOURCE
    assert payload["slides"][0]["speaker_note"] == NOTE
    assert payload["slides"][0]["content"]["__speaker_note__"] == NOTE
