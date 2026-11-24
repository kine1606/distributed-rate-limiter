# Tiến độ khóa luận về giới hạn API

Chúng ta đang hoàn thiện và kiểm chứng một dịch vụ quyết định **mỗi yêu cầu API có được đi tiếp hay phải chờ**. Chức năng chính đã chạy và khóa luận đã có bản thảo sáu chương. Báo cáo giữa kỳ ước tính **70% khối lượng khóa luận đã hoàn thành**. Phần còn lại gồm đo lại trong môi trường ổn định, kiểm tra kỹ hơn khi Redis gặp sự cố, cải thiện độ trễ và hoàn thiện hồ sơ bảo vệ. [Báo cáo giữa kỳ](Bao%20cao%20giua%20ky%20KLTN%20-%202%20trang.docx)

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
| Thông lượng và độ trễ | Kiểm tra đầy đủ theo khách hàng ở tải 5.000 lượt/giây có độ trễ trung vị (p50) là 0,94 ms. Mốc 1.000.000 lượt kiểm tra/giây của cả cụm là số ngoại suy. | Đo trên nhiều máy và đánh giá cách giảm số lần gọi Redis để tiến gần mục tiêu p50 dưới 0,50 ms. [Kết quả đo độ trễ](thesis/evidence/open_loop_2026-10-24.md) · [Mô hình công suất](DESIGN.md#9-capacity-math-for-1m-checkss-week-2-estimate-week-8-final) |
| Sự cố Redis và hóa đơn | Hóa đơn khớp bộ đếm trong ba lần thử, gồm hai lần tắt nút Redis chính. Tùy gói, khi Redis gián đoạn, dịch vụ có thể từ chối hoặc cho qua và đánh dấu lượt đó là chưa xác minh. | Lặp lại việc chuyển nút chính dưới tải, rồi đối chiếu nhật ký sử dụng, bộ đếm và hóa đơn để phát hiện lượt bị thiếu. [Kết quả thử nghiệm hóa đơn](thesis/evidence/p4_merchants_2026-10-28.md) · [Giới hạn đã biết](thesis/ch6_conclusion.md#62-limitations) |
| Hồ sơ khóa luận | Đã có bản thảo sáu chương, kịch bản demo và bộ câu hỏi bảo vệ. | Áp dụng mẫu của khoa, cập nhật theo góp ý của giảng viên hướng dẫn và diễn tập bảo vệ. [Bản thảo](thesis/thesis.docx) · [Kế hoạch hoàn thiện](ROADMAP.md#week-9-dec-7-to-15-review-and-delivery) |

## Việc nên làm tiếp

**Bắt đầu bằng việc kiểm tra đồng hồ môi trường đo.** Trong lần đo lại ngày 01/11/2026, đồng hồ Redis trên WSL2 nhảy tới 3,7 giây về phía trước. Điều này làm token được nạp sớm và khiến một số phép thử vượt cận đã tính cho lease. Khi đồng hồ ổn định, chạy lại phép thử lease và đo độ trễ để có số liệu làm mốc. [Ghi nhận lần đo lại](thesis/evidence/remeasure_2026-11-01.md)

Sau đó, chạy thử tải và chuyển nút chính trên môi trường tách riêng máy phát tải, dịch vụ giới hạn và Redis khi có hạ tầng. Dùng kết quả đo lại để đánh giá thay đổi về độ trễ. Trong lúc chuẩn bị môi trường, có thể hoàn thiện bản thảo theo mẫu khoa và tập demo. [Kế hoạch đánh giá](EVALUATION.md) · [Bộ câu hỏi diễn tập](thesis/mock_defense.md)
