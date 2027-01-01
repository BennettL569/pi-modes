"""Disable this installation while retaining session history and later user settings."""
import datetime, os, shutil
from install import a,extension,launcher,settings,footer,read,write

def uninstall():
    os.umask(0o077)
    if not (extension/'.pi-modes-managed').is_file():raise SystemExit('No managed Pi Modes installation found.')
    backups=a.parent/'backups'
    baseline=next((x for x in sorted(backups.glob('pi-modes-install-*')) if not (x/'pi-modes').exists() and (x/'settings.json').is_file()),None)
    if not baseline:raise SystemExit('Could not locate original installation backup')
    save=backups/('pi-modes-uninstall-'+datetime.datetime.now().strftime('%Y%m%d-%H%M%S-%f'))
    save.mkdir()
    for f in (settings,footer):shutil.copy2(f,save/f.name)
    s=read(settings);h=read(footer);original=read(baseline/'footer.json')
    if s.get('defaultThinkingLevel')=='high' and 'defaultThinkingLevel' not in read(baseline/'settings.json'):
        del s['defaultThinkingLevel']
    h['lines']=[r for r in h['lines'] if r!=[['status:pi-modes']]]
    remove={'ultracode','pi-persistent'}-set(original.get('excludeStatuses',[]))
    h['excludeStatuses']=[v for v in h.get('excludeStatuses',[]) if v not in remove]
    if not h['excludeStatuses'] and 'excludeStatuses' not in original:del h['excludeStatuses']
    for config,obj in [(settings,s),(footer,h)]:
        old=baseline/config.name
        if obj==read(old):shutil.copy2(old,config)
        else:write(config,obj)
    extension.rename(save/'pi-modes')
    if launcher.is_file() and 'Keep the real Pi TUI' in launcher.read_text():launcher.rename(save/launcher.name)
    print('Disabled Pi Modes. Saved the previous files in',save)

if __name__=='__main__':uninstall()
