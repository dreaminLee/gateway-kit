"""pytest 专用的断言辅助。"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from gateway_kit.errors import GatewayError
from tests.helpers import load


def expect_error(host: Callable[..., Path], pattern: str, **kwargs: Any) -> None:
    with pytest.raises(GatewayError, match=pattern):
        load(host(**kwargs))
