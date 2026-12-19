import hashlib, json, os, sqlite3, subprocess, time, traceback
from pathlib import Path
from pywinauto import Desktop, keyboard
import win32clipboard

temp=Path(os.environ['RUNNER_TEMP'])
folder=temp/'YDL 压制验收'
home=temp/'v110-NSIS'
source=folder/'源视频.mp4'
existing=folder/'原有文件.mp4'
db=Path(os.environ['APPDATA'])/'com.imsyy.yt-dlp-gui'/'app.db'
fixture_url='https://example.invalid/windows-smoke'
exe=home/'yt-dlp-gui.exe'
desktop=Desktop(backend='uia')
app=None
win=None

def run(*args, **kw):
    return subprocess.run([str(a) for a in args], timeout=120, check=True, **kw)

def wait(fn, what, timeout=24):
    until=time.monotonic()+timeout
    last=None
    while time.monotonic()<until:
        try:
            result=fn()
            if result:
                return result
        except Exception as err:
            last=err
        time.sleep(.15)
    raise RuntimeError(f'Timed out: {what}') from last

def checksum(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def control(label, kinds=None, timeout=24):
    def find():
        matches=[x for x in win.descendants()
            if x.element_info.name.strip()==label and (kinds is None or x.element_info.control_type in kinds)
            and x.is_enabled()]
        if matches:
            return next((x for x in matches if not x.element_info.element.CurrentIsOffscreen),matches[0])
    return wait(find,label,timeout)

def show(label):
    return control(label)

def action(label, kinds=None):
    x=control(label,kinds)
    try:
        x.iface_scroll_item.ScrollIntoView()
    except Exception:
        pass
    try:
        x.iface_invoke.Invoke()
    except Exception:
        x.click_input()

def field(label,value):
    x=control(label,{'Edit'})
    try:
        x.iface_scroll_item.ScrollIntoView()
    except Exception:
        pass
    expected=str(value)
    x.set_focus()
    wait(lambda: x.element_info.element.CurrentHasKeyboardFocus, 'edit focus')
    try:
        x.iface_value.SetValue(expected)
        wait(lambda: x.get_value()==expected, 'accessibility value accepted', 2)
        return
    except Exception:
        pass
    # Use the real focused field and paste Unicode paths without per-character key injection.
    x.set_focus()
    wait(lambda: x.element_info.element.CurrentHasKeyboardFocus, 'paste focus')
    if expected:
        win32clipboard.OpenClipboard()
        try:
            win32clipboard.EmptyClipboard()
            win32clipboard.SetClipboardText(expected, win32clipboard.CF_UNICODETEXT)
        finally:
            win32clipboard.CloseClipboard()
        keyboard.send_keys('^a^v',pause=.08)
    else:
        keyboard.send_keys('^a{BACKSPACE}',pause=.08)
    try:
        wait(lambda: x.get_value()==expected, 'input value accepted')
    except Exception:
        print('Edit value readback:', repr(x.get_value()), 'expected', repr(expected), flush=True)
        raise

def boot(version):
    global app,win
    app=subprocess.Popen([str(exe)],cwd=str(home))
    win=desktop.window(title='YDL GUI',process=app.pid).wait('visible ready',timeout=55)
    try: win.maximize(); win.set_focus()
    except Exception: pass
    show('v'+version)
    wait(db.is_file,'real app database')

def shut():
    if app and app.poll() is None:
        subprocess.run(['taskkill.exe','/PID',str(app.pid),'/T','/F'],capture_output=True,timeout=30)
        app.wait(timeout=20)

def sql(query, args=()):
    with sqlite3.connect(db,timeout=3) as con:
        return con.execute(query,args).fetchall()

def seed():
    with sqlite3.connect(db) as con:
        now=int(time.time()*1000)
        for aid,status in [('smoke-completed','completed'),('smoke-failed','error')]:
            con.execute('insert into tasks(id,url,title,status,output_file,created_at,params_json) values(?,?,?,?,?,?,?)',
                        (aid,fixture_url,aid,status,str(existing),now,'{}'))
        con.execute('insert into parse_history(url,title,accessed_at) values(?,?,?)',(fixture_url,'smoke-history',now))
        con.execute('insert into tool_task_states(tool_id,run_id,status,url,started_at,updated_at) values(?,?,?,?,?,?)',
                    ('compress','fixture','completed',str(source),now,now))
def tasks():
    return dict(sql("select id,status from tasks where id like 'smoke-%'"))
def state():
    return (sql("select run_id,status,error from tool_task_states where tool_id='compress'") or [(None,None,None)])[0]
def stage():
    return list(folder.glob('.yt-dlp-compress-*'))
def fresh(output):
    prior=state()[0]
    field('Select or enter output file path...',output)
    action('Start Compression',{'Button'})
    return wait(lambda: state()[0]!=prior and state(), 'new compression task')
def terminal(rid,wanted):
    def get():
        out=state()
        if out[0]==rid and out[1]!='running':
            assert out[1]==wanted,out
            return out
    return wait(get,'state '+wanted,35)

try:
    folder.mkdir(exist_ok=True)
    run('ffmpeg.exe','-v','error','-y','-f','lavfi','-i','testsrc2=size=640x360:rate=30','-f','lavfi','-i','sine=frequency=1000:sample_rate=48000','-t','12','-c:v','libx264','-pix_fmt','yuv420p','-c:a','aac',source)
    existing.write_bytes(b'preserve this prior download')
    existing_hash=checksum(existing)
    source_hash=checksum(source)
    old=Path(os.environ['YDL_OLD_INSTALLER'])
    assert checksum(old)=='becd862a016874eed91a323604baef7a27affce504822e715c04b8d7f7580b36'
    run(old,'/S','/D='+str(home))
    boot('1.0.1')
    print('Official app launched',flush=True)
    shut()
    seed()
    candidate=Path(os.environ['YDL_CANDIDATE_INSTALLER'])
    assert checksum(candidate)=='8929f87e52f10c6677c9e55c14ce5248b5f02a6570029aca8677a500b5bc29a7'
    run(candidate,'/S','/D='+str(home))
    boot('1.1.0')
    assert sql('PRAGMA integrity_check')==[('ok',)]
    assert tasks()=={'smoke-completed':'completed','smoke-failed':'error'}
    assert sql("select title from parse_history where url=?",(fixture_url,))==[('smoke-history',)]
    assert checksum(existing)==existing_hash
    print('NSIS in-place install retained SQLite history, tasks and files',flush=True)
    action('Downloads')
    action('Clear Failed',{'Button'})
    action('Clear',{'Button'})
    wait(lambda:tasks()=={'smoke-completed':'completed'},'failed row removed, completed retained')
    assert checksum(existing)==existing_hash
    print('Clear Failed preserved previous file',flush=True)
    action('Tools',{'Button'})
    action('Video Compress')
    wait(lambda: any(c.element_info.control_type == 'Edit' and getattr(c,'get_value',lambda:None)() == str(source) for c in win.descendants()), 'seeded source restored')
    task=fresh(existing)
    assert 'err_compress_output_exists' in terminal(task[0],'failed')[2]
    assert checksum(existing)==existing_hash and not stage()
    print('Preexisting destination preserved',flush=True)
    action('Advanced Settings')
    field('e.g. -g 250 -bf 2','-vf realtime')
    late=folder/'中途占用.mp4'
    task=fresh(late)
    wait(stage,'encode staging file')
    with late.open('xb') as f: f.write(b'concurrent writer')
    late_hash=checksum(late)
    assert 'err_compress_output_exists' in terminal(task[0],'failed')[2]
    wait(lambda:not stage(),'late-collision cleanup')
    assert checksum(late)==late_hash
    print('Concurrent destination preserved',flush=True)
    cancelled=folder/'已取消.mp4'
    task=fresh(cancelled)
    wait(stage,'cancellation staging file')
    action('Stop task',{'Button'})
    terminal(task[0],'cancelled')
    wait(lambda:not stage(),'cancel cleanup')
    assert not cancelled.exists()
    print('Cancelled job left no output or temp file',flush=True)
    field('e.g. -g 250 -bf 2','')
    result=folder/'新导出.mp4'
    task=fresh(result)
    terminal(task[0],'completed')
    show('Compression Complete')
    metadata=json.loads(run('ffprobe.exe','-v','error','-show_entries','stream=codec_type','-of','json',result,capture_output=True).stdout)
    assert sorted(x['codec_type'] for x in metadata['streams'])==['audio','video']
    run('ffmpeg.exe','-v','error','-xerror','-i',result,'-f','null','NUL')
    assert checksum(source)==source_hash and checksum(existing)==existing_hash and not stage()
    print('New audio/video output decoded and sources preserved',flush=True)
except Exception:
    if win:
        try:
            print('Visible app controls:',[(c.element_info.control_type,c.element_info.name) for c in win.descendants() if c.element_info.name][:160])
        except Exception: traceback.print_exc()
    raise
finally:
    shut()
