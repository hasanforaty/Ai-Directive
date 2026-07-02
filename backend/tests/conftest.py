import pytest

from app import registry


@pytest.fixture(autouse=True)
def _fresh_model_catalog_cache():
    """registry caches cloud/remote catalog fetches with a TTL; tests monkeypatch
    those providers, so every test starts and ends with an empty cache to keep
    results order-independent."""
    registry.invalidate_model_cache()
    yield
    registry.invalidate_model_cache()
