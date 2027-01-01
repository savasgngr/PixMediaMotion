import os,re,time,subprocess,json,xml.etree.ElementTree as ET
from pathlib import Path
from PIL import Image
import numpy as np
OUT=Path("qa-evidence");OUT.mkdir(exist_ok=True)
PACKAGE="com.pixmediamotion.editor"
results={}
def record(key,val=True):
    results[key]=val
    (OUT/"result.json").write_text(json.dumps(results,ensure_ascii=False,indent=2))
    print("QA:",key,val,flush=True)
def adb(*args,binary=False):
    return subprocess.check_output(["adb",*args],text=not binary,stderr=subprocess.STDOUT)
def snap(name):
    (OUT/(name+".png")).write_bytes(adb("exec-out","screencap","-p",binary=True))
def dump(name="current"):
    for _ in range(4):
        try:
            adb("shell","uiautomator","dump","/sdcard/pixqa.xml")
            xml=adb("exec-out","cat","/sdcard/pixqa.xml",binary=True)
            root=ET.fromstring(xml)
            (OUT/(name+".xml")).write_bytes(xml)
            return root
        except Exception: time.sleep(1)
    raise RuntimeError("Failed to read Android UI")
def label(n):return (n.get("text") or "").strip()
def norm(s):return s.casefold().strip()
def matches(r,text):
    return [n for n in r.iter("node") if norm(label(n))==norm(text) or norm(n.get("content-desc") or "")==norm(text)]
