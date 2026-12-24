"""One isolated, offline MuseTalk 1.5 job. Audio input is always supplied by the caller."""
from __future__ import annotations

import argparse
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import wave

if __package__:
    from . import install_models as models
else:
    import install_models as models

FPS = 25
MAX_SECONDS = 119
VIDEO_FORMATS = 'mov,mp4,m4a,3gp,3g2,mj2,matroska,webm,avi,image2,jpeg_pipe,png_pipe,webp_pipe'
AUDIO_FORMATS = 'wav,mp3,ogg,aac,mov,mp4,m4a,3gp,3g2,mj2,matroska,webm'


def _input(path: Path, *, video=False):
    options = ['-protocol_whitelist', 'file', '-format_whitelist', VIDEO_FORMATS if video else AUDIO_FORMATS,
               '-threads', '2']
    if video:
        options += ['-max_pixels', '40000000']
    return [*options, '-i', str(path)]


def _ffmpeg(args, folder, error):
    result = subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-xerror', '-y', *args],
                            cwd=folder, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.PIPE, timeout=240)
    if result.returncode:
        raise RuntimeError(error)


def _streams(path: Path):
    result = subprocess.run(['ffprobe', '-v', 'error', '-show_entries',
                             'stream=codec_type,codec_name,width,height,nb_frames,duration,avg_frame_rate',
                             '-of', 'json', str(path)], stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=30)
    if result.returncode:
        raise RuntimeError('无法读取生成视频')
    return {s['codec_type']: s for s in json.loads(result.stdout)['streams']}


def _prepare(folder: Path, face: Path, audio: Path):
    # Downsample only the copy used by Whisper. A hard decode cap bounds oversized and unknown-duration inputs.
    _ffmpeg([*_input(audio), '-map', '0:a:0', '-vn', '-t', str(MAX_SECONDS + 1),
             '-ar', '16000', '-ac', '1', '-c:a', 'pcm_s16le', '-map_metadata', '-1', 'drive.wav'],
            folder, '驱动音频无法解码')
    with wave.open(str(folder/'drive.wav')) as wav:
        duration = wav.getnframes() / wav.getframerate()
    if not .25 <= duration <= MAX_SECONDS:
        raise RuntimeError('驱动音频时长需为 0.25 至 119 秒')
    # A still becomes a one-frame video. This also avoids the image-only cleanup bug in upstream inference.py.
    # The upstream frame_list_cycle / coord_list_cycle / input_latent_list_cycle mirror the source as needed.
    vf = ("fps=25:round=up,scale=w='if(gt(iw,ih),min(iw,1280),min(iw,720))':"
          "h='if(gt(iw,ih),min(ih,720),min(ih,1280))':force_original_aspect_ratio=decrease:"
          "force_divisible_by=2,setsar=1,format=yuv420p")
    _ffmpeg([*_input(face, video=True), '-map', '0:V:0', '-an', '-t', str(duration), '-vf', vf,
             '-map_metadata', '-1', '-c:v', 'libx264', '-threads', '3', '-crf', '16',
             '-preset', 'veryfast', 'source.mp4'], folder, '请提供有效的本人照片或单人视频')
    source = _streams(folder/'source.mp4').get('video')
    if not source or int(source.get('nb_frames', 0)) < 1 or min(source['width'], source['height']) < 128:
        raise RuntimeError('图片或视频过小，最短边至少需 128 像素')
    return duration


