# Tiến độ khóa luận về giới hạn API

Chúng ta đang hoàn thiện và kiểm chứng một dịch vụ quyết định **mỗi yêu cầu API có được đi tiếp hay phải chờ**. Chức năng chính đã chạy, khóa luận đã có bản thảo sáu chương và phép đo P0 đã hoàn tất trên máy ảo Ubuntu có đồng hồ ổn định. Báo cáo giữa kỳ ước tính **75% khối lượng khóa luận đã hoàn thành**. Phần còn lại gồm kiểm chứng cận lease trên nhiều máy, đối soát khi Redis gặp sự cố, theo dõi lỗi gRPC gián đoạn và hoàn thiện hồ sơ bảo vệ. [Báo cáo giữa kỳ](Bao%20cao%20giua%20ky%20KLTN%20-%202%20trang.docx)

## Một yêu cầu API đi qua hệ thống như thế nào

Ví dụ, khách hàng có thể được dùng **200 lượt mỗi ngày** và được gửi tối đa **5 lượt liên tiếp** khi bộ đếm tốc độ đang đầy. Hạn mức ngày (*quota*) kiểm soát tổng lượt sử dụng. Giới hạn tốc độ (*rate limit*) kiểm soát số lượt dồn vào một khoảng thời gian ngắn. Khi hai đơn vị cung cấp API cùng dùng dịch vụ, mỗi đơn vị có bộ đếm và cấu hình riêng cho khách hàng của mình.

```mermaid
flowchart LR
    A["Ứng dụng khách"] --> B["Cổng API"]
    B -->|gRPC Check| C["Dịch vụ giới hạn"]
    C <-->|"Hạn mức và cấp token theo lô"| D[(Redis Cluster)]
    C -->|"Quyết định"| B
    B -->|"Cho qua"| E["API đích"]
    B -->|Vượt giới hạn| F[HTTP 429]
```

Dịch vụ dùng Lua để kiểm tra và cập nhật hạn mức cùng lúc trong Redis. Mã yêu cầu giúp nhận ra lượt gửi lại để tránh tính trùng. Với các luật tốc độ phù hợp, mỗi tiến trình có thể lấy trước một lô token từ Redis (*lease*) và dùng dần trong bộ nhớ. Cách này giảm số lần gọi Redis. Qua cổng quản trị, đơn vị cung cấp API có thể đổi gói, theo dõi mức sử dụng và xem hóa đơn dựa trên số lượt đã ghi nhận trong môi trường thử nghiệm. [Thiết kế](DESIGN.md) · [Kết luận khóa luận](thesis/ch6_conclusion.md)

## Kết quả đã có và phần cần kiểm chứng

