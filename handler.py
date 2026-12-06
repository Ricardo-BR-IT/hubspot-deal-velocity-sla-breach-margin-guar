"""
handler.py
HubSpot App Marketplace • RevOps Deal Velocity & Margin Protection
Product: HubSpot Deal Velocity SLA Breach & Margin Guard
"""

import json
import hmac
import hashlib
import re
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from statistics import mean
from urllib.parse import urlencode

try:
    import httpx
except ImportError:
    httpx = None

SUPPORTED_ACTIONS = [
    "calculate_deal_velocity_risk",
    "audit_margin_degradation",
    "trigger_sla_breach_escalation"
]

DEFAULT_PAYLOAD = {
    "deal_id": "HS_DEAL_99838211",
    "pipeline_stage": "Contract Negotiation",
    "days_in_stage": 28,
    "target_sla_days": 14,
    "discount_percentage": 22.5,
    "gross_contract_value": 145000.0,
    "projected_net_margin": 31.4,
    "velocity_risk_score": 92,
    "sla_breach_imminent": True
}

def _to_decimal(val: float | str | int) -> Decimal:
    """Safely convert numeric inputs to Decimal with 2 decimal places."""
    if isinstance(val, Decimal):
        return val
    return Decimal(str(val)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

def validate_cnpj(cnpj: str) -> bool:
    """Validates a Brazilian CNPJ number using Mod-11 checksum algorithm."""
    digits = re.sub(r'\D', '', cnpj)
    if len(digits) != 14 or digits == digits[0] * 14:
        return False
    
    def calculate_digit(sub_digits: str, weights: list[int]) -> int:
        s = sum(int(d) * w for d, w in zip(sub_digits, weights))
        rem = s % 11
        return 0 if rem < 2 else 11 - rem

    w1 = [5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2]
    w2 = [6] + w1

    d1 = calculate_digit(digits[:12], w1)
    d2 = calculate_digit(digits[:12] + str(d1), w2)

    return digits[-2:] == f"{d1}{d2}"

def generate_pix_brcode(key: str, amount: Decimal, merchant_name: str, city: str, txid: str) -> str:
    """Generates a deterministic PIX static BRCode payload for quote-to-cash links."""
    def fmt_field(fid: str, val: str) -> str:
        return f"{fid}{len(val):02d}{val}"

    payload_fmt = "000201"
    merchant_acc = fmt_field("00", "br.gov.bcb.pix") + fmt_field("01", key)
    gui = fmt_field("26", merchant_acc)
    mcc = fmt_field("52", "0000")
    currency = fmt_field("53", "986")
    val_str = f"{amount:.2f}"
    amt_field = fmt_field("54", val_str)
    country = fmt_field("58", "BR")
    name_field = fmt_field("59", merchant_name[:25])
    city_field = fmt_field("60", city[:15])
    additional = fmt_field("05", txid[:25])
    tx_field = fmt_field("62", additional)
    
    unsigned_payload = payload_fmt + gui + mcc + currency + amt_field + country + name_field + city_field + tx_field + "6304"
    
    # CRC16-CCITT calculation
    crc = 0xFFFF
    for char in unsigned_payload:
        crc ^= ord(char) << 8
        for _ in range(8):
            if crc & 0x8000:
                crc = (crc << 1) ^ 0x1021
            else:
                crc = crc << 1
            crc &= 0xFFFF
            
    return unsigned_payload + f"{crc:04X}"

def calculate_deal_velocity_risk(payload: dict) -> dict:
    """Computes real-time deal velocity risk score and stagnation penalties."""
    days_in_stage = int(payload.get("days_in_stage", DEFAULT_PAYLOAD["days_in_stage"]))
    target_sla = int(payload.get("target_sla_days", DEFAULT_PAYLOAD["target_sla_days"]))
    gcv = _to_decimal(payload.get("gross_contract_value", DEFAULT_PAYLOAD["gross_contract_value"]))

    ratio = Decimal(days_in_stage) / Decimal(target_sla if target_sla > 0 else 1)
    base_score = int(min(Decimal("100"), ratio * Decimal("50")))
    stagnation_penalty = max(0, (days_in_stage - target_sla) * 3)
    composite_risk = min(100, base_score + stagnation_penalty)

    return {
        "action_executed": "calculate_deal_velocity_risk",
        "deal_id": payload.get("deal_id", DEFAULT_PAYLOAD["deal_id"]),
        "days_in_stage": days_in_stage,
        "target_sla_days": target_sla,
        "velocity_risk_score": composite_risk,
        "stagnation_penalty_points": stagnation_penalty,
        "sla_breach_imminent": composite_risk >= 75,
        "risk_category": "CRITICAL" if composite_risk >= 85 else ("MODERATE" if composite_risk >= 50 else "HEALTHY"),
        "computed_at": datetime.now(timezone.utc).isoformat()
    }

def audit_margin_degradation(payload: dict) -> dict:
    """Calculates net margin erosion against discounting thresholds."""
    gcv = _to_decimal(payload.get("gross_contract_value", DEFAULT_PAYLOAD["gross_contract_value"]))
    discount = _to_decimal(payload.get("discount_percentage", DEFAULT_PAYLOAD["discount_percentage"]))
    baseline_margin = _to_decimal(payload.get("projected_net_margin", DEFAULT_PAYLOAD["projected_net_margin"]))

    discount_factor = Decimal("1") - (discount / Decimal("100"))
    net_contract_value = (gcv * discount_factor).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    
    # Margin drop proportional to aggressive discounting
    margin_erosion = (discount * Decimal("0.65")).quantize(Decimal("0.01"))
    adjusted_net_margin = max(Decimal("0.00"), baseline_margin - margin_erosion)
    
    min_margin_threshold = Decimal("25.00")
    margin_breach = adjusted_net_margin < min_margin_threshold

    return {
        "action_executed": "audit_margin_degradation",
        "deal_id": payload.get("deal_id", DEFAULT_PAYLOAD["deal_id"]),
        "gross_contract_value": float(gcv),
        "net_contract_value": float(net_contract_value),
        "discount_percentage": float(discount),
        "projected_net_margin": float(baseline_margin),
        "adjusted_net_margin": float(adjusted_net_margin),
        "margin_erosion_points": float(margin_erosion),
        "margin_threshold_breached": margin_breach,
        "approval_required": margin_breach or discount > Decimal("20.00"),
        "computed_at": datetime.now(timezone.utc).isoformat()
    }

def trigger_sla_breach_escalation(payload: dict) -> dict:
    """Prepares webhook/Slack/WhatsApp escalation payloads for stagnant enterprise deals."""
    deal_id = payload.get("deal_id", DEFAULT_PAYLOAD["deal_id"])
    risk_data = calculate_deal_velocity_risk(payload)
    margin_data = audit_margin_degradation(payload)

    escalation_channel = "whatsapp-revops-alerts" if risk_data["velocity_risk_score"] >= 90 else "slack-deal-desk"
    
    pix_payload = generate_pix_brcode(
        key="revops@hubspotguard.io",
        amount=_to_decimal(margin_data["net_contract_value"]) * Decimal("0.20"), # 20% milestone deposit
        merchant_name="HubSpot Margin Guard",
        city="Sao Paulo",
        txid=deal_id
    )

    return {
        "action_executed": "trigger_sla_breach_escalation",
        "deal_id": deal_id,
        "escalation_dispatched": True,
        "channel": escalation_channel,
        "severity": risk_data["risk_category"],
        "velocity_risk_score": risk_data["velocity_risk_score"],
        "margin_breached": margin_data["margin_threshold_breached"],
        "instant_payment_brcode": pix_payload,
        "escalation_message": f"ALERT: Deal {deal_id} has entered CRITICAL velocity risk ({risk_data['velocity_risk_score']}/100). Margin at {margin_data['adjusted_net_margin']}%. Immediate RevOps intervention required.",
        "computed_at": datetime.now(timezone.utc).isoformat()
    }

def execute_action(action: str, payload: dict, tenant_ctx: dict) -> dict:
    """Executes supported RevOps actions with strict payload validation and tenant context awareness."""
    if not isinstance(payload, dict) or not isinstance(tenant_ctx, dict):
        raise ValueError("Invalid payload or tenant_ctx types; dictionaries required.")

    merged_payload = {**DEFAULT_PAYLOAD, **payload}

    if action == "calculate_deal_velocity_risk":
        result = calculate_deal_velocity_risk(merged_payload)
    elif action == "audit_margin_degradation":
        result = audit_margin_degradation(merged_payload)
    elif action == "trigger_sla_breach_escalation":
        result = trigger_sla_breach_escalation(merged_payload)
    else:
        # Default fallback action
        result = calculate_deal_velocity_risk(merged_payload)
        result["fallback_triggered"] = True
        result["requested_action"] = action

    access_token = tenant_ctx.get("access_token")
    if access_token and httpx:
        result["hubspot_sync_status"] = "ready_for_sync"
        result["hubspot_api_target"] = f"https://api.hubapi.com/crm/v3/objects/deals/{merged_payload.get('deal_id')}"
    else:
        result["hubspot_sync_status"] = "offline_mode_or_no_token"

    return result

def handle_webhook(event_type: str, payload: dict, tenant_ctx: dict) -> dict:
    """Classifies inbound HubSpot / payment gateway webhooks and dispatches domain logic."""
    event_upper = event_type.upper()
    
    action_mapping = {
        "DEAL.STAGED_CHANGE": "calculate_deal_velocity_risk",
        "DEAL.PROPERTY_CHANGE": "audit_margin_degradation",
        "INVOICE.PAYMENT_FAILED": "trigger_sla_breach_escalation",
        "PAYMENT_OVERDUE": "trigger_sla_breach_escalation",
        "ORDERS/PAID": "calculate_deal_velocity_risk",
        "ORDER.CREATED": "audit_margin_degradation"
    }

    selected_action = action_mapping.get(event_upper, "calculate_deal_velocity_risk")
    execution_result = execute_action(selected_action, payload, tenant_ctx)

    return {
        "handled": True,
        "event_type": event_type,
        "classified_action": selected_action,
        "tenant_id": tenant_ctx.get("tenant_id", "anonymous_tenant"),
        "execution_result": execution_result,
        "processed_at": datetime.now(timezone.utc).isoformat()
    }