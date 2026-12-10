# Báo cáo Day 24 · Track 3 · Nguyen Bao Duy · 2A202603890

Fork: https://github.com/baoduy2048/K5-L3B-Track3-Day24-NguyenBaoDuy-2A202603890-MCP-A2A-AI-Gateway

## 0. Dự đoán (viết và commit TRƯỚC khi chạy thí nghiệm)

Commit dự đoán: <điền mã commit>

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

<điền đối chiếu>

## 1. Thí nghiệm độ bền

Số lấy từ `results/runs.csv` (cột `note`, `requests`, `server_calls`, `retries`, `failures`,
`fallback_cases`).

| `note` | `workflow_sha` | `requests` | `server_calls` | `retries` | `failures` | `fallback_cases` |
|---|---|---|---|---|---|---|
| `fault=0` | <điền> | <điền> | <điền> | <điền> | <điền> | <điền> |
| `fault=0.05` | <điền> | <điền> | <điền> | <điền> | <điền> | <điền> |
| `fault=0.2` | <điền> | <điền> | <điền> | <điền> | <điền> | <điền> |

Giải thích bằng số (nêu metric và điều kiện cho mọi so sánh):

- Retry che được lỗi tới mức `fault` nào? <điền>
- Vì sao `server_calls` lớn hơn `requests` khi có lỗi, và lớn hơn bao nhiêu? <điền>
- Case nào bị fallback ở `fault=0.2`, và điều đó ảnh hưởng gì tới kết luận của case? <điền>

## 2. Naive so với resilient (`day24 simulate`)

<điền bảng kết quả `day24 simulate`>

Một kịch bản naive crash hoặc gọi trùng, và cơ chế nào trong `resilience.py` sửa nó: <điền>

## 3. Phân tích 3 case

Mỗi case: lời khách nói gì, agent nào gọi tool nào, `evidence_ref` nào, kết luận và confidence.

### 3.1 Một case `insufficient_evidence`

<điền case_id và phân tích>

### 3.2 Một case có `data_conflicts`

<điền case_id và phân tích>

### 3.3 Một case bạn làm sai hoặc không chắc

<điền case_id, vì sao sai hoặc không chắc, sẽ sửa thế nào>

## 4. Giới hạn

Bài là **mô phỏng**. Với mỗi phần, nêu một hệ quả cụ thể cho kết luận của bạn:

| Phần mô phỏng | Hệ quả cho kết luận |
|---|---|
| Dữ liệu theo cấu trúc Olist, có tình huống được tiêm thêm | <điền> |
| Lời khiếu nại sinh từ mẫu câu | <điền> |
| Gateway chạy local, lỗi tiêm ngẫu nhiên theo `--fault-rate` | <điền> |
| Chấm bằng scorer so với đáp án có sẵn | <điền> |

## 5. Ghi nhận hỗ trợ

AI đã dùng (công cụ, cho phần nào), tài liệu đã đọc, người đã trao đổi:

<điền>

## 6. Bonus (nếu làm)

<điền: bài nào, thư mục `advanced/...`, cách chạy, ảnh chụp hoặc GIF, test>
