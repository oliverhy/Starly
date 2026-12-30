"""Bounded, read-only representations of files already registered by the Bridge.

Never unpacks files, follows document links, evaluates formulas, or runs Office.
Request offsets/pages are numbers, not filenames.
"""
import base64
import csv
import hashlib
import io
import json
import math
import os
import posixpath
import re
import subprocess
from urllib.parse import urlsplit
import threading
import time
import zipfile
from collections import OrderedDict
from html import escape
from html.parser import HTMLParser
from pathlib import Path
from xml.etree import ElementTree as ET

RANGE_BYTES = 256 * 1024
THUMBNAIL_BYTES = 24 * 1024
_thumbnail_slots = threading.BoundedSemaphore(2)
_thumbnail_lock = threading.Lock()
_thumbnail_builders = [threading.Lock() for _ in range(16)]
_thumbnails = OrderedDict()


def cached_thumbnail(key, build):
    """Cache only stripped 192px JPEGs. Check authority and source *before* calling.

    One builder per stripe also coalesces simultaneous reads from two phones.
    No filenames, full-size originals or file handles in the cache.
    """
    with _thumbnail_builders[hash(key) % len(_thumbnail_builders)]:
        with _thumbnail_lock:
            cached = _thumbnails.pop(key, None)
            if cached and time.monotonic() - cached[0] < 300:
                _thumbnails[key] = cached
                return cached[1]
        result = build()
        if len(result[0]) <= THUMBNAIL_BYTES:
            with _thumbnail_lock:
                _thumbnails[key] = (time.monotonic(), result)
                while len(_thumbnails) > 80:  # at most 1.875 MiB of image bytes
                    _thumbnails.popitem(last=False)
        return result


TEXT_BYTES = 384 * 1024
XML_BYTES = 8 * 1024 * 1024
PDF_LOCK = threading.Lock()  # PDFium is not thread-safe, even for different PDFs.
FORMATS = {
    'markdown': 'md markdown mdx', 'table': 'csv tsv', 'html': 'html htm',
    'pdf': 'pdf', 'word': 'docx', 'slides': 'pptx', 'sheets': 'xlsx', 'archive': 'zip',
    'sevenzip': '7z',
    'audio': 'mp3 m4a aac wav flac ogg opus', 'video': 'mp4 m4v webm mov',
    'image': 'png jpg jpeg webp gif bmp', 'vector': 'svg',
    'source': 'txt log json json5 jsonl ndjson ini conf cfg env properties toml yaml yml xml css scss less ets ts tsx js jsx mjs cjs py rs go java kt kts c cpp cc h hpp cs sh bash zsh ps1 psd1 psm1 bat cmd sql diff patch rb swift dart vue svelte gradle cmake lock',
}
EXTENSIONS = {'.' + ext: kind for kind, values in FORMATS.items() for ext in values.split()}
MIMES = {'.mp4':'video/mp4', '.m4v':'video/mp4', '.webm':'video/webm', '.mov':'video/quicktime',
         '.mp3':'audio/mpeg', '.m4a':'audio/mp4', '.wav':'audio/wav', '.aac':'audio/aac',
         '.ogg':'audio/ogg', '.opus':'audio/ogg', '.flac':'audio/flac',
         '.png':'image/png', '.jpg':'image/jpeg', '.jpeg':'image/jpeg', '.webp':'image/webp',
         '.gif':'image/gif', '.bmp':'image/bmp'}

def family(name):
    n = Path(name)
    return EXTENSIONS.get(n.suffix.lower(), 'source' if n.name.lower() in
                          {'dockerfile','makefile','readme','license','.gitignore','.env'} else 'info')

def revision(st):
    marker = f'{st.st_dev:x}:{st.st_ino:x}:{st.st_size:x}:{st.st_mtime_ns:x}'
    return hashlib.blake2s(marker.encode('ascii'),digest_size=16).hexdigest()

def int_arg(value, maximum):
    if type(value) is not int or not 0 <= value <= maximum:
        raise ValueError('预览参数超出范围')
    return value

def page_index(index, count):
    if not 0 <= index < count:
        raise ValueError('该页不存在，请刷新附件')
    return index

def raw_range(f, size, offset, length):
    int_arg(offset, max(0, size - 1))
    int_arg(length, RANGE_BYTES)
    if not length or offset >= size:
        raise ValueError('附件分段范围无效')
    f.seek(offset)
    raw = f.read(min(length, size - offset))
    if len(raw) != min(length, size - offset):
        raise ValueError('附件已变化，请重新打开')
    return raw

