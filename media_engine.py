"""Local portrait MP4 production and optional Windows offline speech synthesis.

All ffmpeg filters are constructed from internal constants and validated numbers.
Text is painted by Pillow. Input media never becomes part of a shell command,
filter expression, or concat manifest. Outputs are published using atomic rename.
"""

from __future__ import annotations

import base64
import os
import re
import shutil
import subprocess
import tempfile
import time
import wave
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps, UnidentifiedImageError

WIDTH, HEIGHT, FPS = 720, 1280, 25
COLORS = {"blue": "#5194FF", "green": "#38D5A1", "orange": "#FF9250", "dark": "#E3F87D"}
_MAX_PIXELS = 40_000_000
_MEDIA_FORMATS = "mov,mp4,m4a,3gp,3g2,mj2,matroska,webm,avi,flv,mpeg,mpegts,asf,gif"
_AUDIO_FORMATS = _MEDIA_FORMATS + ",mp3,wav,ogg,aac,flac,aiff,amr"
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _ffmpeg() -> str:
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except (ImportError, RuntimeError):
        executable = shutil.which("ffmpeg")
        if not executable:
            raise RuntimeError("未安装视频引擎，请安装 imageio-ffmpeg 或配置系统 FFmpeg。") from None
        return executable


def _local_path(value: str, *, input_file: bool = True) -> Path:
    raw = os.fspath(value)
    if not raw or raw.startswith(("//", "\\\\")) or "://" in raw:
        raise ValueError("请使用本地媒体文件。")
    path = Path(raw).resolve()
    if input_file and (not path.is_file() or not path.stat().st_size):
        raise ValueError("找不到素材或素材文件为空。")
    if not input_file:
        if path.is_dir():
            raise ValueError("输出路径必须是文件名。")
        path.parent.mkdir(parents=True, exist_ok=True)
    return path


FACES = {"default": "msyhbd.ttc", "song": "simsun.ttc", "hei": "simhei.ttf", "kai": "simkai.ttf"}