| Hạng mục | Kết quả hiện có | Việc còn lại |
| --- | --- | --- |
| Hạn mức và yêu cầu gửi lại | Hạn mức đúng trong 20/20 lần thử cục bộ trên bốn tiến trình. Phép thử kiểm tra 9.608 yêu cầu gửi lặp và ghi nhận 0 lượt tính trùng. | Lặp lại phép thử khi các tiến trình chạy trên những máy riêng. [Kết quả kiểm thử hạn mức](thesis/evidence/quota_accuracy_2026-10-22.md) |
| Thông lượng và độ trễ | Trên máy ảo Ubuntu, kiểm tra đầy đủ gói Pay đạt 5.000 lượt/giây, p50 0,332 ms và p99 0,490 ms. Mốc 1.000.000 lượt kiểm tra/giây của cả cụm là số ngoại suy. | Tách bộ phát tải, dịch vụ giới hạn và Redis để đo khi mở rộng và kiểm chứng cận vượt mức của lease. [Kết quả P0](thesis/evidence/stable_linux_2026-11-24.md#p0-open-loop-baseline) · [Mô hình công suất](DESIGN.md#9-capacity-math-for-1m-checkss-week-2-estimate-week-8-final) |
| Cách ly dưới tải và lỗi gRPC | Trong năm cặp thử trên một máy ảo Ubuntu, trần tốc độ làm giảm p99 của tenant B 56,1%. Chín lỗi `UNAVAILABLE` tập trung trong một lần chạy có trần, trên tổng 250.000 lượt của B. Trên một máy ảo Ubuntu khác, B hoàn thành 750.000 lượt qua 15 lần chạy có trần, với 0 lỗi gRPC. | Tiếp tục bật ghi lỗi gRPC và thu nhật ký của dịch vụ giới hạn, Redis để truy nguyên nếu lỗi tái diễn. [Phép thử có trần và lần chạy chẩn đoán](thesis/evidence/stable_linux_2026-11-24.md#paired-tenant-flood) |
| Sự cố Redis và hóa đơn | Ngày 24/11, quyết định của cổng API, bộ đếm, nhật ký sử dụng và bản xem trước hóa đơn khớp cho cả 40 khách hàng trong ba lần thử, gồm hai lần chuyển nút chính. Trong hai lần có sự cố, 1.193 yêu cầu hết số lần thử lại. | Lặp lại phép thử khi có độ trễ sao chép đo được để kiểm tra khả năng mất cập nhật đã được xác nhận. [Kết quả đối soát](thesis/evidence/billing_failover_2026-11-24.md#results) · [Giới hạn đã biết](thesis/ch6_conclusion.md#62-limitations) |
| Hồ sơ khóa luận | Đã có bản hoàn chỉnh theo mẫu của trường (28/12/2026), kịch bản demo, slide và bộ câu hỏi bảo vệ. | Gửi giảng viên hướng dẫn, sửa theo góp ý, nộp trước ngày 05/01/2027 và diễn tập bảo vệ. [Bản PDF](thesis/thesis.pdf) · [Kế hoạch hoàn thiện](ROADMAP.md#week-9-dec-7-to-15-review-and-delivery) |

## Số liệu đánh giá hiệu năng

### Thông lượng, độ trễ, lỗi và thời lượng

Ngày 24/11/2026, phép đo P0 chạy trên một máy ảo Ubuntu có đồng hồ ổn định, với năm lần lặp cho mỗi kịch bản, 10 giây khởi động và 30 giây đo mỗi lần. Luật dùng lease đạt **20.000 lượt/giây** với p50 **0,140 ms** và p99 **0,215 ms**. Kiểm tra đầy đủ gói Pay đạt **5.000 lượt/giây** với p50 **0,332 ms** và p99 **0,490 ms**. Tổng cộng 3.750.000 lượt được xử lý, với 0 lỗi gRPC và 0 lượt chưa xác minh. [Kết quả P0](thesis/evidence/stable_linux_2026-11-24.md#p0-open-loop-baseline)

Phép đo ngày 24/10/2026 gửi yêu cầu theo tốc độ cố định (*open-loop*) tới một tiến trình limiter và cụm Redis trên cùng một laptop. Mỗi mức tải chạy ba lần. Mỗi lần có **2 giây khởi động và 15 giây đo**. Thông lượng thực tế bằng số lượt nhận được phản hồi gRPC `OK` chia cho 15 giây. Phản hồi từ chối theo hạn mức vẫn được tính là một lượt kiểm tra đã xử lý. [Phép đo open-loop](thesis/evidence/open_loop_2026-10-24.md)

| Luật | Tải gửi (check/giây) | Thông lượng thực tế (check/giây) | Phản hồi mỗi lần đo | p50 | p99 trung vị (khoảng qua ba lần đo) |
| --- | ---: | ---: | ---: | ---: | ---: |
| Giới hạn tốc độ dùng lease | 10.000 | 10.000 | 150.000 | 0,21 ms | 0,58 ms (0,54–1,12 ms) |
| Giới hạn tốc độ dùng lease | 20.000 | 20.000 | 300.000 | 0,43 ms | 1,45 ms (1,27–1,65 ms) |
| Giới hạn tốc độ dùng lease | 30.000 | 30.000 | 450.000 | 0,86 ms | 2,54 ms (1,72–5,31 ms) |
| Kiểm tra đầy đủ cho khách hàng Pay | 5.000 | 5.000 | 75.000 | 0,94 ms | 1,88 ms (1,72–7,19 ms) |

Tính cả bảy mức tải trong phép đo gốc, **21 lần chạy cho tổng cộng 6.075.000 phản hồi và 0 lỗi gRPC (0%)**. Có 0 lỗi quá hạn (`DEADLINE_EXCEEDED`), 0 lượt bị bỏ qua và 0 lượt chưa có phản hồi khi kết thúc thu thập. Tại 20.000 check/giây, luật dùng lease đạt cả hai mục tiêu p50 dưới 0,50 ms và p99 dưới 2 ms. Ở 30.000 check/giây, thông lượng vẫn theo kịp tải gửi nhưng độ trễ vượt cả hai mục tiêu. [Phép đo open-loop](thesis/evidence/open_loop_2026-10-24.md)

### CPU và bộ nhớ

- **CPU.** Trong phép đo gửi lượt mới khi lượt trước hoàn thành (*closed-loop*), một tiến trình limiter xử lý **75.652 check/giây** với mức sử dụng khoảng **3,5 lõi logic**. Bộ phát tải dùng khoảng 4,0 lõi logic. Số liệu là trung vị của ba lần chạy, mỗi lần đo 12 giây sau 3 giây khởi động. [Phép đo thông lượng và CPU](thesis/evidence/ceiling_and_envoy_2026-10-19.md)
- **Bộ nhớ.** Trong phép thử 10.000 tenant với tổng cộng 1.000.000 khách hàng, một tiến trình limiter dùng khoảng **118 MiB RAM thường trú (RSS)** sau khi chạy tải. Redis báo **298,1 MB** bộ nhớ đang sử dụng trên cả ba nút chính. Phép đo đạt trung vị 25.749 check/giây trong 12 giây sau 3 giây khởi động. [Phép thử quy mô tenant](thesis/evidence/p4_merchants_2026-10-28.md#7-many-merchants-and-the-cost-of-tenancy)

CPU và bộ nhớ ở trên đến từ hai phép thử riêng. Bảng P0 trên Ubuntu ghi CPU và RSS của limiter và Redis trong cùng cửa sổ đo độ trễ. [Số liệu tài nguyên P0](thesis/evidence/stable_linux_2026-11-24.md#p0-open-loop-baseline)

### Độ chính xác hạn mức và cách ly tenant

- **Độ chính xác hạn mức.** Trong **20/20 lần thử trên bốn tiến trình**, số lượt được cho qua, bộ đếm Redis và nhật ký sử dụng cùng khớp mức cho phép. Gói Free cho qua đúng **200 lượt**. Gói Pay cho qua đúng **2.200 lượt**, gồm 2.000 lượt theo gói và 200 lượt ân hạn. Phép thử gửi lặp 9.608 yêu cầu và ghi nhận **0 lượt tính trùng**. [Phép thử hạn mức](thesis/evidence/quota_accuracy_2026-10-22.md)
- **Cách ly dữ liệu.** Đạt **9/9 kiểm tra** với hai tenant có khách hàng trùng mã. Hạn mức và số lượt sử dụng vẫn được tính riêng. Khóa quản trị của tenant A nhận `404` khi đọc hoặc sửa khách hàng của tenant B. Khi cố tình cho hai tenant dùng chung không gian tên, 4/9 kiểm tra thất bại. [Phép thử cách ly dữ liệu](thesis/evidence/p4_merchants_2026-10-28.md#1-isolation-g10)
- **Cách ly khi một tenant gửi tải lớn.** Trên máy ảo Ubuntu, tenant A gửi 20.000 lượt/giây và tenant B gửi 5.000 lượt/giây. Trong cả năm cặp thử, áp dụng trần 100 lượt/giây cho A làm giảm p99 của B. Trung vị p99 giảm từ **1,961 xuống 0,861 ms (56,1%)** và số lệnh Redis giảm **65,8%**. Phép đo chẩn đoán trên máy ảo khác ghi nhận 0 lỗi qua 750.000 lượt của B. Nguyên nhân của chín lỗi gRPC trong một lần chạy ban đầu chưa được xác định. [Phép thử ghép cặp và chẩn đoán](thesis/evidence/stable_linux_2026-11-24.md#paired-tenant-flood)

## Việc nên làm tiếp

**Kiểm chứng cận lease trên nhiều máy có đồng hồ ổn định.** Trong lần đo lại ngày 01/11/2026, đồng hồ Redis trên WSL2 nhảy tới 3,7 giây về phía trước, làm token được nạp sớm. Kiểm tra đồng hồ trước khi lặp phép thử với các thành phần chạy riêng. [Ghi nhận lần đo lại](thesis/evidence/remeasure_2026-11-01.md)

**Theo dõi lỗi gián đoạn và đối soát hóa đơn.** Dùng chế độ `capped-trace` để lưu thời điểm và chi tiết lỗi gRPC, nhật ký dịch vụ và trạng thái Redis trong lần kiểm chứng tiếp theo. Khi thử chuyển nút chính có độ trễ sao chép, dùng mã yêu cầu để đối chiếu quyết định và nhật ký sử dụng, sau đó so với bộ đếm và hóa đơn. [Các phép kiểm chứng còn lại](EVALUATION.md#pending-validation)

Gửi bản thảo cho giảng viên hướng dẫn, sửa theo góp ý, nộp trước ngày 05/01/2027 và diễn tập bảo vệ. [Bộ câu hỏi diễn tập](thesis/mock_defense.md)
