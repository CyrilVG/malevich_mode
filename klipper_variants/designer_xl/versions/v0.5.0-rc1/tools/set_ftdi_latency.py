#!/usr/bin/env python3
"""Set FTDI latency_timer to 1ms for a VERIFIED printer by-id device. Must be run as root.
No flash, Klipper config, or MCU changes. Does not persist across USB reconnect.
"""
import argparse
from pathlib import Path
import os

p=argparse.ArgumentParser(description=__doc__)
p.add_argument('--device',default='/dev/serial/by-id/usb-FTDI_FT232R_USB_UART_A9WERABX-if00-port0')
p.add_argument('--value',type=int,default=1)
a=p.parse_args()
path=Path(a.device)
resolved=Path(os.path.realpath(path))
if not resolved.name.startswith('ttyUSB') or not path.exists():
    p.error('Expected a live /dev/serial/by-id/ FTDI ttyUSB device; got '+str(resolved))
if not 1<=a.value<=16:p.error('value must be 1..16')
file=Path('/sys/bus/usb-serial/devices')/resolved.name/'latency_timer'
if not file.exists():p.error('latency_timer not present: '+str(file))
print('Device:',path,'->',resolved)
print('Before:',file.read_text().strip(),'ms')
try:file.write_text(str(a.value))
except PermissionError:p.error('Run with sudo; failed to change latency_timer')
print('After:',file.read_text().strip(),'ms')
