"""Summarise phone monotonic timings. Compare only identical scenarios."""
import json
import statistics
import math
from pathlib import Path
import sys
from collections import defaultdict

def percentile(rows, q):
    return sorted(rows)[math.ceil(q*len(rows))-1]

def sample(path):
    raw=json.loads(path.read_text(encoding="utf-8"))
    if not __debug__:
        raise RuntimeError("report requires assertions; run without -O")
    return metrics(raw,path)

def metrics(raw,path="synthetic"):
    marks=raw['marks']
    by_name=defaultdict(list)
    for m in marks:
        by_name[m['name']].append(m)
    def pick(name, key=None):
        rows=by_name[name]
        return rows if key is None else [x for x in rows if x['id']==key]
    def t(name, i=0):
        return pick(name)[i]['t']
    out=defaultdict(list)
    out['boot-list']=[t("list")-t("boot")]
    out['open-visible']=[t("first")-t("open")]
    out['open-newest']=[t("latest")-t("open")]
    out['open-wire']=[t("received")-t("request")]
    out['open-apply']=[t("applied")-t("received")]
    out['open-layout']=[t("layout")-t("open")]
    out['open-post-wire']=[t('latest')-t('received')]
    loads=pick("load")
    assert raw.get('pages',len(loads))==len(loads),path
    assert raw.get('orderVerified',True),path
    assert sorted(raw.get('expectedStreams',raw['streams']))==sorted(raw['streams']),path
    requests=pick('request')
    assert requests and requests[0]['v']==0, path
    assert [x['v'] for x in requests if x['v']!=0]==list(range(1,len(loads)+1)), path
    out['background-refresh-count']=[len(requests)-1-len(loads)]
    out['late-at-800ms']=[int(raw['late'])]
    if pick('jump'):
        assert len(pick('jump'))==len(pick('landed'))==1, (path,'landing missing')
        out['jump-confirmed']=[t('landed')-t('jump')]
        out['jump-retries']=[len(pick('retry-edge'))]
    if raw.get('wire'):
        assert len(raw['wire'])==len(requests),path
        out['adapter-first']=[raw['wire'][0]]
        out['adapter-page']=[ms for m,ms in zip(requests,raw['wire']) if m['v']>0]
    # A 30 s tail refresh can be interleaved with older-page requests.
    # Only the first recording version tagged refresh applies with the UI's
    # current page. In that version match each apply to its ordered receive.
    indexed={}
    for name in ('request','received','applied','layout'):
        rows=pick(name)
        assert len(rows)==len(requests), (path,name,len(rows),len(requests))
        if name in ('applied','layout') and not pick('jump'):
            rows=[r for r,x in zip(rows,pick('received')) if x['v']>0]
        else:
            rows=[r for r in rows if r['v']>0]
        assert [x['v'] for x in rows]==list(range(1,len(loads)+1)), (path,name)
        indexed[name]=rows
    assert all(len(pick(name))==len(loads) for name in ('before','after','settled')),path
    for i,load in enumerate(pick("load")):
        a,b=pick('before')[i],pick('after')[i]
        n=i+1
        assert a['id']==b['id'] and a['id'] and a['v']>-9900 and b['v']>-9900, (path,a,b)
        out['anchor-drift-vp'].append(abs(a['v']-b['v']))
        req,rx,applied,layout=(indexed[name][i]['t'] for name in indexed)
        assert pick('settled')[i]['v']==n==load['v'],(n,path)
        assert load['t']<=req<=rx<=applied<=layout<=t("settled",i),(path,n)
        out['page-pre-wire'].append(req-load['t'])
        out['page-wire'].append(rx-req)
        out['page-apply'].append(applied-rx)
        out['page-layout'].append(layout-load['t'])
        out['page-stable'].append(t("settled",i)-load['t'])
        if pick('prepend'):
            steps=[pick(name)[i] for name in ('plan','insert','prepend')]
            assert all(m['v']==n for m in steps),(path,n,steps)
            plan,insert,prepend=[m['t'] for m in steps]
            assert rx<=plan<=insert<=prepend<=applied,(path,n,steps)
            out['received-to-plan'].append(plan-rx)
            out['plan-to-insert'].append(insert-plan)
            out['insert-to-prepend'].append(prepend-insert)
            out['prepend-to-apply'].append(applied-prepend)
    if len(loads)>=120:
        for start in (0,54,108):
            for key in ('page-wire','page-apply','page-layout','page-stable','received-to-plan',
                        'plan-to-insert','insert-to-prepend','prepend-to-apply'):
                if key in out:
                    out[f'{start+1}-{start+12}/{key}']=out[key][start:start+12]
    for key,schedule in raw['streams'].items():
        assert len(schedule)=={'unit':32,'burst':64}[key],(path,key)
        rx=pick('stream-rx',key)
        frames=pick('frame',key)
        blocks=pick('blocks',key)
        assert len(rx)>=len(schedule) and frames and blocks,(key,len(rx),len(frames),len(blocks))
        # End-of-turn confirmation may repeat the same length; use first occurrence.
        growing=rx[:len(schedule)]
        lengths={m["v"]:m["t"] for m in growing}
        assert len(lengths)==len(schedule) and list(lengths)==sorted(lengths)
        prefix=key+'-'
        out[prefix+'rx-count']=[len(growing)]
        out[prefix+'block-count']=[sum(m['v'] in lengths for m in blocks)]
        output=[m for m in frames if m['v'] in lengths]
        assert output and output[-1]['v']==growing[-1]['v'], (path, key, output[-2:],growing[-1])
        assert all(m['t']>=lengths[m['v']] for m in output),(path,key,'time reversal')
        assert all(a['v']<b['v'] for a,b in zip(output,output[1:])),(path,key,'UI regression')
        out[prefix+'frame-count']=[len(output)]
        out[prefix+'first']=[output[0]['t']-growing[0]['t']]
        out[prefix+'first-visible']=[pick('stream-visible',key)[0]['t']-growing[0]['t']]
        out[prefix+'rx-frame']=[m['t']-lengths[m['v']] for m in output]
        out[prefix+'last']=[output[-1]['t']-growing[-1]['t']]
        for name,seq in [('rx',growing),('frame',output)]:
            out[prefix+name+'-gap']=[b['t']-a['t'] for a,b in zip(seq,seq[1:])]
        out[prefix+'injection-gap']=[b-a for a,b in zip(schedule,schedule[1:])]
    return out

def report(folder):
    groups={}
    fingerprints={}
    for f in sorted(folder.glob('*-build-rust-*.json')):
        raw=json.loads(f.read_text(encoding="utf-8"))
        key=f.stem.split('-',1)[1]
        shape=(raw['exe'], raw['bytes'], raw.get('transport','usb-adapter'),
               len([x for x in raw['marks'] if x['name']=='load']),sorted(raw['streams']))
        if fingerprints.setdefault(key,shape)!=shape:
            raise ValueError(f'mixed runs for {key}')
        values=groups.setdefault(key,defaultdict(list))
        for name,seq in sample(f).items():
            values[name].extend(seq)
    if not groups: raise ValueError('empty folder')
    for key,values in groups.items():
        print(key, 'count / median / p95 / max')
        for k,v in values.items():
            if v:
                print(f'{k:28s} {len(v):6d} {statistics.median(v):9.2f} {percentile(v,0.95):9.2f} {max(v):9.2f}')

if __name__=='__main__':
    for name in sys.argv[1:]:
        report(Path(name))
