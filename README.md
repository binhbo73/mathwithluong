# Học toán cùng anh Lương

Kế hoạch triển khai từ bản thiết kế đính kèm. Mỗi bước có tiêu chí nghiệm thu riêng. Khi kiểm tra, ghi lệnh, kết quả và lỗi còn mở cạnh bước tương ứng. Dùng dữ liệu giả lập cho kiểm thử tự động.

| Bước | Việc thực hiện theo thứ tự | Kiểm tra trước khi đóng bước |
| --- | --- | --- |
| 1. Nền tảng | Tạo Next.js/TypeScript và FastAPI, cấu hình môi trường mẫu, kết nối PostgreSQL và migration Alembic, tạo CI | Cài sạch, build web, gọi health API, chạy migration trên database rỗng và chạy bộ kiểm thử |
| 2. Lớp và bộ đề | Tích hợp Supabase Auth, xác thực JWT, phân quyền giáo viên/học sinh, bật RLS, tạo lớp và mã tham gia, quản lý chủ đề và bộ đề | Giáo viên chỉ quản lý lớp mình, học sinh chỉ vào lớp bằng mã hợp lệ, kiểm tra truy cập chéo lớp ở cả API và database |
| 3. Bài giao và barem | Tạo bài nháp, thêm câu và điểm, xây trình sửa barem, kiểm tra tổng điểm từng câu, đóng băng câu hỏi và barem khi phát hành | Từ chối tổng sai hoặc mục trùng, hai yêu cầu phát hành đồng thời tạo dữ liệu nhất quán, bài đã nộp giữ snapshot cũ |
| 4. Nộp bài | Tạo lượt nộp theo chính sách, upload ảnh/PDF qua signed URL R2, xác thực kích thước và loại tệp, băm tệp, ghi job bền vững và xử lý qua Redis/Celery | Retry khi mất mạng giữ cùng lượt nộp, hạn nộp chính xác tại biên, URL hết hạn và tệp sai bị từ chối, lỗi worker giữ được bài |
| 5. OCR và điểm | Chuẩn hóa ảnh/trang, định tuyến OCR, ánh xạ câu và evidence, tính điểm theo snapshot, ghi phiên bản model/prompt và input hash, chuyển ca thiếu tin cậy sang duyệt | Ảnh xoay và trùng trang, cảnh báo thiếu trang theo dữ liệu có sẵn, provider timeout, đầu ra sai schema và chỉ dẫn trong ảnh, điểm lặp lại khi evidence giữ nguyên |
| 6. Duyệt và học lại | Hàng đợi giáo viên, ảnh bài và vùng đánh dấu, xác nhận/sửa điểm có lý do và audit, giao diện học sinh, tài liệu theo mã lỗi, Stream có playback ký số | Giáo viên duyệt và học sinh thấy đúng kết quả, truy lại lý do sửa, video lớp riêng tư yêu cầu quyền, dùng được bằng bàn phím và trên mobile |
| 7. Thí điểm | Xác lập chính sách lưu/xóa và export, cấu hình môi trường thật và theo dõi lỗi, tải thử luồng camera → upload → kết quả, đánh giá tập bài chấm chuẩn | Đo độ chính xác công thức và phân câu, precision/recall barem, sai số điểm, false-pass, false-fail và tỷ lệ duyệt. Đối chiếu với ngưỡng do giáo viên thống nhất trước khi mở thí điểm |

Các bước 1–4 có thể triển khai với tài khoản và dữ liệu kiểm thử. Kiểm tra tích hợp thật cần môi trường Supabase, Cloudflare và Redis, tài khoản OCR được phép dùng cho dự án, cùng bộ bài chuẩn do giáo viên gán nhãn. Chỉ đưa dữ liệu học sinh thật vào hệ thống sau khi cấu hình quyền truy cập và quy trình xử lý dữ liệu đã được xác nhận.

## Chạy và kiểm tra cục bộ

### Bản web đầu tiên trên Vercel

