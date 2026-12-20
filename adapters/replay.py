"""Replay de-identified observations. The UI also uses this dispatch and these events."""
from .sources import REPLAY

TASK = "改完报告结论，先不做排版"
STEP = "核对表 2 的单位"

# title, virtual time delta, kind, duration, signals, quality, expected reason (for tests only)
STORY = [
    ("低头写几行字", 15, "head_down", 15, [], "ok", "single_cue"),
    ("拿手机查资料", 12, "phone_held", 12, ["hand","moved"], "ok", "phone_allowed"),
    ("两分钟到，仍在使用", 108, "phone_held", 120, ["hand","moved"], "ok", "permit_expired"),
    ("放下手机", 2, "phone_down", 0, [], "ok", "phone_returned"),
    ("出现一次较长闭眼", 25, "eyes_closed", 3, [], "ok", "single_cue"),
    ("点头、活动变化与停顿", 22, "nod", 2, ["change","pause"], "ok", "combined_signals"),
    ("还差一点，五分钟后再问", 3, "@later", 300, [], "ok", "later"),
    ("提前取消回访", 45, "@cancel", 0, [], "ok", "cancel"),
    ("快进五分钟，检查是否补发", 300, "@tick", 0, [], "ok", "cancel"),
    ("保存下一步「核对表 2 的单位」", 4, "@save", 0, [], "ok", "save"),
    ("休息，停止观察", 1, "@rest", 0, [], "ok", "rest"),
    ("回来，提示一次下一步", 180, "@return", 0, [], "ok", "saved_step")
]


def dispatch(session, step):
    if not session.simulated:
        raise PermissionError("仅模拟模式允许回放")
    seconds, kind, duration, signals, quality, *_ = step
    session.advance(seconds)
    if kind == "@tick":
        return session.entries[-1]
    if kind == "@save":
        return session.command("save", step=STEP)
    if kind.startswith("@"):
        return session.command(kind[1:], seconds=duration or 300)
    return session.observe(REPLAY.make(session,kind,duration=duration,signals=signals,quality=quality))
