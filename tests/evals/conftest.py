import pytest

from policy.store import reset_default_store


@pytest.fixture(autouse=True)
def _fresh_rule_store():
    # 규칙 저장소가 현행 포인터를 캐시하므로, 포인터를 바꾸는 테스트가 서로 새지 않게 한다.
    reset_default_store()
    yield
    reset_default_store()