def bounds(n):return tuple(map(int,re.findall(r"\d+",n.get("bounds",""))))
def tap(n):
    l,t,r,b=bounds(n)
    assert r>l and b>t,"Invisible element"
    adb("shell","input","tap",str((l+r)//2),str((t+b)//2));time.sleep(.6)
def wait_for(text,timeout=40):
    end=time.monotonic()+timeout
    while time.monotonic()<end:
        r=dump()
        a=matches(r,text)
        if a:return a[0]
        time.sleep(.6)
    raise AssertionError("Not visible: "+text)
def click(text,timeout=40):tap(wait_for(text,timeout))
def swipe(x1,y1,x2,y2,ms=350):
    adb("shell","input","swipe",str(x1),str(y1),str(x2),str(y2),str(ms));time.sleep(.7)
def has(r,text): return bool(matches(r,text))
def screenshot_xml(name): snap(name);dump(name)
def picker(filename):
    def file_nodes(r):
        return [n for n in r.iter("node") if norm(label(n))==norm(filename)
                or norm(n.get("content-desc") or "").startswith(norm(filename)+",")]
    end=time.monotonic()+30
    while time.monotonic()<end:
        r=dump("picker")
        if any("documentsui" in (n.get("package") or "") for n in r.iter("node")):break
        time.sleep(.8)
    else: raise AssertionError("Android document picker did not open")
    # In grid mode DocumentsUI describes image tiles as filename, size, date.
    # Match only exact filename or this structured prefix, not Preview icon.
    if not file_nodes(r):
        click("Show roots",10)
        wait_for("Open from",10)
        r=dump("picker-roots")
        entries=matches(r,"Downloads")
        assert entries,"Downloads root not found"
        tap(entries[-1]) # drawer entry, not toolbar or breadcrumb
    end=time.monotonic()+35
    while time.monotonic()<end:
        r=dump()
        tiles=file_nodes(r)
        if tiles and not has(r,"Open from"):
            # Tap left-center of file tile, away from overlay preview control.
            l,t,R,b=bounds(tiles[0])
            adb("shell","input","tap",str(l+(R-l)//3),str(t+3*(b-t)//4))
            time.sleep(1.2);break
        time.sleep(.6)
    else:raise AssertionError("Document tile not selectable: "+filename)
    r=dump()
    for name in ["Open","SELECT","Select","Aç","Seç"]:
        a=matches(r,name)
        if a and "documentsui" in (a[0].get("package") or ""):
            tap(a[0]);break
def seekbar_values():
    return [n for n in dump().iter("node") if n.get("class")=="android.widget.SeekBar"]
def set_bar(index,frac):
    bars=seekbar_values()
    assert len(bars)>index,"Seekbar missing"
    l,t,r,b=bounds(bars[index])
    # Android SeekBar's native horizontal padding at mdpi.
    pad=min(16,max(2,(r-l)//15))
    x=int(l+pad+(r-l-pad*2)*frac)
    adb("shell","input","tap",str(x),str((t+b)//2));time.sleep(.4)
def input_caption():
    click("Yazı");click("+ Yeni yazı")
    field=[n for n in dump().iter("node") if n.get("class")=="android.widget.EditText"]
    assert field;tap(field[0]);adb("shell","input","text","QA59")
    # Hide keyboard if present without cancelling the dialog.
    ime=adb("shell","dumpsys","input_method")
    if "mInputShown=true" in ime or "mIsInputViewShown=true" in ime:
        adb("shell","input","keyevent","4");time.sleep(.7)
    # Caption dialog has size, start, end sliders.
    set_bar(1,3/6);set_bar(2,5/6)
    screenshot_xml("caption_config")
    click("Uygula")
    click("Yazı");wait_for("QA59");click("Kapat")
    record("caption_added")
def add_layer(video,filename,start,end):
    click("Katman");click("+ Video (sessiz)" if video else "+ Fotoğraf")
    picker(filename);wait_for("Katman ayarı",45)
    set_bar(0,start/6);set_bar(1,end/6)
    if video:
        click("Başlangıç / bitiş animasyonu")
        set_bar(3,.25)  # endpoint x -0.5, from default +0.5
    click("Yok")
    click("Yeşil ekran" if video else "Daire")
    screenshot_xml("video_layer_config" if video else "photo_layer_config")
    click("Uygula")
    click("Katman");wait_for("Video 2" if video else "Fotoğraf 1",15);click("Kapat")
    record("video_layer_added" if video else "photo_layer_added")
def export(name):
    click("MP4 kaydet");wait_for("MP4 dışa aktar")
    click("Oluştur");wait_for("Video hazır",180)
    screenshot_xml(name+"_export_preview")
    # Actual private cache export from the tested debuggable APK; no fixture escapes the emulator except output evidence.
    files=adb("shell","run-as",PACKAGE,"ls","-t","cache").splitlines()
    n=next((n.strip() for n in files if re.fullmatch(r"edited.*\.mp4",n.strip())),None)
    assert n,"No rendered cache MP4 found"
    p=OUT/(name+".mp4")
    p.write_bytes(adb("exec-out","run-as",PACKAGE,"cat","cache/"+n,binary=True))
    assert p.stat().st_size>1000
    click("Kapat")
    return p
def frame(p,t):
    buf=subprocess.check_output(["ffmpeg","-v","error","-ss",str(t),"-i",str(p),"-frames:v","1","-vf","scale=320:180","-f","rawvideo","-pix_fmt","rgb24","-"])
    assert len(buf)==320*180*3
    return np.frombuffer(buf,dtype=np.uint8).reshape(180,320,3)
def draft_state(name):
    files=adb("shell","run-as",PACKAGE,"ls","shared_prefs").splitlines()
    for n in files:
        n=n.strip()
        if not n.endswith(".xml"):continue
        raw=adb("exec-out","run-as",PACKAGE,"cat","shared_prefs/"+n,binary=True)
        rt=ET.fromstring(raw)
        for item in rt.findall("string"):
            if item.get("name")=="draft":
                d=json.loads(item.text)
                (OUT/(name+".json")).write_text(json.dumps(d,ensure_ascii=False,indent=2))
                return d
    raise AssertionError("Draft not present")
def assert_config(d):
    assert len(d["src"])==1 and len(d["parts"])==1
    assert len(d["texts"])==1 and d["texts"][0]["text"]=="QA59"
    assert len(d["layers"])==2, f"Saved layer count {len(d['layers'])}"
    photo,video=d["layers"]
    assert photo["mask"]==1 and not photo["video"]
    assert video["mask"]==2 and video["video"] and video["animate"]
    assert abs(video["endX"]-video["x"])>.5
    assert abs(photo["start"]-1000)<350 and abs(photo["end"]-3000)<350
    assert abs(video["start"]-1000)<350 and abs(video["end"]-4000)<350
def core(d):
    return {k:d[k] for k in ["src","len","parts","texts","layers","transition","transitionMs"]}
def check_restored_dialogs():
    for _ in range(5):
        click("Katman")
        rr=dump()
        okay=has(rr,"Fotoğraf 1") and has(rr,"Video 2")
        if okay:screenshot_xml("restored_layers")
        click("Kapat")
        if okay:break
        time.sleep(1)
    else:raise AssertionError("Restored overlay list incomplete")
    click("Yazı");wait_for("QA59");click("Kapat")
def inspect_export(p):
    meta=json.loads(subprocess.check_output(["ffprobe","-v","error","-show_entries","format=duration:stream=width,height,codec_name","-of","json",str(p)]))
    record("export_meta",meta)
    assert 5.7<float(meta["format"]["duration"])<6.3
    vals=[]
    for t in [.5,1.5,2.5,3.5,4.5,5.5]:
        # Do not use the overly strict downsampled white threshold from V0.4.7.
        f=frame(p,t);R,G,B=f[:,:,0].astype(int),f[:,:,1].astype(int),f[:,:,2].astype(int)
        yellow=(R>170)&(G>150)&(B<100);cyan=(G>140)&(B>140)&(R<120)
        green=(G>120)&(G>R*1.35)&(G>B*1.35)
        white=(R>170)&(G>170)&(B>170)&((np.maximum.reduce([R,G,B])-np.minimum.reduce([R,G,B]))<60)
        ys,xs=np.where(cyan)
        vals.append({"time":t,"yellow":int(yellow.sum()),"cyan":int(cyan.sum()),"cyan_x":float(xs.mean()) if len(xs) else None,"green":int(green.sum()),"near_white":int(white.sum())})
        Image.fromarray(f).save(OUT/f"restored_{t}.png")
    record("export_frames",vals)
    assert vals[0]["yellow"]<50 and vals[1]["yellow"]>100
    assert vals[3]["cyan"]>100 and vals[4]["cyan"]<50
    assert max(v["green"] for v in vals)<100,"Chroma green background still present"
    assert vals[4]["near_white"]>5,"Caption absent at 4.5s"
    pos=[v["cyan_x"] for v in vals[1:4] if v["cyan"]>100]
    assert len(pos)>=2 and pos[0]-pos[-1]>15,"Animated inset does not move left"
    record("restored_export_layers_masks_animation")
def main():
    adb("shell","wm","size","720x1280");adb("shell","wm","density","160")
    adb("shell","settings","put","system","accelerometer_rotation","0")
    adb("shell","settings","put","system","user_rotation","0")
    adb("shell","mkdir","-p","/sdcard/Download")
    for n in ["PM_BASE_59.mp4","PM_STILL_59.png","PM_INSET_59.mp4"]:
        adb("push","fixtures/"+n,"/sdcard/Download/"+n)
        adb("shell","am","broadcast","-a","android.intent.action.MEDIA_SCANNER_SCAN_FILE","-d","file:///sdcard/Download/"+n)
    adb("shell","am","start","-n",PACKAGE+"/.MainActivity")
    wait_for("Video",30);screenshot_xml("home")
    click("Video");picker("PM_BASE_59.mp4");wait_for("MP4 kaydet",40)
    time.sleep(3);record("base_imported")
    add_layer(False,"PM_STILL_59.png",1,3)
    add_layer(True,"PM_INSET_59.mp4",1,4)
    input_caption()
    time.sleep(17)
    before=draft_state("autosaved");assert_config(before);record("autosave")
    click("Proje");time.sleep(1);before=draft_state("saved");assert_config(before);record("manual_save")
    adb("reboot");adb("wait-for-device")
    deadline=time.monotonic()+150
    while time.monotonic()<deadline:
        if adb("shell","getprop","sys.boot_completed").strip()=="1":break
        time.sleep(3)
    else:raise AssertionError("Emulator reboot timeout")
    adb("shell","input","keyevent","82")
    adb("shell","am","start","-n",PACKAGE+"/.MainActivity")
    click("Son video projesini aç",30);wait_for("MP4 kaydet",35);time.sleep(4)
    check_restored_dialogs();click("Proje");time.sleep(1)
    restored=draft_state("restored");assert_config(restored)
    assert core(restored)==core(before),"Draft configuration changed on reboot"
    record("reboot_restore_config")
    # Save a restored export, but still preserve its evidence if pixel assertions fail.
    p=export("restored_export")
    record("mp4_export_created")
    export_error=None
    try:inspect_export(p)
    except Exception as e:export_error=str(e);record("export_assertion",export_error)
    # Stress the asynchronous restore: reopen and immediately back out.
    click("⌂ Ana sayfa");wait_for("Son video projesini aç")
    for i in range(3):
        n=wait_for("Son video projesini aç");l,t,r,b=bounds(n)
        adb("shell",f"input tap {(l+r)//2} {(t+b)//2}; input keyevent 4")
        time.sleep(1.0)
        # If editor is still open, use the actual home button.
        rt=dump("quick_back")
        if has(rt,"⌂ Ana sayfa"):click("⌂ Ana sayfa")
        else:
            if not has(rt,"Son video projesini aç"):
                adb("shell","am","start","-n",PACKAGE+"/.MainActivity")
        wait_for("Son video projesini aç",20)
        after=draft_state("quick_back_"+str(i))
        record("quick_back_"+str(i)+"_layers",len(after.get("layers",[])))
        assert core(after)==core(before),"Draft layers/settings lost after quick reopen/back"
    record("rapid_reopen_persistence")
    if export_error:raise AssertionError(export_error)
    record("complete")
try:
    main()
except Exception as e:
    record("failure",str(e))
    try:screenshot_xml("failure")
    except Exception:pass
    raise
