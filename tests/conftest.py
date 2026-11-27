import copy

import pytest

# What a scheduled aws_events.Rule sends to a Lambda target without custom input (DP-9). Fake
# account; the handlers must work with it although it carries no "date" or other parameters.
_SCHEDULED_EVENT = {
    "version": "0",
    "id": "53dc4d37-cffa-4f76-80c9-8b7d4a4d2eaa",
    "detail-type": "Scheduled Event",
    "source": "aws.events",
    "account": "000000000000",
    "time": "2026-11-28T06:00:00Z",
    "region": "eu-north-1",
    "resources": ["arn:aws:events:eu-north-1:000000000000:rule/schedule"],
    "detail": {},
}


@pytest.fixture
def scheduled_event() -> dict:
    return copy.deepcopy(_SCHEDULED_EVENT)
