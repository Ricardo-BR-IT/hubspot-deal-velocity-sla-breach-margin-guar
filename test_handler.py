import pytest
from decimal import Decimal
from handler import (
    execute_action,
    handle_webhook,
    validate_cnpj,
    generate_pix_brcode,
    calculate_deal_velocity_risk,
    audit_margin_degradation,
    trigger_sla_breach_escalation,
    DEFAULT_PAYLOAD,
)


def test_calculate_deal_velocity_risk_default_payload():
    """Test primary action calculate_deal_velocity_risk using exact default payload."""
    payload = {
        "deal_id": "HS_DEAL_99838211",
        "pipeline_stage": "Contract Negotiation",
        "days_in_stage": 28,
        "target_sla_days": 14,
        "discount_percentage": 22.5,
        "gross_contract_value": 145000.0,
        "projected_net_margin": 31.4,
        "velocity_risk_score": 92,
        "sla_breach_imminent": True,
    }
    tenant_ctx = {"access_token": "mock_token_123"}
    
    result = execute_action("calculate_deal_velocity_risk", payload, tenant_ctx)
    
    assert result["action_executed"] == "calculate_deal_velocity_risk"
    assert result["deal_id"] == "HS_DEAL_99838211"
    assert result["days_in_stage"] == 28
    assert result["target_sla_days"] == 14
    assert result["velocity_risk_score"] == 100  # capped at 100
    assert result["stagnation_penalty_points"] == (28 - 14) * 3
    assert result["sla_breach_imminent"] is True
    assert result["risk_category"] == "CRITICAL"
    assert result["hubspot_sync_status"] == "ready_for_sync"
    assert "computed_at" in result


def test_secondary_actions_and_edge_cases():
    """Test audit_margin_degradation and trigger_sla_breach_escalation with edge cases."""
    # Test margin degradation with high discount and low margin
    margin_payload = {
        "deal_id": "HS_DEAL_B2B_001",
        "gross_contract_value": 50000.0,
        "discount_percentage": 30.0,
        "projected_net_margin": 28.0,
    }
    margin_res = audit_margin_degradation(margin_payload)
    assert margin_res["action_executed"] == "audit_margin_degradation"
    assert margin_res["margin_threshold_breached"] is True
    assert margin_res["approval_required"] is True
    assert margin_res["adjusted_net_margin"] < 25.00

    # Test escalation trigger with high risk score resulting in whatsapp channel
    escalation_payload = {
        "deal_id": "HS_DEAL_B2B_002",
        "days_in_stage": 40,
        "target_sla_days": 10,
        "gross_contract_value": 200000.0,
        "discount_percentage": 10.0,
    }
    escalation_res = trigger_sla_breach_escalation(escalation_payload)
    assert escalation_res["action_executed"] == "trigger_sla_breach_escalation"
    assert escalation_res["escalation_dispatched"] is True
    assert escalation_res["channel"] == "whatsapp-revops-alerts"
    assert escalation_res["severity"] == "CRITICAL"
    assert escalation_res["instant_payment_brcode"].startswith("000201")


def test_handle_webhook_integration():
    """Test handle_webhook with typical HubSpot and payment event payloads."""
    webhook_payload = {
        "deal_id": "HS_DEAL_WH_778",
        "pipeline_stage": "Closed Won",
        "days_in_stage": 5,
        "target_sla_days": 15,
        "discount_percentage": 5.0,
        "gross_contract_value": 80000.0,
    }
    tenant_ctx = {"tenant_id": "tenant_enterprise_xyz", "access_token": "token_abc"}
    
    # Test DEAL.STAGED_CHANGE event mapping
    response = handle_webhook("DEAL.STAGED_CHANGE", webhook_payload, tenant_ctx)
    assert response["handled"] is True
    assert response["event_type"] == "DEAL.STAGED_CHANGE"
    assert response["classified_action"] == "calculate_deal_velocity_risk"
    assert response["tenant_id"] == "tenant_enterprise_xyz"
    assert response["execution_result"]["action_executed"] == "calculate_deal_velocity_risk"
    assert "processed_at" in response

    # Test INVOICE.PAYMENT_FAILED event mapping
    response_fail = handle_webhook("INVOICE.PAYMENT_FAILED", webhook_payload, tenant_ctx)
    assert response_fail["classified_action"] == "trigger_sla_breach_escalation"
    assert response_fail["execution_result"]["action_executed"] == "trigger_sla_breach_escalation"


def test_boundary_zero_and_invalid_resilience():
    """Test robustness against zero/negative targets, invalid types, and helper utilities."""
    # Zero target SLA should avoid ZeroDivisionError by using 1 internally
    zero_sla_payload = {
        "deal_id": "HS_DEAL_ZERO_SLA",
        "days_in_stage": 10,
        "target_sla_days": 0,
    }
    risk_res = calculate_deal_velocity_risk(zero_sla_payload)
    assert risk_res["velocity_risk_score"] > 0

    # Execute action with unknown action string (fallback handling)
    fallback_res = execute_action("unknown_custom_action", {"deal_id": "HS_DEAL_FALLBACK"}, {})
    assert fallback_res["fallback_triggered"] is True
    assert fallback_res["requested_action"] == "unknown_custom_action"
    assert fallback_res["hubspot_sync_status"] == "offline_mode_or_no_token"

    # Invalid payload or tenant_ctx types should raise ValueError
    with pytest.raises(ValueError):
        execute_action("calculate_deal_velocity_risk", "not_a_dict", {})

    with pytest.raises(ValueError):
        execute_action("calculate_deal_velocity_risk", {}, "not_a_dict")

    # Validate CNPJ helper logic (valid known test CNPJ / invalid variants)
    # E.g. 00.000.000/0001-91 is invalid, let's test invalid patterns and string formats
    assert validate_cnpj("11111111111111") is False
    assert validate_cnpj("abc") is False

    # PIX brcode generation utility basic structural validation
    brcode = generate_pix_brcode(
        key="test@pix.com",
        amount=Decimal("150.00"),
        merchant_name="Test Merchant",
        city="Sao Paulo",
        txid="TX12345"
    )
    assert isinstance(brcode, str)
    assert len(brcode) > 20