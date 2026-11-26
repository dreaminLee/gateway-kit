"""pytest 夹具：每个测试拿到独立的临时主机仓库。"""

from __future__ import annotations

import itertools
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from tests.helpers import write_host


@pytest.fixture
def host(tmp_path: Path) -> Callable[..., Path]:
    counter = itertools.count()

    def build(**kwargs: Any) -> Path:
        root = tmp_path / f"host-{next(counter)}" / "gateway"
        return write_host(root, **kwargs)

    return build
