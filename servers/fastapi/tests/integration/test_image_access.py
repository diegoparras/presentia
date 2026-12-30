"""Quién puede abrir un archivo de /app_data/images/.

Con sesión, cualquiera; sin sesión, solo lo que muestra una presentación
publicada y mientras lo esté.
"""

import asyncio
import re
import uuid
from pathlib import Path
from urllib.parse import quote

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from api.v1.auth.router import API_V1_AUTH_ROUTER
from models.sql.presentation import PresentationModel
from models.sql.slide import SlideModel
from services.database import get_async_session
from utils.public_images import image_path_from_request_uri
from utils.simple_auth import create_session_token, setup_initial_credentials

NGINX_CONF = Path(__file__).resolve().parents[4] / "nginx.conf"


def _image(extension: str = "png", prefix: str = "") -> str:
    return f"{prefix}{uuid.uuid4()}.{extension}"


@pytest.fixture
def site(monkeypatch, tmp_path):
    monkeypatch.setenv("USER_CONFIG_PATH", str(tmp_path / "userConfig.json"))
    monkeypatch.delenv("DISABLE_AUTH", raising=False)
    monkeypatch.delenv("AUTH_MODE", raising=False)
    setup_initial_credentials("admin", "secret123")

    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'test.db'}")
    sessions = async_sessionmaker(engine, expire_on_commit=False)

    async def _create_tables():
        async with engine.begin() as conn:
            for model in (PresentationModel, SlideModel):
                await conn.run_sync(model.__table__.create)

    asyncio.run(_create_tables())

    async def _session():
        async with sessions() as session:
            yield session

    app = FastAPI()
    app.include_router(API_V1_AUTH_ROUTER)
    app.dependency_overrides[get_async_session] = _session

    class Site:
        client = TestClient(app)

        def deck(self, *, is_public: bool, theme=None, **slide) -> uuid.UUID:
            presentation_id = uuid.uuid4()

            async def _save():
                async with sessions() as session:
                    session.add(
                        PresentationModel(
                            id=presentation_id,
                            content="x",
                            n_slides=1,
                            language="Spanish",
                            is_public=is_public,
                            theme=theme,
                        )
                    )
                    await session.flush()
                    session.add(
                        SlideModel(
                            presentation=presentation_id,
                            layout_group="general",
                            layout="general:intro",
                            index=0,
                            content=slide.get("content", {}),
                            html_content=slide.get("html_content"),
                            properties=slide.get("properties"),
                        )
                    )
                    await session.commit()

            asyncio.run(_save())
            return presentation_id

        def set_public(self, presentation_id: uuid.UUID, is_public: bool) -> None:
            async def _update():
                async with sessions() as session:
                    deck = await session.get(PresentationModel, presentation_id)
                    deck.is_public = is_public
                    await session.commit()

            asyncio.run(_update())

        def status(self, uri: str, **headers) -> int:
            return self.client.get(
                "/api/v1/auth/verify-image",
                headers={"X-Original-URI": uri, **headers},
            ).status_code

    yield Site()
    asyncio.run(engine.dispose())


def test_private_image_needs_a_session(site):
    image = _image()
    site.deck(is_public=False, content={"image": {"__image_url__": f"/app_data/images/{image}"}})

    assert site.status(f"/app_data/images/{image}") == 401
    token = create_session_token("admin")
    assert site.status(f"/app_data/images/{image}", Cookie=f"presenton_session={token}") == 200
    assert site.status(f"/app_data/images/{image}", Authorization=f"Bearer {token}") == 200


def test_published_deck_opens_its_images_until_unpublished(site):
    image, other = _image(), _image()
    deck = site.deck(is_public=True, content={"image": {"__image_url__": f"/app_data/images/{image}"}})
    site.deck(is_public=False, content={"image": {"__image_url__": f"/app_data/images/{other}"}})

    assert site.status(f"/app_data/images/{image}") == 200
    assert site.status(f"/app_data/images/{other}") == 401

    site.set_public(deck, False)
    assert site.status(f"/app_data/images/{image}") == 401


def test_every_place_a_published_deck_shows_images_from(site):
    images = [_image() for _ in range(7)]
    upload = _image("jpg", prefix="Foto año 100----")
    folder = f"{uuid.uuid4()}/slide_1.png"
    site.deck(
        is_public=True,
        content={
            "items": [{"image": {"__image_url__": f"http://127.0.0.1:8000/app_data/images/{images[0]}"}}],
            "__background__": {"url": f"/app_data/images/{images[1]}"},
            "disk": f"/data/presentia/images/{images[2]}",
            "upload": f"/app_data/images/{upload}",
            "folder": f"/app_data/images/{folder}",
        },
        html_content=f'<div style="background:url(&quot;/app_data/images/{images[3]}&quot;)"></div>',
        properties={"extra": [f"/app_data/images/{images[4]}?v=2"]},
        theme={"logo_url": f"/app_data/images/{images[5]}"},
    )

    for name in [*images[:6], quote(upload), folder]:
        assert site.status(f"/app_data/images/{name}") == 200, name
    assert site.status(f"/app_data/images/{images[0]}?cache=1") == 200
    assert site.status(f"/app_data/images/{images[6]}") == 401


def test_similar_names_do_not_open_other_images(site):
    site.deck(is_public=True, content={"image": "/app_data/images/logo_final.png"})

    assert site.status("/app_data/images/logo_final.png") == 200
    for name in ("logo.png", "final.png", "logoXfinal.png", "logo_final.pn", "%25", "_"):
        assert site.status(f"/app_data/images/{name}") == 401, name


def test_ambiguous_paths_are_rejected_even_from_a_published_deck(site):
    image = _image()
    site.deck(is_public=True, content={"image": f"/app_data/images/{image}"})

    for uri in (
        f"/app_data/images/{image}/../privada.png",
        f"/app_data/images/{image}/%2e%2e/privada.png",
        f"/app_data/images/{image}%2F..%2Fprivada.png",
        f"/app_data/images/../exports/{image}",
        f"/app_data/images//{image}",
        f"/app_data/images/privada.png#/{image}",
        f"/app_data/exports/{image}",
        f"http://otro/app_data/images/{image}",
        f"/app_data/images/{image}%00",
        "/app_data/images/%ff.png",
        "/app_data/images/",
        "",
    ):
        assert site.status(uri) == 401, uri


def test_image_path_from_request_uri():
    assert image_path_from_request_uri("/app_data/images/a%20%C3%B1.png?x=/../y") == "a ñ.png"
    assert image_path_from_request_uri("/app_data/images/d/s.png") == "d/s.png"
    assert image_path_from_request_uri(None) is None


def test_nginx_checks_access_on_every_app_data_folder():
    conf = NGINX_CONF.read_text(encoding="utf-8")
    checks = {
        folder: re.search(r"auth_request\s+(\S+);", body)
        for folder, body in re.findall(r"location /app_data/([\w-]+)/ \{(.*?)\n    \}", conf, re.S)
    }

    assert set(checks) == {"images", "exports", "uploads", "fonts", "pptx-to-html"}
    assert all(checks.values()), "hay una carpeta de /app_data/ sin control de acceso"
    assert checks["images"].group(1) == "/_image_check"
