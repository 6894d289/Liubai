"""Local regression scenarios shared by policy and board compatibility tests."""
import json
from pathlib import Path
import tempfile

from adapters.replay import dispatch, STORY, STEP, TASK
from adapters.sources import BOARD_SIM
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
    record("DEMO","工作台默认引导演示",s,2,"12 步，取消后无补发，回到已保存步骤")
    s.book.close()
    return findings
