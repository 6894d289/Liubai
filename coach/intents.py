"""Small, conservative typed command vocabulary. No statistical inference."""
import re
from dataclasses import dataclass

_MINUTES = r"([0-9一二三四五六七八九十两]{1,3})分钟(?:以?后)?"


@dataclass(frozen=True)
class Intent:
    name: str
    seconds: int = 300
    step: str = ""


def duration(token):
    if token.isascii() and token.isdecimal():
        return int(token)
    number = {c:i for i,c in enumerate("零一二三四五六七八九")}
    number["两"] = 2
    if token in number:
        return number[token]
    parts = token.split("十")
    if len(parts) == 2 and all(not x or x in number for x in parts):
        return 10*number.get(parts[0],1) + number.get(parts[1],0)
    return 0


def parse(text):
    raw = text.strip().rstrip("。！!，, ")
    spoken = re.sub(r"[\s，,。！!、]+","",raw).rstrip(".？?吧啊呀呢哦嘛")
    # Never collapse a negation or a repeated digit such as 11.
    spoken = re.sub(r"^([我请帮再给等过在取])\1", r"\1", spoken)
    s = spoken.removesuffix("了")
    if not s:
        return None
    if s in {"这次不用","这次不存","这次不需要","这次不要","这次先不用"} or spoken == "这次别问了":
        return Intent("decline")
    if s in {"以后也别再问了删掉这条偏好","删掉这条偏好","删除这条偏好","撤销这条偏好",
             "取消先存进度的偏好"} or spoken in ("以后也别再问了","以后别再问了"):
        return Intent("request_delete_pref")
    if s in ("今天别提醒","本次别提醒","今天别提醒我","这次别提醒","今天不要再提醒我",
             "本次别再提醒","今天别打扰","本次别打扰","别打扰我","开启勿扰","本次勿扰","今天勿扰"):
        return Intent("dnd_on")
    # Negating the reminder cancels it. Negating its cancellation must not.
    if spoken == "不用了" or s in ("取消","取消提醒","取消预约","取消回访") or re.fullmatch(
            rf"(?:请|先|暂时|这次|本次|今天)?(?:不要|别|不用|无需|不必)(?:{_MINUTES})?(?:再?提醒|再问|再?回访)我?", s):
        return Intent("cancel")
    if s in ("关闭勿扰","解除勿扰"):
        return Intent("dnd_off")
    if s in ("暂停","暂停感知"):
        return Intent("pause")
    if s in ("取消休息","不休息","先不休息","不要休息","别存进度","不保存","等一下"):
        return None
    # In these two exact, already supported requests, “要不要” asks a question.
    # Return a confirmation intent only. Other negative phrases remain blocked.
    if s in ("以后写报告时先问我要不要存进度","以后我写报告时先问我要不要存进度"):
        return Intent("request_pref")
    if any(k in s for k in ("不需要","不想","别再","不要","不必","别帮","不用","不存")):
        return None
    m = re.fullmatch(rf"(?:我?还差一点|我还没写完)?(?:请|帮我)?(?:再给我|给我|等我|再等|让我再写|再过|等|过)?{_MINUTES}(?:请)?(?:再)?(?:提醒我?|问我?|叫我|来问我)?",s)
    if m and 1 <= (mins := duration(m.group(1))) <= 60:
        return Intent("later", mins*60)
    for key, phrases in {
        "almost":("还差一点","我还差一点","就差一点了","我还差一点点","只差一点了"),
        "think":("我在思考","在思考","让我想一想","我在想问题","让我写完这段","继续思考"),
        "rest":("现在休息","休息一下","开始休息","我要休息","先休息","休息"),
        "reported_tired":("我累了","有点累","好累","我有点累了","累了"),
        "return":("我回来了","回来继续"),
        "resume":("恢复","继续工作","继续"),
        "allow":("我在查资料","查资料","再查两分钟","正在查资料"),
        "error":("误判","误判了","多余的提醒"),
        "helpful":("有帮助","有用"),
        "recovered":("已回到任务","我回到任务了"),
        "request_save":("帮我记一下","保存进度","存进度","记一下","帮我记住进度"),
        "request_pref":("以后我写报告时先帮我记住进度","以后我写报告时先帮我存进度")
    }.items():
        if s in phrases or spoken in phrases:
            return Intent(key)
    # Only strip spoken fillers from commands, never from the note itself.
    m = re.fullmatch(r"(?:我怕回来忘了[，, ]*)?(?:帮我记一下|记一下|存进度|保存进度|帮我保存进度|记下|记住进度|下一步)[，,：: ]*(?:下一步[，,：: ]*)?(.+)",raw)
    if m and m.group(1).strip("，,：: ") and not s.startswith("以后"):
        return Intent("draft", step=m.group(1).strip("，,：: "))
    return None
