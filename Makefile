# SPDX-License-Identifier: MIT
TOOLCHAIN ?= /Applications/ArmGNUToolchain/15.3.rel2/arm-none-eabi/bin/arm-none-eabi-
CC := $(TOOLCHAIN)gcc
OBJCOPY := $(TOOLCHAIN)objcopy
SIZE := $(TOOLCHAIN)size
PYTHON ?= python3
# The build ID is calculated and validated once, when build/build_id.h is written.
# Packaging reads it back from that header, so the manifest carries the compiled ID
# and a failed calculation fails the header step instead of packing an empty ID.
ifeq ($(origin BUILD_ID),undefined)
write_build_id = --write-hash-header
else
# Keep a caller's printable ASCII literal through Make and shell expansion.
override export BUILD_ID := $(value BUILD_ID)
write_build_id = --write-header="$$BUILD_ID"
endif
TUSB_VERSION := 0.21.0
TUSB_STAMP := third_party/tinyusb/.fetched-$(TUSB_VERSION)
TUSB := third_party/tinyusb/src
PANEL_ROTATE_180 ?= 1
ifeq ($(filter 0 1,$(PANEL_ROTATE_180)),)
$(error PANEL_ROTATE_180 must be 0 or 1)
endif
# USB_ROLE=device (default, the Mac link) or host (a keyboard on the OTG port; see docs/usb-host-keyboard.md)
USB_ROLE ?= device
CFLAGS := -DPANEL_ROTATE_180=$(PANEL_ROTATE_180) -mcpu=arm1176jzf-s -marm -mno-unaligned-access -mfloat-abi=soft -std=c11 -Os -g -ffreestanding -fno-builtin -ffunction-sections -fdata-sections -Wall -Wextra -Werror -Wno-misleading-indentation -Iinclude -I$(TUSB) -DRASPPI=1 -include build/build_id.h
LDFLAGS := -nostdlib -Wl,--gc-sections -Tarch/armv6/link.ld
COMMON := arch/armv6/start.S drivers/bcm2835.c drivers/sd.c core/util.c core/divide.c core/store.c
ifeq ($(USB_ROLE),host)
USB := $(TUSB)/tusb.c $(TUSB)/common/tusb_fifo.c $(TUSB)/host/usbh.c $(TUSB)/class/hid/hid_host.c $(TUSB)/portable/synopsys/dwc2/hcd_dwc2.c $(TUSB)/portable/synopsys/dwc2/dwc2_common.c
USBDRV := drivers/usb_host.c core/usbkbd.c
CFLAGS += -DUSB_ROLE_HOST=1
else ifeq ($(USB_ROLE),device)
USB := $(TUSB)/tusb.c $(TUSB)/common/tusb_fifo.c $(TUSB)/device/usbd.c $(TUSB)/class/cdc/cdc_device.c $(TUSB)/portable/synopsys/dwc2/dcd_dwc2.c $(TUSB)/portable/synopsys/dwc2/dwc2_common.c
USBDRV := drivers/usb.c
else
$(error USB_ROLE must be device or host)
endif
KERNEL := $(COMMON) drivers/panel.c drivers/fb_hw.c core/fb.c core/assets.c core/probe.c core/uspace.c core/app_arena_core.c core/elf.c core/sys.c core/os.c core/autostart.c core/clock.c core/input.c core/audio_ring.c core/audio_null.c core/mixer.c core/usbrole.c core/usbdesc.c core/hidboot.c core/fatput.c core/abi.c core/font.c core/fb_art.c core/render.c core/logo_data.c core/serial.c core/eink.c core/iec958.c core/hdmi_audio_plan.c drivers/hdmi_audio.c $(USBDRV) core/protocol.c core/main.c $(USB)
HEADERS := $(wildcard include/*.h include/broadcom/*.h)
.PHONY: all clean deps boot test test-asan programs examples FORCE
all: build/kernel.img build/runtime.img build/runtime.ski programs
# OS programs: built only against sdk/ (no kernel headers).
PFLAGS := -mcpu=arm1176jzf-s -marm -mfloat-abi=soft -std=c11 -Os -ffreestanding -fno-builtin -nostdlib -Wall -Wextra -Werror -Isdk/include -Tsdk/lib/sandbox.ld -Wl,-z,noexecstack -Wl,--build-id=none -Wl,-z,max-page-size=4096
SDKLIB := sdk/lib/crt0.S sdk/lib/mem.c
SDKDEPS := $(SDKLIB) sdk/lib/sandbox.ld $(wildcard sdk/include/sandbox/*.h) Makefile
FAULTS := PRIV:1 TEXTW:2 LOOP:3 KREAD:4 MMIO:5 XDATA:6 STACK:7
programs: build/os/DIAG.ELF $(foreach f,$(FAULTS),build/os/$(word 1,$(subst :, ,$(f))).ELF)
build/os:
	mkdir -p build/os
build/os/DIAG.ELF: programs/diag/diag.c $(SDKDEPS) | build/os
	$(CC) $(PFLAGS) $(SDKLIB) $< -lgcc -o $@
define FAULT_RULE
build/os/$(word 1,$(subst :, ,$(1))).ELF: programs/faults/fault.c $(SDKDEPS) | build/os
	$$(CC) $$(PFLAGS) -DFAULT=$(word 2,$(subst :, ,$(1))) $$(SDKLIB) $$< -lgcc -o $$@
endef
$(foreach f,$(FAULTS),$(eval $(call FAULT_RULE,$(f))))
build:
	mkdir -p build
$(TUSB_STAMP): scripts/fetch.py
	$(PYTHON) scripts/fetch.py tinyusb
deps: $(TUSB_STAMP)
FORCE:
build/build_id.h: FORCE | build
	$(PYTHON) scripts/build_id.py $(write_build_id)
build/selector.elf: Makefile build/build_id.h $(COMMON) core/selector.c $(HEADERS) arch/armv6/link.ld | build
	$(CC) $(CFLAGS) -DSELECTOR $(COMMON) core/selector.c $(LDFLAGS) -Wl,--defsym=LOAD_ADDRESS=0x8000,--defsym=MEMORY_LIMIT=0x70000,-Map=build/selector.map -o $@
build/kernel.img: build/selector.elf
	$(OBJCOPY) -O binary $< $@
	$(SIZE) $<
# Each USB role and panel rotation builds in its own directory, so the path alone
# names the configuration and no request stamp can disagree with an output.
# Every step writes a process-private temporary file and renames it into place.
RUNTIME_DIR := build/runtime/$(USB_ROLE)-rotate$(PANEL_ROTATE_180)
tmp = $@.tmp$$$$
$(RUNTIME_DIR):
	mkdir -p $@
# One command compiles and links the runtime.
$(RUNTIME_DIR)/runtime.elf: Makefile build/build_id.h $(filter-out $(USB),$(KERNEL)) $(HEADERS) arch/armv6/link.ld $(TUSB_STAMP) | $(RUNTIME_DIR)
	$(CC) $(CFLAGS) $(KERNEL) $(LDFLAGS) -Wl,--defsym=LOAD_ADDRESS=0x100000,--defsym=MEMORY_LIMIT=0x08000000,-Map=$(RUNTIME_DIR)/runtime.map -o $(tmp) || { rm -f $(tmp); exit 1; }; mv -f $(tmp) $@
$(RUNTIME_DIR)/runtime.img: $(RUNTIME_DIR)/runtime.elf
	$(OBJCOPY) -O binary $< $(tmp) || { rm -f $(tmp); exit 1; }; mv -f $(tmp) $@
	$(SIZE) $<
$(RUNTIME_DIR)/runtime.ski: $(RUNTIME_DIR)/runtime.img build/build_id.h scripts/image.py scripts/build_id.py
	$(PYTHON) scripts/image.py pack $< $@ --build-id-header=build/build_id.h
# build/runtime.{elf,img,ski} are copies of the requested configuration's outputs.
# They are refreshed on every run by content, not by timestamp, so an overlapping
# build of another configuration cannot leave a copy that a later run trusts.
# The card assembler trusts build/runtime.ski only beside a matching build/runtime.role.
publish = cmp -s $< $@ || { cp $< $(tmp) && mv -f $(tmp) $@; } || { rm -f $(tmp); exit 1; }
build/runtime.elf build/runtime.img: build/%: $(RUNTIME_DIR)/% FORCE
	@$(publish)
build/runtime.ski: $(RUNTIME_DIR)/runtime.ski scripts/image.py FORCE
	@$(PYTHON) scripts/image.py publish $< $@ --role=$(USB_ROLE)
boot: all
	$(PYTHON) scripts/assemble_boot.py
# Example OS programs (examples/*/), built with the SDK only; each folder has its own Makefile.
examples:
	$(MAKE) -C examples/hello
	$(MAKE) -C examples/clock
test:
	$(PYTHON) -m unittest discover -s tests -v
test-asan: test
	$(PYTHON) tests/lfn_asan.py
	FB_FILL_SANITIZE=1 $(PYTHON) tests/test_fb_fill.py
clean:
	$(PYTHON) scripts/clean.py
