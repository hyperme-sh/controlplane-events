"""Preserved runtime wire-contract cases from the source extraction cut."""
import uuid
import pytest
from jsonschema import Draft202012Validator, ValidationError
from controlplane_events.contracts import event_contracts,event_schema,validate_event_envelope,validate_event_payload
from controlplane_events.envelope import ControlPlaneEventEnvelope

@pytest.mark.parametrize('event', sorted(event_contracts()['events']))
def test_all_registered_wire_schemas_are_valid(event):
    schema = event_schema(event)
    Draft202012Validator.check_schema(schema)
    assert schema['x-event-type'] == event
    assert schema['x-topic'] == 'controlplane.events.v1'
    assert schema['x-owner']

def test_payment_consumer_contract_rejects_bad_fields_and_tenant_mismatch():
    tid = uuid.uuid4()
    payload = {'tenant_id':str(tid), 'billing_record_id':str(uuid.uuid4())}
    validate_event_payload('payment.succeeded.v3', payload)
    for bad in ({**payload, 'amount_cents':-1}, {**payload, 'tenant_id':'not-a-uuid'},
                {**payload, 'prompt':'unpublished'}, {'tenant_id':str(tid)}):
        with pytest.raises(ValidationError):
            validate_event_payload('payment.succeeded.v3', bad)
    envelope = ControlPlaneEventEnvelope(event_type='payment.succeeded.v3', service='payment-service', tenant_id=tid, payload=payload)
    validate_event_envelope(envelope)
    with pytest.raises(ValueError, match='shared|controlplane.events.v1'):
        validate_event_envelope(envelope, topic='another-topic')
    with pytest.raises(ValueError, match='tenant'):
        validate_event_envelope(envelope.model_copy(update={'tenant_id':uuid.uuid4()}))
    with pytest.raises(KeyError):
        event_schema('payment.succeeded.v99')

def test_envelope_payload_tenant_id_prefers_top_level_and_ignores_string_subject():
    from controlplane_events.contracts import envelope_payload_tenant_id

    top = str(uuid.uuid4())
    nested = str(uuid.uuid4())
    assert envelope_payload_tenant_id({"tenant_id": top, "subject": {"tenant_id": nested}}) == top
    assert envelope_payload_tenant_id({"subject": {"tenant_id": nested}}) == nested
    assert envelope_payload_tenant_id({"subject": "auth-subject"}) is None


def test_registry_reads_are_not_mutable_shared_state():
    registry = event_contracts()
    registry['events'].clear()
    assert event_contracts()['events']

def test_decimal_wire_cost_accepts_quantized_zero_and_exponents():
    from decimal import Decimal
    from controlplane_events.payloads.tokens_used import TokensUsedEvent
    for cost in (Decimal('0E-8'), Decimal('0.000000004').quantize(Decimal('0.00000001')), Decimal('1E+2')):
        payload = TokensUsedEvent(user_id=uuid.uuid4(), tenant_id=uuid.uuid4(), model='test',
                                  input_tokens=0, output_tokens=0, cost_usd=cost).to_envelope_payload()
        validate_event_payload('tokens.used.v1', payload)
    with pytest.raises(ValidationError):
        validate_event_payload('tokens.used.v1', {**payload, 'cost_usd':'-1E-8'})

def test_payment_v2_is_reserved_and_excludes_fine_location():
    payload = {'tenant_id':str(uuid.uuid4()), 'billing_record_id':str(uuid.uuid4()),
               'billing_country':'US', 'billing_subdivision':'US-TN'}
    validate_event_payload('payment.succeeded.v4', payload)
    assert event_contracts()['events']['payment.succeeded.v4']['status'] == 'reserved'
    validate_event_payload('payment.succeeded.v4', {**payload, 'billing_country':'CA', 'billing_subdivision':None})
    with pytest.raises(ValidationError):
        validate_event_payload('payment.succeeded.v4', {**payload, 'billing_subdivision':None})
    with pytest.raises(ValidationError):
        validate_event_payload('payment.succeeded.v4', {**payload, 'postal_code':'12345'})

@pytest.mark.parametrize('event', [
    'payment.succeeded.v1', 'payment.succeeded.v2',
    'billing.record.created.v1', 'hypermesh.payout.due.v1',
])
def test_retired_private_contracts_cannot_enter_public_event_bus(event):
    with pytest.raises(KeyError):
        validate_event_payload(event, {})


