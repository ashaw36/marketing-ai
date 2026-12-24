# Build from the repository root with docker build -f gpu/Dockerfile .
FROM python:3.10-slim-bookworm AS source
ARG MUSETALK_REVISION=69963839c0cdb66f63a6530c98a329dc3015138b
RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates
WORKDIR /opt/MuseTalk
# Fetch source and notices only. Do not package upstream example media or training data.
RUN git init -q && git remote add origin https://github.com/TMElyralab/MuseTalk.git \
    && git config core.sparseCheckout true \
    && printf '/musetalk/\n/scripts/\n/LICENSE*\n/NOTICE\n' > .git/info/sparse-checkout \
    && git fetch --depth=1 --filter=blob:none origin "$MUSETALK_REVISION" \
    && git checkout -q --detach FETCH_HEAD \
    && git rev-parse HEAD > REVISION && test "$(cat REVISION)" = "$MUSETALK_REVISION" \
    && test -f scripts/inference.py && test -f NOTICE \
    && rm -rf .git

FROM python:3.10-slim-bookworm
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 \
    MUSETALK_ROOT=/opt/MuseTalk TORCH_HOME=/opt/MuseTalk/models/torch \
    HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 HF_HUB_DISABLE_TELEMETRY=1 \
    NVIDIA_VISIBLE_DEVICES=all NVIDIA_DRIVER_CAPABILITIES=compute,utility \
    LD_LIBRARY_PATH=/usr/local/lib/python3.10/site-packages/torch/lib:/usr/local/nvidia/lib:/usr/local/nvidia/lib64
RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg ca-certificates libgl1 libglib2.0-0 libgomp1 libsndfile1 \
    && rm -rf /var/lib/apt/lists/*
RUN python -m pip install pip==24.3.1 setuptools==75.8.0 wheel==0.45.1 \
    && python -m pip install numpy==1.23.5 scipy==1.10.1 Cython==0.29.37 \
    && python -m pip install --no-build-isolation chumpy==0.70 \
    && python -m pip install torch==2.0.1+cu118 torchvision==0.15.2+cu118 torchaudio==2.0.2+cu118 \
       --extra-index-url https://download.pytorch.org/whl/cu118
WORKDIR /opt/jianwei
COPY gpu/requirements-inference.txt ./
RUN python -m pip install --no-build-isolation -r requirements-inference.txt \
    && python -m pip check \
    && python -c "import torch, torchvision, mmcv.ops, mmdet, mmpose.apis, transformers, diffusers, librosa, cv2, fastapi, uvicorn, httpx"
COPY --from=source /opt/MuseTalk /opt/MuseTalk
COPY gpu/ /opt/jianwei/
RUN useradd --uid 10001 --create-home jianwei \
    && install -d -m 0750 -o jianwei -g jianwei /opt/MuseTalk/models /var/lib/jianwei \
    && python -c "import install_models as m; assert (m.ROOT/'REVISION').read_text().strip()==m.REVISION"
USER jianwei
EXPOSE 8080
CMD ["python","-m","uvicorn","server:app","--host","0.0.0.0","--port","8080","--workers","1"]