def image_thumbnail(stream):
    """First frame only, with no original file metadata or external lookups."""
    from PIL import Image, ImageOps
    with _thumbnail_slots, Image.open(stream, formats=('JPEG', 'PNG', 'WEBP', 'GIF', 'BMP')) as image:
        if image.width * image.height > 40_000_000:
            raise ValueError('图片尺寸过大')
        image.thumbnail((192, 192), Image.Resampling.LANCZOS, reducing_gap=2.0)
        ImageOps.exif_transpose(image, in_place=True)
        with image.convert('RGBA') as rgba, Image.new('RGB', image.size, 'white') as canvas:
            canvas.paste(rgba, mask=rgba.getchannel('A'))
            for quality in (78, 54):
                out = io.BytesIO()
                canvas.save(out, 'JPEG', quality=quality)
                if out.tell() <= THUMBNAIL_BYTES:
                    return out.getvalue()
    raise ValueError('缩略图过大')


def video_poster(f, name):
    from PIL import Image, ImageDraw
    if family(name) != 'video': raise ValueError('不是视频附件')
    # A poster may inspect at most 3 MiB on the PC. The phone receives only a
    # small JPEG. Never hand URLs/paths in a container to another application.
    class Budgeted:
        def __init__(self):
            self.left=3*1024*1024; self.deadline=time.monotonic()+2
        def seekable(self): return True
        def readable(self): return True
        def seek(self,offset,whence=0): return f.seek(offset,whence)
        def tell(self): return f.tell()
        def read(self,n):
            if self.left<=0 or time.monotonic()>self.deadline: return b''
            raw=f.read(min(max(0,n),self.left)); self.left-=len(raw); return raw
    image=None
    try:
        import av
        fmt='matroska' if name.lower().endswith('.webm') else 'mov'
        with av.open(Budgeted(),format=fmt,options={'protocol_whitelist':'pipe','enable_drefs':'0',
                'use_absolute_path':'0','probesize':'1048576','analyzeduration':'1000000'}) as container:
            stream=container.streams.video[0]
            if not 0 < stream.width*stream.height <= 16000000: raise ValueError('视频首帧过大')
            stream.codec_context.thread_count=1
            for i,packet in enumerate(container.demux(stream)):
                if i>60: break
                frames=packet.decode()
                if frames:
                    frame=frames[0]
                    scale=min(1.0,560/max(frame.width,frame.height))
                    image=frame.reformat(width=max(1,int(frame.width*scale)),height=max(1,int(frame.height*scale)),
                                         format='rgb24').to_image()
                    break
    except (ImportError,OSError,ValueError,IndexError,RuntimeError): pass
    if image is None:
        image=Image.new('RGB',(480,240),(37,40,61))
        draw=ImageDraw.Draw(image); draw.ellipse((202,82,278,158),outline=(184,185,216),width=2)
        draw.polygon([(230,100),(230,140),(258,120)],fill=(237,238,250))
    out=io.BytesIO(); image.save(out,format='JPEG',quality=72); return out.getvalue()

def table(rows):
    return '<table>' + ''.join('<tr>' + ''.join('<td>' + escape(str(v)[:1500]) + '</td>'
                             for v in row[:48]) + '</tr>' for row in rows) + '</table>'

def note(text):
    return '<p><small>' + escape(text) + '</small></p>'

