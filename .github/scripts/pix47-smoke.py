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
    assert field;tap(field[0]);adb("shell","input","text","QA47")
    # Hide keyboard if present without cancelling the dialog.
    ime=adb("shell","dumpsys","input_method")
    if "mInputShown=true" in ime or "mIsInputViewShown=true" in ime:
        adb("shell","input","keyevent","4");time.sleep(.7)
    # Caption dialog has size, start, end sliders.
    set_bar(1,3/6);set_bar(2,5/6)
    screenshot_xml("caption_config")
    click("Uygula")
    click("Yazı");wait_for("QA47");click("Kapat")
    record("caption_added")
def add_layer(video,filename,start,end):
    click("Katman");click("+ Video (sessiz)" if video else "+ Fotoğraf")
    picker(filename);wait_for("Katman ayarı",45)
    set_bar(0,start/6);set_bar(1,end/6)
    screenshot_xml("video_layer_config" if video else "photo_layer_config")
    click("Uygula")
    click("Katman")
    wait_for("Video 2" if video else "Fotoğraf 1",15);click("Kapat")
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
def inspect_normal(p):
    vals=[]
    for t in [.5,1.5,2.5,3.5,4.5,5.5]:
        f=frame(p,t);r,g,b=f[:,:,0].astype(int),f[:,:,1].astype(int),f[:,:,2].astype(int)
        vals.append({"time":t,"yellow":int(((r>170)&(g>150)&(b<100)).sum()),"cyan":int(((g>150)&(b>150)&(r<100)).sum()),"white":int(((r>220)&(g>220)&(b>220)).sum())})
        Image.fromarray(f).save(OUT/f"normal_{t}.png")
    record("normal_frame_measurements",vals)
    assert vals[0]["yellow"]<50 and vals[1]["yellow"]>250,"Still image not timed in rendered video"
    assert vals[0]["cyan"]<50 and vals[3]["cyan"]>250,"Inset not timed in rendered video"
    assert vals[0]["white"]<50 and vals[4]["white"]>30,"Caption not found in rendered video"
    record("normal_export_layers")
def grayscale():
    click("Ayar");wait_for("Parça 1 ayarları")
    # Scroll the actual settings dialog until the filter spinner is visible.
    for _ in range(5):
        r=dump()
        if has(r,"Normal"):break
        scroll=[n for n in r.iter("node") if n.get("scrollable")=="true"]
        if scroll:
            l,t,rr,b=bounds(scroll[0]);swipe((l+rr)//2,b-30,(l+rr)//2,t+30)
        else:swipe(350,950,350,400)
    click("Normal",10);click("Siyah beyaz");click("Uygula")
    p=export("grayscale")
    f=frame(p,.5)
    # Base red should be gray away from every overlay.
    rgb=f[15:50,15:80].astype(int)
    spread=float((rgb.max(axis=2)-rgb.min(axis=2)).mean())
    record("grayscale_mean_channel_spread",spread)
    assert spread<12,"Grayscale not applied to base"
    record("grayscale_export")
def main():
    adb("shell","wm","size","720x1280");adb("shell","wm","density","160")
    adb("shell","settings","put","system","accelerometer_rotation","0")
    adb("shell","settings","put","system","user_rotation","0")
    adb("shell","mkdir","-p","/sdcard/Download")
    for n in ["PM_BASE_47.mp4","PM_STILL_47.png","PM_INSET_47.mp4"]:
        adb("push","fixtures/"+n,"/sdcard/Download/"+n)
        adb("shell","am","broadcast","-a","android.intent.action.MEDIA_SCANNER_SCAN_FILE","-d","file:///sdcard/Download/"+n)
    adb("shell","am","start","-n",PACKAGE+"/.MainActivity")
    wait_for("Video",30);screenshot_xml("home")
    click("Video");picker("PM_BASE_47.mp4");wait_for("MP4 kaydet",40)
    time.sleep(3);screenshot_xml("video_editor")
    record("base_imported")
    add_layer(False,"PM_STILL_47.png",1,3)
    add_layer(True,"PM_INSET_47.mp4",2,4)
    input_caption()
    p=export("normal");inspect_normal(p)
    grayscale()
    record("complete")
try:
    main()
except Exception as e:
    record("failure",str(e))
    try:screenshot_xml("failure")
    except Exception:pass
    raise
