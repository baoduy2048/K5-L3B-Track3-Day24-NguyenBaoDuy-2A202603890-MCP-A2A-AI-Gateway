# Báo cáo Day 24 · Track 3 · Nguyen Bao Duy · 2A202603890

Fork: https://github.com/baoduy2048/K5-L3B-Track3-Day24-NguyenBaoDuy-2A202603890-MCP-A2A-AI-Gateway

## 0. Dự đoán (viết và commit TRƯỚC khi chạy thí nghiệm)


| Điều kiện | Dự đoán `retries` | Dự đoán `fallback_cases` | Vì sao |
|---|---|---|---|
| `fault=0` | 0 | 0 | Server không tiêm lỗi nên không có gì để retry. Lần chạy `dev` trước đó (server không lỗi) đã cho 412 requests, 0 retry, 0 fallback. |
| `fault=0.05` | khoảng 22 (13–30) | 0 | Retry xảy ra khi lượt gọi 1 hoặc 2 gặp 503: 412 × (0,05 + 0,05²) ≈ 22. Muốn fallback phải hỏng cả 3 lượt: 412 × 0,05³ ≈ 0,05 lời gọi, nên gần như chắc chắn là 0 case. |
| `fault=0.2` | khoảng 99 (80–120) | khoảng 3 (1–6) | Cùng công thức: 412 × (0,2 + 0,2²) ≈ 99 retry. Hỏng cả 3 lượt: 412 × 0,2³ ≈ 3,3 lời gọi. Một lời gọi hỏng hẳn làm cả case đó thành fallback. |

Cách tính: gọi `f` là xác suất lỗi mỗi lượt, `N = 412` là số lời gọi tool khi không lỗi. `RetryPolicy`
cho tối đa 3 lượt mỗi lời gọi và giả định các lượt lỗi độc lập với nhau, nên `retries ≈ N(f + f²)`
và số lời gọi hỏng hẳn `≈ N·f³`. Khoảng trong ngoặc là dao động ngẫu nhiên khoảng hai độ lệch chuẩn.

Từ đó dự đoán thêm `server_calls` (= `requests` + `retries`): khoảng 412, 434 và 510. Ở `fault=0.2`,
`requests` có thể thấp hơn 412 một chút vì case bị fallback dừng giữa chừng. `cache_hits` bằng 0 ở cả ba
điều kiện vì mỗi case chỉ gọi mỗi tool một lần với cùng tham số.

Sau khi chạy: dự đoán nào sai, sai vì cơ chế gì?

| Điều kiện | `retries` dự đoán | `retries` đo được | `fallback_cases` dự đoán | `fallback_cases` đo được |
|---|---|---|---|---|
| `fault=0` | 0 | 0 | 0 | 0 |
| `fault=0.05` | khoảng 22 (13–30) | 21 | 0 | 0 |
| `fault=0.2` | khoảng 99 (80–120) | 81 | khoảng 3 (1–6) | **0** |

- **Đúng:** `retries` ở cả 3 điều kiện nằm trong khoảng dự đoán; `fallback_cases` đúng ở `fault=0` và `fault=0.05`.
- **Sai:** `fallback_cases` ở `fault=0.2`, dự đoán 1–6 nhưng đo được 0. Dự đoán `server_calls` khoảng 510 cũng
  cao hơn số đo 493.
- **Vì sao sai:** lần chạy này gặp ít lỗi hơn kỳ vọng. Theo audit log của server ở `fault=0.2`, 81/493 lượt gọi bị
  503, tức 16,4 % thay vì 20 %. Có 61 lời gọi lỗi 1 lượt, 10 lời gọi lỗi 2 lượt và 0 lời gọi lỗi đủ 3 lượt, mà
  chỉ lỗi đủ 3 lượt mới thành fallback. Theo mô hình độc lập với f = 0,2, xác suất không có fallback nào là 3,7 %: hiếm nhưng có thể xảy ra. Mỗi điều kiện chỉ chạy 1 lần và không chạy lại để
  lấy số đẹp hơn, nên kết quả 0 này không có nghĩa là ở `fault=0.2` hệ thống luôn có 0 fallback.

## 1. Thí nghiệm độ bền

Số lấy từ `results/runs.csv` (cột `note`, `requests`, `server_calls`, `retries`, `failures`,
`fallback_cases`).

| `note` | `workflow_sha` | `requests` | `server_calls` | `retries` | `failures` | `fallback_cases` |
|---|---|---|---|---|---|---|
| `fault=0` | `8ea5d4ce3e2b` | 412 | 412 | 0 | 0 | 0 |
| `fault=0.05` | `8ea5d4ce3e2b` | 412 | 433 | 21 | 0 | 0 |
| `fault=0.2` | `8ea5d4ce3e2b` | 412 | 493 | 81 | 0 | 0 |

Giải thích bằng số (nêu metric và điều kiện cho mọi so sánh):

