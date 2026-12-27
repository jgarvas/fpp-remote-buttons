/*
 * Remote Buttons for FPP: the banner relay.
 *
 * fppd shows a banner across the top of FPP's pages, and only code running inside fppd can add to
 * it. This small library does only that: every 10 seconds it reads
 * /run/fpp-remote-buttons/banner.txt, which the plugin's own scripts write (one message per
 * line; scripts/apply.sh and remote_buttons/banner.py decide what goes in it), and shows each line
 * as a banner with a button that opens the plugin's page.
 *
 * It runs inside fppd, so it does as little as possible: no threads, no network, no other files.
 * The file is in /run, in memory, so fppd's main loop never waits for the SD card; the folder belongs
 * to fpp (a tmpfiles.d entry makes it at boot), and a link there is never followed.
 * It reads at most the first 8 KB, 8 lines of at most 300 characters, and catches every error. Each banner is
 * re-added with a 60-second expiry on every read, and taken down as soon as its line is gone, so
 * no banner can outlive the condition it describes, even if the plugin stops writing the file.
 *
 * Built on the player by scripts/fpp_install.sh against the FPP it runs with (Makefile).
 */
#include <fcntl.h>
#include <unistd.h>

#include <functional>
#include <map>
#include <set>
#include <string>

#include "Plugin.h"
#include "Timers.h"
#include "Warnings.h"
#include "settings.h"

namespace {
const char* PLUGIN = "fpp-remote-buttons";
const char* TIMER = "fpp-remote-buttons-banner";
const int EVERY_MS = 10000;
const int EXPIRES_S = 60;
const size_t MAX_LINES = 8;
const size_t MAX_CHARS = 300;
const size_t MAX_BYTES = 8192;    // never reads more of the file than this
const char* FILE_PATH = "/run/fpp-remote-buttons/banner.txt";
}

class RemoteButtonsBanner : public FPPPlugins::Plugin {
public:
    RemoteButtonsBanner() :
        FPPPlugins::Plugin(PLUGIN) {
        data["fixUrl"] = "plugin.php?plugin=fpp-remote-buttons&page=content.php";
        data["fixText"] = "Open Remote Buttons";
        refresh();
        Timers::INSTANCE.addPeriodicTimer(TIMER, EVERY_MS, [this]() { refresh(); });
    }
    virtual ~RemoteButtonsBanner() {}

    virtual std::function<bool()> shutdown() override {
        Timers::INSTANCE.stopPeriodicTimer(TIMER);
        for (const auto& m : shown) {
            WarningHolder::RemoveWarning(UNKNOWN_WARNING_ID, m, PLUGIN);
        }
        shown.clear();
        return {};
    }

private:
    // The first MAX_BYTES of the file, split into lines. Only printable ASCII is kept: the plugin's
    // messages are plain English, and anything else (a stray byte, a control code) is dropped. So are
    // < > and &: FPP 10.0 puts banner text into its page as HTML (10.4 and later escape it).
    std::set<std::string> read() const {
        std::set<std::string> lines;
        int fd = open(FILE_PATH, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC);
        if (fd < 0) {
            return lines;
        }
        std::string buf(MAX_BYTES, '\0');
        size_t got = 0;
        while (got < MAX_BYTES) {
            ssize_t n = ::read(fd, &buf[got], MAX_BYTES - got);
            if (n <= 0) {
                break;
            }
            got += static_cast<size_t>(n);
        }
        close(fd);
        buf.resize(got);
        std::string line;
        auto finish = [&]() {
            if (!line.empty() && lines.size() < MAX_LINES) {
                lines.insert(line.substr(0, MAX_CHARS));
            }
            line.clear();
        };
        for (char c : buf) {
            if (c == '\n') {
                finish();
            } else if (c >= 0x20 && c < 0x7f && c != '<' && c != '>' && c != '&' && line.size() < MAX_CHARS) {
                line += c;
            }
        }
        finish();
        return lines;
    }

    void refresh() {
        try {
            std::set<std::string> now = read();
            for (const auto& m : shown) {
                if (now.find(m) == now.end()) {
                    WarningHolder::RemoveWarning(UNKNOWN_WARNING_ID, m, PLUGIN);
                }
            }
            for (const auto& m : now) {
                WarningHolder::AddWarningTimeout(EXPIRES_S, UNKNOWN_WARNING_ID, m, data, PLUGIN);
            }
            shown = now;
        } catch (...) {
            // Never let a banner take fppd down: try again at the next read.
        }
    }

    std::map<std::string, std::string> data;
    std::set<std::string> shown;
};

// Safe to unload: no threads, and the only timer is stopped in shutdown().
FPP_PLUGIN_SUPPORTS_UNLOAD()

extern "C" {
FPPPlugins::Plugin* createPlugin() {
    return new RemoteButtonsBanner();
}
}
