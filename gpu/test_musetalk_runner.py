"""CPU-only file handling tests. No weights, face, spoken audio or external services."""
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch
import wave

if __package__:
    from . import install_models as models, musetalk_runner as runner
else:
    import install_models as models
    import musetalk_runner as runner


class ModelChecks(unittest.TestCase):
    def test_manifest_and_checksum(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root/'scripts').mkdir()
            (root/'scripts/inference.py').touch()
            (root/'REVISION').write_text(models.REVISION)
            base = root/'models'
            base.mkdir()
            (base/'config').write_bytes(b'abc')
            with patch.multiple(models, ROOT=root, MODELS=base, MANIFEST=base/'manifest.json',
                                ASSETS={'config': ('', 3, 'ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad')}):
                models.install()
                models.install(check=True)
                self.assertEqual(json.loads((base/'manifest.json').read_text())['commit'], models.REVISION)
                (base/'config').write_bytes(b'def')
                with self.assertRaises(RuntimeError):
                    models.install(check=True)
                (base/'config').unlink()
                with self.assertRaises(RuntimeError):
                    models.check_ready()

    def test_upstream_caught_error_not_success(self):
        with tempfile.TemporaryDirectory() as d, patch.object(models, 'check_ready'), \
                patch.object(Path, 'symlink_to') as symlink, \
                patch.dict('sys.modules', {'torch': Mock()}), \
                patch.object(subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, b'Error occurred during processing:')) as invoke:
            with self.assertRaises(RuntimeError):
                runner._infer(Path(d))
            command = invoke.call_args.args[0]
            self.assertEqual(symlink.call_count, 3)
            self.assertEqual(command[1:3], ['-m', 'scripts.inference'])
            self.assertEqual(command[command.index('--version')+1], 'v15')
            self.assertNotIn(d, ' '.join(command))
            self.assertIn('source.mp4', (Path(d)/'job.yaml').read_text())


@unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'FFmpeg and ffprobe are required')
class Files(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix='测试 含空格 & ')))
        self.audio, self.face, self.output = [self.root/f for f in ('my audio.wav', 'frame.jpg', 'done.mp4')]
        self.silence(1.25)
        self.ffmpeg('-f', 'lavfi', '-i', 'color=c=black:s=320x180:r=25', '-frames:v', '1', str(self.face))

    def silence(self, seconds):
        with wave.open(str(self.audio), 'wb') as f:
            f.setnchannels(1)
            f.setsampwidth(2)
            f.setframerate(48000)
            f.writeframes(b'\0\0' * int(48000*seconds))

    @staticmethod
    def ffmpeg(*args):
        subprocess.run(['ffmpeg', '-v', 'error', '-y', *args], stdin=subprocess.DEVNULL, check=True)

    def fake_cli(self, directory):
        source = directory/'source.mp4'
        self.assertEqual(runner._streams(source)['video']['avg_frame_rate'], '25/1')
        with wave.open(str(directory/'drive.wav')) as wav:
            self.assertEqual(wav.getframerate(), 16000)
        result = directory/'predicted.mp4'
        self.ffmpeg('-stream_loop','-1','-i',str(source),'-frames:v','31','-an','-c:v','libx264',str(result))
        return result

    def test_still_full_audio_and_cleanup(self):
        with patch.object(runner,'_infer',side_effect=self.fake_cli):
            runner.run(self.face,self.audio,self.output)
        streams=runner._streams(self.output)
        self.assertEqual(streams['audio']['codec_name'],'aac')
        self.assertAlmostEqual(float(streams['audio']['duration']),1.25,delta=.04)
        self.assertEqual(streams['video']['nb_frames'],'31')
        self.assertFalse(list(self.root.glob('inference-*')))

    def test_short_video_reuses_full_audio(self):
        clip = self.root/'clip.mp4'
        self.ffmpeg('-f','lavfi','-i','color=c=black:s=160x240:r=30','-t','0.4','-c:v','libx264',str(clip))
        with patch.object(runner,'_infer',side_effect=self.fake_cli):
            runner.run(clip,self.audio,self.output)
        self.assertEqual(runner._streams(self.output)['video']['nb_frames'],'31')

    def test_refuse_truncation_and_invalid_inputs(self):
        with patch.object(runner,'_infer',side_effect=lambda d:d/'source.mp4'):
            with self.assertRaisesRegex(RuntimeError,'帧数'):
                runner.run(self.face,self.audio,self.output)
        self.assertFalse(self.output.exists())
        self.assertFalse(list(self.root.glob('inference-*')))
        self.silence(119.2)
        with self.assertRaisesRegex(RuntimeError,'时长'):
            runner.run(self.face,self.audio,self.output)
        self.silence(.1)
        with self.assertRaisesRegex(RuntimeError,'时长'):
            runner.run(self.face,self.audio,self.output)
        with self.assertRaises(ValueError):
            runner.run(self.face,self.audio,self.face)
        with self.assertRaises(ValueError):
            runner.run(Path('relative.jpg'),self.audio,self.output)


if __name__ == '__main__':
    unittest.main()
