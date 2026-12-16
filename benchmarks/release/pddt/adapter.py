"""Input adapter only; reuse existing timing, pairing, controls and statistics."""
from pathlib import Path
from datetime import date, datetime, time as clock, timedelta, timezone, tzinfo
from zoneinfo import ZoneInfo
import argparse, copy, hashlib, importlib.metadata as metadata, importlib.util
import json, math, os, pickle, sys, time

ROOT=Path(__file__).resolve().parents[3]
HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT))
spec=importlib.util.spec_from_file_location('pddt_existing_pairs',ROOT/'benchmarks/release/paired/paired_adapter.py')
m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
GROUP='shared'
INPUTS=HERE/(GROUP+'_inputs.json')
ROWS=[r for r in json.loads(INPUTS.read_text())['rows'] if r['group']==GROUP]
REFERENCE=None
ALLOW_DIFFERENCES=False
PREWARM=frozenset(r['id'] for r in ROWS if GROUP=='shared' and not r['api'].startswith('bulk:'))
sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()


def canonical(value):
    import numpy as np, pandas as pd
    if isinstance(value,pd.DatetimeIndex):
        return dict(kind='DatetimeIndex',length=len(value),unit=value.unit,tz=str(value.tz),name=repr(value.name),bytes=sha_bytes(value.asi8.tobytes()))
    if isinstance(value,pd.DataFrame):
        return dict(kind='DataFrame',columns=[str(v) for v in value.columns],values={str(k):canonical(value[k].array) for k in value.columns})
    if isinstance(value,(pd.Index,pd.Series,pd.api.extensions.ExtensionArray,np.ndarray)):
        return dict(kind='values',dtype=str(value.dtype),values=[canonical(v) for v in value.tolist()])
    if value is pd.NA or value is pd.NaT:return {'missing':True}
    if isinstance(value,np.generic):return canonical(value.item())
    if isinstance(value,datetime):
        offset=value.utcoffset();return dict(kind='datetime',fields=[getattr(value,n) for n in ('year','month','day','hour','minute','second','microsecond')],fold=value.fold,tz=str(value.tzinfo),offset_us=None if offset is None else (offset.days*86400+offset.seconds)*1000000+offset.microseconds)
    if isinstance(value,date):return dict(kind='date',fields=[value.year,value.month,value.day])
    if isinstance(value,timedelta):return dict(kind='timedelta',fields=[value.days,value.seconds,value.microseconds])
    if isinstance(value,(list,tuple)):return dict(kind=type(value).__name__,values=[canonical(v) for v in value])
    if isinstance(value,bytes):return dict(kind='bytes',length=len(value),sha256=sha_bytes(value))
    if isinstance(value,float) and not math.isfinite(value):return repr(value)
    if value is None or isinstance(value,(str,bool,int,float)):return value
    return dict(kind=type(value).__name__,value=repr(value))


def sha_bytes(value):return hashlib.sha256(value).hexdigest()


def installed_payload(package):
    root = Path(package.__file__).parent
    files = {}
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root)
        if path.is_file() and "__pycache__" not in relative.parts and path.suffix not in (".so", ".pyd", ".pyc"):
            files[relative.as_posix()] = sha(path)
    return files, sha_bytes(json.dumps(files, sort_keys=True, separators=(",", ":")).encode())


def worker_runtime():
    flags = sys.flags
    seed = os.environ.get("PYTHONHASHSEED")
    return dict(hash_seed=None if flags.ignore_environment else seed, PYTHONHASHSEED=seed,
                hash_randomization=flags.hash_randomization, isolated=flags.isolated,
                dont_write_bytecode=flags.dont_write_bytecode, safe_path=flags.safe_path,
                no_user_site=flags.no_user_site, ignore_environment=flags.ignore_environment)


