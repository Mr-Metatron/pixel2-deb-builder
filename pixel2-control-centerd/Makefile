CC = gcc
PKG_CONFIG ?= pkg-config
PACKAGES = json-c libsystemd libnl-genl-3.0 libnl-route-3.0
CFLAGS ?= -O2 -g
CPPFLAGS += $(shell $(PKG_CONFIG) --cflags $(PACKAGES))
LDLIBS += $(shell $(PKG_CONFIG) --libs $(PACKAGES)) -lm
PREFIX ?= /usr
SYSTEMD_UNIT_DIR ?= $(PREFIX)/lib/systemd/system

.PHONY: all install clean
all: pixel2-control-centerd

pixel2-control-centerd: pixel2-control-centerd.c
	$(CC) $(CPPFLAGS) $(CFLAGS) -std=c11 -Wall -Wextra -Werror $(LDFLAGS) -o $@ $< $(LDLIBS)

install: pixel2-control-centerd
	install -Dm0755 pixel2-control-centerd $(DESTDIR)$(PREFIX)/bin/pixel2-control-centerd
	install -Dm0644 pixel2-control-centerd.service $(DESTDIR)$(SYSTEMD_UNIT_DIR)/pixel2-control-centerd.service

clean:
	$(RM) pixel2-control-centerd
