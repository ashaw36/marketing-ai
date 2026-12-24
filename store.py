"""Single-company SQLite store. Each request owns a short transaction."""
import os
import sqlite3
import release
import time
import json
import hashlib
import secrets
from pathlib import Path
from contextlib import contextmanager
from dotenv import load_dotenv
from fastapi import HTTPException

BASE=Path(__file__).resolve().parent
load_dotenv(BASE/'.env')
ROOT=Path(os.getenv('FLOW_DATA') or BASE/'data').resolve()
STAGES=['待联系','接洽中','方案报价','已成交','暂缓']
CHANNELS=['企业微信','微信','短信','AI 外呼','抖音','视频号','小红书','快手','朋友圈','数字人','其他']
SCHEMA="""
CREATE TABLE IF NOT EXISTS users(
 id INTEGER PRIMARY KEY, name TEXT NOT NULL COLLATE NOCASE UNIQUE,
 password TEXT NOT NULL, role TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS sessions(
 token TEXT PRIMARY KEY, user INTEGER REFERENCES users(id), expires INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS leads(
 id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, company TEXT NOT NULL,
 phone TEXT NOT NULL, city TEXT NOT NULL, source TEXT NOT NULL, note TEXT NOT NULL, channel_id TEXT NOT NULL,
 stage TEXT NOT NULL, owner INTEGER NOT NULL REFERENCES users(id),
 score INTEGER NOT NULL, reason TEXT NOT NULL, permission TEXT NOT NULL DEFAULT '待确认',
 proof TEXT NOT NULL DEFAULT '', created INTEGER NOT NULL, updated INTEGER NOT NULL, version INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS by_owner ON leads(owner,stage);
CREATE INDEX IF NOT EXISTS by_contact ON leads(phone,channel_id);
CREATE TABLE IF NOT EXISTS events(
 id INTEGER PRIMARY KEY, lead INTEGER NOT NULL REFERENCES leads(id) ON DELETE CASCADE,
 author TEXT NOT NULL, kind TEXT NOT NULL, body TEXT NOT NULL, created INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS events_by_lead ON events(lead,id);
CREATE TABLE IF NOT EXISTS tasks(
 id INTEGER PRIMARY KEY, title TEXT NOT NULL, owner INTEGER NOT NULL REFERENCES users(id),
 lead INTEGER REFERENCES leads(id) ON DELETE CASCADE, due INTEGER NOT NULL, done INTEGER NOT NULL DEFAULT 0, created INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS docs(id INTEGER PRIMARY KEY AUTOINCREMENT,title TEXT NOT NULL,
 body TEXT NOT NULL, category TEXT NOT NULL, author TEXT NOT NULL,created INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS drafts(id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL,
 title TEXT NOT NULL, body TEXT NOT NULL, author INTEGER NOT NULL REFERENCES users(id),created INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS videos(id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL,script TEXT NOT NULL,
 status TEXT NOT NULL, error TEXT NOT NULL DEFAULT '',author INTEGER REFERENCES users(id), created INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS accounts(id INTEGER PRIMARY KEY AUTOINCREMENT, channel TEXT NOT NULL,
 name TEXT NOT NULL, remote_id TEXT NOT NULL, UNIQUE(channel,remote_id));
CREATE TABLE IF NOT EXISTS jobs(id INTEGER PRIMARY KEY AUTOINCREMENT, key TEXT UNIQUE, kind TEXT NOT NULL, account INTEGER REFERENCES accounts(id),
 lead INTEGER REFERENCES leads(id) ON DELETE CASCADE, title TEXT NOT NULL, body TEXT NOT NULL, video_id INTEGER REFERENCES videos(id),
 status TEXT NOT NULL, creator INTEGER NOT NULL REFERENCES users(id), due INTEGER NOT NULL, created INTEGER NOT NULL,
 result TEXT NOT NULL DEFAULT '', tries INTEGER NOT NULL DEFAULT 0, sent_to TEXT NOT NULL DEFAULT '');
CREATE INDEX IF NOT EXISTS queue ON jobs(status,due);
CREATE TABLE IF NOT EXISTS receipts(id TEXT PRIMARY KEY, created INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY, actor TEXT NOT NULL, action TEXT NOT NULL, entity TEXT NOT NULL, created INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS inbox(id INTEGER PRIMARY KEY AUTOINCREMENT,lead INTEGER NOT NULL REFERENCES leads(id) ON DELETE CASCADE,
 visitor TEXT UNIQUE NOT NULL, name TEXT NOT NULL,unread INTEGER NOT NULL DEFAULT 0, takeover INTEGER NOT NULL DEFAULT 0, updated INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS messages(id INTEGER PRIMARY KEY AUTOINCREMENT,thread INTEGER NOT NULL REFERENCES inbox(id) ON DELETE CASCADE,
 role TEXT NOT NULL, text TEXT NOT NULL,created INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS message_thread ON messages(thread,id);
"""
def now(): return int(time.time())
def fail(msg, status=400): raise HTTPException(status, msg)
def clean(value, size=150, required=False):
    if value is None: value=''
    if not isinstance(value,str): fail('请输入文本')
    s=value.replace('\x00','').strip()
    if len(s)>size: fail(f'字段最长 {size} 字')
    if required and not s: fail('请填写必填项')
    return s

