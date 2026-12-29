#!/usr/bin/env python3
"""Read-only static archive/content/ELF gate; never installs or executes package payloads."""
import argparse, collections, hashlib, json, pathlib, re, subprocess, tarfile, tempfile

DEPS = {'bzip2','expat','gdbm','libffi','libnsl','libxcrypt','openssl-3','zlib','tzdata','mpdecimal','zstd'}
MARKER_SHA256 = 'c07b94bf7dcbe7be5ba0cee29971a005a5be65002cbfb59c5a8f661fa92aa82f'
META = {'.PKGINFO','.BUILDINFO','.MTREE','.INSTALL'}
REQUIRED = {'usr/bin/python','usr/bin/python3','usr/bin/python3.14','usr/bin/python-config',
 'usr/bin/python3-config','usr/bin/idle','usr/bin/pydoc','usr/lib/libpython3.14.so',
 'usr/lib/libpython3.14.so.1.0','usr/lib/pkgconfig/python3.pc','usr/lib/pkgconfig/python3-embed.pc',
 'usr/lib/python3.14/EXTERNALLY-MANAGED','usr/include/python3.14/Python.h'}
TEST_ROOT = 'usr/lib/python3.14/test'
IDLE_ROOT = 'usr/lib/python3.14/idlelib/idle_test'
LIBPYTHON = 'usr/lib/libpython3.14.so.1.0'

def need(condition, reason):
    if not condition: raise ValueError(reason)
def package_info(blob):
    fields = collections.defaultdict(list)
    for line in blob.decode().splitlines():
        if line.startswith('#') or ' = ' not in line: continue
        key,value=line.split(' = ',1)
        fields[key].append(value)
    return dict(fields)
def elf_data(path, name):
    s=subprocess.check_output(['readelf','-dW',str(path)],text=True)
    data={'needed':sorted(re.findall(r'\(NEEDED\).*?\[(.*?)\]',s)),
          'soname':re.findall(r'\(SONAME\).*?\[(.*?)\]',s),
          'rpath':re.findall(r'\((?:RPATH|RUNPATH)\).*?\[(.*?)\]',s)}
    if name==LIBPYTHON:
        exports=subprocess.check_output(['nm','-D','--defined-only',str(path)],text=True)
        data['exports']=sorted({line.split()[-1].split('@')[0] for line in exports.splitlines() if line.strip()})
    return data
def archive(path):
    records={};metadata=None;elf={}
    with tempfile.TemporaryDirectory(prefix='python-qa-elf-') as td:
        with subprocess.Popen(['zstd','-qdc','--',str(path)],stdout=subprocess.PIPE) as proc:
            with tarfile.open(fileobj=proc.stdout,mode='r|') as t:
                for m in t:
                    n=m.name.removeprefix('./').rstrip('/')
                    if n in ('','.') and m.isdir():continue
                    p=pathlib.PurePosixPath(n)
                    need(n and not p.is_absolute() and '..' not in p.parts,n)
                    need(n not in records,f'duplicate {n}')
                    typ='file' if m.isfile() else 'directory' if m.isdir() else 'symlink' if m.issym() else 'hardlink' if m.islnk() else 'other'
                    need(typ!='other',f'unexpected member type {n}')
                    rec={'kind':typ,'mode':oct(m.mode),'uid':m.uid,'gid':m.gid,'size':m.size}
                    if typ in ('symlink','hardlink'):rec['link']=m.linkname
                    if m.isfile():
                        f=t.extractfile(m); first=f.read(4); h=hashlib.sha256(first)
                        if first==b'\x7fELF':
                            # Never reconstruct archive paths or execute the file.
                            op=pathlib.Path(td)/str(len(elf));o=op.open('wb');o.write(first)
                        else: op=o=None
                        chunks=[first] if n=='.PKGINFO' else None
                        while chunk:=f.read(1024*1024):
                            h.update(chunk)
                            if o:o.write(chunk)
                            if chunks is not None:chunks.append(chunk)
                        if o:
                            o.close();elf[n]=elf_data(op,n)
                        if chunks is not None:metadata=package_info(b''.join(chunks))
                        rec['sha256']=h.hexdigest()
                    records[n]=rec
            proc.stdout.read();need(proc.wait()==0,'zstd decode')
    need(metadata is not None,'missing PKGINFO')
    payload={k:v for k,v in records.items() if k not in META}
    return {'path':str(path),'sha256':hashlib.file_digest(open(path,'rb'),'sha256').hexdigest(),
      'metadata':metadata,'counts':dict(collections.Counter(v['kind'] for v in payload.values())),
      'payload':payload,'elf':elf}
