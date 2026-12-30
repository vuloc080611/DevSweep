# DevSweep

**Lấy lại ổ đĩa mà không mất việc: plan, apply, undo.** Chạy trên Windows, macOS và Linux.

[English](README.md)

<p align="center">
  <img src="assets/demo.gif" alt="devsweep plan liệt kê thư mục kèm dung lượng, mức rủi ro và lệnh để tạo lại; apply chuyển sang khu tạm giữ; undo đưa về; purge xóa hẳn" width="820" />
</p>

```bash
uvx devsweep-cli plan ~/projects    # lập danh sách, chưa xóa gì
uvx devsweep-cli apply              # chuyển các thư mục đó vào khu tạm giữ
uvx devsweep-cli undo               # đưa về chỗ cũ
uvx devsweep-cli purge              # xóa hẳn
```

Muốn cài luôn: `uv tool install devsweep-cli`, `pipx install devsweep-cli` hoặc `pip install devsweep-cli`. Sau đó gõ `devsweep`.

Màn hình chính và các thông báo quan trọng có tiếng Việt, tự chọn theo ngôn ngữ của máy. Đặt `DEVSWEEP_LANG=vi` hoặc `en` nếu muốn đổi.

## Khác gì các công cụ dọn dẹp khác

Xóa `node_modules` thì dễ. Biết thư mục tên `build` không phải bản thảo tiểu thuyết của bạn mới khó.

- **Nhận diện dự án, không nhận diện tên.** `target/` chỉ bị dọn khi có `Cargo.toml` hoặc `pom.xml` bên cạnh.
- **Nhìn vào bên trong.** `dist/` chứa bản duy nhất của một hợp đồng, cơ sở dữ liệu hay khóa ký ứng dụng sẽ bị khóa lại, kèm lý do.
- **Hỏi Git trước.** File đã được theo dõi và phần bạn chưa commit được giữ nguyên. Git không trả lời thì không đụng vào.
- **Quay lại được.** Dọn nghĩa là chuyển sang chỗ khác trên cùng ổ đĩa nên xong ngay. `undo` trả lại y như cũ.
- **Không nói quá.** File mà pnpm hay uv dùng chung giữa các dự án không được tính, và con số "đã trống thêm" được đo trên ổ đĩa thật.

Những lời hứa này là test: [hơn 40 thư mục dễ nhầm](tests/test_traps.py) phải còn nguyên trên cả ba hệ điều hành trước mỗi bản phát hành.

## Dọn những gì trợ lý AI để lại

```bash
devsweep ai
```

Claude Code, Cursor, Codex làm việc trong các Git worktree riêng, mỗi cái một `node_modules`, và ít khi tự dọn. DevSweep tìm ra chúng và chỉ đề nghị gỡ cái nào chắc chắn không mất gì: không còn thay đổi chưa commit, không có commit nằm ngoài nhánh, không có `.env` khác bản của bạn, và hôm nay không dùng tới. Nhánh luôn được giữ.

Lệnh này cũng cho biết mỗi công cụ AI đang chiếm bao nhiêu. Lịch sử chat không bao giờ bị xóa. File duy nhất được đề nghị chuyển đi là `state.vscdb.backup`, bản sao mà Cursor không còn cập nhật.

**Để trợ lý AI tìm giúp bạn.** Cài kỹ năng rồi hỏi "ổ đĩa đầy rồi, dọn được gì?"

```bash
npx skills add vuloc080611/DevSweep          # hoặc: devsweep ai skill --install .claude/skills
```

Trợ lý lập kế hoạch và giải thích. DevSweep từ chối xóa từ terminal của trợ lý, nên `apply` là việc của bạn.

## Dung lượng không tự quay về

```bash
devsweep reclaim
```

| Hệ điều hành | Đo những gì |
| :-- | :-- |
| Windows | File đĩa của Docker Desktop và WSL, chỉ phình ra chứ không tự co lại |
| macOS | Bản giả lập iOS cũ, dữ liệu gỡ lỗi thiết bị, dung lượng thật của `Docker.raw` |
| Linux | Image Docker bị ẩn sau khi chuyển sang containerd, log container, bản snap cũ, nhật ký hệ thống |

Lệnh này không thay đổi gì. Bạn nhận được đúng các lệnh cần chạy, theo thứ tự, và những gì nên sao lưu trước.

## Góp ý

DevSweep giữ nhầm hoặc bỏ sót thư mục nào? [Mở issue](https://github.com/vuloc080611/DevSweep/issues), ghi đường dẫn và các file nằm cạnh nó. Viết tiếng Việt cũng được.

Phần còn lại (cấu hình, báo cáo, CI, SDK) có trong [hướng dẫn tiếng Anh](docs/GUIDE.md).
