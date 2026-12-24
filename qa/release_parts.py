"""Prepare resumable GitHub Release assets from a verified standalone archive."""
import hashlib
from pathlib import Path
import re

base=Path(__file__).resolve().parent.parent
package=base/'见微营销工作台-v0.6.0-Windows-x64.zip'
folder=base/'qa'/'dist-v060'
folder.mkdir(exist_ok=True)
digest=(base/'v0.6.0.sha256').read_text('utf-8').split()[0]
name='Jianwei-0.6.0-Windows-x64.zip'
parts=[]
actual=hashlib.sha256()
checks=[digest+'  '+name]
with package.open('rb') as source:
    while block:=source.read(192*1024**2):
        actual.update(block)
        part=folder/(name+'.%03d'%(1+len(parts)))
        h=hashlib.sha256(block).hexdigest()
        part.write_bytes(block)
        parts.append(h)
        checks.append(h+'  '+part.name)
assert actual.hexdigest()==digest
text=(base/'Download-Jianwei.cmd').read_text('utf-8')
text=text.replace('/v0.1.0','/v0.6.0').replace("Jianwei-Windows-x64.zip",name)
text=re.sub(r"\$zipHash = '[a-f0-9]+'","$zipHash = '"+digest+"'",text)
text=re.sub(r"\$parts = @\(.*?\n\)", "$parts = @(\n"+''.join("    '"+h+"'\n" for h in parts)+")",text,flags=re.S)
assert digest in text and all(h in text for h in parts)
(folder/'Download-Jianwei.cmd').write_text(text,'utf-8',newline='\r\n')
(folder/'SHA256SUMS.txt').write_text('\n'.join(checks)+'\n','utf-8')
print('Verified and split',len(parts),digest)
