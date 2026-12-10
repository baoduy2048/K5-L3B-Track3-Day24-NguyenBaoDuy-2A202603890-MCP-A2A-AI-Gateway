# Architecture Record · Day 24 · Track 3

Toàn bộ thiết kế nằm trong `src/student_agent/workflow.py`. Hệ chỉ dùng luật xác định, không dùng LLM: lời
khách chỉ quyết định *đi kiểm tra cái gì*, kết luận luôn lấy từ evidence do MCP trả về.

## 1. System overview

```mermaid
flowchart TB
    IN[/"inputs/case_id.json"/] --> C[Coordinator]
    C --> O["order-agent<br/>get_order, get_order_items"]
    O -- "ORDER_NOT_FOUND" --> V
    O -- "đơn huỷ / hết hàng,<br/>hoặc khách nhắc refund" --> R["refund-agent<br/>get_refunds"]
    O -- "khách nói về tiền" --> P
    O -- "khách nói về giao hàng" --> S
    R -- "đã có lệnh hoàn failed/pending" --> L
    R -- "NO_REFUND_ON_FILE" --> P["payment-agent<br/>get_payments"]
    R -. "NO_REFUND_ON_FILE, đơn không huỷ,<br/>khách nói về giao hàng" .-> S["shipment-agent<br/>get_shipment"]
    P --> L["policy-agent<br/>get_policy"]
    S --> L
    L --> V[Verifier]
    V --> OUT[/"outputs/case_id.json"/]
```

Để sơ đồ gọn, mũi tên nối thẳng các agent; thực tế mọi bàn giao đều quay về coordinator. Case dừng ở agent đầu
tiên đưa ra được kết luận, rồi qua policy và verifier. Kết luận `insufficient_evidence` bỏ qua policy. Mọi lời gọi
tool đi qua `ResilientGateway`; mọi bước được ghi vào `traces/trace.jsonl`.

## 2. Agent ownership

| Actor | Input | Trách nhiệm | Output/handoff |
| --- | --- | --- | --- |
| Coordinator | `case` (lời khách, `order_id`) | Chọn agent bằng `claim_topic()`, giao việc, ghép output. Không gọi tool | `task_assigned` cho từng agent; output nháp cho verifier |
| Order/item | `order_id` | Đơn có tồn tại không; trạng thái, item. Tool: `get_order`, `get_order_items` | `ORDER_FOUND` hoặc `ORDER_NOT_FOUND` |
| Refund | `order_id` | Đã có lệnh hoàn chưa, trạng thái gì. Tool: `get_refunds` | `REFUND_FAILED_AT_PAYMENT_PROVIDER`, `REFUND_WITHIN_SLA` hoặc `NO_REFUND_ON_FILE` |
| Payment | order, items | Đơn huỷ/hết hàng đã trả tiền, trừ trùng, thu thừa, trả nhiều phần. Tool: `get_payments` | Mã nguyên nhân, ví dụ `DUPLICATE_CAPTURE` |
| Shipment | order, items | Trễ hay không (theo ngày), lỗi của ai (theo ngày giờ), xung đột nguồn. Tool: `get_shipment` | Mã nguyên nhân, ví dụ `SELLER_HANDED_OVER_LATE` |
| Policy | Loại vấn đề | Đọc luật làm căn cứ. Tool: `get_policy` | `policy_decided`, `POLICY_APPLIED` |
| Verifier | Output nháp, các ref đã nhận | Kiểm 7 invariant ở mục 6. Không gọi tool | `verification_completed`: `PASS` hoặc mã lỗi |

Quyền gọi tool khai báo trong bảng `AGENT_TOOLS`. `Desk.fetch()` raise `PermissionError` nếu agent gọi tool ngoài
quyền. `get_seller`, `get_customer`, `get_product` không được dùng vì không kết luận nào cần tới.

## 3. Giao tiếp giữa các agent

Các agent chạy trong cùng một tiến trình, giao tiếp qua hai cấu trúc:

- `Desk`: gắn với đúng một `case_id`, giữ các `evidence_ref` đã nhận theo nhãn (`order`, `payment`, `policy:refund`...).
- `Finding`: kết luận nháp của agent, gồm loại vấn đề, nguyên nhân, bên chịu trách nhiệm, dòng hoàn tiền, confidence
  và nhãn evidence cần trích dẫn.

Mọi sự kiện trace mang `case_id` để ghép lại luồng. Handoff xảy ra khi agent đã nhận đủ dữ liệu từ tool của mình,
hoặc khi tool hỏng hẳn (`TOOL_UNAVAILABLE`). Mỗi agent chạy tối đa một lần mỗi case theo thứ tự cố định nên không thể
lặp vòng. Timeout là 60 giây mỗi lượt gọi, do `ResilientGateway` áp.

