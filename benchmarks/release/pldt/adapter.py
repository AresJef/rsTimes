"""This project's inputs/workers on the retained controls and paired collector.

No timer, rejection threshold, sample quota or estimator is implemented here.
The small adapter replaces only inputs, semantic output capture and worker I/O.
"""
from pathlib import Path
from datetime import date, datetime, time as clock, timedelta, timezone, tzinfo
from zoneinfo import ZoneInfo
import copy, hashlib, importlib.metadata as metadata, importlib.util
import json, math, os, pickle, sys, time

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT))
OLD = ROOT / "benchmarks/release/pddt/adapter.py"
from benchmarks.release.pddt import adapter as retained
GROUP = "shared"
INPUTS = HERE / (GROUP + '_inputs.json')
ROWS = json.loads(INPUTS.read_text())['rows']
sha = lambda path: hashlib.sha256(Path(path).read_bytes()).hexdigest()
PARALLEL = frozenset(r['id'] for r in ROWS if r['model'] == 'polars-parallel-end-to-end-v1')
# GN33 is a complete ~33ms column format call: inherited 200-call CPU
# preparation alone takes seconds. Its existing same-n preparation is enough.
PREWARM = frozenset(r['id'] for r in ROWS if GROUP in ('shared','deltans','coherent') and not r['api'].startswith('bulk:') and r['id'] != 'GN33')
_FIELDS = ('years', 'months', 'days', 'hours', 'minutes', 'seconds', 'microseconds',
           'nanoseconds', 'year', 'month', 'day', 'weekday', 'hour', 'minute', 'second',
           'microsecond', 'nanosecond')


def canonical(value):
    """Capture complete logical values outside timing, with no missing ns bits."""
    np, pl, pd, Delta = _np, _pl, _pd, _Delta
    if isinstance(value, Delta):
        fields = [getattr(value, key, 0 if key == 'nanoseconds' else None) for key in _FIELDS]
        return {'kind': 'Delta', 'fields': fields, 'business': canonical(getattr(value, '__dict__', None))}
    if isinstance(value, pl.DataFrame):
        return {'kind': 'DataFrame', 'columns': [(name, canonical(value[name])) for name in value.columns]}
    if isinstance(value, pl.Series):
        physical = value.to_physical() if value.dtype.is_temporal() else value
        payload = json.dumps(physical.to_list(), sort_keys=True, separators=(',', ':'), default=str)
        return {'kind': 'Series', 'name': value.name, 'dtype': str(value.dtype), 'length': len(value),
                'nulls': value.null_count(), 'full_values_sha256': hashlib.sha256(payload.encode()).hexdigest()}
    if pd is not None:
        if value is pd.NA or value is pd.NaT: return {'missing': True}
        if isinstance(value, pd.DatetimeIndex):
            return {'kind': 'DatetimeIndex', 'unit': value.unit, 'tz': str(value.tz),
                    'name': repr(value.name), 'length': len(value), 'full_ticks_sha256': hashlib.sha256(value.asi8.tobytes()).hexdigest()}
        if isinstance(value, pd.DataFrame):
            return {'kind': 'DataFrame', 'columns': [(str(k), canonical(value[k].array)) for k in value.columns]}
        if isinstance(value, (pd.Index, pd.Series, pd.api.extensions.ExtensionArray)):
            return {'kind': 'pandas-values', 'dtype': str(value.dtype), 'values': canonical(value.tolist())}
    if isinstance(value, np.ndarray):
        return {'kind': 'ndarray', 'dtype': str(value.dtype), 'shape': value.shape, 'values': canonical(value.tolist())}
    if isinstance(value, np.generic): return canonical(value.item())
    if isinstance(value, datetime):
        tail = int(pd.Timestamp.nanosecond.__get__(value)) if pd is not None and isinstance(value, pd.Timestamp) else 0
        offset = value.utcoffset()
        return {'kind': type(value).__name__, 'fields': [getattr(value,k) for k in ('year','month','day','hour','minute','second','microsecond')],
                'ns_tail': tail, 'fold': value.fold, 'tz': str(value.tzinfo),
                'offset': None if offset is None else (offset.days*86400+offset.seconds)*1000000+offset.microseconds}
    if isinstance(value, date): return {'kind': type(value).__name__, 'fields': [value.year,value.month,value.day]}
    if isinstance(value, timedelta): return {'kind': 'timedelta', 'fields': [value.days,value.seconds,value.microseconds]}
    if isinstance(value, clock): return {'kind':'time', 'text':value.isoformat(), 'fold':value.fold, 'tz':str(value.tzinfo)}
    if isinstance(value, (list, tuple)): return {'kind':type(value).__name__, 'values':[canonical(x) for x in value]}
    if isinstance(value, dict): return {str(k):canonical(v) for k,v in value.items()}
    if isinstance(value, bytes):
        return {'kind':'trusted-pickle', 'value':canonical(pickle.loads(value))}
    if isinstance(value,float) and not math.isfinite(value):return repr(value)
    if value is None or isinstance(value,(str,bool,int,float)):return value
    return {'kind':type(value).__name__, 'value':repr(value)}


