"""Drain only explicitly quarantined terminal SSD rips to HDD Review."""
import json, logging, os, shutil, time, uuid
from pathlib import Path

SSD=Path('/rip-nodes/wyse-ssd')
MEDIA=Path('/media')
STATES={'failed','cancelled','verification_failed'}
log=logging.getLogger(__name__)
_retry={}

def mounted(path):
    # Exact bind mount, not an accidental local directory.
    return any(len(line.split())>4 and line.split()[4]==str(path) for line in Path('/proc/self/mountinfo').read_text().splitlines())

def transfer(source, dst_root, check_mount=lambda:None):
    import mover
    check_mount()
    source=Path(source);dst_root=Path(dst_root)
    if source.is_symlink() or source.resolve()!=source or not source.is_dir(): raise ValueError('Unsafe quarantine path')
    if str(uuid.UUID(source.name))!=source.name: raise ValueError('Unrecognised quarantine folder')
    marker=source/'disc-info.json'
    if marker.is_symlink() or not marker.is_file(): raise ValueError('Missing terminal manifest')
    data=json.loads(marker.read_text(encoding='utf-8'))
    original=Path(data.get('folder',{}).get('path',''))
    if data.get('node_job_id')!=source.name or data.get('rip',{}).get('state') not in STATES or not original.is_relative_to('/mnt/wyse-ssd-rips') or original==Path('/mnt/wyse-ssd-rips'):
        raise ValueError('Not a matching terminal SSD job')
    snap=mover._source_snapshot(source)
    digests={rel:mover._hash(path) for path,rel,_ in mover._inventory(source)}
    if not digests:raise ValueError('Empty quarantine')
    if dst_root.resolve()!=dst_root: raise ValueError('Unsafe recovery destination')
    dst_root.mkdir(parents=True,exist_ok=True)
    destination=dst_root/source.name
    stage=dst_root/('.copying-'+source.name)
    if destination.is_symlink() or stage.is_symlink():raise ValueError('Unexpected recovery symlink')
    if not destination.exists():
        if stage.exists():
            # Never overwrite unknown/incomplete data; verified stage can resume.
            mover._verify_destination(stage,digests)
        else:
            shutil.copytree(source,stage,symlinks=False)
            mover._verify_destination(stage,digests)
        mover._verify_source(source,snap,digests)
        check_mount()
        if destination.exists():raise FileExistsError('Recovery destination appeared')
        stage.rename(destination)
    mover._verify_destination(destination,digests)
    mover._verify_source(source,snap,digests)
    check_mount()
    # This folder is the node's terminal-job quarantine, never an active output.
    shutil.rmtree(source)
    log.info('SSD failed rip retained on HDD Review: %s, terminal state %s',destination,data['rip']['state'])
    return destination

def drain_one():
    if not mounted(SSD) or not mounted(MEDIA):return False
    root=SSD/'.failed-recovery'
    if not root.is_dir() or root.is_symlink():return False
    dst=MEDIA/'0 ~ Intake'/'Review'/'Failed Rips'
    def check():
        if not mounted(SSD) or not mounted(MEDIA):raise RuntimeError('Recovery mounts unavailable')
    for src in sorted(root.iterdir()):
        if time.monotonic()<_retry.get(src.name,0):continue
        try:
            transfer(src,dst,check)
            _retry.pop(src.name,None)
            return True
        except (OSError,ValueError,RuntimeError) as exc:
            _retry[src.name]=time.monotonic()+300
            log.warning('SSD failed-rip retention paused for %s: %s',src.name,exc)
    return False
