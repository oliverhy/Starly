import asyncio
import base64
import io
import json
import os
import queue
import shutil
import subprocess
import tempfile
import unittest
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import mock
from PIL import Image
from pc import attachment_preview as a
from pc.codex_client import _item_content
from pc.starly_bridge import BridgeConfig, BridgeServer, MAX_RESOURCE_DOWNLOAD_BYTES


class AttachmentPreviewTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory(); self.addCleanup(temp.cleanup)
        self.root=Path(temp.name).resolve()
        self.server=BridgeServer(BridgeConfig(token='preview-fixture'),queue.Queue())

    def card(self,p,thread='t'):
        return self.server._phone_resource({'localPath':str(p)},thread)

    def request(self,p,mode='document',**kwargs):
        c=self.card(p); item=self.server.codex_resources[c['resourceId']]
        packet=a.reply(p,item,dict(threadId='t',version=c['version'],previewMode=mode,**kwargs))
        raw=base64.b64decode(packet['data'],validate=True)
        self.assertEqual(len(raw),packet['size'])
        return json.loads(raw) if mode=='document' else raw

    def package(self,name,files):
        p=self.root/name
        with zipfile.ZipFile(p,'w') as z:
            for n,b in files.items(): z.writestr(n,b)
        return p

    def test_large_file_bounded_seek_and_no_legacy_whole_download(self):
        p=self.root/'test.mp4'
        with p.open('wb') as f: f.seek(MAX_RESOURCE_DOWNLOAD_BYTES+123); f.write(b'TAIL')
        c=self.card(p); self.assertFalse(c['downloadable']); self.assertEqual(c['previewProtocol'],1)
        other=self.card(p,'different'); self.assertNotEqual(c['resourceId'],other['resourceId'])
        self.assertNotIn(str(self.root),json.dumps(c))
        item=self.server.codex_resources[c['resourceId']]
        q=dict(threadId='t',version=c['version'],previewMode='range',offset=c['size']-4,length=a.RANGE_BYTES)
        self.assertEqual(base64.b64decode(a.reply(p,item,q)['data']),b'TAIL')
        for bad in [{'threadId':'different'},{'version':'stale'},{'length':0},{'length':a.RANGE_BYTES+1},
                    {'offset':c['size']},{'offset':-1},{'offset':True},{'previewMode':'anything'}]:
            with self.assertRaises(ValueError): a.reply(p,item,{**q,**bad})
        self.server._send_error=mock.AsyncMock(); self.server._send_json=mock.AsyncMock()
        asyncio.run(self.server._send_codex_resource(None,'unregistered','id',True,q))
        self.server._send_error.assert_awaited_once()
        asyncio.run(self.server._send_codex_resource(None,c['resourceId'],'id',False,q))
        self.assertEqual(self.server._send_json.await_args.args[1]['offset'],q['offset'])
        asyncio.run(self.server._send_codex_resource(None,c['resourceId'],'legacy'))
        self.assertEqual(self.server._send_error.await_count,2)
        p.write_bytes(b'changed')
        with self.assertRaises(ValueError): a.reply(p,item,q)

    def test_original_rejects_replaced_file_and_stale_card_without_disclosing_local_path(self):
        p = self.root / "original-private.png"
        p.write_bytes(b"first")
        old = self.card(p)
        self.server._send_json = mock.AsyncMock()
        self.server._send_error = mock.AsyncMock()
        self.server._log_wire = mock.Mock()

        def request(card):
            asyncio.run(self.server._handle_message(None, {
                "type": "codex_resource_request", "id": "pic", "resourceId": card["resourceId"],
                "version": card["version"], "threadId": "t"}))

        p.write_bytes(b"new contents")
        request(old)
        self.server._send_json.assert_not_called()
        self.server._send_error.assert_awaited_once()
        latest = self.card(p)
        self.assertEqual(old["resourceId"], latest["resourceId"])
        request(old)
        self.server._send_json.assert_not_called()
        self.assertEqual(self.server._send_error.await_count, 2)
        request(latest)
        self.assertEqual(base64.b64decode(self.server._send_json.await_args.args[1]["data"]), b"new contents")
        p.unlink()
        request(latest)
        self.assertEqual(self.server._send_error.await_count, 3)
        self.assertNotIn(p.name, str(self.server._send_error.await_args_list))
        self.assertNotIn(str(self.root), str(self.server._send_error.await_args_list))

    def test_local_thumbnail_is_bounded_and_does_not_replace_original(self):
        p=self.root/'portrait.png'
        Image.new('RGBA',(1200,1800),(255,0,0,0)).save(p)
        card=self.card(p)
        self.assertTrue(card['hasThumbnail'])
        preview=self.request(p, 'thumbnail')
        self.assertLessEqual(len(preview),a.THUMBNAIL_BYTES)
        with Image.open(io.BytesIO(preview)) as frame:
            self.assertEqual(frame.size,(128,192))
            self.assertEqual(frame.getpixel((0,0)),(255,255,255))
        self.assertEqual(self.request(p,'range',offset=0,length=p.stat().st_size),p.read_bytes())
        other=self.root/'not-image.txt'
        other.write_bytes(p.read_bytes())
        with self.assertRaises(ValueError): self.request(other,'thumbnail')

    def test_thumbnail_coalesces_and_checks_each_request_before_cache(self):
        path = self.root / "coalesced.png"
        Image.new("RGB", (950, 512), "yellow").save(path)
        card = self.card(path)
        item = self.server.codex_resources[card["resourceId"]]
        req = dict(threadId="t", version=card["version"], previewMode="thumbnail")
        with mock.patch.object(a, "image_thumbnail", wraps=a.image_thumbnail) as render:
            with ThreadPoolExecutor(3) as pool:
                thumbs = list(pool.map(lambda _: a.reply(path, item, req)["data"], range(6)))
            self.assertEqual(len(set(thumbs)), 1)
            self.assertEqual(render.call_count, 1)
            with self.assertRaises(ValueError):
                a.reply(path, item, {**req, "threadId": "another"})
            Image.new("RGB", (24, 24), "red").save(path)
            with self.assertRaises(ValueError):
                a.reply(path, item, req)
            self.assertNotEqual(base64.b64decode(thumbs[0]), self.request(path, "thumbnail"))
            self.assertEqual(render.call_count, 2)

    def test_local_markdown_image_and_plain_link_both_preview(self):
        p=self.root/'真实 截图.png'; Image.new('RGB',(10,20),'blue').save(p)
        for prefix in ['!','']:
            _,text,images,items=_item_content({'type':'agentMessage','text':f'{prefix}[结果](<{p}>)'})
            self.assertEqual(text,'结果'); self.assertEqual(len(images),1)
            self.assertEqual(items[0]['kind'],'image'); self.assertEqual(items[0]['inlineRanges'][0]['kind'],'image')
        self.assertIn('data:image/jpeg;base64,',self.request(p)['html'])

    def test_video_embeds_are_links_not_broken_images(self):
        p = self.root / '录屏 (2).MP4'
        p.write_bytes(b'video unit fixture')
        for markup in (f'![演示](<{p}>)', f'[演示]({p.as_uri()})',
                       f'[演示](<{p}#t=2.5>)', f'![演示](<{p}?preview=1#t=5>)',
                       f'<video controls src="{p}"></video>',
                       f'<video controls><source src="{p.as_uri()}" type="video/mp4"></video>'):
            with self.subTest(markup=markup), mock.patch('pc.codex_client._image_source') as decoder:
                _, text, images, resources = _item_content({'type':'agentMessage', 'text':'📱 ' + markup})
                decoder.assert_not_called()
                self.assertEqual(images, [])
                self.assertEqual(len(resources), 1)
                c = self.server._phone_resource(resources[0], 't')
                self.assertEqual((c['kind'], c['previewKind'], c['mimeType']), ('file','video','video/mp4'))
                self.assertNotIn('previewUnavailableReason', c)
                self.assertEqual(c['inlineRanges'][0]['kind'], 'link')
                self.assertEqual(c['inlineRanges'][0]['start'], 3)
                self.assertNotIn(str(self.root), text)
        stale = self.server._phone_resource({'kind':'image', 'localPath':str(p),
            'previewUnavailableReason':'unsupported'}, 't')
        self.assertEqual(stale['kind'], 'file')
        self.assertNotIn('previewUnavailableReason', stale)

    def test_media_markup_is_inert_in_code_and_rejects_network_shares(self):
        _, text, images, resources = _item_content({'type':'agentMessage','text':
            '`![示例](C:/demo.mp4)` ![预览](https://example.org/test.mp4?sig=1)'})
        self.assertIn('![示例]', text)
        self.assertEqual(images, [])
        self.assertEqual([r['kind'] for r in resources], ['web'])
        with mock.patch('pc.codex_client._local_resource') as access:
            _, _, _, resources = _item_content({'type':'agentMessage', 'text':
                '<video src="//server/demo.mp4"></video> <video src="C:/file.txt"></video>'})
            access.assert_not_called()
            self.assertEqual(resources[0]['unavailableReason'], 'missing')

    def test_html_markdown_csv_and_static_resource_boundaries(self):
        p=self.root/'report.html'; p.write_text('<head><title>private</title></head><h1 onclick="x()">结果</h1><script>bad()</script><img src="file:///secret.png"><iframe src="https://external/">bad</iframe><a href="https://example.org/a">打开</a>',encoding='utf-8')
        html=self.request(p)['html']
        self.assertIn('<h1>结果</h1>',html); self.assertIn('https://example.org/a',html)
        for bad in ['onclick','bad()','iframe','file:///','external/']: self.assertNotIn(bad,html)
        asset=self.root/'a.png'; Image.new('RGB',(2,2)).save(asset)
        lookup=a.document_assets(self.root,{asset:a.revision(asset.stat())})
        self.assertTrue(lookup('a.png').startswith('data:image/png;base64,'))
        for ref in ['https://x/a.png','../a.png','%2e%2e/a.png',asset.as_uri(),'unlisted.png']: self.assertFalse(lookup(ref))
        p=self.root/'file.md'; p.write_text('## 标题\n\n**正文**\n\n```sh\necho test\n```',encoding='utf-8')
        html=self.request(p)['html']; self.assertIn('<h2>标题</h2>',html); self.assertIn('<strong>正文</strong>',html)
        p=self.root/'items.csv'; p.write_text('a,b\n"x,y","one\ntwo"\n<script>,=1+2',encoding='utf-8')
        html=self.request(p)['html']; self.assertIn('<td>x,y</td>',html); self.assertIn('one\ntwo',html.replace('\r\n','\n')); self.assertIn('&lt;script&gt;',html)
        p=self.root/'graphic.svg';p.write_text('<svg xmlns="http://www.w3.org/2000/svg"><circle r="4" onclick="run"/><script>unsafe</script></svg>')
        svg=base64.b64decode(self.request(p)['html'].split('base64,')[1].split('"')[0]).decode()
        self.assertIn('<circle',svg);self.assertNotIn('unsafe',svg);self.assertNotIn('onclick',svg)

    def test_zip_and_word_are_read_only_and_paged(self):
        z=self.package('example.zip',{'../../outside.txt':'not extracted',**{f'dir/{i}.txt':'x' for i in range(104)}})
        self.assertEqual(self.request(z)['count'],2); self.assertIn('dir/103.txt',self.request(z,page=1)['html'])
        self.assertEqual(list(self.root.iterdir()),[z], 'listing never creates files')
        p=self.package('file.docx',{'word/document.xml':'<w:document xmlns:w="w"><w:body>'+''.join(
            f'<w:p><w:r><w:t>段落{i}</w:t></w:r></w:p>' for i in range(35))+'</w:body></w:document>'})
        self.assertEqual(self.request(p)['count'],2);self.assertIn('段落34',self.request(p,page=1)['html'])
        p=self.package('bad.docx',{'word/document.xml':'<!DOCTYPE x [<!ENTITY custom "x">]><x/>'})
        with self.assertRaises(ValueError): self.request(p)

    def test_office_order_and_excel_cached_values(self):
        slides={'ppt/presentation.xml':'<p xmlns:r="r"><sldIdLst><sldId r:id="b"/><sldId r:id="a"/></sldIdLst></p>',
            'ppt/_rels/presentation.xml.rels':'<Relationships><R Id="a" Target="slides/slide1.xml"/><R Id="b" Target="slides/slide2.xml"/></Relationships>',
            'ppt/slides/slide1.xml':'<s><p><t>ONE</t></p></s>','ppt/slides/slide2.xml':'<s><p><t>TWO</t></p></s>'}
        p=self.package('demo.pptx',slides);self.assertIn('TWO',self.request(p)['html']);self.assertIn('ONE',self.request(p,page=1)['html'])
        p=self.package('demo.xlsx',{'xl/workbook.xml':'<book xmlns:r="r"><sheets><sheet name="收支" r:id="r1"/></sheets></book>',
            'xl/_rels/workbook.xml.rels':'<Rels><r Id="r1" Target="/xl/worksheets/sheet2.xml"/></Rels>',
            'xl/sharedStrings.xml':'<sst><si><t>总计</t></si></sst>',
            'xl/worksheets/sheet2.xml':'<sheet><row r="7"><c r="A7" t="s"><v>0</v></c><c r="C7"><f>1+1</f><v>2</v></c></row></sheet>'})
        d=self.request(p);self.assertEqual(d['title'],'收支');self.assertIn('<td>总计</td><td></td><td>2</td>',d['html'])

    def test_pdf_two_real_pages(self):
        import pypdfium2 as pdf
        p=self.root/'pages.pdf'
        with pdf.PdfDocument.new() as doc:
            doc.new_page(100,200).close(); doc.new_page(200,100).close(); doc.save(p)
        for i,aspect in [(0,False),(1,True)]:
            data=self.request(p,page=i);self.assertEqual((data['index'],data['count']),(i,2))
            im=Image.open(io.BytesIO(base64.b64decode(data['html'].split('base64,')[1].split('"')[0])))
            self.assertEqual(im.width>im.height,aspect)
        with self.assertRaises(ValueError): self.request(p,page=2)

    def test_video_cover_does_not_require_media_download(self):
        p=self.root/'movie.mp4';p.write_bytes(b'unsupported codec sample')
        c=self.card(p)
        packet=a.reply(p,self.server.codex_resources[c['resourceId']],
                      dict(previewMode='poster',threadId='t',version=c['version']))
        self.assertEqual(packet['mimeType'],'image/jpeg')
        self.assertLess(packet['size'],a.RANGE_BYTES)
        self.assertEqual(Image.open(io.BytesIO(base64.b64decode(packet['data']))).format,'JPEG')

    def test_available_decoder_renders_true_first_frame(self):
        try: import av
        except ImportError: self.skipTest('optional video decoder not installed')
        p=self.root/'frame.mp4'
        with av.open(str(p),'w') as movie:
            stream=movie.add_stream('mpeg4',rate=5);stream.width=96;stream.height=64;stream.pix_fmt='yuv420p'
            frame=av.VideoFrame.from_image(Image.new('RGB',(96,64),(220,30,20)))
            for packet in stream.encode(frame): movie.mux(packet)
            for packet in stream.encode(): movie.mux(packet)
        c=self.card(p)
        packet=a.reply(p,self.server.codex_resources[c['resourceId']],dict(previewMode='poster',threadId='t',version=c['version']))
        image=Image.open(io.BytesIO(base64.b64decode(packet['data'])))
        self.assertEqual(image.size,(96,64))
        red,green,blue=image.getpixel((40,20)); self.assertGreater(red,max(green,blue)+100)

    def test_utf8_cutoff_and_explicit_binary_info(self):
        p=self.root/'day.jsonl';p.write_bytes(b'x'*(a.TEXT_BYTES-1)+'中'.encode()+b'y')
        self.assertIn('384 KiB',self.request(p)['html'])
        for name in ['release.hap','client.apk','setup.exe','private.bin','old.doc','macro.xlsm']:
            p=self.root/name;p.write_bytes(b'not executable')
            self.assertEqual(self.card(p)['previewKind'],'info')
            with self.assertRaises(ValueError): self.request(p)
            self.assertEqual(self.request(p,'range',offset=0,length=14),b'not executable')

    @unittest.skipUnless(os.name=='nt' and shutil.which('tar.exe'),'Windows archive reader not installed')
    def test_real_7z_lists_without_extracting(self):
        sample=self.root/'sample.txt';sample.write_text('contents stay in archive')
        pack=self.root/'files.7z'
        result=subprocess.run([shutil.which('tar.exe'),'--format','7zip','-cf',str(pack),sample.name],
            cwd=self.root,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
        if result.returncode: self.skipTest('system tar lacks 7z writer')
        sample.unlink(); self.assertIn('sample.txt',self.request(pack)['html']);self.assertFalse(sample.exists())

if __name__ == '__main__': unittest.main()
