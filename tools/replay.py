"""Deterministic policy acceptance cases. No hardware, credentials, user DB or network."""
from __future__ import annotations
import argparse
import json
from pathlib import Path
import tempfile

from adapters.replay import dispatch, STORY, STEP, TASK
from adapters.sources import REPLAY, BOARD_SIM
from adapters.minicpm import Suggestion
from adapters.proactive import intervention_allowed, projection
from coach import VERSION
from coach.notebook import Notebook
from coach.session import Session


ROOT = Path(__file__).resolve().parents[1]


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def simulated(permit=False):
    s = Session(Notebook(), simulated=True)
    s.start(TASK,allow_once=permit)
    return s


def candidate():
    s = simulated()
    s.review.configure(authorized=True,connected=True)
    s.advance(3)
    s.observe(REPLAY.make(s,"eyes_closed",duration=2))
    s.advance(25)
    ev = REPLAY.make(s,"nod",duration=2,signals=("change","pause"))
    s.observe(ev)
    ticket = s.begin_review(ev.event_id)
    require(ticket is not None, "T08 必须实际存在一个在途模拟请求")
    answer = dict(event_id=ev.event_id, action="offer_bookmark", evidence=[ev.event_id],
                  message="需要保存吗？", needs_confirmation=True)
    return s, ticket, answer


