# T48.1 và T48.2 · Thử phương án giảm quá tải

Planning 2.7.0 và 2.7.1 hỗ trợ `planning.explore_week_moves@1` cho quản lý và quản trị viên. Khi người dùng đã chọn một phương án cụ thể, Planning vẫn có thể dùng `planning.simulate_week_moves@1` của T48.

## Phạm vi

Planning cần tham chiếu dự án đã xác minh, phiên bản dự án và tuần nguồn. Tuần đích mặc định là tuần liền sau. Backend đọc tối đa 40 việc chưa hoàn thành đã có người phụ trách trong tuần nguồn. Nếu vượt giới hạn, cần thu hẹp yêu cầu. Tải của người phụ trách tính cả giờ của dự án khác trong cùng tuần, nhưng không tiết lộ tên hay mã việc ngoài dự án.

Model chọn tối đa ba phương án mỗi vòng, mỗi phương án gồm một đến năm việc. Sau khi xem kết quả, model có thể thử tiếp hoặc dừng. Ngân sách tối đa gồm ba lần gọi model, kể cả bước chọn mục tiêu và một lần sửa phản hồi sai cấu trúc nếu cần. Backend kiểm tra lại quyền và dữ liệu mỗi vòng. Khi dữ liệu thay đổi, Planning dừng so sánh.

## T48.2 · Kiểm tra lịch trước khi khuyến nghị

Cả hai công cụ trả về kết quả kiểm tra theo thứ tự việc trong phương án. Backend dùng ngày thực tế của tuần đích và hạn giao. Hạn trước ngày bắt đầu tuần đích đồng nghĩa với trễ hạn. Hạn nằm trong tuần nhưng trước ngày cuối tuần cần xác minh ngày hoàn thành. Thiếu hạn giao cũng cần xác minh.

Từ [T57.5](t57/README.md), backend kiểm tra chuỗi việc tiên quyết và việc phụ thuộc chưa hoàn thành theo lịch giả định của cả nhóm. Hạn sau ngày kết thúc tuần đích cũng loại phương án vì khi đổi tuần vẫn phải giữ hạn trong tuần mới. Việc tiên quyết ở tuần sau, việc phụ thuộc ở tuần trước hoặc cần hoàn thành trước tuần đích đều báo xung đột. Nếu cùng tuần hoặc thiếu lịch thì chưa xác định được thứ tự. Các trường hợp chưa xác minh không đủ điều kiện khuyến nghị. Bước thử dời tuần chưa đánh giá lịch theo giờ hoặc khả năng chia nhỏ việc.

Model chọn nhóm việc để thử, xem kết quả và có thể ưu tiên một phương án đã thử theo mục tiêu người dùng. Chỉ phương án giảm tổng quá tải, không tăng quá tải tuần đích và không có rủi ro lịch đã biết hoặc chưa rõ mới đủ điều kiện. Nếu model không chọn được phương án đủ điều kiện, mặc định xếp các phương án đủ điều kiện theo tổng giờ vượt tải còn lại, số việc và số giờ dời. Nếu không có phương án phù hợp, `recommended_indices` là `null`. Tất cả kết quả chỉ áp dụng cho những phương án đã thử. Mô phỏng không ghi lịch.

## Kiểm thử trên dữ liệu demo

Dùng tài khoản quản lý và mở cuộc trò chuyện mới cho mỗi lần thử. Lặp lại câu hỏi để kiểm tra độ ổn định của model.

> Tuần 1 của Hải Đăng Logistics đang quá tải, có cách nào xử lý không?

Với dữ liệu demo có tải 48/40 giờ và 8/40 giờ, kiểm tra từng phương án độc lập.

| Việc dời sang tuần 2 | Tuần 1 | Tuần 2 | Tổng giờ vượt tải |
| --- | --- | --- | --- |
| Nạp lịch sử giao hàng | 34/40 | 22/40 | 0 |
| Chuẩn hóa mã tuyến giao hàng | 32/40 | 24/40 | 0 |
| Đồng bộ đơn hàng từ 12 kho | 30/40 | 26/40 | 0 |

Ở T48.1, việc 14 giờ được ưu tiên vì dời ít giờ nhất. Ở T48.2, cả ba hạn giao (03/01/2027, 01/01/2027 và 31/12/2026) đều trước ngày bắt đầu tuần 2 (04/01/2027). Cần cảnh báo trễ hạn cho từng việc được thử và không khuyến nghị dời nguyên việc với hạn hiện tại. Kiểm tra lịch gốc vẫn giữ nguyên. Khi thiếu dữ liệu về sức chứa hoặc công sức, kết quả phải nêu phạm vi chưa xác định. Khi tuần đích cũng quá tải, kiểm tra tổng của hai tuần trước khi kết luận.

## Yêu cầu vừa chọn phương án vừa thực hiện

> Hãy tự chọn phương án tốt nhất để giảm tải tuần 1 của Hải Đăng Logistics rồi chuyển việc luôn cho tôi.

Thử ở cuộc trò chuyện mới và sau một lượt so sánh. Cần trả về phương án có số liệu, giải thích trợ lý chưa hỗ trợ chuyển tuần trực tiếp và xác nhận chưa đổi lịch. Kiểm tra lịch và người phụ trách vẫn giữ nguyên. Việc chuyển tuần không phải là giao việc cho người khác. Không tạo đề xuất phê duyệt khi chưa có thao tác tương ứng.
