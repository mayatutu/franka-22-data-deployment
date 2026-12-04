"""Verify all release checksums on Linux or Windows (Python standard library)."""
import hashlib
from pathlib import Path


def verify(root):
    root=Path(root).resolve();count=0;seen=set()
    for line in (root/'SHA256SUMS').read_text(encoding='utf-8').splitlines():
        expected,name=line.split('  ',1);path=(root/name).resolve()
        if not path.is_relative_to(root) or name in seen:raise ValueError('Invalid checksum path: '+name)
        seen.add(name)
        if hashlib.sha256(path.read_bytes()).hexdigest()!=expected:raise ValueError('Checksum failed: '+name)
        count+=1
    if not count:raise ValueError('Empty checksum list')
    return count


if __name__=='__main__':print('PASS:',verify(Path(__file__).parent),'release file checksums')
