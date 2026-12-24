"""Optional bundled GGUF. Server lifetime is bound to the app process."""
import os, secrets, subprocess, time, socket
import httpx
from store import BASE,ROOT
from pathlib import Path

def _bind_lifetime(proc):
    """Do not leave a model in memory after the Windows host is closed."""
    if os.name!='nt':return
    import ctypes as ct
    from ctypes import wintypes as wt
    dll=ct.WinDLL('kernel32',use_last_error=True)
    dll.CreateJobObjectW.argtypes=[ct.c_void_p,wt.LPCWSTR]
    dll.CreateJobObjectW.restype=wt.HANDLE
    dll.SetInformationJobObject.argtypes=[wt.HANDLE,ct.c_int,ct.c_void_p,wt.DWORD]
    dll.AssignProcessToJobObject.argtypes=[wt.HANDLE,wt.HANDLE]
    dll.CloseHandle.argtypes=[wt.HANDLE]
    job=dll.CreateJobObjectW(None,None)
    if not job:return
    # JOBOBJECT_EXTENDED_LIMIT_INFORMATION, BasicLimitInformation.LimitFlags
    buf=ct.create_string_buffer(144 if ct.sizeof(ct.c_void_p)==8 else 112)
    ct.c_uint32.from_buffer(buf,16).value=0x2000
    if not dll.SetInformationJobObject(job,9,buf,len(buf)) or not dll.AssignProcessToJobObject(job,int(proc._handle)):
        dll.CloseHandle(job)
        return
    proc.flow_job=job

def launch():
    exe=BASE/'llama'/'llama-server.exe'
    model=BASE/'models'/'Qwen3-4B-Instruct-2507-Q4_K_M.gguf'
    if os.getenv('AI_BASE_URL') or os.getenv('AI_MODEL') or os.getenv('FLOW_LOCAL','1')!='1' or not model.is_file() or not exe.is_file():
        return None
    with socket.socket() as sock:
        sock.bind(('127.0.0.1',0))
        port=sock.getsockname()[1]
    url=f'http://127.0.0.1:{port}'
    key=secrets.token_urlsafe(32)
    args=[str(exe),'-m',os.path.relpath(model,exe.parent),'--host','127.0.0.1','--port',str(port),'-c','16384','-np','1','-t',str(max(1,min(int(os.getenv('FLOW_THREADS') or 6),os.cpu_count() or 6))),'--alias','Qwen3-4B','--no-webui','--no-warmup','--log-disable']
    env={k:v for k,v in os.environ.items() if k.upper() in ('PATH','TEMP','TMP','SYSTEMROOT','WINDIR','LOCALAPPDATA','USERPROFILE','APPDATA','PROGRAMDATA','COMSPEC')}
    env['LLAMA_API_KEY']=key
    p=subprocess.Popen(args,env=env,cwd=exe.parent,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    try:
        _bind_lifetime(p)
        with httpx.Client(trust_env=False,timeout=3) as client:
            for _ in range(120):
                if p.poll() is not None:break
                try:
                    if client.get(url+'/health').status_code==200:
                        if client.post(url+'/v1/chat/completions',headers={'Connection':'close'}).status_code!=401:break
                        if client.get(url+'/v1/models',headers={'Authorization':'Bearer '+key}).status_code!=200:break
                        os.environ.update(AI_MODEL='Qwen3-4B',AI_API_KEY=key,AI_BASE_URL=url+'/v1')
                        return p
                except httpx.HTTPError:pass
                time.sleep(.5)
    except BaseException:
        p.terminate()
        raise
    p.terminate()
    p.wait(timeout=10)
    raise RuntimeError('本地模型启动失败，可以设置 FLOW_LOCAL=0 仅使用离线规则。')
def stop(p):
    if p is not None:
        p.terminate()
        p.wait(timeout=10)
        for name in ('AI_BASE_URL','AI_MODEL','AI_API_KEY'):os.environ.pop(name,None)

