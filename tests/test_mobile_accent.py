import pytest

from core.config import AppConfig, GeneralConfig


def test_accent_round_trip_preserves_exact_requested_rgb():
    config = AppConfig(general={"theme": "dark", "accent_color": "#0abc9e"})
    assert config.general.accent_color == "#0ABC9E"
    general = GeneralConfig(**config.general.model_dump())
    assert general.theme == "dark"
    assert general.accent_color == "#0ABC9E"


@pytest.mark.parametrize("value", ["", None, [], {}, 0, "#00", "#00000x", "#12345678", " javascript:5"])
def test_missing_or_invalid_theme_color_does_not_break_existing_settings(value):
    assert GeneralConfig().accent_color == ""
    assert GeneralConfig(accent_color=value).accent_color == ""


def test_classic_view_uses_readable_safe_color_tokens():
    from unittest.mock import patch
    with patch("core.logger.setup_logging"):
        from web.app import _web_accent

    for invalid in ("", None, {}, "#123", "#FFFFFF; color:red", "</style>"):
        assert _web_accent(invalid) is None
    purple = _web_accent("#a78bfa")
    assert purple["dim"][0] == "#A78BFA"
    assert purple["dim"][1] == "#000000"
    assert purple["light"][0] != "#A78BFA"
    assert purple["light"][1] == "#FFFFFF"
    assert _web_accent("#000000")["dim"][0] != "#000000"
    assert _web_accent("#FFFFFF")["light"][0] != "#FFFFFF"


def test_classic_template_recolors_icons_and_navigation_without_changing_default():
    from pathlib import Path
    from jinja2 import Template

    path = Path(__file__).parents[1] / "app/src/main/python/web/templates/base.html"
    source = path.read_text(encoding="utf8")
    template = Template(source[source.index("{% if web_accent %}"):].split("{% endif %}", 1)[0] + "{% endif %}")
    assert template.render(web_accent=None).strip() == ""
    rendered = template.render(web_accent={"light": ("#613092", "#FFFFFF"), "dim": ("#A78BFA", "#000000")})
    assert "--color-primary: #A78BFA" in rendered
    assert "--color-primary: #613092" in rendered
    assert "--color-favorite: var(--color-primary)" in rendered
    assert "--color-error:" not in rendered
