"""Local-only console configuration. Never read these values back into web pages."""
from getpass import getpass
import os
from pathlib import Path
import re
import tempfile
from dotenv import dotenv_values

def save(path,workspace,key):
    if not re.fullmatch(r'[a-zA-Z0-9-]{1,63}',workspace) and workspace:
        raise ValueError('业务空间 ID 仅支持字母、数字和短横线')
    if not re.fullmatch(r'[A-Za-z0-9_.-]{12,256}',key):
        raise ValueError('密钥格式有误，请在百炼控制台核对。')
    old=path.read_text(encoding='utf-8-sig') if path.exists() else ''
    values={'PRESENTER_PROVIDER':'bailian','PRESENTER_WORKSPACE':workspace,'PRESENTER_BAILIAN_KEY':key}
    if path.exists() and path.is_symlink():raise ValueError('请在服务目录使用普通 .env 文件')
    lines=old.splitlines()
    for name,value in values.items():
        if "\n" in str(dotenv_values(path).get(name,'')):raise ValueError('已有多行配置，请管理员直接维护 .env')
        lines=[line for line in lines if not re.match(r'^\s*(?:export\s+)?'+name+r'\s*=',line)]
        lines.append(name+'='+value)
    with tempfile.NamedTemporaryFile(mode='w',dir=path.parent,suffix='.tmp',delete=False,encoding='utf-8') as f:
        tmp=Path(f.name)
        f.write('\n'.join(lines)+'\n')
    try:
        if not all(dotenv_values(tmp).get(k)==v for k,v in values.items()):raise ValueError('配置格式冲突，原文件未改变')
        os.replace(tmp,path)
    finally:tmp.unlink(missing_ok=True)


if __name__=='__main__':
    print('见微数字人 · 阿里云百炼（北京）')
    print('使用者须有权限操作此服务器。密钥只保存在此目录的 .env，请限制目录访问权限。')
    print('本步骤不上传人像、不试生成、不下单。只有审核提交后才会调用付费服务。')
    print('API Key 管理 https://bailian.console.aliyun.com/model/settings/api-key')
    workspace=input('北京业务空间 ID（建议填写，新版域名需要。旧版地址可留空） ').strip()
    key=getpass('粘贴专用 API Key 后按回车，输入不显示，留空退出 ').strip()
    if key:
        try:
            save(Path(__file__).resolve().parent/'.env',workspace,key)
            print('配置已保存。请停启正式工作台，打开数字人口播，点击检查连接。')
        except ValueError as exc:
            print(exc)
            raise SystemExit(1)
        except OSError:
            print('配置写入失败，请检查当前用户目录写入权限。')
            raise SystemExit(1)
