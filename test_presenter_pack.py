"""Local FFmpeg acceptance tests. Only silent color plates and an existing example are used."""
from __future__ import annotations

import io
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image

import presenter_pack as pack


class PresenterPackaging(unittest.TestCase):
    def setUp(self):
        self.tmp=Path(self.enterContext(tempfile.TemporaryDirectory(prefix="口播 包装' ")))
        self.clip=self.tmp/'原片.mp4'
        self.output=self.tmp/'成片.mp4'
        self.logo=self.tmp/'品牌.png'
        Image.new('RGBA',(90,28),'#00C171').save(self.logo)

    def ff(self,*args):
        return subprocess.run([pack.media._ffmpeg(),'-hide_banner','-loglevel','error','-nostdin','-y',
                               *map(str,args)],check=True,capture_output=True,timeout=90,
                              creationflags=pack.media._NO_WINDOW).stdout

    def make_clip(self, target, color='black', duration=3.2):
        self.ff('-f','lavfi','-i',f'color={color}:s=320x180:r=25:d={duration}',
                '-an','-c:v','libx264',target)

    def frame(self,t):
        data=self.ff('-ss',t,'-i',self.output,'-frames:v','1','-f','image2pipe','-vcodec','png','-')
        with Image.open(io.BytesIO(data)) as im:
            return im.convert('RGB')

    def test_options_and_boundaries(self):
        self.clip.write_bytes(b'x')
        for opt in [None,dict(resolution=480),dict(ratio='1:1'),dict(highlight='x'*41),
                    dict(accent='blue'),dict(subtitles='true'),dict(headline=1)]:
            with self.subTest(opt=opt),self.assertRaises(ValueError):
                pack.package(self.clip,self.output,'文稿','标题',opt)
        with self.assertRaisesRegex(ValueError,'本地'):
            pack.package('https://example.invalid/movie.mp4',self.output,'口播','标题',dict(layout='full'))
        with self.assertRaisesRegex(ValueError,'覆盖'):
            pack.package(self.clip,self.clip,'口播','标题',dict(layout='full'))
        with self.assertRaisesRegex(ValueError,'字幕'):
            pack.package(self.clip,self.output,'','标题',dict(layout='full'))
        self.assertFalse(self.output.exists())

    def test_alignment_without_markers_keeps_text(self):
        font=pack.media._font(39)
        script='今天看新品！要了解品质，先看当地原料、烘焙工艺和包装，再根据喜好调整。'
        pages=pack._schedule(script,None,font,530,170,[])
        self.assertEqual(''.join(''.join(x[2]) for x in pages),script)
        self.assertTrue(all(len(lines)<=2 for _,_,lines in pages))
        self.assertEqual((pages[0][0],pages[-1][1]),(0,170))
        self.assertTrue(all(a<b for a,b,_ in pages))
        self.assertEqual(pack._schedule(script,None,font,530,170,[(0.,6.8)]),pages)
        pattern=pack._options({'highlight':'深烘焙'})['pattern']
        balanced=pack._wrap('你喜欢果香，还是甜感更好的深烘焙？',font,598,pattern)[0]
        self.assertEqual(balanced,['你喜欢果香，','还是甜感更好的深烘焙？'])

    def test_speech_window_and_timing_overrides(self):
        font=pack.media._font(39)
        pauses=[(0,.4),(2.4,3.2),(5.2,6)]
        result=pack._schedule('第一句。第二句。',None,font,500,150,pauses)
        self.assertEqual([(a,b) for a,b,_ in result],[(10,70),(70,130)])
        cue=dict(start=.8,end=1.2,text='用户字幕')
        self.assertEqual(pack._schedule('备用', [cue],font,500,150,pauses),[(20,30,['用户字幕'])])
        for invalid in [[cue,cue],[{**cue,'end':7}],[{**cue,'start':True}],
                        [{**cue,'end':float('nan')}],[{**cue,'text':''}],['bad']]:
            with self.subTest(invalid=invalid),self.assertRaises(ValueError):
                pack._schedule('',invalid,font,500,150,[])

    def test_no_output_replacement_on_error_or_timeout(self):
        self.output.write_bytes(b'previous')
        self.clip.write_bytes(b'not a video')
        with self.assertRaises(ValueError):
            pack.package(self.clip,self.output,'文稿','标题',dict(layout='full'))
        with patch.object(pack.subprocess,'run',side_effect=subprocess.TimeoutExpired('ffmpeg',2)):
            with self.assertRaises(TimeoutError):
                pack.package(self.clip,self.output,'文稿','标题',dict(layout='full'))
        self.assertEqual(self.output.read_bytes(),b'previous')
        self.assertFalse(list(self.tmp.glob('presenter-*')))

    def test_portrait_image_logo_cues_highlight_and_cover(self):
        self.make_clip(self.clip)
        product=self.tmp/'单品.png'
        Image.new('RGB',(280,220),'red').save(product)
        pack.package(self.clip,self.output,'文稿','新品开箱与试用',dict(highlight='试用,亮点',
                     accent='#00FF00'),product,self.logo,[dict(start=.32,end=1.2,text='欢迎试用新品')])
        first=self.frame(.6)
        self.assertEqual(first.size,(720,1280))
        # Header logo, visible AI notice, title, and the bright green subtitle token.
        self.assertGreater(first.getpixel((82,62))[1],110)
        self.assertGreater(first.crop((475,25,704,100)).convert('L').getextrema()[1],205)
        self.assertGreater(first.crop((30,605,690,865)).convert('L').getextrema()[1],215)
        caption=first.crop((40,950,680,1110))
        self.assertTrue(any(g>175 and r<85 and b<85 for r,g,b in caption.get_flattened_data()))
        insert=self.frame(1.7)
        self.assertGreater(insert.getpixel((330,570))[0],195)
        last=self.frame(2.96)
        self.assertLess(last.crop((30,500,690,1130)).convert('L').getextrema()[1],12)
        self.assertGreater(last.crop((475,25,704,100)).convert('L').getextrema()[1],205)
        self.assertFalse(list(self.tmp.glob('presenter-*')))

    def test_landscape_1080_short_video_insert_no_audio(self):
        self.make_clip(self.clip,duration=1.4)
        insert=self.tmp/'展示.mp4'
        self.make_clip(insert,'blue',.16)
        pack.package(self.clip,self.output,'','',dict(ratio='16:9',resolution=1080,subtitles=False,
                     headline=False),insert)
        frame=self.frame(.8)
        self.assertEqual(frame.size,(1920,1080))
        self.assertGreater(frame.getpixel((900,540))[2],180)
        self.assertLess(self.frame(1.32).getpixel((900,540))[2],20)
        duration,audio=pack._inspect(self.tmp,self.output,pack.time.monotonic()+30)
        self.assertAlmostEqual(duration,1.4,delta=.06)
        self.assertIsNone(audio)

    def test_layout_pixels(self):
        self.make_clip(self.clip,duration=2)
        product=self.tmp/'红.png'
        Image.new('RGB',(180,320),'red').save(product)
        for layout,expected in [('full','000'),('intro','011'),('outro','110'),('bookends','010'),
                                ('pip','111'),('smart','010'),('voice','111')]:
            with self.subTest(layout=layout):
                pack.package(self.clip,self.output,'欢迎来到展厅。产品工艺演示。欢迎联系咨询。','',
                             dict(layout=layout,subtitles=False,headline=False),product=product,sample=True)
                shots=[self.frame(t) for t in (.2,1.,1.8)]
                self.assertEqual(''.join('1' if shot.getpixel((168,240))[0]>120 else '0' for shot in shots),expected)
                self.assertEqual(shots[1].getpixel((290,120))[0]<50,layout in ('full','pip'))
        pack.package(self.clip,self.output,'展厅介绍。','',dict(layout='full',subtitles=False,headline=False),sample=True)
        self.assertEqual(self.frame(1).size,(360,640))
        with self.assertRaises(ValueError):
            pack.package(self.clip,self.output,'稿件','',dict(layout='pip'))
        with self.assertRaises(ValueError):
            pack.package(self.clip,self.output,'稿件','',dict(layout='smart',cuts='HHH'),product=product)

    def test_recording_product_only(self):
        example=Path(__file__).parent/'示例'/'咖啡店试饮.mp4'
        self.ff('-i',example,'-t',3.2,'-vn','-ar','24000','-ac','1',self.tmp/'voice.wav')
        self.make_clip(self.clip,'blue',.5)
        pack.package(self.tmp/'voice.wav',self.output,'请先确认余位。','品牌',
                     dict(layout='voice'),product=self.clip,sample=True)
        seconds,audio=pack._inspect(self.tmp,self.output,pack.time.monotonic()+25)
        self.assertEqual(audio,'aac')
        self.assertAlmostEqual(seconds,3.2,delta=.12)
        self.assertGreater(self.frame(1).getpixel((178,280))[2],175)

    def test_example_aac_copied_and_silence_measured(self):
        example=Path(__file__).parent/'示例'/'咖啡店试饮.mp4'
        if not example.is_file():
            self.skipTest('Existing voiced example is not distributed in this build')
        self.ff('-i',example,'-t',3.6,'-c','copy',self.clip)
        self.assertTrue(pack._silences(self.tmp,self.clip,3.6,pack.time.monotonic()+30))
        with patch.object(pack,'_silences',wraps=pack._silences) as detect:
            pack.package(self.clip,self.output,'欢迎到店。体验新品！','扫码预约',{},product=self.logo)
            self.assertEqual(detect.call_count,1)
        def aac(path):
            return self.ff('-i',path,'-map','0:a:0','-c:a','copy','-f','adts','-')
        original=aac(self.clip)
        self.assertGreater(len(original),1000)
        self.assertTrue(original==aac(self.output),'Original AAC stream was altered')


if __name__=='__main__':
    unittest.main()
