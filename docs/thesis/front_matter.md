::: {custom-style="Title page"}
UNIVERSITY OF INFORMATION TECHNOLOGY, VNU-HCM

FACULTY OF SOFTWARE ENGINEERING

GRADUATION THESIS

**MULTI-TENANT QUOTA AND RATE LIMITING SERVICE**

Student: Nguyen Trung Kien · Student ID: **[to fill]**

Advisor: **[to fill]**

Ho Chi Minh City, December 2026
:::

```{=openxml}
<w:p><w:r><w:br w:type="page"/></w:r></w:p>
```

# Acknowledgments {.unnumbered}

**[To write in your own words.]** A suggested outline: thank your advisor, **[name]**, for the guidance
on the design and the evaluation; the Faculty of Software Engineering for the training behind this
work; and your family and friends for their support.

# Abstract {.unnumbered}

Companies that sell access to their APIs sell quotas by plan, and every call must be checked
against its customer's plan in real time. The check must be exact, because quotas are billed; fast,
because it sits in front of every call; and shared, because many servers answer for the same
customer. Existing gateways treat quotas as best-effort targets, or give up exactness for speed.

This thesis builds a quota and rate limiting service in C++20, gRPC and Redis Cluster, and splits the
problem in two.
- **Daily quotas** are decided in Redis by atomic Lua scripts. They are exact, deduplicated by request
  id, reset once a day by Redis's clock, and correct under plan changes and three overage policies.
- **Burst limits** are served from leases: tokens an instance takes from Redis in chunks and hands
  out with one atomic operation. Over any window they admit at most N × C beyond an exact limiter, for
  N instances and a chunk cap C, when Redis time advances in line with elapsed time.
- **Around both:** a deny cache answers customers out of quota without Redis, a plan cache is kept
  fresh by Pub/Sub, and each plan has a policy for when Redis fails.
- **For many API owners (merchants):** each merchant's customers are named apart from an API key
  resolved in memory. A management API and a web portal change limits at run time. The quota script keeps
  each month's billable totals in the same atomic step as its decision, and invoices are made from them.
  A merchant's backend capacity is a leased bucket with a reserve for paying customers.

The evaluation used a WSL2 laptop for the correctness and fault experiments, with follow-up
performance tests on clock-checked Ubuntu VMs.
- **Exactness:** quotas were exact in 20 of 20 adversarial runs on four instances, and 22.6 million
  checks matched a reference model.
- **The bound:** the October tests measured 34.7, 189.0 and 381.4 tokens of over-admission against
  bounds of 40, 200 and 400. A later WSL2 clock step showed why the bound depends on Redis time.
- **Speed:** on one Ubuntu VM, median p99 was 0.215 ms at 20,000 leased checks/s and 0.490 ms at
  5,000 full Pay checks/s. Both workloads met the p50 and p99 targets at those rates.
- **Merchant isolation:** nine of nine access and data checks passed. Across five paired flood runs,
  a tenant-wide cap reduced the other tenant's median p99 by 56.1%. One capped run produced nine
  gRPC errors, and a follow-up with 750,000 checks did not reproduce them.
- **Billing:** gateway decisions, Redis counters, usage events and invoice previews reconciled for all
  40 customers in three runs, including two Redis primary failovers. In those two runs, 1,193 requests
  exhausted their retries. Asynchronous replication can still lose an acknowledged update.

The cluster target of 1,000,000 checks per second remains a projection pending separate-host tests
of scaling and the lease bound.

**Keywords:** rate limiting, API quotas, multi-tenancy, Redis Cluster, leases, gRPC, C++.

# Tóm tắt {.unnumbered}

Các công ty bán quyền truy cập API bán hạn mức (quota) theo gói, và mỗi lời gọi phải được kiểm tra với
gói của khách hàng ngay lập tức. Việc kiểm tra phải chính xác vì hạn mức được tính tiền, phải nhanh vì
nó đứng trước mọi lời gọi, và phải dùng chung vì nhiều máy chủ cùng trả lời cho một khách hàng. Các
cổng API hiện có coi hạn mức là mục tiêu gần đúng, hoặc đánh đổi độ chính xác lấy tốc độ.

Khóa luận xây dựng một dịch vụ giới hạn hạn mức và tốc độ bằng C++20, gRPC và Redis Cluster, chia bài
toán làm hai phần.
- **Hạn mức theo ngày** được quyết định trong Redis bằng các script Lua nguyên tử. Hạn mức chính xác,
  không đếm trùng nhờ mã yêu cầu, được đặt lại mỗi ngày một lần theo đồng hồ của Redis, và đúng khi
  khách hàng đổi gói cũng như với ba chính sách vượt hạn mức.
