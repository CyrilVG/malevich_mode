#!/usr/bin/env python3
"""Read-only WAD service; all Doom gameplay/rendering is on STM32."""
import argparse
import binascii
import struct
import threading
import time
from pathlib import Path
import serial

KEYS = {"space": 0, "Control_L": 1, "Control_R": 1, "comma": 2, "period": 3,
        "Up": 4, "Down": 5, "Left": 6, "Right": 7, "Escape": 8, "Tab": 9,
        "Return": 0, "minus": 10, "plus": 11}
PAGE = 512

def crc16(data):
    crc = 0xffff
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = (crc >> 1) ^ (0xa001 if crc & 1 else 0)
    return crc

def validate(data):
    if len(data) < 12 or data[:4] not in (b"IWAD", b"PWAD") or len(data)>16*1024*1024:
        raise ValueError("Invalid WAD")
    count,offset=struct.unpack_from("<II",data,4)
    if count>32767 or offset+16*count>len(data): raise ValueError("Invalid directory")
    for i in range(count):
        pos,size,name=struct.unpack_from("<II8s",data,offset+i*16)
        if pos+size>len(data): raise ValueError("Invalid lump")
        if name==b"FEMTOWAD":
            if size<6 or struct.unpack_from("<HH",data,pos+2)!=(120,80):
                raise ValueError("Convert WAD for 120x80 first")
            return
    raise ValueError("Not a converted femtowad file")

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--port",required=True);p.add_argument("--wad",type=Path,required=True)
    p.add_argument("--headless",action="store_true",help="Serve data only; encoder still works")
    a=p.parse_args()
    wad=a.wad.read_bytes();validate(wad)
    # Pad the final cache page, never read beyond this one page.
    wad=wad.ljust((len(wad)+PAGE-1)//PAGE*PAGE,b"\0")
    stop=threading.Event();held=set();guard=threading.Lock()
    stats={"reads":0,"polls":0,"error":""}
    def serve():
        try:
            with serial.Serial(a.port,250000,timeout=0.1,write_timeout=2) as port:
                def exact(n):
                    out=bytearray();end=time.monotonic()+1
                    while len(out)<n and time.monotonic()<end and not stop.is_set():
                        out.extend(port.read(n-len(out)))
                    return bytes(out)
                while not stop.is_set():
                    c=port.read(1)
                    if c!=b"\xa5":
                        if c: print(c.decode("ascii","replace"),end="",flush=True)
                        continue
                    req=exact(5)
                    if len(req)!=5:continue
                    op,offset=struct.unpack("<BI",req)
                    if op not in (1,2):continue
                    with guard:
                        mask=sum(1<<i for i in {KEYS[k] for k in held})
                    status=0;data=b""
                    if op==1:
                        stats["reads"]+=1
                        if offset%PAGE or offset>=len(wad):status=1;data=bytes(PAGE)
                        else:data=wad[offset:offset+PAGE]
                    else:stats["polls"]+=1
                    body=req+struct.pack("<HB",mask,status)+data
                    port.write(b"\x5a"+body+struct.pack("<H",crc16(body)))
        except Exception as e:
            stats["error"]=str(e);print("\nERROR:",e,flush=True);stop.set()
    worker=threading.Thread(target=serve,daemon=True);worker.start()
    try:
        if a.headless:
            while not stop.wait(1): print("reads",stats["reads"],"polls",stats["polls"])
        else:
            import tkinter as tk
            root=tk.Tk();root.title("Malevich DOOM — WAD server")
            label=tk.Label(root,text="Arrows = move/turn\nCtrl = fire | Space/Enter = use\nEsc = menu | Tab = map | , . = strafe",padx=20,pady=20)
            label.pack()
            info=tk.Label(root);info.pack(pady=10)
            def down(e):
                with guard:
                    if e.keysym in KEYS:held.add(e.keysym)
            def up(e):
                with guard:held.discard(e.keysym)
            def clear(e):
                with guard:held.clear()
            root.bind("<KeyPress>",down);root.bind("<KeyRelease>",up);root.bind("<FocusOut>",clear)
            def refresh():
                info.config(text=f"Read pages: {stats['reads']}  Polls: {stats['polls']}\n{stats['error']}")
                if not stop.is_set():root.after(200,refresh)
            root.after(100,refresh);root.mainloop()
    except KeyboardInterrupt:pass
    finally:stop.set();worker.join(timeout=3)

if __name__=="__main__":main()
