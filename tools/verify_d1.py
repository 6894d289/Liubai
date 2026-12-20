"""Check existing D1 evidence only; never opens the camera or a network connection."""
from datetime import datetime
import csv
import json
from pathlib import Path
from statistics import mean
import sys

from .camera_report import summarize

BASE = Path(__file__).resolve().parents[1] / 'reports'


def read_rows(path):
    with path.open(encoding='utf-8-sig') as f:
        rows = list(csv.DictReader(f))
    times = [float(r['elapsed_s']) for r in rows]
    if len(rows) < 2 or times != sorted(set(times)) or not 299 <= times[-1] <= 302:
        raise ValueError(f'采样时长或时间顺序异常 {path.name}')
    if any(not 0 < float(r['available_mib']) <= float(r['physical_mib']) or
           abs(float(r['commit_pct']) - 100 * float(r['commit_mib']) / float(r['limit_mib'])) > .03
           for r in rows):
        raise ValueError('采样值异常')
    return rows


def ranges(rows, field):
    series = [float(row[field]) for row in rows if row[field]]
    return ' / '.join(f'{n:,.2f}' for n in (min(series), mean(series), max(series)))


def verify(folder=BASE):
    def load(name):
        return json.loads((folder / name).read_text(encoding='utf-8-sig'))
    env = load("environment.json")
    contract = load("D1-contract.json")
    if contract["network_calls"] or contract["model_calls"] or len(set(contract["rejections"])) != 6:
        raise ValueError("模拟校验异常")
    idle, camera = [read_rows(folder / f"{k}-5min.csv") for k in ('baseline', 'camera')]
    summary = summarize(folder/'camera-5min.csv')
    logs = (folder/'camera-probe.txt').read_text(encoding='utf-8-sig')
    if ("Camera released True" not in logs or "reason completed" not in logs
            or not summary["good"] or summary["failed"] or summary["effective_fps"] < 3):
        raise ValueError("相机基线未通过，请仅核对已有记录，禁止自动重开")
    if len(idle) != 61 or len(camera) < 59 or summary != load("camera-summary.json"):
        raise ValueError("缺少采样或汇总与原始计数不一致")
    if datetime.fromisoformat(idle[-1]['local_time']) >= datetime.fromisoformat(camera[0]['local_time']):
        raise ValueError('空载采样与相机测试重叠')
    for rows in (idle, camera):
        if (max(float(r['commit_pct']) for r in rows) > 95 or
                min(float(r['available_mib']) for r in rows) < 819.2):
            raise ValueError("有样本越过试验预警线，需人工核对持续时间")
    print('D1 本地基线与模拟格式校验通过。未校验真人识别、模型权限或 API 返回。')
    print('空载采样数', len(idle), '相机采样数', len(camera))
    print('工作进程有效取帧', summary['good'], '失败', summary['failed'],
          '每秒', summary['effective_fps'], '首帧秒数', summary['first_read_s'])
    for k, a, b in (('可用物理内存 MiB', 'available_mib', 'available_mib'),
                    ('系统提交量 MiB', 'commit_mib', 'commit_mib'),
                    ('提交占比 %', 'commit_pct', 'commit_pct'),
                    ('系统 CPU %', 'cpu_pct', 'system_cpu_pct')):
        print(k, ranges(idle, a), '|', ranges(camera, b))
    for k in ('private_ws_mib', 'working_set_mib', 'private_mib', 'process_cpu_pct'):
        print(k, ranges(camera, k))
    print('快照环境变量存在 MAP 密钥', env["map_key_in_expected_environment_variable"])


if __name__ == '__main__':
    try:
        verify()
    except (KeyError, ValueError, OSError) as exc:
        print("证据不完整", exc, file=sys.stderr)
        raise SystemExit(1)
