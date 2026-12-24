"""Private readiness summary and opt-in scheduled, verified snapshots."""
import logging
import os
import shutil
import threading
import time
from pathlib import Path
from fastapi import APIRouter, Depends
import maintenance
import store
from store import admin, db, fail, log, now, one, setting, setting_set
from security import current, throttle

router = APIRouter(prefix='/api/ops')
_backup_lock = threading.Lock()


def backup_dir():
    path = os.getenv('FLOW_BACKUP_DIR','').strip()
    if not path:
        return None
    dest = Path(path).resolve()
    if not Path(path).is_absolute() or dest.is_relative_to(store.ROOT):
        fail('备份位置应为数据目录之外的绝对路径。')
    return dest


def snapshot(actor,scheduled=False):
    folder = backup_dir()
    if folder is None:
        fail('请在服务端设置 FLOW_BACKUP_DIR 并重启后再备份。')
    if not _backup_lock.acquire(False):
        fail('已有备份正在进行。',409)
    try:
        if scheduled:
            with db() as c:
                if int(setting(c,'ops_last_backup','0'))+86400 > now():
                    return
        try:
            archive = maintenance.backup(store.ROOT,folder)
        except Exception as exc:
            logging.error('Backup failed: %s',type(exc).__name__)
            with db(True) as c:
                setting_set(c,'ops_backup_error','请检查磁盘空间、成片和目录权限。')
                log(c,actor,'备份失败')
            fail('备份未通过校验，请检查空间、成片和目录权限。',503)
        with db(True) as c:
            setting_set(c,'ops_last_backup',str(now()))
            setting_set(c,'ops_backup_error','')
            log(c,actor,'备份与校验完成',archive.name)
        return {'name':archive.name}
    finally:
        _backup_lock.release()


def worker(stop):
    if not os.getenv('FLOW_BACKUP_DIR','').strip():
        return
    while not stop.wait(15):
        try:
            snapshot('系统',scheduled=True)
        except Exception as exc:
            logging.error('Scheduled backup unavailable: %s',type(exc).__name__)
        if stop.wait(3585):
            return


@router.post('/backup')
def manual(u=Depends(current)):
    admin(u)
    throttle(('snapshot',u['id']),3,300)
    return snapshot(u)


@router.get('')
def status(u=Depends(current)):
    admin(u)
    with db() as c:
        gen=one(c,"""SELECT count(*) FILTER(WHERE status='waiting') waiting,
                     count(*) FILTER(WHERE status='running') running,
                     count(*) FILTER(WHERE status='failed' AND updated>?) failed
                     FROM generations""",now()-86400)
        sent=one(c,"SELECT count(*) n FROM jobs WHERE status='uncertain'")['n']
        overdue=one(c,"SELECT count(*) n FROM tasks WHERE done=0 AND due<?",now())['n']
        last=int(setting(c,'ops_last_backup','0'))
        error=setting(c,'ops_backup_error')
        kf=one(c,"SELECT count(*) n FROM kf_accounts WHERE error!=''")['n']
    alerts=[]
    if sent: alerts.append(f'{sent} 项渠道任务待核实，请先核对实际投递结果。')
    if kf: alerts.append(f'{kf} 个微信客服账号同步异常。')
    if gen['failed']: alerts.append(f"过去 24 小时有 {gen['failed']} 个生成任务失败。")
    if error: alerts.append(error)
    free=shutil.disk_usage(store.ROOT).free//1048576
    if free<2048:alerts.append('数据盘剩余空间不足 2 GB，请尽快处理。')
    try:
        enabled=bool(backup_dir())
    except Exception:
        enabled=False
        alerts.append('请检查服务器备份路径。')
    if enabled and last and last<now()-90000:
        alerts.append('上次成功备份已超过 25 小时。')
    return dict(version=store.release.VERSION,generation=gen,unconfirmed=sent,overdue=overdue,alerts=alerts,
                model=os.getenv('AI_MODEL') or '本地规则',enabled=enabled,backup=last,
                busy=_backup_lock.locked(),free=free,worker=os.getenv('FLOW_WORKER','1')!='0')
