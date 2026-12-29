"""The retired standalone tag tool must not accept requests from stale clients."""
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from web.routers import scanner


@pytest.mark.parametrize("action", ["update", "preview"])
def test_standalone_tag_routes_are_removed(action):
    app = FastAPI()
    app.include_router(scanner.router)
    paths = {route.path for route in app.routes}
    assert "/api/gallery/backfill-elements" in paths
    assert "/api/gallery/backfill-elements/sources" in paths
    path = f"/api/gallery/tag-source-{action}"
    assert path not in paths
    assert TestClient(app).get(path, params={"source": "jable"}).status_code == 404


def test_no_standalone_tag_action_in_the_embedded_scanner():
    web = Path(scanner.__file__).resolve().parents[1]
    js = web / "static/js/pages/scanner"
    html = (web / "templates/scanner.html").read_text(encoding="utf-8")
    scripts = "".join(p.read_text(encoding="utf-8") for p in js.glob("*.js"))
    for retired in ("tag-update", "/tag-source-update", "/tag-source-preview",
                    "startTagSourceUpdate", "tagSourceUpdateButtonText"):
        assert retired not in html + scripts
    assert "/api/gallery/backfill-elements" in scripts
    assert "elementSelection" in scripts