def worker():
    role=sys.argv[sys.argv.index('--worker')+1]
    qos=m.transport.measurement_qos(sys.argv[sys.argv.index('--measurement-qos')+1])
    os.environ['TZ']='Asia/Shanghai';time.tzset()
    import numpy as np,pandas as pd,polars as pl,rstimes
    from dateutil.relativedelta import relativedelta
    from dateutil.parser import parserinfo
    P=rstimes.Pydt;dt=datetime(2024,5,7,15,30,1,123456);NY=ZoneInfo('America/New_York');UTC=timezone.utc
    values10k=[dt+timedelta(days=i) for i in range(10000)]
    text10k=[(dt.replace(microsecond=0)+timedelta(seconds=i)).isoformat() for i in range(10000)]
    nanos=[v+'.123456789' for v in text10k]
    base=np.datetime64('2024-05-07T15:30:01','s').astype('i8')
    arrays={u:(base+np.arange(10000,dtype='i8')).view('datetime64[s]').astype('datetime64['+u+']') for u in ('s','ms','us','ns')}
    cfg=rstimes.Configs();cfg.add_tzone('America/New_York')
    env=dict(P=P,Pydt=P,Delta=rstimes.Delta,Configs=rstimes.Configs,cfg=cfg,info=parserinfo(),
             parse=rstimes.parse,parse_str=rstimes.parse_str,parse_epoch=rstimes.parse_to_epoch,
             date=date,datetime=datetime,clock=clock,timedelta=timedelta,timezone=timezone,tzinfo=tzinfo,
             ZoneInfo=ZoneInfo,NY=NY,UTC=UTC,np=np,pd=pd,pl=pl,copy=copy,pickle=pickle,
             relativedelta=relativedelta,rd=relativedelta(months=2,days=1.5),dt=dt,
             p=P(2024,5,7,15,30,1,123456),aware=P(2024,5,7,15,30,1,123456,tzinfo=UTC),
             delta=rstimes.Delta(months=1,days=3,hours=2),delta2=rstimes.Delta(years=1,days=2),
             values=values10k[:1024],values10k=values10k,dates=[x.date() for x in values10k[:1024]],
             text10k=text10k,nano10k=nanos,arrays=arrays,existing=pd.DatetimeIndex(arrays['us']),
             polars_data=pl.Series('time',arrays['us']),seconds=np.arange(1024,dtype='i8'),
             micros=np.arange(1024,dtype='i8')*1000000)
    if GROUP=='pddt':
        C=rstimes.Pddt;env['Pddt']=C
        env.update(x=C(arrays['us'][:1024]),xu=C(arrays['us'][:1024],tz='UTC'),regional=C(arrays['us'][:1024],tz=NY),
                   mixed10k=([dt,date(2024,5,7),np.datetime64('2024-05-07','us'),pd.Timestamp(dt),'2024-05-07',None]*1667)[:10000],
                   amb=C(['2024-11-03 01:30']*1024),mask=np.arange(1024)%2==0,
                   gap=C(['2024-03-10 02:30']*1024))
        repeated=[(datetime(2024,11,3,1)+timedelta(seconds=i)).isoformat() for i in range(511)]
        env['infer_values']=C(['2024-11-03 00:30']+repeated+repeated+['2024-11-03 02:00'])
    built={};sources={};observed={};runnable=[]
    for row in ROWS:
        scope=dict(env);exec(row['setup'],scope);expression=row['reference'] if role=='A' else row['expression']
        code=f"def run(_benchmark_iterations, {', '.join(f'{k}={k}' for k in scope)}):\n    for _ in range(_benchmark_iterations):\n        result = {expression}\n        del result\n"
        exec(compile(code,'<pddt-48h-'+row['id']+'>','exec'),scope);built[row['id']]=scope['run'];sources[row['id']]=sha_bytes(code.encode())
        try:observed[row['id']]=canonical(eval(expression,scope));runnable.append(row['id'])
        except Exception as error:observed[row['id']]=dict(error=type(error).__name__,message=str(error))
    dependencies={n:metadata.version(n) for n in ('numpy','pandas','polars','polars-runtime-32','python-dateutil','six','tzdata','pytz')}
    support, implementation = installed_payload(rstimes)
    identity = dict(pid=os.getpid(), python=sys.version, executable=sys.executable,
                    version=metadata.version('rsTimes'), native=rstimes._native.__file__,
                    native_sha256=sha(rstimes._native.__file__), dependencies=dependencies,
                    source=sources, observed=observed, runnable=runnable, qos=qos,
                    support=support, entrypoint='48h:'+GROUP, python_implementation=implementation,
                    preparation={r['id']: ('same_n_then_cpu20ms' if r['id'] in PREWARM else 'same_n') for r in ROWS},
                    argv=sys.orig_argv, runtime=worker_runtime())
    assert rstimes._native.release_build();print(json.dumps(identity),flush=True)
    for line in sys.stdin:
        request=json.loads(line)
        if request.get('op')=='host':result=m.clocks()
        else:
            run=built[request['id']]
            if request.get('warmup_count'):run(request['warmup_count'])
            proof=m.prepare_cpu(run,20000000,100000000) if request['id'] in PREWARM else None
            result=m.measure(run,request['count']);result.update(pid=os.getpid(),benchmark_case=request['id'])
            if proof is not None:result.update(warmup_policy='cpu20ms',warmup_ready=proof['ready'],warmup_cpu=proof)
        print(json.dumps(result),flush=True)


