import ctypes as c,struct,os,json,time
from game_process import identity_from_handle, identity_matches
from ctypes import wintypes as w
k=c.WinDLL('kernel32',use_last_error=True);n=c.WinDLL('ntdll')
k.OpenProcess.argtypes=[w.DWORD,w.BOOL,w.DWORD];k.OpenProcess.restype=w.HANDLE
k.GetCurrentProcess.restype=w.HANDLE;k.CloseHandle.argtypes=[w.HANDLE]
k.DuplicateHandle.argtypes=[w.HANDLE,w.HANDLE,w.HANDLE,c.POINTER(w.HANDLE),w.DWORD,w.BOOL,w.DWORD];k.DuplicateHandle.restype=w.BOOL
k.GetProcessId.argtypes=[w.HANDLE];k.GetProcessId.restype=w.DWORD
k.TerminateProcess.argtypes=[w.HANDLE,w.UINT];k.TerminateProcess.restype=w.BOOL
k.WaitForSingleObject.argtypes=[w.HANDLE,w.DWORD];k.WaitForSingleObject.restype=w.DWORD
k.PssCaptureSnapshot.argtypes=[w.HANDLE,w.DWORD,w.DWORD,c.POINTER(w.HANDLE)];k.PssCaptureSnapshot.restype=w.DWORD
k.PssQuerySnapshot.argtypes=[w.HANDLE,c.c_int,c.c_void_p,w.DWORD];k.PssQuerySnapshot.restype=w.DWORD
k.PssFreeSnapshot.argtypes=[w.HANDLE,w.HANDLE];k.PssFreeSnapshot.restype=w.DWORD
k.ReadProcessMemory.argtypes=[w.HANDLE,c.c_void_p,c.c_void_p,c.c_size_t,c.POINTER(c.c_size_t)];k.ReadProcessMemory.restype=w.BOOL
k.K32EnumProcessModulesEx.argtypes=[w.HANDLE,c.POINTER(w.HMODULE),w.DWORD,c.POINTER(w.DWORD),w.DWORD];k.K32EnumProcessModulesEx.restype=w.BOOL
k.K32GetModuleFileNameExW.argtypes=[w.HANDLE,w.HMODULE,w.LPWSTR,w.DWORD];k.K32GetModuleFileNameExW.restype=w.DWORD
class MBI(c.Structure):
 _fields_=[('BaseAddress',c.c_void_p),('AllocationBase',c.c_void_p),('AllocationProtect',w.DWORD),('PartitionId',w.WORD),('RegionSize',c.c_size_t),('State',w.DWORD),('Protect',w.DWORD),('Type',w.DWORD)]
k.VirtualQueryEx.argtypes=[w.HANDLE,c.c_void_p,c.POINTER(MBI),c.c_size_t];k.VirtualQueryEx.restype=c.c_size_t
POLICY_PATH=os.path.join(os.path.dirname(os.path.abspath(__file__)),'sampling-policy.json')
LAST_PHASE='init'
LAST_RELEASE_ERROR=None
LAST_CLONE_RECOVERY=None
def set_phase(phase):
 global LAST_PHASE
 LAST_PHASE=phase
def _pss_error(code,label):
 try:
  e=OSError(int(code),label);e.winerror=int(code);return e
 except Exception:
  return OSError(int(code),label)
def _record_release_error(code):
 global LAST_RELEASE_ERROR
 LAST_RELEASE_ERROR={'code':int(code),'phase':LAST_PHASE}
 try:
  import capture_diagnostics as diag
  now=diag.memory_snapshot(include_game=True, include_processes=True)
  now.update({
   'event':'pss_release_error','stage':'pss_release','error_kind':'pss_release_error',
   'error_code':int(code),'error_category':'pss_release',
   'error':f'PssFreeSnapshot failed with WinError {int(code)}',
   'worker_pid':os.getpid(),'snapshot_phase':LAST_PHASE,
  })
  diag.append_jsonl(os.path.join(os.path.dirname(os.path.abspath(__file__)),'state','capture-failures.jsonl'),now)
 except Exception:
  pass