class StaticHTML(HTMLParser):
    tags = set('p br hr h1 h2 h3 h4 h5 h6 blockquote pre code b strong i em del ul ol li table thead tbody th tr td div span details summary figure figcaption section article header footer main dl dt dd sup sub'.split())
    hidden = {'script','style','iframe','object','template','svg','math','head','noscript'}
    def __init__(self, image_asset=None):
        super().__init__(convert_charrefs=True)
        self.out, self.skip = [], []
        self.image_asset = image_asset
        self.styles = None
        self.css_budget = 64000
    @staticmethod
    def safe_css(css):
        # No URL loads, imports, executable CSS, or markup in the style island.
        # The Web's separate no-network response policy is enforced as well.
        if re.search(r'@import|url\s*\(|expression\s*\(|[<>\\]|-moz-binding|behavior\s*:',css,re.I): return ''
        return css
    def handle_starttag(self, tag, attrs):
        if tag == 'style' and (not self.skip or self.skip == ['head']):
            self.styles = []
        elif self.skip:
            if tag in self.hidden: self.skip.append(tag)
        elif tag in self.hidden: self.skip.append(tag)
        elif tag in self.tags:
            a=dict(attrs)
            fields=''.join(' '+k+'="'+escape(a[k][:256],quote=True)+'"' for k in ('id','class') if a.get(k))
            style=self.safe_css((a.get('style') or '')[:1500])
            if style: fields+=' style="'+escape(style,quote=True)+'"'
            for k in ('colspan','rowspan'):
                n=a.get(k) or ''
                if tag in ('td','th') and re.fullmatch(r'[1-9][0-9]?',n): fields+=' '+k+'="'+n+'"'
            self.out.append('<' + tag + fields + '>')
        elif tag == 'a':
            url = dict(attrs).get('href') or ''
            if re.match(r'^https?://[^\s/]+',url,re.I) and not re.search(r'[\\\x00-\x1f]',url):
                self.out.append('<a href="'+escape(url,quote=True)+'">')
        elif tag == 'img':
            a = dict(attrs)
            src = a.get('src') or ''
            if self.image_asset and not src.startswith('data:'): src = self.image_asset(src)
            if len(src) < 500000 and re.fullmatch(r'data:image/(?:png|jpeg|webp|gif);base64,[A-Za-z0-9+/=]+', src, re.I):
                self.out.append('<img src="' + src + '">')
            else: self.out.append(escape(a.get('alt') or '〔外部图片未加载〕'))
    def handle_endtag(self, tag):
        if tag=='style' and self.styles is not None:
            css=self.safe_css(''.join(self.styles)[:self.css_budget])
            if css: self.out.append('<style>'+css+'</style>'); self.css_budget-=len(css)
            self.styles=None
        elif self.skip:
            if self.skip[-1] == tag: self.skip.pop()
        elif tag in self.tags and tag not in {'br','hr'}: self.out.append('</' + tag + '>')
        elif tag == 'a': self.out.append('</a>')
    def handle_data(self, data):
        if self.styles is not None: self.styles.append(data)
        elif not self.skip: self.out.append(escape(data))

def safe_html(source, image_asset=None):
    parser = StaticHTML(image_asset)
    parser.feed(source)
    parser.close()
    return ''.join(parser.out)

def guarded_zip(f):
    # Bound central-directory allocation before ZipFile parses it (incl. ZIP64).
    end = zipfile._EndRecData(f)
    if (not end or end[4] > 12000 or end[5] > 4 * 1024 * 1024 or end[1] or end[2]):
        raise ValueError('压缩目录过大、分卷或格式无效')
    z = zipfile.ZipFile(f)
    if len(z.infolist()) > 12000:  # do not trust the entry-count hint alone
        z.close()
        raise ValueError('压缩目录项目过多')
    return z

def xml_part(z, name):
    info = z.getinfo(name)
    if info.file_size > XML_BYTES or info.flag_bits & 1: raise ValueError('文档已加密或此部分过大')
    raw = z.read(info)
    # Restrict OOXML to UTF-8; reject UTF-16/32 and custom entity declarations.
    text = raw.decode('utf-8-sig')
    if '\0' in text or re.search(r'<!\s*(?:doctype|entity)', text, re.I):
        raise ValueError('不支持此 XML 文档')
    return ET.fromstring(text)

def texts(node, tag='t'):
    return ''.join(el.text or '' for el in node.iterfind('.//{*}' + tag))[:12000]

def office_section(z, root, relpath, tag, index, prefix):
    el = xml_part(z, root)
    items = list(el.iterfind('.//{*}' + tag))
    el = items[page_index(index,len(items))]
    rid = next((v for k,v in el.attrib.items() if k.endswith('}id')), '')
    for rel in xml_part(z, relpath):
        if rel.get('Id') != rid or rel.get('TargetMode','Internal') != 'Internal': continue
        target = rel.get('Target','')
        target = posixpath.normpath(target.lstrip('/') if target.startswith('/') else
                                    posixpath.join(posixpath.dirname(root),target))
        if target.startswith(prefix) and target.endswith('.xml'):
            return xml_part(z,target), el.get('name',''), len(items), target
    raise ValueError('文档部分不可用')

