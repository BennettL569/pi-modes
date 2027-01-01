"""Install locally without changing other packages. Re-run to update this managed copy."""
import argparse, datetime, json, os, shutil, tempfile
from pathlib import Path
from build import ROOT,build

os.umask(0o077)
a=Path.home()/'.pi/agent'
extension=a/'extensions/pi-modes'
launcher=Path.home()/'.local/bin/pi-bg'
settings=a/'settings.json'
footer=a/'footer.json'
def read(p):return json.loads(p.read_text())
def write(p,obj):
    tmp=p.with_name('.'+p.name+'.pi-modes.tmp')
    with tmp.open('x') as f:json.dump(obj,f,ensure_ascii=False,indent=2);f.write('\n')
    tmp.chmod(p.stat().st_mode & 0o777)
    tmp.replace(p)

def install(cache):
    current=read(settings)
    hud=read(footer)
    if any('pi-ultracode' in str(p) or 'pi-persistent' in str(p) for p in current.get('packages',[])):
        raise SystemExit('A standalone engine is already installed. Resolve duplicate registrations before installation.')
    if extension.exists() and not (extension/'.pi-modes-managed').is_file():raise SystemExit('Unmanaged extension already present')
    if launcher.exists() and 'Keep the real Pi TUI' not in launcher.read_text():raise SystemExit('Unmanaged launcher already present')
    target=a.parent/'backups'/('pi-modes-install-'+datetime.datetime.now().strftime('%Y%m%d-%H%M%S-%f'))
    with tempfile.TemporaryDirectory(dir=a) as tmp:
        stage=Path(tmp)/'pi-modes'
        build(stage,cache or Path(tmp))
        (stage/'.pi-modes-managed').write_text('Pi Modes 1.0\n')
        target.mkdir(parents=True)
        for f in (settings,footer,launcher):
            if f.exists():shutil.copy2(f,target/f.name)
        print('Backup',target)
        if current.get('defaultThinkingLevel') is None:current['defaultThinkingLevel']='high'
        key='status:pi-modes'
        if not any(key in col for row in hud['lines'] for col in row):
            idx=next((i for i,row in enumerate(hud['lines']) if any('status:*' in col for col in row)),len(hud['lines']))
            hud['lines'].insert(idx,[[key]])
        excluded=hud.setdefault('excludeStatuses',[])
        for name in ('ultracode','pi-persistent'):
            if name not in excluded:excluded.append(name)
        (a/'extensions').mkdir(exist_ok=True)
        launcher.parent.mkdir(exist_ok=True,parents=True)
        if extension.exists():extension.rename(target/'pi-modes')
        stage.rename(extension)
        shutil.copy2(ROOT/'scripts/pi-bg',launcher)
        launcher.chmod(0o700)
        write(settings,current)
        write(footer,hud)
        print('Installed',extension,launcher)

if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('--cache',type=Path)
    install(p.parse_args().cache)