class Pool:
    expected = None

    def __init__(self,candidate,matrix='pydt'):
        self.processes={};m.transport.SELF=Path(sys.argv[0]).resolve()
        try:
            for role,env in (('A',REFERENCE),('B',candidate)):
                self.processes[role]=m.transport.Process(env,role,'all',variant=GROUP,qos_policy='interactive',hash_seed=0)
            self.identity={r:p.metadata for r,p in self.processes.items()}
            if self.expected is not None:
                for role, actual in self.identity.items():
                    expected = self.expected[role]
                    if actual["support"] != expected["support"]:
                        changed = sorted(set(actual["support"].items()) ^ set(expected["support"].items()))
                        raise ValueError(f"{role} payload mismatch: {changed}")
                    for key in (actual.keys() | expected.keys()) - {"pid"}:
                        if actual[key] != expected[key]:
                            raise ValueError(f"{role} identity mismatch: {key}")
            for field in ('python','dependencies','qos','runtime','entrypoint','preparation'):
                assert self.identity['A'][field]==self.identity['B'][field],field
            if not ALLOW_DIFFERENCES:
                for row in ROWS:
                    ident=row['id'];assert ident in self.identity['A']['runnable'] and ident in self.identity['B']['runnable'],('not runnable',ident)
                    assert self.identity['A']['observed'][ident]==self.identity['B']['observed'][ident],('behavior differs',ident)
        except BaseException:self.close();raise
    def runs(self,ident,warmup=0):return {r:m.b.Run(p,ident,warmup) for r,p in self.processes.items()}
    def clocks(self):
        proof={r:p.short_info() for r,p in self.processes.items()};return proof,max(m.clock_bound(v) for v in proof.values())
    def close(self):
        for p in reversed(list(self.processes.values())):p.close()


def config_digest(cfg):
    return sha_bytes(json.dumps(cfg, sort_keys=True, separators=(",", ":")).encode())


def checked_controls(args):
    cfg = json.loads(args.config.read_bytes())
    if cfg["programs"] != {str(p.relative_to(ROOT)): sha(p) for p in m.shared.PROGRAMS}:
        raise ValueError("benchmark programs changed")
    if not cfg["rows"] or any(row["ready"] is not True for row in cfg["rows"].values()):
        raise ValueError("controls not ready")
    if args.ids and not set(args.ids) <= cfg["rows"].keys():
        raise ValueError("missing controls for selected ids")
    if args.mode == "collect":
        seal = cfg.pop("frozen_sha256", None)
        if cfg["status"] != "FROZEN_READY" or seal != config_digest(cfg):
            raise ValueError("missing or changed frozen configuration")
    Pool.expected = cfg["identity"]
    return cfg


def freeze(args):
    cfg = checked_controls(args)
    if cfg["status"] != "CONTROLS_RECORDED":
        raise ValueError("expected recorded controls")
    # Re-open both environments before sealing the measured configuration.
    pool = Pool(args.candidate)
    pool.close()
    cfg.update(status="FROZEN_READY", controls_sha256=sha(args.config))
    cfg["frozen_sha256"] = config_digest(cfg)
    args.output.mkdir(parents=True, exist_ok=True)
    m.b.save(args.output / "frozen.json", cfg)


def main():
    global REFERENCE,ALLOW_DIFFERENCES
    if '--worker' in sys.argv:worker();return
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('mode',choices=['identity','prepare','freeze','pilot','collect','report'])
    parser.add_argument('--reference',type=Path,required=True);parser.add_argument('--candidate',type=Path,required=True);parser.add_argument('--config',type=Path);parser.add_argument('--output',type=Path,required=True);parser.add_argument('--ids',nargs='*');parser.add_argument('--minutes',type=float,default=15);parser.add_argument('--target-ms',type=float,default=10)
    args=parser.parse_args();REFERENCE=args.reference;ALLOW_DIFFERENCES=args.mode=='identity'
    m.ROWS=ROWS;m.CPU_PREWARM_IDS=PREWARM;m.INPUTS=INPUTS;m.__file__=str(Path(sys.argv[0]).resolve())
    m.b.control=m.length_control;m.b.quality=m.prepared_quality;m.shared.ROWS=ROWS;m.shared.Pool=Pool
    m.shared.PROGRAMS=(*m.shared.PROGRAMS,ROOT/'benchmarks/parser_prewarm.py',Path(__file__),Path(sys.argv[0]).resolve(),INPUTS)
    if args.mode=='identity':
        pool=Pool(args.candidate)
        try:args.output.mkdir(parents=True,exist_ok=True);m.b.save(args.output/'identity.json',pool.identity);print('saved',len(ROWS),'public calls')
        finally:pool.close()
    elif args.mode=='prepare':m.shared.prepare(args)
    elif args.mode == 'freeze':
        freeze(args)
    elif args.mode == 'collect':
        cfg = checked_controls(args)
        args.ids = args.ids or list(cfg["rows"])
        m.shared.collect(args)
    elif args.mode == 'pilot':
        m.shared.collect(args, True)
    else:m.report(args)
