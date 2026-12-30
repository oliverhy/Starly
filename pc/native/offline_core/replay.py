"""Deterministic public event replay: never instantiate a server or dispatch requests."""
from __future__ import annotations
from copy import deepcopy
from types import SimpleNamespace
from adapter import THREAD

NOW = 1789900000


def frames(seed, frames=60, batch=8):
    # Fixed logical clock; each group is what would be flushed after 80 ms.
    # Real assistant text is chopped into UTF-8-safe chunks, not claimed as a
    # capture of token boundaries or a measurement of the model/network.
    text = "\n".join(m["text"] for m in seed["messages"] if m["role"] == "assistant" and m.get("text"))
    if not text:
        text="示例文本 English 📈\n一二三\n"
    needed=frames*batch*5
    text=(text*(1+needed//len(text)))[:needed]
    def evt(method, i=0, **params):
        return {"method":method,"params":{"threadId":THREAD,"turnId":"replay",**params},
                "now":NOW+i*80//1000}
    yield [evt("turn/started")]
    yield [evt("item/started",item={"id":"cmd","type":"commandExecution","command":"rg --files"})]
    yield [evt("item/completed",item={"id":"cmd","type":"commandExecution","exitCode":1,"durationMs":22})]
    for i in range(frames):
        yield [evt("item/agentMessage/delta",i,itemId="live-text",phase="final_answer",
                   delta=text[j*5:j*5+5]) for j in range(i*batch,(i+1)*batch)]
    yield [evt("item/completed",frames,item={"id":"live-text","type":"agentMessage","text":text})]
    yield [evt("turn/completed",frames,turn={"id":"replay","status":"completed"})]


def prepare(code, events):
    """Delegate only structured labels, Markdown and resource policy to Bridge."""
    out=[]
    for event in events:
        method=event["method"]
        p=event["params"]
        if method not in ("turn/plan/updated","item/started","item/completed"):
            out.append(event)
            continue
        event=dict(event)
        turn_id=p.get("turn",{}).get("id",p.get("turnId",""))
        item=p.get("item",{})
        if method=="turn/plan/updated":
            item={"type":"plan","id":"public-plan:"+turn_id,"plan":p.get("plan")}
        activity=code._structured_timeline_activity(item,turn_id,event["now"],method=="item/completed")
        if activity is not None:
            detail=code.public_activity_detail(activity["activityKind"],activity["activityStatus"],p.get("item",{}))
            code.activity_details.remember(THREAD,activity,detail)
            event["activity"]=activity
        role,text,images,resources=code._item_content(item)
        if role and (text or images or resources):
            event["content"]={"role":role,"text":text,"images":images,"resources":resources}
        # Neither private arguments nor raw command output enter the reducer.
        event["params"]={**p,"item":{k:v for k,v in item.items() if k in ("id","type","phase")}}
        out.append(event)
    return out


class NativeReplay:
    def __init__(self,core,seed=None):
        self.core=core
        self.core.run("stream_reset",seed=seed)
    def flush(self,events,snapshot=False):
        if len(events)>1 and events[0]["method"]=="item/agentMessage/delta":
            first=events[0]
            p=first["params"]
            if (p.get("threadId") and p.get("itemId") and "item" not in p and "turn" not in p and
                    all(ev["method"]==first["method"] and ev["now"]==first["now"]
                        and "item" not in ev["params"] and "turn" not in ev["params"]
                        and ev["params"].get("threadId")==p["threadId"]
                        and ev["params"].get("itemId")==p["itemId"]
                        and ev["params"].get("turnId")==p.get("turnId")
                        and ev["params"].get("phase")==p.get("phase") for ev in events)):
                return self.core.run("tokens",event=first,
                    parts=[ev["params"].get("delta","") for ev in events],snapshot=snapshot)
        return self.core.run("stream",events=prepare(self.core.code,events),snapshot=snapshot)


class ReferenceReplay:
    def __init__(self,code,seed=None):
        from pc.starly_bridge import BridgeServer
        self.sign=BridgeServer
        self.code=code
        self.client=code.CodexAppServerClient()
        if seed is not None:
            self.client.native_details[THREAD]=deepcopy(seed)
        self.last_meta=None
        self.last={}
        self.now=NOW
        self.clock=SimpleNamespace(time=lambda:self.now)

    def flush(self,events,snapshot=False):
        old=self.code.time
        try:
            self.code.time=self.clock
            for event in events:
                self.now=event["now"]
                self.client.consume_native_event(event["method"],event["params"])
        finally:
            self.code.time=old
        detail=self.client.cached_native_detail(THREAD)
        result={"version":self.client.native_versions.get(THREAD,0),"delta":None}
        if not detail:
            return result
        # Same two passes as _publish_rollout_detail, before phone-specific
        # resource grants, encryption or socket handling.
        current=self.sign._message_signatures(detail)
        changed=[m for m in detail["messages"]
                 if self.last.get(self.sign._message_id(m))!=self.sign._message_signature(m)]
        meta={k:v for k,v in detail.items() if k!="messages"}
        if meta!=self.last_meta or changed:
            result["delta"]={**meta,"messages":changed}
            self.last_meta=meta
            self.last=current
        if snapshot:
            result["snapshot"]=detail
        return result


def live_view(page):
    """Same live ids plus an overlapping historical row and two new items."""
    live=deepcopy(page)
    rows=live["messages"]
    live["messages"]=[row for i,row in enumerate(rows) if i%3 != 0]
    for m in live["messages"]:
        if m.get("role")=="assistant":
            m["id"]="abcde123"*3
            break
    stamp=rows[-1]["timestamp"] if rows else NOW
    live["messages"].extend([{"id":f"extra-{i}","role":"assistant","text":"增量 "+str(i),
                              "timestamp":stamp+i,"turnId":"new","images":[],"resources":[]}
                             for i in range(2)])
    return live
