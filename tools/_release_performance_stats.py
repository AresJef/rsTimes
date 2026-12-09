"""Recompute paired release statistics from immutable raw samples and controls."""
from collections import Counter, defaultdict
from hashlib import sha256
import json
from math import isclose
from pathlib import Path
from statistics import median

ROOT = Path(__file__).resolve().parents[1]
RECORDS = ROOT / "docs/releases/1.1.1/records"
MAPPING = json.loads((RECORDS / "origins/performance-paths.json").read_bytes())
ORIGINAL_ROOT = Path(MAPPING["original_root"])
ORIGINAL_MEASUREMENTS = ORIGINAL_ROOT / MAPPING["measurement_prefix"]


def archived(value):
    """Resolve a historical path without requiring the old worktree to exist."""
    value = Path(value)
    if value.is_absolute():
        if value.is_relative_to(ORIGINAL_ROOT):
            key = value.relative_to(ORIGINAL_ROOT)
        elif value.is_relative_to(ROOT):
            key = value.relative_to(ROOT)
        else:
            raise ValueError(f"Path outside the recorded roots: {value}")
    else:
        key = value
    if ".." in key.parts:
        raise ValueError(f"Unexpected relative path: {key}")
    mapped = MAPPING["paths"].get(key.as_posix())
    if mapped is not None:
        return ROOT / mapped
    if key.is_relative_to(MAPPING["measurement_prefix"]):
        return ROOT / MAPPING["measurement_destination"] / key.relative_to(MAPPING["measurement_prefix"])
    return ROOT / key


def read(path):
    return json.loads(archived(path).read_bytes())


def digest(path):
    return sha256(archived(path).read_bytes()).hexdigest()


def spread(values):
    return max(values) / min(values) - 1


def grouped(nine):
    return [median(nine[i:i + 3]) for i in (0, 3, 6)]


def valid_member(m, error_ns, parallel, warm):
    elapsed, cpu, boundary = m['T'], m['CPU'], m['boundary']
    assert elapsed > 0 and cpu > 0 and boundary >= 0
    if warm:
        proof = m['warmup_cpu']
        assert proof['target_ns'] == 20_000_000 and proof['max_wall_ns'] == 100_000_000
        assert not proof['ready'] or proof['CPU'] >= proof['target_ns']
    if m.get('warmup_ready') is False:
        return False
    q = (elapsed - cpu) / elapsed
    epsilon = (boundary + error_ns) / elapsed
    if q < -epsilon or elapsed < 5_000_000 or boundary / elapsed > .001:
        return False
    if parallel:
        assert m['process_CPU'] > 0
        return True
    return q + epsilon <= .02


def valid_pair(row, config, inputs):
    key = row['tag'].split(':')[0]
    assert row['order'] == ('AB' if row['slot'] % 2 == 0 else 'BA')
    assert ''.join(row['members']) == row['order']
    statuses = []
    for side, member in row['members'].items():
        assert member['n'] == row['n'] and member['benchmark_case'] == key
        warm = config['identity'][side]['preparation'][key] == 'same_n_then_cpu20ms'
        parallel = inputs[key]['model'] == 'polars-parallel-end-to-end-v1'
        statuses.append(valid_member(member, config['clock_uncertainty_ns'], parallel, warm))
        assert statuses[-1] == (row['checks'][side]['status'] == 'VALID')
    good = all(statuses) and row['span_ns'] <= row['max_span_ns']
    assert good == row['valid']
    return good


def ratio(row):
    return row['members']['A']['T'] / row['members']['B']['T']


def lines(path):
    return [json.loads(line) for line in archived(path).read_bytes().splitlines()]