- **Giới hạn tức thời (burst)** được phục vụ từ các "lease": mỗi máy chủ lấy trước từ Redis một phần
  token và cấp phát cục bộ bằng một thao tác nguyên tử. Trong mọi khoảng thời gian, số lời gọi được
  cho qua vượt quá một bộ giới hạn chính xác nhiều nhất là N × C, với N tiến trình và kích thước phần C,
  khi đồng hồ Redis tiến theo thời gian thực.
- **Xung quanh hai phần trên:** bộ nhớ đệm từ chối trả lời khách hàng đã hết hạn mức mà không cần hỏi
  Redis, bộ nhớ đệm gói được cập nhật qua Pub/Sub, và mỗi gói có chính sách riêng khi Redis gặp sự cố.
- **Cho nhiều chủ API (merchant):** khách hàng của mỗi merchant được đặt tên riêng, nhờ khóa API được
  tra cứu ngay trong bộ nhớ. Một API quản trị và một cổng web thay đổi giới hạn khi hệ thống đang chạy.
  Script hạn mức lưu tổng số cần tính tiền của mỗi tháng trong cùng bước nguyên tử với quyết định, và
  hóa đơn được lập từ đó. Năng lực xử lý của backend mỗi merchant là một bucket qua lease, có phần dự
  trữ cho khách hàng trả phí.

Các phép thử độ chính xác và sự cố chạy trên máy tính xách tay dùng WSL2. Các phép đo hiệu năng bổ sung
chạy trên máy ảo Ubuntu đã kiểm tra đồng hồ.
- **Độ chính xác:** hạn mức chính xác trong 20/20 lần chạy với bốn máy chủ, và 22,6 triệu lượt kiểm
  tra khớp với một mô hình tham chiếu.
- **Cận vượt mức:** các phép thử tháng 10 đo được 34,7, 189,0 và 381,4 token so với các cận 40, 200 và
  400. Lần đo sau trên WSL2 cho thấy bước nhảy đồng hồ Redis có thể làm token được nạp sớm.
- **Tốc độ:** trên một máy ảo Ubuntu, trung vị p99 là 0,215 ms ở 20.000 lượt/giây qua lease và
  0,490 ms ở 5.000 lượt/giây với phép kiểm tra đầy đủ gói Pay. Cả hai đạt mục tiêu p50 và p99 tại các
  mức tải đã đo.
- **Cách ly merchant:** đạt 9/9 phép kiểm tra dữ liệu và quyền truy cập. Trong năm cặp thử tải, giới hạn
  tốc độ theo merchant làm giảm trung vị p99 của merchant còn lại 56,1%. Chín lỗi gRPC xảy ra trong
  một lần chạy có áp dụng giới hạn. Lần theo dõi 750.000 lượt sau đó không tái hiện lỗi.
- **Hóa đơn:** quyết định của cổng API, bộ đếm Redis, nhật ký sử dụng và bản xem trước hóa đơn khớp
  cho cả 40 khách hàng trong ba lần thử, gồm hai lần chuyển nút chính Redis. Trong hai lần đó, 1.193
  yêu cầu hết số lần thử lại. Sao chép bất đồng bộ vẫn có thể làm mất cập nhật đã được xác nhận.

Mục tiêu 1.000.000 lượt/giây của cả cụm vẫn là số ngoại suy. Cần thử trên các máy riêng để đo khả năng
mở rộng và kiểm chứng cận lease.

**Từ khóa:** giới hạn tốc độ, hạn mức API, đa khách hàng, Redis Cluster, lease, gRPC, C++.

# Abbreviations {.unnumbered}

| Abbreviation | Meaning |
| --- | --- |
| API | Application Programming Interface |
| ASan, TSan | AddressSanitizer, ThreadSanitizer |
| CAS | compare-and-swap, an atomic CPU instruction |
| gRPC | an RPC framework over HTTP/2, from Google |
| HTTP | Hypertext Transfer Protocol |
| LTO, PGO | link-time optimisation, profile-guided optimisation |
| N × C | instances times chunk cap: the bound on a lease's over-admission |
| p50, p99, p999 | the 50th, 99th and 99.9th percentiles of latency |
| RPC | remote procedure call |
| TTL | time to live (of a cache entry or a Redis key) |
| USL | Universal Scalability Law |
| UTC | Coordinated Universal Time |

```{=openxml}
<w:p><w:r><w:br w:type="page"/></w:r></w:p>
```

::: {custom-style="TOC Heading"}
Contents
:::

```{=openxml}
<w:sdt><w:sdtPr><w:docPartObj><w:docPartGallery w:val="Table of Contents"/><w:docPartUnique/></w:docPartObj></w:sdtPr><w:sdtContent><w:p><w:r><w:fldChar w:fldCharType="begin" w:dirty="true"/><w:instrText xml:space="preserve">TOC \o "1-2" \h \z \u</w:instrText><w:fldChar w:fldCharType="separate"/><w:t>Right-click and choose Update Field to build the contents.</w:t><w:fldChar w:fldCharType="end"/></w:r></w:p></w:sdtContent></w:sdt>
```
