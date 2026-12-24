"""Bearer-authenticated single-company GPU gateway. Run uvicorn server:app --workers 1."""
from __future__ import annotations

from contextlib import asynccontextmanager
import os
import re
import secrets
from threading import BoundedSemaphore

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile

if __package__:
    from .worker import Queue
else:
    from worker import Queue


def create_app(queue=None, *, background=True):
    uploads=BoundedSemaphore(2)

    @asynccontextmanager
    async def lifespan(app):
        key=os.getenv('JW_GPU_KEY','').strip()
        if len(key)<32 or not key.isascii() or any(ch.isspace() for ch in key):
            raise RuntimeError('请配置独立的 JW_GPU_KEY，至少 32 位无空白 ASCII 字符。')
        app.state.auth=('Bearer '+key).encode('ascii')
        app.state.jobs=queue or Queue()
        await run_in_threadpool(app.state.jobs.start,background=background)
        try:
            yield
        finally:
            await run_in_threadpool(app.state.jobs.close)

    app=FastAPI(lifespan=lifespan,docs_url=None,redoc_url=None,openapi_url=None)

    @app.middleware('http')
    async def protect(request:Request,call_next):
        if not secrets.compare_digest(request.headers.get('authorization','').encode(),app.state.auth):
            return JSONResponse({'detail':'请核对口型服务授权。'},401,headers={'WWW-Authenticate':'Bearer'})
        if request.method=='POST':
            length=request.headers.get('content-length','')
            if not re.fullmatch('[0-9]{1,10}',length) or request.headers.get('transfer-encoding'):
                return JSONResponse({'detail':'请提供上传内容长度。'},411)
            if int(length)>64*1024**2:
                return JSONResponse({'detail':'上传请求不能超过 64 MB。'},413)
        response=await call_next(request)
        response.headers['Cache-Control']='private, no-store'
        response.headers['X-Content-Type-Options']='nosniff'
        return response

    @app.get('/health')
    def health():
        return {'ready':app.state.jobs.ready()}

    @app.post('/renders')
    async def submit(request:Request):
        if not uploads.acquire(blocking=False):
            raise HTTPException(429,'正在接收其他素材，请稍后再试。')
        try:
            async with request.form(max_files=2,max_fields=2) as form:
                client_id,expires=form.get('client_id'),form.get('expires')
                face,audio=form.get('face'),form.get('audio')
                if (not isinstance(face,UploadFile) or not isinstance(audio,UploadFile)
                        or not isinstance(client_id,str) or not isinstance(expires,str)
                        or not re.fullmatch('[0-9]{1,10}',expires)):
                    raise HTTPException(400,'请提供授权形象、WAV、client_id 和有效的 expires 秒数。')
                job_id=await run_in_threadpool(app.state.jobs.submit,client_id,int(expires),face.file,audio.file)
                return {'job_id':job_id}
        finally:
            uploads.release()

    @app.get('/renders/{job_id}')
    def status(job_id:str):
        return app.state.jobs.status(job_id)

    @app.get('/renders/{job_id}/file')
    def file(job_id:str):
        path=app.state.jobs.status(job_id,download=True)
        return FileResponse(path,media_type='video/mp4',filename='presenter.mp4')

    return app


app=create_app()