- Retry che được lỗi tới mức `fault` nào? Trong 3 mức đã đo, retry che hết lỗi tới `fault=0.2`: 81 lượt
  lỗi, `failures` = 0, `fallback_cases` = 0. Đã sát giới hạn: 10 lời gọi ở `fault=0.2` chỉ thành công ở lượt
  thứ 3, tức lượt cuối. Theo mô hình 412·f³, số lời gọi hỏng hẳn kỳ vọng đạt 1 khi f ≈ 0,13, nên từ mức
  này trở lên phải chờ đợi có fallback. Đây là ước lượng, chưa đo.
- Vì sao `server_calls` lớn hơn `requests` khi có lỗi, và lớn hơn bao nhiêu? `requests` đếm lời gọi
  của agent, `server_calls` đếm từng lượt tới server kể cả gọi lại, nên `server_calls` = `requests` + `retries`
  (khi `cache_hits` = 0). Ở `fault=0.05`: 433 − 412 = 21 lượt thừa (+5,1 %). Ở `fault=0.2`: 493 − 412 = 81 lượt
  thừa (+19,7 %). Ở `fault=0`: 0 lượt thừa.
- Case nào bị fallback ở `fault=0.2`, và điều đó ảnh hưởng gì tới kết luận của case? Không có case nào:
  `fallback_cases` = 0 ở `fault=0.2`, nên không kết luận nào bị hạ cấp vì lỗi server. Nếu có, CLI sẽ ghi case đó là
  `insufficient_evidence`, confidence 0,2, hoàn 0 BRL; một khách đáng được hoàn tiền sẽ phải chờ người xem lại.

## 2. Naive so với resilient (`day24 simulate`)

```text
scenario           naive   calls | resilient calls retry dedup llm           detail
-----------------------------------------------------------------------------------
happy_path         OK          4 | OK            4     0     0 -
transient_timeout  CRASH       2 | OK            3     1     0 -             naive: TimeoutError: MCP tool get_payments timed out
server_503_twice   CRASH       1 | OK            4     2     0 -             naive: RuntimeError: MCP tool get_order failed: 503 service unavailable
hung_call          OK          2 | OK            3     1     0 -
full_outage        CRASH       2 | FALLBACK      4     2     0 -             transient -> insufficient_evidence
not_found          CRASH       1 | FALLBACK      1     0     0 -             not_found -> insufficient_evidence
bad_response       CRASH       2 | FALLBACK      2     0     0 -             invalid_response -> insufficient_evidence
duplicate_calls    OK          5 | OK            2     0     3 -
llm_primary_down   CRASH       1 | OK            1     0     0 secondary     naive: LLMError: overloaded
llm_bad_json       CRASH       1 | OK            1     0     0 secondary     naive: ValueError: no JSON object in response
llm_all_down       CRASH       1 | FALLBACK      1     0     0 rule_fallback LLM down -> rule
```

Một kịch bản naive crash hoặc gọi trùng, và cơ chế nào trong `resilience.py` sửa nó:

- **Crash, kịch bản `server_503_twice`:** naive chết ngay ở lượt gọi thứ 1 (`RuntimeError: ... 503 service
  unavailable`). Resilient xong với 4 lượt gọi và 2 retry: `classify()` thấy "503" trong `TRANSIENT_MARKERS` nên
  xếp là lỗi tạm thời, `_call_with_retry()` chờ theo `RetryPolicy.delay()` rồi gọi lại, tối đa 3 lượt.
- **Gọi trùng, kịch bản `duplicate_calls`:** naive gọi server 5 lượt, resilient 2 lượt (dedup 3) vì
  `idempotency_key()` giống nhau thì dùng lại kết quả trong cache hoặc lời gọi đang chạy.

## 3. Phân tích 3 case

Mỗi case: lời khách nói gì, agent nào gọi tool nào, `evidence_ref` nào, kết luận và confidence.

### 3.1 Một case `insufficient_evidence`

**`L3A_MOCK_007`**. Lời khách: "I paid for order 17730abf... and never heard back. What happened?"

- Agent và tool: order-agent gọi `get_order`, nhận `found=false`; bàn giao `ORDER_NOT_FOUND`. Không giao việc cho
  payment-agent vì không có đơn để đối chiếu.
- Evidence: `ev_MOCK_HjvYawsNGpwHLASqTQWFWBSxra2JvAwo` (order).
- Kết luận: `insufficient_evidence`, `needs_investigation`, confidence 0,4, hoàn 0 BRL, chuyển người xem lại.
- Vì sao không phải `unsupported_claim`: loại đó cần evidence **nói ngược** lời khách. Ở đây chỉ biết hệ thống
  không có đơn này; khách có thể gõ sai mã, nên chưa thể nói khách sai.

### 3.2 Một case có `data_conflicts`

**`L3A_MOCK_021`**. Lời khách: "Order be8e8221... arrived 22 days late. I want compensation."

- Agent và tool: order-agent gọi `get_order`, `get_order_items`; shipment-agent gọi `get_shipment`; policy-agent gọi
  `get_policy` với `late_delivery` và `data_sources`.
- Xung đột: order ghi giao 08/01/2018 17:35, hãng vận chuyển ghi 09/01/2018 19:35. Policy `data_sources` nói tin
  hãng vận chuyển, nên dùng ngày 09/01 và ghi vào `data_conflicts` (`CARRIER_TRACKING_AUTHORITATIVE`).