def _font(size: int, face: str = "default") -> ImageFont.FreeTypeFont:
    if face not in FACES:
        raise ValueError("请选择可用的字幕字体。")
    names = [
        str(Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts" / FACES[face]) if face != "default" else None,
        os.getenv("MARKETINGAI_FONT"),
        str(Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts" / "msyhbd.ttc"),
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/System/Library/Fonts/PingFang.ttc",
        "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    ]
    for name in names:
        if name and Path(name).is_file():
            try:
                # Noto CJK collections use index 2 for simplified Chinese.
                return ImageFont.truetype(name, size, index=2 if "SansCJK-" in name and name.endswith(".ttc") else 0)
            except OSError:
                continue
    raise RuntimeError("找不到中文字体，请安装微软雅黑或 Noto Sans CJK，或设置 MARKETINGAI_FONT。")


def _lines(text: str, font: ImageFont.FreeTypeFont, width: int) -> list[str]:
    """Wrap by actual pixel width, keeping punctuation with the previous word."""
    result = []
    for paragraph in text.splitlines():
        line = ""
        for ch in " ".join(paragraph.split()):
            if line and font.getlength(line + ch) > width:
                split = line.rfind(" ") + 1
                if split < len(line) * 0.5:
                    split = len(line)
                if ch in "，；。！、？：,.;:!?）】”’" and split == len(line) and split > 1:
                    split -= 1
                result.append(line[:split].strip())
                line = line[split:].lstrip()
            line += ch
        if line.strip():
            result.append(line.strip())
    return result


def _captions(script: str, font: ImageFont.FreeTypeFont, frames: int) -> list[tuple[int, int, list[str]]]:
    pages: list[list[str]] = []
    # A page changes at a sentence boundary when possible.
    pending = []
    for sentence in re.split(r"(?<=[。！？!?；;])|[\r\n]+", script.strip()):
        lines = _lines(sentence, font, 576)
        if not lines:
            continue
        if pending and len(pending) + len(lines) > 2:
            pages.append(pending)
            pending = []
        pending.extend(lines)
        while len(pending) >= 2:
            pages.append(pending[:2])
            pending = pending[2:]
    if pending or not pages:
        pages.append(pending)
    if len(pages) > min(240, frames):
        raise ValueError("字幕过长，请精简口播或延长视频。")
    weights = [max(6, sum(len(s) for s in page)) for page in pages]
    total = sum(weights)
    elapsed = 0
    start = 0
    schedule = []
    for i, (weight, page) in enumerate(zip(weights, pages)):
        elapsed += weight
        # Each subtitle is guaranteed at least one frame.
        end = i + 1 + round(elapsed * (frames - len(pages)) / total)
        schedule.append((start, end, page))
        start = end
    return schedule


def _artwork(folder: Path, title: str, script: str, style: str, frames: int, face: str = "default",
             timeline=None, subtitle: str = "box") -> list[tuple[int, int, str]]:
    base = Image.new("RGBA", (WIDTH, HEIGHT), (8, 13, 23, 0))
    alpha = Image.new("L", (1, HEIGHT))
    alpha.putdata([
        round(max(0, (183 * (1 - y / 475) if title else 0), 140 * (y - 820) / 460))
        for y in range(HEIGHT)
    ])
    base.putalpha(alpha.resize((WIDTH, HEIGHT)))
    draw = ImageDraw.Draw(base)
    if title:
        for size in (57, 51, 45, 39, 34):
            heading = _font(size, face)
            lines = _lines(title, heading, 604)
            if len(lines) <= 3:
                break
        if len(lines) == 2 and heading.getlength(lines[-1]) < 0.6 * heading.getlength(lines[0]):
            # Avoid a short orphan on the second line, especially with Chinese headings.
            for width in range(560, 300, -32):
                balanced = _lines(title, heading, width)
                if len(balanced) != 2:
                    break
                lines = balanced
        if len(lines) > 3:
            lines = lines[:3]
            while heading.getlength(lines[-1] + "…") > 604:
                lines[-1] = lines[-1][:-1]
            lines[-1] += "…"
        draw.rounded_rectangle((54, 87, 123, 95), 4, fill=COLORS[style])
        for i, line in enumerate(lines):
            draw.text((52, 120 + i * (size + 16)), line, font=heading, fill="white", anchor="lt",
                      stroke_width=1, stroke_fill=(7, 15, 25, 105))
    draw.text((54, 1200), "AI 辅助制作", fill=(255, 255, 255, 190), font=_font(19), anchor="lt",
              stroke_width=1, stroke_fill=(9, 15, 22, 100))
    if subtitle not in ("box","outline","accent","none"):
        raise ValueError("请选择支持的字幕样式。")
    caption = _font(39, face)
    result = []
    pages = []
    cursor = 0
    for span, text in (timeline or [(frames, script)]):
        for start, end, lines in _captions(text, caption, span):
            pages.append((cursor+start, cursor+end, lines))
        cursor += span
    if cursor != frames or len(pages) > 240:
        raise ValueError("时间轴长度不一致，或超过 240 页字幕。")
    for i, (start, end, page_lines) in enumerate(pages):
        image = base.copy()
        if page_lines and subtitle != "none":
            pen = ImageDraw.Draw(image)
            x = (WIDTH - max(caption.getlength(line) for line in page_lines)) / 2 - 23
            y = 1070 - 55 * len(page_lines)
            if subtitle == "box":
                pen.rounded_rectangle((x, y - 19, WIDTH - x, 1074), radius=16, fill=(5, 11, 23, 204))
            elif subtitle == "accent":
                pen.rounded_rectangle((x, y - 19, WIDTH - x, 1074), radius=16, fill=COLORS[style])
            for j, line in enumerate(page_lines):
                pen.text((WIDTH / 2, y + j * 55), line, font=caption, fill="white", anchor="mt",
                         stroke_width=3 if subtitle == "outline" else 0,
                         stroke_fill=(5, 11, 23, 245) if subtitle == "outline" else None)
        name = f"caption{i}.png"
        image.save(folder / name, compress_level=2)
        result.append((start, end, name))
    return result


def _manifest(folder: Path, captions: list[tuple[int, int, str]], start: int, end: int) -> None:
    rows = ["ffconcat version 1.0"]
    last = ""
    for a, b, filename in captions:
        span = min(b, end) - max(a, start)
        if span > 0:
            last = filename
            rows.extend((f"file {filename}", f"duration {span / FPS:.6f}"))
    # The final repeated frame establishes the end timestamp in the concat demuxer.
    rows.append(f"file {last}")
    (folder / "captions.txt").write_text("\n".join(rows) + "\n", encoding="ascii")


def _input(path: Path, *, music: bool = False, voice: bool = False) -> list[str]:
    args = ["-protocol_whitelist", "file", "-format_whitelist",
            _AUDIO_FORMATS if music or voice else _MEDIA_FORMATS, "-threads", "2"]
    if not voice:
        args += ["-stream_loop", "-1"]
    if not (music or voice):
        args += ["-max_pixels", str(_MAX_PIXELS)]
    return [*args, "-i", str(path)]


def _scene(path: Path, folder: Path, frames: int, offset: int = 0) -> tuple[list[str], str]:
    try:
        still = Image.open(path, formats=["PNG", "JPEG", "WEBP", "GIF", "BMP", "TIFF"])
    except UnidentifiedImageError:
        still = None
    except (OSError, Image.DecompressionBombError):
        raise ValueError("图片已损坏或分辨率过高。") from None
    if still is not None:
        with still:
            if still.width * still.height > _MAX_PIXELS:
                raise ValueError("图片分辨率过高，请缩小到 4000 万像素以内。")
            if not getattr(still, "is_animated", False):
                oriented = ImageOps.exif_transpose(still)
                cropped = ImageOps.fit(oriented.convert("RGBA"), (WIDTH * 2, HEIGHT * 2), Image.Resampling.LANCZOS)
                backdrop = Image.new("RGB", cropped.size, "#101928")
                backdrop.paste(cropped, mask=cropped.getchannel("A"))
                backdrop.save(folder / "still.png", compress_level=1)
                return ["-i", "still.png"], (
                    f"zoompan=z='1+0.045*on/{frames}':x='iw/2-iw/zoom/2':"
                    f"y='ih/2-ih/zoom/2':d={frames}:s={WIDTH}x{HEIGHT}:fps={FPS},setsar=1"
                )
    # Crop before scaling to bound memory for extreme panoramic inputs.
    inputs = _input(path)
    if offset:
        inputs[-2:-2] = ['-ss', str(offset)]
    return inputs, (
        f"setpts=PTS-STARTPTS,fps={FPS},"
        "crop='min(iw,ih*9/16/if(gt(sar,0),sar,1))':'min(ih,iw*16/9*if(gt(sar,0),sar,1))',"
        f"scale={WIDTH}:{HEIGHT},setsar=1"
    )


def _audio(music: Path | None, voice: Path | None, seconds: int) -> tuple[list[str], list[str]]:
    inputs, filters, labels = [], [], []
    for path, bed in ((music, True), (voice, False)):
        if path is None:
            continue
        idx = 1 + len(labels)
        label = f"[a{idx}]"
        inputs += _input(path, music=bed, voice=not bed)
        gain = 0.22 if bed and voice else 1.0
        fade = min(0.75 if bed else 0.12, seconds / 2)
        filters.append(
            f"[{idx}:a:0]asetpts=PTS-STARTPTS,atrim=duration={seconds},"
            "aformat=channel_layouts=stereo,loudnorm=I=-17:TP=-2:LRA=8,aresample=44100,"
            f"volume={gain},apad=whole_dur={seconds},afade=t=out:st={seconds - fade}:d={fade}{label}"
        )
        labels.append(label)
    if not labels:
        return [], ["-an"]
    filters.append("".join(labels) + f"amix=inputs={len(labels)}:normalize=0,alimiter=limit=0.96:level=0[out]")
    return inputs, ["-filter_complex", ";".join(filters), "-map", "[out]", "-c:a", "aac", "-b:a", "160k"]


def render_video(sources: list[str], output: str, title: str, script: str,
                 music: str | None = None, voice: str | None = None,
                 seconds: int = 15, style: str = "blue", *, scenes=None, face: str = "default",
                 subtitle: str = "box") -> None:
    """Build a portrait MP4. Optional scene captions share the exact video cuts."""
    if not isinstance(sources, (list, tuple)) or not 1 <= len(sources) <= 24:
        raise ValueError("请选择 1 至 24 个图片或视频素材。")
    if type(seconds) is not int or not 1 <= seconds <= 180:
        raise ValueError("视频时长须为 1 至 180 秒的整数。")
    timeline = None
    if scenes is not None:
        if (not isinstance(scenes, list) or len(scenes) != len(sources) or any(
                not isinstance(s, dict) or type(s.get('seconds')) is not int or not 1 <= s['seconds'] <= 180
                or type(s.get('offset', 0)) is not int or not 0 <= s.get('offset', 0) <= 86400
                or not isinstance(s.get('caption', ''), str) or len(s.get('caption', '')) > 500
                for s in scenes) or sum(s['seconds'] for s in scenes) != seconds):
            raise ValueError("请检查各幕的时长、起点和字幕。")
        timeline = [(s['seconds'] * FPS, s.get('caption', '')) for s in scenes]
    if style not in COLORS:
        raise ValueError("请选择支持的字幕主题。")
    if not isinstance(script, str) or not isinstance(title, str) or len(script) > 6000 or len(title) > 500:
        raise ValueError("请输入有效的标题和口播，标题不超过 500 字，口播不超过 6000 字。")
    media = [_local_path(p) for p in sources]
    bed = _local_path(music) if music else None
    narration = _local_path(voice) if voice else None
    dest = _local_path(output, input_file=False)
    if dest in [*media, bed, narration]:
        raise ValueError("成片不能覆盖原始素材。")
    executable = _ffmpeg()
    deadline = time.monotonic() + 600
    with tempfile.TemporaryDirectory(prefix="render-", dir=dest.parent) as tmp:
        folder = Path(tmp)

        def run(args: list[str], failure: str) -> None:
            try:
                result = subprocess.run(
                    [executable, "-hide_banner", "-v", "error", "-nostdin", "-y", "-xerror",
                     "-abort_on", "empty_output+empty_output_stream", "-filter_complex_threads", "2", *args],
                    cwd=folder, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                    timeout=max(1, deadline - time.monotonic()), creationflags=_NO_WINDOW,
                )
            except subprocess.TimeoutExpired:
                raise TimeoutError("视频处理超时，请降低素材分辨率或缩短视频。") from None
            if result.returncode:
                raise ValueError(failure)

        frames = FPS * seconds
        captions = _artwork(folder, title.strip(), script.strip(), style, frames, face, timeline, subtitle)
        clips = []
        end = 0
        # Sequential encoding limits peak memory even when several source videos are 4K.
        for idx, path in enumerate(media):
            start = end
            end = start + timeline[idx][0] if timeline else (idx+1)*frames // len(media)
            _manifest(folder, captions, start, end)
            inputs, normalize = _scene(path, folder, end - start, scenes[idx].get('offset',0) if scenes else 0)
            name = f"scene{idx}.mp4"
            run([
                *inputs, "-f", "concat", "-safe", "1", "-i", "captions.txt",
                "-filter_complex", f"[0:v:0]{normalize}[bg];[1:v:0]format=rgba,fps={FPS}[fg];"
                "[bg][fg]overlay=0:0:repeatlast=1,format=yuv420p[v]",
                "-map", "[v]", "-frames:v", str(end - start), "-an", "-map_metadata", "-1",
                "-c:v", "libx264", "-threads", "3", "-preset", "veryfast", "-crf", "19",
                "-r", str(FPS), name,
            ], f"第 {idx + 1} 个素材无法合成，请检查文件格式或更换为正常的 JPG、PNG 或 MP4。")
            clips.append(f"file {name}")
        (folder / "scenes.txt").write_text("\n".join(clips) + "\n", encoding="ascii")
        audio_inputs, audio_options = _audio(bed, narration, seconds)
        run([
            "-f", "concat", "-safe", "1", "-i", "scenes.txt",
            *audio_inputs, "-map", "0:v:0", *audio_options,
            "-c:v", "copy", "-t", str(seconds), "-map_metadata", "-1",
            "-movflags", "+faststart", "output.mp4",
        ], "合成失败，请检查音频是否为有效的 WAV、MP3 或 M4A 文件，以及磁盘剩余空间。")
        os.replace(folder / "output.mp4", dest)


_SPEECH_COMMAND = r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Speech
$speech = [System.Speech.Synthesis.SpeechSynthesizer]::new()
try {
    $voice = $speech.GetInstalledVoices() | Where-Object {
        $_.Enabled -and $_.VoiceInfo.Culture.Name -match '^zh-(CN|SG|TW|HK)$'
    } | Sort-Object { $_.VoiceInfo.Culture.Name -ne 'zh-CN' } | Select-Object -First 1
    if (-not $voice) { exit 42 }
    $speech.SelectVoice($voice.VoiceInfo.Name)
    $speech.Rate = [int][Console]::In.ReadLine()
    $text = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String([Console]::In.ReadToEnd()))
    $speech.SetOutputToWaveFile([IO.Path]::Combine([Environment]::CurrentDirectory, 'voice.wav'))
    $speech.Speak($text)
} finally { $speech.Dispose() }
"""


def synthesize_voice(text: str, output: str, rate: int = 0) -> None:
    """Produce a WAV using a local Chinese SAPI voice. No cloud service is used."""
    if os.name != "nt":
        raise RuntimeError("本机语音合成仅支持安装中文语音包的 Windows，请改用上传旁白。")
    if type(rate) is not int or not -10 <= rate <= 10:
        raise ValueError("语速应为 -10 至 10 的整数。")
    if not isinstance(text, str) or not text.strip() or len(text) > 6000:
        raise ValueError("请输入 1 至 6000 字的口播文案。")
    dest = _local_path(output, input_file=False)
    exe = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    if not exe.is_file():
        raise RuntimeError("本机缺少 Windows PowerShell，无法使用离线语音合成。")
    with tempfile.TemporaryDirectory(prefix="speech-", dir=dest.parent) as tmp:
        try:
            # Neither the destination path nor the text is ever interpolated in the command.
            proc = subprocess.run(
                [str(exe), "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", _SPEECH_COMMAND],
                input=str(rate).encode("ascii") + b"\n" + base64.b64encode(text.strip().encode("utf-8")),
                cwd=tmp, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                timeout=120, creationflags=_NO_WINDOW,
            )
        except subprocess.TimeoutExpired:
            raise TimeoutError("离线语音合成超时，请缩短口播文案。") from None
        temp = Path(tmp) / "voice.wav"
        if proc.returncode == 42:
            raise RuntimeError("未找到 Windows 中文语音，请安装中文语音包或上传旁白。")
        if proc.returncode or not temp.is_file():
            raise RuntimeError("离线语音合成失败，请检查 Windows 中文语音组件。")
        with wave.open(str(temp), "rb") as audio:
            if not audio.getnframes():
                raise RuntimeError("未能生成有效语音，请检查口播内容。")
        os.replace(temp, dest)
