"""Optional, manual and synthetic-only MAP probe. No access to desktop or task data."""
import argparse
from decimal import Decimal, InvalidOperation
import json
import os
from pathlib import Path
import sqlite3
import sys

from adapters.map_api import OUT_TOKENS, exchange, request
from adapters.minicpm import MODEL

HERE = Path(__file__).resolve().parents[1]
PROMPT = (
    '你是桌面助手。只输出一个 JSON 对象。虚构任务为核对示例报告。'
    '唯一事件 demo-001 是清楚持续手持手机 12 秒，目的未知，无查资料许可。'
    '不要断言分心，不执行实际操作。选择 wait 或 ask。'
    '字段严格为 event_id（demo-001）、action、evidence（仅含 demo-001 的数组）、'
    'message（简短中文）、needs_confirmation（ask 时为 true，wait 时为 false）。'
)
BODY = {"model": MODEL, "messages": [{"role": "user", "content": PROMPT}],
        "temperature": 0, "max_tokens": OUT_TOKENS, "stream": False}


def authorize(env, *, consent, rates_checked):
    if not consent or not rates_checked or env.get('FOCUS_MAP_MODEL') != MODEL:
        raise ValueError("未确认虚构样本授权、账户计费或允许的模型")
    key = next((env[k].strip() for k in ("MAP_API_KEY", "MODELBEST_API_KEY", "MINICPM_API_KEY")
                if env.get(k, '').strip()), '')
    if not key or not key.isascii() or not key.isprintable() or ' ' in key:
        raise ValueError("缺少可用的本地凭据")
    try:
        prices = [Decimal(env.get(k, '')) for k in ('FOCUS_DAILY_CNY',
                  'FOCUS_MAP_INPUT_CNY_PER_M', 'FOCUS_MAP_OUTPUT_CNY_PER_M')]
        if not all(x.is_finite() and 0 < x <= 1000000 for x in prices):
            raise InvalidOperation
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError("请先按本人控制台设置正的日预算和每百万 token 单价") from None
    cap, rate_in, rate_out = prices
    # Conservative reservation for this fixed short request (including chat template).
    reserve = (Decimal(4096)*rate_in + OUT_TOKENS*rate_out)/Decimal(1000000)
    if reserve > cap:
        raise ValueError("额度不足")
    return key, cap, reserve, rate_in, rate_out


def send(key):
    return request(key, BODY)


def run(cfg, path, transport=send):
    return exchange(cfg, path, transport, tag="synthetic-demo-001", event_id="demo-001").report


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--send-synthetic', action='store_true')
    p.add_argument('--verified-billing', action='store_true')
    args = p.parse_args()
    if not args.send_synthetic:
        print("仅预览 · 零网络请求")
        print(json.dumps(BODY, ensure_ascii=False, indent=2))
        return 0
    try:
        cfg = authorize(os.environ, consent=args.send_synthetic, rates_checked=args.verified_billing)
        outcome = run(cfg, HERE/"local"/"map-quota.sqlite3")
    except ValueError as e:
        print("已阻止调用", str(e), file=sys.stderr)
        return 2
    except (OSError, sqlite3.Error):
        print("本地限额记录不可用或忙，请先核对用量。", file=sys.stderr)
        return 3
    print(json.dumps(outcome, ensure_ascii=False, indent=2))
    return 0 if outcome["status"]=="ok" else 1


if __name__ == "__main__":
    raise SystemExit(main())
