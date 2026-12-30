"""Read-only comparison of two USB Lab builds against the SAME Rust/fixture."""
import argparse
from collections import defaultdict
import json
from pathlib import Path
from statistics import median

from report import metrics, percentile


def aggregate(folders):
    groups = defaultdict(lambda: defaultdict(list))
    signatures = set()
    seen = set()
    for folder in folders:
        files = sorted(Path(folder).glob('*-build-rust-*.json'))
        if not files:
            raise ValueError(f'empty run: {folder}')
        for path in files:
            if path.resolve() in seen:
                raise ValueError(f'duplicate input: {path}')
            seen.add(path.resolve())
            sample = json.loads(path.read_text(encoding='utf-8'))
            if not sample['orderVerified'] or sorted(sample['streams']) != ['burst', 'unit']:
                raise ValueError(f'incomplete run: {path}')
            if sum(x['name'] == 'jump' for x in sample['marks']) != int(sample['pages'] > 0):
                raise ValueError(f'incomplete jump data: {path}')
            signatures.add((sample['exe'], sample['transport'], sample['turns'], sample['bytes']))
            vals = groups[sample['pages']]
            for key, times in metrics(sample, path).items():
                vals[key].extend(times)
            for key in ('edge-head', 'edge-tail'):
                sizes = [x['v'] for x in sample['marks'] if x['name'] == key]
                vals[key+'-count'].append(len(sizes))
                vals[key+'-max'].append(max(sizes, default=0))
    if len(signatures) != 1:
        raise ValueError('do not mix different Bridge builds, transports or fixtures')
    return signatures.pop(), groups, seen


def stats(series):
    return [len(series), round(median(series), 3), round(percentile(series, .95), 3), round(max(series), 3)]


def compare(old, new):
    if not __debug__:
        raise RuntimeError('metrics require assertions; run without -O')
    before, a, files_a = aggregate(old)
    after, b, files_b = aggregate(new)
    if files_a & files_b or before != after or a.keys() != b.keys():
        raise ValueError('overlapping samples, changed backend or missing scenarios')
    table = {}
    for pages in sorted(a):
        left, right = a[pages], b[pages]
        if len(left['open-newest']) != len(right['open-newest']):
            raise ValueError('run counts differ')
        if sum(left['edge-head-count']) or sum(left['edge-tail-count']):
            raise ValueError('baseline already uses edge updates')
        if pages >= 12 and (min(right['edge-head-count']) < 1 or min(right['edge-tail-count']) < 1):
            raise ValueError('optimized path not reached')
        table[pages] = {k: [stats(v), stats(right[k])] for k, v in left.items() if v and right[k]}
    return {'backend': before, 'columns': ['n', 'median', 'p95', 'max'], 'groups': table}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--before', nargs='+', type=Path, required=True)
    parser.add_argument('--after', nargs='+', type=Path, required=True)
    opt = parser.parse_args()
    print(json.dumps(compare(opt.before, opt.after), ensure_ascii=False, allow_nan=False))