def below(name,root):return name==root or name.startswith(root+'/')
def validate_pair(runtime, tests, version):
    p=runtime['metadata'];q=tests['metadata']
    need(p['pkgver']==[version] and q['pkgver']==[version],'version')
    need(p['pkgname']==['python'] and q['pkgname']==['python-tests'],'names')
    need(p['arch']==['x86_64'] and q['arch']==['x86_64'],'architecture')
    need(set(p['depend'])==DEPS,'runtime deps')
    need(set(p['provides'])=={'python3','python-externally-managed'},'provides')
    need(set(p['replaces'])=={'python3','python-externally-managed'},'replaces')
    need('conflict' not in p,'unexpected conflicts')
    need(set(q['depend'])=={'python'},'split tests deps')
    need(set(p['optdepend'])=={'python-setuptools: for building Python packages using tooling that is usually bundled with Python','python-pip: for installing Python packages using tooling that is usually bundled with Python','python-pipx: for installing Python software not packaged on Arch Linux','sqlite: for a default database integration','xz: for lzma','tk: for tkinter'},'optional deps')
    a=runtime['payload'];b=tests['payload']
    need(REQUIRED<=a.keys(),'missing required paths '+str(REQUIRED-a.keys()))
    need(a['usr/lib/python3.14/EXTERNALLY-MANAGED']['sha256']==MARKER_SHA256,'PEP668 marker')
    need(not any(below(x,TEST_ROOT) or below(x,IDLE_ROOT) for x in a),'tests leaked into runtime')
    need(not any(v['kind']!='directory' and x in a for x,v in b.items()),'split package file collision')
    need(all(v['kind']=='directory' or below(x,TEST_ROOT) for x,v in b.items()),'unexpected tests payload')
    need(any(x.startswith(TEST_ROOT+'/') and v['kind']=='file' for x,v in b.items()),'empty tests')
    need(runtime['elf'][LIBPYTHON]['soname']==['libpython3.14.so.1.0'],'libpython SONAME')
    return {'runtime_dep_count':len(p['depend']),'required_paths':len(REQUIRED),'split':'PASS'}
def compare(base,candidate):
    a=base['payload'];b=candidate['payload']
    lost=sorted(set(base['elf'][LIBPYTHON]['exports'])-set(candidate['elf'][LIBPYTHON]['exports']))
    delta={n:{'old':base['elf'][n]['needed'],'new':candidate['elf'][n]['needed']} for n in base['elf'].keys()&candidate['elf'].keys() if base['elf'][n]['needed']!=candidate['elf'][n]['needed']}
    extra_elf=sorted(set(candidate['elf'])-set(base['elf']))
    missing_elf=sorted(set(base['elf'])-set(candidate['elf']))
    return {'path_only_baseline':sorted(a.keys()-b.keys()),'path_only_candidate':sorted(b.keys()-a.keys()),
            'libpython_removed_exports':lost,'DT_NEEDED_changes':delta,'new_ELF':extra_elf,'missing_ELF':missing_elf,
            'requires_manual_review':bool(delta or extra_elf or missing_elf)}
def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('official_runtime',type=pathlib.Path);parser.add_argument('official_tests',type=pathlib.Path)
    parser.add_argument('--candidate-runtime',type=pathlib.Path);parser.add_argument('--candidate-tests',type=pathlib.Path)
    args=parser.parse_args()
    base=archive(args.official_runtime);tests=archive(args.official_tests)
    verdict=validate_pair(base,tests,'3.14.10-1')
    report={'baseline':{'runtime':base,'tests':tests,'gate':verdict},'candidate':'NOT BUILT; NOT TESTED'}
    if args.candidate_runtime or args.candidate_tests:
        need(args.candidate_runtime and args.candidate_tests,'both candidate archives required')
        ca=archive(args.candidate_runtime);ct=archive(args.candidate_tests)
        result=validate_pair(ca,ct,'3.14.11-1');diff=compare(base,ca)
        need(not diff['libpython_removed_exports'],'removed libpython dynamic exports')
        report['candidate']={'runtime':ca,'tests':ct,'gate':result,'diff':diff,
          'qualified_for_install':False,'remaining':'real runtime ABI, dependency resolver and rollback rehearsal in isolated Arch are mandatory'}
    print(json.dumps(report,indent=2,sort_keys=True))
if __name__=='__main__':main()
