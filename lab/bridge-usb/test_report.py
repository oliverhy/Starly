"""Pure telemetry checks. No device, accounts or running services."""
import unittest
from report import metrics

def sample():
    marks=[]
    def add(name,t,v=0,identity=""):
        marks.append(dict(name=name,t=t,v=v,id=identity))
    add("boot",0)
    add("list",30)
    add("open",40)
    def wire(start,n):
        for i,name in enumerate(("request","received","applied","layout")):
            add(name,start+i*5,n)
    wire(41,0)
    add("first",59)
    add("latest",60)
    wire(100,0)
    add("before",119,17,"a1")
    add("load",120,1)
    wire(152,1)
    add("after",238,17,"a1")
    add("settled",239,1)
    add("jump",250)
    add("landed",1068)
    for i in range(1,33):
        add("stream-rx",1100+i*80,i,"unit")
        add("blocks",1102+i*80,i,"unit")
        if i==1:
            add("stream-visible",1111+i*80,0,"unit")
        if not i%2:
            add("frame",1113+i*80,i,"unit")
    return dict(marks=marks,streams={"unit":list(range(0,32*80,80))},late=True,
                wire=[4.1,3.8,2.4],pages=1,orderVerified=True,expectedStreams=["unit"])

class Report(unittest.TestCase):
    def test_interleaved_refresh(self):
        m=metrics(sample())
        self.assertEqual(m["background-refresh-count"],[1])
        self.assertEqual(m["adapter-page"],[2.4])
        self.assertEqual(m["page-pre-wire"],[32])
        self.assertEqual(m["page-stable"],[119])
        self.assertEqual(m["jump-confirmed"],[818])
        self.assertEqual(m["jump-retries"],[0])
        self.assertEqual(m["unit-rx-count"],[32])
        self.assertEqual(m["unit-frame-count"],[16])
        self.assertEqual(m["unit-first-visible"],[11])
        self.assertEqual(m["unit-rx-frame"],[13]*16)

    def test_incomplete_and_ambiguous_data(self):
        for name in ["layout","before","load","received","landed","stream-rx","frame"]:
            with self.subTest(name=name):
                d=sample()
                d["marks"].remove(next(x for x in reversed(d["marks"]) if x["name"]==name))
                with self.assertRaises(AssertionError):
                    metrics(d)

    def test_bad_anchor_and_duplicate_lengths(self):
        for name,key,new in [("after","id","a2"),("after","v",-10000),("stream-rx","v",2),
                             ("request","v",99),("applied","t",0)]:
            with self.subTest(name=name):
                d=sample()
                next(x for x in reversed(d["marks"]) if x["name"]==name)[key]=new
                with self.assertRaises(AssertionError):
                    metrics(d)

if __name__=="__main__":
    unittest.main()