def calculate_source(axis, binding, workers, selected_controls):
    config = read(axis['config'])
    assert digest(axis['config']) == axis['config_sha256']
    inputs = {r['id']: r for r in read(axis['input'])['rows']}
    for path, value in config['programs'].items():
        assert digest(path) == value
    ids = axis['ids']
    for side, family in [('A','baseline_artifacts'),('B','artifacts')]:
        assert config['identity'][side]['native_sha256'] == binding[family][axis['abi']]['native_sha256']
    assert config['identity']['A']['observed'] == config['identity']['B']['observed']
    assert config['identity']['A']['dependencies'] == config['identity']['B']['dependencies']
    assert all(inputs[i].get('reference', inputs[i]['expression']) == inputs[i]['expression'] for i in ids)
    round_values = {i: [] for i in ids}
    pairs = 0
    source_workers = set()
    for trial in ('main', 'independent'):
        cycles = defaultdict(list)
        for cycle in range(9):
            stem = Path(axis['folder'])/trial/f'cycle-{cycle}.json'
            selected = read(stem)
            clock = read(stem.with_suffix('.clock.json'))
            bounds = []
            for proof in clock['proofs'].values():
                largest = max(max(0,x['CPU']-x['T']-x['boundary']) for x in proof['empty']+proof['busy'])
                resolution = max(proof['min_step_wall'],proof['min_step_cpu'],
                                 *(int(proof['info'][k]['resolution']*1e9) for k in ('perf_counter','thread_time')))
                bounds.append(2*(largest+resolution))
            assert max(bounds) == clock['observed_bound_ns'] <= config['clock_uncertainty_ns']
            assert selected['complete'] and selected['config_sha256'] == axis['config_sha256']
            pids = {s: selected['identity'][s]['pid'] for s in 'AB'}
            assert not (source_workers & set(pids.values())) and len(set(pids.values())) == 2
            source_workers.update(pids.values())
            for side in 'AB':
                for key in ('native_sha256','observed','dependencies','version','python','runtime','source','preparation'):
                    assert selected['identity'][side][key] == config['identity'][side][key]
            first = {}
            for row in lines(stem.with_suffix('.jsonl')):
                if valid_pair(row, config, inputs):
                    first.setdefault((row['tag'], row['slot']), row)
            for i in ids:
                rows = [first[i,slot] for slot in range(12)]
                assert {row['slot']:row for row in selected['rows'][i]} == {v['slot']:v for v in rows}
                assert Counter(v['order'] for v in rows) == {'AB':6, 'BA':6}
                for row in rows:
                    assert row['n'] == config['rows'][i]['n']
                    for s in 'AB':
                        assert row['members'][s]['pid'] == pids[s]
                cycles[i].append({o:median(ratio(v) for v in rows if o=='all' or v['order']==o) for o in ('all','AB','BA')})
                pairs += len(rows)
        for i in ids:
            groups = {o: grouped([v[o] for v in cycles[i]]) for o in ('all','AB','BA')}
            round_values[i].append((median(groups['all']), min(groups['all']), spread(groups['all']),
                                    spread([median(groups[o]) for o in ('AB','BA')])))
    assert len(source_workers) == 36
    workers.update(source_workers)
    out = []
    for i in ids:
        src = config['control_provenance'][i]
        assert digest(src['path']) == src['sha256']
        cc = read(src['path'])
        reference = Path(src['path']).with_name('controls.jsonl')
        controls = defaultdict(list)
        for row in lines(reference):
            if row['tag'].split(':')[0] == i and valid_pair(row, cc, inputs):
                kind = row['tag'].split(':')[1]
                controls[kind].append(row)
                selected_controls.add((str(reference),row['tag'],row['slot']))
        medians = {}
        for kind, expected in (('short',12),('long',6)):
            rows = controls[kind]
            assert len(rows)==len({v['slot'] for v in rows})==expected
            assert Counter(v['order'] for v in rows) == {'AB':expected//2, 'BA':expected//2}
            medians[kind] = {'ratio':median(ratio(v) for v in rows)}
            for side in 'AB':
                medians[kind][side] = median(v['members'][side]['T']/v['n'] for v in rows)
        precision = max(spread([medians[k][metric] for k in ('short','long')]) for metric in ('ratio','A','B'))
        trials = round_values[i]
        stability = max(spread([t[0] for t in trials]), *(v for t in trials for v in t[2:]))
        increase = 1/min(t[1] for t in trials) - 1
        status = 'INC' if precision > .03 or stability > .05 else 'FAIL' if increase > .05 else 'PASS'
        out.append(dict(group=axis['source_axis'], id=i, abi=axis['abi'], status=status,
                        precision_pct=100*precision,stability_pct=100*stability,max_increase_pct=100*increase,
                        round_conservative_ab=dict(zip(("main", "independent"), (t[1] for t in trials)))))
    return out, pairs
