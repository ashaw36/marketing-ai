# 可选自建 GPU 口型推理

工作台也能连接商业接口。只有计划在自己的 NVIDIA 服务器上运行 MuseTalk 1.5 时才需要这部分。该容器接收本人视频或照片和一段已有授权的音频，输出带原口播的 MP4。容器不生成语音，不训练人脸模型，也不提供声音克隆。服务接口和素材保留规则见[自建口型服务](自建口型服务.md)。

## 采用范围与授权

优先选用本人正面、单人、画面稳定、无口部遮挡的视频。镜头短于口播时，上游在模型内部按原顺序和反向顺序交替使用画面，再逐帧驱动口型。过多转头、遮挡、离开镜头或倒放明显的动作可能导致伪影或合成中断。使用本人照片时背景和肢体保持静止。脸部处理区为 256 × 256，不能保证所有细节和口型都准确。回库后仍需人工完整播放，核验音画、话术与所需的合成内容标识。

只处理本人有权用于该用途的形象和驱动音频。上线前请核对上游 [MuseTalk 商业使用说明](https://github.com/TMElyralab/MuseTalk/tree/69963839c0cdb66f63a6530c98a329dc3015138b#commercial-use-faq)、[NOTICE](https://github.com/TMElyralab/MuseTalk/blob/69963839c0cdb66f63a6530c98a329dc3015138b/NOTICE) 和涉及的各项权利。开发团队允许在 MIT 许可下使用其代码与官方权重，并同时要求商业用途向 [HDTF 维护方](https://github.com/MRzzm/HDTF) 确认训练集相关条件。S3FD、DWPose、人脸分割、Whisper、VAE 等组件还需分别核对各自许可。自建部署不等于已经获得上述许可。

## 在目标 Linux 服务器构建

- 适用于 Linux x86_64、带 NVIDIA 驱动的服务器、Docker 和 NVIDIA Container Toolkit。需支持 CUDA 11.8 的驱动及 GPU。镜像使用 Python 3.10、CUDA 11.8 版 PyTorch 2.0.1、TorchVision 0.15.2、MMCV 2.0.1、MMDetection 3.1.0、MMPose 1.1.0。新架构显卡需另行验证这组二进制版本是否支持。完整依赖见[推理依赖](../gpu/requirements-inference.txt)。
- 按上游[固定提交](https://github.com/TMElyralab/MuseTalk/commit/69963839c0cdb66f63a6530c98a329dc3015138b)取出代码、许可和来源说明。镜像不包含上游演示媒体、训练集或模型权重。加载 GPU 的验收应分别核对驱动、扩展模块和模型文件。
- 权重约 4.48 GB，另需容器镜像和解帧空间。上游会同时保留源帧、处理后帧和临时 PNG。按最长 119 秒、25 帧每秒、720p 的片段估算，建议先预留 32 GB 主机内存和每个工作目录 25 GB 临时磁盘空间，再依实际素材压测调整。该估算不代表已在目标服务器做过压测。

以下命令在源码仓库根目录的 Linux shell 运行，构建上下文仅传入 `gpu/`。不要将访问密钥、作业目录或客户素材放入 `gpu/`。镜像内的运行用户为 UID 10001，命名卷在首次创建时使用镜像预置的目录权限。如果改用宿主机目录挂载，请提前赋予该用户相应的读写权限。

```sh
tar -cf - gpu/ | docker build -f gpu/Dockerfile -t jianwei-musetalk:1.5 -
docker volume create jianwei-models
docker volume create jianwei-jobs
docker run --rm -v jianwei-models:/opt/MuseTalk/models \
  jianwei-musetalk:1.5 python install_models.py
docker run --rm --network none -v jianwei-models:/opt/MuseTalk/models:ro \
  jianwei-musetalk:1.5 python install_models.py --check
docker run --rm --gpus all --network none -v jianwei-models:/opt/MuseTalk/models:ro \
  jianwei-musetalk:1.5 python install_models.py --gpu-test
```

首次安装需要联网，运行推理时将模型卷挂为只读。下载中断可以重新执行安装命令，已校验的文件可复用，未完成文件从头下载。若使用受信任的 Hugging Face HTTPS 镜像，可在首次安装的 `docker run` 中增加 `-e HF_ENDPOINT=https://镜像域名`。PyTorch 和 S3FD 仍从上游地址下载。不能联网的目标机器也可以从另一台受信任主机复制校验完成的整个模型目录，再运行 `--check`。用 `--gpu-test` 在禁网条件下加载全套模型并确认 GPU，测试不会提交人像或渲染视频。

验收通过后，按[自建口型服务](自建口型服务.md)配置令牌、作业目录、私网与 HTTPS。每个实例只运行一个队列线程，服务端使用单个 Uvicorn worker。

## 模型与校验

[安装脚本](../gpu/install_models.py)锁定模型仓库版本、文件大小和摘要。JSON 配置按 Git blob 标识校验，模型二进制逐个核验 SHA-256，全部通过后才写 `manifest.json`。运行时快速核对版本、清单和文件长度。任何更换、同步或恢复后都应重新执行 `--check`。权重仅限受信任来源，禁止将用户上传目录作为模型目录。

| 模型 | 来源与固定版本 | 文件 |
| --- | --- | --- |
| MuseTalk 1.5 | [TMElyralab/MuseTalk](https://huggingface.co/TMElyralab/MuseTalk/tree/b32b9e5e6dcb70f4c9206ca35d094a6e9eec5975/musetalkV15) | `musetalkV15/unet.pth`、`musetalk.json` |
| VAE | [stabilityai/sd-vae-ft-mse](https://huggingface.co/stabilityai/sd-vae-ft-mse/tree/31f26fdeee1355a5c34592e401dd41e45d25a493) | `sd-vae/config.json`、`diffusion_pytorch_model.bin` |
| Whisper | [openai/whisper-tiny](https://huggingface.co/openai/whisper-tiny/tree/169d4a4341b33bc18d8881c4b69c2e104e1cc0af) | `whisper/config.json`、`preprocessor_config.json`、`pytorch_model.bin` |
| DWPose | [yzd-v/DWPose](https://huggingface.co/yzd-v/DWPose/tree/1a7144101628d69ee7a3768d1ee3a094070dc388) | `dwpose/dw-ll_ucoco_384.pth` |
| 人脸分割 | [camenduru 固定镜像](https://huggingface.co/camenduru/MuseTalk/tree/5cfe77e50e1dc10ac599e5340d610d69a5086af2/face-parse-bisent)、[PyTorch ResNet18](https://download.pytorch.org/models/resnet18-5c106cde.pth) | `face-parse-bisent/79999_iter.pth` 与 `resnet18-5c106cde.pth` |
| S3FD | [上游使用的检测器](https://www.adrianbulat.com/downloads/python-fan/s3fd-619a316812.pth) | `torch/hub/checkpoints/s3fd-619a316812.pth` |

人脸分割使用固定版第三方镜像，并保留校验值。上游提供的 Google Drive 文件在本次环境中不可达，未对两个来源做逐字节比对。S3FD 预先下载到 Torch 缓存，避免首次任务运行时联网。普通推理入口不加载训练用的 SyncNet 和第一版 MuseTalk。

## 单独验证推理命令

仅在已取得授权、明确需要人工测试时使用本人素材。容器内命令的三个参数均为绝对路径，输出路径必须尚不存在。HTTP 入口接收 JPEG 或 MP4，音频为 0.25 至 119 秒、8 至 48 kHz、单声道 16 位 PCM WAV。准备独立测试目录，保证 UID 10001 有权读取输入和写入输出。

```sh
docker run --rm --gpus all --network none \
  -v jianwei-models:/opt/MuseTalk/models:ro \
  -v "$PWD/check-job:/var/lib/jianwei/check" \
  jianwei-musetalk:1.5 python /opt/jianwei/musetalk_runner.py \
  --face /var/lib/jianwei/check/face.mp4 \
  --audio /var/lib/jianwei/check/audio.wav \
  --output /var/lib/jianwei/check/output.mp4
```

[推理程序](../gpu/musetalk_runner.py)先使用 FFmpeg 统一为 25 帧每秒、保持方向的最大 720p 画面。单张照片通过单帧视频交给同一个入口处理。音频副本转为 16 kHz，仅供 Whisper 提取特征。运行 `python -m scripts.inference` 时显式指定 `--version v15`、`--use_float16` 和本地权重。默认批量大小为 4，显存不足可设 `MUSETALK_BATCH=1`。长任务默认超时 1800 秒，可用 `MUSETALK_TIMEOUT` 调整。

推理输出按原始驱动音频重新编码 AAC，画面保留 H.264，预计接近 100 MB 时再限制视频码率。逐项检查音轨、帧数、音画时长和完整解码，检查通过后才移动到目标位置。上游可能在单任务处理失败时退出码仍为零，程序会额外检查完成标志和产物。正常退出和异常退出都会清理临时目录，强制中断由网关作业清理流程处理。

## 已完成与待实测

在仓库根目录运行 `python -m unittest -v gpu.test_musetalk_runner`。该组测试使用纯色画面和静音，实际运行 FFmpeg 和 FFprobe，替换模型执行步骤，核对短片、照片、驱动音轨、长度限制、不完整结果拒收和失败清理。此处未在 NVIDIA 主机完成镜像构建、全套模型下载、GPU 显存压测或真实人像口型验收。部署后需依次执行模型完整性检查、GPU 加载、本人短片和长片验证，并人工确认嘴型、身份细节与授权范围。