def embedded_pictures(z, part):
    rels = posixpath.join(posixpath.dirname(part),'_rels',posixpath.basename(part)+'.rels')
    targets = {}
    if rels in z.namelist():
        for rel in xml_part(z,rels):
            if rel.get('TargetMode','Internal') != 'Internal' or not rel.get('Type','').endswith('/image'): continue
            target=rel.get('Target','')
            target=posixpath.normpath(target.lstrip('/') if target.startswith('/') else posixpath.join(posixpath.dirname(part),target))
            if target.startswith(('ppt/media/','word/media/')): targets[rel.get('Id')] = target
    budget = 480000
    def images(node):
        nonlocal budget
        out=[]
        for el in node.iterfind('.//{*}blip'):
            rid=next((v for k,v in el.attrib.items() if k.endswith('}embed')), '')
            target=targets.get(rid,'')
            if not target or target not in z.NameToInfo: continue
            mime=MIMES.get(posixpath.splitext(target)[1].lower(),'')
            info=z.getinfo(target)
            if mime not in ('image/png','image/jpeg','image/gif','image/webp') or not 0 < info.file_size <= min(budget,360000):
                out.append(note('较大或不支持的嵌入图未显示')); continue
            raw=z.read(info); budget-=len(raw)
            out.append('<img alt="文档插图" src="data:'+mime+';base64,'+base64.b64encode(raw).decode()+'">')
        return ''.join(out)
    return images