def number(x, lower=1,upper=2**53):
    try: n=int(x)
    except (TypeError,ValueError,OverflowError): fail('数字格式不正确')
    if not lower<=n<=upper: fail(f'数值应在 {lower} 和 {upper} 之间')
    return n

def choice(val, options):
    if val not in options: fail('选项无效')
    return val

@contextmanager
def db(write=False):
    c=sqlite3.connect(ROOT/'flow.sqlite3',timeout=12)
    c.row_factory=sqlite3.Row
    c.execute('PRAGMA foreign_keys=ON')
    c.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
    try:
        yield c
        c.commit()
    except BaseException:
        c.rollback()
        raise
    finally:
        c.close()

def one(c,sql,*args):
    r=c.execute(sql,args).fetchone()
    return dict(r) if r else None
def allrows(c,sql,*args):return [dict(r) for r in c.execute(sql,args)]
def get(c,table,i):
    item=one(c,f'SELECT * FROM {table} WHERE id=?',number(i))
    if not item:fail('这条记录已不存在',404)
    return item
def setting(c,key,default=''):
    s=one(c,'SELECT value FROM settings WHERE key=?',key)
    return s['value'] if s else default
def setting_set(c,key,value): c.execute('INSERT OR REPLACE INTO settings VALUES(?,?)',(key,value))
def log(c,user,action,entity=''):
    c.execute('INSERT INTO audit(actor,action,entity,created) VALUES(?,?,?,?)',(user['name'] if isinstance(user,dict) else user,action,str(entity),now()))
def admin(u):
    if u['role']!='admin': fail('此操作需要管理员权限',403)
def check_owner(u,owner):
    if u['role']!='admin' and u['id']!=owner:fail('没有该记录的访问权限',403)
def lead(c,u,i):
    r=get(c,'leads',i)
    check_owner(u,r['owner'])
    return r
def owner(c,u,i):
    i=number(i or u['id'])
    check_owner(u,i)
    if not get(c,'users',i)['active']:fail('成员已停用')
    return i
def event(c,i,user,kind,body):
    c.execute('INSERT INTO events(lead,author,kind,body,created) VALUES(?,?,?,?,?)',(i,user,kind,body,now()))
    c.execute('UPDATE leads SET updated=? WHERE id=?',(now(),i))
def task(c,title,user,due,lead_id=None):
    return c.execute('INSERT INTO tasks(title,owner,lead,due,created) VALUES(?,?,?,?,?)',(clean(title,240,True),user,lead_id,number(due,1,4102444800),now())).lastrowid
def initialize():
    ROOT.mkdir(parents=True,exist_ok=True)
    (ROOT/'videos').mkdir(exist_ok=True)
    with db() as c:
        c.commit()
        c.execute('PRAGMA journal_mode=WAL')
        if c.execute('PRAGMA user_version').fetchone()[0] not in range(release.LEVEL+1):
            raise RuntimeError('当前数据由更新的版本创建，禁止降级打开。')
        # Apply schema and all data transitions atomically, including on first run.
        c.executescript("BEGIN IMMEDIATE;\n"+SCHEMA)
        import crm_plus, sales_assist, wecom, contacts, amap, generations
        for module in (crm_plus,sales_assist,wecom,contacts,amap,generations):
            module.migrate(c)
        for module in release.modules():
            module.migrate(c)
        c.execute(f'PRAGMA user_version={release.LEVEL}')
        c.execute("UPDATE videos SET status='failed',error='合成时服务中断，请从工程重新导出或重新提交素材' WHERE status IN ('running','waiting')")
        c.execute("UPDATE jobs SET status='uncertain',result='服务中断，请核对渠道回执' WHERE status='sending'")
        for k,v in [('agent','耐心、准确的企业销售顾问'),('goal','了解需求和时间安排，把高意向客户移交给销售。')]:
            c.execute('INSERT OR IGNORE INTO settings VALUES(?,?)',(k,v))

