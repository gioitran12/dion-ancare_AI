"""Problem #6: Evidence-backed, non-diagnostic care suggestions synthesized from routine & drift signals."""
from dataclasses import dataclass, field

from .drift import DriftFinding
from .routine import DailyProfile, RoutineBaseline, format_minute_of_day

DISCLAIMER_VI = (
    "Gợi ý chăm sóc dựa trên dữ liệu quan sát hành vi từ camera Ancare, "
    "không thay thế chẩn đoán hay tư vấn y khoa chuyên môn."
)


@dataclass(frozen=True)
class CareSuggestion:
    code: str
    category: str  # "safety" | "mobility" | "routine" | "connection" | "environment"
    priority: str  # "urgent" | "high" | "medium" | "low"
    title: str
    action: str
    rationale: str
    evidence: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "code": self.code,
            "category": self.category,
            "priority": self.priority,
            "title": self.title,
            "action": self.action,
            "rationale": self.rationale,
            "evidence": self.evidence,
            "disclaimer": DISCLAIMER_VI,
        }


def generate_care_suggestions(
    subject_name: str,
    today: DailyProfile,
    baseline: RoutineBaseline,
    drifts: list[DriftFinding],
) -> list[CareSuggestion]:
    """Generate prioritized, specific, safe care recommendations grounded in today's metrics."""
    who = subject_name.strip() or "người thân"
    by_metric = {d.metric: d for d in drifts}
    suggestions: list[CareSuggestion] = []

    if "safety_spike" in by_metric:
        d = by_metric["safety_spike"]
        suggestions.append(CareSuggestion(
            code="check_safety_incident",
            category="safety",
            priority="urgent" if d.severity == "high" else "high",
            title=f"Kiểm tra an toàn ngay cho {who}",
            action=(
                f"Gọi điện hoặc xem lại ảnh cảnh báo gần nhất để xác nhận tình trạng của {who}. "
                "Kiểm tra lại vật cản, thảm trơn hoặc độ sáng tại vị trí xảy ra sự cố."
            ),
            rationale=d.summary,
            evidence=d.evidence,
        ))

    if "late_wake" in by_metric:
        d = by_metric["late_wake"]
        suggestions.append(CareSuggestion(
            code="morning_checkin_call",
            category="connection",
            priority="high" if d.severity == "high" else "medium",
            title=f"Gọi hỏi thăm buổi sáng cho {who}",
            action=(
                f"Chủ động gọi hỏi thăm xem đêm qua {who} có ngủ ngon không hay cảm thấy mệt mỏi; "
                "nếu kéo dài nhiều ngày liên tiếp, cân nhắc trao đổi thêm với bác sĩ gia đình."
            ),
            rationale=d.summary,
            evidence=d.evidence,
        ))

    if "activity_drop" in by_metric or "mobility_drop" in by_metric:
        d = by_metric.get("activity_drop") or by_metric["mobility_drop"]
        suggestions.append(CareSuggestion(
            code="encourage_gentle_mobility",
            category="mobility",
            priority="high" if d.severity == "high" else "medium",
            title=f"Hỏi thăm sức khỏe & khuyến khích {who} vận động nhẹ",
            action=(
                f"Hỏi xem {who} có đau nhức khớp, chóng mặt hay ngại di chuyển không. "
                "Động viên đứng dậy đi lại nhẹ nhàng 10–15 phút trong phòng hoặc đi dạo ngắn cùng người thân."
            ),
            rationale=d.summary,
            evidence=d.evidence,
        ))

    if "sedentary_surge" in by_metric:
        d = by_metric["sedentary_surge"]
        suggestions.append(CareSuggestion(
            code="break_prolonged_sitting",
            category="routine",
            priority="medium",
            title=f"Nhắc {who} thay đổi tư thế & uống đủ nước",
            action=(
                f"Nhắc {who} đứng dậy thư giãn nhẹ vai/chân và uống một cốc nước sau mỗi 45–60 phút ngồi hoặc nằm lâu."
            ),
            rationale=d.summary,
            evidence=d.evidence,
        ))

    if "night_restlessness" in by_metric:
        d = by_metric["night_restlessness"]
        suggestions.append(CareSuggestion(
            code="night_lighting_and_sleep",
            category="environment",
            priority="high" if d.severity == "high" else "medium",
            title=f"Rà soát ánh sáng lối đi ban đêm cho {who}",
            action=(
                f"Hỏi thăm xem {who} có bị khó ngủ hoặc phải đi vệ sinh nhiều vào ban đêm không; "
                "đảm bảo đèn ngủ cảm ứng sáng rõ dọc lối từ giường ra cửa/nhà vệ sinh để tránh vấp ngã."
            ),
            rationale=d.summary,
            evidence=d.evidence,
        ))

    # Positive/onboarding suggestions when there are no anomalies yet.
    if not baseline.sufficient:
        remaining = max(1, 3 - baseline.days_count)
        suggestions.append(CareSuggestion(
            code="collect_baseline_days",
            category="routine",
            priority="low",
            title=f"Đang hoàn thiện hồ sơ thói quen cho {who}",
            action=(
                f"Đã thu thập {baseline.days_count}/3 ngày nền hợp lệ. "
                f"Tiếp tục duy trì camera thêm {remaining} ngày để hệ thống tự động phát hiện thay đổi hành vi chính xác theo thói quen riêng của {who}."
            ),
            rationale=(
                f"Hôm nay đã ghi nhận {round(today.observed_s / 60)} phút theo dõi "
                f"({round(today.active_s / 60)} phút đứng/đi lại)."
            ),
            evidence={"baseline_days": baseline.days_count, "observed_s": today.observed_s},
        ))
    elif not suggestions:
        wake_str = format_minute_of_day(today.first_active_minute or baseline.median_wake_minute)
        peak = ", ".join(f"{h:02d}h" for h in baseline.peak_active_hours) if baseline.peak_active_hours else "ban ngày"
        suggestions.append(CareSuggestion(
            code="routine_stable_positive",
            category="connection",
            priority="low",
            title=f"Sinh hoạt hôm nay của {who} ổn định đúng thói quen",
            action=(
                f"Các chỉ số vận động và lịch trình của {who} đều nằm trong vùng bình thường. "
                f"Khung giờ {who} thường linh hoạt nhất ({peak}) là thời điểm thuận lợi để con cháu gọi điện trò chuyện."
            ),
            rationale=(
                f"Vận động hôm nay {round(today.active_s / 60)} phút "
                f"(nền {round(baseline.median_active_s / 60)} phút/ngày)"
                + (f", bắt đầu sinh hoạt lúc {wake_str}." if wake_str else ".")
            ),
            evidence={
                "active_s": today.active_s,
                "baseline_active_s": baseline.median_active_s,
                "peak_active_hours": baseline.peak_active_hours,
            },
        ))

    prio_rank = {"urgent": 0, "high": 1, "medium": 2, "low": 3}
    suggestions.sort(key=lambda s: prio_rank.get(s.priority, 9))
    return suggestions