- Evidence: order `ev_MOCK_V6z_bahCMroY1hVGEDLkYzbSx8yqranm`, item `ev_MOCK_QN2u4LEumw9UwvloQGzZAwyhtpwzdRJZ`,
  shipment `ev_MOCK_3a2cgR7O9_7GS72wJvDXCjARhQT1Av4D`, policy `ev_MOCK_x5DFVllDpqQDDYOLW5q6od48iFEpRI5T` và
  `ev_MOCK_tjnvz9FCv9efzdlM46SX5VSnAbAJuElc`.
- Kết luận: `late_delivery_logistics`, confidence 0,85 (hạ từ 0,95 vì hai nguồn lệch), hoàn phí ship 14,10 BRL. Hẹn giao
  18/12/2017 nên trễ 22 ngày theo hãng, 21 ngày theo order: cả hai nguồn đều là trễ, xung đột không đổi kết luận.
  Lỗi của hãng vì seller bàn giao 29/11 18:59, trước hạn 04/12 03:31.

### 3.3 Một case bạn làm sai hoặc không chắc

**`L3A_MOCK_005`**, không chắc về **bên chịu trách nhiệm**. Lời khách: "item out of stock and I was charged anyway."

- Agent và tool: order-agent (`get_order`: `unavailable`; `get_order_items`: `items: []`), refund-agent
  (`get_refunds`: chưa có lệnh hoàn), payment-agent (`get_payments`: đã thu 245,66 BRL), policy-agent (`refund`).
- Evidence: order `ev_MOCK_YN4wCvWKyMyP1woQHn7YWCsBRKyhArEe`, item `ev_MOCK_SnVgaZiBrO03tzhIbVopIoCmTgzlbxEC`,
  payment `ev_MOCK_21yxs_IOzYVN97DCuiPp6DlNJv9QMduz`, policy `ev_MOCK_1rdn9fdFnPYEzoLwE8jm2M_9i4B0ULXB`.
- Kết luận: `unavailable_order_paid`, confidence 0,95, hoàn 245,66 BRL. Phần này chắc vì policy nói hoàn toàn bộ.
- Chỗ không chắc: hết hàng thường là lỗi seller, nhưng `items: []` nên không biết seller nào, và policy không nói
  ai chịu trách nhiệm. Bài chọn `platform` để không đoán id. Cả 9 case `unavailable_order_paid` đều như vậy nên
  nếu chọn sai thì sai cả 9. Confidence 0,95 chỉ nói về `primary_issue`, không nói về bên chịu trách nhiệm.
- Cách sửa: bổ sung luật trách nhiệm vào policy, hoặc cho phép ghi `seller` với `party_id` rỗng khi đơn hết hàng.

## 4. Giới hạn

Bài là **mô phỏng**. Với mỗi phần, nêu một hệ quả cụ thể cho kết luận của bạn:

| Phần mô phỏng | Hệ quả cho kết luận |
|---|---|
| Dữ liệu theo cấu trúc Olist, có tình huống được tiêm thêm | Các tình huống tiêm thêm khá sạch: ví dụ cả 9 case trừ trùng đều cùng `authorization_id` và đúng cùng số tiền. Luật so khớp chính xác này có thể bỏ sót trừ trùng thật khi cổng thanh toán cấp mã khác nhau, nên 100/100 case verifier PASS không cho biết độ đúng trên dữ liệu vận hành. |
| Lời khiếu nại sinh từ mẫu câu | `claim_topic()` chỉ dùng vài từ khoá tiếng Anh và đủ cho 100 case này. Tin nhắn tiếng Bồ Đào Nha, mơ hồ hoặc nêu hai vấn đề có thể bị giao nhầm agent; chưa đo tỉ lệ nhầm đó. |
| Gateway chạy local, lỗi tiêm ngẫu nhiên theo `--fault-rate` | Lỗi độc lập từng lượt nên gọi lại thường thành công. Sự cố thật hay kéo dài (sập vài phút) sẽ làm cả 3 lượt cùng hỏng, nên `fallback_cases` = 0 ở `fault=0.2` không suy ra được cho sự cố thật. Mỗi mức cũng chỉ chạy 1 lần. |
| Chấm bằng scorer so với đáp án có sẵn | Các lựa chọn policy không nói rõ (bên chịu trách nhiệm, `refund_pending` là `no_action`) có thể khác đáp án dù lập luận được. Điểm scorer đo mức khớp với đáp án, không đo việc khách có hài lòng hay nhân viên có đồng ý không. |

## 5. Ghi nhận hỗ trợ

AI đã dùng (công cụ, cho phần nào), tài liệu đã đọc, người đã trao đổi:

- **AI:** Claude Codeb viết `workflow.py`, `ARCHITECTURE.md`. Không dùng LLM bên trong `solve_case`.
- **Tài liệu:** README, `docs/GUIDE.md`, `docs/mock-server.md`, `docs/resilience.md`, `RUBRIC.md`, `RULES.md` của repo.

## 6. Bonus (nếu làm)

Không làm.
