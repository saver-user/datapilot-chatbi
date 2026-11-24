from __future__ import annotations

import pytest

from app.config import settings
from app.retrieval import value_linking


@pytest.fixture(autouse=True)
def _disable_value_linking_db(monkeypatch: pytest.MonkeyPatch):
    """测试默认不连真实数据库加载维度取值；需要值链接的测试自己 mock 取值。"""
    monkeypatch.setattr(settings, "value_linking_enabled", False)
    value_linking.reset_cache()
    yield
    value_linking.reset_cache()