def _infer(folder: Path):
    models.check_ready()
    import torch
    if not torch.cuda.is_available():
        raise RuntimeError('未找到可用的 NVIDIA GPU')
    batch = int(os.getenv('MUSETALK_BATCH', '4'))
    if not 1 <= batch <= 32:
        raise RuntimeError('MUSETALK_BATCH 仅支持 1 至 32')
    # Upstream builds shell strings internally. Use only fixed relative paths in those strings.
    for name in ('models', 'musetalk', 'scripts'):
        (folder/name).symlink_to(models.ROOT/name, target_is_directory=True)
    (folder/'job.yaml').write_text('task_0:\n  video_path: source.mp4\n  audio_path: drive.wav\n', encoding='ascii')
    env = {k: v for k, v in os.environ.items() if k in {
        'PATH', 'HOME', 'LANG', 'LC_ALL', 'CUDA_VISIBLE_DEVICES', 'NVIDIA_VISIBLE_DEVICES',
        'NVIDIA_DRIVER_CAPABILITIES', 'LD_LIBRARY_PATH', 'OMP_NUM_THREADS', 'CUDA_HOME'}}
    env.update(HF_HUB_OFFLINE='1', TRANSFORMERS_OFFLINE='1', HF_HUB_DISABLE_TELEMETRY='1',
               TORCH_HOME=str(models.MODELS/'torch'), PYTHONDONTWRITEBYTECODE='1',
               PYTHONPATH=str(models.ROOT), TMPDIR=str(folder), MPLCONFIGDIR=str(folder/'mpl'))
    cmd = [sys.executable, '-m', 'scripts.inference', '--inference_config', 'job.yaml',
           '--result_dir', 'results', '--unet_model_path', 'models/musetalkV15/unet.pth',
           '--unet_config', 'models/musetalkV15/musetalk.json', '--whisper_dir', 'models/whisper',
           '--vae_type', 'sd-vae', '--version', 'v15', '--fps', str(FPS), '--batch_size', str(batch),
           '--output_vid_name', 'render.mp4', '--use_float16']
    result = subprocess.run(cmd, cwd=folder, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, timeout=int(os.getenv('MUSETALK_TIMEOUT', '1800')))
    # The normal CLI catches per-task exceptions and may exit zero. Do not accept truncated output.
    if b'out of memory' in result.stdout.lower():
        raise RuntimeError('GPU 显存不足，请减小 MUSETALK_BATCH 或降低画面分辨率')
    if result.returncode or b'Error occurred' in result.stdout or b'Results saved to' not in result.stdout:
        raise RuntimeError('MuseTalk 推理未完整结束，请检查人脸可见性、模型和 GPU 环境')
    return folder/'results'/'v15'/'render.mp4'


def _finish(folder: Path, inferred: Path, audio: Path, duration: float):
    if not inferred.is_file() or not inferred.stat().st_size:
        raise RuntimeError('推理未返回成片')
    # Whisper uses floor(duration * 25); never loop or stretch a partially generated result.
    video = _streams(inferred).get('video', {})
    if (video.get('codec_name') != 'h264' or
            abs(int(video.get('nb_frames', 0)) - math.floor(duration * FPS)) > 1 or
            abs(float(video.get('duration', 0)) - duration) > .081):
        raise RuntimeError('推理帧数不完整，请确保人物始终正面入镜、无遮挡')
    # Preserve the upstream video stream unless the gateway's 100 MiB cap is at risk.
    codec = ['-c:v', 'copy']
    if inferred.stat().st_size + duration*24000 > 98 * 1024**2:
        codec = ['-c:v', 'libx264', '-preset', 'veryfast', '-threads', '3', '-crf', '20',
                 '-maxrate', '6000k', '-bufsize', '6000k', '-pix_fmt', 'yuv420p']
    _ffmpeg(['-i', str(inferred), *_input(audio), '-map', '0:v:0', '-map', '1:a:0',
             '-map_metadata', '-1', '-map_chapters', '-1', *codec, '-c:a', 'aac',
             '-b:a', '192k', '-t', f'{duration:.6f}', '-movflags', '+faststart', 'finished.mp4'],
            folder, '无法合并原始驱动音频')
    path = folder/'finished.mp4'
    streams = _streams(path)
    if (streams.get('audio', {}).get('codec_name') != 'aac'
            or streams.get('video', {}).get('codec_name') != 'h264'
            or any(abs(float(streams[k].get('duration', 0)) - duration) > .09 for k in ('audio', 'video'))):
        raise RuntimeError('视频或音频时长不符合预期')
    _ffmpeg(['-i', str(path), '-map', '0:v:0', '-map', '0:a:0', '-f', 'null', '-'],
            folder, '成片解码校验未通过')
    return path


def run(face: Path, audio: Path, output: Path):
    if not all(x.is_absolute() for x in (face, audio, output)):
        raise ValueError('请提供绝对路径')
    if not face.is_file() or not audio.is_file() or output.exists() or output.is_symlink():
        raise ValueError('输入缺失或目标文件已存在')
    if not output.parent.is_dir():
        raise ValueError('输出目录不存在')
    with tempfile.TemporaryDirectory(dir=output.parent, prefix='inference-') as tmp:
        folder = Path(tmp)
        duration = _prepare(folder, face, audio)
        inferred = _infer(folder)
        _finish(folder, inferred, audio, duration).replace(output)


if __name__ == '__main__':
    cli = argparse.ArgumentParser()
    for name in ('face', 'audio', 'output'):
        cli.add_argument('--'+name, type=Path, required=True)
    args = cli.parse_args()
    try:
        run(args.face, args.audio, args.output)
    except subprocess.TimeoutExpired:
        sys.exit('推理或媒体校验超时')
    except RuntimeError as exc:
        sys.exit(str(exc))
    except (ValueError, OSError, ImportError, KeyError, wave.Error, EOFError):
        sys.exit('请检查媒体文件、模型目录、FFmpeg 及容器配置')
