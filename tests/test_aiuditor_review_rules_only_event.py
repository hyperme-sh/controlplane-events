"""Wire contract for rules-only content review monitoring events."""
import uuid

import pytest
from jsonschema import ValidationError

from controlplane_events.contracts import validate_event_envelope, validate_event_payload
from controlplane_events.envelope import ControlPlaneEventEnvelope
from controlplane_events.http_consumer import producer_owns_event

EVENT = "aiuditor.review.rules_only.v1"


def sample_payload(*, outcome: str = "allow_flagged", categories: list[str] | None = None) -> dict:
    tenant = uuid.uuid4()
    return {
        "reason": "deterministic_only",
        "review_class": "aiuditor.review",
        "request_id": str(uuid.uuid4()),
        "policy_version": "policy-1",
        "heuristic_version": "heuristics-1",
        "model_config_version": "models-1",
        "outcome": outcome,
        "triggered_categories": categories if categories is not None else ["destructive_action"],
        "occurred_at": "2026-12-31T00:00:00+00:00",
        "subject": {
            "tenant_id": str(tenant),
            "organization_id": None,
            "lease_id": None,
            "task_id": None,
            "user_id": None,
            "local_only": False,
        },
    }


def test_owner_and_valid_payload():
    payload = sample_payload()
    validate_event_payload(EVENT, payload)
    assert producer_owns_event("aiuditor", EVENT)
    assert not producer_owns_event("ai-service", EVENT)
    tenant = uuid.UUID(payload["subject"]["tenant_id"])
    envelope = ControlPlaneEventEnvelope(
        service="aiuditor",
        event_type=EVENT,
        tenant_id=tenant,
        payload=payload,
    )
    validate_event_envelope(envelope)
    validate_event_payload(EVENT, {**payload, "triggered_categories": []})


def test_envelope_rejects_subject_tenant_mismatch():
    payload = sample_payload()
    subject_tenant = uuid.UUID(payload["subject"]["tenant_id"])
    envelope = ControlPlaneEventEnvelope(
        service="aiuditor",
        event_type=EVENT,
        tenant_id=uuid.uuid4(),
        payload=payload,
    )
    with pytest.raises(ValueError, match="tenant"):
        validate_event_envelope(envelope)
    envelope = ControlPlaneEventEnvelope(
        service="aiuditor",
        event_type=EVENT,
        tenant_id=subject_tenant,
        payload=payload,
    )
    validate_event_envelope(envelope)


@pytest.mark.parametrize("outcome", ["deny", "allow_flagged"])
def test_outcome_values(outcome: str):
    validate_event_payload(EVENT, sample_payload(outcome=outcome))


@pytest.mark.parametrize(
    "change",
    [
        {"reason": ""},
        {"review_class": "aiuditor.other"},
        {"outcome": "allow"},
        {"request_id": "not-a-uuid"},
        {"triggered_categories": [""]},
        {"triggered_categories": ["x" * 129]},
        {"occurred_at": ""},
        {"subject": {"tenant_id": "bad"}},
        {"prompt_text": "secret"},
    ],
)
def test_rejects_invalid_fields(change: dict):
    with pytest.raises(ValidationError):
        validate_event_payload(EVENT, sample_payload() | change)


def test_requires_triggered_categories():
    payload = sample_payload()
    del payload["triggered_categories"]
    with pytest.raises(ValidationError):
        validate_event_payload(EVENT, payload)