def office_page(z, kind, index):
    if kind == 'archive':
        items = z.infolist()
        n = max(1,(len(items)+99)//100)
        page_index(index,n)
        return table([['路径','原始大小']] + [[i.filename,'目录' if i.is_dir() else str(i.file_size)+' B']
                  for i in items[index*100:index*100+100]]), n, '压缩包目录 · 不解压'
    if kind == 'word':
        body = xml_part(z,'word/document.xml').find('{*}body')
        if body is None: raise ValueError('文档没有正文')
        blocks = [b for b in body if b.tag.rsplit('}',1)[-1] in ('p','tbl')]
        n = max(1,(len(blocks)+29)//30)
        page_index(index,n)
        html = []
        pictures=embedded_pictures(z,'word/document.xml')
        for b in blocks[index*30:index*30+30]:
            if b.tag.endswith('}tbl'):
                rows = b.findall('{*}tr')
                html.append(table([[texts(c)[:250] for c in tr.findall('{*}tc')[:20]] for tr in rows[:30]]))
                if len(rows)>30: html.append(note('大型表格仅显示前 30 行'))
            else: html.append('<p>'+escape(texts(b))+'</p>')
            html.append(pictures(b))
        return ''.join(html), n, 'Word · 按正文分段'
    if kind == 'slides':
        slide, _, n, part = office_section(z,'ppt/presentation.xml','ppt/_rels/presentation.xml.rels','sldId',index,'ppt/slides/')
        body=''.join('<p>'+escape(texts(p))+'</p>' for p in list(slide.iterfind('.//{*}p'))[:220])
        return body+embedded_pictures(z,part)(slide), n, '幻灯片 · 图文阅读'
    sheet,title,n,_ = office_section(z,'xl/workbook.xml','xl/_rels/workbook.xml.rels','sheet',index,'xl/worksheets/')
    shared = []
    if 'xl/sharedStrings.xml' in z.namelist():
        shared = [texts(si) for si in xml_part(z,'xl/sharedStrings.xml').findall('{*}si')]
    rows,limited = [],False
    for row in sheet.iterfind('.//{*}row'):
        if len(rows) >= 120: limited=True; break
        cells = [''] * 24
        for c in row.findall('{*}c'):
            m = re.fullmatch(r'([A-Z]{1,3})\d+', c.get('r',''))
            if not m: continue
            col = 0
            for ch in m[1]: col = col*26+ord(ch)-64
            if not 1 <= col <= 24: limited=True; continue
            v = c.findtext('{*}v','')
            if c.get('t')=='s' and v.isdigit() and len(v)<9 and int(v)<len(shared): v = shared[int(v)]
            if c.get('t')=='inlineStr': v = texts(c)
            if not v and c.find('{*}f') is not None: v='='+str(c.findtext('{*}f',''))
            cells[col-1] = v[:350]
        while cells and not cells[-1]: cells.pop()
        rows.append([row.get('r','')] + cells)
    return table(rows) + (note('预览上限：120 行 × 24 列') if limited else ''), n, title or '工作表'

def render(f, size, name, index, image_asset=None):
    kind = family(name)
    int_arg(index, 1000000)
    if kind in ('word','sheets','slides','archive'):
        with guarded_zip(f) as z: body,count,title = office_page(z,kind,index)
    elif kind == 'sevenzip':
        # The Windows inbox libarchive reader lists names only. No extraction,
        # no shell, no arbitrary executable from PATH, bounded output and time.
        import sys
        binary = Path(os.environ.get('SystemRoot',r'C:\Windows'))/'System32'/'tar.exe'
        if sys.platform != 'win32' or not binary.is_file() or size > 64*1024*1024:
            raise ValueError('此设备或此大小的 7z 仅支持文件信息')
        if f.read(6) != b'7z\xbc\xaf\x27\x1c': raise ValueError('不是有效的 7z')
        f.seek(0)
        # Popen inherits the OS handle, not Python's buffered cursor.
        os.lseek(f.fileno(),0,os.SEEK_SET)
        with subprocess.Popen([str(binary),'-tf','-'],stdin=f,stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,creationflags=subprocess.CREATE_NO_WINDOW) as proc:
            timer=threading.Timer(3.0,proc.kill); timer.start()
            try:
                names=proc.stdout.read(128*1024+1)
                if len(names)>128*1024: proc.kill(); raise ValueError('目录过大')
                if proc.wait()!=0: raise ValueError('目录已加密或当前系统无法读取')
            finally: timer.cancel()
        rows=names.decode('utf-8','replace').splitlines()
        count=max(1,(len(rows)+99)//100); page_index(index,count)
        body=table([[n] for n in rows[index*100:index*100+100]]); title='7z 目录 · 不解压'
    elif kind == 'image':
        from PIL import Image
        page_index(index,1)
        with Image.open(f) as im:
            if im.width*im.height>40000000: raise ValueError('图片像素过大')
            im.thumbnail((1500,1500))
            buf=io.BytesIO(); im.convert('RGB').save(buf,format='JPEG',quality=82)
        body='<img alt="图片预览" src="data:image/jpeg;base64,'+base64.b64encode(buf.getvalue()).decode()+'">'
        title,count='图片预览 · 另存可取得原图',1
    elif kind == 'pdf':
        import pypdfium2 as pdf
        with PDF_LOCK, pdf.PdfDocument(f) as doc:
            count = len(doc)
            page = doc[page_index(index,count)]
            w,h = page.get_size()
            if not all(math.isfinite(x) and x>0 for x in (w,h)): raise ValueError('PDF 页面无效')
            bitmap = page.render(scale=min(2,1450/max(w,h)))
            try:
                buf=io.BytesIO()
                bitmap.to_pil().convert('RGB').save(buf,format='JPEG',quality=80)
            finally: bitmap.close(); page.close()
            body='<img alt="PDF 页面" src="data:image/jpeg;base64,'+base64.b64encode(buf.getvalue()).decode()+'">'
            title='PDF'
    elif kind in ('markdown','table','html','source','vector'):
        page_index(index,1)
        raw=f.read(TEXT_BYTES+1)
        encoding='utf-16' if raw.startswith((b'\xff\xfe',b'\xfe\xff')) else 'utf-8-sig'
        import codecs
        text=codecs.getincrementaldecoder(encoding)(errors='strict').decode(raw[:TEXT_BYTES],final=len(raw)<=TEXT_BYTES)
        if '\0' in text: raise ValueError('不是可预览的文本')
        title,count='只读预览',1
        if kind=='markdown':
            from markdown_it import MarkdownIt
            body=safe_html(MarkdownIt('commonmark', {'html':False}).enable('table').render(text),image_asset)
        elif kind=='html': body=safe_html(text,image_asset); title='网页报告 · 安全静态视图'
        elif kind=='table':
            import itertools
            rows=list(itertools.islice(csv.reader(io.StringIO(text),delimiter='\t' if name.lower().endswith('.tsv') else ','),201))
            body=table(rows[:200])
            if len(rows)>200 or any(len(r)>48 for r in rows): body+=note('表格最多显示前 200 行、48 列')
        elif kind=='vector':
            if len(raw)>TEXT_BYTES or re.search(r'<!\s*(?:doctype|entity)',text,re.I):
                raise ValueError('不支持此矢量图')
            root=ET.fromstring(text)
            tags=set('svg g rect circle ellipse path line polyline polygon text tspan defs linearGradient radialGradient stop clipPath title desc'.split())
            attrs=set('xmlns viewBox width height x y x1 y1 x2 y2 cx cy r rx ry d points fill stroke stroke-width transform opacity offset stop-color text-anchor font-size'.split())
            def clean(el,depth=0):
                tag=el.tag.rsplit('}',1)[-1]
                if tag not in tags or depth>45: return ''
                a=''.join(' '+k+'="'+escape(v,quote=True)+'"' for k,v in el.attrib.items()
                          if k in attrs and (not re.search(r'url\s*\(',v,re.I) or re.fullmatch(r'url\(#[\w-]+\)',v)))
                if tag=='svg': a+=' xmlns="http://www.w3.org/2000/svg"'
                return '<'+tag+a+'>'+escape(el.text or '')+''.join(clean(c,depth+1) for c in el)+'</'+tag+'>'
            if root.tag.rsplit('}',1)[-1]!='svg': raise ValueError('不是有效的矢量图')
            body='<img alt="SVG" src="data:image/svg+xml;base64,'+base64.b64encode(clean(root).encode()).decode()+'">'
        else: body='<pre>'+escape(text)+'</pre>'
        if len(raw)>TEXT_BYTES: body+=note('仅预览开头 384 KiB；另存可取得完整原件。')
    else: raise ValueError('此格式仅支持查看文件信息')
    data=json.dumps({'title':title,'index':index,'count':count,'html':body},ensure_ascii=False).encode()
    if len(data)>2*1024*1024: raise ValueError('此页过于复杂，请另存原件查看')
    return data

def document_assets(parent, registered):
    budget=320000
    def lookup(reference):
        nonlocal budget
        u=urlsplit(reference)
        if u.scheme or u.netloc or not u.path or u.path.startswith(('/','\\')) or '\\' in u.path: return ''
        from urllib.parse import unquote
        parts=Path(unquote(u.path))
        if parts.is_absolute() or parts.drive or '..' in parts.parts or ':' in str(parts): return ''
        # Do not probe the filesystem for arbitrary HTML-relative files. Only
        # already registered images belonging to this same task can be read.
        p=parent/parts
        version=registered.get(p)
        mime=MIMES.get(p.suffix.lower(),'')
        if not version or not mime.startswith('image/') or p.resolve()!=p: return ''
        try:
            with p.open('rb') as asset:
                st=os.fstat(asset.fileno())
                if revision(st)!=version or not 0 < st.st_size <= budget: return ''
                raw=asset.read(st.st_size)
            budget-=len(raw)
            return 'data:'+mime+';base64,'+base64.b64encode(raw).decode()
        except OSError: return ''
    return lookup

def reply(path, item, request, registered=None):
    # Only the internal registry supplies path; a phone never names a PC path.
    if path.resolve(strict=True) != path or not request.get('threadId') or request.get('threadId') != item.get('threadId'):
        raise ValueError('附件不属于当前任务，请刷新')
    with path.open('rb') as f:
        stat=os.fstat(f.fileno())
        if request.get('version') != item.get('version') or revision(stat) != item.get('version'):
            raise ValueError('原文件已更新，请刷新任务后重新打开')
        mode=request.get('previewMode')
        if mode=='range':
            offset = request.get('offset')
            data=raw_range(f,stat.st_size,offset,request.get('length'))
            mime=item['mimeType']
        elif mode=='thumbnail':
            if not item.get('hasThumbnail') or family(item['name']) != 'image':
                raise ValueError('该附件不支持缩略图')
            def build():
                jpeg = image_thumbnail(f)
                if revision(os.fstat(f.fileno())) != item['version']:
                    raise ValueError('原文件已变化，请重新打开')
                return jpeg, stat.st_size
            data, _ = cached_thumbnail(('file', item['threadId'], item['version']), build)
            offset=0; mime='image/jpeg'
        elif mode=='poster':
            offset=0; data=video_poster(f,item['name']); mime='image/jpeg'
        elif mode=='document':
            offset=0
            data=render(f,stat.st_size,item['name'],request.get('page',0),document_assets(path.parent, registered or {}))
            mime='application/json'
        else: raise ValueError('不支持的附件读取方式')
        if revision(os.fstat(f.fileno())) != item['version']: raise ValueError('原文件已变化，请重新打开')
        return {'previewMode':mode,'version':item['version'],'offset':offset,'total':stat.st_size,
                'mimeType':mime,'size':len(data),'data':base64.b64encode(data).decode('ascii')}
