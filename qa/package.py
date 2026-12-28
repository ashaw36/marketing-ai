"""Build and validate the standalone Windows offline distribution from staged dependencies."""
from pathlib import Path
import zipfile,sys,hashlib,os,subprocess,requests,time,tempfile,runpy
root=Path(__file__).resolve().parent.parent
files=[p for p in root.glob('*') if (p.suffix in ['.py','.md','.cmd'] or p.name in ('requirements.txt','requirements-playwright.txt','.env.example','.gitignore','.dockerignore')) and p.name not in ('Download-Jianwei.cmd','Download-v060.cmd','Download-v064.cmd')]
files.extend([root/'qa/check_docs.py',root/'qa/presenter_flows.py',root/'qa/knowledge_flows.py',root/'qa/market_flows.py',root/'qa/content_flows.py',root/'qa/growth_flows.py',root/'qa/leadpool_flows.py',root/'qa/sales_flows.py',root/'qa/verify_social_preview.py',root/'qa/browser_flows.py',root/'qa/live.py',root/'qa/bailian_check.py',root/'qa/package.py'])
for folder in ('runtime','llama','models','static','示例','docs','ops','gpu'):
 files.extend([p for p in (root/folder).rglob('*') if p.is_file() and (folder!='gpu' or p.parent==root/'gpu' and p.name in ('Dockerfile','server.py','worker.py','musetalk_runner.py','test_musetalk_runner.py','install_models.py','requirements-inference.txt')) and 'bin' not in p.relative_to(root).parts and '__pycache__' not in p.parts and p.suffix not in ['.pyc','.part'] and (folder!='llama' or p.suffix!='.exe' or p.name=='llama-server.exe') and (folder!='ops' or p.name in ('Startup.ps1','Caddyfile.example','Read-Image.ps1')) and (folder!='docs' or p.parent==root/'docs' and p.suffix=='.md')])
from check_docs import check_docs
check_docs(root,files)
version=runpy.run_path(str(root/'release.py'))['VERSION']
dest=root/f'见微营销工作台-v{version}-Windows-x64.zip'
with zipfile.ZipFile(dest,'w',allowZip64=True) as z:
 for f in files:
  rel=f.relative_to(root)
  assert not f.is_symlink() and rel.parts[0] not in ('.env','data','.venv','backups','preview-data') and f.suffix not in ['.key','.db','.sqlite3','.log']
  assert not any(p.startswith('.env') and p!='.env.example' for p in rel.parts)
  z.write(f,'Jianwei/'+rel.as_posix(),compress_type=zipfile.ZIP_STORED if f.suffix in ('.gguf','.mp4','.onnx') else zipfile.ZIP_DEFLATED,compresslevel=3 if f.suffix not in ('.gguf','.mp4','.onnx') else None)
print('package',dest.stat().st_size,len(files))
with zipfile.ZipFile(dest) as z, tempfile.TemporaryDirectory() as d:
 assert z.testzip() is None
 r=Path(d)/'独立运行 包'
 z.extractall(r)
 base=r/'Jianwei'
 print('Verified archive & extracted')
 assert not (base/'data').exists()
 py=str(base/'runtime/python.exe')
 env={**os.environ,'PORT':'18773','FLOW_WORKER':'0','FLOW_LOCAL':'1','PYTHON_DOTENV_DISABLED':'1','FLOW_DATA':str(base/'data'),'AI_BASE_URL':'','AI_MODEL':'','AI_API_KEY':'','FLOW_BACKUP_DIR':'','WECOM_KF_ENABLED':'0'}
 u='http://127.0.0.1:18773'
 p=subprocess.Popen([py,'-B','-X','utf8','launch.py','--no-open'],env=env,cwd=base)
 try:
   ready=False
   for k in range(240):
    if p.poll()!=None:raise RuntimeError('standalone startup failed')
    try:
     if requests.get(u+'/health',timeout=2).ok:
      ready=True
      break
    except Exception:time.sleep(.4)
    time.sleep(.4)
   if not ready: raise RuntimeError('standalone startup timed out')
   time.sleep(1)
   session=None
   for _ in range(8):
    try:
     session=requests.get(u+'/api/session',timeout=3)
     if session.ok: break
    except requests.RequestException: time.sleep(.5)
   assert session is not None and session.ok, ('session unavailable',p.poll())
   assert session.json()['setup']
   assert requests.get(u+'/static/app.js').ok
   assert all(requests.get(u+'/static/'+f,timeout=5).ok for f in ('growth.js','growth.css','presenter.js','presenter.css','features.js','knowledge.js','knowledge.css','documents.css','documents.js','prospect.js','geo.js','projects.js','publishing.js','nurture.js','services.js','avatars.js','queue.js','wecom.js','contacts.js','ops.js','sales_assist.js'))
   assert requests.get(u+'/health').json()['version']==version
   assert requests.get(u+'/api/documents').status_code==401
   assert requests.get(u+'/api/documents/libraries').status_code==401
   assert (base/'ops/Read-Image.ps1').exists() and (base/'models/asr/model.int8.onnx').stat().st_size==238429929
   assert (base/f'docs/v{version}一次性验收.md').exists() and (base/'docs/开发进度.md').exists()
   assert (base/'docs/数字人快速上手.md').exists() and (base/'配置数字人.cmd').exists()
   assert requests.get(u+'/api/presenter').status_code==401
   subprocess.run([py,'-B','-X','utf8','-c','import cv2,alibabacloud_oss_v2 as oss, presenter; assert cv2.__version__.startswith("4.13")'],env=env,check=True,cwd=base)
   print('Verified standalone server')
   subprocess.run([py,'-B','-X','utf8','launch.py','--stop'],env=env,check=True,cwd=base)
   p.wait(timeout=20)
 finally:
  if p.poll() is None:p.terminate();p.wait()
with open(dest,'rb') as f:h=hashlib.file_digest(f,'sha256').hexdigest()
(root/f'v{version}.sha256').write_text(h+'  '+dest.name+'\n',encoding='utf-8',newline='\n')
print(h)