## 4. Evidence lifecycle

1. `mcp_gateway.py` kiểm response theo schema evidence; sai thì thành `GatewayError`.
2. `Desk.fetch()` lưu `evidence_ref` theo nhãn và ghi `tool_result_consumed`.
3. `Finding.cite` liệt kê nhãn trực tiếp chứng minh kết luận; `build_output()` đổi nhãn thành ref thật. Ref dùng để
   kiểm tra nhưng không chứng minh trực tiếp (ví dụ `get_refunds` trả về rỗng) chỉ có trong trace.
4. `Desk` được tạo mới cho mỗi case, và `case_id` nằm trong idempotency key, nên evidence không dùng chéo case.

`found=false` là evidence hợp lệ: nó được trích dẫn khi kết luận `insufficient_evidence`.

## 5. Failure policy

| Failure | Retry? | Fallback | Trace event/code |
| --- | --- | --- | --- |
| MCP timeout / 5xx / 429 | Có: tối đa 3 lượt, exponential backoff + jitter, `call_timeout` 60s (`resilience.py`). Chuỗi lỗi thật của server: `503 service unavailable, try again` | Hết lượt thì `GatewayError(transient)`, CLI ghi `insufficient_evidence` (`fallback.py`) | `handoff` `TOOL_UNAVAILABLE`, rồi `verification_completed` `FALLBACK_TOOL_TRANSIENT` |
| Not found (lỗi từ tool) | Không: cache âm theo idempotency key | Fallback của CLI | `TOOL_UNAVAILABLE`, `FALLBACK_TOOL_NOT_FOUND` |
| Đơn không tồn tại (`found=false`) | Không, vì đây là evidence | `insufficient_evidence`, confidence 0,4, trích dẫn ref đó | `handoff` `ORDER_NOT_FOUND` |
| Response sai evidence contract | Không | Fallback, không dùng dữ liệu đó | `TOOL_UNAVAILABLE`, `FALLBACK_TOOL_INVALID_RESPONSE` |
| LLM lỗi | Không áp dụng: hệ không dùng LLM | Không áp dụng | Không có |
| Source conflict | Không | Ngày giao lệch giữa order và shipment: tin shipment theo policy `data_sources`, ghi `data_conflicts`, confidence giảm từ 0,95 xuống 0,85 | `policy_decided`; output có `CARRIER_TRACKING_AUTHORITATIVE` |
| Invalid specialist result | Không | Verifier hạ xuống `insufficient_evidence`, confidence 0,2, hoàn 0 BRL; không tự sửa số | `verification_completed` với mã lỗi, ví dụ `REFUND_SUM_MISMATCH` |

Không chuyển missing evidence thành dữ liệu phỏng đoán.

## 6. Verification invariants

`verify()` kiểm 7 điều; sai một điều là hạ cấp kết luận:

| Mã lỗi | Invariant |
| --- | --- |
| `REFUND_SUM_MISMATCH` | Tổng `refund_lines` bằng `recommended_refund_brl` (tính bằng cent nguyên) |
| `REFUND_EXCEEDS_CAPTURED` | Nếu đã gọi `get_payments`: tiền hoàn không vượt số đã thu |
| `EVIDENCE_NOT_OWNED` | Có ít nhất một ref, và mọi ref đều do gateway cấp trong chính case này |
| `REFUND_WITHOUT_ACTION` | Không phải `action_required` thì không có tiền hoàn |
| `ACTION_WITHOUT_REFUND` | `action_required` thì phải có tiền hoàn |
| `SELLER_NOT_IN_ENTITIES` | Seller bị quy trách nhiệm phải có trong `seller_ids` |
| `OVERCONFIDENT` | `insufficient_evidence` thì confidence không quá 0,5 |

Sau đó CLI kiểm output theo JSON Schema, gồm cả confidence trong [0, 1].

## 7. Reproducibility

- **Môi trường:** Python 3.13.2, `mcp` 2.3.0, `httpx2` 2.18.1, `jsonschema` 4.26.0, `pytest` 8.4.2. `pyproject.toml` ghim
  theo khoảng phiên bản. Chỉ cần CPU.
- **Model và seed:** không dùng LLM nên `solve_case` cho cùng kết luận với cùng evidence. Lỗi tiêm và jitter là ngẫu
  nhiên, không cố định seed, nên `retries` khác nhau giữa các lần chạy; `evidence_ref` cũng mới mỗi lần.
- **Concurrency:** 1; các case và lời gọi tool chạy tuần tự.

```sh
day24 mock-server            # terminal riêng
day24 run --note "final"
day24 validate
day24 package
day24 verify --mssv 2A202603890
```