class SnapshotDisabledError(RuntimeError):pass
def require_pss_enabled():
 try:
  with open(POLICY_PATH,encoding='utf8') as f:policy=json.load(f)
 except (OSError,ValueError):policy={}
 if policy.get('pss_capture_enabled') is not True:
  raise SnapshotDisabledError('PSS capture is disabled because it causes game hitches. No process was opened or suspended. Use a verified non-suspending reader; do not automatically fall back to PSS.')
class Snapshot:
 def __init__(self,pid=None,manual_once=False,identity=None):
  # A manual capture may supply the current PID after a game restart; there is
  # no baked-in PID default (the server discovers it from the running game).
  self.pid=int(os.environ.get('PETITPLANET_PID', pid if pid is not None else 0));self.target=None;self.snap=w.HANDLE();self.handle=w.HANDLE();self.mine=w.HANDLE();self.clone_pid=0;self._closed=False;self._manual_once=manual_once
  self.expected_identity=identity
  self.identity=None
  self._regions_cache=None
  self._modules_cache=None
  self._heap_scan_cache={}
 def __enter__(self):
  if not self._manual_once:require_pss_enabled()
  self._manual_once=False
  set_phase('open_target')
  self.target=k.OpenProcess(0x1480,False,self.pid)
  if not self.target:raise c.WinError(c.get_last_error())
  # Re-read identity from the actually opened process handle. If Windows
  # recycled the PID between discovery and OpenProcess, abort before taking a
  # snapshot instead of attaching to an unrelated process.
  set_phase('identity_check')
  self.identity=identity_from_handle(self.target)
  if self.expected_identity and not identity_matches(self.identity,self.expected_identity):
   k.CloseHandle(self.target);self.target=None
   raise RuntimeError('PetitPlanet process identity changed before capture; refusing to attach')
  set_phase('pss_create')
  error=k.PssCaptureSnapshot(self.target,1,0,c.byref(self.snap))
  if error:self.__exit__(None,None,None);raise _pss_error(error,'PssCaptureSnapshot')
  set_phase('pss_query')
  error=k.PssQuerySnapshot(self.snap,1,c.byref(self.handle),c.sizeof(self.handle))
  if error:self.__exit__(None,None,None);raise _pss_error(error,'PssQuerySnapshot')
  # PssFreeSnapshot can invalidate self.handle before the kernel has finished
  # reaping a long-lived VA clone. Keep our own process reference and PID
  # while the query handle is still valid, so __exit__ can finish the job.
  set_phase('pss_claim')
  if not self._claim_clone():
   error=c.get_last_error() or 6
   self.__exit__(None,None,None)
   raise OSError(error,'PssQuerySnapshot clone handle claim')
  set_phase('pss_ready')
  return self
 def _claim_clone(self):
  cur=k.GetCurrentProcess()
  if not k.DuplicateHandle(cur,self.handle,cur,c.byref(self.mine),0,False,2):
   return False
  p=int(k.GetProcessId(self.mine) or 0)
  if not p or p==self.pid:
   k.CloseHandle(self.mine);self.mine=w.HANDLE()
   return False
  self.clone_pid=p
  return True
 def _reap(self):
  # On this Windows build a VA clone held for more than about a second can
  # survive PssFreeSnapshot AND worker exit while retaining its private
  # commit. Reopen the saved PID explicitly and terminate that shadow
  # process. self.mine stays open until this finishes so the PID cannot be
  # reused by an unrelated process in between.
  global LAST_CLONE_RECOVERY
  p=int(self.clone_pid or 0)
  r={'pid':p,'ok':False,'stage':'invalid','error':0,'wait':None}
  LAST_CLONE_RECOVERY=r
  if not p or p==int(self.pid):return r
  h=k.OpenProcess(0x00100000|0x0001|0x1000,False,p)
  if not h:
   e=c.get_last_error();r.update(stage='open_failed',error=e)
   print('[pss] clone',p,'reap open failed err',e,flush=True)
   return r
  try:
   q=k.WaitForSingleObject(h,0)
   if q==0:
    r.update(ok=True,stage='already_exited',wait=q)
    return r
   if not k.TerminateProcess(h,0):
    e=c.get_last_error()
    # It may have exited between the wait above and TerminateProcess.
    if k.WaitForSingleObject(h,0)==0:
     r.update(ok=True,stage='already_exited',wait=0)
     return r
    r.update(stage='terminate_failed',error=e,wait=q)
    print('[pss] clone',p,'terminate failed err',e,flush=True)
    return r
   q=k.WaitForSingleObject(h,3000);r.update(wait=q)
   if q==0:
    r.update(ok=True,stage='terminated')
    print('[pss] clone',p,'terminated',flush=True)
   else:
    r.update(stage='wait_timeout')
    print('[pss] clone',p,'terminate wait result',q,flush=True)
   return r
  finally:k.CloseHandle(h)
 def __exit__(self,*args):
  # PssFreeSnapshot reports success but, for a clone held for several seconds,
  # may leave the zero-thread VA clone alive with GB-scale private commit.
  # Closing handles or exiting the worker alone is not a reliable reclaim.
  # Free the snapshot, then explicitly terminate the owned clone by its saved
 # PID. Clearing clone_pid makes this cleanup idempotent: callers may invoke
 # __exit__ early and then again when their context manager unwinds.
  if self._closed:return
  self._closed=True
  set_phase('pss_release')
  err=0
  try:
   if self.handle and self.handle.value:
    k.CloseHandle(self.handle)
    self.handle=w.HANDLE()
   if self.snap.value:
    err=k.PssFreeSnapshot(k.GetCurrentProcess(),self.snap)
    self.snap=w.HANDLE()
    if err:
     set_phase('pss_release_failed')
     print('Snapshot free error',err,flush=True)
     _record_release_error(err)
   if self.clone_pid:
    set_phase('pss_reap')
    r=self._reap()
    if not err:
     set_phase('pss_reaped' if r.get('ok') else 'pss_reap_failed')
   elif not err:
    set_phase('pss_released')
  finally:
   if self.mine.value:k.CloseHandle(self.mine)
   self.mine=w.HANDLE()
   self.clone_pid=0
   if self.target:k.CloseHandle(self.target)
   self.target=None
   self._regions_cache=None
   self._modules_cache=None
   self._heap_scan_cache={}
 def read(self,address,size):
  b=c.create_string_buffer(size);nread=c.c_size_t()
  ok=k.ReadProcessMemory(self.handle,c.c_void_p(int(address)),b,size,c.byref(nread))
  if nread.value!=size:raise OSError(c.get_last_error(),f'Read {address:x} size {size}, got {nread.value}')
  return b.raw
 def u64(self,address):return struct.unpack('<Q',self.read(address,8))[0]
 def u32(self,address):return struct.unpack('<I',self.read(address,4))[0]
 def modules(self):
  if self._modules_cache is not None:return list(self._modules_cache)
  mods=(w.HMODULE*2048)();needed=w.DWORD()
  if not k.K32EnumProcessModulesEx(self.handle,mods,c.sizeof(mods),c.byref(needed),3):raise c.WinError(c.get_last_error())
  out=[]
  for mod in mods[:needed.value//c.sizeof(w.HMODULE)]:
   text=c.create_unicode_buffer(32768);k.K32GetModuleFileNameExW(self.handle,mod,text,len(text))
   out.append(dict(base=int(mod),path=text.value))
  self._modules_cache=out
  return list(out)
 def regions(self):
  if self._regions_cache is None:
   out=[];addr=0
   while addr<0x7fffffffffff:
    m=MBI()
    if not k.VirtualQueryEx(self.handle,c.c_void_p(addr),c.byref(m),c.sizeof(m)):break
    base=m.BaseAddress or 0;size=m.RegionSize
    if not size or base+size<=addr:break
    out.append(dict(base=base,size=size,state=m.State,protect=m.Protect,type=m.Type))
    addr=base+size
   self._regions_cache=out
  return list(self._regions_cache)
 def scan_heap_classes(self,class_ptrs,chunk_size=4*1024*1024,return_stats=False):
  t0=time.perf_counter()
  unique=[]
  seen=set()
  for p in class_ptrs:
   if not p:continue
   ip=int(p)
   if ip and ip not in seen:
    seen.add(ip);unique.append(ip)
  missing=[p for p in unique if p not in self._heap_scan_cache]
  scanned=0;errors=0
  hits={p:[] for p in missing}
  if missing:
   try:import numpy as np
   except Exception:np=None
   if np is not None:
    lo_u=np.uint64(min(missing))
    hi_u=np.uint64(max(missing))
    target_arr=np.array(missing,dtype='<u8')
    single_target=missing[0] if len(missing)==1 else None
   else:
    needles=[(p,struct.pack('<Q',p)) for p in missing]
   buf=c.create_string_buffer(chunk_size)
   nread=c.c_size_t()
   for m in self.regions():
    if not (0x70000000000<=m['base']<0x80000000000):continue
    if m['state']!=0x1000 or (m['protect']&0x100):continue
    if (m['protect']&0xFF) not in (2,4,8):continue
    base,size=m['base'],m['size']
    for off in range(0,size,chunk_size):
     addr=base+off
     n=min(chunk_size,size-off)
     # Retry just this block once. Never scan stale bytes after a short read.
     for attempt in range(2):
      nread.value=0
      ok=k.ReadProcessMemory(self.handle,c.c_void_p(addr),buf,n,c.byref(nread))
      if ok and nread.value==n:break
     else:
      errors+=1
      continue
     got=nread.value
     scanned+=got
     if got<8:continue
     if np is not None:
      align=(8-(addr&7))&7
      usable=got-align
      if usable<8:continue
      words=np.frombuffer(buf,dtype='<u8',count=usable//8,offset=align)
      idxs=np.flatnonzero((words>=lo_u)&(words<=hi_u))
      if idxs.size:
       base_a=addr+align
       if single_target is not None:
        hits[single_target].extend(base_a+i*8 for i in idxs.tolist())
       else:
        vals=words[idxs]
        sub=np.flatnonzero(np.isin(vals,target_arr))
        if sub.size:
         for val,idx in zip(vals[sub].tolist(),idxs[sub].tolist()):
          hits[val].append(base_a+idx*8)
     else:
      data=buf.raw if got==chunk_size else buf.raw[:got]
      for ptr,needle in needles:
       pos=0
       target_hits=hits[ptr]
       while True:
        i=data.find(needle,pos)
        if i<0:break
        p=addr+i
        if (p&7)==0:
         target_hits.append(p)
         pos=i+8
        else:
         pos=i+(8-(p&7))
   # Incomplete hits are useful to this caller only. Let later calls retry.
   if errors:
    if not return_stats:print("heap_scan_incomplete", "failed_blocks", errors, flush=True)
   else:
    self._heap_scan_cache.update(hits)
  out={p:list(self._heap_scan_cache[p] if p in self._heap_scan_cache else hits[p]) for p in unique}
  if return_stats:
   return out,{'bytes':scanned,'errors':errors,'seconds':round(time.perf_counter()-t0,3)}
  return out
 def find_heap_class(self,class_ptr,limit=None):
  if not class_ptr:return []
  p=int(class_ptr)
  if p not in self._heap_scan_cache:
   res=self.scan_heap_classes([p])[p]
  else:
   res=self._heap_scan_cache[p]
  return list(res[:limit]) if limit is not None else list(res)
if __name__=='__main__':
 with Snapshot() as s:
  mods=s.modules();base=next(m['base'] for m in mods if m['path'].lower().endswith('gameassembly.dll'))
  ptrs={hex(r):hex(s.u64(base+r)) for r in [0x54dad78,0x54dada0,0x54dad80]}
  print(json.dumps(dict(gameassembly_base=hex(base),global_pointers=ptrs,modules=len(mods)),indent=2))
  table=s.u64(base+0x54dada0)
  rows=[]
  for idx in [4055,8139,16047,52947,35664,30402,17383]:
   klass=s.u64(table+idx*8);row=dict(type_index=idx,klass=hex(klass))
   if klass:
    row['class_first_320_hex']=s.read(klass,320).hex()
    try:
     fields=s.u64(klass+0x68);row['fields_ptr']=hex(fields)
     if fields:row['fields_first_160_hex']=s.read(fields,160).hex()
    except Exception as e:row['error']=str(e)
   rows.append(row)
  out=os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))),'outputs','PetitPlanet-audit','reverse','runtime-class-probe.json')
  json.dump(dict(gameassembly_base=hex(base),global_pointers=ptrs,classes=rows),open(out,'w'),indent=2)
  print(json.dumps(rows,indent=2))
