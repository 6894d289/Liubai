"""Human-facing labels. Never render a raw model message or a personal note in the log."""
from math import ceil
from coach.sensing import PHONE_TEXT
from coach.session import LABELS, span

REASONS = {
    "work_active":"按当前约定开始", "saved_step":"已显示上次保存的下一步", "returned":"重新入座，不补发旧提醒",
    "single_cue":"单条线索，先不打扰", "activity_only":"只观察活动变化", "stationary_phone":"静放手机无须干预",
    "brief_hold":"持机时间还短", "phone_allowed":"两分钟许可内，保持安静", "phone_returned":"本次计时结束，不再追问",
    "permit_expired":"查资料时间到，询问一次", "phone_question":"持机已满 10 秒，询问用途",
    "protected":"遵守静默约定", "uncertain_hold":"没有明确持机证据", "insufficient_quality":"线索不足，不做判断",
    "pending_response":"已有一条询问，等待回答", "already_asked":"本次已问过，不重复",
    "combined_signals":"多种线索与停顿同时出现", "callback_due":"按预约回访一次",
    "callback_invalid":"条件已变化，不再补发", "away":"取消待提醒",
    "confirmed_preference":"先问是否保存进度", "duration_needed":"先确认收尾时间",
    "later":"预约一次回访", "cancel":"待提醒已撤销", "think":"安静五分钟，不再追问",
    "save":"下次只在同一任务提示", "error":"记录误扰并停止追问", "helpful":"本人确认有用",
    "recovered":"本人确认已恢复", "rest":"休息时停止观察", "pause":"暂停并撤销回访", "stop":"本轮约定已清除",
    "finish":"本轮已完成", "dnd_on":"本轮只响应主动操作", "dnd_off":"恢复本轮提醒",
    "preference_on":"下次同类任务优先询问进度", "preference_off":"恢复默认策略",
    "progress_removed":"移除已存的下一步", "forget":"已清除本地进度和偏好",
    "allow":"限时两分钟，仅一次", "disallow":"不再授予本次例外", "reported_tired":"由你决定是否休息",
    "mock_review":"模拟响应已通过复核", "review_pending":"模拟响应等待中",
    "decline":"本次不追问，不修改长期偏好", "model_wait":"模拟建议为等待",
    "review_timeout":"模拟复核超时，保持静默",
    "phone_review_pending":"持机已满 10 秒，先复核这次约定",
    "phone_model_wait":"复核后保持安静，本次不询问",
    "phone_screen":"仅屏幕预告，不升级为语音",
    "lost_hold":"未确认放回，不累计持机", "manual_priority":"以本人的报备为准"
}


def entry_display(row):
    e = row.observation
    title = LABELS.get(e.kind, "状态更新")
    if e.source=="camera":
        title={"head_down":"低头","head_turn":"转头","present":"在座","book":"书本可见",
               "phone_visible":"手机可见","phone_held":"手持候选"}.get(e.kind,title)
    if e.source=="user" and e.kind=="phone_held":
        title="本人开始用手机" if not e.duration else "用手机计时"
    if e.kind=="later":
        title=f"{int(e.duration/60)} 分钟后再问" if e.duration%60==0 else f"{int(e.duration)} 秒后再问"
    if e.quality!="ok":
        title={"covered":"遮挡或人脸不清", "dark":"光线过暗", "multiple":"多人入镜",
               "disconnected":"连接中断"}.get(e.quality,"无法判断")
    reason = REASONS.get(row.decision.reason,"状态已更新")
    if e.source=="camera" and e.kind=="present":
        reason="单人入镜，恢复观察"
    return (span(e.at), title, reason, row.execution.reminder_id is not None)


def phone_label(session):
    if session.phone_until is not None:
        return "查资料剩余 "+span(ceil(session.phone_left)) if session.phone_left>0 else "许可已到期"
    if session.phone_since is not None:
        return "本次已询问" if session.phone_asked else "持机计时 "+span(session.now-session.phone_since)
    return "一次 · 2 分钟" if session.allowance else "无临时许可"


def countdown(session, demo):
    if session.dnd:
        return "本轮勿扰"
    if session.state=="resting":
        return "休息中"
    if session.state=="paused":
        return "已暂停"
    if session.due is not None:
        return span(ceil(session.due-session.now))+" 后回访"
    if session.quiet_until is not None:
        return "静默 "+span(ceil(session.quiet_until-session.now))
    if session.phone_until is not None and session.phone_left:
        return "可查资料 "+span(ceil(session.phone_left))
    return ("模拟时间  " if demo else "本轮计时  ")+span(session.now)


def phone_readout(track, facts=None):
    """Show the evidence accumulated so far, including why a visible phone may not count."""
    text = PHONE_TEXT[track.phone]
    if track.phone in ("checking", "held") and track.last_contact is not None:
        return f"{text}  ·  连续 {track.last_contact-track.held_since:.1f} 秒"
    if track.phone == "unknown":
        return text + "  ·  暂停判断"
    if track.phone != "unclear" or facts is None or not facts.phone:
        return text
    if facts.ambiguous:
        return text + "  ·  目标有歧义"
    if track.cal.dock and track.cal.dock.contains(*facts.phone.center):
        return text + "  ·  放置区内，核对静放"
    if not facts.hands:
        return text + "  ·  未看到手部"
    if not facts.contact:
        return text + "  ·  手指接触证据不足"
    return text + "  ·  核对位置与周围物品"