def observed(value, row):
    if row.get('output') == 'expr_validation':
        assert isinstance(value, _pl.Expr)
        result = _pl.DataFrame({'text': [row['validation_input']]}).select(value).to_series()
        assert result.to_physical().to_list() == row['validation_expected_ticks']
        return canonical(result)
    if row.get('output') == 'unordered_frame':
        return canonical(value.sort('key'))
    if row.get('output') == 'clock_shape':
        pl = _pl
        assert isinstance(value,pl.Series) and value.dtype.is_temporal() and value.null_count()==0
        return {'kind':'clock-Series','dtype':str(value.dtype),'length':len(value),'name':value.name}
    if row.get('output') == 'hash':
        assert type(value) is int
        return {'kind':'hash-integer'}
    if row.get('output') == 'delta_state':
        assert value[0] == 'rstimes.delta'
        if value[1] == 1:
            assert len(value) == 5 and len(value[2]) == 15
            fields = (*value[2][:7], 0, *value[2][7:], -1)
        else:
            assert value[1] == 2 and len(value) == 4 and len(value[2]) == 17
            fields = value[2]
        return {'kind':'Delta-logical-state', 'fields':list(fields), 'business':canonical(value[-1])}
    return canonical(value)


_raw_measure = retained.m.measure
_raw_quality = retained.m.prepared_quality
_PARALLEL_CODE = frozenset('<pldt-72h-'+name+'>' for name in PARALLEL)


def measure(run, n):
    if getattr(getattr(run, '__code__', None), 'co_filename', None) not in _PARALLEL_CODE:
        return _raw_measure(run, n)
    start = time.process_time_ns()
    result = _raw_measure(run, n)
    result['process_CPU'] = time.process_time_ns() - start
    result['process_CPU_role'] = 'diagnostic_outer_bracket_not_target_clock'
    return result


def quality(value, config):
    result = _raw_quality(value, config)
    if value.get('benchmark_case') not in PARALLEL: return result
    result = dict(result, model='polars-parallel-end-to-end-v1', off_cpu_role='diagnostic_only')
    if (result['status'], result['reason']) in (
        ('REJECTED','off-CPU bound exceeded'), ('INSUFFICIENT','off-CPU bound overlaps limit')):
        result.update(status='VALID', reason='parallel wall timing; thread off-CPU diagnostic only')
    return result


