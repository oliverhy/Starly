"""Differential streaming and eviction checks; no process, socket or file I/O."""
from __future__ import annotations
import random
import unittest
from unittest.mock import patch

from pc import bridge_runtime as rt
from pc.sync_runtime import ThreadReplay


class NativeReplayTests(unittest.TestCase):
    def test_lru_budget_and_arbitrary_resumes_match(self):
        rng = random.Random(253)
        limits = {"threads":5,"events":7,"max_bytes":24576,"global_bytes":44500}
        with patch.object(rt,"core",None):
            reference = ThreadReplay(**limits)
        actual = ThreadReplay(**limits)
        ids = ["t"+str(i) for i in range(8)]
        cursors = {key:[0] for key in ids}
        for i in range(1200):
            thread = ids[(i//14)%8 if i%5 else rng.randrange(8)]
            if i%17==0:
                reference.invalidate(thread)
                actual.invalidate(thread)
            if i%7==0:
                base = reference.snapshot_cursor(thread)
                self.assertEqual(actual.snapshot_cursor(thread),base)
                cursors[thread].append(base)
            length = 8500 if i%41==0 else 20 if i%13==0 else 860+i%300
            msg={"id":thread,"updatedAt":i,"messages":[{"text":"字⭐️📎"*length+str(i),"id":"m"}]}
            delta=reference.append(thread,msg)
            self.assertEqual(actual.append(thread,msg),delta)
            self.assertEqual(actual.total_bytes,reference.total_bytes)
            self.assertEqual(actual.window_bytes,reference.window_bytes)
            self.assertEqual(list(actual.windows),list(reference.windows))
            for at in (cursors[thread][-1],rng.choice(cursors[thread]),i,delta['contentSequence']):
                self.assertEqual(reference.after(thread,at),actual.after(thread,at))
            cursors[thread].append(delta['contentSequence'])
            if i%13==0:
                for k in ids:
                    self.assertEqual(actual.cursor(k),reference.cursor(k))
                    self.assertEqual(list(actual.windows.get(k,[])),list(reference.windows.get(k,[])))

    def test_growing_text_keeps_one_full_copy_and_reconstructs_unicode(self):
        j=ThreadReplay()
        start=j.snapshot_cursor("one")
        rows=[j.append("one", {"changed":i,"text":"测📎"*800+"😄"*i}) for i in range(64)]
        self.assertEqual(j.after("one",start),rows)
        if rt.core:
            n=j.windows["one"]
            self.assertIsInstance(n,rt.ReplayWindow)
            self.assertLess(n.stored()*8,j.total_bytes)
            n.close()
            self.assertIsNone(j.after("one",start))
            self.assertEqual(j.total_bytes,0)
            self.assertGreater(j.snapshot_cursor("one"),rows[-1]["contentSequence"])

    def test_failed_promotion_never_manufactures_a_replay(self):
        j=ThreadReplay()
        old=j.snapshot_cursor("a")
        at=j.snapshot_cursor("b")
        j.append("a",{"text":"unchanged"})
        j._core=object()
        with patch.object(rt.ReplayWindow,"__init__",side_effect=rt.NativeUnavailable("test")):
            row=j.append("a",{"text":"x"*2048})
        self.assertIsNone(j.after("a",old))
        self.assertEqual(j.after("b",at),[])
        self.assertEqual(j.after("a",row["contentBase"]),[row])
        self.assertEqual(j.total_bytes,sum(j.window_bytes.values()))
