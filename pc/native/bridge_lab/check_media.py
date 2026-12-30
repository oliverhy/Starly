"""Compare generated, non-personal test patterns; nothing is written to the user library."""
import io
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from PIL import Image, ImageDraw, ImageStat, ImageChops

ROOT=Path(__file__).resolve().parents[3]
sys.path.insert(0,str(ROOT))
from pc.attachment_preview import video_poster
from pc.file_stages import _sample_video

EXE=Path(sys.argv[1]).resolve()
def preview(flag, payload, ok=True):
    p=subprocess.run([EXE,flag],input=payload,capture_output=True,timeout=7)
    if not ok:
        assert p.returncode==2 and not p.stdout, (flag, p.returncode)
        return
    assert p.returncode==0,p.stderr
    out=Image.open(io.BytesIO(p.stdout))
    assert out.format=="JPEG"
    return out.convert("RGB")

def validate(a,b):
    assert a.size==b.size,(a.size,b.size)
    err=sum(ImageStat.Stat(ImageChops.difference(a,b)).mean)/3
    assert err<12,err
    return round(err,2)

def pattern():
    image=Image.new("RGB",(960,540),"#4411cc")
    ImageDraw.Draw(image).rectangle((0,0,959,220),fill="#e9e140")
    for ext in ["PNG","JPEG"]:
        buf=io.BytesIO()
        image.save(buf,format=ext)
        small=preview("--image",buf.getvalue())
        print(ext, small.size,validate(image.resize((560,315)),small))
    preview("--image",b"not an image"*5,False)
    preview("--poster",b"<html>unsupported</html>",False)
    preview("--sheet",b"bad",False)
    preview("--poster",bytes(3*1024*1024+1),False)

def clip(directory):
    path=directory/"test.mp4"
    # Four distinct backgrounds and a bright top strip catch wrong seeks and flips.
    frames=[]
    for color in ("#c01827","#26ad4c","#4539de","#e58521"):
        image=Image.new("RGB",(960,540),color)
        ImageDraw.Draw(image).rectangle((0,0,959,120),fill="white")
        frames.append(image.tobytes()*10)
    subprocess.run(["ffmpeg","-hide_banner","-loglevel","error","-f","rawvideo","-pix_fmt","rgb24",
        "-s","960x540","-r","10","-i","pipe:0","-threads","1","-c:v","libx264","-pix_fmt","yuv420p",
        "-g","10","-movflags","+faststart",str(path)],input=b"".join(frames),timeout=15,check=True)
    raw=path.read_bytes()
    with path.open("rb") as f:
        poster=Image.open(io.BytesIO(video_poster(f,path.name))).convert("RGB")
    sheet=directory/"frames.jpg"
    _sample_video(path,".mp4",sheet)
    ref=Image.open(sheet).convert("RGB")
    assert ref.size==(1280,720),ref.size
    for flag,expected in [("--poster",poster),("--sheet",ref)]:
        start=time.perf_counter()
        img=preview(flag,raw)
        print(flag,img.size, round(1000*(time.perf_counter()-start),2),"ms",validate(expected,img))
        assert min(img.getpixel((50,20)))>225

if __name__=="__main__":
    pattern()
    with tempfile.TemporaryDirectory() as tmp:
        clip(Path(tmp))
