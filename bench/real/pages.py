"""Compare rendered CLI rows with the packed index at actual page boundaries."""
import struct, subprocess, sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from bloodindex import Index
binary,*indexes=sys.argv[1:]
for index in indexes:
    ix=Index(index)
    start=ix.off_site_idx+ix.n_sites*4
    magic,count,problems=struct.unpack_from('<4sII',ix._mm,start)
    assert magic==b'MOD2' and count>0
    assert not ix.verify_layout() and not ix.csr_checks()
    offset=0
    checked=0
    while offset<count:
        text=subprocess.check_output([binary,'graph','--index',index,'--cursor',str(offset)],text=True)
        header,*rows=text.splitlines()
        assert rows and len(text.encode())<=4096
        for row in rows:
            a,b=struct.unpack_from('<II',ix._mm,start+12+8*offset)
            assert row==ix.file_path(a)+'\t'+ix.file_path(b)
            offset+=1
        expected=f'total={count}'+(f' cursor={offset}' if offset<count else '')
        assert header==expected
        checked+=len(rows)
    print(Path(index).name,checked,'rows verified',flush=True)
    ix.close()