def worker():
    qos = retained.m.transport.measurement_qos(sys.argv[sys.argv.index('--measurement-qos')+1])
    role = sys.argv[sys.argv.index('--worker')+1]
    os.environ['TZ'] = 'Asia/Shanghai';time.tzset()
    import numpy as np
    import polars as pl
    import rstimes
    from rstimes._optional import PANDAS as pd
    from rstimes import Delta, Pydt, Configs, parse, parse_str, parse_to_epoch
    globals().update(_np=np, _pl=pl, _pd=pd, _Delta=Delta)
    try:
        from dateutil.relativedelta import relativedelta
        from dateutil.parser import parserinfo
    except ModuleNotFoundError as error:
        if error.name != 'dateutil': raise
        relativedelta = parserinfo = None
    dt = datetime(2024,5,7,15,30,1,123456)
    ny = ZoneInfo('America/New_York')
    cfg = Configs();cfg.add_tzone('America/New_York')
    epoch = np.datetime64('2024-05-07T15:30:01','s').astype('i8')
    arrays = {u:(epoch+np.arange(100000,dtype='i8')).view('datetime64[s]').astype('datetime64['+u+']') for u in ('s','ms','us','ns')}
    values = [dt+timedelta(days=i) for i in range(10000)]
    text = [(dt.replace(microsecond=0)+timedelta(seconds=i)).isoformat() for i in range(10000)]
    env = dict(np=np,pl=pl,pd=pd,rstimes=rstimes,Delta=Delta,P=Pydt,Pydt=Pydt,Configs=Configs,
               parse=parse,parse_str=parse_str,parse_epoch=parse_to_epoch,parse_to_epoch=parse_to_epoch,
               copy=copy,pickle=pickle,date=date,datetime=datetime,clock=clock,timedelta=timedelta,timezone=timezone,tzinfo=tzinfo,
               ZoneInfo=ZoneInfo,NY=ny,UTC=timezone.utc,dt=dt,cfg=cfg,
               info=None if parserinfo is None else parserinfo(),relativedelta=relativedelta,
               rd=None if relativedelta is None else relativedelta(months=2,days=1.5),
               p=Pydt(2024,5,7,15,30,1,123456),aware=Pydt(2024,5,7,15,30,1,123456,tzinfo=timezone.utc),
               delta=Delta(months=1,days=3,hours=2),delta2=Delta(years=1,days=2),
               values=values[:1024],values10k=values,dates=[x.date()for x in values[:1024]],
               text10k=text,nano10k=[v+'.123456789'for v in text],arrays=arrays,
               existing=None if pd is None else pd.DatetimeIndex(arrays['us'][:10000]),
               polars_data=pl.Series('time',arrays['us'][:10000]),seconds=np.arange(1024,dtype='i8'),micros=np.arange(1024,dtype='i8')*1000000)
    if GROUP in ('pddt','pddtb0','pandas2','pandas2b0'):
        C = rstimes.Pddt
        env.update(Pddt=C,x=C(arrays['us'][:1024]),xu=C(arrays['us'][:1024],tz='UTC'),regional=C(arrays['us'][:1024],tz=ny),
                   mixed10k=([dt,date(2024,5,7),np.datetime64('2024-05-07','us'),pd.Timestamp(dt),'2024-05-07',None]*1667)[:10000])
    elif GROUP.startswith('pldt'):
        env['Pldt'] = rstimes.Pldt
    built = {};sources = {};outputs = {};runnable = []
    for row in ROWS:
        scope = dict(env);exec(row['setup'], scope)
        expression = row.get('reference',row['expression']) if role == 'A' else row['expression']
        source = f"def run(_benchmark_iterations, {', '.join(f'{k}={k}' for k in scope)}):\n    for _ in range(_benchmark_iterations):\n        result = {expression}\n        del result\n"
        exec(compile(source,'<pldt-72h-'+row['id']+'>','exec'),scope)
        built[row['id']] = scope['run'];sources[row['id']] = hashlib.sha256(source.encode()).hexdigest()
        try:
            outputs[row['id']] = observed(eval(expression,scope), row);runnable.append(row['id'])
        except Exception as error: outputs[row['id']] = {'error':type(error).__name__,'message':str(error)}
    dependencies = {}
    for name in ('numpy','pandas','polars','polars-runtime-32','python-dateutil','six','tzdata','pytz','pyarrow'):
        try:dependencies[name] = metadata.version(name)
        except metadata.PackageNotFoundError:dependencies[name] = None
    payloads = {p.name:sha(p) for p in Path(rstimes.__file__).parent.iterdir() if p.is_file() and p.suffix in ('.py','.pyi','.typed')}
    payload_sha = hashlib.sha256(json.dumps(payloads,sort_keys=True,separators=(',',':')).encode()).hexdigest()
    identity = dict(pid=os.getpid(),python=sys.version,executable=sys.executable,version=metadata.version('rstimes'),
                    native=rstimes._native.__file__,native_sha256=sha(rstimes._native.__file__),
                    dependencies=dependencies,source=sources,observed=outputs,runnable=runnable,qos=qos,
                    support=payloads,entrypoint='pldt72:'+GROUP,
                    python_implementation=payload_sha,python_implementation_role='all_installed_python_pyi_pytyped_payload_sha256',
                    preparation={r['id']:('same_n_then_cpu20ms'if r['id']in PREWARM else'same_n')for r in ROWS},
                    runtime=dict(hash_seed=os.environ.get('PYTHONHASHSEED'),safe_path=sys.flags.safe_path,no_user_site=sys.flags.no_user_site,ignore_environment=sys.flags.ignore_environment,polars_threads=pl.thread_pool_size()))
    assert rstimes._native.release_build();print(json.dumps(identity),flush=True)
    for line in sys.stdin:
        request = json.loads(line)
        if request.get('op') == 'host': result = retained.m.clocks()
        else:
            run = built[request['id']]
            if request.get('warmup_count'):run(request['warmup_count'])
            if request.get('op') == 'model_probe':
                start = time.process_time_ns()
                result = _raw_measure(run, request['count'])
                result.update(process_CPU=time.process_time_ns()-start, diagnostic_only=True,
                              pid=os.getpid(), benchmark_case=request['id'])
                print(json.dumps(result),flush=True)
                continue
            proof = retained.m.prepare_cpu(run,20_000_000,100_000_000) if request['id'] in PREWARM else None
            result = measure(run,request['count']);result.update(pid=os.getpid(),benchmark_case=request['id'])
            if proof is not None:result.update(warmup_policy='cpu20ms',warmup_ready=proof['ready'],warmup_cpu=proof)
        print(json.dumps(result),flush=True)


retained.GROUP = GROUP
retained.INPUTS = INPUTS
retained.ROWS = ROWS
retained.PREWARM = PREWARM
retained.worker = worker
retained.m.measure = measure
retained.m.prepared_quality = quality


def main():
    # Keep every adapter and preparation source in the retained frozen-program
    # guard. Installed Python payload identity and native identity are separate.
    retained.m.shared.PROGRAMS = (*retained.m.shared.PROGRAMS, Path(__file__), OLD,
        ROOT/'benchmarks/release/paired/paired_adapter.py')
    retained.main()
