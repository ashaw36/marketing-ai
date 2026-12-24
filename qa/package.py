"""Build and validate the standalone Windows offline distribution from staged dependencies."""
from pathlib import Path
import zipfile,sys,hashlib,os,subprocess,requests,time,tempfile
root=Path(__file__).resolve().parent.parent
files=[p for p in root.glob('*') if (p.suffix in ['.py','.md','.cmd'] or p.name in ('requirements.txt','.env.example','.gitignore')) and p.name not in ('Download-Jianwei.cmd','README.md')]
files.extend([root/'qa/browser_flows.py',root/'qa/live.py',root/'qa/package.py'])
for folder in ('runtime','llama','models','static','示例','docs','ops'):
 files.extend([p for p in (root/folder).rglob('*') if p.is_file() and '__pycache__' not in p.parts and p.suffix not in ['.pyc','.part'] and (folder!='llama' or p.suffix!='.exe' or p.name=='llama-server.exe') and (folder!='ops' or p.name in ('Startup.ps1','Caddyfile.example')) and (folder!='docs' or p.name in ('智能销售.md','客户管理.md','微信客服.md','试点部署.md'))])
dest=root/'见微营销工作台-v0.2.0-Windows-x64.zip'
with zipfile.ZipFile(dest,'w',allowZip64=True) as z:
 for f in files:
  rel=f.relative_to(root)
  assert rel.parts[0] not in ('.env','data','.venv') and f.suffix not in ['.db','.sqlite3']
  z.write(f,'Jianwei/'+rel.as_posix(),compress_type=zipfile.ZIP_STORED if f.suffix in ('.gguf','.mp4') else zipfile.ZIP_DEFLATED,compresslevel=3 if f.suffix not in ('.gguf','.mp4') else None)
print('package',dest.stat().st_size,len(files))
with zipfile.ZipFile(dest) as z, tempfile.TemporaryDirectory() as d:
 assert z.testzip() is None
 r=Path(d)/'独立运行 包'
 z.extractall(r)
 base=r/'Jianwei'
 print('Verified archive & extracted')
 assert not (base/'data').exists()
 py=str(base/'runtime/python.exe')
 env={**os.environ,'PORT':'18772','FLOW_WORKER':'0','FLOW_LOCAL':'1','PYTHON_DOTENV_DISABLED':'1','FLOW_DATA':str(base/'data'),'AI_BASE_URL':'','AI_MODEL':'','AI_API_KEY':'','FLOW_BACKUP_DIR':'','WECOM_KF_ENABLED':'0'}
 u='http://127.0.0.1:18772'
 p=subprocess.Popen([py,'-B','-X','utf8','launch.py','--no-open'],env=env,cwd=base)
 try:
  for k in range(240):
   if p.poll()!=None:raise RuntimeError('standalone startup failed')
   try:
    if requests.get(u+'/health',timeout=2).ok:break
   except Exception:time.sleep(.4)
  assert requests.get(u+'/api/session').json()['setup']
  assert requests.get(u+'/static/app.js').ok
  assert all(requests.get(u+'/static/'+f,timeout=5).ok for f in ('queue.js','wecom.js','contacts.js','ops.js','sales_assist.js'))
  print('Verified standalone server')
  subprocess.run([py,'-B','-X','utf8','launch.py','--stop'],env=env,check=True,cwd=base)
  p.wait(timeout=20)
 finally:
  if p.poll() is None:p.terminate();p.wait()
with open(dest,'rb') as f:h=hashlib.file_digest(f,'sha256').hexdigest()
(root/'v0.2.0.sha256').write_text(h+'  '+dest.name+'\n',encoding='utf-8')
print(h)

