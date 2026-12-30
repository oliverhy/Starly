"""Opt-in diagnostics: only row class, byte counts and policy CPU time."""
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path
from adapter import Core, isolated
from verify import setup


class Probe(Core):
    def prepare(self, ptr, length, offset, size):
        now=time.perf_counter()
        out=super().prepare(ptr,length,offset,size)
        self.spent+=time.perf_counter()-now
        self.sent+=length
        return out


def main():
    with tempfile.TemporaryDirectory(prefix="starly-detached-profile-") as temp:
        root=Path(temp)
        path,*_=setup(root,sys.argv[1])
        code=isolated(root)
        original=code._prepare_rollout_row
        counts=Counter()
        def prepare(p,data,b,at):
            row=original(p,data,b,at)
            k=data["payload"].get("type")
            if k in ("item_started","item_completed"):
                k=data["payload"]["item"].get("type")
            if k not in {"Reasoning","FileChange","CommandExecution","ImageView","AgentMessage",
                          "UserMessage","SubAgentActivity","message","agent_message","McpToolCall"}:
                k="other"
            counts[(k,row.get("cacheable",True))]+=1
            return row
        code._prepare_rollout_row=prepare
        core=Probe(Path(sys.argv[2]),path,code)
        try:
            anchor=""
            for i in range(5):
                core.spent=core.sent=0
                counts.clear()
                t=time.perf_counter()
                out=core.run("page",before=anchor if i in (2,4) else "")
                print(i,round((time.perf_counter()-t)*1000),round(core.spent*1000),core.sent,
                      [out[x] for x in ("bytesRead","hits","decoded")],counts.most_common(8))
                if i==0:anchor=(out["page"]["historyCursor"] or out["page"]["contextCursor"]).partition(":")[2]
        finally:
            core.close()


if __name__=="__main__":
    main()
