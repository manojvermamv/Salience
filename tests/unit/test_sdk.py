import pytest

from salience.sdk.client import SalienceClient


class Response:
    def raise_for_status(self) -> None:
        pass

    def json(self) -> dict[str, str]:
        return {"agent_id": "research_agent", "status": "succeeded"}


@pytest.mark.parametrize(("area", "method"), [
    ("intelligence", "start"),
    ("intelligence", "schedule"),
    ("intelligence", "start_brief"),
])
def test_sdk_has_no_method_that_starts_stage_work_outside_the_base(area, method) -> None:
    client = SalienceClient("https://api.example", "token")
    assert not hasattr(getattr(client, area), method)
