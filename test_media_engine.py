"""Local tests. Run with python -m unittest -v test_media_engine from marketingai."""

import io
import os
import subprocess
import tempfile
import unittest
import wave
from pathlib import Path

from PIL import Image

if __package__:
    from . import media_engine as media
else:
    import media_engine as media


class MediaEngineTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix="营销 测试' ")
        self.addCleanup(self.directory.cleanup)
        self.folder = Path(self.directory.name)
        self.out = self.folder / "样片.mp4"

    def ffmpeg(self, *args):
        return subprocess.run(
            [media._ffmpeg(), "-hide_banner", "-nostdin", "-xerror", *map(str, args)],
            timeout=90, capture_output=True, check=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )

    def test_captions(self):
        font = media._font(39)
        text = "我们的服务，快速交付！\n质保十二个月。\n五金设备按需定制，客户可提前预约参观工厂。" * 3
        pages = media._captions(text, font, 250)
        self.assertEqual("".join("".join(page) for _, _, page in pages), text.replace("\n", ""))
        cursor = 0
        for start, end, page in pages:
            self.assertEqual(cursor, start)
            self.assertGreater(end, start)
            self.assertLessEqual(len(page), 2)
            self.assertTrue(all(font.getlength(line) <= 576 for line in page))
            cursor = end
        self.assertEqual(cursor, 250)

    def test_input_validation(self):
        for rows, seconds in (([], 1), (["file"] * 25, 30), (["file"], 0), (["file"], 181),
                              (["https://example.org/file.mp4"], 2), (["file"], True)):
            with self.subTest(rows=rows, seconds=seconds), self.assertRaises(ValueError):
                media.render_video(rows, str(self.out), "", "", seconds=seconds)
        self.assertFalse(self.out.exists())

    def test_atomic_failure(self):
        bad = self.folder / "产品.mov"
        bad.write_bytes(b"this is not a video stream")
        self.out.write_bytes(b"previous")
        with self.assertRaisesRegex(ValueError, "第 1 个素材"):
            media.render_video([str(bad)], str(self.out), "样片", "", seconds=1)
        self.assertEqual(self.out.read_bytes(), b"previous")
        self.assertFalse(list(self.folder.glob("render-*")))
        with self.assertRaisesRegex(ValueError, "覆盖"):
            media.render_video([str(bad)], str(bad), "", "")

    def test_video_mixing_and_caption_render(self):
        still = self.folder / "镜头一"
        clip = self.folder / "镜头二.mp4"
        tone = self.folder / "对话.wav"
        Image.new("RGB", (640, 300), "#CC1010").save(still, format="PNG")
        # The second scene must loop. The short audio bed loops while voice is padded.
        self.ffmpeg("-f", "lavfi", "-i", "color=blue:s=320x180:r=25:d=0.32",
                    "-f", "lavfi", "-i", "sine=frequency=550:duration=0.55",
                    "-map", "0:v", "-c:v", "libx264", clip, "-map", "1:a", tone)
        media.render_video(
            [str(still), str(clip)], str(self.out), "工厂直销 100% '定制'",
            "门店专享优惠，扫码咨询。\n到店有礼。\n支持定制，欢迎预约。",
            music=str(tone), voice=str(tone), seconds=2, style="orange",
        )
        result = self.ffmpeg("-i", self.out, "-map", "0", "-f", "null", "-")
        summary = result.stderr.decode(errors="replace")
        for expected in ("Video: h264", "720x1280", "Audio: aac", "Duration: 00:00:02.00"):
            self.assertIn(expected, summary)
        for instant, dominant in ((0.3, 0), (1.8, 2)):
            result = self.ffmpeg("-ss", instant, "-i", self.out, "-frames:v", 1, "-f", "image2pipe", "-vcodec", "png", "-")
            with Image.open(io.BytesIO(result.stdout)) as frame:
                self.assertGreater(frame.getpixel((380, 520))[dominant], 165)
                # Both the title and subtitle bands contain white glyphs above a dark plate.
                for rect in ((40, 100, 695, 335), (25, 870, 695, 1100)):
                    self.assertGreater(frame.crop(rect).convert("L").getextrema()[1], 220)
        self.assertFalse(list(self.folder.glob("render-*")))

    def test_local_speech(self):
        target = self.folder / "旁白.wav"
        if os.name != "nt":
            with self.assertRaisesRegex(RuntimeError, "Windows"):
                media.synthesize_voice("测试", str(target))
            return
        with self.assertRaises(ValueError):
            media.synthesize_voice("测试", str(target), rate=11)
        try:
            media.synthesize_voice("欢迎咨询。'中文' 100%！", str(target), rate=2)
        except RuntimeError as exc:
            if "未找到 Windows 中文语音" in str(exc):
                self.skipTest(str(exc))
            raise
        with wave.open(str(target), "rb") as stream:
            self.assertGreater(stream.getnframes(), stream.getframerate() // 2)
            self.assertTrue(any(stream.readframes(stream.getnframes())))
        self.assertFalse(list(self.folder.glob("speech-*")))


if __name__ == "__main__":
    unittest.main()
