"""固定版vercel-workflowの実行環境で、通信せずに開始前後のイベントを再生する。"""
import asyncio
from types import SimpleNamespace
import unittest

from vercel.workflow._internal import runtime as rt
from solver.background import create_after_receipt, receipt_key, wf


class ReceiptReplayTests(unittest.TestCase):
    def test_expiry_no_step_and_duplicate_receipts_one_step(self):
        w = rt.w
        rid, digest = 'wrun_TEST1', 'a' * 64
        encoder = rt.ser.PayloadEncoder()
        run = SimpleNamespace(run_id=rid, workflow_name=create_after_receipt.workflow_id,
                              input=encoder.encode(rt.ser.argument_array([{'staff': []}, None, digest], {})))
        events = []

        async def replay():
            ctx = rt.WorkflowOrchestratorContext(
                events.copy(), run_id=rid, seed=rid, started_at=1700000000000, registry=wf,
                workflow_info=rt.WorkflowInfo(rid, run.workflow_name, None, '', {}))
            result = ctx.run_workflow(run)
            return list(ctx.suspensions.values()), result

        def record_attributes():
            pending, result = asyncio.run(replay())
            self.assertIsNone(result)
            attr, = [v for v in pending if isinstance(v, rt.Attributes)]
            data = w.AttrSetEventData(changes=attr.changes, writer=w.WorkflowAttributeWriter())
            events.append(w.AttrSetEvent(correlation_id=attr.correlation_id, event_data=data))

        record_attributes()
        waiting, _ = asyncio.run(replay())
        hook, = [v for v in waiting if isinstance(v, rt.Hook)]
        timer, = [v for v in waiting if isinstance(v, rt.Wait)]
        self.assertEqual(hook.token, receipt_key(rid, digest))
        events.extend([
            w.HookCreatedEvent(correlation_id=hook.correlation_id, event_data=w.HookCreatedEventData(token=hook.token)),
            w.WaitCreatedEvent(correlation_id=timer.correlation_id, event_data=w.WaitCreatedEventData(resume_at=timer.resume_at))])
        expired = w.WaitCompletedEvent(correlation_id=timer.correlation_id)
        events.append(expired)
        pending, result = asyncio.run(replay())
        self.assertEqual(pending, [])
        self.assertEqual(rt.ser.hydrate(result, what='result'), {'startExpired': True})

        events.pop()
        data = w.HookReceivedEventData(token=hook.token, payload=encoder.encode({}))
        ack = w.HookReceivedEvent(correlation_id=hook.correlation_id, event_data=data)
        events.extend([ack, ack])
        record_attributes()
        events.append(expired)
        record_attributes()
        pending, _ = asyncio.run(replay())
        step, = pending
        self.assertIsInstance(step, rt.Suspension)
        output = {'status': 'OPTIMAL', 'seconds': 1, 'assignments': {'s0': {'1': 'off'}}}
        events.append(w.StepCompletedEvent(correlation_id=step.correlation_id,
                                           event_data=w.StepCompletedEventData(result=encoder.encode(output))))
        pending, result = asyncio.run(replay())
        self.assertEqual(pending, [])
        self.assertEqual(rt.ser.hydrate(result, what='result')['best'], output)
