from __future__ import annotations

import os
import sys
from pathlib import Path
from unittest.mock import patch

import pytest


PYTHON_ROOT = Path(__file__).resolve().parents[1] / "app" / "src" / "main" / "python"
sys.path.insert(0, str(PYTHON_ROOT))

from pydantic_v1_compat import install as install_pydantic_v1_compat

install_pydantic_v1_compat()


@pytest.fixture
def boot_environment():
    """Restore HOME and the mobile data-root settings changed by start_server."""
    with patch.dict(os.environ):
        yield
