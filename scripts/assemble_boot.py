#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Assemble boot folder and a reproducible sparse card image; never flash media."""
import hashlib, json, pathlib, shutil
from fetch import ROOT, firmware, FIRMWARE_TAG, FIRMWARE_COMMIT
from image import MAX_IMAGE, validate, control_record, fat_image, role_record

def refuse_host_role(image_path=None):
    """R1: the factory image is confirmed slot A, and a host-role image never confirms; refuse it here.
    The role comes from the record `make` writes beside the packed runtime, and that record must
    name these exact bytes, so a failed or overlapping rebuild cannot vouch for an older image.
    Returns the image bytes that were checked; assemble exactly those."""
    image_path=pathlib.Path(image_path or ROOT/'build/runtime.ski');record_path=image_path.with_suffix('.role')
    image=image_path.read_bytes()
    try: record=record_path.read_bytes()
    except FileNotFoundError: raise SystemExit('refusing to assemble a card image: %s is missing; rebuild the runtime with make'%record_path.name)
    role=dict(line.partition('=')[::2] for line in record.decode('ascii','replace').splitlines()).get('role','?')
    if role!='device': raise SystemExit('refusing to assemble a card image from a USB_ROLE=%s runtime: send a host image from a device-role kernel as a trial instead'%role)
    if record!=role_record(image,'device'): raise SystemExit('refusing to assemble a card image: %s does not describe the current %s; rebuild the runtime with make'%(record_path.name,image_path.name))
    return image

def main():
    image=validate(refuse_host_role())
    firmware()
    build=ROOT/'build';dest=build/'boot';dest.mkdir(parents=True,exist_ok=True)
    # All output names fit FAT 8.3. No DTBs or GPL firmware-side kernel payloads.
    for name in ('bootcode.bin','start.elf','fixup.dat','LICENCE.broadcom'):
        shutil.copyfile(ROOT/'third_party/firmware'/name,dest/name)
    shutil.copyfile(build/'kernel.img',dest/'kernel.img')
    (dest/'KERNA.BIN').write_bytes(image.ljust(MAX_IMAGE,b'\0'))
    (dest/'KERNB.BIN').write_bytes(bytes(MAX_IMAGE))
    record=control_record(image)
    (dest/'BOOTCT0.BIN').write_bytes(record+bytes(4096-512))
    (dest/'BOOTCT1.BIN').write_bytes(record+bytes(4096-512))
    (dest/'config.txt').write_text('kernel=kernel.img\nkernel_address=0x8000\narm_64bit=0\ndevice_tree=\ngpu_mem=32\ncore_freq=250\ncore_freq_min=250\nforce_turbo=0\nenable_uart=1\ninit_uart_clock=3000000\nhdmi_force_hotplug=1\nhdmi_group=1\nhdmi_mode=16\nhdmi_drive=2\ndisable_overscan=1\nscaling_kernel=8\n')  # hdmi_drive=2: HDMI (not DVI) signaling, which carries the audio packets the kernel's HDMI audio backend sends (docs/audio-device.md); hdmi_*: force HDMI on at 1920x1080 60 Hz (CEA mode 16) even when no display is detected at power-on; the GPU scales each mode to it with nearest-neighbor (scaling_kernel=8), so 960x540 is exactly 2x
    # Full notices at the root; .txt names fit 8.3.
    shutil.copyfile(ROOT/'LICENSE',dest/'MIT.TXT')
    shutil.copyfile(ROOT/'licenses/TinyUSB.txt',dest/'TINYUSB.TXT')
    shutil.copyfile(ROOT/'licenses/Waveshare.txt',dest/'WAVE.TXT')
    shutil.copyfile(ROOT/'licenses/Unicode.txt',dest/'UNICODE.TXT')
    inventory={'firmware_tag':FIRMWARE_TAG,'firmware_commit':FIRMWARE_COMMIT,'files':{p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(dest.iterdir()) if p.is_file() and p.suffix!='.json'}}
    (dest/'SHA256.json').write_text(json.dumps(inventory,indent=2)+'\n')
    fat_image(dest,build/'sandbox-m0.img')
    print('Assembled build/boot and build/sandbox-m0.img (no device writes)')
if __name__=='__main__': main()
