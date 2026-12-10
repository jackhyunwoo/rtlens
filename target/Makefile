# Build rtprobe with the QNX SDP 8.0 cross toolchain.
#
#   source ~/qnx800/qnxsdp-env.sh
#   make -C target
#
# QNX_ARCH selects the target variant; the default matches the QEMU virt image
# in samples/qemu-aarch64.build.

QNX_ARCH ?= gcc_ntoaarch64le
QCC ?= qcc
CC = $(QCC) -V8.0.0,$(QNX_ARCH)
CFLAGS ?= -O2 -g -Wall -Wextra
LDLIBS = -lslog2 -lpthread

all: rtprobe

rtprobe: rtprobe.c
	$(CC) $(CFLAGS) -o $@ $< $(LDLIBS)

install: rtprobe
	install -m 0755 rtprobe $(QNX_TARGET)/$(QNX_ARCH:/gcc_%=%)/bin/rtprobe

clean:
	rm -f rtprobe

.PHONY: all install clean
