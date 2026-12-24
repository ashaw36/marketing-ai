"""Offline Mandarin ASR shared by uploaded benchmarks and call reviews."""
from pathlib import Path
from threading import Lock
import subprocess
from imageio_ffmpeg import get_ffmpeg_exe

MODEL = Path(__file__).resolve().parent/'models'/'asr'
guard = Lock()
RATE = 16000


def transcribe(path):
    if not guard.acquire(False):
        raise RuntimeError('另一段录音正在转写，请稍后再试')
    try:
        return _run(Path(path))
    except (RuntimeError, ValueError):
        raise
    except Exception:
        raise RuntimeError('转写失败，请检查音轨和离线识别组件') from None
    finally:
        guard.release()


def _run(path):
    model, tokens = MODEL/'model.int8.onnx', MODEL/'tokens.txt'
    if not model.is_file() or not tokens.is_file():
        raise RuntimeError('尚未安装中文识别模型，请使用完整包或手工填写口播')
    import numpy as np
    import sherpa_onnx
    proc = subprocess.run([get_ffmpeg_exe(), '-nostdin','-loglevel','error',
        '-protocol_whitelist','file,pipe','-threads','2','-i',str(path.resolve()),
        '-map','0:a:0','-t','901','-ar',str(RATE),'-ac','1','-f','f32le','pipe:1'],
        stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=80,
        creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    if proc.returncode or not proc.stdout:
        raise ValueError('没有可读取的音轨')
    samples=np.frombuffer(proc.stdout,dtype='<f4')
    if len(samples)>900*RATE:
        raise ValueError('单次转写请控制在 15 分钟内')
    recognizer = sherpa_onnx.OfflineRecognizer.from_paraformer(
        paraformer=str(model),tokens=str(tokens),num_threads=2)
    lines=[]
    start=0
    while start<len(samples):
        end=min(len(samples),start+25*RATE)
        # Cut along the quietest 100 ms in the last five seconds.
        if end<len(samples):
            windows=samples[end-5*RATE:end].reshape(50,-1)
            end=end-5*RATE+int(np.abs(windows).mean(axis=1).argmin())*(RATE//10)+RATE//20
        audio=samples[start:end]
        if len(audio)>=RATE//5 and np.max(np.abs(audio))>.005:
            stream=recognizer.create_stream()
            stream.accept_waveform(RATE,audio)
            recognizer.decode_stream(stream)
            if stream.result.text.strip():
                lines.append(stream.result.text.strip())
        start=end
    if not lines:
        raise ValueError('没有识别出清晰口播，请手工核对原音')
    return '。'.join(lines)