1. Import kho GitHub vào Vercel. Chọn **Root Directory** là `apps/web` và **Application Preset** là **Next.js**. Dùng nhánh `main`, Node.js 24.x và các thiết lập build mặc định. [Cấu hình dự án trong monorepo](https://vercel.com/docs/monorepos).
2. Có thể bấm **Deploy** ngay để xem trang web. Để mở đăng nhập và nộp bài, triển khai FastAPI trước rồi đặt ba biến môi trường trên Vercel.

| Biến | Giá trị |
| --- | --- |
| `API_ORIGIN` | URL HTTPS của FastAPI, ví dụ `https://api.example.com` |
| `NEXT_PUBLIC_SUPABASE_URL` | URL dự án Supabase dùng để đăng nhập |
| `NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY` | Publishable key của cùng dự án Supabase |

3. Chọn môi trường **Production** cho ba biến và redeploy. Mở trang chủ rồi kiểm tra `/api/backend/health` trả `{"status":"ok"}` trước khi thử đăng nhập tại `/lop-hoc`. Triển khai FastAPI, PostgreSQL và Redis/Celery theo mục thí điểm bên dưới. Các khóa máy chủ được đặt trong môi trường của API và worker. [Biến môi trường Vercel](https://vercel.com/docs/environment-variables).

### Chạy trên máy

Từ thư mục gốc, chạy API bằng Python 3.12. Mở `http://127.0.0.1:8000/health` để kiểm tra.

```powershell
python -m pip install -r apps/api/requirements-dev.txt
python -m uvicorn apps.api.main:app --reload
```

Trong cửa sổ khác, chạy web bằng Node.js 24. Mở `http://localhost:3000`.

```powershell
Set-Location apps/web
npm ci
npm run dev
```

Từ thư mục gốc, chạy kiểm thử và migration với cơ sở dữ liệu cục bộ. Thay `DATABASE_URL` bằng chuỗi kết nối PostgreSQL của môi trường kiểm thử khi cần.

```powershell
python -m unittest discover -s tests -v
$env:DATABASE_URL = "sqlite:///migration-check.sqlite3"
python -m alembic -c apps/api/alembic.ini upgrade head
```

### Đăng nhập và lớp học

1. Cài thông tin của dự án Supabase vào môi trường chạy API theo [mẫu API](apps/api/.env.example). `DATABASE_URL` là chuỗi kết nối PostgreSQL dành cho máy chủ. Chạy `python -m alembic -c apps/api/alembic.ini upgrade head` với cùng kết nối trước khi khởi động API.
2. Sao chép [mẫu web](apps/web/.env.example) thành `apps/web/.env.local` và điền URL Supabase, publishable key và địa chỉ API. Dùng publishable key ở cả hai mẫu. Giữ thông tin kết nối PostgreSQL ở máy chủ.
3. Tạo hai tài khoản thử trong Supabase Auth với email và mật khẩu. Trên công cụ quản trị tin cậy, đặt `app_metadata.math_role` thành `teacher` cho tài khoản giáo viên, giữ các trường metadata khác khi cập nhật. Tài khoản thường mặc định là học sinh. [Hướng dẫn Supabase về metadata tài khoản](https://supabase.com/docs/guides/auth/managing-user-data).
4. Chạy web và mở `/lop-hoc`. Đăng nhập giáo viên, tạo lớp, sao chép mã rồi đăng nhập học sinh để tham gia. Với giáo viên, có thể thêm chủ đề và tạo bộ đề gồm nhiều câu, đáp án và điểm tối đa.

FastAPI xác minh bearer token qua Supabase Auth và đọc vai trò từ `app_metadata`. API kiểm tra quyền sở hữu lớp, thành viên và bộ đề. Các bảng dùng RLS để chặn truy cập trực tiếp qua vai trò trình duyệt, còn API kết nối cơ sở dữ liệu bằng quyền máy chủ. Phiên web nằm trong bộ nhớ tab, nên tải lại trang sẽ yêu cầu đăng nhập lại.

### Nghiệm thu bài giao và barem

1. Chạy migration đến `0003_assignments` bằng lệnh `python -m alembic -c apps/api/alembic.ini upgrade head`.
2. Trong `/lop-hoc`, đăng nhập giáo viên, chọn **Tạo bài giao**, chọn lớp và đặt giờ mở, hạn nộp, điểm đạt và số lượt nộp. Thêm câu từ bộ đề của anh và nhập tiêu chí, điểm, điều kiện bắt buộc cho từng mục.
3. Lưu một bản nháp có tổng điểm sai và kiểm tra thông báo ngay dưới trình sửa. Sửa cho tổng điểm từng câu đúng, lưu rồi mở **Thử tính điểm từ các mục đạt** để tự đánh dấu evidence giả lập và đối chiếu điểm.
4. Phát hành phiên bản 1, sửa tiêu chí, lưu rồi phát hành phiên bản 2. Mở **Lịch sử barem** để đối chiếu nội dung hai phiên bản. Lớp, lịch, số lượt nộp và danh sách câu được cố định từ lần phát hành đầu. Phiên bản sau có thể đổi barem và điểm đạt.
5. Đăng nhập tài khoản học sinh thuộc lớp. Khi bài đã mở, mục **Bài giao** hiển thị đề, số lượt và hạn nộp. Thử với tài khoản ngoài lớp để kiểm tra quyền.

Bước 3 lưu bản sao đầy đủ của câu hỏi, đáp án và barem kèm UUID phiên bản. Tính thử trong trình sửa dùng các mục được đánh dấu thủ công. Ghi chú chấm dạng văn bản dành cho giáo viên đọc. Quy tắc trừ và giới hạn điểm phải được nhập trong phần quy tắc điểm của từng câu.

### Nghiệm thu nộp bài và hàng đợi

Chạy migration đến `0004_submissions`. Khi thử trên máy, cấu hình kho tệp trước khi khởi động API. Thư mục dưới đây nằm ngoài danh sách tệp Git.

```powershell
$env:SUBMISSION_STORAGE = "local"
$env:SUBMISSION_LOCAL_DIRECTORY = ".submission-data"
$env:SUBMISSION_SIGNING_SECRET = python -c "import secrets; print(secrets.token_hex(32))"
python -m alembic -c apps/api/alembic.ini upgrade head
python -m uvicorn apps.api.main:app --reload
```

1. Từ tài khoản học sinh, mở bài giao đã đến giờ mở trong `/lop-hoc`. Chụp ảnh hoặc chọn JPEG, PNG và PDF. Xem trước, đổi thứ tự trang theo thứ tự tệp và bấm **Gửi bài**. Giới hạn là 10 MiB mỗi tệp, 10 tệp, 40 MiB và 30 trang mỗi bài.
2. Ngắt mạng giữa hai tệp rồi bấm **Gửi bài** lại. Kiểm tra các tệp đã tải thành công được giữ trong phiên trình duyệt và chỉ có một lượt nộp. Nếu tải lại trang, lượt nháp vẫn có thể mở lại bằng cách chọn lại tệp.
3. Xác nhận trạng thái **Đã nộp, đang chờ chuyển chấm** và số phiên bản barem. Phiên bản được gắn khi tạo lượt nộp. API kiểm tra lại hạn nộp khi gửi và giữ nguyên barem nếu giáo viên phát hành phiên bản mới trong lúc học sinh đang tải bài.
4. Với PostgreSQL và Redis đã cấu hình, đặt `CELERY_BROKER_URL` và chạy `python -m workers.grading.dispatch` trong tiến trình riêng. Trạng thái đổi sau khi broker nhận tác vụ. Khi broker lỗi, tác vụ trong PostgreSQL được thử lại theo khoảng chờ tăng dần. Worker bước 5 nhận tác vụ `grading.process_submission` từ queue `grading` và dùng UUID lượt nộp để tránh xử lý lặp.

Để dùng R2, đặt `SUBMISSION_STORAGE=r2` và điền thông tin bucket riêng tư theo [mẫu API](apps/api/.env.example). Áp dụng CORS cho origin của web, phương thức `PUT` và các header `Content-Type`, `Content-Length`. URL tải lên hết hạn sau 5 phút. Đặt lifecycle cho tiền tố `staging/` để thu hồi tệp tải dở. Worker đọc bản tệp đã xác thực ở `sealed/`. [Cấu hình URL ký số của Cloudflare R2](https://developers.cloudflare.com/r2/api/s3/presigned-urls/).

Có thể đặt `CLAMAV_HOST` và `CLAMAV_PORT` để quét trước khi phân tích nội dung. Khi dịch vụ quét đã cấu hình trả lỗi, lượt nộp giữ ở trạng thái nháp để gửi lại. Ảnh được xoay theo EXIF rồi lưu lại với metadata đã loại bỏ. [Giao thức ClamAV](https://docs.clamav.net/manual/Usage/ClamdProtocol.html).

### Nghiệm thu đọc bài và tính điểm

1. Cài lại thư viện Python theo `apps/api/requirements-dev.txt` và chạy `python -m alembic -c apps/api/alembic.ini upgrade head` để áp dụng `0005_grading`.
2. Dùng một bài thử đã loại thông tin nhận dạng. Khi thử Gemini thật, đặt `GRADING_EXTERNAL_OCR=gemini`, `GEMINI_API_KEY` và `GEMINI_MODEL` trong môi trường của worker. Có thể đặt thêm `GEMINI_FALLBACK_MODEL` để thử lại trường hợp không đủ bằng chứng. Chỉ gửi bài thật từ dự án Gemini được phép xử lý dữ liệu học sinh. `GRADING_REDACT_TOP_FRACTION` cắt phần đầu ảnh theo tỷ lệ 0–0,25 và mặc định là 0. Phải xem lại ảnh thử sau khi cắt để xác nhận nội dung cần giữ. [Tài liệu Structured Outputs của Gemini](https://aistudio.google.com/docs/structured-output).
3. Chạy bộ gửi và worker với cùng `DATABASE_URL`, `CELERY_BROKER_URL` và cấu hình kho bài nộp. Trên Windows hoặc để thử tuần tự, chạy hai lệnh trong hai cửa sổ.

```powershell
python -m workers.grading.dispatch
python -m celery -A workers.grading.worker:app worker -Q grading --pool=solo --loglevel=INFO
```

4. Nộp một bài thử rồi cập nhật trạng thái trong `/lop-hoc`. Điểm đủ tin cậy xuất hiện với nhãn **Điểm tạm tính**. Bài cần xác nhận hiện **Đang chờ giáo viên duyệt**. Giáo viên sở hữu lớp có thể kiểm tra bài trong mục **Duyệt bài**.
5. Đối chiếu điểm với barem đã gắn. Hệ thống cộng điểm các mục đạt, trừ các khoản áp dụng, lấy mức giới hạn thấp nhất và chặn điểm dưới 0. Mục bắt buộc, ngưỡng 0,85 và biên ±0,10 điểm quanh điểm đạt dùng chung với bộ tính thử. Cảnh báo trang trùng, OCR không thống nhất hoặc dấu hiệu thiếu trang chuyển kết quả sang duyệt.

Worker tách PDF thành ảnh và giữ số trang gốc. Vùng đánh dấu được quy đổi về ảnh trước khi cắt. Hồ sơ chấm lưu UUID barem, model, phiên bản prompt/tiền xử lý/bộ tính điểm, hash ảnh đầu vào và token mà nhà cung cấp trả về. Lỗi dịch vụ tạm thời được thử lại tối đa ba lần. Bài thiếu cấu hình OCR hoặc hết lượt thử chuyển sang trạng thái duyệt để giữ nguyên bài đã nộp. Độ chính xác trên chữ viết tay thật cần được đo với tập bài chuẩn ở bước 7.

### Nghiệm thu duyệt điểm và học lại

1. Chạy `python -m alembic -c apps/api/alembic.ini upgrade head` để áp dụng `0006_review`. Mở `/lop-hoc` bằng tài khoản giáo viên và chọn bài trong mục **Duyệt bài**. Danh sách ưu tiên bài được worker đưa sang duyệt, sau đó là bài có điểm tạm tính.
2. Dùng **Trang trước**, **Trang sau** hoặc nút **Xem bằng chứng** để đối chiếu ảnh bài. Nhập điểm từng câu, chọn lỗi cần ôn và nhập lý do. Nếu barem có mục bắt buộc, xác nhận kết luận về điều kiện này. Bấm **Duyệt và công bố điểm**.
3. Mở **Lịch sử duyệt điểm** để đối chiếu điểm trước, điểm sau và lý do. Nếu cần sửa lại, mở danh sách **Đã duyệt** và lưu một lần duyệt mới. Mỗi lần ghi một mục riêng với người duyệt và thời gian. Bản chấm tự động và bằng chứng gốc vẫn được lưu riêng.
4. Trong **Tài liệu học lại**, thêm liên kết HTTPS hoặc video cho lớp và chủ đề của câu hỏi. Gắn mã lỗi để ưu tiên tài liệu khớp lỗi đã chọn khi duyệt. Tài liệu chung của chủ đề cũng được gợi ý nếu câu mất điểm hoặc giáo viên gắn mã lỗi.
5. Đăng nhập học sinh, mở lượt nộp và chọn **Xem điểm**. Xác nhận điểm đã duyệt và gợi ý của đúng lớp. Với video, ứng dụng dùng mã video đã tải lên Cloudflare Stream. Bật **Require signed URLs** cho video và cấu hình `STREAM_ACCOUNT_ID`, `STREAM_API_TOKEN`, `STREAM_CUSTOMER_CODE` trên API. Sau khi kiểm tra quyền lớp, API cấp liên kết phát có hiệu lực một giờ và mở tại mốc đã chọn. [Bảo vệ video bằng URL ký số](https://developers.cloudflare.com/stream/viewing-videos/securing-your-stream/), [tùy chọn phát của Stream Player](https://developers.cloudflare.com/stream/viewing-videos/using-the-stream-player/).

### Chuẩn bị và nghiệm thu thí điểm

#### Môi trường và giám sát

1. Chuẩn bị một dự án Supabase và bucket R2 dành riêng cho thử nghiệm. Cấu hình tài khoản giáo viên/học sinh thử, CORS của kho tệp và vòng đời của tiền tố `staging/`. Dùng video Stream riêng tư nếu thí điểm tính năng video. Duyệt việc xử lý dữ liệu với nhà cung cấp trước khi bật Gemini cho bài thật.
2. Tạo ba tệp cục bộ `deploy/.env.pilot.api`, `deploy/.env.pilot.worker` và `deploy/.env.pilot.dispatch` dựa trên [mẫu API](apps/api/.env.example). Cả ba dùng cùng `DATABASE_URL`. API cần Supabase Auth, kho tệp và Stream nếu bật. Worker cần kho tệp và cấu hình OCR. Dispatcher cần kết nối PostgreSQL. Redis nội bộ do Compose cấp. Đặt `SUBMISSION_STORAGE=r2` cho API và worker khi dùng bucket.
3. Tại máy triển khai, chạy các lệnh sau. Migrate dùng đúng cơ sở dữ liệu thử nghiệm đã cấu hình. API chỉ bind loopback. Chạy Next.js cùng máy, đặt `API_ORIGIN=http://127.0.0.1:8000` trước khi build và đặt web sau điểm truy cập HTTPS của môi trường thử nghiệm.

```powershell
docker compose -f deploy/pilot.compose.yml config --quiet
docker compose -f deploy/pilot.compose.yml build
docker compose -f deploy/pilot.compose.yml run --rm --no-deps api python -m alembic -c apps/api/alembic.ini upgrade head
docker compose -f deploy/pilot.compose.yml up -d
docker compose -f deploy/pilot.compose.yml exec api python -m tools.pilot_health
```

4. Kiểm tra `GET /health` và `GET /ready`. Hai endpoint cho biết tiến trình API đang chạy và API truy cập được schema hiện hành. Kiểm tra thêm nộp bài, broker nhận tác vụ, OCR trả kết quả và giáo viên duyệt để xác nhận dịch vụ tích hợp. `tools.pilot_health` báo số bài theo trạng thái, bài chờ broker hơn hai phút, lease worker đã hết hạn, lý do chuyển duyệt và số lượt chờ xóa. Dùng mã `X-Request-ID` để tìm log API. Đặt `PILOT_REQUEST_LOGGING=1` để ghi thời gian xử lý của tất cả yêu cầu. Giữ access log máy chủ mặc định ở trạng thái tắt để truy vấn của URL tải lên ký số không xuất hiện trong log.

#### Xuất và xóa dữ liệu

- **Xuất dữ liệu.** Học sinh chọn **Dữ liệu của tôi → Tải dữ liệu** để tải JSON về lớp, lượt nộp và điểm được phép hiển thị. Tại từng lượt, **Tải trang bài đã nộp** lưu bản JPEG của từng trang. Các đường dẫn trong JSON cần quyền truy cập của chính học sinh. Bản xuất của giáo viên chứa thông tin tài khoản và danh sách lớp mình sở hữu.
- **Lưu có thời hạn.** Chốt thời hạn với đơn vị thí điểm trước khi chạy lệnh áp dụng. Ví dụ xem trước các lượt thuộc bài đã đóng quá 90 ngày dùng `python -m tools.privacy retain --days 90`. Bài cho phép nộp muộn và bài đang chấm được giữ khỏi đợt xóa theo thời hạn. Khi đã chốt, thêm `--apply` để đưa vào hàng đợi xóa. Lặp theo lô nếu còn đối tượng đủ điều kiện.
- **Xóa theo tài khoản.** Người vận hành xác minh đúng UUID, thu hồi quyền đăng nhập ở Supabase và xem trước bằng `python -m tools.privacy erase-student --student UUID_CUA_HOC_SINH`. Thêm `--apply` để bỏ thành viên lớp và đưa các lượt của học sinh vào hàng đợi. Sau thời gian chờ để URL upload hết hiệu lực, xem trước bằng `python -m tools.privacy purge` rồi dùng `--apply` để xóa khỏi kho và cơ sở dữ liệu. Lệnh có thể chạy lại nếu kho tệp lỗi. Tài khoản Supabase, bản sao lưu và dữ liệu do nhà cung cấp xử lý cần được rà soát theo quy trình riêng của môi trường.

Trong Compose, chạy các lệnh quản trị bằng `docker compose -f deploy/pilot.compose.yml exec api python -m tools.privacy ...`. Lệnh xóa thật chỉ chạy khi người vận hành truyền `--apply`.
Nếu cần hạ migration, hoàn tất các yêu cầu xóa đang chờ trước để giữ đủ danh sách tệp cần xử lý.

#### Tải thử và chấm đối chứng

```powershell
python -m tools.pilot_load --students 50 --concurrency 8
python -m tools.evaluate_pilot tools/pilot_samples/reference.jsonl tools/pilot_samples/predictions.jsonl
```

- Tải thử cục bộ đi qua API, tệp, worker và kết quả với học sinh, ảnh và OCR giả lập trong SQLite riêng. Trên môi trường thí điểm, lặp thêm luồng chụp/nộp bài trên thiết bị thật và đo từ lúc gửi tới lúc hiện điểm, với số người đồng thời phù hợp lớp thử nghiệm.
- Giáo viên gán nhãn đáp án, điểm/đạt, mục barem, công thức và trang tương ứng cho bộ bài đã bỏ nhận dạng. Tệp JSONL dùng `case_id` trùng ở hai phía. `passed: null` biểu thị giữ lại để duyệt, sai số chỉ tính trên ca có điểm và tỷ lệ đạt/rớt sai tính trên tổng số ca có nhãn tương ứng. `tools/pilot_samples` chứa ba ca tổng hợp để kiểm tra cách tính.
- Tạo bản dự đoán tự động bằng `python -m tools.export_pilot_predictions mapping.json predictions.jsonl`. Tệp `mapping.json` ánh xạ mã ẩn danh sang UUID bài nộp, lưu ngoài repo. Bản xuất lấy kết quả tự động trước khi giáo viên chỉnh và lấy ánh xạ trang theo bằng chứng. Với phép đo công thức, cung cấp bản phiên âm OCR hoặc dùng `--include-excerpts` sau khi đã kiểm tra các trích đoạn không chứa thông tin nhận dạng và gán nhãn đúng trích đoạn.
- Trước khi mời học sinh thật, chốt ngưỡng với giáo viên. Chạy lại bộ đo với `--thresholds thresholds.json`, trong đó mỗi chỉ số cần một quy tắc `min` hoặc `max`. Công cụ báo lỗi nếu chỉ số được yêu cầu bị thiếu hoặc không đạt. Chỉ mở thí điểm sau khi cửa kiểm tra đạt và luồng Supabase → R2 → Redis → OCR → duyệt được xác minh bằng tài khoản thử.

## Nhật ký nghiệm thu

| Bước | Kết quả |
| --- | --- |
| 1 | `npm run build` thành công. Health API qua kiểm thử HTTP. Migration bảng chủ đề chạy được cả nâng và hạ phiên bản trên SQLite và PostgreSQL 17. Kiểm tra trực tiếp PostgreSQL xác nhận bảng được bật RLS sau khi nâng phiên bản và được xóa sau khi hạ phiên bản. Đã cấu hình CI trong kho mã. |
| 2 | Build Next.js thành công với trang `/lop-hoc`. PostgreSQL 17 qua 13 kiểm thử, gồm phân quyền, truy cập chéo lớp, mã sai, vào lớp lặp lại, bảo vệ đáp án và RLS. Đã kiểm tra hoàn tác migration. Kiểm thử API dùng tài khoản giả lập. Đăng nhập bằng tài khoản Supabase thật chờ cấu hình môi trường. |
| 3 | Build Next.js thành công và qua 20/20 kiểm thử trên PostgreSQL 17. Đã thử nâng từ `0002_catalog`, hoàn tác về `0002_catalog` và nâng lại. Chrome với tài khoản giả lập đã đi qua tạo nháp, tính thử, phát hành phiên bản 1 và 2, xem barem cũ và xem đề bằng quyền học sinh. |
| 4 | Qua 27 kiểm thử trên PostgreSQL 17 và kiểm tra nâng, hoàn tác, nâng lại migration. Chrome ở kích thước điện thoại đã qua chọn và xem trước hai ảnh, ngắt mạng ở tệp thứ hai, gửi lại và kiểm tra chỉ tạo một lượt nộp với đúng UUID barem. Bộ gửi Celery đã được thử với broker bộ nhớ; CI cấu hình thêm Redis. Kiểm thử R2 và ClamAV thật chờ môi trường dịch vụ. |
| 5 | Qua 35/35 kiểm thử trên PostgreSQL 17 và kiểm tra nâng, hoàn tác, nâng lại migration. Next.js build thành công. Chrome ở kích thước điện thoại đã qua nộp bài, chạy tác vụ Celery với OCR giả lập và xem điểm tạm tính. Kiểm thử Gemini thật cần cấu hình model và tài khoản. |
| 6 | Qua 38/38 kiểm thử trên PostgreSQL 17, kiểm tra bật RLS và nâng, hoàn tác, nâng lại migration. Next.js build thành công. Chrome ở kích thước điện thoại đã qua mở vùng bằng chứng bằng bàn phím, sửa và công bố điểm, xem lịch sử rồi đăng nhập học sinh để xem điểm và tài liệu. Quyền lớp và yêu cầu URL ký số của Cloudflare Stream được kiểm tra với phản hồi giả lập. Phát video thật cần tài khoản và video đã bật URL ký số. |
| 7 | Qua 41/41 kiểm thử trên PostgreSQL 17, kiểm tra nâng và hoàn tác migration, và build Next.js. Chrome ở kích thước điện thoại đã qua nộp lại sau lỗi mạng, duyệt điểm, tải JSON và ảnh từng trang. Tải thử tổng hợp hoàn tất 50/50 lượt với 8 luồng đồng thời, p95 khoảng 3,49 giây. Docker build thành công và image chạy 5/5 lượt thử khi tách mạng. Redis thật đã nhận tác vụ Celery sau kiểm thử broker gián đoạn. Bộ đo trên dữ liệu tổng hợp báo đúng ca đạt sai và từ chối ngưỡng thử không đạt. Thí điểm dữ liệu thật chờ các dịch vụ, bộ bài ẩn danh và ngưỡng do giáo viên xác nhận. |