def run_cases():
    data = json.loads((ROOT/"tests"/"fixtures"/"scenarios.json").read_text(encoding="utf-8-sig"))
    require(data["simulated"] is True, "仅允许模拟")
    findings = []

    def record(number, title, s, expected_count, detail, traces=None):
        summary = s.summary()
        require(summary["reminders"]==expected_count, f"{number} 提醒数异常 {summary}")
        require(summary["voice_count"]==0 and summary["model_calls"]==0, number+" 不应发声或联网")
        rows = traces or [row.export(True) for row in s.entries]
        findings.append(dict(id=number, title=title, simulated=True, detail=detail, expected=expected_count,
                             actual=summary["reminders"], records=len(rows), summary=summary, trace=rows))

    a,b = data["cases"][2:4]
    require([x[:-1] for x in a['steps']]==[x[:-1] for x in b['steps']] and a["allow"]!=b["allow"],
            "T03 对照样例必须只改变许可")
    for case in data['cases']:
        s = simulated(case["allow"])
        for step in case["steps"]:
            outcome = dispatch(s,step)
            require(outcome and outcome.decision.reason == step[-1],
                    f"{case['id']} / {step[1]} 期望 {step[-1]}，实际 {outcome}")
        record(case["id"],case["title"],s,case["prompts"],"各步动作和触发原因均核对")
        s.book.close()

    # Write a real, temporary SQLite file. Never import or update a personal notebook.
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp)/'synthetic.db'
        n = Notebook(path)
        s = Session(n,simulated=False)
        s.start(TASK)
        s.command("save",step=STEP)
        s.command("later")
        s.command("stop")
        rows = [t.export(True) for t in s.entries]
        n.close()
        n = Notebook(path)
        s = Session(n,simulated=False)
        require(s.start("其他任务",allow_once=False).decision.action=="silent","T06 跨任务")
        rows += [t.export(True) for t in s.entries]
        require(s.start(TASK,allow_once=False).decision.action=="show_bookmark","T06 未恢复")
        require(s.card.detail==STEP and s.due is None and s.phone_left==0, "T06 临时许可泄漏")
        s.command("rest")
        require(s.command("return").decision.action=="silent","T06 重复提示")
        rows += [t.export(True) for t in s.entries]
        s.command("progress_removed")
        require(not n.notes(),"T06 未删除")
        rows.append(s.entries[-1].export(True))
        record("T06","重开临时 SQLite，任务匹配与一次恢复",s,0,"换任务 0 次，同任务 1 次，再返回 0 次",rows)
        n.close()
        for key, pref, expected, detail in [
            ("T07a", None,"confirm_delay","空记忆先询问时长"),
            ("T07b", True,"offer_bookmark","已确认先问是否存进度"),
            ("T07c", False,"confirm_delay","撤销后恢复先询问时长")]:
            rows=[]
            if pref is not None:
                n = Notebook(path)
                s = Session(n,simulated=False)
                s.start(TASK,allow_once=False)
                s.command("preference_on" if pref else "preference_off")
                rows += [t.export(True) for t in s.entries]
                n.close()
            n = Notebook(path)
            s = Session(n,simulated=False)
            s.start(TASK,allow_once=False)
            require(s.command("almost").decision.action==expected,key+" 偏好选择错误")
            s.command("later")
            require(s.due==300,key+" 明确时长未优先")
            rows += [t.export(True) for t in s.entries]
            n.close()
            record(key,"同一句“还差一点”",s,0,detail+"，明确五分钟均优先",rows)

    for key, name in enumerate(["正常模拟响应","暂停","撤权","断网","超时","结束","勿扰","任务变化","取消","遮挡","休息","无证据"],1):
        s,ticket,payload = candidate()
        before = [e.export(True) for e in s.entries]
        if name=="暂停": s.command("pause")
        if name=="撤权": s.review.configure(authorized=False,connected=True)
        if name=="断网": s.review.configure(authorized=True,connected=False)
        if name=="超时": s.advance(8)
        if name=="结束": s.command("stop")
        if name=="勿扰": s.command("dnd_on")
        if name=="任务变化": s.start("另一个模拟任务",allow_once=False)
        if name=="取消": s.command("cancel")
        if name=="遮挡": s.observe(REPLAY.make(s,"unknown",quality="covered"))
        if name=="休息": s.command("rest")
        if name=="无证据": payload["evidence"]=["unrelated"]
        response = s.finish_review(ticket,payload)
        audit = s.last_review
        require((response is not None)==(key==1), "T08 "+name)
        require(s.finish_review(ticket,payload) is None,"T08 重放生效")
        if name in ("暂停","结束","休息"):
            require(s.observe(REPLAY.make(s,"reading")) is None, "T08 暂停后仍处理")
        if name in ("撤权","断网","暂停","结束","休息","勿扰"):
            require(s.begin_review(ticket.event) is None, "T08 产生新请求")
        traces = ([*before] if name=="任务变化" else [])+[e.export(True) for e in s.entries]
        record(f"T08-{key:02}","在途假响应 · "+name,s,1 if key==1 else 0,
               "正常对照生效一次，重复无效" if key==1 else "响应被丢弃，重放无效", traces)
        findings[-1]["mock"] = {"ticket_event": ticket.event, "case":name, "accepted": response is not None,
                                "real_requests":0,"repeat_accepted":False,"decision":audit.as_dict()}
        s.book.close()

    s = simulated()
    s.advance(12)
    ev = BOARD_SIM.make(s,"phone_held",duration=12,signals=("hand",),event_id="fixture-board-1")
    require(s.observe(ev).decision.action=="ask","T09 首次缺失")
    s.observe(BOARD_SIM.make(s,"disconnect",quality="disconnected"))
    s.observe(BOARD_SIM.make(s,"present"))
    require(s.observe(ev) is None and s.ignored["duplicate"]==1,"T09 重复事件")
    record("T09-sim","板卡模拟器断线重投",s,1,"只验证去重，不计入实机验收")
    s.book.close()

    # Explicit scheduled callback vs. a re-scheduled or cancelled callback (Stretchly).
    for k,command,expected in [("f","cancel",[]),("g","later",[540])]:
        s=simulated()
        s.command("later")
        s.advance(240)
        s.command(command)
        s.advance(60)
        require(not s.prompts,"旧回访被错误触发")
        s.advance(400)
        require([x[0] for x in s.prompts.values()]==expected,"更新后的到期时间错误")
        record("T05"+k,"第 4 分钟"+("取消" if not expected else "重新推迟"),s,len(expected),
               "第 300 秒未回访"+("，第 540 秒仅回访一次" if expected else "，第 700 秒仍无提醒"))
        s.book.close()

    # ProactiveAgent event schema. Distinguish proposed wait, veto, and no answer.
    for tag,kind in [("wait","model_wait"),("timeout","timeout")]:
        s,ticket,payload=candidate()
        original=s.entries[-1]
        if tag=="timeout":
            s.advance(8)
        payload.update(action="wait",needs_confirmation=False,message="等待")
        s.finish_review(ticket,payload)
        require(s.last_review.outcome==kind,tag)
        row=projection(original,s.last_review)
        require(row["agent_response"]==([] if tag=="wait" else None),"静默与超时混同")
        record("T08-"+tag,"模拟复核 · "+("主动等待" if tag=="wait" else "无可用结果"),
               s,0,"最终都安静，模型响应来源分列")
        findings[-1]["projection"]=row
        s.book.close()
    s=simulated(True)
    s.advance(12)
    e=REPLAY.make(s,"phone_held",duration=12,signals=("hand",))
    local=s.observe(e)
    fake=Suggestion(e.event_id,"ask",(e.event_id,),"询问",True)
    audit=intervention_allowed(e.event_id,fake,denied_by=local.decision.reason)
    require(s.begin_review(e.event_id) is None and audit.outcome=="local_veto" and
            audit.reason=="phone_allowed" and audit.final=="silent","手机许可未拦截询问")
    record("T03-veto","许可有效时注入错误的询问建议",s,0,"规则在执行前阻止，不把静默归功于模型")
    findings[-1]["projection"]=projection(local,audit)
    s.book.close()

    # KnowU-Bench's post-rejection distinction: one rejection is not forgetting.
    s=simulated()
    s.command("preference_on")
    require(s.command("almost",event_id="turn-01").decision.action=="offer_bookmark","缺少提议")
    s.command("decline")
    require(s.command("almost",event_id="turn-01") is None,"拒绝后重放仍提议")
    require(not s.book.notes() and s.due is None and s.book.prefers_save("报告"),"一次拒绝的作用域")
    rows=[t.export(True) for t in s.entries]
    s.start("另一份报告",allow_once=False)
    require(s.command("almost",event_id="turn-02").decision.action=="offer_bookmark","错误遗忘")
    rows.extend(t.export(True) for t in s.entries)
    record("T07-decline","这次不用，随后收到同一事件",s,0,"不追问、不保存，下次报告仍先询问进度",rows)
    s.book.close()

    # Memora-inspired invalidation: check outstanding requests, projected context and action.
    s,ticket,reply=candidate()
    # Recreate the pending review after the preference was confirmed.
    s.command("preference_on")
    s.advance(5)
    fresh=REPLAY.make(s,"nod",duration=3,signals=("pause","change"))
    s.observe(fresh)
    ticket=s.begin_review(fresh.event_id)
    require(ticket is not None,"缺少带偏好的在途请求")
    reply.update(event_id=fresh.event_id,evidence=[fresh.event_id])
    before=s.review_context()
    s.command("preference_off")
    require(s.review.pending is None and s.due is None and s.finish_review(ticket,reply) is None,
            "删除后执行迟到结果")
    require(before["preference_codes"] and not s.review_context()["preference_codes"],"删除后仍被引用")
    require(s.command("almost").decision.action=="confirm_delay","未恢复默认动作")
    record("T07-forget","删除偏好后重放旧响应",s,0,"清除在途请求，投影无旧偏好，动作恢复默认")
    findings[-1]["context_before"]=before
    findings[-1]["context_after"]=s.review_context()
    s.book.close()

    for k,kind in [("outage","disconnect"),("put-down","phone_down")]:
        s=simulated(True)
        s.advance(12)
        s.observe(BOARD_SIM.make(s,"phone_held",duration=12,signals=("hand",)))
        s.advance(13)
        s.observe(BOARD_SIM.make(s,kind,quality="disconnected" if kind=="disconnect" else "ok"))
        require(s.phone_left==(95 if kind=="disconnect" else 0),"断连与放回的许可状态错误")
        require((s.card.kind=="unknown")==(kind=="disconnect") and not s.recovered,"不得猜测恢复")
        s.advance(20)
        s.observe(BOARD_SIM.make(s,"present"))
        s.advance(12)
        action=s.observe(BOARD_SIM.make(s,"phone_held",duration=12,signals=("hand",)))
        require(action.decision.action==("wait" if kind=="disconnect" else "ask"),"重连后约定不一致")
        record("T09-"+k,"板端模拟 · "+("失联" if kind=="disconnect" else "放回"),
               s,int(kind=="phone_down"),"失联只中断证据，放回才撤销许可。二者都不记为恢复")
        s.book.close()

    s=simulated(True)
    for title,*step in STORY:
        out=dispatch(s,step)
        require(out and out.decision.reason==step[-1],"演示步骤不一致 "+title)
    require(s.card.detail==STEP and s.due is None,"演示未恢复")
    record("DEMO","桌面窗口默认引导演示",s,2,"12 步，取消后无补发，回到已保存步骤")
    s.book.close()
    return findings


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out",type=Path)
    args=cli.parse_args()
    rows=run_cases()
    print(f"模拟验证通过 {len(rows)}/{len(rows)} · 仅本地规则与假响应 · 模型请求 0")
    for r in rows:
        print(f'{r["id"]:9} {r["title"]} · 屏幕询问 {r["actual"]}/{r["expected"]} · {r["detail"]}')
    if args.out:
        args.out.parent.mkdir(parents=True,exist_ok=True)
        args.out.write_text(json.dumps(dict(version=VERSION,simulated=True,cases=rows),
                              ensure_ascii=False,indent=2)+"\n",encoding="utf-8")


if __name__ == "__main__":
    main()
