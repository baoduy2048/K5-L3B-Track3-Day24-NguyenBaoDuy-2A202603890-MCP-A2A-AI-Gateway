"""Hệ multi-agent điều tra khiếu nại.

    coordinator -> order -> (refund, payment | shipment) -> policy -> verifier

Chỉ dùng luật xác định, không dùng LLM. Lời khách chỉ quyết định *đi kiểm tra cái gì*;
kết luận luôn lấy từ evidence do MCP trả về.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from . import OUTPUT_SCHEMA_VERSION
from .fallback import insufficient_evidence_output
from .resilience import GatewayError, ResilientGateway
from .trace import TraceWriter

# Mỗi agent chỉ được gọi tool của miền mình; Desk.fetch chặn mọi lời gọi ngoài bảng này.
AGENT_TOOLS: dict[str, frozenset[str]] = {
    "order-agent": frozenset({"get_order", "get_order_items"}),
    "payment-agent": frozenset({"get_payments"}),
    "shipment-agent": frozenset({"get_shipment"}),
    "refund-agent": frozenset({"get_refunds"}),
    "policy-agent": frozenset({"get_policy"}),
}

# Loại vấn đề -> chính sách phải đọc trước khi chốt.
POLICY_TOPIC = {
    "canceled_order_paid": "refund",
    "unavailable_order_paid": "refund",
    "late_delivery_seller": "late_delivery",
    "late_delivery_logistics": "late_delivery",
    "unsupported_claim": "late_delivery",
    "valid_split_payment": "payments",
    "payment_mismatch": "payments",
    "duplicate_charge": "payments",
    "refund_pending": "refund_sla",
    "refund_failed": "refund_sla",
}

CONFIDENCE_CLEAR = 0.95
CONFIDENCE_CONFLICT = 0.85  # hai nguồn lệch nhau, đã chọn theo policy
CONFIDENCE_LOW = 0.4  # không đủ bằng chứng


# --- Hạ tầng dùng chung của một case ------------------------------------------------------


@dataclass
class Desk:
    """Nơi các agent của MỘT case gọi tool, ghi trace và giữ evidence_ref đã nhận."""

    case_id: str
    gateway: ResilientGateway
    trace: TraceWriter
    refs: dict[str, str] = field(default_factory=dict)  # nhãn (vd "order") -> evidence_ref

    def assign(self, agent: str, code: str) -> None:
        self.trace.emit(case_id=self.case_id, event_type="task_assigned", actor="coordinator",
                        target=agent, decision_code=code)

    def handoff(self, agent: str, code: str, *labels: str) -> None:
        self.trace.emit(case_id=self.case_id, event_type="handoff", actor=agent,
                        target="coordinator", decision_code=code,
                        evidence_refs=[self.refs[label] for label in labels])

    async def fetch(self, agent: str, tool: str, label: str, **args: str) -> dict[str, Any]:
        """Gọi một tool thay mặt ``agent``, lưu ref và ghi ``tool_result_consumed``."""
        if tool not in AGENT_TOOLS[agent]:
            raise PermissionError(f"{agent} is not allowed to call {tool}")
        try:
            evidence = await self.gateway.call(tool, case_id=self.case_id, **args)
        except GatewayError:
            # Đã hết retry: để lại dấu vết rồi cho CLI ghi fallback, không đoán dữ liệu.
            self.handoff(agent, "TOOL_UNAVAILABLE")
            raise
        self.refs[label] = evidence["evidence_ref"]
        self.trace.emit(case_id=self.case_id, event_type="tool_result_consumed", actor=agent,
                        tool_name=tool, evidence_refs=[evidence["evidence_ref"]])
        return evidence["data"]


@dataclass
class Finding:
    """Kết luận nháp mà coordinator ghép từ các agent, trước khi qua verifier."""

    issue: str
    status: str
    cause: str
    cite: list[str]  # nhãn evidence trực tiếp chứng minh kết luận
    actions: list[str]
    parties: list[tuple[str, str | None]] = field(default_factory=list)
    refund_lines: list[tuple[str, int, str]] = field(default_factory=list)  # (mã, cent, entity)
    confidence: float = CONFIDENCE_CLEAR
    items: list[dict[str, Any]] = field(default_factory=list)
    sellers: list[str] = field(default_factory=list)
    payments: list[str] = field(default_factory=list)
    shipments: list[str] = field(default_factory=list)
    conflicts: list[dict[str, Any]] = field(default_factory=list)


def _cents(value: float) -> int:
    """Tiền tính bằng cent nguyên để tránh sai số 0.1 + 0.2 != 0.3."""
    return round(float(value) * 100)


def _time(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


def _unique(values: list[str]) -> list[str]:
    return list(dict.fromkeys(values))


def _captured(payments: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [p for p in payments if p["status"] == "captured"]


def _insufficient(cause: str, cite: list[str]) -> Finding:
    return Finding("insufficient_evidence", "needs_investigation", cause, cite,
                   ["ESCALATE_TO_MANUAL_REVIEW"], [("unknown", None)], confidence=CONFIDENCE_LOW)


# --- Coordinator: đọc lời khách -----------------------------------------------------------


def claim_topic(message: str) -> str:
    """Khách phàn nàn về giao hàng hay thanh toán? Chỉ để chọn agent, không phải kết luận."""
    text = message.lower()
    if re.search(r"\blate\b|promised date|never received|arrived", text):
        return "delivery"
    return "payment"


# --- Các luật suy luận (thuần: không gọi mạng, dễ kiểm thử) -------------------------------


def judge_refund(refunds: list[dict[str, Any]]) -> Finding | None:
    """Refund agent: đã có lệnh hoàn tiền thì trạng thái của nó quyết định."""
    failed = [r for r in refunds if r["status"] == "failed"]
    if failed:
        return Finding(
            "refund_failed", "action_required", "REFUND_FAILED_AT_PAYMENT_PROVIDER", ["refund"],
            ["REISSUE_REFUND", "NOTIFY_CUSTOMER"], [("payment_provider", None)],
            [("REISSUE_FAILED_REFUND", _cents(r["amount"]), r["refund_id"]) for r in failed],
            payments=_unique([r["payment_reference"] for r in failed]))
    pending = [r for r in refunds if r["status"] == "pending"]
    if pending:
        return Finding(
            "refund_pending", "no_action", "REFUND_WITHIN_SLA", ["refund"],
            ["INFORM_EXPECTED_REFUND_DATE"], [("platform", None)],
            payments=_unique([r["payment_reference"] for r in pending]))
    return None


def judge_unfulfilled(order: dict[str, Any], items: list[dict[str, Any]],
                      payments: list[dict[str, Any]]) -> Finding | None:
    """Đơn huỷ hoặc hết hàng mà tiền đã bị trừ: hoàn toàn bộ số đã capture."""
    status = order["order_status"]
    captured = _captured(payments)
    if status not in ("canceled", "unavailable") or not captured:
        return None
    line = ("FULL_ORDER_REFUND", sum(_cents(p["payment_value"]) for p in captured),
            order["order_id"])
    refs = [p["payment_reference"] for p in captured]
    actions = ["REFUND_FULL_PAYMENT", "NOTIFY_CUSTOMER"]
    if status == "canceled":
        return Finding("canceled_order_paid", "action_required", "ORDER_CANCELED_AFTER_PAYMENT",
                       ["order", "payment"], actions, [("platform", None)], [line], payments=refs)
    # Hết hàng: chỉ quy cho seller khi item cho biết seller là ai.
    sellers = _unique([i["seller_id"] for i in items])
    parties: list[tuple[str, str | None]] = [("seller", s) for s in sellers]
    return Finding("unavailable_order_paid", "action_required", "ITEM_UNAVAILABLE_AFTER_PAYMENT",
                   ["order", "item", "payment"], actions, parties or [("platform", None)], [line],
                   items=items, sellers=sellers, payments=refs)


def judge_payment(order_id: str, items: list[dict[str, Any]],
                  payments: list[dict[str, Any]]) -> Finding:
    """Phân biệt trừ trùng / thu thừa / trả nhiều phần hợp lệ."""
    captured = _captured(payments)
    refs = [p["payment_reference"] for p in captured]

    # 1. Cùng authorization_id và cùng số tiền = trừ trùng: giữ lần đầu, hoàn các lần sau.
    seen: set[tuple[str, int]] = set()
    duplicates = []
    for p in sorted(captured, key=lambda p: p["payment_sequential"]):
        key = (p["authorization_id"], _cents(p["payment_value"]))
        if key in seen:
            duplicates.append(p)
        seen.add(key)
    if duplicates:
        return Finding(
            "duplicate_charge", "action_required", "DUPLICATE_CAPTURE", ["payment"],
            ["REFUND_DUPLICATE_CHARGE", "NOTIFY_CUSTOMER"], [("payment_provider", None)],
            [("DUPLICATE_CAPTURE", _cents(p["payment_value"]), p["payment_reference"])
             for p in duplicates], payments=refs)

    # 2. So tổng đã thu với tiền hàng + phí ship.
    if not captured or not items:
        return _insufficient("PAYMENT_RECORD_INCOMPLETE", ["payment", "item"])
    paid = sum(_cents(p["payment_value"]) for p in captured)
    due = sum(_cents(i["price"]) + _cents(i["freight_value"]) for i in items)
    if paid > due:
        entity = refs[0] if len(refs) == 1 else order_id
        return Finding(
            "payment_mismatch", "action_required", "CAPTURED_ABOVE_ORDER_TOTAL",
            ["payment", "item"], ["REFUND_OVERCHARGE", "NOTIFY_CUSTOMER"],
            [("payment_provider", None)], [("OVERCHARGE", paid - due, entity)],
            items=items, payments=refs)
    if paid < due:  # thu thiếu: không có luật nào trong policy nên không tự kết luận
        return _insufficient("CAPTURED_BELOW_ORDER_TOTAL", ["payment", "item"])

    # 3. Tổng khớp.
    if len(captured) > 1:
        return Finding("valid_split_payment", "no_action", "SPLIT_PAYMENT_MATCHES_TOTAL",
                       ["payment", "item"], ["EXPLAIN_SPLIT_PAYMENT"], items=items, payments=refs)
    return Finding("unsupported_claim", "no_action", "SINGLE_CAPTURE_MATCHES_TOTAL",
                   ["payment", "item"], ["EXPLAIN_FINDINGS_TO_CUSTOMER"], items=items,
                   payments=refs)


def judge_delivery(order: dict[str, Any], items: list[dict[str, Any]],
                   shipment: dict[str, Any]) -> Finding:
    """Trễ hay không (theo NGÀY), và lỗi của ai (theo NGÀY GIỜ bàn giao)."""
    delivered = _time(shipment.get("delivered_at"))
    promised = _time(order["order_estimated_delivery_date"])
    if shipment.get("found") is False or delivered is None or promised is None:
        return _insufficient("DELIVERY_NOT_CONFIRMED", ["order", "shipment"])
    ships = [shipment["shipment_id"]]

    if delivered.date() <= promised.date():
        finding = Finding("unsupported_claim", "no_action", "DELIVERED_ON_TIME",
                          ["order", "shipment"], ["EXPLAIN_FINDINGS_TO_CUSTOMER"],
                          shipments=ships)
    else:
        handed = _time(shipment.get("handed_to_carrier_at"))
        limits = [_time(i["shipping_limit_date"]) for i in items]
        if handed is None or not limits:
            return _insufficient("HANDOVER_NOT_CONFIRMED", ["order", "item", "shipment"])
        line = ("LATE_DELIVERY_FREIGHT", sum(_cents(i["freight_value"]) for i in items),
                order["order_id"])
        finding = Finding(
            "late_delivery_logistics", "action_required", "CARRIER_DELIVERED_LATE",
            ["order", "item", "shipment"], ["REFUND_FREIGHT", "NOTIFY_CUSTOMER"],
            [("logistics_provider", shipment.get("carrier_id"))], [line],
            items=items, shipments=ships)
        if handed > max(t for t in limits if t):  # bàn giao sau hạn muộn nhất: lỗi seller
            finding.issue = "late_delivery_seller"
            finding.cause = "SELLER_HANDED_OVER_LATE"
            finding.sellers = _unique([i["seller_id"] for i in items])
            finding.parties = [("seller", s) for s in finding.sellers]

    # Order và hãng vận chuyển ghi ngày giao khác nhau: tin hãng (policy data_sources).
    recorded = _time(order["order_delivered_customer_date"])
    if recorded and recorded != delivered:
        finding.confidence = CONFIDENCE_CONFLICT
        finding.conflicts = [{
            "field": "delivered_at", "sources": ["order", "shipment"],
            "selected_source": "shipment", "resolution_code": "CARRIER_TRACKING_AUTHORITATIVE"}]
    return finding


# --- Verifier -----------------------------------------------------------------------------


def verify(output: dict[str, Any], desk: Desk, captured_cents: int | None) -> list[str]:
    """Kiểm chéo output nháp; trả về danh sách mã lỗi (rỗng = PASS)."""
    problems = []
    assessment = output["assessment"]
    money = output["financial_resolution"]
    total = _cents(money["recommended_refund_brl"])
    if sum(_cents(line["amount_brl"]) for line in money["refund_lines"]) != total:
        problems.append("REFUND_SUM_MISMATCH")
    if captured_cents is not None and total > captured_cents:
        problems.append("REFUND_EXCEEDS_CAPTURED")
    if not output["evidence_refs"] or set(output["evidence_refs"]) - set(desk.refs.values()):
        problems.append("EVIDENCE_NOT_OWNED")
    if assessment["case_status"] != "action_required" and total:
        problems.append("REFUND_WITHOUT_ACTION")
    if assessment["case_status"] == "action_required" and not total:
        problems.append("ACTION_WITHOUT_REFUND")
    sellers = set(output["affected_entities"]["seller_ids"])
    for party in output["root_cause_analysis"]["responsible_parties"]:
        if party["party_type"] == "seller" and party["party_id"] not in sellers:
            problems.append("SELLER_NOT_IN_ENTITIES")
    if assessment["primary_issue"] == "insufficient_evidence" and assessment["confidence"] > 0.5:
        problems.append("OVERCONFIDENT")
    return problems


def build_output(case_id: str, order_id: str, f: Finding, desk: Desk) -> dict[str, Any]:
    return {
        "schema_version": OUTPUT_SCHEMA_VERSION,
        "case_id": case_id,
        "assessment": {"primary_issue": f.issue, "case_status": f.status,
                       "confidence": f.confidence},
        "affected_entities": {
            "order_ids": [order_id],
            "item_ids": [i["item_id"] for i in f.items],
            "seller_ids": f.sellers,
            "payment_references": f.payments,
            "shipment_ids": f.shipments,
        },
        "root_cause_analysis": {
            "ranked_causes": [{"cause_code": f.cause, "rank": 1}],
            "responsible_parties": [{"party_type": t, "party_id": i} for t, i in f.parties],
        },
        "evidence_refs": _unique([desk.refs[label] for label in f.cite]),
        "data_conflicts": f.conflicts,
        "financial_resolution": {
            "currency": "BRL",
            "recommended_refund_brl": sum(cents for _, cents, _ in f.refund_lines) / 100,
            "refund_lines": [{"reason_code": code, "amount_brl": cents / 100, "entity_id": entity}
                             for code, cents, entity in f.refund_lines],
        },
        "resolution_actions": f.actions,
    }


# --- Luồng điều phối ----------------------------------------------------------------------


async def solve_case(
    case: dict[str, Any], gateway: ResilientGateway, trace: TraceWriter
) -> dict[str, Any]:
    cid = case["case_id"]
    desk = Desk(cid, gateway, trace)
    order_ids = case["referenced_order_ids"]
    if not order_ids:
        trace.emit(case_id=cid, event_type="verification_completed", actor="verifier",
                   decision_code="NO_ORDER_REFERENCED")
        return insufficient_evidence_output(cid, reason="NO_ORDER_REFERENCED")
    oid = order_ids[0]
    captured: int | None = None

    # 1. Order agent: đơn có tồn tại không? found=false là bằng chứng của sự vắng mặt.
    desk.assign("order-agent", "LOOKUP_ORDER")
    order = await desk.fetch("order-agent", "get_order", "order", order_id=oid)
    if order.get("found") is False:
        desk.handoff("order-agent", "ORDER_NOT_FOUND", "order")
        finding = _insufficient("ORDER_NOT_FOUND", ["order"])
    else:
        items = (await desk.fetch("order-agent", "get_order_items", "item", order_id=oid))["items"]
        desk.handoff("order-agent", "ORDER_FOUND", "order", "item")
        finding, captured = await _investigate(case, desk, order, items)

    # 5. Verifier: có lỗi thì hạ cấp kết luận, không "sửa cho đẹp".
    desk.assign("verifier", "VERIFY_DRAFT")
    output = build_output(cid, oid, finding, desk)
    problems = verify(output, desk, captured)
    if problems:
        output = insufficient_evidence_output(cid, reason=problems[0],
                                              evidence_refs=output["evidence_refs"])
    trace.emit(case_id=cid, event_type="verification_completed", actor="verifier",
               target="coordinator", decision_code=problems[0] if problems else "PASS",
               evidence_refs=output["evidence_refs"])
    return output


async def _investigate(
    case: dict[str, Any], desk: Desk, order: dict[str, Any], items: list[dict[str, Any]]
) -> tuple[Finding, int | None]:
    """Đơn tồn tại: giao cho agent chuyên trách rồi hỏi policy. Trả (kết luận, cent đã thu)."""
    oid = order["order_id"]
    topic = claim_topic(case["customer_message"])
    unfulfilled = order["order_status"] in ("canceled", "unavailable")
    finding: Finding | None = None
    captured: int | None = None

    # 2. Refund agent: luôn kiểm trước với đơn huỷ/hết hàng, để không hoàn tiền hai lần.
    if unfulfilled or "refund" in case["customer_message"].lower():
        desk.assign("refund-agent", "CHECK_REFUNDS")
        refunds = (await desk.fetch("refund-agent", "get_refunds", "refund",
                                    order_id=oid))["refunds"]
        finding = judge_refund(refunds)
        desk.handoff("refund-agent", finding.cause if finding else "NO_REFUND_ON_FILE", "refund")

    # 3a. Payment agent: đơn huỷ/hết hàng hoặc khách phàn nàn về tiền.
    if finding is None and (unfulfilled or topic == "payment"):
        desk.assign("payment-agent", "CHECK_PAYMENTS")
        payments = (await desk.fetch("payment-agent", "get_payments", "payment",
                                     order_id=oid))["payments"]
        captured = sum(_cents(p["payment_value"]) for p in _captured(payments))
        finding = (judge_unfulfilled(order, items, payments)
                   or judge_payment(oid, items, payments))
        desk.handoff("payment-agent", finding.cause, "payment")

    # 3b. Shipment agent: khách phàn nàn về giao hàng.
    if finding is None:
        desk.assign("shipment-agent", "CHECK_DELIVERY")
        shipment = await desk.fetch("shipment-agent", "get_shipment", "shipment", order_id=oid)
        finding = judge_delivery(order, items, shipment)
        desk.handoff("shipment-agent", finding.cause, "shipment")

    # 4. Policy agent: đọc luật làm căn cứ cho kết luận.
    policy = POLICY_TOPIC.get(finding.issue)
    if finding.cause == "SINGLE_CAPTURE_MATCHES_TOTAL":
        policy = "payments"  # khiếu nại sai về tiền, không phải về giao hàng
    if policy:
        topics = [policy] + (["data_sources"] if finding.conflicts else [])
        desk.assign("policy-agent", "CHECK_POLICY")
        labels = [f"policy:{name}" for name in topics]
        for name, label in zip(topics, labels, strict=True):
            await desk.fetch("policy-agent", "get_policy", label, topic=name)
        finding.cite = finding.cite + labels
        desk.trace.emit(case_id=desk.case_id, event_type="policy_decided", actor="policy-agent",
                        decision_code=finding.issue.upper(),
                        evidence_refs=[desk.refs[label] for label in labels])
        desk.handoff("policy-agent", "POLICY_APPLIED", *labels)
    return finding, captured
