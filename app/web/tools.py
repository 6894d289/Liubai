"""Closed voice tool registry. Only the controller thread can execute a request."""
from __future__ import annotations

import time

from coach.notebook import SCOPES, clean

# An HTTP JSON value can never be this object. Tool messages stay inside Bridge.
RUN = object()
BOOL = {"type": "boolean"}
READ = {"get_status", "list_checkpoints", "look_at_desk"}
SPECS = {
    "get_status": ("查询当前专注、设备、保护和待接续进度", {}),
    "list_checkpoints": ("本人询问存档时列出近期进度", {}),
    "look_at_desk": ("用户明确要求看桌面时取一张图；不开镜", {"question": {"type":"string", "maxLength":240}}),
    "set_camera": ("仅按本人开关摄像头的指令执行", {"enabled": BOOL}),
    "start_task": ("开始新任务，未要求允许用手机时填 false", {
        "task":{"type":"string", "maxLength":96}, "scope":{"type":"string", "enum":list(SCOPES)}, "allow_phone":BOOL}),
    "pause_task": ("暂停任务", {}),
    "resume_task": ("恢复暂停或休息中的任务", {}),
    "stop_task": ("结束本轮但未完成", {}),
    "finish_task": ("用户明确说已完成任务", {}),
    "save_checkpoint": ("保存本人明确要求记录的进度原文，正文的不要、不对、取消均保留",
                        {"step":{"type":"string", "maxLength":140}}),
    "set_snooze": ("约好稍后再问", {"minutes":{"type":"integer", "minimum":1, "maximum":60}}),
    "set_thinking": ("开启或结束思考保护", {"enabled":BOOL}),
    "set_dnd": ("设置勿扰", {"enabled":BOOL}),
    "cancel_reminder": ("取消本次提醒或预约", {}),
    "extend_phone_permit": ("用户正在查资料，续两分钟", {}),
    "set_persona": ("切换表达语气", {"persona":{"type":"string", "enum":["calm","lively"]}}),
}
SCHEMA = [{"type":"function", "function":dict(name=name, description=desc, parameters={
    "type":"object", "properties":fields, "required":list(fields), "additionalProperties":False})}
          for name, (desc, fields) in SPECS.items()]


def validate(name, args):
    if type(name) is not str or name not in SPECS or type(args) is not dict:
        raise ValueError("工具不可用")
    fields = SPECS[name][1]
    if args.keys() != fields.keys():
        raise ValueError("工具参数不匹配")
    values = {}
    for key, field in fields.items():
        value = args[key]
        if type(value) is not {"string":str, "boolean":bool, "integer":int}[field["type"]]:
            raise ValueError("工具参数类型错误")
        if isinstance(value, str):
            value = clean(value, field.get("maxLength", 96))
        if "enum" in field and value not in field["enum"]:
            raise ValueError("不支持的选项")
        if field["type"] == "integer" and not field["minimum"] <= value <= field["maximum"]:
            raise ValueError("时长应为 1～60 分钟")
        values[key] = value
    return values


def status(c):
    s, sensors = c.session, c.inputs.sensors
    return dict(task=s.task if s.open else "", scope=s.scope if s.open else "", state=s.state,
                focus_seconds=int(s.active_seconds), camera=sensors.mode == "camera",
                activity=bool(sensors.windows), thinking=s.quiet_until is not None and s.due is None,
                dnd=s.dnd, snooze_seconds=max(0, int(s.due-s.now)) if s.due else 0,
                persona=c.partner.persona, placeholder=c.partner.placeholder and s.open)


def execute(c, call, name, args, *, brief=False):
    """Execute on the owner thread. No model text is ever treated as a command."""
    a = validate(name, args)
    s, d, now = c.session, c.inputs, c.clock()
    if (call is not c.partner.call or call.stop.is_set() or call.expired(time.monotonic()) or
            not d.visible(call.tab, now) or c.demo or d.owner or c.sample_boot or c.closed):
        raise ValueError("本次语音授权已失效")
    if name == "get_status":
        if brief:
            return status(c)  # The automatic turn context never requests notebook contents.
        pending = next((step[:60] for scope, task, step, shown in s.book.notes()
                        if not shown and s.open and (scope, task) == (s.scope, s.task)), "")
        return dict(status(c), pending=pending)
    if name == "list_checkpoints":
        return {"notes":[dict(scope=sc, task=t, step=step, state=("待接续","已提示","已完成")[shown])
                         for sc,t,step,shown in s.book.notes()[:12]]}
    if name == "look_at_desk":
        state, jpeg = d.desk_frame(now)
        return {"status":state, "jpeg":jpeg} if jpeg else {"status":state}

    if name == "set_camera":
        if a["enabled"] != (d.sensors.mode == "camera"):
            op = "camera_on" if a["enabled"] else "camera_off"
            c.action(op, {"confirmed":True}, call.tab, now, speaking=True)
            if a["enabled"] and d.sensors.mode != "camera":
                return {"error":"camera_unavailable"}
            if a["enabled"] and call.tab == c.bridge.pet_tab:
                d.camera_tab = call.tab
    elif name == "start_task":
        if s.book.completed(a["scope"], a["task"]):
            raise ValueError("已完成的任务不能接续")
        c.start(a["task"], a["scope"], a["allow_phone"], speaking=True)
    elif name == "set_persona":
        c.action("persona", a, call.tab, now)
        call.persona = a["persona"]
    elif name == "save_checkpoint":
        c.act("save", step=a["step"], speaking=True)
        s.bookmark_notice("已存档：", a["step"])
    else:
        op = {"pause_task":"pause", "resume_task":"return" if s.state == "resting" else "resume",
              "stop_task":"stop", "finish_task":"finish", "set_snooze":"later",
              "set_thinking":"think" if a.get("enabled") else "cancel",
              "set_dnd":"dnd_on" if a.get("enabled") else "dnd_off",
              "cancel_reminder":"cancel", "extend_phone_permit":"allow"}[name]
        if name == "set_thinking" and not a["enabled"] and not status(c)["thinking"]:
            return status(c)
        if name == "set_dnd" and a["enabled"] == s.dnd:
            return status(c)
        if name == "extend_phone_permit" and not (s.phone_since is not None or s.card.kind == "phone"):
            raise ValueError("当前没有持机约定")
        c.act(op, seconds=a.get("minutes", 5)*60, speaking=True)
        if op in ("think", "dnd_on"):
            c.partner.sleep(s.card.title, off=op == "dnd_on")
    if name not in ("set_camera", "set_persona"):
        call.prompt = None
    call.task = s.task if s.open else ""
    return dict(status(c), ok=True)


def invoke(bridge, call, turn, name, args, *, brief=False):
    """Wait outside the controller; urgent revocations always have priority."""
    until = time.monotonic() + 6
    while not turn.is_set() and not call.stop.is_set():
        code, result = bridge.send(dict(op=RUN, call=call, turn=turn, name=name, args=args, brief=brief))
        if code != 200:
            return {"error":result.get("error","工具不可用")}
        if name != "look_at_desk" or result.get("status") != "waiting":
            return result
        if time.monotonic() >= until:
            bridge.send(dict(op=RUN, call=call, turn=turn, release=True), wait=False)
            return {"status":"frame_timeout"}
        turn.wait(.1)
    return {"error":"cancelled"}