def test_scoped_token_issuance_accepts_only_declared_scope_fields():
    common = dict(subject="host-owner", client_id="controlplane-frontend")
    scope = dict(network_id="hypermesh", scope_generation="test-reset-v1",
                 scope_manifest_sha256="a" * 64)
    validate_event_payload("auth.token.issued.v1", common)
    network = dict(common, **scope, grant_type="network_scope")
    validate_event_payload("auth.token.issued.v1", network)
    organization = dict(network, grant_type="organization_scope", organization_id=str(uuid.uuid4()))
    validate_event_payload("auth.token.issued.v1", organization)
    for extra in ({"scope_manifest_sha256": "invalid"}, {"access_token": "secret"}, {"organization_id": "invalid"}):
        with pytest.raises(ValidationError):
            validate_event_payload("auth.token.issued.v1", dict(organization, **extra))


def test_sustained_envelope_is_separate_from_the_legacy_protocol():
    artifact = "sha256:" + "a" * 64
    legacy = {
        "id": str(uuid.uuid4()), "tenant_id": str(uuid.uuid4()),
        "class_id": "nx-volume", "catalog_id": "core", "file_hash": artifact,
        "quant": None, "runtime": "nvidia", "context": 16384, "fit": True,
        "decode_tok_s": 16.0, "thermal_c": None,
    }
    measurement = {
        "image_digest": "ghcr.io/example/runtime@" + artifact,
        "decode_tokens": 64, "decode_elapsed_ms": 4000,
        "context_prompt_tokens": 16368, "context_generated_tokens": 16,
        "context_elapsed_ms": 42000,
    }
    sustained = {**legacy, "measurement_protocol": "sustained-decode-v2", "measurement": measurement}

    validate_event_payload("aiuditor.envelope.recorded.v1", legacy)
    validate_event_payload("aiuditor.envelope.recorded.v2", sustained)
    validate_event_payload(
        "aiuditor.envelope.recorded.v2",
        {**sustained, "measurement": {**measurement, "image_digest": "ghcr.io/example/runtime:test"}},
    )
    with pytest.raises(ValidationError):
        validate_event_payload("aiuditor.envelope.recorded.v1", sustained)
    with pytest.raises(ValidationError):
        validate_event_payload("aiuditor.envelope.recorded.v2", legacy)
    for invalid in ({"decode_tokens": 3}, {"decode_elapsed_ms": 0}, {"image_digest": "latest"}):
        with pytest.raises(ValidationError):
            validate_event_payload(
                "aiuditor.envelope.recorded.v2", {**sustained, "measurement": {**measurement, **invalid}},
            )
    for invalid in (
        {"decode_tok_s": 1e300}, {"decode_tok_s": 20}, {"context": 131072},
        {"measurement": {**measurement, "context_prompt_tokens": 131071, "context_generated_tokens": 131071}},
    ):
        with pytest.raises(ValidationError):
            validate_event_payload("aiuditor.envelope.recorded.v2", {**sustained, **invalid})


def test_sustained_series_validates_summary_excluding_warmup():
    artifact = "sha256:" + "a" * 64
    measurement = {
        "image_digest": "ghcr.io/example/runtime@" + artifact,
        "context_prompt_tokens": 496, "context_generated_tokens": 16,
        "context_elapsed_ms": 1000,
        "warmup": {"decode_tokens": 64, "decode_elapsed_ms": 1000},
        "samples": [
            {"decode_tokens": 64, "decode_elapsed_ms": duration}
            for duration in (8000, 2000, 4000)
        ],
    }
    summary = {"sample_count": 3, "median_tok_s": 16.0, "spread_tok_s": 24.0, "units": "tokens_per_second"}
    event = {
        "id": str(uuid.uuid4()), "tenant_id": str(uuid.uuid4()),
        "class_id": "nx-volume", "catalog_id": "core", "file_hash": artifact,
        "quant": None, "runtime": "nvidia", "context": 512, "fit": True,
        "decode_tok_s": 16.0, "thermal_c": None,
        "measurement_protocol": "sustained-decode-v3", "measurement": measurement,
        "measurement_summary": summary,
    }
    validate_event_payload("aiuditor.envelope.recorded.v3", event)
    validate_event_payload(
        "aiuditor.envelope.recorded.v3",
        {**event, "measurement": {**measurement, "image_digest": "ghcr.io/example/runtime:test"}},
    )
    with pytest.raises(ValidationError):
        validate_event_payload("aiuditor.envelope.recorded.v2", event)
    for change in (
        {"decode_tok_s": 32},
        {"measurement_summary": {**summary, "spread_tok_s": 56}},
        {"measurement": {**measurement, "samples": measurement["samples"][:2]}},
        {"measurement": {**measurement, "warmup": {"decode_tokens": 64.0, "decode_elapsed_ms": 1000}}},
        {"measurement": {**measurement, "context_prompt_tokens": 495}},
    ):
        with pytest.raises(ValidationError):
            validate_event_payload("aiuditor.envelope.recorded.v3", {**event, **change})
