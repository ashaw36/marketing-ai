"""Install the exact inference assets used by the pinned MuseTalk 1.5 CLI.

All model downloads are public. Validate bytes before making them visible to torch.
No image, video, or voice input is read by this installer or the GPU load test.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile

REVISION = '69963839c0cdb66f63a6530c98a329dc3015138b'
ROOT = Path(os.environ.get('MUSETALK_ROOT', '/opt/MuseTalk')).resolve()
MODELS = ROOT / 'models'
MANIFEST = MODELS / 'manifest.json'
MT = 'TMElyralab/MuseTalk/resolve/b32b9e5e6dcb70f4c9206ca35d094a6e9eec5975/musetalkV15/'
VAE = 'stabilityai/sd-vae-ft-mse/resolve/31f26fdeee1355a5c34592e401dd41e45d25a493/'
WHISPER = 'openai/whisper-tiny/resolve/169d4a4341b33bc18d8881c4b69c2e104e1cc0af/'
POSE = 'yzd-v/DWPose/resolve/1a7144101628d69ee7a3768d1ee3a094070dc388/'
FACE = 'camenduru/MuseTalk/resolve/5cfe77e50e1dc10ac599e5340d610d69a5086af2/face-parse-bisent/'

# Non-LFS JSON files have git blob identifiers. Large checkpoints use SHA-256.
ASSETS = {
    'musetalkV15/musetalk.json': (MT+'musetalk.json', 748, 'b822db87e503a283fbbee73617f89dcd294cb91c'),
    'musetalkV15/unet.pth': (MT+'unet.pth', 3400074924, '7ebf6c98c181e20838e4c0054e96e944ac60d5d692cc01db42839fe11b787007'),
    'sd-vae/config.json': (VAE+'config.json', 547, '0db26717579be63eb0ddbf15b43faa43700dfe5a'),
    'sd-vae/diffusion_pytorch_model.bin': (VAE+'diffusion_pytorch_model.bin', 334707217, '1b4889b6b1d4ce7ae320a02dedaeff1780ad77d415ea0d744b476155c6377ddc'),
    'whisper/config.json': (WHISPER+'config.json', 1983, '417aa9de49a132dd3eb6a56d3be2718b15f08917'),
    'whisper/preprocessor_config.json': (WHISPER+'preprocessor_config.json', 184990, 'c2048dfa9fd94a052e62e908d2c4dfb18534b4d2'),
    'whisper/pytorch_model.bin': (WHISPER+'pytorch_model.bin', 151095027, '9607f98a2b22d9e229ae43c52ecea79dcede9e0c5cfae67e8da6eda86d8aac1d'),
    'dwpose/dw-ll_ucoco_384.pth': (POSE+'dw-ll_ucoco_384.pth', 406878486, '0d9408b13cd863c4e95a149dd31232f88f2a12aa6cf8964ed74d7d97748c7a07'),
    'face-parse-bisent/79999_iter.pth': (FACE+'79999_iter.pth', 53289463, '468e13ca13a9b43cc0881a9f99083a430e9c0a38abd935431d1c28ee94b26567'),
    'face-parse-bisent/resnet18-5c106cde.pth': ('https://download.pytorch.org/models/resnet18-5c106cde.pth', 46827520, '5c106cde386e87d4033832f2996f5493238eda96ccf559d1d62760c4de0613f8'),
    'torch/hub/checkpoints/s3fd-619a316812.pth': ('https://www.adrianbulat.com/downloads/python-fan/s3fd-619a316812.pth', 89843225, '619a31681264d3f7f7fc7a16a42cbbe8b23f31a256f75a366e5a1bcd59b33543'),
}


def matches(path: Path, size: int, digest: str) -> bool:
    if not path.is_file() or path.stat().st_size != size:
        return False
    h = hashlib.sha256() if len(digest) == 64 else hashlib.sha1(f'blob {size}\0'.encode())
    with path.open('rb') as f:
        for block in iter(lambda: f.read(4 * 1024**2), b''):
            h.update(block)
    return h.hexdigest() == digest


def download(path: Path, remote: str, size: int, digest: str):
    import requests

    if not remote.startswith('https://'):
        endpoint = os.getenv('HF_ENDPOINT', 'https://huggingface.co').rstrip('/')
        if not endpoint.startswith('https://'):
            raise RuntimeError('HF_ENDPOINT 必须是 HTTPS 地址')
        remote = endpoint + '/' + remote
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as d:
        partial = Path(d) / 'download.part'
        with requests.get(remote, timeout=(20, 120), stream=True) as r:
            r.raise_for_status()
            with partial.open('xb') as out:
                for block in r.iter_content(1024**2):
                    if out.tell() + len(block) > size:
                        raise RuntimeError(f'{path.name} 文件过大，请检查下载来源')
                    out.write(block)
        if not matches(partial, size, digest):
            raise RuntimeError(f'{path.name} 长度或校验值不匹配')
        partial.replace(path)


def expected_manifest():
    return {'commit': REVISION, 'files': {name: digest for name, (_, _, digest) in ASSETS.items()}}


def check_ready():
    if (ROOT/'REVISION').read_text().strip() != REVISION or not (ROOT/'scripts/inference.py').is_file():
        raise RuntimeError('MuseTalk 代码版本不匹配')
    if not MANIFEST.is_file() or json.loads(MANIFEST.read_text()) != expected_manifest():
        raise RuntimeError('请先执行 python install_models.py 安装并校验权重')
    for name, (_, size, _) in ASSETS.items():
        if not (MODELS/name).is_file() or (MODELS/name).stat().st_size != size:
            raise RuntimeError(f'{name} 文件缺失或长度异常')


def install(check=False):
    for name, (url, size, digest) in ASSETS.items():
        path = MODELS/name
        if not matches(path, size, digest):
            if check:
                raise RuntimeError(f'{name} 文件缺失或校验失败')
            print(f'Downloading {name} ({size} bytes)', flush=True)
            download(path, url, size, digest)
        print(f'OK {name}', flush=True)
    if not check:
        with tempfile.TemporaryDirectory(dir=MODELS) as d:
            stage = Path(d)/'manifest.json'
            stage.write_text(json.dumps(expected_manifest(), indent=2))
            stage.replace(MANIFEST)
    check_ready()


def gpu_test():
    os.chdir(ROOT)
    sys.path.insert(0, str(ROOT))
    os.environ.update(TORCH_HOME=str(MODELS/'torch'), HF_HUB_OFFLINE='1', TRANSFORMERS_OFFLINE='1')
    import torch
    if not torch.cuda.is_available():
        raise RuntimeError('CUDA 不可用，请检查驱动和容器 GPU 配置')
    # Importing the pinned inference module initializes S3FD and DWPose.
    from scripts import inference
    device = torch.device('cuda:0')
    vae, unet, pe = inference.load_all_model(
        unet_model_path='models/musetalkV15/unet.pth', unet_config='models/musetalkV15/musetalk.json',
        vae_type='sd-vae', device=device)
    vae.vae.half().to(device)
    unet.model.half().to(device)
    pe.half().to(device)
    parser = inference.FaceParsing()
    processor = inference.AudioProcessor(feature_extractor_path='models/whisper')
    whisper = inference.WhisperModel.from_pretrained('models/whisper', local_files_only=True).half().to(device)
    torch.cuda.synchronize()
    print('CUDA load OK:', torch.cuda.get_device_name(0), type(parser).__name__, type(processor).__name__,
          type(whisper).__name__, 'peak allocated bytes', torch.cuda.max_memory_allocated())


if __name__ == '__main__':
    cli = argparse.ArgumentParser()
    group = cli.add_mutually_exclusive_group()
    group.add_argument('--check', action='store_true', help='Validate every checkpoint without downloading')
    group.add_argument('--gpu-test', action='store_true', help='Check all files and load the actual CUDA models')
    args = cli.parse_args()
    install(check=args.check or args.gpu_test)
    if args.gpu_test:
        gpu_test()
