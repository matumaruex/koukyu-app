"""画面を離れても、氏名を含まない入力で作成を継続する。"""
import asyncio
from dataclasses import dataclass
from vercel import workflow
from solver.background_normal import create_normal

wf = workflow.Workflows()

@wf.step
async def calculate(request):
    from time import monotonic
    from solver.service import dispatch
    # エラーの詳細には勤務情報が混ざる場合があるので記録しない。
    try:
        started = monotonic()
        result = await asyncio.to_thread(dispatch, request)
        if type(result.get('seconds')) not in (int, float) or result['seconds'] < 0:
            result['workerSeconds'] = monotonic() - started
        return result
    except Exception:
        return {'status': 'WORKER_ERROR', 'seconds': 0}

@wf.workflow
async def create_schedule(mode, raw, policy, initial, access_hash):
    # 属性は暗号化されないため、ランダムな鍵のハッシュのみを記録する。
    await workflow.set_attributes(access_hash=access_hash)
    return await _compute(raw, initial)


@dataclass
class StartReceipt(workflow.BaseHook):
    """端末が作成IDを保存した後にだけ送る。勤務情報は含めない。"""


def receipt_key(run_id, digest):
    return f'koukyu-start-{run_id}-{digest}'


async def wait_for_receipt(key):
    async with StartReceipt.wait(token=key) as receipt:
        received = asyncio.ensure_future(receipt)
        expiry = asyncio.create_task(workflow.sleep('2m'))
        done, pending = await asyncio.wait((received, expiry), return_when=asyncio.FIRST_COMPLETED)
        for task in pending:
            task.cancel()
        if received not in done:
            await expiry
            return False
        await received
        return True


@wf.workflow
async def create_after_receipt(raw, initial, access_hash):
    # 旧版の実行履歴の再生順序を変えないよう、新しい入口だけで確認を待つ。
    await workflow.set_attributes(access_hash=access_hash, receipt='waiting')
    key = receipt_key(workflow.get_workflow_metadata().run_id, access_hash)
    if not await wait_for_receipt(key):
        return {'startExpired': True}
    await workflow.set_attributes(receipt='received')
    return await _compute(raw, initial)


async def _compute(raw, initial):
    async def progress(stage):
        # 氏名・勤務内容を属性（暗号化されない）には含めない。
        await workflow.set_attributes(stage=stage if stage in ('conditions', 'overtime', 'overtime_fairness', 'placement', 'improvement') else 'conditions')
    return await create_normal(raw, initial, calculate, progress=progress)
