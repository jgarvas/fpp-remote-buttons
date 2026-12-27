# Remote Buttons for FPP: builds the banner relay (banner/RemoteButtonsBanner.cpp), a small library
# fppd loads so the plugin can show messages in FPP's banner. Built on the player by
# scripts/fpp_install.sh, against the FPP it runs with; FPP rebuilds it when FPP itself is updated.
SRCDIR ?= /opt/fpp/src
include $(SRCDIR)/makefiles/common/setup.mk
include $(SRCDIR)/makefiles/platform/*.mk

all: libfpp-remote-buttons.$(SHLIB_EXT)
debug: all

OBJECTS_fpp_remote_buttons_so += banner/RemoteButtonsBanner.o
LIBS_fpp_remote_buttons_so += -L$(SRCDIR) -lfpp
CXXFLAGS_banner/RemoteButtonsBanner.o += -I$(SRCDIR)

%.o: %.cpp Makefile
	$(CCACHE) $(CC) $(CFLAGS) $(CXXFLAGS) $(CXXFLAGS_$@) -c $< -o $@

libfpp-remote-buttons.$(SHLIB_EXT): $(OBJECTS_fpp_remote_buttons_so) $(SRCDIR)/libfpp.$(SHLIB_EXT)
	$(CCACHE) $(CC) -shared $(CFLAGS_$@) $(OBJECTS_fpp_remote_buttons_so) $(LIBS_fpp_remote_buttons_so) $(LDFLAGS) -o $@

clean:
	rm -f libfpp-remote-buttons.$(SHLIB_EXT) $(OBJECTS_fpp_remote_buttons_so)
