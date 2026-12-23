"""Start the loopback instance, or reopen an existing local workspace."""
from pathlib import Path
import os,sys,threading,time,webbrowser,socket,json,urllib.request
import uvicorn
from dotenv import load_dotenv
BASE=Path(__file__).resolve().parent
os.chdir(BASE)
load_dotenv(BASE/'.env')
def main():
    port=int(os.getenv('PORT') or 8765)
    url=f'http://127.0.0.1:{port}/'
    client=urllib.request.build_opener(urllib.request.ProxyHandler({}))
    def online():
        try:
            with client.open(url+'health',timeout=1) as r:
                return json.loads(r.read(200)).get('app')=='jianwei'
        except Exception:return False
    def browse():
        if '--no-open' not in sys.argv:webbrowser.open(url,new=2)
    flag=Path(os.getenv('FLOW_DATA') or BASE/'data').resolve()/'shutdown.request'
    if '--stop' in sys.argv:
        if not online():
            print('当前没有运行中的本机服务。')
            return
        if not flag.parent.is_dir():raise SystemExit('找不到当前服务的数据目录')
        flag.touch()
        for _ in range(90):
            time.sleep(.5)
            if not online():
                print('本机服务已停止。')
                return
        raise SystemExit('服务仍在运行。请等待后台任务完成后重试。')
    if online():
        print('见微已在运行，访问地址为 '+url)
        browse()
        return
    with socket.socket() as s:
        try:s.bind(('127.0.0.1',port))
        except OSError:raise SystemExit(f'端口 {port} 正在使用。请在 .env 中修改 PORT。')
    print('正在启动见微营销工作台，首次载入模型需要一点时间。')
    print(url+'  使用时请保持此窗口开启，按 Ctrl+C 停止服务。')
    if '--no-open' not in sys.argv:
        def wait():
            for _ in range(150):
                if online():browse();return
                time.sleep(.7)
        threading.Thread(target=wait,daemon=True).start()
    import app
    flag.unlink(missing_ok=True)
    server=uvicorn.Server(uvicorn.Config(app.app,host='127.0.0.1',port=port,proxy_headers=False,access_log=False,timeout_keep_alive=8))
    def stop_signal():
        while not server.should_exit:
            if server.started and flag.is_file():
                flag.unlink(missing_ok=True)
                server.should_exit=True
                break
            time.sleep(.5)
    threading.Thread(target=stop_signal,daemon=True).start()
    server.run()
    if not server.started:raise SystemExit(1)
if __name__=='__main__':main()

