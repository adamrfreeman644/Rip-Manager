"""Bounded, local-only subtitle evidence for advisory TV identification."""
import json, os, re, subprocess, tempfile, time
from pathlib import Path

# No speech model, media upload, or persistent images. Source text is untrusted data.
def sample(path,duration,deadline):
    if not isinstance(duration,(int,float)) or not 180<=duration<=15000:return ''
    def run(args,timeout):
        budget=min(timeout,deadline-time.monotonic())
        if budget<.2:raise TimeoutError()
        return subprocess.run(args,capture_output=True,text=True,timeout=budget,check=True,env={**os.environ,'OMP_THREAD_LIMIT':'1'})
    try:
        streams=json.loads(run(['ffprobe','-v','error','-show_entries','stream=index,codec_type,codec_name:stream_tags=language','-of','json',str(path)],8).stdout)['streams']
        choices=[s for s in streams if s.get('codec_type')=='subtitle' and s.get('codec_name') in ('dvd_subtitle','hdmv_pgs_subtitle') and s.get('tags',{}).get('language','').lower() in ('eng','en')]
        if not choices:return ''
        idx=choices[0]['index']
        if not isinstance(idx,int):return ''
        lines=[]
        with tempfile.TemporaryDirectory(prefix='rip-subtitle-') as work:
            for i,fraction in enumerate((.13,.37,.65,.82)):
                pattern=str(Path(work)/f'{i}-%02d.png')
                try:
                    run(['ffmpeg','-nostdin','-hide_banner','-v','error','-threads','1','-ss',str(int(duration*fraction)),'-i',str(path),'-filter_complex',f'[0:{idx}]format=gray,fps=1/2[out]','-map','[out]','-t','12','-frames:v','6',pattern],10)
                    for image in sorted(Path(work).glob(f'{i}-*.png')):
                        line=' '.join(run(['tesseract',str(image),'stdout','--psm','11'],3).stdout.split())
                        if len(line)>=8 and line not in lines:lines.append(line[:100])
                        if sum(map(len,lines))>=480:break
                except (OSError,subprocess.SubprocessError,TimeoutError):continue
                if sum(map(len,lines))>=480 or time.monotonic()>=deadline:break
        return ' | '.join(lines)[:550]
    except (OSError,ValueError,KeyError,TypeError,subprocess.SubprocessError,TimeoutError):return ''

def enrich(folder,evidence,deadline_seconds=100):
    deadline=time.monotonic()+deadline_seconds
    for f in evidence[:8]:
        if time.monotonic()>=deadline:break
        if f.get('embedded_title'):continue
        path=(folder/f['path']).resolve()
        if not path.is_relative_to(folder.resolve()) or not path.is_file():continue
        snippet=sample(path,f.get('duration_seconds'),deadline)
        if snippet:f['local_subtitle_clues']=snippet
