import struct,sys,json,hashlib,subprocess
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from adapters.maix import Detection,encode,decode
from tools.replay import simulated
from tests.reference.maix_pure import encode_objs,decode_objs
objs=(Detection(11,22,33,44,67,.875),Detection(-9,4,51,43,0,.75))
orig=encode_objs(objs)
assert orig == encode(objs) and decode(orig)==objs and len(orig)==28
try:
    res=decode_objs(orig)
    raise RuntimeError("Unexpected decoder result: "+str(res))
except struct.error as e:
    issue=str(e)
upstream=json.loads(subprocess.check_output(['node','--disable-warning=ExperimentalWarning','tests/reference/check.mjs']))
for ex in upstream:
    s=simulated()
    s.command("later")
    s.advance(240)
    if ex["action"]=="cancel":
        s.command('cancel')
    if ex["action"]=="replace":
        s.command('later')
    s.advance(60)
    assert len(s.prompts)==len(ex["at_300s"])
    s.advance(400)
    assert len(s.prompts)==len(ex["after_700s"])
    ex["local_prompt_times"]=[t for t,_ in s.prompts.values()]
    assert ex["local_prompt_times"]=={"due":[300],"cancel":[],"replace":[540]}[ex["action"]]
    s.book.close()
print(json.dumps(dict(simulated=True,device=False,maix=dict(encoding='<hhHHHf',references=2,
    bytes=len(orig),payload_hex=orig.hex(),upstream_decode_error=issue,local_roundtrip_equal=decode(orig)==objs),
    stretchly=upstream,scope='Original Scheduler with node:test mock timers. Pure encode_objs/decode_objs only. No GUI or hardware imported.'),
    indent=2,ensure_ascii=False))

