"""English and Vietnamese text for the screens a new user meets first.

`DEVSWEEP_LANG=vi|en` wins, then the system language. Reports, JSON and logs stay in English so that
scripts and bug reports look the same everywhere.
"""

from __future__ import annotations

import locale
import os
import sys

_TEXT: dict[str, tuple[str, str]] = {
    # key: (English, Vietnamese)
    "agent.refused": (
        (
            "This shell belongs to an AI agent ({variable} is set), so nothing was "
            "removed. Run the command yourself in your own terminal, or set {allow}=1 to "
            "allow it."
        ),
        (
            "Terminal này do trợ lý AI mở (có biến {variable}), nên chưa xóa gì cả. Bạn "
            "hãy tự chạy lệnh trong terminal của mình, hoặc đặt {allow}=1 để cho phép."
        ),
    ),
    "home.disk": (
        "{free} free of {total}",
        "Còn trống {free} / {total}",
    ),
    "home.held": (
        (
            "{size} waiting in the holding area. `devsweep undo` brings it back, `devsweep "
            "purge` frees it."
        ),
        (
            "{size} đang nằm trong khu tạm giữ. `devsweep undo` để lấy lại, `devsweep "
            "purge` để giải phóng."
        ),
    ),
    "home.start": (
        "What would you like to do?",
        "Bạn muốn làm gì?",
    ),
    "home.plan": (
        "See what can go, delete nothing",
        "Xem có thể dọn gì, chưa xóa gì cả",
    ),
    "home.apply": (
        "Clean exactly what the plan lists",
        "Dọn đúng những gì trong kế hoạch",
    ),
    "home.undo": (
        "Put the last cleanup back",
        "Lấy lại lần dọn gần nhất",
    ),
    "home.purge": (
        "Free the space for good",
        "Xóa hẳn để ổ đĩa trống thêm",
    ),
    "home.ai": (
        "Worktrees and data left by AI agents",
        "Worktree và dữ liệu trợ lý AI để lại",
    ),
    "home.reclaim": (
        "Space Docker, WSL, Xcode or snap keep",
        "Dung lượng Docker, WSL, Xcode hoặc snap đang giữ",
    ),
    "home.more": (
        "All commands: devsweep --help",
        "Tất cả lệnh: devsweep --help",
    ),
    "locked.title": (
        "{count} folder(s) locked: they may hold your own files",
        "Đã khóa {count} thư mục vì có thể chứa file của bạn",
    ),
    "locked.more": (
        "and {count} more",
        "và {count} thư mục khác",
    ),
    "caution.left": (
        (
            "{count} build folder(s) ({size}) left out because they may hold releases. Add "
            "--max-risk caution to include them."
        ),
        (
            "Chưa tính {count} thư mục build ({size}) vì có thể chứa bản phát hành. Thêm "
            "--max-risk caution để dọn cả chúng."
        ),
    ),
    "hold.moved": (
        "Moved to the holding area: ",
        "Đã chuyển vào khu tạm giữ: ",
    ),
    "hold.not_freed": (
        "The drive is not emptier yet. Check that everything works, then run `devsweep purge`.",
        "Ổ đĩa chưa trống thêm. Kiểm tra mọi thứ vẫn chạy, rồi gõ `devsweep purge`.",
    ),
    "hold.undo": (
        "Changed your mind? devsweep undo {id}",
        "Đổi ý? Gõ devsweep undo {id}",
    ),
    "trash.not_freed": (
        "The drive is not emptier until you empty the Trash.",
        "Ổ đĩa chỉ trống thêm sau khi bạn đổ Thùng rác.",
    ),
    "freed.real": (
        "The drive now has {size} more free space.",
        "Ổ đĩa đã trống thêm {size}.",
    ),
    "plan.saved": (
        "Plan saved to {path}. Nothing has been removed.",
        "Đã lưu kế hoạch vào {path}. Chưa xóa gì cả.",
    ),
    "plan.next": (
        "Remove any entry you want to keep, then run: devsweep apply {path}",
        "Bỏ mục nào bạn muốn giữ, rồi chạy: devsweep apply {path}",
    ),
    "plan.empty": (
        "Nothing to clean here.",
        "Không có gì để dọn ở đây.",
    ),
    "apply.confirm": (
        "Move these {count} item(s) ({size}) to the holding area?",
        "Chuyển {count} mục này ({size}) vào khu tạm giữ?",
    ),
    "undo.done": (
        "Put back {count} item(s) ({size}).",
        "Đã đưa {count} mục ({size}) về chỗ cũ.",
    ),
    "undo.none": (
        "Nothing in the holding area.",
        "Khu tạm giữ đang trống.",
    ),
    "undo.unknown": (
        "No cleanup matches {id}.",
        "Không có lần dọn nào khớp với {id}.",
    ),
    "purge.confirm": (
        "Delete {count} item(s) ({size}) for good? This cannot be undone.",
        "Xóa hẳn {count} mục ({size})? Không thể hoàn tác.",
    ),
    "purge.done": (
        "Deleted {count} item(s) for good.",
        "Đã xóa hẳn {count} mục.",
    ),
    "cancelled": (
        "Cancelled. Nothing changed.",
        "Đã hủy. Không có gì thay đổi.",
    ),
    "ai.worktrees": (
        "Agent worktrees",
        "Worktree của trợ lý AI",
    ),
    "ai.data": (
        "Data kept by AI tools",
        "Dữ liệu công cụ AI đang giữ",
    ),
    "ai.none": (
        "No linked worktrees found.",
        "Không tìm thấy worktree nào.",
    ),
    "ai.removable": (
        "can go",
        "gỡ được",
    ),
    "ai.keep": (
        "keep: {reason}",
        "giữ lại: {reason}",
    ),
    "ai.confirm": (
        "Move {count} item(s) ({size}) to the holding area? Branches stay.",
        "Chuyển {count} mục ({size}) vào khu tạm giữ? Nhánh vẫn được giữ nguyên.",
    ),
    "ai.branch": (
        "Git frees the branches of these worktrees for use elsewhere after `devsweep purge`.",
        "Sau `devsweep purge`, bạn mới mở được nhánh của các worktree này ở nơi khác.",
    ),
    "ai.skill": (
        "Skill saved to {path}. Your agent can now make cleanup plans for you to review.",
        "Đã lưu kỹ năng vào {path}. Trợ lý AI giờ có thể lập kế hoạch dọn để bạn duyệt.",
    ),
    "ai.report_only": (
        "shown only, never removed",
        "chỉ báo, không bao giờ xóa",
    ),
    "ai.nothing": (
        "Nothing here can be removed safely.",
        "Không có gì ở đây gỡ được an toàn.",
    ),
    "reclaim.none": (
        "Nothing worth reclaiming was found on this system.",
        "Không tìm thấy chỗ nào đáng lấy lại trên máy này.",
    ),
    "reclaim.readonly": (
        "DevSweep only measured. Run the steps yourself when it suits you.",
        "DevSweep chỉ đo. Bạn tự chạy các bước khi thấy phù hợp.",
    ),
    "reclaim.unknown": (
        "unknown",
        "chưa rõ",
    ),
    "reclaim.before": (
        "Before you start",
        "Trước khi bắt đầu",
    ),
    "reclaim.steps": (
        "Steps",
        "Các bước",
    ),
}


def _system_language() -> str:
    if sys.platform == "win32":
        import ctypes

        try:
            # The primary language is the low 10 bits; 0x2A is Vietnamese.
            return "vi" if ctypes.windll.kernel32.GetUserDefaultUILanguage() & 0x3FF == 0x2A else "en"
        except (AttributeError, OSError):
            return "en"
    for name in ("LC_ALL", "LC_MESSAGES", "LANG"):
        value = os.environ.get(name)
        if value:
            return value
    return locale.getlocale()[0] or "en"


def current_language() -> str:
    """Return "vi" or "en"."""
    choice = os.environ.get("DEVSWEEP_LANG")
    if not choice:
        # An older Windows code page has no room for Vietnamese letters.
        encoding = getattr(sys.stdout, "encoding", None) or ""
        choice = _system_language() if encoding.casefold().startswith("utf") else "en"
    return "vi" if choice.casefold().startswith("vi") else "en"


def t(key: str, **values: object) -> str:
    """Return the text for `key` in the current language."""
    english, vietnamese = _TEXT[key]
    return (vietnamese if current_language() == "vi" else english).format(**values)
